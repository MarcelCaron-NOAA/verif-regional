"""Selective HPSS transfers. No HPSS calls during plan."""
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import zipfile
from collections import defaultdict

from ush.stats.history import cache_root
from ush.stats.forecast_history import forecast_location
from ush.stats.precip_tasks import nonempty_file


def listing(*args):
    print(' '.join(args), flush=True)
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors='replace', timeout=600)
    if result.returncode:
        raise RuntimeError(f'{args[-1]} exit {result.returncode}: {result.stdout[-500:]}')
    return result.stdout


def member_index(text):
    index = {}
    for line in text.splitlines():
        p = line.split(maxsplit=6)
        if len(p) == 7 and p[0] == 'HTAR:' and p[1].startswith('-') and p[3].isdigit():
            name = p[6].strip()
            if name.startswith('./'):
                index[name] = None if name in index else int(p[3])
    if not index or 'HTAR SUCCESSFUL' not in text:
        raise ValueError('Incomplete or unrecognized htar listing')
    return index


def validate(path, size=None):
    if path.is_symlink() or not nonempty_file(path) or (size and path.stat().st_size != size):
        raise ValueError(f'Missing, linked or incorrect size: {path}')
    if path.suffix == '.zip':
        with zipfile.ZipFile(path) as z:
            if z.testzip() or not any(n.endswith('_cat.dbf') for n in z.namelist()):
                raise ValueError(f'Invalid outlook: {path}')
    elif path.suffix == '.csv':
        with path.open('rb') as stream:
            if b',' not in stream.readline(4096):
                raise ValueError(f'Invalid SPC CSV: {path}')
    elif 'prepbufr' in path.name:
        with path.open('rb') as stream:
            if b'BUFR' not in stream.read(128):
                raise ValueError(f'Expected BUFR: {path}')
    else:
        with (gzip.open if path.suffix == '.gz' else open)(path, 'rb') as stream:
            header = stream.read(16)
            if header[:4] != b'GRIB' or header[7:8] != b'\x02':
                raise ValueError(f'Expected GRIB2: {path}')
            if path.suffix == '.gz':
                # Read the whole compressed stream to verify its CRC.
                tail = header
                for chunk in iter(lambda: stream.read(1048576), b''):
                    tail = (tail[-4:] + chunk)[-4:]
            else:
                stream.seek(-4, os.SEEK_END)
                tail = stream.read(4)
            if tail[-4:] != b'7777':
                raise ValueError(f'Incomplete GRIB2: {path}')


def location(rel):
    """Return storage date, archive name with a version slot, and exact member."""
    family, sub = rel.split('/', 1)
    folder, name = sub.split('/', 1)
    if family == 'dcom':
        return folder, f'dcom_{folder}.tar', './' + name
    if family == 'mrms':
        day = re.search(r'_(\d{8})-\d{6}\.grib2.gz$', name)[1]
        return day, 'dcom_ldmdata_obs.tar', './upperair/mrms/' + sub
    product, day = folder.split('.')
    if product == 'ccpa':
        return day, f'com_ccpa_VERSION_ccpa.{day}.tar', './' + name
    if product == 'gdas':
        return day, f'com_obsproc_VERSION_gdas.{day}_{name[:2]}.obsproc_gdas.tar', './' + sub
    hour = int(name.split('.t')[1][:2])
    if product == 'nam':
        return day, f'com_obsproc_VERSION_nam.{day}{hour:02d}.bufr.tar', './' + name
    if product != 'rrfs':
        raise ValueError(f'Unknown product {product}')
    start = hour // 6 * 6
    return day, f'com_obsproc_VERSION_rrfs.{day}{start:02d}-{start+5:02d}.obsproc_bufr.tar', './' + name


class MissingArchive(ValueError):
    pass


class MissingMember(ValueError):
    pass


