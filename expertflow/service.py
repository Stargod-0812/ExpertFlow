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
import re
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

_CSV_FORMULA=tuple('=+-@')
_SECRET_KEYS={'password','token','csrf','secret','authorization','cookie'}

def _csv_cell(value):
    if value is None:text_value=''
    elif isinstance(value,(dict,list)):text_value=json.dumps(value,ensure_ascii=False)
    else:text_value=str(value)
    return "'"+text_value if text_value.lstrip().startswith(_CSV_FORMULA) else text_value

def _import_suggestion(message):
    text_value=message or ''
    if '附件' in text_value: return '先上传附件，把返回的 ID 放进 attachment_ids。'
    if '预算' in text_value: return '提高预算，或减少任务、份数。'
    if '相同题目' in text_value or '重复' in text_value: return '改掉重复的题目或候选回答，或删除多余行。'
    if '回答 A' in text_value: return '补上回答 A 和回答 B。'
    if 'Gold' in text_value: return 'Gold 标签必须属于项目标签，撰写任务不能带 Gold。'
    if 'split' in text_value: return 'split 只能是 train 或 eval。'
    return '按这一行的错误说明改完后再预检。'

def _redact(value):
    if isinstance(value,dict):
        return {key:('[redacted]' if str(key).lower() in _SECRET_KEYS else _redact(item)) for key,item in value.items()}
    if isinstance(value,list):return [_redact(item) for item in value]
    return value

def _backup_name(value):
    if not isinstance(value,str):return None
    value=value.strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.sqlite3',value):return None
    return value

