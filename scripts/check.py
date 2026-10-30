#!/usr/bin/env python3
"""Portable preflight + standard-library regression suite; never edits workspace data."""
import compileall,platform,shutil,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
print('Python:',platform.python_version(),'Platform:',platform.platform())
if sys.version_info<(3,10):raise SystemExit('Python 3.10+ required')
if not compileall.compile_dir(str(ROOT/'expertflow'),quiet=1):raise SystemExit(1)
node=shutil.which('node')
if node:subprocess.run([node,'--check',str(ROOT/'web/app.js')],check=True)
else:print('Node not installed: JS parser check skipped; not needed to run the application.')
raise SystemExit(subprocess.call([sys.executable,'-m','unittest','discover','-s','tests','-v'],cwd=ROOT))