class Inventory:
    def __init__(self, root, forecast_roots=None):
        self.root = root.rstrip('/')
        self.forecast_roots = dict(standard=self.root,
                                   **{'2year': self.root + '/2year',
                                      '5year': '/NCEPPROD/5year/hpssprod/runhistory'})
        self.forecast_roots.update(forecast_roots or {})
        self.days = {}
        self.indexes = {}

    def archive(self, date, pattern, tier='standard'):
        base = self.forecast_roots[tier].rstrip('/')
        folder = f'{base}/rh{date[:4]}/{date[:6]}/{date}'
        if folder not in self.days:
            names = listing('hsi', 'ls', '-l', folder).split()
            self.days[folder] = {n.rsplit('/', 1)[-1] for n in names if n.endswith('.tar')}
        match = re.compile(re.escape(pattern).replace('VERSION', r'v\d+(?:\.\d+)*'))
        found = sorted(n for n in self.days[folder] if match.fullmatch(n))
        if not found:
            raise MissingArchive(f'{folder}/{pattern}: no matching archive')
        if len(found) != 1:
            raise ValueError(f'{folder}/{pattern}: expected one archive, found {found}')
        return folder + '/' + found[0]

    def index(self, archive):
        if archive not in self.indexes:
            self.indexes[archive] = member_index(listing('htar', '-tf', archive))
        return self.indexes[archive]

    def radar(self, req):
        valid = dt.datetime.fromisoformat(req['valid'])
        domain = req['relative'].split('/')[1]
        field = ('EchoTop/EchoTop_18' if req['variable'] == 'RETOP' else
                 'MergedReflectivityQCComposite/MergedReflectivityQCComposite')
        prefix = f'./upperair/mrms/{domain}/{field}_00.50_'
        matches = []
        days = {(valid + dt.timedelta(minutes=m)).strftime('%Y%m%d') for m in (-15, 15)}
        for day in sorted(days):
            archive = self.archive(day, 'dcom_ldmdata_obs.tar')
            for member in self.index(archive):
                if not member.startswith(prefix) or not member.endswith('.grib2.gz'):
                    continue
                try:
                    stamp = dt.datetime.strptime(member[len(prefix):-9], '%Y%m%d-%H%M%S')
                except ValueError:
                    continue
                distance = abs((stamp-valid).total_seconds())
                if distance <= 900 and stamp.strftime('%Y%m%d') == day:
                    matches.append((distance, stamp, archive, member))
        if not matches:
            raise ValueError(f'No {field} within 15 minutes of {valid}')
        _, _, archive, member = min(matches)
        return archive, member, member[len('./upperair/'):]

    def select(self, req):
        if req['product'] == 'radar':
            return self.radar(req)
        if req['product'] == 'forecast':
            rel = req['relative']
            tier, day, pattern, member = forecast_location(rel)
            try:
                archive = self.archive(day, pattern, tier=tier)
                if member not in self.index(archive):
                    raise MissingMember(f'{member} is absent in {archive}')
            except (MissingArchive, MissingMember) as exc:
                raise ValueError(f'{rel}: exact operational forecast unavailable ({exc}). '
                                 'Supply the required regional product locally; no substitute grid/product is used.') from exc
            return archive, member, rel
        choices = []
        for rel in req.get('choices', [req['relative']]):
            date, pattern, member = location(rel)
            try:
                archive = self.archive(date, pattern)
            except MissingArchive:
                if req['product'] == 'outlook':
                    print('Optional outlook archive unavailable:', rel)
                    return None
                raise
            if member in self.index(archive):
                choices.append((archive, member, rel))
        if not choices and req['product'] == 'outlook':
            print('Optional outlook unavailable:', req['relative'])
            return None
        if not choices:
            raise MissingMember(f"{req['relative']}: member absent in {archive}")
        if len(choices) != 1:
            raise ValueError(f"{req['relative']}: found {len(choices)} matching members in {archive}")
        return choices[0]


    def resolve(self, root, req):
        if req['product'] == 'buckets':
            missing = []
            for group in req['alternatives']:
                try:
                    selected = []
                    for rel in group:
                        if (root / rel).exists():
                            validate(root / rel)
                        else:
                            selected.append(self.select({'product': 'exact', 'relative': rel}))
                except (MissingArchive, MissingMember) as exc:
                    missing.append(str(exc))
                else:
                    return selected
            raise ValueError('No complete accumulation in cache/HPSS: ' + '; '.join(missing))
        if req['product'] not in ('radar', 'outlook') and (root / req['relative']).exists():
            validate(root / req['relative'])
            return []
        chosen = self.select(req)
        return [chosen] if chosen is not None else []


def transfer(root, archive, members):
    with tempfile.TemporaryDirectory(dir=root) as staging:
        subprocess.run(['htar', '-xf', archive, *members], cwd=staging, check=True, timeout=3600)
        for name, (rel, size) in members.items():
            validate(Path(staging) / name, size)
        for name, (rel, size) in members.items():
            dst = root / rel
            if root not in dst.resolve().parents or dst.is_symlink():
                raise ValueError(f'Path outside cache: {dst}')
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            src = Path(staging) / name
            # Do not preserve archive group/world access permissions.
            src.chmod(0o600)
            os.link(src, dst)
            with (root / 'history.jsonl').open('a') as log:
                log.write(json.dumps(dict(utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                                          archive=archive, member=name, relative=rel, bytes=size))+'\n')
            print('Saved', rel, flush=True)


ERRORS = (OSError, ValueError, RuntimeError, subprocess.SubprocessError, EOFError, zipfile.BadZipFile)


