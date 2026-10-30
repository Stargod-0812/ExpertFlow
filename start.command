#!/usr/bin/env bash
cd "$(dirname "$0")"
bash start.sh "$@"
code=$?
if [ "$code" -ne 0 ]; then printf '\n启动失败，按回车退出。'; read -r _; fi
exit "$code"
