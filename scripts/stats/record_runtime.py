#!/usr/bin/env python3
"""Record the loaded site runtime, rather than the login-node environment."""
from pathlib import Path
import os
import json
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from ush.runtime_info import runtime_versions

if __name__ == '__main__':
    runtime = runtime_versions()
    runtime['environment'] = {name: os.environ[name] for name in
                              ('MET_ROOT', 'METPLUS_PATH', 'bufr_ROOT', 'OMP_NUM_THREADS')
                              if name in os.environ}
    runtime['executables'] = {name: shutil.which(name) for name in
                              ('run_metplus.py', 'wgrib2', 'python3')}
    (Path(sys.argv[1])/'work/runtime.json').write_text(json.dumps(runtime,indent=2)+'\n')
