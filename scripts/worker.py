#!/usr/bin/env python3
"""Process jobs already stored in the local SQLite queue.

This worker only opens the data directory and calls Service.pump_jobs().
It does not contact the network and does not print credentials or job bodies.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from expertflow.service import Service


def main(argv=None):
    parser = argparse.ArgumentParser(description='处理 ExpertFlow 数据库队列中的后台作业。')
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--mode', choices=['demo', 'local'], default='demo')
    parser.add_argument('--once', action='store_true', help='只处理一轮后退出')
    args = parser.parse_args(argv)
    service = Service(args.data_dir, args.mode)
    if args.once:
        result = service.pump_jobs()
        print(json.dumps(_public_result(result), ensure_ascii=False), flush=True)
        return 0
    try:
        while True:
            service.pump_jobs()
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


def _public_result(result):
    """Keep stdout to job id and status. Never echo payload, result, or errors."""
    processed = []
    for item in (result or {}).get('processed') or []:
        if not isinstance(item, dict):
            continue
        processed.append({'id': item.get('id'), 'status': item.get('status')})
    return {'processed': processed}


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
