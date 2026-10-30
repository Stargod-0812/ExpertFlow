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
    server_version='ExpertFlow/2.0'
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
                require(target in ('index.html','app.js','style.css','icon.svg'),'文件不存在',404)
                file=WEB/target;self.respond(200,file.read_bytes(),mimetypes.guess_type(file.name)[0] or 'application/octet-stream');return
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
            if path=='/api/health':self.respond(200,s.health_payload());return
            if path=='/api/bootstrap' and method=='GET':
                self.respond(200,{'mode':s.mode,'domains':DOMAINS,'task_types':TASK_TYPES,'version':'2.0.0',
                   'productionReady':False,'screens':37,
                   'demo_accounts':[{'id':i,'name':n,'email':e,'role':r} for i,n,e,r in DEMO_USERS] if s.mode=='demo' else []});return
            if path=='/api/auth/reset' and method=='POST':self.respond(200,s.request_password_reset(data));return
            if path=='/api/recruitment/public' and method=='GET':self.respond(200,s.recruitment_list(public=True));return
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
            idem=self.headers.get('Idempotency-Key') if method in ('POST','PATCH') else ''
            if idem:
                prev=s.read_receipt(user,idem,data)
                if prev is not None:self.respond(200,prev);return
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
            elif path=='/api/notifications' and method=='GET':result=s.notifications(user)
            elif re.fullmatch(r'/api/notifications/[^/]+/read',path) and method=='POST':result=s.notifications(user,{'read':True},path.split('/')[3])
            elif path=='/api/jobs' and method=='GET':result=s.jobs(user)
            elif path=='/api/jobs' and method=='POST':result=s.enqueue_job(user,data)
            elif path=='/api/jobs/pump' and method=='POST':
                role(user,'admin');result=s.pump_jobs()
            elif re.fullmatch(r'/api/jobs/[^/]+',path) and method=='GET':result=s.jobs(user,path.split('/')[3])
            elif re.fullmatch(r'/api/jobs/[^/]+/(cancel|retry)',path) and method=='POST':
                ident,action=path.split('/')[3:5];result=s.job_command(user,ident,action)
            elif re.fullmatch(r'/api/projects/[^/]+/import-preview',path) and method=='POST':result=s.preview_import(user,path.split('/')[3],data)
            elif re.fullmatch(r'/api/projects/[^/]+/tasks-page',path) and method=='GET':
                ident=path.split('/')[3]
                result=s.task_page(user,ident,int(query.get('cursor',['0'])[0] or 0),int(query.get('limit',['50'])[0] or 50))
            elif re.fullmatch(r'/api/projects/[^/]+/datasets',path) and method=='GET':result=s.datasets(user,path.split('/')[3])
            elif re.fullmatch(r'/api/projects/[^/]+/datasets',path) and method=='POST':result=s.freeze_dataset(user,path.split('/')[3],data)
            elif re.fullmatch(r'/api/datasets/[^/]+/revoke',path) and method=='POST':result=s.revoke_dataset(user,path.split('/')[3],data)
            elif re.fullmatch(r'/api/datasets/[^/]+/download',path) and method=='GET':
                payload=s.dataset_download(user,path.split('/')[3])
                self.respond(200,payload['body'],'application/x-ndjson; charset=utf-8',{'Content-Disposition':f'attachment; filename="{payload["filename"]}"'})
                return
            elif re.fullmatch(r'/api/tasks/[^/]+/(quarantine|restore|cancel)',path) and method=='POST':
                ident,action=path.split('/')[3:5]
                result=s.quarantine_task(user,ident,data) if action=='quarantine' else s.restore_task(user,ident,data) if action=='restore' else s.cancel_task(user,ident,data)
            elif re.fullmatch(r'/api/assignments/[^/]+/drafts',path) and method=='GET':result=s.draft_history(user,path.split('/')[3])
            elif path=='/api/ledger/adjustments' and method=='GET':result=s.list_adjustments(user)
            elif path=='/api/ledger/adjustments' and method=='POST':result=s.request_adjustment(user,data)
            elif re.fullmatch(r'/api/ledger/adjustments/[^/]+',path) and method=='POST':result=s.approve_adjustment(user,path.split('/')[4],data)
            elif path=='/api/recruitment' and method=='GET':result=s.recruitment_list(user)
            elif path=='/api/recruitment' and method=='POST':result=s.save_recruitment(user,data)
            elif re.fullmatch(r'/api/recruitment/[^/]+',path) and method=='POST':result=s.save_recruitment(user,data,path.split('/')[3])
            elif path=='/api/reference-library' and method=='GET':result=s.reference_library(user)
            elif path=='/api/assist' and method=='POST':result=s.assist_disabled(user)
            elif path=='/api/ops/backup' and method=='POST':
                role(user,'admin');dest=s.data_dir/'backups'/f'manual-{int(__import__("time").time())}.sqlite3';s.db.backup(dest);result={'ok':True,'path':dest.name,'note':'已在数据目录创建备份，未覆盖现有库。'}
            elif re.fullmatch(r'/api/projects/[^/]+/clone',path) and method=='POST':result=s.clone_project(user,path.split('/')[3])
            elif re.fullmatch(r'/api/assignments/[^/]+/renew',path) and method=='POST':result=s.renew_lease(user,path.split('/')[3])
            elif re.fullmatch(r'/api/appeals/[^/]+/withdraw',path) and method=='POST':result=s.withdraw_appeal(user,path.split('/')[3])
            elif re.fullmatch(r'/api/ledger/adjustments/[^/]+/appeal',path) and method=='POST':result=s.appeal_adjustment(user,path.split('/')[4],data)
            elif re.fullmatch(r'/api/ledger/adjustments/[^/]+/resolve-appeal',path) and method=='POST':result=s.resolve_adjustment_appeal(user,path.split('/')[4],data)
            elif path=='/api/audit/export' and method=='GET':
                role(user,'admin');self.respond(200,s.audit_export(user),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="expertflow-audit.csv"'});return
            elif re.fullmatch(r'/api/assignments/[^/]+/recover',path) and method=='POST':result=s.recover_assignment(user,path.split('/')[3],data)
            elif re.fullmatch(r'/api/projects/[^/]+/rules-diff',path) and method=='GET':result=s.rules_diff(user,path.split('/')[3],query.get('from',['1'])[0],query.get('to',[query.get('from',['1'])[0]])[0])
            elif re.fullmatch(r'/api/projects/[^/]+/import-sample',path) and method=='GET':result=s.import_sample(user,path.split('/')[3])
            elif re.fullmatch(r'/api/projects/[^/]+/import-cancel',path) and method=='POST':result=s.import_cancel(user,path.split('/')[3])
            elif path=='/api/ledger/export' and method=='GET':
                exported=s.ledger_export(user,query.get('from',[None])[0],query.get('to',[None])[0])
                self.respond(200,exported['body'],'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="expertflow-my-ledger.csv"'});return
            elif re.fullmatch(r'/api/ledger/entries/[^/]+',path) and method=='GET':result=s.ledger_detail(user,path.split('/')[4])
            elif re.fullmatch(r'/api/feedback/[^/]+/reopen',path) and method=='POST':result=s.reopen_feedback(user,path.split('/')[3],data)
            elif path=='/api/experiments/compare' and method=='POST':result=s.compare_experiments(user,data)
            elif re.fullmatch(r'/api/experiments/[^/]+/feedback',path) and method=='POST':result=s.eval_to_feedback(user,dict(data,experiment_id=path.split('/')[3]))
            elif re.fullmatch(r'/api/payouts/[^/]+/dispute',path) and method=='POST':result=s.dispute_batch(user,path.split('/')[3],data)
            elif re.fullmatch(r'/api/payouts/[^/]+/reconcile',path) and method=='POST':result=s.reconcile_batch(user,path.split('/')[3],data)
            elif path=='/api/ops/backups' and method=='GET':result=s.list_backups(user)
            elif path=='/api/ops/restore-validate' and method=='POST':result=s.restore_validate(user,data)
            elif re.fullmatch(r'/api/projects/[^/]+/import-errors',path) and method=='POST':result=s.import_error_report(user,path.split('/')[3],data)
            else:raise Problem(404,'接口不存在或方法不支持')
            if idem:s.save_receipt(user,idem,data,result)
            self.respond(200,result)
        except Problem as exc:self.respond(exc.status,{'error':exc.message,'code':exc.code})
        except (sqlite3.IntegrityError,ValueError,TypeError,KeyError) as exc:
            traceback.print_exc();self.respond(400,{'error':'输入或状态不符合约束，请检查字段并刷新重试。','code':'validation_error'})
        except Exception:
            traceback.print_exc();self.respond(500,{'error':'服务内部错误。请查看启动终端日志；本次事务已回滚。','code':'internal_error'})
