"""EVS dependency and provenance checks shared by verification families."""
import hashlib
from pathlib import Path
import re
import subprocess


def evs_revision(root):
    """Return the EVS commit only for a Git checkout rooted at root.

    An extracted source tree nested inside another Git repository must not
    inherit the enclosing repository's revision.
    """
    root = Path(root).resolve()
    if not (root / '.git').exists():
        return None
    try:
        return subprocess.check_output(
            ['git', '-C', str(root), 'rev-parse', 'HEAD'],
            text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def wcoss2_dependencies(setup, step='stats'):
    # Other machine adapters may use a preloaded environment, so do not
    # require the WCOSS2 module layout for every external EVS tree.
    if setup and Path(setup).name == 'wcoss2_env.sh':
        return ['versions/run.ver', f'dev/modulefiles/cam/cam_{step}.sh']
    return []


def environment_issues(task):
    """Check the declared site configuration, without loading modules."""
    issues = []
    if 'env_setup' in task:
        setup = task['env_setup']
        if not setup:
            issues.append('No machine environment setup script configured')
        elif not Path(setup).is_file():
            issues.append(f'Environment setup script missing: {setup}')
    if 'fix_root' in task:
        root = task['fix_root']
        if not root:
            issues.append('No EVS fix directory configured')
        elif not Path(root).is_dir():
            issues.append(f'EVS fix directory missing: {root}')
        # SSPF forecast-only preparation does not need verification masks.
        elif not (task.get('verification_case') == 'severe'
                  and not task.get('severe_products')) and not (Path(root) / 'masks').is_dir():
            issues.append(f'EVS masks directory missing: {root}/masks')
    return issues


def missing_dependencies(task):
    root = Path(task['evs_root'])
    return [name for name in dict.fromkeys(task['required_evs_files'])
            if not (root / name).is_file()]


def provenance(task):
    root = Path(task['evs_root'])
    deps = dict.fromkeys(task['required_evs_files'])
    versions = {}
    version_file = root / 'versions/run.ver'
    if version_file.is_file():
        for key, value in re.findall(
                r'^export\s+(met_ver|metplus_ver|bufr_ver|wgrib2_ver)\s*=\s*([^\s#]+)',
                version_file.read_text(), re.MULTILINE):
            versions[key] = value.strip("'\"")
    return {
        'evs_git_sha': evs_revision(root),
        'evs_fingerprints': {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                             for name in deps},
        'evs_declared_versions': versions,
    }


def verify_staged_dependencies(task):
    """Fail before MET if the previously recorded EVS dependencies changed."""
    root = Path(task['evs_root'])
    changed = []
    for name, expected in task.get('evs_fingerprints', {}).items():
        path = root / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            changed.append(name)
    expected_revision = task.get('evs_git_sha')
    if expected_revision and evs_revision(root) != expected_revision:
        changed.append('EVS Git revision')
    if changed:
        raise RuntimeError('EVS changed after staging: ' + ', '.join(changed)
                           + '. Restore the staged EVS revision/files before resubmitting, '
                           'or use a new experiment name.')
