"""Transactional business rules for expert operations.

The service is deliberately framework-free. Each command owns one SQLite write
transaction; the HTTP layer cannot bypass authorization or state transitions.
"""
from __future__ import annotations
import base64
import csv
import hashlib
import io
import json
import secrets
import statistics
import sqlite3
import time
from collections import Counter
from pathlib import Path
from .db import Database,audit,dumps,verify_audit
from .security import Problem,require,uid,text,integer,role,hash_password,valid_password,email_address,new_session,login
from .quality import EXAMS,flags_for,aggregate,crowdkit_available

DOMAINS={'coding':'软件工程','general':'通用评测','math':'数学与逻辑'}
TASK_TYPES={'preference':'A/B 偏好评测','classification':'分类标注','rubric':'Rubric 评分','text':'SFT 答案撰写'}
DEMO_PASSWORD='ExpertFlow-Demo-2026!'
DEMO_USERS=[('admin','运营管理员','admin@expertflow.local','admin'),
 ('reviewer','质量负责人','reviewer@expertflow.local','reviewer'),
 ('finance','结算负责人','finance@expertflow.local','finance'),
 ('expert1','陈予安','expert1@expertflow.local','expert'),
 ('expert2','林知夏','expert2@expertflow.local','expert'),
 ('expert3','周砚','expert3@expertflow.local','expert'),
 ('applicant','待入驻专家','applicant@expertflow.local','expert')]

def rowdict(row): return dict(row) if row is not None else None

def public_user(r):
    if not r:return None
    return {k:(json.loads(r[k]) if k in ('domains','certified') else r[k])
            for k in ('id','email','name','role','status','domains','certified','bio','created_at')}

def one(c,table,key):
    # Table names are internal constants, never supplied directly by HTTP callers.
    r=c.execute(f'SELECT * FROM {table} WHERE id=?',(key,)).fetchone()
    require(r is not None,'记录不存在',404)
    return dict(r)

def projectdict(r):
    x=dict(r);x['config']=json.loads(x['config']);return x

