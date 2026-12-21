"""Durable attempt records, conservative PBS reconciliation and publication.

Only the short control operations take a filesystem lock. Scientific work runs
outside it in a unique scratch directory. Published generations are immutable.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile

import yaml


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(Path(path).read_text())


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(text)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def atomic_json(path, obj):
    atomic_text(path, json.dumps(obj, indent=2, default=str) + '\n')


def atomic_yaml(path, obj):
    atomic_text(path, yaml.safe_dump(obj, sort_keys=False))


@contextmanager
def lock(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # A persistent lock inode, not a lock directory that becomes stale on kill.
    with (directory / '.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def science(cfg):
    """Execution controls may change between attempts, scientific settings may not."""
    return json.loads(json.dumps({k:v for k,v in cfg.items() if k not in ('resources','scratch','output')},default=str))


def experiment(out, kind, identity, configuration=None):
    """Check (or initialize) request ownership. Never adopt untracked output."""
    out = Path(out)
    jobs = out / 'jobs'
    record = jobs / 'request.json'
    if record.is_file():
        old = read_json(record)
        if old != {'kind':kind, 'identity':identity}:
            raise ValueError(f'Experiment {out} has a different scientific configuration or job type. Choose a new name.')
    elif (out.exists() and any(p.name != 'jobs' for p in out.iterdir())) or (jobs.is_dir() and any(p.name != '.lock' for p in jobs.iterdir())):
        raise ValueError(f'Existing untracked/legacy experiment: {out}. Choose a new name; old output is not overwritten.')
    if kind == 'plot' and (out.parent/(out.name+'.submission')).exists():
        raise ValueError(f'Existing legacy plot submission: {out.name}.submission. Choose a new name.')
    if configuration is not None:
        with lock(jobs):
            if record.exists():
                experiment(out, kind, identity)
            else:
                experiment(out, kind, identity)
                atomic_json(record, {'kind':kind,'identity':identity})
            atomic_yaml(jobs/'configuration.yaml', configuration)


def status_record(jobs):
    path = Path(jobs) / 'status.json'
    return read_json(path) if path.exists() else {'state':'not_submitted'}


def published(jobs):
    path = Path(jobs) / 'manifest.json'
    return read_json(path) if path.exists() else {}


def record(jobs, value, **updates):
    value = dict(value, **updates, updated_at=now())
    jobs = Path(jobs)
    if value.get('attempt'):
        atomic_json(jobs/'attempts'/value['attempt']/'status.json', value)
    atomic_json(jobs/'status.json', value)
    return value


def scheduler_state(job_id):
    """Only a confirmed terminal record permits a retry; purged IDs are unknown."""
    for option in (['-x','-f'], ['-f']):
        try:
            result = subprocess.run(['qstat', *option, job_id], capture_output=True,
                                    text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return 'unknown'
        if result.returncode:
            continue
        match = re.search(r'^\s*job_state\s*=\s*(\w+)', result.stdout, re.M)
        if not match:
            continue
        state = match[1]
        if state in ('Q','H','W','T','S'):
            return 'queued'
        if state in ('R','E','B'):
            return 'running'
        if state in ('F','C','X'):
            # No committed publication even though PBS confirms termination.
            code = re.search(r'^\s*Exit_status\s*=\s*(-?\d+)', result.stdout, re.M)
            return 'failed' if code and int(code[1]) else 'interrupted'
    return 'unknown'


def state(jobs, query=False):
    value = status_record(jobs)
    current = value['state']
    # Publication is the commit marker, even if the process died during cleanup.
    if value.get('attempt') and published(jobs).get('attempt') == value['attempt']:
        return 'completed'
    if current=='completed':
        return 'unknown'  # status alone is not a publication record
    if current in ('submitted','running','submitting','unknown') and query:
        if value.get('job_id'):
            return scheduler_state(value['job_id'])
        if current == 'running' and value.get('host') == socket.gethostname() and value.get('pid'):
            try:
                os.kill(value['pid'], 0)
            except ProcessLookupError:
                return 'interrupted'
            except OSError:
                return 'unknown'
            return 'running'
        return 'unknown'
    return current


def refresh(jobs):
    # Called under the short control lock. Cache confirmed terminal scheduler
    # states so PBS history expiry cannot erase the ability to retry.
    current = state(jobs, query=True)
    value = status_record(jobs)
    if current in ('failed','interrupted') and value['state'] not in ('failed','interrupted'):
        record(jobs,value,state=current,finished_at=now(),error='PBS or local process terminated before publication')
    return current


def eligible(current, force=False):
    return current in ('not_submitted','staged','failed','interrupted') or (force and current=='completed')


def reserve(jobs, scratch_root, work_key, force=False, current=None):
    """Call under lock; caller stages and creates the script before releasing it."""
    jobs = Path(jobs)
    current = refresh(jobs) if current is None else current
    if not eligible(current, force):
        return None, current
    attempts = jobs/'attempts'
    attempts.mkdir(parents=True, exist_ok=True)
    number = max([int(p.name) for p in attempts.iterdir() if p.is_dir() and p.name.isdigit()] or [0])+1
    attempt = f'{number:03d}'
    folder = attempts/attempt
    folder.mkdir()
    # mkdtemp prevents collisions between requests using the same scratch root.
    parent = Path(scratch_root) / work_key
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=attempt+'-', dir=str(parent)))
    result = record(jobs, {'attempt':attempt, 'scratch':str(work), 'created_at':now()}, state='staged')
    return result, current


def submit(jobs, attempt, script):
    """Call under lock; persist intent before contacting PBS."""
    value = status_record(jobs)
    if value.get('attempt') != attempt or value['state'] != 'staged':
        raise RuntimeError(f'Attempt no longer staged: {jobs}/{attempt}')
    value = record(jobs, value, state='submitting')
    try:
        result = subprocess.run(['qsub','-V',str(script)], capture_output=True, text=True)
    except BaseException:
        record(jobs, value, state='unknown')
        raise
    job_id = result.stdout.strip()
    if result.returncode or not re.fullmatch(r'\d+(?:[.][A-Za-z0-9_.-]+)?',job_id):
        # A connection failure might occur after acceptance. Do not guess.
        record(jobs, value, state='unknown', submission_error=result.stderr.strip(), submission_output=job_id)
        raise RuntimeError(f'PBS submission not confirmed: {result.stderr.strip() or job_id}. Check PBS before retrying.')
    record(jobs, value, state='submitted', job_id=job_id, submitted_at=now())
    print(f'Submitted {job_id}\n  Log: {Path(script).parent / "run.log"}')
    return job_id


def start(jobs, attempt):
    with lock(jobs):
        value = status_record(jobs)
        if value.get('attempt') != attempt or value['state'] not in ('staged','submitted'):
            raise RuntimeError(f'Attempt is not authorized to start: {jobs}/attempts/{attempt}')
        if value.get('job_id') and os.environ.get('PBS_JOBID') != value['job_id']:
            raise RuntimeError('Attempt belongs to a different PBS job')
        return record(jobs, value, state='running', host=socket.gethostname(),
                      pid=os.getpid(), job_id=os.environ.get('PBS_JOBID') or value.get('job_id'), started_at=now())


def finish(jobs, attempt, success, error=None):
    with lock(jobs):
        value = status_record(jobs)
        if value.get('attempt') != attempt:
            raise RuntimeError('Attempt was superseded')
        record(jobs, value, state='completed' if success else 'failed', error=error, finished_at=now())


def publish_generation(out, relative, sources):
    """Copy only final artifacts across filesystems, then rename on destination."""
    dest = Path(out)/'.published'/relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise RuntimeError(f'Publication already exists: {dest}')
    temp = Path(tempfile.mkdtemp(prefix='.publishing-',dir=str(dest.parent)))
    try:
        for source, name in sources:
            target = temp/name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not source.is_file() or not source.stat().st_size:
                raise RuntimeError(f'Missing or empty publication artifact: {source}')
            shutil.copy2(str(source), str(target))
        os.rename(temp, dest)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    return dest


def link_output(target, source):
    """Stable human-facing path; an atomic pointer switch, never delete outputs."""
    target, source = Path(target), Path(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not target.is_symlink():
        raise RuntimeError(f'Refusing to overwrite unmanaged output: {target}')
    with tempfile.TemporaryDirectory(prefix='.link-', dir=str(target.parent)) as temp:
        link = Path(temp)/'link'
        link.symlink_to(os.path.relpath(source, target.parent), target_is_directory=True)
        os.replace(link, target)


def clean_scratch(value, keep):
    if not keep:
        work = Path(value['scratch'])
        try:
            shutil.rmtree(work)
        except OSError as exc:
            print(f'WARNING: published successfully; could not remove scratch {work}: {exc}')
    else:
        print(f'Scratch retained: {value["scratch"]}')
