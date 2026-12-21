"""Lightweight runtime inventory, using only the standard library."""
import platform
import sys


def runtime_versions():
    from importlib import metadata
    versions = {}
    for name in ('numpy', 'pandas', 'matplotlib', 'PyYAML', 'metcalcpy'):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
    return dict(python=platform.python_version(), executable=sys.executable,
                packages=versions)
