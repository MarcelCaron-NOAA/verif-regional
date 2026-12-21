"""Optional, private reuse of complete observation preparations across jobs.

Cache entries are immutable and keyed by the actual source files, valid
window, scientific settings and runtime. Never reuse a forecast or STAT file.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter


def prepared_root(cfg):
    """Resolve without creating directories during planning."""
    value = cfg.get('observations', {}).get('prepared_cache', False)
    if value is False or value is None:
        return None
    if value is True:
        value = str(Path(os.path.expandvars(str(cfg['output']['root']))).expanduser().resolve()
                    / '.prepared-observations')
    if not isinstance(value, str):
        raise ValueError('observations.prepared_cache must be true, false or an absolute private path')
    root = Path(os.path.expandvars(value)).expanduser()
    if not root.is_absolute() or '$' in str(root) or root == Path('/'):
        raise ValueError('observations.prepared_cache must be an absolute private path')
    root = root.resolve()
    if root.exists():
        private_directory(root, create=False)
    return str(root)


def private_directory(root, create=True):
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = root.stat()
    if not root.is_dir() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError(f'Prepared observation cache must be private and user-owned (mode 700): {root}')


def file_identity(path):
    p = Path(path).resolve(strict=True)
    st = p.stat()
    if not p.is_file() or not st.st_size:
        raise ValueError(f'Missing or empty preparation input: {p}')
    return [str(p), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def digest(path):
    sha = hashlib.sha256()
    with Path(path).open('rb') as inp:
        for block in iter(lambda: inp.read(1024*1024), b''):
            sha.update(block)
    return sha.hexdigest()


def cache_key(info, kind, inputs, dependencies, settings, output_names):
    evs = Path(info['evs_root'])
    # Hash the actual scientific configurations, even for an uncommitted EVS
    # checkout; identify installed tools by the executable and its metadata.
    files = [Path(p) for p in dependencies] + [Path(__file__), evs/'versions/run.ver',
                                               evs/'parm/metplus_config/machine.conf']
    runtime = {}
    for var in ('MET_ROOT','METPLUS_PATH','METPLUS_ROOT','bufr_ROOT','MET_BASE',
                'LD_LIBRARY_PATH','VR_FIX_ROOT','MET_CONFIG_OVERRIDES'):
        if os.getenv(var):
            runtime[var] = os.environ[var]
    tool_names = {'pb2nc':['pb2nc'], 'precip':['pcp_combine'],
                  'radar':['regrid_data_plane','gen_ens_prod'],
                  'reports':['point2grid','ascii2nc','regrid_data_plane']}[kind]
    tools = [shutil.which('run_metplus.py')]
    if runtime.get('MET_ROOT'):
        tools.extend(str(Path(runtime['MET_ROOT'])/'bin'/tool) for tool in tool_names)
    if kind=='pb2nc' and runtime.get('bufr_ROOT'):
        tools.append(str(Path(runtime['bufr_ROOT'])/'bin/split_by_subset'))
    names = {'pb2nc':['PB2NC'], 'precip':['PCPCombine'], 'radar':['RegridDataPlane','GenEnsProd'],
             'reports':['Point2Grid','Ascii2Nc','ASCII2NC','RegridDataPlane']}
    runtime.setdefault('METPLUS_PATH', runtime.get('METPLUS_ROOT',''))
    for var, rel in [('MET_ROOT','share/met/config'),('METPLUS_PATH','parm/met_config')]:
        if runtime.get(var):
            folder = Path(runtime[var])/rel
            for name in names[kind]:
                files.extend(sorted(p for p in folder.glob('*'+name+'*') if p.is_file()))
    # The same wrapper bytes may be stored under different experiment source
    # snapshots. Do not invalidate shared preparation for that path alone.
    wrapper = Path(__file__).resolve().parents[2]
    def dependency_name(path):
        resolved = path.resolve()
        try:
            relative = resolved.relative_to(wrapper)
            if relative.parts and relative.parts[0] in ('scripts','ush','parm','drivers'):
                return 'verif-regional:' + str(relative)
        except ValueError:
            pass
        return str(resolved)
    return dict(version=2, kind=kind, inputs=[file_identity(p) for p in inputs],
                dependencies={dependency_name(p):digest(p) for p in files if p.is_file()},
                runtime=runtime, tools=[file_identity(p) for p in tools if p and Path(p).is_file()],
                settings=settings, outputs=list(output_names))


def _copy_exclusive(source, dest, expected_hash=None):
    """Copy atomically into the task, not a symlink to evictable cached data."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.prepared-', dir=str(dest.parent))
    os.close(fd)
    try:
        shutil.copyfile(source, tmp)
        actual = digest(tmp)
        if expected_hash is not None and actual != expected_hash:
            raise RuntimeError(f'Prepared observation cache checksum mismatch: {source}')
        os.link(tmp, dest)  # never overwrite an existing task product
        return actual
    finally:
        os.unlink(tmp)


