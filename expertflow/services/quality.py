"""质量域：审核、申诉、仲裁与一致性聚合。

关键规则：
- 验收即产生应付：ledger 表对 assignment_id 有 UNIQUE 约束，
  重复结算在 SQL 层失败，而不是靠应用层「先查有没有」来判断；
- 多人结论不一致时任务进入 adjudication，由第三人仲裁选定最终提交；
- 申诉必须由不同于原审核员的另一位审核员处理，禁止自己审自己。
"""
from __future__ import annotations
import json
import time
from ..db import audit,dumps
from ..security import Problem,require,uid,text,role
from ..quality import aggregate
from .common import one

class QualityMixin:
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
        # 验收即产生唯一应付：ledger 对 assignment_id 有 UNIQUE 约束，
        # 任何重复的验收/申诉改判路径在 SQL 层直接失败（INSERT OR IGNORE 静默忽略），
        # 应用层不需要也无法绕过「一份作业最多一笔应付」这条不变量。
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