_RULE_LABELS=(
    ('reward_cents','单份报酬（分）'),
    ('budget_cents','预算上限（分）'),
    ('redundancy','独立作业份数'),
    ('lease_minutes','领取时限（分钟）'),
    ('min_rationale','最短理由字数'),
    ('risk','风险等级'),
    ('labels','允许结论'),
    ('criteria','评价维度'),
    ('instructions','作业指引'),
)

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
        total=accepted+rejected
        return {'total':r['total'],'accepted':accepted,'rejected':rejected,
                'acceptance_rate':accepted/total if total else None,
                'smoothed_quality':(accepted+2)/(total+4),
                'sample_size':total,
                'evidence': 'insufficient' if total<3 else 'observed',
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
                held=list(c.execute("""SELECT a.id,a.draft FROM assignments a WHERE a.user_id=? AND (
                    a.state='claimed' OR (a.state='rework' AND NOT EXISTS (
                      SELECT 1 FROM appeals ap JOIN submissions s ON s.id=ap.submission_id
                      WHERE s.assignment_id=a.id AND ap.status='open')))""",(ident,)))
                for row in held:self._archive_draft(c,row['id'],row['draft'],'suspended')
                if held:
                    c.executemany("UPDATE assignments SET state='released',draft='{}' WHERE id=?",[(row['id'],) for row in held])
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
            committed=self._committed_cents(c,ident)
            require(conf['budget_cents']>=committed,'新预算不能低于已有任务预留成本')
            c.execute('UPDATE projects SET config=?,version=? WHERE id=?',(dumps(conf),version,ident))
            c.execute('INSERT INTO project_versions VALUES(?,?,?,?)',(ident,version,dumps(conf),time.time()))
            audit(c,user['id'],'project.config_version',ident,{'version':version,'affects':'future_tasks_only'})
        return {'version':version,'message':'新版本仅作用于之后导入的任务，已有任务保留原规则与单价。'}

    def _committed_cents(self,c,project_id):
        rows=c.execute("SELECT config FROM tasks WHERE project_id=? AND status!='cancelled'",(project_id,))
        return sum(json.loads(r['config'])['reward_cents']*json.loads(r['config'])['redundancy'] for r in rows)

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
        role(user,'admin');items=data.get('items');exclude_invalid=data.get('exclude_invalid')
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
            if isinstance(data.get('mapping'),dict):items=self._apply_mapping(items,data['mapping'])
        require(isinstance(items,list) and 1<=len(items)<=500,'每批导入 1–500 条任务')
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident);require(p['status']!='closed','已归档项目不能导入')
            conf=json.loads(p['config']);new=[];seen=set();excluded=[];skipped=0
            fingerprints={}
            def fingerprint(payload):
                return hashlib.sha256(dumps([str(payload.get(k,'')).strip() for k in ('prompt','response_a','response_b','context')]+[payload.get('attachment_ids',[])]).encode()).hexdigest()
            for stored in c.execute('SELECT payload FROM tasks WHERE project_id=?',(ident,)):
                old_payload=json.loads(stored['payload']);fingerprints[fingerprint(old_payload)]=old_payload['split']
            for i,item in enumerate(items):
                external=None;seen_before=set(seen);fp_before=dict(fingerprints)
                try:
                    require(isinstance(item,dict),f'第 {i+1} 条必须是对象')
                    external=text(str(item.get('external_id') or f'import-{uid()}'),'外部编号',1,120)
                    require(external not in seen,f'导入文件中 external_id 重复：{external}')
                    seen.add(external)
                    if c.execute('SELECT 1 FROM tasks WHERE project_id=? AND external_id=?',(ident,external)).fetchone():
                        skipped+=1;continue
                    prompt=text(item.get('prompt'),'题目',1,50000)
                    payload={'prompt':prompt,'response_a':text(item.get('response_a',''),'回答 A',0,50000),
                             'response_b':text(item.get('response_b',''),'回答 B',0,50000),
                             'context':text(item.get('context',''),'参考材料',0,50000),
                         'split':item.get('split','train'),'trace_id':text(item.get('trace_id',''),'Trace ID',0,200),
                         'source_group':text(item.get('source_group') or '','来源组',0,120),
                         'attachment_ids':item.get('attachment_ids',[])}
                    require(payload['split'] in ('train','eval'),'split 须为 train 或 eval')
                    fp=fingerprint(payload)
                    require(fp not in fingerprints,'发现相同题目与候选回答，已拒绝导入')
                    fingerprints[fp]=payload['split']
                    if p['task_type']=='preference':require(payload['response_a'] and payload['response_b'],'偏好评测必须提供回答 A、B')
                    ids=payload['attachment_ids'];require(isinstance(ids,list) and len(ids)<=8,'附件最多 8 个')
                    for att in ids:require(isinstance(att,str) and c.execute('SELECT 1 FROM attachments WHERE id=?',(att,)).fetchone(),'附件不存在')
                    gold=item.get('gold_label') or None
                    if gold:require(gold in conf['labels'] and p['task_type']!='text','Gold 标签无效或任务不支持 Gold')
                    new.append((uid('t_'),ident,external,dumps(payload),gold,dumps(conf),p['version'],time.time()))
                except Problem as exc:
                    if exclude_invalid is not True:raise
                    seen.clear();seen.update(seen_before);fingerprints.clear();fingerprints.update(fp_before)
                    if not isinstance(external,str):
                        raw=item.get('external_id') if isinstance(item,dict) else None
                        external='' if raw is None else str(raw)
                    excluded.append({'index':i,'external_id':external,'message':exc.message})
            if exclude_invalid is True and not new and excluded:
                raise Problem(400,'排除错误行之后没有可导入的任务')
            committed=self._committed_cents(c,ident)
            cost=len(new)*conf['reward_cents']*conf['redundancy']
            require(committed+cost<=conf['budget_cents'],'项目预算不足：请提高预算或减少任务/重复份数')
            c.executemany('INSERT INTO tasks(id,project_id,external_id,payload,gold_label,config,version,created_at) VALUES(?,?,?,?,?,?,?,?)',new)
            audit(c,user['id'],'tasks.imported',ident,{'created':len(new),'skipped':skipped,'reserved_cents':cost,'excluded':excluded})
        return {'created':len(new),'skipped':skipped,'task_ids':[r[0] for r in new],'excluded':excluded}

    def projects(self,user):
        with self.db.transaction() as c:
            result=[]
            for r in c.execute('SELECT * FROM projects ORDER BY created_at DESC'):
                if user['role']=='expert' and r['status'] not in ('active','paused'):continue
                p=projectdict(r);p['stats']=self._project_stats(c,p['id'])
                if user['role']=='expert':
                    p['stats']['earned_cents']=c.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE project_id=? AND user_id=?',(p['id'],user['id'])).fetchone()[0]
                    p['stats'].pop('reserved_cents',None)
                result.append(p)
            return result

    def _project_stats(self,c,ident):
        task_rows=list(c.execute('SELECT * FROM tasks WHERE project_id=?',(ident,)))
        states=Counter(r['status'] for r in task_rows)
        submitted=c.execute('SELECT COUNT(*) FROM submissions s JOIN assignments a ON a.id=s.assignment_id JOIN tasks t ON t.id=a.task_id WHERE t.project_id=?',(ident,)).fetchone()[0]
        ledger=c.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE project_id=?',(ident,)).fetchone()[0]
        return {'tasks':len(task_rows),'completed':states['completed'],'adjudication':states['adjudication'],
                'submissions':submitted,'earned_cents':ledger,
                'reserved_cents':sum(json.loads(r['config'])['reward_cents']*json.loads(r['config'])['redundancy'] for r in task_rows if r['status']!='cancelled'),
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
                evidence='证据不足，不据此判定质量' if met['evidence']=='insufficient' else f"平滑验收率 {met['smoothed_quality']:.0%}（样本 {met['sample_size']}）"
                matches.append({'user':public_user(r),'score':score,'metrics':met,
                                'explanation':f"领域已认证；{evidence}；在手任务 {met['open_assignments']}"})
            p['matches']=sorted(matches,key=lambda x:x['score'],reverse=True)
            return p

    def _archive_draft(self,c,assignment_id,content,reason):
        if content and content not in ('{}','null',''):
            c.execute('INSERT INTO draft_archive(assignment_id,content,reason,created_at) VALUES(?,?,?,?)',(assignment_id,content,reason,time.time()))

    def _notify(self,c,user_id,title,body,entity=''):
        c.execute('INSERT INTO notifications(id,user_id,title,body,entity_ref,created_at) VALUES(?,?,?,?,?,?)',
                  (uid('n_'),user_id,title,body,entity,time.time()))

    def _bump_lease(self,c,assignment_id):
        current=c.execute('SELECT COALESCE(MAX(epoch),0) FROM lease_epochs WHERE assignment_id=?',(assignment_id,)).fetchone()[0]
        epoch=current+1
        c.execute('UPDATE lease_epochs SET active=0 WHERE assignment_id=?',(assignment_id,))
        c.execute('INSERT INTO lease_epochs(assignment_id,epoch,active,created_at) VALUES(?,?,1,?)',(assignment_id,epoch,time.time()))
        return epoch

    def _active_epoch(self,c,assignment_id):
        row=c.execute('SELECT epoch FROM lease_epochs WHERE assignment_id=? AND active=1',(assignment_id,)).fetchone()
        return row['epoch'] if row else None

    def _require_epoch(self,c,assignment_id,data):
        current=self._active_epoch(c,assignment_id)
        if current is None:return
        sent=data.get('lease_epoch') if isinstance(data,dict) else None
        require(type(sent) is int and sent==current,'租约已更换或缺少租约代数，请刷新页面后继续。旧租约不能提交。',409)

    def expire_due(self):
        with self.db.transaction(True) as c:self._expire(c)

    def _expire(self,c):
        expired=list(c.execute("SELECT id,task_id,user_id,draft FROM assignments WHERE state='claimed' AND expires_at<?",(time.time(),)))
        for r in expired:
            self._archive_draft(c,r['id'],r['draft'],'expired')
            # 作业权释放与原稿分开：到期只失效租约，不清空草稿。
            c.execute("UPDATE assignments SET state='expired' WHERE id=?",(r['id'],))
            self._bump_lease(c,r['id'])
            audit(c,'system','assignment.expired',r['id'],{'task_id':r['task_id'],'draft_preserved':True})
            self._notify(c,r['user_id'],'领取已到期','作业权已释放，原稿仍保留。重新领取后才能继续编辑。',r['id'])

    def _task_view(self,c,t,user,include_payload=False):
        p=one(c,'projects',t['project_id']);conf=json.loads(t['config'])
        active=c.execute("SELECT COUNT(*) FROM assignments WHERE task_id=? AND state NOT IN ('released','expired')",(t['id'],)).fetchone()[0]
        mine=c.execute('SELECT * FROM assignments WHERE task_id=? AND user_id=?',(t['id'],user['id'])).fetchone()
        payload=json.loads(t['payload'])
        out={'id':t['id'],'project_id':t['project_id'],'project_name':p['name'],'external_id':t['external_id'],
             'domain':p['domain'],'task_type':p['task_type'],'status':t['status'],'version':t['version'],
             'config':conf,'slots':max(0,conf['redundancy']-active),'created_at':t['created_at'],
             'assignment':dict(mine) if mine else None,'preview':payload['prompt'][:130]}
        if mine:
            out['assignment']['draft']=json.loads(mine['draft'])
            epoch=self._active_epoch(c,mine['id'])
            if epoch:out['assignment']['lease_epoch']=epoch
            if mine['state'] in ('expired','released'):
                archived=c.execute("SELECT 1 FROM draft_archive WHERE assignment_id=? AND content NOT IN ('{}','null','')",(mine['id'],)).fetchone()
                out['assignment']['recoverable']=bool(out['assignment']['draft']) or bool(archived)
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
            # 重新领取沿用已保留的原稿，并更换租约代数，旧代数不能再写入。
            c.execute("UPDATE assignments SET state='claimed',claimed_at=?,expires_at=? WHERE id=?",(now,now+conf['lease_minutes']*60,ident))
        else:
            c.execute('INSERT INTO assignments VALUES(?,?,?,?,?,?,?,?)',(ident,task_id,expert_id,'claimed',now,now+conf['lease_minutes']*60,'{}',conf['reward_cents']))
        epoch=self._bump_lease(c,ident)
        audit(c,actor,'assignment.claimed',ident,{'expert_id':expert_id,'task_id':task_id,'lease_epoch':epoch})
        return {'id':ident,'existing':False,'lease_epoch':epoch}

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
        self.expire_due()
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident);require(a['user_id']==user['id'],'无权编辑此任务',403)
            require(a['state'] in ('claimed','rework'),'当前作业状态不能保存草稿',409)
            require(a['state']=='rework' or a['expires_at']>time.time(),'领取已超时，请重新领取',409)
            self._require_epoch(c,ident,data)
            safe={k:data[k] for k in ('label','rationale','rubric','answer') if k in data}
            if 'quotes' in data:
                task=one(c,'tasks',a['task_id'])
                safe['quotes']=self._normalize_quotes(json.loads(task['payload']), data.get('quotes'))
            c.execute('UPDATE assignments SET draft=? WHERE id=?',(dumps(safe),ident))
        return {'saved_at':time.time()}

    def release(self,user,ident):
        role(user,'expert')
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident);require(a['user_id']==user['id'],'无权释放此任务',403)
            require(a['state']=='claimed','仅未提交的任务可以释放',409)
            self._archive_draft(c,ident,a['draft'],'released')
            c.execute("UPDATE assignments SET state='released',draft='{}' WHERE id=?",(ident,))
            self._bump_lease(c,ident)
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
            self._archive_draft(c,ident,a['draft'],'reclaimed')
            c.execute("UPDATE assignments SET state='released',draft='{}' WHERE id=?",(ident,))
            self._bump_lease(c,ident)
            audit(c,user['id'],'assignment.reclaimed',ident,{'reason':reason,'expert_id':a['user_id']})
        return {'ok':True,'message':'名额已回收；原提交与审核记录保留，未产生应付。'}

    def submit(self,user,ident,data):
        role(user,'expert');require(user['status']=='approved','当前账号不能提交',403)
        self.expire_due()
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident);require(a['user_id']==user['id'],'无权提交此作业',403)
            require(a['state'] in ('claimed','rework'),'作业已经提交或已失效',409)
            require(a['state']=='rework' or a['expires_at']>time.time(),'任务已超时，请重新领取',409)
            self._require_epoch(c,ident,data)
            open_appeal=c.execute("SELECT 1 FROM appeals ap JOIN submissions s ON s.id=ap.submission_id WHERE s.assignment_id=? AND ap.status='open'",(ident,)).fetchone()
            require(not open_appeal,'请等待申诉处理完成后再提交修订',409)
            t=one(c,'tasks',a['task_id']);p=one(c,'projects',t['project_id']);conf=json.loads(t['config'])
            require(t['status']!='quarantined','任务已隔离，不能继续提交',409)
            label=data.get('label');require(label in conf['labels'],'请选择有效结论')
            rationale=text(data.get('rationale'),'评测理由',5,10000)
            answer=text(data.get('answer',''),'撰写答案',0,50000)
            if p['task_type']=='text':require(len(answer)>=10,'撰写任务需至少 10 字答案')
            rubric=data.get('rubric',{});require(isinstance(rubric,dict) and set(rubric)==set(conf['criteria']),'请逐项完成评价维度')
            require(all(type(v) is int and not isinstance(v,bool) and v in (0,1) for v in rubric.values()),'评价维度只能取 0/1')
            quotes=self._normalize_quotes(json.loads(t['payload']), data.get('quotes') or [])
            others=[r[0] for r in c.execute("SELECT s.label FROM submissions s JOIN assignments a ON a.id=s.assignment_id WHERE a.task_id=? AND a.id!=? AND s.status IN ('pending','accepted') AND s.revision=(SELECT MAX(revision) FROM submissions WHERE assignment_id=a.id)",(t['id'],ident))]
            duplicate=bool(c.execute('SELECT 1 FROM submissions s JOIN assignments a ON a.id=s.assignment_id WHERE a.user_id=? AND a.id!=? AND s.rationale=?',(user['id'],ident,rationale)).fetchone())
            flags=flags_for(t,conf,label,rationale,rubric,time.time()-a['claimed_at'],others,duplicate)
            revision=c.execute('SELECT COALESCE(MAX(revision),0)+1 FROM submissions WHERE assignment_id=?',(ident,)).fetchone()[0]
            sid=uid('s_');c.execute('INSERT INTO submissions(id,assignment_id,revision,label,rationale,answer,rubric,flags,status,created_at,quotes) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
             (sid,ident,revision,label,rationale,answer,dumps(rubric),dumps(flags),'pending',time.time(),dumps(quotes)))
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
            x=dict(r);x['rubric']=json.loads(x['rubric']);x['quotes']=json.loads(x.get('quotes') or '[]')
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
            self._notify(c,a['user_id'],'作业已审核','审核结论已保存。通过会生成应付；退回可以修订或申诉。',ident)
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
            if user['role']!='expert':
                for b in batches:
                    b['confirmed_cents']=self._confirmed_cents(c,b['id'])
                    b['remaining_cents']=max(0,b['total_cents']-b['confirmed_cents'])
                    b['evidence']=[dict(e) for e in c.execute('SELECT id,external_ref,amount_cents,recorded_by,created_at FROM payment_evidence WHERE batch_id=? ORDER BY created_at',(b['id'],))]
            for row in rows:
                extra=c.execute("SELECT COALESCE(SUM(amount_cents),0) FROM ledger_adjustments WHERE ledger_id=? AND status='approved'",(row['id'],)).fetchone()[0]
                row['adjustment_cents']=extra
                row['net_cents']=row['amount_cents']+extra
                row['adjustments']=[dict(a) for a in c.execute('SELECT id,amount_cents,status,reason FROM ledger_adjustments WHERE ledger_id=? ORDER BY created_at',(row['id'],))]
            return {'entries':rows,'batches':batches,'currency':'CNY','payment_provider':'none',
                    'totals':{s:sum((r['net_cents'] if s=='payable' else r['amount_cents']) for r in rows if r['status']==s) for s in ('payable','batched','partially_confirmed','externally_paid')},
                    'notice':'此处为应付账本与外部付款核验，不会发起真实转账。部分核验不会显示为全额完成。'}

    def create_batch(self,user,data):
        role(user,'admin','finance');ids=data.get('ledger_ids')
        require(isinstance(ids,list) and 1<=len(ids)<=500 and len(set(ids))==len(ids),'请选择不重复的应付记录')
        with self.db.transaction(True) as c:
            entries=[one(c,'ledger',x) for x in ids]
            require(all(e['status']=='payable' for e in entries),'部分记录已进入结算批次，请刷新',409)
            for entry in entries:
                require(not c.execute("SELECT 1 FROM ledger_adjustments WHERE ledger_id=? AND status='appealed'",(entry['id'],)).fetchone(),'有调整正在申诉，暂不能进入批次',409)
            nets=[self._net_cents(c,e) for e in entries]
            ident=uid('pay_');total=sum(nets)
            c.execute('INSERT INTO payout_batches(id,total_cents,created_by,created_at) VALUES(?,?,?,?)',(ident,total,user['id'],time.time()))
            c.executemany("UPDATE ledger SET status='batched',batch_id=? WHERE id=?",[(ident,x) for x in ids])
            audit(c,user['id'],'payout.prepared',ident,{'count':len(ids),'total_cents':total})
        return {'id':ident,'total_cents':total}

    def _fingerprint(self,payload):
        return hashlib.sha256(dumps([str(payload.get(k,'')).strip() for k in ('prompt','response_a','response_b','context')]+[payload.get('attachment_ids') or []]).encode()).hexdigest()

    def _eval_groups(self,c,project_id):
        groups=set()
        for row in c.execute('SELECT payload FROM tasks WHERE project_id=?',(project_id,)):
            payload=json.loads(row['payload'])
            if payload.get('split')=='eval' and payload.get('source_group'):
                groups.add(payload['source_group'])
        return groups

    def _training_held(self,payload,eval_groups):
        group=payload.get('source_group') or ''
        return bool(payload.get('split')=='train' and group and group in eval_groups)

    def _normalize_quotes(self,payload,quotes):
        if quotes is None:return []
        require(isinstance(quotes,list) and len(quotes)<=8,'引用最多 8 处')
        normalized=[]
        for item in quotes:
            require(isinstance(item,dict),'引用格式无效')
            source=item.get('source')
            require(source in ('prompt','context','response_a','response_b'),'引用来源无效')
            start,end=item.get('start'),item.get('end')
            require(type(start) is int and type(end) is int and not isinstance(start,bool) and not isinstance(end,bool),'引用位置必须是整数')
            body=str(payload.get(source) or '')
            require(0<=start<end<=len(body) and end-start<=240,'引用必须是当前内容里不超过 240 字的片段')
            digest=hashlib.sha256(body[start:end].encode()).hexdigest()
            sent=item.get('sha256')
            if sent is not None:
                require(sent==digest,'引用片段与当前内容不一致',409)
            normalized.append({'source':source,'start':start,'end':end,'sha256':digest})
        return normalized

    def _net_cents(self,c,entry):
        extra=c.execute("SELECT COALESCE(SUM(amount_cents),0) FROM ledger_adjustments WHERE ledger_id=? AND status='approved'",(entry['id'],)).fetchone()[0]
        net=entry['amount_cents']+extra
        require(net>0,'调整后没有可支付金额',409)
        return net

    def _confirmed_cents(self,c,batch_id):
        return c.execute('SELECT COALESCE(SUM(amount_cents),0) FROM payment_evidence WHERE batch_id=?',(batch_id,)).fetchone()[0]

    def confirm_batch(self,user,ident,data):
        role(user,'admin','finance');ref=text(data.get('external_ref'),'外部付款凭证编号',4,200)
        require(data.get('confirmation')=='已核验外部付款凭证','请输入“已核验外部付款凭证”进行确认')
        with self.db.transaction(True) as c:
            batch=one(c,'payout_batches',ident)
            existing=c.execute('SELECT 1 FROM payment_evidence WHERE batch_id=? AND external_ref=?',(ident,ref)).fetchone()
            if existing or (batch['status']=='externally_paid' and batch['external_ref']==ref):
                paid=self._confirmed_cents(c,ident) or batch['total_cents']
                return {'ok':True,'idempotent':True,'no_transfer_executed':True,'status':batch['status'],
                        'confirmed_cents':paid,'remaining_cents':max(0,batch['total_cents']-paid)}
            require(batch['status']!='disputed','批次正在核查，不能登记新的付款凭证',409)
            require(batch['status'] in ('prepared','partially_confirmed'),'批次当前不能确认付款',409)
            require(batch['created_by']!=user['id'],'批次创建人与付款核验人须为不同账号',403)
            require(not c.execute('SELECT 1 FROM payment_evidence WHERE external_ref=? AND batch_id!=?',(ref,ident)).fetchone(),'该凭证已用于另一批次',409)
            require(not c.execute('SELECT 1 FROM payout_batches WHERE external_ref=? AND id!=? AND status!=?',(ref,ident,'cancelled')).fetchone(),'该凭证已用于另一批次',409)
            confirmed=self._confirmed_cents(c,ident);remaining=batch['total_cents']-confirmed
            require(remaining>0,'批次已全额核验',409)
            if 'amount_cents' in data and data.get('amount_cents') is not None:
                amount=integer(data.get('amount_cents'),'核验金额（分）',1,remaining)
            else:amount=remaining
            c.execute('INSERT INTO payment_evidence(id,batch_id,external_ref,amount_cents,recorded_by,created_at) VALUES(?,?,?,?,?,?)',
                      (uid('ev_'),ident,ref,amount,user['id'],time.time()))
            paid=confirmed+amount
            if paid<batch['total_cents']:
                status='partially_confirmed'
                c.execute("UPDATE payout_batches SET status=?,external_ref=? WHERE id=?",(status,ref,ident))
                c.execute("UPDATE ledger SET status='partially_confirmed' WHERE batch_id=?",(ident,))
            else:
                status='externally_paid'
                c.execute("UPDATE payout_batches SET status='externally_paid',external_ref=?,acknowledged_at=?,acknowledged_by=? WHERE id=?",
                          (ref,time.time(),user['id'],ident))
                c.execute("UPDATE ledger SET status='externally_paid' WHERE batch_id=?",(ident,))
            audit(c,user['id'],'payout.external_acknowledgement',ident,{'reference':ref,'amount_cents':amount,'status':status,'no_transfer_executed':True})
        return {'ok':True,'no_transfer_executed':True,'status':status,'confirmed_cents':paid,'remaining_cents':batch['total_cents']-paid,'fully_confirmed':status=='externally_paid'}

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
            result['inbox']=self._inbox(c,user,result)
        result['projects']=self.projects(user);return result

    def _inbox(self,c,user,metrics):
        items=[]
        if user['role'] in ('admin','reviewer') and metrics.get('pending_reviews'):
            items.append({'id':'reviews','title':f"{metrics['pending_reviews']} 份作业待审核",'href':'#quality','severity':'action'})
        if user['role'] in ('admin','reviewer') and metrics.get('adjudications'):
            items.append({'id':'adjudications','title':f"{metrics['adjudications']} 个任务待仲裁",'href':'#quality','severity':'action'})
        if user['role']=='admin' and metrics.get('applications_pending'):
            items.append({'id':'applications','title':f"{metrics['applications_pending']} 份入驻申请待审",'href':'#applications','severity':'action'})
        if user['role'] in ('admin','finance'):
            payable=c.execute("SELECT COUNT(*) FROM ledger WHERE status='payable'").fetchone()[0]
            partial=c.execute("SELECT COUNT(*) FROM payout_batches WHERE status='partially_confirmed'").fetchone()[0]
            if payable:items.append({'id':'payable','title':f"{payable} 笔应付尚未进入批次",'href':'#settlement','severity':'info'})
            if partial:items.append({'id':'partial','title':f"{partial} 个批次只完成部分核验",'href':'#finance/payables','severity':'warning'})
        return items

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
            eval_groups=self._eval_groups(c,ident)
            for t0 in c.execute('SELECT * FROM tasks WHERE project_id=? ORDER BY external_id',(ident,)):
                t=dict(t0);payload=json.loads(t['payload'])
                held=self._training_held(payload, eval_groups)
                if fmt=='tasks':
                    rows.append({'external_id':t['external_id'],**payload,'gold_label':t['gold_label'],'training_blocked':held});continue
                if fmt=='labelllm':
                    if held:continue
                    from .integrations import labelllm_export_row
                    rows.append(labelllm_export_row(t,payload));continue
                if t['status']!='completed' or t['gold_label']:continue
                if fmt=='eval' and payload['split']!='eval':continue
                if fmt in ('dpo','sft') and payload['split']!='train':continue
                if fmt in ('dpo','sft') and payload.get('source_group') and payload.get('source_group') in eval_groups:continue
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

    def read_receipt(self,user,key,payload):
        require(isinstance(key,str) and 8<=len(key)<=200,'幂等键无效')
        digest=hashlib.sha256(dumps(payload).encode()).hexdigest()
        with self.db.transaction() as c:
            row=c.execute('SELECT payload_hash,response FROM command_receipts WHERE user_id=? AND idempotency_key=?',(user['id'],key)).fetchone()
        if not row:return None
        require(row['payload_hash']==digest,'同一幂等键不能重复用于不同请求',409)
        return json.loads(row['response'])

    def save_receipt(self,user,key,payload,response):
        digest=hashlib.sha256(dumps(payload).encode()).hexdigest()
        with self.db.transaction(True) as c:
            c.execute('INSERT OR IGNORE INTO command_receipts(user_id,idempotency_key,payload_hash,response,created_at) VALUES(?,?,?,?,?)',
                      (user['id'],key,digest,dumps(response),time.time()))

    def notifications(self,user,data=None,ident=None):
        with self.db.transaction(data is not None) as c:
            if ident and data and data.get('read') is True:
                c.execute('UPDATE notifications SET read_at=? WHERE id=? AND user_id=? AND read_at IS NULL',(time.time(),ident,user['id']))
                return {'ok':True}
            rows=[dict(r) for r in c.execute('SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 50',(user['id'],))]
            return {'items':rows,'unread':sum(r['read_at'] is None for r in rows)}

    def draft_history(self,user,ident):
        with self.db.transaction() as c:
            a=one(c,'assignments',ident)
            require(a['user_id']==user['id'] or user['role'] in ('admin','reviewer'),'无权查看此草稿',403)
            current=json.loads(a['draft']) if a['user_id']==user['id'] or user['role'] in ('admin','reviewer') else {}
            history=[dict(r) for r in c.execute('SELECT id,reason,created_at,content FROM draft_archive WHERE assignment_id=? ORDER BY id',(ident,))]
            if user['role']=='expert' and a['user_id']!=user['id']:
                history=[];current={}
            return {'state':a['state'],'draft':current,'archive':[{'id':h['id'],'reason':h['reason'],'created_at':h['created_at'],'content':json.loads(h['content'])} for h in history],
                    'note':'到期或释放后的原稿只读保留。恢复内容不会恢复已经失效的作业权。'}

    def _preview_rows(self,user,ident,data):
        role(user,'admin')
        items,fmt=self._parse_import(data)
        with self.db.transaction() as c:
            p=one(c,'projects',ident);conf=json.loads(p['config']);rows=[];errors=[]
            seen=set();fingerprints={};running=self._committed_cents(c,ident);unit=conf['reward_cents']*conf['redundancy']
            eval_groups=self._eval_groups(c,ident);file_eval=set()
            for stored in c.execute('SELECT payload FROM tasks WHERE project_id=?',(ident,)):
                old=json.loads(stored['payload']);fingerprints[self._fingerprint(old)]=old.get('split')
            for i,item in enumerate(items):
                row={'index':i+1,'external_id':str(item.get('external_id') or ''),'prompt':str(item.get('prompt') or '')[:80],'status':'ready','messages':[]}
                try:
                    require(isinstance(item,dict),'必须是对象')
                    external=text(str(item.get('external_id') or f'import-{i+1}'),'外部编号',1,120)
                    row['external_id']=external
                    if external in seen:raise Problem(400,'文件内编号重复')
                    seen.add(external)
                    if c.execute('SELECT 1 FROM tasks WHERE project_id=? AND external_id=?',(ident,external)).fetchone():
                        row['status']='skip';row['messages'].append('已存在，正式导入会跳过')
                    else:
                        payload={'prompt':item.get('prompt') or '','response_a':item.get('response_a') or '','response_b':item.get('response_b') or '','context':item.get('context') or '','attachment_ids':item.get('attachment_ids') or []}
                        fp=self._fingerprint(payload)
                        if fp in fingerprints:raise Problem(400,'发现相同题目与候选回答，已拒绝导入')
                        fingerprints[fp]=item.get('split') or 'train'
                    text(item.get('prompt') or '','题目',1,50000)
                    if p['task_type']=='preference' and not (item.get('response_a') and item.get('response_b')):
                        raise Problem(400,'偏好评测需要回答 A 和回答 B')
                    split=item.get('split') or 'train'
                    require(split in ('train','eval'),'split 须为 train 或 eval')
                    gold=item.get('gold_label') or None
                    if gold and (gold not in conf['labels'] or p['task_type']=='text'):raise Problem(400,'Gold 标签无效')
                    if row['status']!='skip':
                        ids=item.get('attachment_ids') or []
                        require(isinstance(ids,list) and len(ids)<=8,'附件最多 8 个')
                        for att in ids:
                            require(isinstance(att,str) and c.execute('SELECT 1 FROM attachments WHERE id=?',(att,)).fetchone(),'附件不存在')
                        if running+unit>conf['budget_cents']:raise Problem(400,'超出项目剩余预算')
                        running+=unit
                    group=str(item.get('source_group') or '').strip()
                    if split=='eval' and group:file_eval.add(group)
                    if row['status']=='ready' and split=='train' and group and group in (eval_groups|file_eval):
                        row['messages'].append('该来源组已有 eval，训练导出和 LabelLLM 桥接不会带出这一行')
                except Problem as exc:
                    row['status']='error';row['messages'].append(exc.message);errors.append(row)
                rows.append(row)
        summary={'rows':len(rows),'errors':len(errors),'ready':sum(r['status']=='ready' for r in rows),'skipped':sum(r['status']=='skip' for r in rows),'format':fmt}
        return summary,rows

    def preview_import(self,user,ident,data):
        summary,rows=self._preview_rows(user,ident,data)
        return {'summary':summary,'rows':rows[:100],'truncated':len(rows)>100,'will_publish':False}

    def import_error_report(self,user,ident,data):
        summary,rows=self._preview_rows(user,ident,data)
        errors=[row for row in rows if row['status']=='error']
        output=io.StringIO();writer=csv.writer(output)
        writer.writerow(['index','external_id','message','suggestion'])
        for row in errors:
            message='；'.join(row.get('messages') or [])
            writer.writerow([row['index'],_csv_cell(row.get('external_id') or ''),_csv_cell(message),_csv_cell(_import_suggestion(message))])
        return {'filename':'import-errors.csv','csv':'\ufeff'+output.getvalue(),'errors':len(errors),
                'preview_rows':min(100,summary['rows']),'truncated_preview':summary['rows']>100,
                'includes_source_text':False,'will_publish':False,
                'note':'报告含全部错误行，不含题目原文。预检列表仍只展示前 100 行。'}

    def _parse_import(self,data):
        items=data.get('items')
        fmt=data.get('format','jsonl')
        if isinstance(data.get('content'),str):
            content=data['content'];require(len(content)<=10_000_000,'导入文件超过 10 MB')
            mapping=data.get('mapping') if isinstance(data.get('mapping'),dict) else None
            try:
                if fmt=='csv':items=list(csv.DictReader(io.StringIO(content.lstrip('\ufeff'))))
                elif fmt=='json':items=json.loads(content)
                elif fmt=='jsonl':items=[json.loads(x) for x in content.splitlines() if x.strip()]
                elif fmt=='labelllm':
                    from .integrations import labelllm_import
                    items=labelllm_import(content)
                else:raise ValueError('不支持的导入格式')
            except (ValueError,KeyError,TypeError) as exc:raise Problem(400,'导入格式错误：'+str(exc)[:200]) from exc
            if mapping:items=self._apply_mapping(items,mapping)
        require(isinstance(items,list) and 1<=len(items)<=500,'每批导入 1–500 条任务')
        return items,fmt

    def _apply_mapping(self,items,mapping):
        fields=('external_id','prompt','response_a','response_b','context','split','gold_label','trace_id')
        out=[]
        for row in items:
            require(isinstance(row,dict),'映射只适用于对象行')
            mapped={}
            for dest in fields:
                src=mapping.get(dest) or dest
                if src in row and row[src] not in (None,''):mapped[dest]=row[src]
            out.append(mapped)
        return out

    def enqueue_job(self,user,data):
        role(user,'admin','reviewer','finance')
        kind=data.get('kind');require(kind in ('maintenance.expire','dataset.freeze'),'不支持的后台作业')
        if kind=='dataset.freeze':role(user,'admin','reviewer')
        ident=uid('job_')
        with self.db.transaction(True) as c:
            c.execute('INSERT INTO jobs(id,kind,status,payload,actor_id,created_at) VALUES(?,?,?,?,?,?)',
                      (ident,kind,'queued',dumps(data.get('payload') or {}),user['id'],time.time()))
            audit(c,user['id'],'job.queued',ident,{'kind':kind})
        return {'id':ident,'status':'queued','message':'已写入数据库队列。进程退出后仍会保留，可由 worker 继续。'}

    def jobs(self,user,ident=None):
        with self.db.transaction() as c:
            if ident:
                row=c.execute('SELECT * FROM jobs WHERE id=?',(ident,)).fetchone()
                require(row is not None,'作业不存在',404)
                require(row['actor_id']==user['id'] or user['role'] in ('admin',),'无权查看此作业',403)
                item=dict(row);item['payload']=json.loads(item['payload']);item['result']=json.loads(item['result']) if item['result'] else None
                return item
            rows=[]
            for r in c.execute('SELECT id,kind,status,error,attempts,created_at,finished_at,actor_id FROM jobs ORDER BY created_at DESC LIMIT 50'):
                if r['actor_id']==user['id'] or user['role']=='admin':rows.append(dict(r))
            return {'items':rows}

    def job_command(self,user,ident,action):
        require(action in ('cancel','retry'),'操作无效')
        with self.db.transaction(True) as c:
            row=one(c,'jobs',ident)
            require(row['actor_id']==user['id'] or user['role']=='admin','无权操作此作业',403)
            if action=='cancel':
                require(row['status'] in ('queued','running'),'当前状态不能取消',409)
                c.execute("UPDATE jobs SET status='cancelled',finished_at=?,error=? WHERE id=?",(time.time(),'用户取消',ident))
            else:
                require(row['status'] in ('failed','dead','cancelled'),'只有失败或已取消的作业可以重试',409)
                c.execute("UPDATE jobs SET status='queued',error=NULL,lease_until=NULL,finished_at=NULL WHERE id=?",(ident,))
            audit(c,user['id'],'job.'+action,ident)
        return {'ok':True,'status':'cancelled' if action=='cancel' else 'queued'}

    def pump_jobs(self,limit=5):
        now=time.time();claimed=[]
        with self.db.transaction(True) as c:
            rows=list(c.execute("SELECT * FROM jobs WHERE status='queued' OR (status='running' AND COALESCE(lease_until,0)<?) ORDER BY created_at LIMIT ?",(now,limit)))
            for r in rows:
                cur=c.execute("UPDATE jobs SET status='running',started_at=COALESCE(started_at,?),lease_until=?,attempts=attempts+1 WHERE id=? AND (status='queued' OR (status='running' AND COALESCE(lease_until,0)<?))",
                              (now,now+30,r['id'],now))
                if cur.rowcount:claimed.append(dict(r))
        done=[]
        for r in claimed:
            try:
                result=self._execute_job(r)
                with self.db.transaction(True) as c:
                    cur=c.execute("UPDATE jobs SET status='succeeded',result=?,finished_at=?,lease_until=NULL,error=NULL WHERE id=? AND status='running'",(dumps(result),time.time(),r['id']))
                done.append({'id':r['id'],'status':'succeeded' if cur.rowcount else 'cancelled'})
            except Exception as exc:
                with self.db.transaction(True) as c:
                    attempts=c.execute('SELECT attempts FROM jobs WHERE id=?',(r['id'],)).fetchone()[0]
                    status='dead' if attempts>=3 else 'queued'
                    cur=c.execute("UPDATE jobs SET status=?,error=?,finished_at=?,lease_until=NULL WHERE id=? AND status='running'",(status,f'{type(exc).__name__}: {str(exc)[:300]}',time.time() if status=='dead' else None,r['id']))
                done.append({'id':r['id'],'status':status if cur.rowcount else 'cancelled'})
        return {'processed':done}

    def _execute_job(self,row):
        payload=json.loads(row['payload'] or '{}')
        if row['kind']=='maintenance.expire':
            with self.db.transaction(True) as c:
                before=c.execute("SELECT COUNT(*) FROM assignments WHERE state='expired'").fetchone()[0]
                self._expire(c)
                after=c.execute("SELECT COUNT(*) FROM assignments WHERE state='expired'").fetchone()[0]
            return {'expired_delta':after-before}
        if row['kind']=='dataset.freeze':
            user=self.user(row['actor_id']);require(user,'作业缺少操作者',409)
            return self.freeze_dataset(user,payload.get('project_id'),{'note':payload.get('note') or '后台冻结'})
        raise Problem(400,'未知作业类型')

    def freeze_dataset(self,user,ident,data=None):
        role(user,'admin','reviewer');data=data or {}
        note=text(data.get('note') or '冻结当前可交付样本','说明',2,500)
        body=self.export_data(user,ident,'jsonl')
        lines=[x for x in body.splitlines() if x.strip()]
        digest=hashlib.sha256(body.encode()).hexdigest()
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident)
            version=c.execute('SELECT COALESCE(MAX(version),0)+1 FROM datasets WHERE project_id=?',(ident,)).fetchone()[0]
            did=uid('ds_')
            c.execute('INSERT INTO datasets(id,project_id,version,status,manifest_hash,item_count,created_by,created_at,note,body) VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (did,ident,version,'frozen',digest,len(lines),user['id'],time.time(),note,body))
            audit(c,user['id'],'dataset.frozen',did,{'version':version,'items':len(lines),'hash':digest,'project':p['name']})
        return {'id':did,'version':version,'status':'frozen','manifest_hash':digest,'item_count':len(lines)}

    def datasets(self,user,ident):
        role(user,'admin','reviewer','finance')
        with self.db.transaction() as c:
            one(c,'projects',ident)
            rows=[]
            for r in c.execute('SELECT * FROM datasets WHERE project_id=? ORDER BY version DESC',(ident,)):
                item=dict(r);item['has_body']=bool(item.get('body'));item.pop('body',None);rows.append(item)
            return rows

    def dataset_download(self,user,ident):
        role(user,'admin','reviewer')
        with self.db.transaction() as c:
            row=one(c,'datasets',ident)
            require(row['status']=='frozen','已停用的冻结版本不能下载',409)
            require(row.get('body'),'这个版本没有保存当时的交付正文',409)
            return {'body':row['body'],'manifest_hash':row['manifest_hash'],'filename':f"{row['project_id']}-v{row['version']}.jsonl"}

    def revoke_dataset(self,user,ident,data):
        role(user,'admin');reason=text(data.get('reason'),'撤销原因',5,1000)
        with self.db.transaction(True) as c:
            row=one(c,'datasets',ident);require(row['status']=='frozen','只有已冻结版本可以撤销可用性',409)
            c.execute("UPDATE datasets SET status='revoked',note=? WHERE id=?",(row['note']+' | 撤销：'+reason,ident))
            audit(c,user['id'],'dataset.revoked',ident,{'reason':reason,'manifest_hash':row['manifest_hash']})
        return {'ok':True,'status':'revoked','manifest_hash':row['manifest_hash']}

    def quarantine_task(self,user,ident,data):
        role(user,'admin');reason=text(data.get('reason'),'隔离原因',5,1000)
        with self.db.transaction(True) as c:
            t=one(c,'tasks',ident);require(t['status'] in ('open','adjudication','completed'),'当前状态不能隔离',409)
            c.execute('INSERT OR REPLACE INTO task_holds(task_id,previous_status,created_at) VALUES(?,?,?)',(ident,t['status'],time.time()))
            c.execute("UPDATE tasks SET status='quarantined' WHERE id=?",(ident,))
            audit(c,user['id'],'task.quarantined',ident,{'reason':reason})
        return {'ok':True,'status':'quarantined'}

    def restore_task(self,user,ident,data):
        role(user,'admin');reason=text(data.get('reason'),'恢复原因',5,1000)
        with self.db.transaction(True) as c:
            t=one(c,'tasks',ident);require(t['status']=='quarantined','任务不在隔离中',409)
            hold=c.execute('SELECT previous_status FROM task_holds WHERE task_id=?',(ident,)).fetchone()
            status=hold['previous_status'] if hold and hold['previous_status'] in ('open','adjudication','completed') else 'open'
            c.execute('UPDATE tasks SET status=? WHERE id=?',(status,ident))
            c.execute('DELETE FROM task_holds WHERE task_id=?',(ident,))
            audit(c,user['id'],'task.restored',ident,{'reason':reason,'status':status})
        return {'ok':True,'status':status}

    def cancel_task(self,user,ident,data):
        role(user,'admin');reason=text(data.get('reason'),'取消原因',5,1000)
        with self.db.transaction(True) as c:
            t=one(c,'tasks',ident)
            labor=c.execute("SELECT 1 FROM assignments WHERE task_id=? AND state NOT IN ('released','expired')",(ident,)).fetchone()
            require(not labor and t['status']=='open','已有劳动的任务不能直接取消',409)
            c.execute("UPDATE tasks SET status='cancelled' WHERE id=?",(ident,))
            audit(c,user['id'],'task.cancelled',ident,{'reason':reason})
        return {'ok':True,'status':'cancelled'}

    def list_adjustments(self,user):
        role(user,'admin','finance','reviewer')
        with self.db.transaction() as c:
            return {'items':[dict(r) for r in c.execute('SELECT a.*,u.name requester_name FROM ledger_adjustments a JOIN users u ON u.id=a.requested_by ORDER BY a.created_at DESC')]}

    def request_adjustment(self,user,data):
        role(user,'admin','finance')
        ledger_id=data.get('ledger_id');amount=integer(data.get('amount_cents'),'调整金额（分）',-100000000,100000000)
        require(amount!=0,'调整金额不能为 0')
        reason=text(data.get('reason'),'调整原因',10,2000)
        with self.db.transaction(True) as c:
            one(c,'ledger',ledger_id)
            ident=uid('adj_')
            c.execute('INSERT INTO ledger_adjustments(id,ledger_id,amount_cents,reason,status,requested_by,created_at) VALUES(?,?,?,?,?,?,?)',
                      (ident,ledger_id,amount,reason,'pending',user['id'],time.time()))
            audit(c,user['id'],'ledger.adjustment_requested',ident,{'ledger_id':ledger_id,'amount_cents':amount})
        return {'id':ident,'status':'pending'}

    def approve_adjustment(self,user,ident,data):
        role(user,'admin','finance');decision=data.get('decision');require(decision in ('approved','rejected'),'决定无效')
        note=text(data.get('note'),'审批说明',5,2000)
        with self.db.transaction(True) as c:
            row=one(c,'ledger_adjustments',ident);require(row['status']=='pending','调整已处理',409)
            require(row['requested_by']!=user['id'],'申请人不能审批自己的账目更正',403)
            c.execute('UPDATE ledger_adjustments SET status=?,approved_by=?,resolved_at=? WHERE id=?',(decision,user['id'],time.time(),ident))
            audit(c,user['id'],'ledger.adjustment_'+decision,ident,{'note':note})
        return {'ok':True,'status':decision,'base_ledger_unchanged':True}

    def appeal_adjustment(self,user,ident,data):
        role(user,'expert');reason=text(data.get('reason'),'申诉理由',10,2000)
        with self.db.transaction(True) as c:
            row=one(c,'ledger_adjustments',ident)
            require(row['status']=='approved','只有已批准的调整可以申诉',409)
            ledger=one(c,'ledger',row['ledger_id'])
            require(ledger['user_id']==user['id'],'只能申诉自己的报酬调整',403)
            require(ledger['status']=='payable','已进入批次的应付不能再改净额',409)
            c.execute("UPDATE ledger_adjustments SET status='appealed' WHERE id=?",(ident,))
            audit(c,user['id'],'ledger.adjustment_appealed',ident,{'reason':reason})
            self._notify(c,row['approved_by'] or row['requested_by'],'报酬调整被申诉','申诉期间这笔调整不计入应付净额。',ident)
        return {'id':ident,'status':'appealed','counts_in_net':False}

    def resolve_adjustment_appeal(self,user,ident,data):
        role(user,'admin','reviewer');decision=data.get('decision');require(decision in ('upheld','overturned'),'申诉结论无效')
        note=text(data.get('note'),'处理依据',5,2000)
        with self.db.transaction(True) as c:
            row=one(c,'ledger_adjustments',ident)
            require(row['status']=='appealed','调整申诉不在处理中',409)
            ledger=one(c,'ledger',row['ledger_id'])
            require(ledger['status']=='payable','已进入批次的应付不能再改净额',409)
            require(user['id'] not in (row['requested_by'],row['approved_by'],ledger['user_id']),'处理人不能是申请人、批准人或专家本人',403)
            status='approved' if decision=='upheld' else 'overturned'
            c.execute('UPDATE ledger_adjustments SET status=?,resolved_at=? WHERE id=?',(status,time.time(),ident))
            audit(c,user['id'],'ledger.adjustment_appeal_'+decision,ident,{'note':note})
        return {'ok':True,'status':status}

    def clone_project(self,user,ident):
        role(user,'admin')
        with self.db.transaction(True) as c:
            p=one(c,'projects',ident);now=time.time();nid=uid('p_')
            name=(p['name']+' 副本')[:120]
            c.execute('INSERT INTO projects(id,name,description,domain,task_type,config,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)',
                      (nid,name,p['description'],p['domain'],p['task_type'],p['config'],user['id'],now))
            c.execute('INSERT INTO project_versions VALUES(?,?,?,?)',(nid,1,p['config'],now))
            audit(c,user['id'],'project.cloned',nid,{'source':ident})
        return {'id':nid,'name':name,'status':'draft','copied_tasks':0}

    def renew_lease(self,user,ident):
        role(user,'expert')
        self.expire_due()
        with self.db.transaction(True) as c:
            a=one(c,'assignments',ident)
            require(a['user_id']==user['id'],'无权延长此作业',403)
            require(a['state']=='claimed','只有作业中的租约可以延长',409)
            require(a['expires_at']>time.time(),'租约已到期，请重新领取。原稿仍保留。',409)
            used=c.execute("SELECT COUNT(*) FROM audit WHERE action='assignment.renewed' AND entity_id=?",(ident,)).fetchone()[0]
            require(used==0,'每份作业只能延长一次',409)
            t=one(c,'tasks',a['task_id']);conf=json.loads(t['config'])
            expires=time.time()+conf['lease_minutes']*60
            c.execute('UPDATE assignments SET expires_at=? WHERE id=?',(expires,ident))
            audit(c,user['id'],'assignment.renewed',ident,{'expires_at':expires})
        return {'id':ident,'expires_at':expires,'renewed':True}

    def withdraw_appeal(self,user,ident):
        role(user,'expert')
        with self.db.transaction(True) as c:
            ap=one(c,'appeals',ident)
            require(ap['user_id']==user['id'],'只能撤回自己的申诉',403)
            require(ap['status']=='open','申诉已不在可撤回状态',409)
            c.execute("UPDATE appeals SET status='withdrawn',resolution=?,resolved_at=? WHERE id=?",('专家撤回',time.time(),ident))
            audit(c,user['id'],'appeal.withdrawn',ident)
        return {'id':ident,'status':'withdrawn'}

    def audit_export(self,user):
        role(user,'admin')
        with self.db.transaction(True) as c:
            audit(c,user['id'],'audit.exported','audit',{'format':'csv'})
        rows=self.audit_log(user)
        output=io.StringIO();writer=csv.writer(output)
        writer.writerow(['id','time','actor','action','entity','details'])
        for r in rows:
            details=_redact(r['details'])
            writer.writerow([_csv_cell(r['id']),_csv_cell(r['created_at']),_csv_cell(r.get('actor_name') or r.get('actor_id')),_csv_cell(r['action']),_csv_cell(r['entity_id']),_csv_cell(json.dumps(details,ensure_ascii=False))])
        return '\ufeff'+output.getvalue()

    def recover_assignment(self,user,ident,data):
        role(user,'expert')
        require(data.get('accept_terms') is True,'请确认沿用领取时冻结的单价和规则。后来的项目改版不会改这份单价。')
        with self.db.transaction(True) as c:
            assignment=one(c,'assignments',ident)
            require(assignment['user_id']==user['id'],'只能恢复自己的原稿',403)
            require(assignment['state'] in ('expired','released'),'只有已到期或已释放的作业可以恢复原稿',409)
            archived=c.execute("SELECT content FROM draft_archive WHERE assignment_id=? AND content NOT IN ('{}','null','') ORDER BY id DESC LIMIT 1",(ident,)).fetchone()
            preserved=assignment['draft'] if assignment['draft'] not in ('{}','null','') else (archived['content'] if archived else '')
            require(preserved not in ('','{}','null'),'没有可恢复的原稿',409)
            previous=self._active_epoch(c,ident)
            claimed=self._claim(c,user['id'],assignment['task_id'],user['id'])
            c.execute('UPDATE assignments SET draft=? WHERE id=?',(preserved,ident))
            reward=one(c,'assignments',ident)['reward_cents']
            audit(c,user['id'],'assignment.recovered',ident,{'lease_epoch':claimed['lease_epoch'],'previous_epoch':previous,'price_unchanged':True})
        return {'id':ident,'task_id':assignment['task_id'],'lease_epoch':claimed['lease_epoch'],'previous_epoch':previous,
                'reward_cents':reward,'price_unchanged':True,'draft_restored':True,
                'note':'原稿已放入新租约。旧租约代数不能再提交。单价仍是第一次领取时冻结的金额。'}

    def rules_diff(self,user,ident,left,right):
        left,right=self._rule_version(left),self._rule_version(right)
        with self.db.transaction() as c:
            project=one(c,'projects',ident)
            if user['role']=='expert':
                owned=c.execute('SELECT 1 FROM assignments a JOIN tasks t ON t.id=a.task_id WHERE t.project_id=? AND a.user_id=?',(ident,user['id'])).fetchone()
                require(owned,'无权比较此项目的规则',403)
            else:
                role(user,'admin','reviewer')
            versions={row['version']:json.loads(row['config']) for row in c.execute('SELECT version,config FROM project_versions WHERE project_id=?',(ident,))}
            require(left in versions and right in versions,'规则版本不存在',404)
            before,after=versions[left],versions[right]
            changes=[];unchanged=[]
            for key,label in _RULE_LABELS:
                if before.get(key)!=after.get(key):changes.append({'field':key,'label':label,'before':before.get(key),'after':after.get(key)})
                else:unchanged.append(label)
        return {'project_id':ident,'from':left,'to':right,'changes':changes,'unchanged':unchanged,
                'note':'只比较规则条款。已经导入的任务仍使用各自冻结的单价和标准，不会因为这份差异被改写。'}

    def _rule_version(self,value):
        if isinstance(value,str) and value.isdigit():value=int(value)
        return integer(value,'规则版本',1,10000)

    def import_sample(self,user,ident):
        role(user,'admin')
        with self.db.transaction() as c:
            project=one(c,'projects',ident)
        row={'external_id':'SAMPLE-1','prompt':'这是一条不会写入任务池的样例题目。','split':'train'}
        if project['task_type']=='preference':
            row['response_a']='样例回答甲。';row['response_b']='样例回答乙。'
        elif project['task_type']=='text':row['prompt']='请写一条不会入库的样例指令。'
        return {'filename':'expertflow-import-sample.jsonl','content':dumps(row)+'\n','written':0,
                'note':'样例没有写入任务，也不能当成已经预检通过。'}

    def import_cancel(self,user,ident):
        role(user,'admin')
        with self.db.transaction(True) as c:
            one(c,'projects',ident)
            count=c.execute('SELECT COUNT(*) FROM tasks WHERE project_id=?',(ident,)).fetchone()[0]
            audit(c,user['id'],'import.cancelled',ident,{'written':0,'tasks_left':count})
        return {'written':0,'published':False,'tasks':count,'note':'取消只放弃尚未写入的预检。已经导入的任务不会被删除。'}

    def ledger_export(self,user,start=None,end=None):
        role(user,'admin','finance','expert','reviewer')
        def bound(value,label):
            if value in (None,''):return None
            try:number=float(value)
            except (TypeError,ValueError):raise Problem(400,label+'无效')
            require(number==number and abs(number)!=float('inf'),label+'无效')
            return number
        start,end=bound(start,'开始时间'),bound(end,'结束时间')
        with self.db.transaction() as c:
            rows=[dict(r) for r in c.execute('''SELECT l.id,l.amount_cents,l.status,l.created_at,p.name project_name
                FROM ledger l JOIN projects p ON p.id=l.project_id WHERE l.user_id=? ORDER BY l.created_at''',(user['id'],))]
            kept=[]
            for row in rows:
                if start is not None and row['created_at']<start:continue
                if end is not None and row['created_at']>end:continue
                extra=c.execute("SELECT COALESCE(SUM(amount_cents),0) FROM ledger_adjustments WHERE ledger_id=? AND status='approved'",(row['id'],)).fetchone()[0]
                row['adjustment_cents']=extra;row['net_cents']=row['amount_cents']+extra;kept.append(row)
        output=io.StringIO();writer=csv.writer(output)
        writer.writerow(['ledger_id','project','base_cents','adjustment_cents','net_cents','status','created_at'])
        for row in kept:
            writer.writerow([_csv_cell(row['id']),_csv_cell(row['project_name']),row['amount_cents'],row['adjustment_cents'],row['net_cents'],_csv_cell(row['status']),row['created_at']])
        return {'body':'\ufeff'+output.getvalue(),'rows':len(kept),'scope':'self',
                'note':'只导出当前账号自己的应付。不能用这个接口读取其他人的账。'}

    def ledger_detail(self,user,ident):
        role(user,'admin','finance','expert')
        with self.db.transaction() as c:
            entry=one(c,'ledger',ident)
            require(user['role']!='expert' or entry['user_id']==user['id'],'记录不存在',404)
            project=one(c,'projects',entry['project_id'])
            adjustments=[dict(r) for r in c.execute('SELECT id,amount_cents,status,reason,created_at,resolved_at FROM ledger_adjustments WHERE ledger_id=? ORDER BY created_at',(ident,))]
            extra=sum(r['amount_cents'] for r in adjustments if r['status']=='approved')
            batch=None
            if entry['batch_id']:
                raw=one(c,'payout_batches',entry['batch_id'])
                confirmed=self._confirmed_cents(c,raw['id'])
                batch={'id':raw['id'],'status':raw['status'],'total_cents':raw['total_cents'],'confirmed_cents':confirmed,
                       'remaining_cents':max(0,raw['total_cents']-confirmed),'no_transfer_executed':True}
                if user['role'] in ('admin','finance'):batch['external_ref']=raw['external_ref']
            owner=entry['user_id'] if user['role']!='expert' else None
        return {'id':entry['id'],'project_name':project['name'],'status':entry['status'],'amount_cents':entry['amount_cents'],
                'adjustment_cents':extra,'net_cents':entry['amount_cents']+extra,'created_at':entry['created_at'],
                'adjustments':adjustments,'batch':batch,'owner_id':owner,'no_transfer_executed':True,
                'note':'这是应付时间线。部分核验不是已付清，系统没有转账。'}

    def reopen_feedback(self,user,ident,data):
        note=text(data.get('note') or data.get('reason'),'重新打开的依据',5,2000)
        with self.db.transaction(True) as c:
            row=one(c,'feedback',ident)
            require(user['role']=='admin' or user['id']==row['user_id'],'只能重新打开自己报告的问题',403)
            require(row['status']=='resolved','只有已解决的问题可以重新打开',409)
            previous=row['response'] or ''
            combined=(previous+'\n' if previous else '')+'重新打开：'+note
            require(len(combined)<=3000,'原处理记录过长，不能覆盖。请另开一条反馈。',409)
            c.execute("UPDATE feedback SET status='open',response=?,updated_at=? WHERE id=?",(combined,time.time(),ident))
            if user['id']!=row['user_id']:self._notify(c,row['user_id'],'问题已重新打开',note,ident)
            audit(c,user['id'],'feedback.reopened',ident,{'kept_previous':bool(previous)})
        return {'id':ident,'status':'open','previous_response_kept':True}

    def compare_experiments(self,user,data):
        role(user,'admin','reviewer')
        left_id,right_id=data.get('left_id'),data.get('right_id')
        require(left_id and right_id and left_id!=right_id,'请选择两份不同的实验')
        with self.db.transaction() as c:
            left,right=one(c,'experiments',left_id),one(c,'experiments',right_id)
            require(left['project_id']==right['project_id'],'不同项目的准确率不能相减',409)
            a,b=json.loads(left['report']),json.loads(right['report'])
        same=a.get('golden_set_hash')==b.get('golden_set_hash') and a.get('evaluation_size')==b.get('evaluation_size')
        shared=[]
        if same:
            index={item['model']:item for item in b.get('models',[])}
            for item in a.get('models',[]):
                other=index.get(item['model'])
                if not other:continue
                covered=item.get('coverage')==other.get('coverage')
                shared.append({'model':item['model'],'accuracy_delta':item['accuracy']-other['accuracy'],
                               'coverage_left':item['coverage'],'coverage_right':other['coverage'],
                               'covered_accuracy_delta':(item['accuracy_on_covered']-other['accuracy_on_covered']) if covered and item.get('accuracy_on_covered') is not None and other.get('accuracy_on_covered') is not None else None})
        return {'comparable':same,'left_id':left_id,'right_id':right_id,'evaluation_size':a.get('evaluation_size') if same else None,
                'models':shared,'accuracy_delta':None if not same else {item['model']:item['accuracy_delta'] for item in shared},
                'reason':None if same else '真值快照或分母不同，不能把两个准确率相减当成提升。',
                'note':'全量准确率使用同一 eval 分母。覆盖率不同时，不计算已覆盖准确率的差值。'}

    def eval_to_feedback(self,user,data):
        role(user,'admin','reviewer')
        experiment_id=data.get('experiment_id')
        model=text(data.get('model'),'模型标识',1,120)
        external=text(data.get('external_id'),'样本编号',1,120)
        predicted=text(data.get('label'),'预测标签',1,80)
        note=text(data.get('note'),'改进说明',5,1000)
        with self.db.transaction(True) as c:
            experiment=one(c,'experiments',experiment_id)
            task=c.execute('SELECT * FROM tasks WHERE project_id=? AND external_id=?',(experiment['project_id'],external)).fetchone()
            require(task,'评测里没有这个样本编号',404)
            payload=json.loads(task['payload'])
            require(payload.get('split')=='eval' and task['status']=='completed' and not task['gold_label'],'只能引用已完成且非 Gold 的 eval 样本',409)
            require(predicted!=task['final_label'],'预测与验收结论一致，不是失败样本',409)
            before=c.execute('SELECT COUNT(*) FROM tasks WHERE project_id=?',(experiment['project_id'],)).fetchone()[0]
            content=f'评测失败样本 {external} · 模型 {model} · 预测 {predicted} · 验收结论 {task["final_label"]}。{note}'
            ident=uid('f_')
            c.execute('INSERT INTO feedback(id,user_id,category,content,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                      (ident,user['id'],'quality',content,time.time(),time.time()))
            after=c.execute('SELECT COUNT(*) FROM tasks WHERE project_id=?',(experiment['project_id'],)).fetchone()[0]
            require(after==before,'失败样本不能变成新的训练任务',409)
            audit(c,user['id'],'eval.feedback_created',ident,{'experiment_id':experiment_id,'external_id':external,'training_task_created':False})
        return {'id':ident,'copied_prompt':False,'training_task_created':False,'tasks_before':before,'tasks_after':after,'prompt_included':False,
                'note':'只创建了反馈。eval 原题没有复制进反馈，也没有混回训练集。'}

    def dispute_batch(self,user,ident,data):
        role(user,'admin','finance')
        reason=text(data.get('reason'),'核查原因',5,2000)
        with self.db.transaction(True) as c:
            batch=one(c,'payout_batches',ident)
            require(batch['status'] in ('prepared','partially_confirmed'),'当前批次不能标记待核查',409)
            c.execute("UPDATE payout_batches SET status='disputed' WHERE id=?",(ident,))
            audit(c,user['id'],'payout.disputed',ident,{'reason':reason})
        return {'id':ident,'status':'disputed','no_transfer_executed':True,'note':'核查期间不能登记新凭证，也不会转账。'}

    def reconcile_batch(self,user,ident,data):
        role(user,'admin','finance')
        note=text(data.get('note'),'核查结论',5,2000)
        with self.db.transaction(True) as c:
            batch=one(c,'payout_batches',ident)
            require(batch['status']=='disputed','批次不在核查中',409)
            marker=c.execute("SELECT actor_id FROM audit WHERE action='payout.disputed' AND entity_id=? ORDER BY id DESC LIMIT 1",(ident,)).fetchone()
            require(marker and marker['actor_id']!=user['id'],'核查人不能是标记待核查的同一人',403)
            confirmed=self._confirmed_cents(c,ident)
            status='partially_confirmed' if confirmed else 'prepared'
            require(confirmed<batch['total_cents'],'已覆盖全额的批次不在这里关闭',409)
            c.execute('UPDATE payout_batches SET status=? WHERE id=?',(status,ident))
            if confirmed:c.execute("UPDATE ledger SET status='partially_confirmed' WHERE batch_id=?",(ident,))
            else:c.execute("UPDATE ledger SET status='batched' WHERE batch_id=?",(ident,))
            audit(c,user['id'],'payout.reconciled',ident,{'status':status,'note':note,'no_transfer_executed':True})
        return {'id':ident,'status':status,'no_transfer_executed':True,'fully_confirmed':False,
                'note':'核查结束只恢复凭证登记。没有把批次写成已付清，也没有转账。'}

    def list_backups(self,user):
        role(user,'admin')
        folder=self.data_dir/'backups'
        items=[]
        if folder.is_dir():
            for path in sorted(folder.glob('*.sqlite3')):
                if path.is_file() and _backup_name(path.name):
                    items.append({'name':path.name,'bytes':path.stat().st_size})
        return {'items':items,'note':'这里只列出数据目录中的副本。列出不等于已经恢复。'}

    def restore_validate(self,user,data):
        role(user,'admin')
        name=_backup_name(str(data.get('filename') or ''))
        require(name,'只能校验 backups 目录里的 .sqlite3 文件名')
        folder=(self.data_dir/'backups').resolve()
        path=(folder/name).resolve()
        require(path.parent==folder,'路径超出备份目录',403)
        require(path.is_file(),'找不到这份备份',404)
        with self.db.transaction() as c:
            live_projects=c.execute('SELECT COUNT(*) FROM projects').fetchone()[0]
        try:
            source=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
            source.row_factory=sqlite3.Row
        except sqlite3.Error as exc:
            raise Problem(400,'备份文件无法只读打开') from exc
        try:
            version=source.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            ledger=source.execute('SELECT COUNT(*),COALESCE(SUM(amount_cents),0) FROM ledger').fetchone()
            chain=verify_audit(source)
        except sqlite3.Error as exc:
            raise Problem(400,'备份缺少可校验的账务或审计表') from exc
        finally:
            source.close()
        with self.db.transaction() as c:
            require(c.execute('SELECT COUNT(*) FROM projects').fetchone()[0]==live_projects,'校验过程改动了当前库',500)
        return {'filename':name,'schema_version':version['value'] if version else None,'audit':chain,
                'ledger_rows':ledger[0],'ledger_cents':ledger[1],'will_overwrite':False,'applied':False,
                'note':'只读校验。当前工作区没有被这份备份替换。'}

    def recruitment_list(self,user=None,public=False):
        with self.db.transaction() as c:
            if public or user is None or user['role'] not in ('admin',):
                rows=[dict(r) for r in c.execute("SELECT id,title,domain,status,capacity,body,created_at FROM recruitment WHERE status='published' ORDER BY created_at DESC")]
            else:
                rows=[dict(r) for r in c.execute('SELECT * FROM recruitment ORDER BY created_at DESC')]
            return {'items':rows}

    def save_recruitment(self,user,data,ident=None):
        role(user,'admin')
        title=text(data.get('title'),'招募标题',2,120);domain=data.get('domain','general');require(domain in DOMAINS,'领域无效')
        body=text(data.get('body'),'招募说明',10,4000);capacity=integer(data.get('capacity',20),'名额',1,10000)
        status=data.get('status','draft');require(status in ('draft','published','paused'),'状态无效')
        with self.db.transaction(True) as c:
            if ident:
                one(c,'recruitment',ident)
                c.execute('UPDATE recruitment SET title=?,domain=?,status=?,capacity=?,body=? WHERE id=?',(title,domain,status,capacity,body,ident))
            else:
                ident=uid('rec_')
                c.execute('INSERT INTO recruitment VALUES(?,?,?,?,?,?,?,?)',(ident,title,domain,status,capacity,body,user['id'],time.time()))
            audit(c,user['id'],'recruitment.'+status,ident)
        return {'id':ident,'status':status}

    def request_password_reset(self,data):
        email=email_address(data.get('email'))
        with self.db.transaction(True) as c:
            c.execute('INSERT INTO password_resets(id,email,status,created_at,note) VALUES(?,?,?,?,?)',
                      (uid('rst_'),email,'recorded',time.time(),'邮件通道未配置，未发送邮件'))
        return {'ok':True,'delivered':False,'message':'如果该邮箱已注册，恢复请求已记录。当前未配置邮件通道，因此没有发送邮件。请联系工作区管理员在本机处理。'}

    def reference_library(self,user):
        role(user,'admin')
        return {'status':'demo_bank','verification':'未接入外部资格核验','items':[{'domain':k,'questions':len(v),'answers_exposed':False} for k,v in EXAMS.items()],
                'notice':'内置题库只用于流程验收。发布新版本前必须替换为私有题，且不能把标准答案暴露给候选人。'}

    def assist_disabled(self,user):
        role(user,'admin','expert','reviewer')
        return {'enabled':False,'verified':False,'message':'模型辅助未配置，没有生成规则、资格或审核结论。'}

    def task_page(self,user,ident,cursor=0,limit=50):
        role(user,'admin','reviewer','finance')
        limit=integer(limit,'分页大小',1,100);cursor=integer(cursor,'游标',0,1000000)
        with self.db.transaction() as c:
            one(c,'projects',ident)
            rows=list(c.execute('SELECT * FROM tasks WHERE project_id=? ORDER BY created_at,external_id LIMIT ? OFFSET ?',(ident,limit+1,cursor)))
            more=len(rows)>limit
            items=[self._task_view(c,dict(t),user) for t in rows[:limit]]
            return {'items':items,'next_cursor':cursor+limit if more else None}

    def health_payload(self):
        return {'status':'ok','version':'2.0.0','productionReady':False,
                'capabilities':{'local_core':'available','team_postgres':'unverified','email':'unconfigured','payouts':'ledger_only','model_assist':'disabled',
                                'labelllm':'file_bridge_unverified','crowdkit':'optional','langfuse':'manual_unverified'}}