def retrieve(root, requests, base, forecast_roots=None):
    failures = []
    with (root / '.fetch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        inventory = Inventory(base, forecast_roots)
        groups = defaultdict(dict)
        for req in requests:
            try:
                for archive, name, rel in inventory.resolve(root, req):
                    size = inventory.index(archive)[name]
                    if (not size or '..' in Path(name).parts or not name.startswith('./')
                            or Path(rel).is_absolute() or '..' in Path(rel).parts):
                        raise ValueError(f'Empty, ambiguous or unsafe member: {name}')
                    if (root / rel).exists():
                        validate(root / rel, size)
                    else:
                        previous = groups[archive].setdefault(name, (rel, size))
                        if previous != (rel, size):
                            raise ValueError(f'Conflicting cache destinations: {name}')
            except ERRORS as exc:
                failures.append(str(exc))
        for archive, members in groups.items():
            try:
                print(f'Extracting {len(members)} members ({sum(size for _, size in members.values()):,} bytes) from {archive}', flush=True)
                transfer(root, archive, members)
            except ERRORS as exc:
                failures.append(f'{archive}: {exc}')
    if failures:
        raise ValueError('\n'.join(dict.fromkeys(failures)))
    print('Archive fetch completed. Run plan to check statistics inputs if applicable.')


def fetch(args, cfg, machine, needs):
    root = cache_root(cfg)
    if root is None:
        raise ValueError('Set archive.root to a private directory for historical inputs')
    requests = list({json.dumps(r, sort_keys=True): r for r in needs}.values())
    pending = [r for r in requests if r['product'] in ('radar', 'outlook', 'buckets')
               or not nonempty_file(root / r['relative'])]
    print(f'Archive cache: {root}\n{len(pending)} lookups needed (local and cached selections already resolved)')
    for req in pending[:12]:
        print('  ', req['relative'], req.get('variable', ''), req.get('valid', ''))
    if args.preview:
        print('Offline preview. Run stats fetch REQUEST.yaml without --preview to submit a transfer.')
        return 0
    if not requests:
        print('No archive transfer needed for the requested inputs.')
        return 0
    if root.exists() and (root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077):
        raise ValueError(f'Choose a private cache owned by you (mode 700): {root}')
    base = machine.get('paths', {}).get('runhistory_root', '/NCEPPROD/hpssprod/runhistory')
    paths = machine.get('paths', {})
    forecast_roots = {
        '2year': paths.get('runhistory_2year_root', base.rstrip('/') + '/2year'),
        '5year': paths.get('runhistory_5year_root', '/NCEPPROD/5year/hpssprod/runhistory'),
    }
    if any(not isinstance(p, str) or not re.fullmatch(r'/[\w./-]+', p)
           for p in [base, *forecast_roots.values()]):
        raise ValueError('Invalid machine runhistory root')
    if machine.get('scheduler') != 'pbs' and not args.execute:
        raise ValueError('Transfer job submission currently supports PBS only; use --execute on a transfer node')
    if args.execute:
        old = os.umask(0o077)
        try:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            retrieve(root, requests, base, forecast_roots)
        finally:
            os.umask(old)
        return 0
    if not pending:
        for req in requests:
            try:
                validate(root / req['relative'])
            except ERRORS as exc:
                raise ValueError(f'Invalid cached input: {exc}') from exc
        print('Cache verified. No transfer submitted.')
        return 0
    from ush.job_config import resource_settings, select_resource
    resources = resource_settings(machine, transfer=True)
    profile = machine.get('transfer', {})
    logdir = Path(os.path.expandvars(profile.get('logs', '/lfs/h2/emc/stmp/$USER/logs')))
    logdir.mkdir(parents=True, exist_ok=True)
    log = logdir / ('vr_fetch_' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S%f') + '.log')
    driver = Path(__file__).resolve().parents[2] / 'drivers/driver.py'
    config = args.config.resolve()
    command = [sys.executable, str(driver), 'stats', 'fetch', str(config), '--execute']
    if args.evs_root:
        command.extend(['--evs-root', str(Path(args.evs_root).resolve())])
    digest = hashlib.sha256(config.read_bytes()).hexdigest()
    script = ('#!/bin/bash\nset -eu\numask 077\nexport PATH="/usr/local/bin:$PATH"\n'
              + 'cd ' + shlex.quote(os.getcwd()) + '\n'
              + 'test "$(sha256sum < ' + shlex.quote(str(config)) + ' | cut -d" " -f1)" = '
              + digest + ' || { echo "YAML changed after submission"; exit 1; }\n'
              + shlex.join(command) + '\n')
    print('Transfer log:', log, flush=True)
    subprocess.run(['qsub', '-q', resources['queue'], '-A', resources['account'],
                    '-N', 'vr_fetch', '-l', select_resource(resources), '-l',
                    'walltime=' + resources['walltime'], '-j', 'oe', '-o', str(log)],
                   input=script, text=True, check=True)
    return 0
