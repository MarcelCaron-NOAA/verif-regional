"""Small source snapshots and input identities for reproducible job attempts."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from ush import job_control as jc


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_files(root):
    for directory in ('drivers', 'ush', 'scripts', 'parm'):
        for path in sorted((root / directory).rglob('*')):
            relative = path.relative_to(root)
            if any(part.startswith('.') or part in ('__pycache__', 'examples') for part in relative.parts):
                continue
            if path.is_file() and path.suffix in ('.py', '.sh', '.yaml', '.yml', '.json', '.conf'):
                yield relative, path


def revision(root):
    try:
        return subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                                       text=True, stderr=subprocess.DEVNULL).strip() if (root / '.git').exists() else None
    except (OSError, subprocess.CalledProcessError):
        return None


def snapshot(root, jobs):
    """Store one content-addressed wrapper copy per experiment/code revision.

    No EVS source, forecast files, dependencies or bytecode are copied. Read
    file bytes once so staging hashes and the saved bytes cannot disagree.
    """
    root = Path(root).resolve()
    source = Path(jobs) / 'source'
    data = {str(relative): (path.read_bytes(), path.stat().st_mode)
            for relative, path in source_files(root)}
    hashes = {name: sha(value[0]) for name, value in data.items()}
    metadata = {'git_sha': revision(root), 'files': hashes}
    digest = sha(json.dumps(metadata, sort_keys=True).encode())
    destination = (source / digest).resolve()
    with jc.lock(source):
        if not destination.exists():
            temp = Path(tempfile.mkdtemp(prefix='.source-', dir=str(source)))
            try:
                for name, (contents, mode) in data.items():
                    path = temp / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(contents)
                    path.chmod(0o444 | (mode & 0o111))
                jc.atomic_json(temp / 'source.json', metadata)
                (temp / 'source.json').chmod(0o444)
                os.rename(temp, destination)
            finally:
                if temp.exists():
                    shutil.rmtree(temp)
        record = dict(metadata, root=str(destination), digest=digest)
        verify_snapshot(record)
    return record


def verify_snapshot(record):
    root = Path(record['root'])
    metadata = {k: record[k] for k in ('git_sha', 'files')}
    if sha(json.dumps(metadata, sort_keys=True).encode()) != record['digest']:
        raise RuntimeError('Invalid wrapper source snapshot fingerprint')
    actual = {str(relative): sha(path.read_bytes()) for relative, path in source_files(root)}
    if actual != record['files']:
        raise RuntimeError(f'Wrapper source snapshot changed or is incomplete: {root}')


def setup_path(setup, source_root, bundle):
    """Use saved machine setup when it lives in the wrapper tree."""
    if not setup:
        return setup
    setup = Path(setup).resolve()
    try:
        relative = str(setup.relative_to(Path(source_root).resolve()))
    except ValueError:
        relative = None
    if relative in bundle['files']:
        return str(Path(bundle['root']) / relative)
    return str(setup)


def identity(path):
    path = Path(path).resolve(strict=True)
    st = path.stat()
    if not path.is_file() or not st.st_size:
        raise ValueError(f'Missing or empty input: {path}')
    return dict(path=str(path), size=st.st_size, mtime_ns=st.st_mtime_ns)


def staged_inputs(work):
    """Fingerprint staged input links by resolved path, size and mtime."""
    directory = Path(work) / 'input'
    return [dict(identity(p), staged=str(p.relative_to(directory)))
            for p in sorted(directory.rglob('*')) if p.is_symlink()]


def verify_inputs(work, inputs):
    for item in inputs:
        try:
            actual = identity(Path(work) / 'input' / item['staged'])
        except (OSError, ValueError) as exc:
            raise RuntimeError(f'Staged input lost: {item["path"]}') from exc
        if actual != {k: v for k, v in item.items() if k != 'staged'}:
            raise RuntimeError(f'Staged input changed: {item["path"]}; restage before execution')


def verify_sources(inputs):
    for item in inputs:
        try:
            actual = identity(item['path'])
        except (OSError, ValueError) as exc:
            raise RuntimeError(f'Staged input lost during execution: {item["path"]}') from exc
        if actual != {k: v for k, v in item.items() if k != 'staged'}:
            raise RuntimeError(f'Staged input changed during execution: {item["path"]}')


def setup_record(path):
    return dict(identity(path), sha256=sha(Path(path).read_bytes())) if path else None


def verify_setup(record):
    if record and setup_record(record['path']) != record:
        raise RuntimeError(f'Machine setup script changed: {record["path"]}')
