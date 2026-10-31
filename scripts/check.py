#!/usr/bin/env python3
"""Portable preflight + standard-library regression suite; never edits workspace data."""
import compileall,platform,shutil,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
print('Python:',platform.python_version(),'Platform:',platform.platform())
if sys.version_info<(3,10):raise SystemExit('Python 3.10+ required')
if not compileall.compile_dir(str(ROOT/'expertflow'),quiet=1):raise SystemExit(1)
node=shutil.which('node')
if node:
    # 前端按业务域拆为 js/ 下的 ES 模块，逐一做语法检查。
    for js in sorted((ROOT/'web/js').rglob('*.js')):subprocess.run([node,'--check',str(js)],check=True)
else:print('Node not installed: JS parser check skipped; not needed to run the application.')
raise SystemExit(subprocess.call([sys.executable,'-m','unittest','discover','-s','tests','-v'],cwd=ROOT))
