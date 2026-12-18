"""Run observation preparation in the batch job, isolated from forecast setup."""
import gzip
import json
import os
from pathlib import Path
import struct
import shutil
import subprocess
import sys
import tempfile
import zipfile
from time import perf_counter

# Also usable when launched as a script from a batch job.
REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0,str(REPO))
from scripts.stats.prepared_cache import reuse


def publish(source, dest):
    if not source.is_file() or not source.stat().st_size:
        raise RuntimeError(f'Expected nonempty preparation output: {source}')
    dest.parent.mkdir(parents=True, exist_ok=True)
    # The work and staging directories share a filesystem. Never replace inputs.
    os.link(source, dest)


def empty_outlook(work, archive, day):
    """Confirm an empty issue from the extracted DBF only when EVS wrote no masks."""
    stem = archive.name[:-len('-shp.zip')] + '_cat'
    folder = work / f'day{day}otlk'
    dbf = folder / (stem + '.dbf')
    for ext in ('.dbf', '.shp', '.shx'):
        path = dbf.with_suffix(ext)
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f'Missing or empty outlook component: {path}')
    # Read the dBASE character field by its exact name. MET dump formatting
    # and additional attributes such as LABEL2 must not affect the decision.
    def invalid():
        raise RuntimeError(f'Invalid categorical DBF or missing LABEL field: {dbf}')

    with dbf.open('rb') as stream:
        header = stream.read(32)
        if len(header) != 32:
            invalid()
        total, start, size = struct.unpack_from('<IHH', header, 4)
        if start < 33 or (start - 33) % 32 or not size:
            invalid()
        offset = 1  # deletion flag
        label = None
        for _ in range((start - 33) // 32):
            field = stream.read(32)
            if len(field) != 32 or not field[16]:
                invalid()
            width = field[16]
            if field[:11].split(b'\0')[0].strip().upper() == b'LABEL':
                if label is not None or field[11:12] != b'C':
                    invalid()
                label = slice(offset, offset + width)
            offset += width
        if stream.read(1) != b'\r' or offset != size or label is None:
            invalid()
        for _ in range(total):
            row = stream.read(size)
            if len(row) != size or row[:1] != b' ':
                invalid()
            value = row[label].strip(b' \0')
            if value != b'No Thunderstorms Forecast':
                print(f'Unexpected SPC LABEL {value!r} in {dbf}', flush=True)
                return False
        if stream.read(2) not in (b'', b'\x1a'):
            invalid()
    return True


def prepare(info):
    run = Path(info['run_dir'])
    evs = Path(info['evs_root'])
    family = info['verification_case']
    stage = Path(info[info['obs_type'] + '_stage_root'])
    configs = evs / 'parm/metplus_config'
    env = dict(os.environ, STEP='prep', VDATE=info['vdate'], vhr=info['vhour'],
               VERIF_CASE=family, RUN='atmos', COMPONENT='cam', NET='evs',
               HOMEevs=str(evs), PARMevs=str(evs / 'parm'), USHevs=str(evs / 'ush'),
               FIXevs=os.environ['VR_FIX_ROOT'],
               METPLUS_PATH=os.environ.get('METPLUS_PATH') or os.environ.get('METPLUS_ROOT', ''))

    def met(work, config, **settings):
        print(f'Preparing observations with {config}', flush=True)
        started = perf_counter()
        subprocess.run(['run_metplus.py', '-c', str(configs / 'machine.conf'),
                        '-c', str(configs / 'prep/cam' / config)], check=True,
                       cwd=str(work), env=dict(env, DATA=str(work), **settings))
        print(f'  {config}: {perf_counter()-started:.1f}s',flush=True)

    items = [i for i in info[info['obs_type'] + '_inputs'] if i.get('prepare')]
    if items:
        work = Path(tempfile.mkdtemp(dir=str(run / 'work'), prefix='obs-'))
        if family == 'radar':
            alaska = info['domain'] == 'ak'
            domain = 'alaska' if alaska else 'conus'
            tmp = work / f'MRMS_{domain}_tmp'
            tmp.mkdir()
            for item in items:
                name = Path(item['relative']).name
                raw = stage / 'raw' / Path(item['source']).name
                target = tmp / (name.rsplit('.', 2)[0] + '.grib2')
                config = 'radar/RegridDataPlane_obsMRMS_' + item['variable'] + '.conf'
                settings = dict(INITDATE=info['vdate'], DOMAIN=domain, OBS_VAR=name.split('_')[0],
                                VERIF_GRID='G091' if alaska else 'G227', GAUSS_RAD='25.395',
                                MAX_REGRID_WIDTH='27' if alaska else '17',
                                VERIF_GRID_DX='2.976' if alaska else '5.079')
                dest = stage/item['relative']

                def produce():
                    with gzip.open(raw, 'rb') as src, target.open('xb') as dst:
                        shutil.copyfileobj(src, dst)
                    met(work, config, **settings)
                    publish(work / f'MRMS_{domain}' / name, dest)
                reuse(info, 'radar', [raw], [configs/'prep/cam'/config, Path(__file__)],
                      dict(settings, VDATE=info['vdate'], vhr=info['vhour']), [dest], produce)
        else:
            date = info['accum_begin'][:8]
            raw = stage / 'raw' / Path(items[0]['source']).name
            config = 'severe/Point2Grid_obsSPC_PracticallyPerfect.conf'
            settings = dict(REP_DATE=date, VERIF_GRID='G211',
                            ACCUM_BEG=info['accum_begin'], ACCUM_END=info['accum_end'],
                            VERIF_GRID_DX='81.271', GAUSS_RAD='120')
            outputs = [stage/i['relative'] for i in items]

            def produce():
                reports = work / date / 'validation_data/weather/spc'
                reports.mkdir(parents=True)
                (reports / raw.name).symlink_to(raw)
                with raw.open('rb') as stream:
                    if not any(line.strip() and not line.startswith(b'Time,') for line in stream):
                        raise RuntimeError(f'No SPC reports in {raw}. No zero field inferred.')
                met(work, config, DCOMINspc=str(work), **settings)
                for dest in outputs:
                    publish(work / 'point2grid' / dest.name, dest)
            reuse(info, 'reports', [raw], [configs/'prep/cam'/config, Path(__file__),
                                           evs/'ush/cam/read_ascii_storm.py'],
                  dict(settings, VDATE=info['vdate'], vhr=info['vhour']), outputs, produce)

    for item in info.get('outlooks', []):
        dest = Path(info['spcotlk_root']) / item['relative']
        dest.mkdir(parents=True, exist_ok=True)
        if 'archive' not in item:
            if not item['masks']:
                print(f"SPC day {item['day']} unavailable. Using remaining masks.", flush=True)
            continue
        date = item['date']
        archive = dest / Path(item['archive']).name
        # Only expose the selected issue to the upstream daily helper.
        work = Path(tempfile.mkdtemp(dir=str(run / 'work'), prefix='otlk-'))
        directory = work / date / 'validation_data/weather/spc'
        directory.mkdir(parents=True)
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                if Path(name).is_absolute() or '..' in Path(name).parts:
                    raise ValueError(f'Unsafe outlook member: {name}')
        (directory / archive.name).symlink_to(archive)
        subprocess.run([sys.executable, str(evs / 'ush/cam/evs_prep_spc_otlk.py')],
                       check=True, cwd=str(work),
                       env=dict(env, DATA=str(work), DCOMINspc=str(work),
                                VERIF_CASE='severe', OTLK_DATE=date))
        masks = list((work / 'gen_vx_mask').glob(
            f"spc_otlk.day{item['day']}_*.{item['grid']}.nc"))
        if not masks:
            if empty_outlook(work, archive, item['day']):
                print(f"SPC day {item['day']} ({date}): no categorical areas. "
                      "Continuing with remaining masks.", flush=True)
                continue
            raise RuntimeError(f'No masks produced from {archive}. Check outlook coverage and prep logs.')
        for path in masks:
            publish(path, dest / path.name)


if __name__ == '__main__':
    prepare(json.loads(Path(sys.argv[1]).read_text()))
