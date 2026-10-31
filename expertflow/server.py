"""Loopback-only local HTTP server with same-origin session and CSRF checks."""
from __future__ import annotations
import csv
import hashlib
import io
import json
import mimetypes
import re
import sqlite3
import traceback
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from .db import dumps
from .security import Problem,require,role
from .service import Service,DEMO_USERS,DOMAINS,TASK_TYPES

WEB=Path(__file__).resolve().parent.parent/'web'

class Server(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,address,service):
        self.service=service
        super().__init__(address,Handler)

class Handler(BaseHTTPRequestHandler):
    server_version='ExpertFlow/1.0'
    protocol_version='HTTP/1.0'
    def log_message(self,fmt,*args):
        # Avoid logging cookies, request body or passwords.
        if self.path not in ('/api/health','/favicon.ico'):super().log_message(fmt,*args)

    def do_GET(self):self.handle_request('GET')
    def do_POST(self):self.handle_request('POST')
    def do_PATCH(self):self.handle_request('PATCH')
    def do_HEAD(self):self.handle_request('HEAD')

    def respond(self,status,content,mime='application/json; charset=utf-8',headers=None):
        if isinstance(content,(dict,list)):content=dumps(content).encode()
        elif isinstance(content,str):content=content.encode()
        self.send_response(status)
        self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(content)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for key,value in (headers or {}).items():self.send_header(key,value)
        self.end_headers()
        if self.command!='HEAD':
            try:self.wfile.write(content)
            except (BrokenPipeError,ConnectionResetError):pass

    def handle_request(self,method):
        try:
            host=self.headers.get('Host','')
            # DNS rebinding defence. No wildcard hosts, proxies or public exposure.
            parsed_host=urllib.parse.urlsplit('http://'+host)
            require(parsed_host.hostname in ('127.0.0.1','localhost','::1'),'仅接受本地 Host',403)
            expected_port=self.server.server_address[1]
            # Docker maps the same default port; other mappings must retain Host.
            require((parsed_host.port or 80)==expected_port,'Host 端口不匹配',403)
            origin=self.headers.get('Origin')
            if origin:
                require(origin in ('http://'+host,'https://'+host),'跨站请求被拒绝',403)
            require(self.headers.get('Sec-Fetch-Site') not in ('cross-site',),'跨站请求被拒绝',403)
            path=urllib.parse.urlsplit(self.path).path
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if not path.startswith('/api/'):
                require(method in ('GET','HEAD'),'不支持此方法',405)
                target='index.html' if path in ('/','/index.html') else path.lstrip('/')
                # 静态白名单：入口文件 + js/ 下按业务域拆分的 ES 模块。
                # 模块路径段只允许 [a-z0-9-]，不含点号，天然排除 '..' 目录穿越。
                is_module=re.fullmatch(r'js(/[a-z0-9-]+)*\.js',target) is not None
                file=WEB/target
                require((target in ('index.html','app.js','style.css','icon.svg') or is_module) and file.is_file(),'文件不存在',404)
                self.respond(200,file.read_bytes(),mimetypes.guess_type(file.name)[0] or 'application/octet-stream');return
            data={}
            if method in ('POST','PATCH'):
                require(self.headers.get('Content-Type','').split(';')[0]=='application/json','API 写入须使用 application/json',415)
                try:length=int(self.headers.get('Content-Length','0'))
                except ValueError:raise Problem(400,'Content-Length 无效')
                require(0<length<=12*1024*1024,'请求体为空或超过 12 MB',413)
                try:data=json.loads(self.rfile.read(length),parse_constant=lambda value:(_ for _ in ()).throw(ValueError('不接受非有限数值')))
                except (ValueError,UnicodeDecodeError):raise Problem(400,'JSON 解析失败')
                require(isinstance(data,dict),'请求体必须为 JSON 对象')
            s=self.server.service
            if path=='/api/health':self.respond(200,{'status':'ok','version':'1.0.0','productionReady':False});return
            if path=='/api/bootstrap' and method=='GET':
                self.respond(200,{'mode':s.mode,'domains':DOMAINS,'task_types':TASK_TYPES,'version':'1.0.0',
                   'demo_accounts':[{'id':i,'name':n,'email':e,'role':r} for i,n,e,r in DEMO_USERS] if s.mode=='demo' else []});return
            jar=cookies.SimpleCookie()
            try:jar.load(self.headers.get('Cookie',''))
            except cookies.CookieError:pass
            token=jar['ef_session'].value if 'ef_session' in jar else ''
            user,csrf=s.authenticate(token)
            if method=='POST' and path in ('/api/auth/login','/api/auth/demo','/api/auth/register'):
                if path.endswith('/login'):res=s.auth_login(data,self.client_address[0])
                elif path.endswith('/demo'):res=s.auth_demo(data)
                else:res=s.register(data)
                self.respond(200,{'csrf':res['csrf']},'application/json; charset=utf-8',
                             {'Set-Cookie':f"ef_session={res['token']}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"});return
            require(user is not None,'请先登录',401)
            if method in ('POST','PATCH'):
                require(self.headers.get('X-CSRF-Token')==csrf,'CSRF 校验失败，请刷新页面',403)
            if path=='/api/me' and method=='GET':result={'user':user,'csrf':csrf}
            elif path=='/api/auth/logout' and method=='POST':
                s.logout(user,token);self.respond(200,{'ok':True},headers={'Set-Cookie':'ef_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0'});return
            elif path=='/api/auth/password' and method=='POST':result=s.change_password(user,data)
            elif path=='/api/dashboard' and method=='GET':result=s.dashboard(user)
            elif path=='/api/projects' and method=='GET':result=s.projects(user)
            elif path=='/api/projects' and method=='POST':result=s.create_project(user,data)
            elif re.fullmatch(r'/api/projects/[^/]+',path) and method=='GET':result=s.project_detail(user,path.split('/')[3])
            elif re.fullmatch(r'/api/projects/[^/]+/(config|status|tasks|assign|aggregate)',path) and method=='POST':
                ident,action=path.split('/')[3:5]
                if action=='config':result=s.update_config(user,ident,data)
                elif action=='status':result=s.project_status(user,ident,data)
                elif action=='tasks':result=s.import_tasks(user,ident,data)
                elif action=='assign':result=s.assign(user,ident,data)
                else:result=s.project_aggregate(user,ident,data.get('backend','auto'))
            elif re.fullmatch(r'/api/projects/[^/]+/export',path) and method=='GET':
                fmt=query.get('format',['jsonl'])[0];ident=path.split('/')[3]
                content=s.export_data(user,ident,fmt)
                self.respond(200,content,'application/x-ndjson; charset=utf-8',{'Content-Disposition':f'attachment; filename="expertflow-{ident}-{fmt}.jsonl"'});return
            elif path=='/api/tasks/available' and method=='GET':result=s.available(user)
            elif re.fullmatch(r'/api/tasks/[^/]+',path) and method=='GET':result=s.task_detail(user,path.split('/')[3])
            elif re.fullmatch(r'/api/tasks/[^/]+/(claim|adjudicate)',path) and method=='POST':
                ident,action=path.split('/')[3:5];result=s.claim(user,ident) if action=='claim' else s.adjudicate(user,ident,data)
            elif path=='/api/assignments' and method=='GET':result=s.assignments(user)
            elif re.fullmatch(r'/api/assignments/[^/]+/(draft|submit|release|reclaim)',path) and method=='POST':
                ident,action=path.split('/')[3:5]
                result=s.draft(user,ident,data) if action=='draft' else s.submit(user,ident,data) if action=='submit' else s.reclaim(user,ident,data) if action=='reclaim' else s.release(user,ident)
            elif path=='/api/reviews' and method=='GET':result=s.review_queue(user)
            elif re.fullmatch(r'/api/submissions/[^/]+/(review|appeal)',path) and method=='POST':
                ident,action=path.split('/')[3:5];result=s.review(user,ident,data) if action=='review' else s.appeal(user,ident,data)
            elif re.fullmatch(r'/api/appeals/[^/]+/resolve',path) and method=='POST':result=s.resolve_appeal(user,path.split('/')[3],data)
            elif path=='/api/experts' and method=='GET':result=s.experts(user)
            elif path=='/api/users' and method=='POST':result=s.create_user(user,data)
            elif re.fullmatch(r'/api/users/[^/]+/status',path) and method=='POST':result=s.user_status(user,path.split('/')[3],data)
            elif re.fullmatch(r'/api/applications/[^/]+/review',path) and method=='POST':result=s.application_review(user,path.split('/')[3],data)
            elif path=='/api/qualification' and method=='GET':result=s.qualification(user)
            elif path=='/api/qualification' and method=='POST':result=s.take_exam(user,data)
            elif path=='/api/ledger' and method=='GET':result=s.ledger(user)
            elif path=='/api/payouts' and method=='POST':result=s.create_batch(user,data)
            elif re.fullmatch(r'/api/payouts/[^/]+/(confirm|cancel)',path) and method=='POST':
                ident,action=path.split('/')[3:5];result=s.confirm_batch(user,ident,data) if action=='confirm' else s.cancel_batch(user,ident)
            elif path=='/api/payouts/export' and method=='GET':
                role(user,'admin','finance');ledger=s.ledger(user);output=io.StringIO();writer=csv.writer(output)
                writer.writerow(['ledger_id','expert','project','amount_CNY','status','batch_id'])
                def safe(v):
                    v=str(v or '');return "'"+v if v.lstrip().startswith(('=','+','-','@')) else v
                for e in ledger['entries']:writer.writerow([safe(e[k]) for k in ('id','expert_name','project_name')]+[f"{e['amount_cents']/100:.2f}",e['status'],safe(e['batch_id'])])
                self.respond(200,'\ufeff'+output.getvalue(),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="expertflow-ledger.csv"'});return
            elif path=='/api/analytics' and method=='GET':result=s.analytics(user)
            elif path=='/api/audit' and method=='GET':result=s.audit_log(user)
            elif path=='/api/audit/verify' and method=='GET':result=s.audit_log(user,True)
            elif path=='/api/feedback' and method=='GET':result=s.feedback(user)
            elif path=='/api/feedback' and method=='POST':result=s.feedback(user,data)
            elif re.fullmatch(r'/api/feedback/[^/]+',path) and method=='PATCH':result=s.feedback(user,data,path.split('/')[3])
            elif path=='/api/experiments' and method=='GET':result=s.experiments(user)
            elif path=='/api/experiments' and method=='POST':result=s.create_experiment(user,data)
            elif path=='/api/attachments' and method=='POST':result=s.upload(user,data)
            elif re.fullmatch(r'/api/attachments/[^/]+',path) and method=='GET':
                meta,content=s.attachment(user,path.split('/')[3]);self.respond(200,content,meta['mime']);return
            elif path=='/api/integrations' and method=='GET':result=s.integrations(user)
            elif path=='/api/integrations/sync' and method=='POST':result=s.sync_integrations(user)
            else:raise Problem(404,'接口不存在或方法不支持')
            self.respond(200,result)
        except Problem as exc:self.respond(exc.status,{'error':exc.message,'code':exc.code})
        except (sqlite3.IntegrityError,ValueError,TypeError,KeyError) as exc:
            traceback.print_exc();self.respond(400,{'error':'输入或状态不符合约束，请检查字段并刷新重试。','code':'validation_error'})
        except Exception:
            traceback.print_exc();self.respond(500,{'error':'服务内部错误。请查看启动终端日志；本次事务已回滚。','code':'internal_error'})
