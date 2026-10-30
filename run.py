#!/usr/bin/env python3
"""Launch the standalone app. Python 3.10+; no third-party packages required."""
import argparse
import os
import sys
import threading
import webbrowser
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def load_env():
    path=ROOT/'.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            line=line.strip()
            if line and not line.startswith('#') and '=' in line:
                k,v=line.split('=',1);os.environ.setdefault(k.strip(),v.strip().strip('"\''))

def main():
    if sys.version_info<(3,10):raise SystemExit('需要 Python 3.10 或更新版本。')
    load_env()
    parser=argparse.ArgumentParser(description='ExpertFlow · 本地专家作业平台')
    parser.add_argument('--mode',choices=['demo','local'],default='demo')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--data-dir',type=Path)
    parser.add_argument('--open',action='store_true',help='自动打开浏览器')
    parser.add_argument('--container',action='store_true',help='仅 Docker 内使用，宿主端口必须映射到 127.0.0.1')
    args=parser.parse_args()
    if args.container and os.environ.get('EXPERTFLOW_CONTAINER')!='1':
        raise SystemExit('--container 仅允许在附带 Docker 配置中使用。')
    from expertflow.service import Service,DEMO_PASSWORD
    from expertflow.server import Server
    data=args.data_dir or ROOT/'data'/args.mode
    service=Service(data,args.mode)
    try:server=Server(('0.0.0.0' if args.container else '127.0.0.1',args.port),service)
    except OSError as exc:raise SystemExit(f'端口 {args.port} 无法使用：{exc}。用 --port 8766 更换。')
    url=f'http://127.0.0.1:{args.port}'
    print(f'\nExpertFlow 2.0.0\n地址: {url}\n模式: {args.mode}\n数据: {data.resolve()}\n',flush=True)
    if args.mode=='demo':print(f'演示账号可在登录页直接选择。统一密码: {DEMO_PASSWORD}\n所有种子数据为合成，不会发起真实付款。',flush=True)
    else:print(f'初始账号见: {data.resolve()}/bootstrap-credentials.txt',flush=True)
    print('本地单实例应用；未通过公网生产部署验收。按 Ctrl+C 停止。\n',flush=True)
    stop=threading.Event()
    def pump():
        while not stop.wait(1):
            try:service.pump_jobs()
            except Exception:pass
    threading.Thread(target=pump,daemon=True).start()
    if args.open:threading.Timer(0.7,lambda:webbrowser.open(url)).start()
    try:server.serve_forever()
    except KeyboardInterrupt:print('\n已停止，数据已保存。')
    finally:stop.set();server.server_close()

if __name__=='__main__':main()
