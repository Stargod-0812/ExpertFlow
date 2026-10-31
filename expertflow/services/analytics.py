"""分析域：反馈、运营指标、审计日志、数据导出与模型对比实验。

关键规则：
- 导出以「验收冻结」为准：只有 completed 且无 Gold 的任务进入数据集；
  DPO/SFT 只导 train 切分，eval 切分独立导出，训练与评测数据不混流。
- 模型对比实验只读已冻结的 eval 样本计算准确率，不训练也不调用模型。
- 审计日志是仅追加的哈希链，verify 走全量重放校验。
"""
from __future__ import annotations
import hashlib
import json
import statistics
import time
from collections import Counter
from ..db import audit,dumps,verify_audit
from ..security import require,uid,text,role
from .common import one

class AnalyticsMixin:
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
                    from ..integrations import labelllm_export_row
                    rows.append(labelllm_export_row(t,payload));continue
                # Gold 质检题不进任何训练/评测数据集：它的答案是平台侧用来抽查专家的，
                # 混进数据集会让下游把质检题当成普通标注样本。
                if t['status']!='completed' or t['gold_label']:continue
                # DPO/SFT 只导 train 切分；eval 切分走独立 fmt='eval' 导出，
                # 保证评测集从不进入训练语料。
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
