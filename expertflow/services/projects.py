"""项目域：项目配置、生命周期状态机、任务导入。

关键规则：
- 配置改版只作用于之后导入的任务（project_versions 留档）；
  任务导入时把当时的规则与单价快照进 tasks.config——改价不追溯，已在作业的任务按原价结算。
- 预算校验按「任务快照的 reward_cents × redundancy」累计预留，防止超预算导入。
- 导入按 external_id 幂等去重；同一题目与候选回答禁止跨 train/eval 切分（指纹校验），防止数据泄漏。
"""
from __future__ import annotations
import csv
import hashlib
import io
import json
import time
from collections import Counter
from ..db import audit,dumps
from ..security import Problem,require,uid,text,integer,role
from .common import DOMAINS,TASK_TYPES,public_user,one,projectdict

class ProjectsMixin:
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
            # 预算下限按任务导入时冻结的快照计算：已承诺给专家的报酬不因新配置缩水。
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
                    from ..integrations import labelllm_import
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
                # 同 external_id 静默跳过：重复提交同一导入文件是幂等操作，不报错。
                if c.execute('SELECT 1 FROM tasks WHERE project_id=? AND external_id=?',(ident,external)).fetchone():continue
                prompt=text(item.get('prompt'),'题目',1,50000)
                payload={'prompt':prompt,'response_a':text(item.get('response_a',''),'回答 A',0,50000),
                         'response_b':text(item.get('response_b',''),'回答 B',0,50000),
                         'context':text(item.get('context',''),'参考材料',0,50000),
                         'split':item.get('split','train'),'trace_id':text(item.get('trace_id',''),'Trace ID',0,200),
                         'attachment_ids':item.get('attachment_ids',[])}
                require(payload['split'] in ('train','eval'),'split 须为 train 或 eval')
                fp=fingerprint(payload)
                # 同题跨 train/eval 会让模型在训练集见过评测题，直接拒绝导入。
                require(fp not in fingerprints or fingerprints[fp]==payload['split'],'发现相同题目与候选回答跨 train/eval 切分，已拒绝导入')
                fingerprints[fp]=payload['split']
                if p['task_type']=='preference':require(payload['response_a'] and payload['response_b'],'偏好评测必须提供回答 A、B')
                ids=payload['attachment_ids'];require(isinstance(ids,list) and len(ids)<=8,'附件最多 8 个')
                for att in ids:require(isinstance(att,str) and c.execute('SELECT 1 FROM attachments WHERE id=?',(att,)).fetchone(),'附件不存在')
                gold=item.get('gold_label') or None
                # Gold（已知答案的质检题）只用于管理侧抽查，撰写类任务没有可比对的标准答案。
                if gold:require(gold in conf['labels'] and p['task_type']!='text','Gold 标签无效或任务不支持 Gold')
                # 规则/单价快照：导入时把当前配置冻结进 tasks.config 与版本号，之后改价不追溯。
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