class Service:
    def __init__(self,data_dir:Path,mode='demo'):
        self.data_dir=Path(data_dir);self.data_dir.mkdir(parents=True,exist_ok=True)
        self.mode=mode;self.db=Database(self.data_dir/'expertflow.sqlite3')
        self.uploads=self.data_dir/'attachments';self.uploads.mkdir(exist_ok=True)
        self._bootstrap()

    def _bootstrap(self):
        with self.db.transaction(True) as c:
            m=c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
            if m:
                require(m[0]==self.mode,'此数据目录属于另一运行模式，请选择独立数据目录')
                require(c.execute("SELECT 1 FROM meta WHERE key='bootstrap_complete'").fetchone(), '初始化曾被中断。请保留此目录供排查，并使用新的 --data-dir 启动。',409)
                return
            c.execute('INSERT INTO meta VALUES(?,?)',('mode',self.mode))
            c.execute('INSERT INTO meta VALUES(?,?)',('instance_id',uid('instance_')))
            if self.mode=='demo':
                pw=hash_password(DEMO_PASSWORD)
                for ident,name,email,r in DEMO_USERS:
                    status='pending' if ident=='applicant' else 'approved'
                    ds=['coding','general','math'] if ident not in ('expert3','applicant') else ['general']
                    c.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)',
                     (ident,email,name,pw,r,status,dumps(ds),dumps(ds if status=='approved' else []),
                      '虚构演示账号。能力标签用于体验流程，不代表实际专业资质。',time.time()))
                c.execute('INSERT INTO applications(id,user_id,statement,created_at) VALUES(?,?,?,?)',
                 ('application_demo','applicant','有内容审核和模型评测经验，希望参与通用评测项目。',time.time()))
            else:
                import os
                password=os.environ.get('EXPERTFLOW_ADMIN_PASSWORD') or secrets.token_urlsafe(18)
                valid_password(password)
                email=email_address(os.environ.get('EXPERTFLOW_ADMIN_EMAIL','admin@expertflow.local'))
                c.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)',
                 ('admin',email,'管理员',hash_password(password),'admin','approved','[]','[]','',time.time()))
                credentials=self.data_dir/'bootstrap-credentials.txt'
                credentials.write_text(f'邮箱: {email}\n首次密码: {password}\n登录后在账号设置修改密码。此文件请妥善保管并删除。\n',encoding='utf-8')
                try:credentials.chmod(0o600)
                except OSError:pass
            audit(c,'system','instance.created','instance',{'mode':self.mode,'productionReady':False})
        if self.mode=='demo':
            from .seed import seed
            seed(self)
        with self.db.transaction(True) as c:
            c.execute("INSERT OR REPLACE INTO meta VALUES('bootstrap_complete','1')")

    def user(self,ident):
        with self.db.transaction() as c:
            return public_user(c.execute('SELECT * FROM users WHERE id=?',(ident,)).fetchone())

    def authenticate(self,token):
        if not token:return None,None
        digest=hashlib.sha256(token.encode()).hexdigest()
        with self.db.transaction() as c:
            r=c.execute('SELECT u.*,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?',
                        (digest,time.time())).fetchone()
            if r is None or r['status']=='suspended':return None,None
            return public_user(r),r['csrf']

    def auth_login(self,data,remote='local'):
        email=email_address(data.get('email'));password=text(data.get('password',''),'密码',1,200)
        with self.db.transaction(True) as c:result=login(c,email,password,remote)
        if result.get('error'):raise Problem(401,result['error'])
        return result

    def auth_demo(self,data):
        require(self.mode=='demo','空白工作区不提供演示身份切换',403)
        ident=data.get('id');require(ident in [x[0] for x in DEMO_USERS],'无效演示角色')
        with self.db.transaction(True) as c:
            user=one(c,'users',ident);require(user['status']!='suspended','此演示账号已停用',403)
            audit(c,ident,'auth.demo_login',ident)
            return new_session(c,ident)

    def logout(self,user,token):
        with self.db.transaction(True) as c:
            c.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))

    def register(self,data):
        name=text(data.get('name'),'姓名',2,80);email=email_address(data.get('email'))
        password=valid_password(data.get('password'));bio=text(data.get('bio'),'申请说明',10,4000)
        domains=data.get('domains',[])
        require(isinstance(domains,list) and 0<len(domains)<=3 and all(x in DOMAINS for x in domains),'选择有效的专业领域')
        require(data.get('consent') is True,'请确认数据使用与保密声明')
        ident=uid('u_')
        with self.db.transaction(True) as c:
            require(not c.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone(),'邮箱已注册',409)
            c.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)',
             (ident,email,name,hash_password(password),'expert','pending',dumps(sorted(set(domains))),'[]',bio,time.time()))
            c.execute('INSERT INTO applications(id,user_id,statement,created_at) VALUES(?,?,?,?)',
             (uid('app_'),ident,bio,time.time()))
            audit(c,ident,'expert.applied',ident,{'domains':domains,'consent_version':'1'})
            return new_session(c,ident)

    def change_password(self,user,data):
        from .security import check_password
        password=valid_password(data.get('new_password'))
        with self.db.transaction(True) as c:
            old=one(c,'users',user['id'])
            require(check_password(data.get('current_password',''),old['password']),'原密码不正确',403)
            c.execute('UPDATE users SET password=? WHERE id=?',(hash_password(password),user['id']))
            c.execute('DELETE FROM sessions WHERE user_id=?',(user['id'],))
            audit(c,user['id'],'auth.password_changed',user['id'])
        return {'ok':True,'message':'密码已更新，请重新登录'}

    def create_user(self,user,data):
        role(user,'admin');name=text(data.get('name'),'姓名',2,80)
        email=email_address(data.get('email'));password=valid_password(data.get('password'))
        r=data.get('role');require(r in ('reviewer','finance','expert'),'可创建审核、结算或专家账号')
        domains=data.get('domains',['general']);require(isinstance(domains,list) and all(d in DOMAINS for d in domains),'领域无效')
        ident=uid('u_')
        with self.db.transaction(True) as c:
            require(not c.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone(),'邮箱已注册',409)
            c.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)',
             (ident,email,name,hash_password(password),r,'approved',dumps(domains),'[]','运营邀请账号；专家仍需通过能力测验。',time.time()))
            audit(c,user['id'],'user.created',ident,{'role':r})
        return self.user(ident)

    def experts(self,user):
        role(user,'admin','reviewer')
        with self.db.transaction() as c:
            users=[]
            for r in c.execute('SELECT * FROM users ORDER BY created_at DESC'):
                x=public_user(r)
                x['metrics']=self._expert_metrics(c,r['id'])
                users.append(x)
            applications=[dict(r) for r in c.execute('SELECT a.*,u.name,u.email FROM applications a JOIN users u ON u.id=a.user_id ORDER BY a.created_at DESC')]
            return {'users':users,'applications':applications}

    def _expert_metrics(self,c,ident):
        r=c.execute("SELECT COUNT(*) total,SUM(CASE WHEN s.status='accepted' THEN 1 ELSE 0 END) accepted,SUM(CASE WHEN s.status='rejected' THEN 1 ELSE 0 END) rejected FROM submissions s JOIN assignments a ON a.id=s.assignment_id WHERE a.user_id=? AND s.revision=(SELECT MAX(revision) FROM submissions WHERE assignment_id=a.id)",(ident,)).fetchone()
        accepted=r['accepted'] or 0;rejected=r['rejected'] or 0
        return {'total':r['total'],'accepted':accepted,'rejected':rejected,
                'acceptance_rate':accepted/(accepted+rejected) if accepted+rejected else None,
                'smoothed_quality':(accepted+2)/(accepted+rejected+4),
                'open_assignments':c.execute("SELECT COUNT(*) FROM assignments WHERE user_id=? AND state IN ('claimed','rework')",(ident,)).fetchone()[0]}

    def application_review(self,user,ident,data):
        role(user,'admin');decision=data.get('decision');require(decision in ('approved','rejected'),'决定无效')
        note=text(data.get('note'),'审核说明',5,2000)
        with self.db.transaction(True) as c:
            a=one(c,'applications',ident);require(a['status']=='pending','申请已处理',409)
            c.execute('UPDATE applications SET status=?,review_note=?,reviewer_id=?,reviewed_at=? WHERE id=?',
             (decision,note,user['id'],time.time(),ident))
            c.execute('UPDATE users SET status=? WHERE id=?',(decision,a['user_id']))
            audit(c,user['id'],'application.'+decision,ident,{'note':note})
        return {'ok':True}

    def user_status(self,user,ident,data):
        role(user,'admin');require(ident!=user['id'],'不能停用当前管理员')
        status=data.get('status');require(status in ('approved','suspended'),'状态无效')
        reason=text(data.get('reason'),'原因',5,1000)
        with self.db.transaction(True) as c:
            target=one(c,'users',ident);require(target['role']!='admin','不能通过此接口变更管理员')
            require(target['status'] not in ('pending','rejected'),'请先完成申请审核')
            c.execute('UPDATE users SET status=? WHERE id=?',(status,ident))
            if status=='suspended':
                c.execute('DELETE FROM sessions WHERE user_id=?',(ident,))
                c.execute("UPDATE assignments SET state='released',draft='{}' WHERE user_id=? AND state='claimed'",(ident,))
            audit(c,user['id'],'user.'+status,ident,{'reason':reason})
        return {'ok':True}

    def qualification(self,user):
        role(user,'expert')
        with self.db.transaction() as c:
            attempts=[dict(r) for r in c.execute('SELECT * FROM exam_attempts WHERE user_id=? ORDER BY created_at DESC',(user['id'],))]
        return {'exams':{k:[{a:b for a,b in q.items() if a!='answer'} for q in v] for k,v in EXAMS.items()},
                'attempts':attempts,'certified':user['certified'],'notice':'内置题库用于流程验收，不等同专业资格认证。生产使用需替换为私有题库和人工资质核验。'}

    def take_exam(self,user,data):
        role(user,'expert');domain=data.get('domain');require(domain in EXAMS,'领域无效')
        answers=data.get('answers');require(isinstance(answers,dict),'答案格式无效')
        require(all(type(answers.get(q['id'])) is int and 0<=answers[q['id']]<len(q['options']) for q in EXAMS[domain]),'请完成所有题目')
        with self.db.transaction(True) as c:
            n=c.execute('SELECT COUNT(*) FROM exam_attempts WHERE user_id=? AND domain=? AND created_at>?',
                        (user['id'],domain,time.time()-86400)).fetchone()[0]
            require(n<3,'该领域 24 小时内最多测验 3 次',429)
            score=sum(answers[q['id']]==q['answer'] for q in EXAMS[domain])/len(EXAMS[domain]);passed=score>=2/3
            c.execute('INSERT INTO exam_attempts VALUES(?,?,?,?,?,?)',(uid('exam_'),user['id'],domain,score,int(passed),time.time()))
            if passed:
                u=one(c,'users',user['id']);cert=sorted(set(json.loads(u['certified'])+[domain]))
                ds=sorted(set(json.loads(u['domains'])+[domain]))
                c.execute('UPDATE users SET certified=?,domains=? WHERE id=?',(dumps(cert),dumps(ds),user['id']))
            audit(c,user['id'],'qualification.attempt',domain,{'score':score,'passed':passed})
        return {'score':score,'passed':passed}

    def config(self,data,task_type):
        require(isinstance(data,dict),'配置必须为 JSON 对象')
        labels=data.get('labels') or (['A','B','TIE','NEITHER'] if task_type=='preference' else ['PASS','FAIL'] if task_type=='rubric' else ['COMPLETE'] if task_type=='text' else ['positive','negative','neutral'])
        require(isinstance(labels,list) and 1<=len(labels)<=12,'标签须有 1–12 项')
        labels=[text(x,'标签',1,80) for x in labels];require(len(set(labels))==len(labels),'标签不能重复')
        if task_type=='preference':require(labels==['A','B','TIE','NEITHER'],'偏好评测标签固定为 A/B/TIE/NEITHER')
        if task_type=='text':require(labels==['COMPLETE'],'撰写任务标签固定为 COMPLETE')
        criteria=data.get('criteria') or ['事实准确','遵循任务','理由充分']
        require(isinstance(criteria,list) and 1<=len(criteria)<=10,'评价维度须有 1–10 项')
        criteria=[text(x,'评价维度',1,80) for x in criteria];require(len(set(criteria))==len(criteria),'评价维度不能重复')
        risk=data.get('risk','standard');require(risk in ('standard','high'),'风险等级无效')
        return {'labels':labels,'criteria':criteria,'risk':risk,
                'redundancy':integer(data.get('redundancy',2),'重复标注数',1,5),
                'reward_cents':integer(data.get('reward_cents',500),'单份报酬（分）',1,1000000),
                'budget_cents':integer(data.get('budget_cents',100000),'预算（分）',1,100000000),
                'lease_minutes':integer(data.get('lease_minutes',120),'领取时限',5,10080),
                'min_rationale':integer(data.get('min_rationale',20),'最短评测理由',5,500),
                'min_seconds':integer(data.get('min_seconds',10),'速度提示阈值',0,600),
                'instructions':text(data.get('instructions','请独立判断，使用具体证据说明结论；存在疑问时提出复审。'),'作业指引',5,10000)}

    def create_project(self,user,data):
        role(user,'admin');name=text(data.get('name'),'项目名',2,120)
        description=text(data.get('description',''),'项目说明',0,3000)
        domain=data.get('domain','general');tt=data.get('task_type','preference')
        require(domain in DOMAINS,'领域无效');require(tt in TASK_TYPES,'任务类型无效')
        conf=self.config(data.get('config',{}),tt);ident=uid('p_');now=time.time()
        with self.db.transaction(True) as c:
            c.execute('INSERT INTO projects(id,name,description,domain,task_type,config,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)',
             (ident,name,description,domain,tt,dumps(conf),user['id'],now))
            c.execute('INSERT INTO project_versions VALUES(?,?,?,?)',(ident,1,dumps(conf),now))
            audit(c,user['id'],'project.created',ident,{'name':name,'type':tt})
        return {'id':ident}

    def update_config(self,user,ident,data):
        role(user,'admin')
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident);require(p['status']!='closed','已归档项目不能修改')
            require(data.get('expected_version')==p['version'],'配置已被其他操作更新，请刷新',409)
            conf=self.config(data.get('config',{}),p['task_type']);version=p['version']+1
            # Committed task costs cannot be reduced by a new config version.
            committed=sum(json.loads(r['config'])['reward_cents']*json.loads(r['config'])['redundancy'] for r in c.execute('SELECT config FROM tasks WHERE project_id=?',(ident,)))
            require(conf['budget_cents']>=committed,'新预算不能低于已有任务预留成本')
            c.execute('UPDATE projects SET config=?,version=? WHERE id=?',(dumps(conf),version,ident))
            c.execute('INSERT INTO project_versions VALUES(?,?,?,?)',(ident,version,dumps(conf),time.time()))
            audit(c,user['id'],'project.config_version',ident,{'version':version,'affects':'future_tasks_only'})
        return {'version':version,'message':'新版本仅作用于之后导入的任务，已有任务保留原规则与单价。'}

    def project_status(self,user,ident,data):
        role(user,'admin');target=data.get('status')
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident)
            transitions={'draft':['active','closed'],'active':['paused','closed'],'paused':['active','closed'],'closed':[]}
            require(target in transitions[p['status']],'不允许此状态转换',409)
            if target=='active':require(c.execute('SELECT 1 FROM tasks WHERE project_id=?',(ident,)).fetchone(),'请先导入任务')
            if target=='closed':
                require(not c.execute("SELECT 1 FROM assignments a JOIN tasks t ON t.id=a.task_id WHERE t.project_id=? AND a.state IN ('claimed','submitted','rework')",(ident,)).fetchone(),'仍有进行中的作业，请先完成或释放',409)
            c.execute('UPDATE projects SET status=? WHERE id=?',(target,ident))
            audit(c,user['id'],'project.'+target,ident)
        return {'ok':True}

    def import_tasks(self,user,ident,data):
        role(user,'admin');items=data.get('items')
        if isinstance(data.get('content'),str):
            content=data['content'];require(len(content)<=10_000_000,'导入文件超过 10 MB')
            fmt=data.get('format','jsonl')
            try:
                if fmt=='csv':items=list(csv.DictReader(io.StringIO(content.lstrip('\ufeff'))))
                elif fmt=='json':items=json.loads(content)
                elif fmt=='jsonl':items=[json.loads(x) for x in content.splitlines() if x.strip()]
                elif fmt=='labelllm':
                    from .integrations import labelllm_import
                    items=labelllm_import(content)
                else:raise ValueError('不支持的导入格式')
            except (ValueError,KeyError,TypeError) as exc:raise Problem(400,'导入格式错误：'+str(exc)[:200]) from exc
        require(isinstance(items,list) and 1<=len(items)<=500,'每批导入 1–500 条任务')
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident);require(p['status']!='closed','已归档项目不能导入')
            conf=json.loads(p['config']);new=[];seen=set()
            fingerprints={}
            def fingerprint(payload):
                return hashlib.sha256(dumps([str(payload.get(k,'')).strip() for k in ('prompt','response_a','response_b','context')]+[payload.get('attachment_ids',[])]).encode()).hexdigest()
            for stored in c.execute('SELECT payload FROM tasks WHERE project_id=?',(ident,)):
                old_payload=json.loads(stored['payload']);fingerprints[fingerprint(old_payload)]=old_payload['split']
            for i,item in enumerate(items):
                require(isinstance(item,dict),f'第 {i+1} 条必须是对象')
                external=text(str(item.get('external_id') or f'import-{uid()}'),'外部编号',1,120)
                require(external not in seen,f'导入文件中 external_id 重复：{external}')
                seen.add(external)
                if c.execute('SELECT 1 FROM tasks WHERE project_id=? AND external_id=?',(ident,external)).fetchone():continue
                prompt=text(item.get('prompt'),'题目',1,50000)
                payload={'prompt':prompt,'response_a':text(item.get('response_a',''),'回答 A',0,50000),
                         'response_b':text(item.get('response_b',''),'回答 B',0,50000),
                         'context':text(item.get('context',''),'参考材料',0,50000),
                         'split':item.get('split','train'),'trace_id':text(item.get('trace_id',''),'Trace ID',0,200),
                         'attachment_ids':item.get('attachment_ids',[])}
                require(payload['split'] in ('train','eval'),'split 须为 train 或 eval')
                fp=fingerprint(payload)
                require(fp not in fingerprints or fingerprints[fp]==payload['split'],'发现相同题目与候选回答跨 train/eval 切分，已拒绝导入')
                fingerprints[fp]=payload['split']
                if p['task_type']=='preference':require(payload['response_a'] and payload['response_b'],'偏好评测必须提供回答 A、B')
                ids=payload['attachment_ids'];require(isinstance(ids,list) and len(ids)<=8,'附件最多 8 个')
                for att in ids:require(isinstance(att,str) and c.execute('SELECT 1 FROM attachments WHERE id=?',(att,)).fetchone(),'附件不存在')
                gold=item.get('gold_label') or None
                if gold:require(gold in conf['labels'] and p['task_type']!='text','Gold 标签无效或任务不支持 Gold')
                new.append((uid('t_'),ident,external,dumps(payload),gold,dumps(conf),p['version'],time.time()))
            committed=sum(json.loads(r['config'])['reward_cents']*json.loads(r['config'])['redundancy'] for r in c.execute('SELECT config FROM tasks WHERE project_id=?',(ident,)))
            cost=len(new)*conf['reward_cents']*conf['redundancy']
            require(committed+cost<=conf['budget_cents'],'项目预算不足：请提高预算或减少任务/重复份数')
            c.executemany('INSERT INTO tasks(id,project_id,external_id,payload,gold_label,config,version,created_at) VALUES(?,?,?,?,?,?,?,?)',new)
            audit(c,user['id'],'tasks.imported',ident,{'created':len(new),'skipped':len(items)-len(new),'reserved_cents':cost})
        return {'created':len(new),'skipped':len(items)-len(new),'task_ids':[r[0] for r in new]}

    def projects(self,user):
        with self.db.transaction() as c:
            result=[]
            for r in c.execute('SELECT * FROM projects ORDER BY created_at DESC'):
                if user['role']=='expert' and r['status'] not in ('active','paused'):continue
                p=projectdict(r);p['stats']=self._project_stats(c,p['id'])
                result.append(p)
            return result

    def _project_stats(self,c,ident):
        task_rows=list(c.execute('SELECT * FROM tasks WHERE project_id=?',(ident,)))
        states=Counter(r['status'] for r in task_rows)
        submitted=c.execute('SELECT COUNT(*) FROM submissions s JOIN assignments a ON a.id=s.assignment_id JOIN tasks t ON t.id=a.task_id WHERE t.project_id=?',(ident,)).fetchone()[0]
        ledger=c.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE project_id=?',(ident,)).fetchone()[0]
        return {'tasks':len(task_rows),'completed':states['completed'],'adjudication':states['adjudication'],
                'submissions':submitted,'earned_cents':ledger,
                'reserved_cents':sum(json.loads(r['config'])['reward_cents']*json.loads(r['config'])['redundancy'] for r in task_rows),
                'states':dict(states)}

    def project_detail(self,user,ident):
        role(user,'admin','reviewer','finance')
        with self.db.transaction() as c:
            p=projectdict(one(c,'projects',ident));p['stats']=self._project_stats(c,ident)
            p['tasks']=[self._task_view(c,dict(t),user) for t in c.execute('SELECT * FROM tasks WHERE project_id=? ORDER BY created_at,external_id',(ident,))]
            p['versions']=[{**dict(v),'config':json.loads(v['config'])} for v in c.execute('SELECT * FROM project_versions WHERE project_id=? ORDER BY version DESC',(ident,))]
            matches=[]
            for r in c.execute("SELECT * FROM users WHERE role='expert' AND status='approved'"):
                if p['domain'] not in json.loads(r['certified']):continue
                met=self._expert_metrics(c,r['id']);score=round(met['smoothed_quality']*70+30/(1+met['open_assignments']),2)
                matches.append({'user':public_user(r),'score':score,'metrics':met,
                                'explanation':f"领域已认证；平滑验收率 {met['smoothed_quality']:.0%}；在手任务 {met['open_assignments']}"})
            p['matches']=sorted(matches,key=lambda x:x['score'],reverse=True)
            return p

    def _expire(self,c):
        expired=list(c.execute("SELECT id,task_id,user_id FROM assignments WHERE state='claimed' AND expires_at<?",(time.time(),)))
        for r in expired:
            c.execute("UPDATE assignments SET state='expired',draft='{}' WHERE id=?",(r['id'],))
            audit(c,'system','assignment.expired',r['id'],{'task_id':r['task_id']})

    def _task_view(self,c,t,user,include_payload=False):
        p=one(c,'projects',t['project_id']);conf=json.loads(t['config'])
        active=c.execute("SELECT COUNT(*) FROM assignments WHERE task_id=? AND state NOT IN ('released','expired')",(t['id'],)).fetchone()[0]
        mine=c.execute('SELECT * FROM assignments WHERE task_id=? AND user_id=?',(t['id'],user['id'])).fetchone()
        payload=json.loads(t['payload'])
        out={'id':t['id'],'project_id':t['project_id'],'project_name':p['name'],'external_id':t['external_id'],
             'domain':p['domain'],'task_type':p['task_type'],'status':t['status'],'version':t['version'],
             'config':conf,'slots':max(0,conf['redundancy']-active),'created_at':t['created_at'],
             'assignment':dict(mine) if mine else None,'preview':payload['prompt'][:130]}
        if mine:out['assignment']['draft']=json.loads(mine['draft'])
        if include_payload:out['payload']=payload
        if user['role'] in ('admin','reviewer'):
            out.update({'gold_label':t['gold_label'],'final_label':t['final_label'],
                        'adjudication_note':t['adjudication_note'],'split':payload['split']})
        return out

    def available(self,user):
        role(user,'expert');require(user['status']=='approved','入驻审核通过后才能领取任务',403)
        with self.db.transaction(True) as c:
            self._expire(c);results=[]
            for t in c.execute("SELECT t.* FROM tasks t JOIN projects p ON p.id=t.project_id WHERE p.status='active' AND t.status='open' ORDER BY t.created_at"):
                p=one(c,'projects',t['project_id'])
                if p['domain'] not in user['certified']:continue
                view=self._task_view(c,dict(t),user)
                if view['slots']>0 and (not view['assignment'] or view['assignment']['state'] in ('expired','released')):
                    results.append(view)
            return results

    def _claim(self,c,actor,task_id,expert_id):
        self._expire(c);u=public_user(one(c,'users',expert_id));t=one(c,'tasks',task_id);p=one(c,'projects',t['project_id'])
        require(u['role']=='expert' and u['status']=='approved','专家尚未通过入驻审核',403)
        require(p['domain'] in u['certified'],'该专家尚未通过对应领域测验',403)
        require(p['status']=='active' and t['status']=='open','任务当前不可领取',409)
        conf=json.loads(t['config'])
        mine=c.execute('SELECT * FROM assignments WHERE task_id=? AND user_id=?',(task_id,expert_id)).fetchone()
        if mine and mine['state'] not in ('expired','released'):return {'id':mine['id'],'existing':True}
        active=c.execute("SELECT COUNT(*) FROM assignments WHERE task_id=? AND state NOT IN ('expired','released')",(task_id,)).fetchone()[0]
        require(active<conf['redundancy'],'任务名额已被领取，请选择另一任务',409)
        load=c.execute("SELECT COUNT(*) FROM assignments WHERE user_id=? AND state IN ('claimed','rework')",(expert_id,)).fetchone()[0]
        require(load<5,'单个专家最多同时持有 5 个待提交任务',409)
        now=time.time();ident=mine['id'] if mine else uid('a_')
        if mine:
            c.execute("UPDATE assignments SET state='claimed',claimed_at=?,expires_at=?,draft='{}' WHERE id=?",(now,now+conf['lease_minutes']*60,ident))
        else:
            c.execute('INSERT INTO assignments VALUES(?,?,?,?,?,?,?,?)',(ident,task_id,expert_id,'claimed',now,now+conf['lease_minutes']*60,'{}',conf['reward_cents']))
        audit(c,actor,'assignment.claimed',ident,{'expert_id':expert_id,'task_id':task_id})
        return {'id':ident,'existing':False}

    def claim(self,user,ident):
        role(user,'expert')
        with self.db.transaction(True) as c:return self._claim(c,user['id'],ident,user['id'])

    def assign(self,user,ident,data):
        role(user,'admin');expert_id=data.get('expert_id');task_ids=data.get('task_ids')
        require(isinstance(task_ids,list) and 1<=len(task_ids)<=5,'每次指派 1–5 个任务')
        with self.db.transaction(True) as c:
            one(c,'projects',ident);results=[]
            for task_id in task_ids:
                t=one(c,'tasks',task_id);require(t['project_id']==ident,'任务不属于该项目')
                results.append(self._claim(c,user['id'],task_id,expert_id))
            return results

    def task_detail(self,user,ident):
        role(user,'admin','reviewer','expert')
        with self.db.transaction() as c:
            t=one(c,'tasks',ident)
            if user['role']=='expert':
                a=c.execute("SELECT 1 FROM assignments WHERE task_id=? AND user_id=? AND state NOT IN ('released','expired')",(ident,user['id'])).fetchone()
                require(a,'请先领取任务',403)
            result=self._task_view(c,t,user,True)
            if user['role'] in ('admin','reviewer'):
                result['submissions']=self._submissions(c,task_id=ident)
            elif result['assignment']:
                result['submissions']=self._submissions(c,assignment_id=result['assignment']['id'],expert=True)
            return result

    def assignments(self,user):
        role(user,'expert')
        with self.db.transaction(True) as c:
            self._expire(c);results=[]
            for a in c.execute("SELECT * FROM assignments WHERE user_id=? AND state NOT IN ('released','expired') ORDER BY claimed_at DESC",(user['id'],)):
                t=one(c,'tasks',a['task_id']);v=self._task_view(c,t,user)
                v['submissions']=self._submissions(c,assignment_id=a['id'],expert=True);results.append(v)
            return results

    def draft(self,user,ident,data):
        role(user,'expert')
        require(len(dumps(data))<=200000,'草稿过大')
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident);require(a['user_id']==user['id'],'无权编辑此任务',403)
            require(a['state'] in ('claimed','rework'),'当前作业状态不能保存草稿',409)
            require(a['state']=='rework' or a['expires_at']>time.time(),'领取已超时，请重新领取',409)
            safe={k:data[k] for k in ('label','rationale','rubric','answer') if k in data}
            c.execute('UPDATE assignments SET draft=? WHERE id=?',(dumps(safe),ident))
        return {'saved_at':time.time()}

    def release(self,user,ident):
        role(user,'expert')
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident);require(a['user_id']==user['id'],'无权释放此任务',403)
            require(a['state']=='claimed','仅未提交的任务可以释放',409)
            c.execute("UPDATE assignments SET state='released',draft='{}' WHERE id=?",(ident,))
            audit(c,user['id'],'assignment.released',ident)
        return {'ok':True}

    def reclaim(self,user,ident,data):
        """Recover abandoned claimed/rework slots, never accepted or pending work."""
        role(user,'admin');reason=text(data.get('reason'),'回收原因',10,2000)
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident)
            require(a['state'] in ('claimed','rework'),'仅可回收未提交或待修订作业；待审核须先审核，已验收不可回收',409)
            pending=c.execute("SELECT 1 FROM appeals ap JOIN submissions s ON s.id=ap.submission_id WHERE s.assignment_id=? AND ap.status='open'",(ident,)).fetchone()
            require(not pending,'申诉处理中，不能回收作业',409)
            c.execute("UPDATE assignments SET state='released',draft='{}' WHERE id=?",(ident,))
            audit(c,user['id'],'assignment.reclaimed',ident,{'reason':reason,'expert_id':a['user_id']})
        return {'ok':True,'message':'名额已回收；原提交与审核记录保留，未产生应付。'}

    def submit(self,user,ident,data):
        role(user,'expert');require(user['status']=='approved','当前账号不能提交',403)
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident);require(a['user_id']==user['id'],'无权提交此作业',403)
            require(a['state'] in ('claimed','rework'),'作业已经提交或已失效',409)
            require(a['state']=='rework' or a['expires_at']>time.time(),'任务已超时，请重新领取',409)
            open_appeal=c.execute("SELECT 1 FROM appeals ap JOIN submissions s ON s.id=ap.submission_id WHERE s.assignment_id=? AND ap.status='open'",(ident,)).fetchone()
            require(not open_appeal,'请等待申诉处理完成后再提交修订',409)
            t=one(c,'tasks',a['task_id']);p=one(c,'projects',t['project_id']);conf=json.loads(t['config'])
            label=data.get('label');require(label in conf['labels'],'请选择有效结论')
            rationale=text(data.get('rationale'),'评测理由',5,10000)
            answer=text(data.get('answer',''),'撰写答案',0,50000)
            if p['task_type']=='text':require(len(answer)>=10,'撰写任务需至少 10 字答案')
            rubric=data.get('rubric',{});require(isinstance(rubric,dict) and set(rubric)==set(conf['criteria']),'请逐项完成评价维度')
            require(all(type(v) is int and v in (0,1) for v in rubric.values()),'评价维度只能取 0/1')
            others=[r[0] for r in c.execute("SELECT s.label FROM submissions s JOIN assignments a ON a.id=s.assignment_id WHERE a.task_id=? AND a.id!=? AND s.status IN ('pending','accepted') AND s.revision=(SELECT MAX(revision) FROM submissions WHERE assignment_id=a.id)",(t['id'],ident))]
            duplicate=bool(c.execute('SELECT 1 FROM submissions s JOIN assignments a ON a.id=s.assignment_id WHERE a.user_id=? AND a.id!=? AND s.rationale=?',(user['id'],ident,rationale)).fetchone())
            flags=flags_for(t,conf,label,rationale,rubric,time.time()-a['claimed_at'],others,duplicate)
            revision=c.execute('SELECT COALESCE(MAX(revision),0)+1 FROM submissions WHERE assignment_id=?',(ident,)).fetchone()[0]
            sid=uid('s_');c.execute('INSERT INTO submissions VALUES(?,?,?,?,?,?,?,?,?,?)',
             (sid,ident,revision,label,rationale,answer,dumps(rubric),dumps(flags),'pending',time.time()))
            c.execute("UPDATE assignments SET state='submitted',draft='{}' WHERE id=?",(ident,))
            audit(c,user['id'],'submission.created',sid,{'revision':revision,'flag_count':len(flags)})
            # Gold status/flags are intentionally not returned to experts.
            return {'id':sid,'revision':revision,'status':'pending'}

    def _submissions(self,c,assignment_id=None,task_id=None,expert=False,pending=False):
        query='''SELECT s.*,a.task_id,a.user_id,a.reward_cents,a.state assignment_state,t.project_id,t.external_id,
          p.name project_name,p.task_type,u.name expert_name FROM submissions s
          JOIN assignments a ON a.id=s.assignment_id JOIN tasks t ON t.id=a.task_id
          JOIN projects p ON p.id=t.project_id JOIN users u ON u.id=a.user_id WHERE 1=1'''
        args=[]
        if assignment_id:query+=' AND a.id=?';args.append(assignment_id)
        if task_id:query+=' AND a.task_id=?';args.append(task_id)
        if pending:query+=" AND s.status='pending'"
        query+=' ORDER BY s.created_at DESC'
        results=[]
        for r in c.execute(query,args):
            x=dict(r);x['rubric']=json.loads(x['rubric'])
            if expert:x.pop('flags')
            else:
                x['flags']=json.loads(x['flags'])
                t=one(c,'tasks',r['task_id']);x['gold_label']=t['gold_label'];x['payload']=json.loads(t['payload'])
            x['reviews']=[dict(v) for v in c.execute('SELECT r.*,u.name reviewer_name FROM reviews r JOIN users u ON u.id=r.reviewer_id WHERE submission_id=? ORDER BY created_at',(r['id'],))]
            x['appeal']=rowdict(c.execute('SELECT * FROM appeals WHERE submission_id=?',(r['id'],)).fetchone())
            results.append(x)
        return results

    def review_queue(self,user):
        role(user,'admin','reviewer')
        with self.db.transaction() as c:
            return {'submissions':self._submissions(c,pending=True),
                    'appeals':[dict(r) for r in c.execute("SELECT ap.*,u.name expert_name,s.label,s.rationale FROM appeals ap JOIN users u ON u.id=ap.user_id JOIN submissions s ON s.id=ap.submission_id WHERE ap.status='open' ORDER BY ap.created_at")],
                    'adjudications':[self._task_view(c,dict(t),user,True) for t in c.execute("SELECT * FROM tasks WHERE status='adjudication'")]}

    def _refresh_task(self,c,task_id):
        t=one(c,'tasks',task_id);conf=json.loads(t['config']);p=one(c,'projects',t['project_id'])
        accepted=list(c.execute("SELECT s.* FROM submissions s JOIN assignments a ON a.id=s.assignment_id WHERE a.task_id=? AND s.status='accepted' AND s.revision=(SELECT MAX(revision) FROM submissions WHERE assignment_id=a.id)",(task_id,)))
        if len(accepted)<conf['redundancy']:return
        labels={r['label'] for r in accepted}
        if len(labels)>1 or (p['task_type']=='text' and len({r['answer'] for r in accepted})>1):
            c.execute("UPDATE tasks SET status='adjudication',final_label=NULL,final_submission_id=NULL,completed_at=NULL WHERE id=?",(task_id,))
        else:
            c.execute("UPDATE tasks SET status='completed',final_label=?,final_submission_id=?,completed_at=? WHERE id=?",(accepted[0]['label'],accepted[0]['id'],time.time(),task_id))

    def _accept(self,c,s,reviewer,note):
        a=one(c,'assignments',s['assignment_id']);t=one(c,'tasks',a['task_id'])
        c.execute("UPDATE submissions SET status='accepted' WHERE id=?",(s['id'],))
        c.execute("UPDATE assignments SET state='accepted' WHERE id=?",(a['id'],))
        c.execute('INSERT INTO reviews VALUES(?,?,?,?,?,?)',(uid('r_'),s['id'],reviewer,'accepted',note,time.time()))
        c.execute('INSERT OR IGNORE INTO ledger(id,assignment_id,submission_id,user_id,project_id,amount_cents,created_at) VALUES(?,?,?,?,?,?,?)',
         (uid('l_'),a['id'],s['id'],a['user_id'],t['project_id'],a['reward_cents'],time.time()))
        payload=json.loads(t['payload'])
        if payload.get('trace_id'):
            event={'id':f"expertflow-{s['id']}",'traceId':payload['trace_id'],'name':'human-acceptance','value':1,
                   'dataType':'BOOLEAN','comment':'Accepted by an independent human reviewer','metadata':{'project_id':t['project_id'],'submission_id':s['id']}}
            c.execute('INSERT OR IGNORE INTO outbox(id,kind,payload,created_at) VALUES(?,?,?,?)',
                      (f"score-{s['id']}",'langfuse.score',dumps(event),time.time()))
        self._refresh_task(c,t['id'])

    def review(self,user,ident,data):
        role(user,'admin','reviewer');decision=data.get('decision');require(decision in ('accepted','rejected'),'审核结论无效')
        note=text(data.get('note'),'审核依据',5,5000)
        with self.db.transaction(True) as c:
            s=one(c,'submissions',ident);a=one(c,'assignments',s['assignment_id'])
            require(a['user_id']!=user['id'],'禁止审核自己的作业',403)
            require(s['status']=='pending','此作业已审核，请刷新',409)
            latest=c.execute('SELECT MAX(revision) FROM submissions WHERE assignment_id=?',(a['id'],)).fetchone()[0]
            require(s['revision']==latest,'只能审核最新修订',409)
            if decision=='accepted':self._accept(c,s,user['id'],note)
            else:
                c.execute("UPDATE submissions SET status='rejected' WHERE id=?",(ident,))
                c.execute("UPDATE assignments SET state='rework' WHERE id=?",(a['id'],))
                c.execute('INSERT INTO reviews VALUES(?,?,?,?,?,?)',(uid('r_'),ident,user['id'],'rejected',note,time.time()))
            audit(c,user['id'],'review.'+decision,ident,{'note':note})
        return {'ok':True}

    def appeal(self,user,ident,data):
        role(user,'expert');reason=text(data.get('reason'),'申诉理由',10,5000)
        with self.db.transaction(True) as c:
            s=one(c,'submissions',ident);a=one(c,'assignments',s['assignment_id'])
            require(a['user_id']==user['id'],'无权申诉此作业',403)
            require(s['status']=='rejected','只有被退回的作业可以申诉')
            require(a['state']=='rework','作业已被回收或处理，不能继续申诉',409)
            latest=c.execute('SELECT MAX(revision) FROM submissions WHERE assignment_id=?',(a['id'],)).fetchone()[0]
            require(s['revision']==latest,'旧修订不能申诉')
            require(not c.execute('SELECT 1 FROM appeals WHERE submission_id=?',(ident,)).fetchone(),'此修订已有申诉记录',409)
            aid=uid('ap_');c.execute('INSERT INTO appeals(id,submission_id,user_id,reason,created_at) VALUES(?,?,?,?,?)',(aid,ident,user['id'],reason,time.time()))
            audit(c,user['id'],'appeal.created',aid)
        return {'id':aid}

    def resolve_appeal(self,user,ident,data):
        role(user,'admin','reviewer');decision=data.get('decision');require(decision in ('overturned','upheld'),'申诉结论无效')
        note=text(data.get('note'),'处理依据',5,5000)
        with self.db.transaction(True) as c:
            ap=one(c,'appeals',ident);s=one(c,'submissions',ap['submission_id'])
            require(ap['status']=='open','申诉已处理',409);require(ap['user_id']!=user['id'],'禁止审核自己的申诉',403)
            original=c.execute("SELECT reviewer_id FROM reviews WHERE submission_id=? AND decision='rejected' ORDER BY created_at DESC LIMIT 1",(s['id'],)).fetchone()
            require(not original or original['reviewer_id']!=user['id'],'申诉须由不同于原审核人的另一位审核员处理',403)
            if decision=='overturned':self._accept(c,s,user['id'],'申诉改判：'+note)
            c.execute('UPDATE appeals SET status=?,resolution=?,reviewer_id=?,resolved_at=? WHERE id=?',(decision,note,user['id'],time.time(),ident))
            audit(c,user['id'],'appeal.'+decision,ident,{'note':note})
        return {'ok':True}

    def adjudicate(self,user,ident,data):
        role(user,'admin','reviewer');note=text(data.get('note'),'仲裁依据',10,5000)
        with self.db.transaction(True) as c:
            t=one(c,'tasks',ident);require(t['status']=='adjudication','当前任务无需仲裁',409)
            s=one(c,'submissions',data.get('submission_id'));a=one(c,'assignments',s['assignment_id'])
            require(a['task_id']==ident and s['status']=='accepted','请选择此任务已通过验收的作业')
            require(a['user_id']!=user['id'],'禁止仲裁自己的作业',403)
            c.execute("UPDATE tasks SET status='completed',final_label=?,final_submission_id=?,adjudication_note=?,adjudicated_by=?,completed_at=? WHERE id=?",(s['label'],s['id'],note,user['id'],time.time(),ident))
            audit(c,user['id'],'task.adjudicated',ident,{'selected_submission':s['id'],'note':note})
        return {'ok':True}

    def project_aggregate(self,user,ident,backend='auto'):
        role(user,'admin','reviewer')
        with self.db.transaction() as c:
            p=one(c,'projects',ident);require(p['task_type']!='text','自由文本不能通过分类投票衡量一致性')
            votes=[{'task':r['task_id'],'worker':r['user_id'],'label':r['label']} for r in c.execute("SELECT a.task_id,a.user_id,s.label FROM submissions s JOIN assignments a ON a.id=s.assignment_id JOIN tasks t ON t.id=a.task_id WHERE t.project_id=? AND s.status IN ('pending','accepted') AND s.revision=(SELECT MAX(revision) FROM submissions WHERE assignment_id=a.id)",(ident,))]
        try:return aggregate(votes,backend)
        except RuntimeError as exc:raise Problem(503,str(exc)) from exc

    def ledger(self,user):
        role(user,'admin','finance','expert')
        with self.db.transaction() as c:
            where=' WHERE l.user_id=?' if user['role']=='expert' else ''
            args=(user['id'],) if where else ()
            rows=[dict(r) for r in c.execute('SELECT l.*,u.name expert_name,p.name project_name FROM ledger l JOIN users u ON u.id=l.user_id JOIN projects p ON p.id=l.project_id'+where+' ORDER BY l.created_at DESC',args)]
            batches=[] if user['role']=='expert' else [dict(r) for r in c.execute('SELECT * FROM payout_batches ORDER BY created_at DESC')]
            return {'entries':rows,'batches':batches,'currency':'CNY','payment_provider':'none',
                    'totals':{s:sum(r['amount_cents'] for r in rows if r['status']==s) for s in ('payable','batched','externally_paid')},
                    'notice':'此处为应付账本与外部付款记录，不会发起真实转账。'}

    def create_batch(self,user,data):
        role(user,'admin','finance');ids=data.get('ledger_ids')
        require(isinstance(ids,list) and 1<=len(ids)<=500 and len(set(ids))==len(ids),'请选择不重复的应付记录')
        with self.db.transaction(True) as c:
            entries=[one(c,'ledger',x) for x in ids]
            require(all(e['status']=='payable' for e in entries),'部分记录已进入结算批次，请刷新',409)
            ident=uid('pay_');total=sum(e['amount_cents'] for e in entries)
            c.execute('INSERT INTO payout_batches(id,total_cents,created_by,created_at) VALUES(?,?,?,?)',(ident,total,user['id'],time.time()))
            c.executemany("UPDATE ledger SET status='batched',batch_id=? WHERE id=?",[(ident,x) for x in ids])
            audit(c,user['id'],'payout.prepared',ident,{'count':len(ids),'total_cents':total})
        return {'id':ident,'total_cents':total}

    def confirm_batch(self,user,ident,data):
        role(user,'admin','finance');ref=text(data.get('external_ref'),'外部付款凭证编号',4,200)
        require(data.get('confirmation')=='已核验外部付款凭证','请输入“已核验外部付款凭证”进行确认')
        with self.db.transaction(True) as c:
            batch=one(c,'payout_batches',ident)
            if batch['status']=='externally_paid' and batch['external_ref']==ref:return {'ok':True,'idempotent':True}
            require(batch['status']=='prepared','批次当前不能确认付款',409)
            require(batch['created_by']!=user['id'],'批次创建人与付款核验人须为不同账号',403)
            require(not c.execute('SELECT 1 FROM payout_batches WHERE external_ref=?',(ref,)).fetchone(),'该凭证已用于另一批次',409)
            c.execute("UPDATE payout_batches SET status='externally_paid',external_ref=?,acknowledged_at=?,acknowledged_by=? WHERE id=?",(ref,time.time(),user['id'],ident))
            c.execute("UPDATE ledger SET status='externally_paid' WHERE batch_id=?",(ident,))
            audit(c,user['id'],'payout.external_acknowledgement',ident,{'reference':ref,'no_transfer_executed':True})
        return {'ok':True,'no_transfer_executed':True}

    def cancel_batch(self,user,ident):
        role(user,'admin','finance')
        with self.db.transaction(True) as c:
            b=one(c,'payout_batches',ident);require(b['status']=='prepared','只能撤销尚未确认付款的批次',409)
            c.execute("UPDATE payout_batches SET status='cancelled' WHERE id=?",(ident,))
            c.execute("UPDATE ledger SET status='payable',batch_id=NULL WHERE batch_id=?",(ident,))
            audit(c,user['id'],'payout.cancelled',ident)
        return {'ok':True}

    def feedback(self,user,data=None,ident=None):
        with self.db.transaction(data is not None) as c:
            if data is None:
                where='WHERE f.user_id=?' if user['role']=='expert' else ''
                return [dict(r) for r in c.execute('SELECT f.*,u.name user_name FROM feedback f JOIN users u ON u.id=f.user_id '+where+' ORDER BY f.created_at DESC',(user['id'],) if where else ())]
            if ident:
                role(user,'admin');one(c,'feedback',ident);status=data.get('status')
                require(status in ('open','investigating','resolved'),'状态无效')
                response=text(data.get('response'),'回复',5,3000)
                c.execute('UPDATE feedback SET status=?,response=?,updated_at=? WHERE id=?',(status,response,time.time(),ident))
                audit(c,user['id'],'feedback.updated',ident,{'status':status})
            else:
                content=text(data.get('content'),'反馈内容',5,3000);cat=data.get('category','experience')
                require(cat in ('experience','quality','payment','bug'),'反馈类型无效')
                ident=uid('f_');c.execute('INSERT INTO feedback(id,user_id,category,content,created_at,updated_at) VALUES(?,?,?,?,?,?)',(ident,user['id'],cat,content,time.time(),time.time()))
                audit(c,user['id'],'feedback.created',ident,{'category':cat})
            return {'id':ident}

    def analytics(self,user):
        role(user,'admin','reviewer','finance')
        with self.db.transaction() as c:
            tasks=[dict(r) for r in c.execute('SELECT * FROM tasks')];subs=list(c.execute('SELECT * FROM submissions'))
            done=[r for r in tasks if r['status']=='completed'];reviewed=[r for r in subs if r['status'] in ('accepted','rejected')]
            accepted=[r for r in reviewed if r['status']=='accepted'];flags=Counter()
            for s in subs:flags.update(json.loads(s['flags']))
            amount=c.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger').fetchone()[0]
            elapsed=sorted((r['completed_at']-r['created_at'])/3600 for r in done)
            daily=[]
            for day in range(6,-1,-1):
                end=time.time()-day*86400;start=end-86400
                daily.append({'day':time.strftime('%m-%d',time.localtime(start+43200)),
                  'submitted':sum(start<=s['created_at']<end for s in subs),
                  'accepted':sum(start<=s['created_at']<end and s['status']=='accepted' for s in subs)})
            return {'task_count':len(tasks),'completed':len(done),'submission_count':len(subs),
                    'acceptance_rate':len(accepted)/len(reviewed) if reviewed else None,
                    'earned_cents':amount,'cost_per_completed_cents':round(amount/len(done)) if done else None,
                    'median_cycle_hours':statistics.median(elapsed) if elapsed else None,
                    'pending_reviews':sum(s['status']=='pending' for s in subs),
                    'approved_experts':c.execute("SELECT COUNT(*) FROM users WHERE role='expert' AND status='approved'").fetchone()[0],
                    'applications_pending':c.execute("SELECT COUNT(*) FROM applications WHERE status='pending'").fetchone()[0],
                    'open_appeals':c.execute("SELECT COUNT(*) FROM appeals WHERE status='open'").fetchone()[0],
                    'adjudications':sum(t['status']=='adjudication' for t in tasks),
                    'flag_counts':dict(flags),'daily':daily,
                    'funnel':{'imported':len(tasks),'claimed':c.execute('SELECT COUNT(DISTINCT task_id) FROM assignments').fetchone()[0],
                              'submitted':c.execute('SELECT COUNT(DISTINCT a.task_id) FROM submissions s JOIN assignments a ON a.id=s.assignment_id').fetchone()[0],'completed':len(done)},
                    'definitions':{'acceptance_rate':'通过审核的修订数 / 所有已审核修订数；包含返工历史',
                                  'cost_per_completed':'全项目已确认应付报酬 / 已完成共识或仲裁的任务数；不含运营、模型、基础设施成本',
                                  'median_cycle':'导入到最终完成的墙钟小时数；演示种子时间为合成数据'},
                    'experiments':[dict(r) for r in c.execute('SELECT id,name,project_id,created_at FROM experiments ORDER BY created_at DESC')]}

    def dashboard(self,user):
        if user['role']=='expert':
            with self.db.transaction() as c:met=self._expert_metrics(c,user['id'])
            return {'expert':True,'metrics':met,'ledger':self.ledger(user),'assignments':self.assignments(user)}
        result=self.analytics(user)
        with self.db.transaction() as c:
            result['recent_activity']=[dict(r) for r in c.execute('SELECT a.*,u.name actor_name FROM audit a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 8')]
        result['projects']=self.projects(user);return result

    def audit_log(self,user,verify=False):
        role(user,'admin')
        with self.db.transaction() as c:
            if verify:return verify_audit(c)
            return [{**dict(r),'details':json.loads(r['details'])} for r in c.execute('SELECT a.*,u.name actor_name FROM audit a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 500')]

    def export_data(self,user,ident,fmt):
        role(user,'admin','reviewer')
        require(fmt in ('jsonl','dpo','sft','eval','labelllm','tasks'),'导出格式无效')
        with self.db.transaction() as c:
            p=one(c,'projects',ident);rows=[]
            for t0 in c.execute('SELECT * FROM tasks WHERE project_id=? ORDER BY external_id',(ident,)):
                t=dict(t0);payload=json.loads(t['payload'])
                if fmt=='tasks':
                    rows.append({'external_id':t['external_id'],**payload,'gold_label':t['gold_label']});continue
                if fmt=='labelllm':
                    from .integrations import labelllm_export_row
                    rows.append(labelllm_export_row(t,payload));continue
                if t['status']!='completed' or t['gold_label']:continue
                if fmt=='eval' and payload['split']!='eval':continue
                if fmt in ('dpo','sft') and payload['split']!='train':continue
                s=one(c,'submissions',t['final_submission_id'])
                base={'id':t['id'],'external_id':t['external_id'],'project_id':ident,'schema_version':t['version'],
                      'split':payload['split'],'prompt':payload['prompt'],'label':t['final_label'],
                      'rationale':s['rationale'],'source_submission_id':s['id'],'adjudicated':bool(t['adjudicated_by'])}
                if fmt=='dpo':
                    if p['task_type']!='preference' or t['final_label'] not in ('A','B'):continue
                    a,b=payload['response_a'],payload['response_b']
                    rows.append({**base,'chosen':a if t['final_label']=='A' else b,'rejected':b if t['final_label']=='A' else a})
                elif fmt=='sft':
                    answer=s['answer'] if p['task_type']=='text' else payload['response_a'] if t['final_label']=='A' else payload['response_b'] if t['final_label']=='B' else None
                    if answer:rows.append({**base,'messages':[{'role':'user','content':payload['prompt']},{'role':'assistant','content':answer}]})
                else:rows.append({**base,'response_a':payload['response_a'],'response_b':payload['response_b'],'answer':s['answer'],'rubric':json.loads(s['rubric'])})
            return '\n'.join(dumps(x) for x in rows)+('\n' if rows else '')

    def create_experiment(self,user,data):
        role(user,'admin','reviewer');ident=data.get('project_id');name=text(data.get('name'),'实验名称',2,120)
        predictions=data.get('predictions');require(isinstance(predictions,list) and 1<=len(predictions)<=5000,'提供 1–5000 条模型预测')
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident);require(p['task_type']!='text','自由文本需要单独的人工评分实验')
            eval_tasks=[dict(t) for t in c.execute("SELECT * FROM tasks WHERE project_id=? AND status='completed' AND gold_label IS NULL",(ident,)) if json.loads(t['payload'])['split']=='eval']
            truth={t['external_id']:t['final_label'] for t in eval_tasks}
            allowed_labels=set(json.loads(p['config'])['labels'])|{label for t in eval_tasks for label in json.loads(t['config'])['labels']}
            require(truth,'先完成至少一条独立 eval 切分任务并通过验收')
            models={}
            for v in predictions:
                require(isinstance(v,dict),'预测必须为对象')
                model=text(v.get('model'),'模型标识',1,120);external=text(v.get('external_id'),'样本编号',1,120)
                label=text(v.get('label'),'预测标签',1,80);require(label in allowed_labels,'预测标签不属于项目标签集')
                models.setdefault(model,{})
                require(external not in models[model],'同一模型包含重复样本预测')
                models[model][external]=label
            require(1<=len(models)<=10,'每次比较 1–10 个模型')
            report={'evaluation_size':len(truth),'golden_set_hash':hashlib.sha256(dumps(truth).encode()).hexdigest(),'models':[],
                    'note':'只计算已冻结验收的 eval 样本；漏答按未通过计入全量准确率，另外报告覆盖率。不会训练或调用模型。'}
            for model,preds in models.items():
                overlap=set(preds)&set(truth);correct=sum(preds[x]==truth[x] for x in overlap)
                report['models'].append({'model':model,'matched':len(overlap),'correct':correct,'accuracy':correct/len(truth),
                 'coverage':len(overlap)/len(truth),'accuracy_on_covered':correct/len(overlap) if overlap else None,
                 'extra_predictions':len(set(preds)-set(truth))})
            eid=uid('exp_');c.execute('INSERT INTO experiments VALUES(?,?,?,?,?,?)',(eid,name,ident,dumps(report),user['id'],time.time()))
            audit(c,user['id'],'experiment.compared',eid,{'eval_size':len(truth),'models':list(models)})
        return {'id':eid,**report}

    def experiments(self,user):
        role(user,'admin','reviewer','finance')
        with self.db.transaction() as c:return [{**dict(r),'report':json.loads(r['report'])} for r in c.execute('SELECT * FROM experiments ORDER BY created_at DESC')]

    def upload(self,user,data):
        role(user,'admin');filename=text(data.get('filename'),'文件名',1,200)
        try:content=base64.b64decode(data.get('content_base64',''),validate=True)
        except (ValueError,TypeError) as exc:raise Problem(400,'附件编码无效') from exc
        require(0<len(content)<=8*1024*1024,'附件大小须为 1 B–8 MB')
        mime=None
        if content.startswith(b'\x89PNG\r\n\x1a\n'):mime='image/png'
        elif content.startswith(b'\xff\xd8\xff'):mime='image/jpeg'
        elif content.startswith(b'RIFF') and content[8:12]==b'WEBP':mime='image/webp'
        elif content.startswith(b'RIFF') and content[8:12]==b'WAVE':mime='audio/wav'
        elif content.startswith(b'ID3') or content[:2] in (b'\xff\xfb',b'\xff\xf3',b'\xff\xf2'):mime='audio/mpeg'
        require(mime,'只接受 PNG/JPEG/WebP/WAV/MP3；不接受可执行文件、HTML、SVG')
        ident=hashlib.sha256(content).hexdigest()
        with self.db.transaction(True) as c:
            (self.uploads/ident).write_bytes(content)
            c.execute('INSERT OR IGNORE INTO attachments VALUES(?,?,?,?,?,?)',(ident,filename,mime,len(content),user['id'],time.time()))
            audit(c,user['id'],'attachment.created',ident,{'size':len(content),'mime':mime})
        return {'id':ident,'mime':mime,'filename':filename,'size':len(content)}

    def attachment(self,user,ident):
        role(user,'admin','reviewer','expert')
        with self.db.transaction() as c:
            a=one(c,'attachments',ident)
            if user['role']=='expert':
                allowed=any(ident in json.loads(t['payload']).get('attachment_ids',[]) for t in c.execute("SELECT t.payload FROM tasks t JOIN assignments a ON a.task_id=t.id WHERE a.user_id=? AND a.state NOT IN ('expired','released')",(user['id'],)))
                require(allowed,'无权读取附件',403)
            return a,(self.uploads/ident).read_bytes()

    def integrations(self,user):
        role(user,'admin')
        from .integrations import configuration
        with self.db.transaction() as c:
            return {**configuration(),'crowdkit_available':crowdkit_available(),
                    'outbox':[dict(r) for r in c.execute('SELECT id,kind,state,attempts,error,created_at,delivered_at FROM outbox ORDER BY created_at DESC LIMIT 100')],
                    'productionReady':False}

    def sync_integrations(self,user):
        role(user,'admin')
        from .integrations import send_score
        with self.db.transaction() as c:
            items=[dict(r) for r in c.execute("SELECT * FROM outbox WHERE state!='delivered' LIMIT 5")]
        results=[]
        for item in items:
            try:
                send_score(json.loads(item['payload']));state='delivered';error=None
            except Exception as exc:state='failed';error=f'{type(exc).__name__}: {str(exc)[:300]}'
            with self.db.transaction(True) as c:
                c.execute('UPDATE outbox SET state=?,attempts=attempts+1,error=?,delivered_at=? WHERE id=?',
                 (state,error,time.time() if state=='delivered' else None,item['id']))
                audit(c,user['id'],'integration.'+state,item['id'],{'error':error})
            results.append({'id':item['id'],'state':state,'error':error})
        return {'results':results}
