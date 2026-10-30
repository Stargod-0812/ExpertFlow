#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1; then PYTHON=python3
elif command -v python >/dev/null 2>&1; then PYTHON=python
else echo '需要 Python 3.10+。安装后重新运行此脚本。'; exit 1
fi
exec "$PYTHON" run.py --open "$@"