def reuse(info, kind, inputs, dependencies, settings, outputs, producer):
    """Producer writes task-local outputs. Serialize only identical preparations."""
    started = perf_counter()
    root = info.get('prepared_cache')
    outputs = [Path(p) for p in outputs]
    if not root:
        producer()
        print(f'  {kind} preparation: {perf_counter()-started:.1f}s', flush=True)
        return False
    root = Path(root)
    private_directory(root)
    key = cache_key(info, kind, inputs, dependencies, settings, [p.name for p in outputs])
    identity = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
    entry = root / (kind+'-'+identity)
    lock = root / (kind+'-'+identity+'.lock')
    # A per-key flock is released automatically even if a batch job dies.
    with lock.open('a') as blocked:
        fcntl.flock(blocked, fcntl.LOCK_EX)
        hit = entry.is_dir()
        if hit:
            meta = json.loads((entry/'manifest.json').read_text())
            if meta['key'] != key or len(meta['sha256']) != len(outputs):
                raise RuntimeError(f'Invalid prepared observation cache entry: {entry}')
            for i, dest in enumerate(outputs):
                _copy_exclusive(entry/str(i), dest, meta['sha256'][i])
        else:
            producer()
            if cache_key(info, kind, inputs, dependencies, settings, [p.name for p in outputs]) != key:
                raise RuntimeError('Inputs or runtime changed during preparation; cache entry not published')
            with tempfile.TemporaryDirectory(dir=str(root), prefix='.building-') as tmp:
                stage = Path(tmp)/'entry'
                stage.mkdir(mode=0o700)
                hashes = []
                for i, src in enumerate(outputs):
                    file_identity(src)
                    hashes.append(_copy_exclusive(src, stage/str(i)))
                (stage/'manifest.json').write_text(json.dumps({'key':key,'sha256':hashes},indent=2)+'\n')
                stage.rename(entry)
        with (Path(info['run_dir'])/'work/prepared_observations.jsonl').open('a') as log:
            log.write(json.dumps({'kind':kind,'key':identity,'entry':str(entry),'reused':hit})+'\n')
        print(f'  {kind} preparation: {"reused" if hit else "generated"} ({perf_counter()-started:.1f}s)',flush=True)
    return hit


def shell_prepare(info, kind, output, command):
    evs = Path(info['evs_root'])
    env = os.environ
    if kind == 'pb2nc':
        inputs = [info['obs_staged']]
        conf = 'PB2NC_obsRAOB.conf' if info['obs_type']=='raob' else 'PB2NC_obsMETAR.conf'
        deps = [evs/'parm/metplus_config/stats/cam/grid2obs'/conf,
                evs/'ush/cam/cam_util.py', Path(__file__).with_name('run_grid2obs.sh')]
        settings = {k:env.get(k) for k in ('PB2NC_MASK','VERIF_TYPE','NEST','VDATE','VHOUR',
                                           'FHR_START','FHR_END','FHR_INCR','MET_CONFIG_OVERRIDES')}
        settings['staged_name'] = Path(info['obs_staged']).name
    elif kind == 'precip':
        obs = info['obs_type']
        inputs = [i['source'] for i in info[obs+'_inputs']]
        deps = [evs/'parm/metplus_config/stats/cam/precip'/('PCPCombine_obs'+obs.upper()+'.conf'),
                Path(__file__).with_name('run_precip.sh')]
        settings = {k:env.get(k) for k in ('VERIF_TYPE','NEST','VDATE','VHOUR','ACC','OBS_ACC','OBS_LEV',
                                           'FHR_START','FHR_END','FHR_INCR','MET_CONFIG_OVERRIDES')}
    else:
        raise ValueError(f'Unknown shell observation preparation: {kind}')
    reuse(info,kind,inputs,deps,settings,[output],lambda:subprocess.run(command,check=True))


if __name__ == '__main__':
    info = json.loads(Path(sys.argv[1]).read_text())
    shell_prepare(info,sys.argv[2],sys.argv[3],sys.argv[4:])
