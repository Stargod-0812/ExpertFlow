"""作业域：任务大厅、领取/指派、草稿、提交与回收。

关键规则：
- 领取走 BEGIN IMMEDIATE 写事务，名额检查与落库在同一事务内完成，
  避免并发下两个请求同时通过「先查后写」而超发名额；
- 作业是带租约的（lease_minutes），过期名额由 _expire 在下次写事务里惰性回收；
- 申诉未决时阻断回收与新修订提交，保证争议在处理完之前状态不再移动。
"""
from __future__ import annotations
import json
import time
from ..db import audit,dumps
from ..security import require,uid,text,role
from ..quality import flags_for
from .common import public_user,one,rowdict

class WorkMixin:
    def _expire(self,c):
        # 惰性回收：不设后台定时器，租约到期只在「下一个写事务经过这里」时才落库。
        # 因此 expires_at 只是逻辑截止时间，状态字段的最终一致依赖各写路径先调用本方法。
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
        # Gold 标签与仲裁结论只对管理侧可见；专家视图永远拿不到，防止质检题答案泄漏。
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
        # 调用方必须已处在写事务（BEGIN IMMEDIATE）中：本方法里的「查名额→写占用」
        # 与事务绑定。SQLite 的 BEGIN IMMEDIATE 在事务开始即取得写锁，因此并发领取
        # 会串行化——若改成「事务外先查、事务内再写」，两个并发请求可能同时看到
        # active<redundancy 而双双插入，名额被超发。
        self._expire(c);u=public_user(one(c,'users',expert_id));t=one(c,'tasks',task_id);p=one(c,'projects',t['project_id'])
        require(u['role']=='expert' and u['status']=='approved','专家尚未通过入驻审核',403)
        require(p['domain'] in u['certified'],'该专家尚未通过对应领域测验',403)
        require(p['status']=='active' and t['status']=='open','任务当前不可领取',409)
        conf=json.loads(t['config'])
        mine=c.execute('SELECT * FROM assignments WHERE task_id=? AND user_id=?',(task_id,expert_id)).fetchone()
        # 重复领取返回既有记录而非报错：领取接口对重试幂等。
        if mine and mine['state'] not in ('expired','released'):return {'id':mine['id'],'existing':True}
        active=c.execute("SELECT COUNT(*) FROM assignments WHERE task_id=? AND state NOT IN ('expired','released')",(task_id,)).fetchone()[0]
        require(active<conf['redundancy'],'任务名额已被领取，请选择另一任务',409)
        load=c.execute("SELECT COUNT(*) FROM assignments WHERE user_id=? AND state IN ('claimed','rework')",(expert_id,)).fetchone()[0]
        require(load<5,'单个专家最多同时持有 5 个待提交任务',409)
        now=time.time();ident=mine['id'] if mine else uid('a_')
        if mine:
            c.execute("UPDATE assignments SET state='claimed',claimed_at=?,expires_at=?,draft='{}' WHERE id=?",(now,now+conf['lease_minutes']*60,ident))
        else:
            # UNIQUE(task_id,user_id) 是数据库兜底：即使应用层检查失守，
            # 同一专家对同一任务也永远只有一条作业记录，报酬快照 reward_cents 随行冻结。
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
            # 申诉未决时禁止回收：争议结论可能推翻退回决定，此时作业必须还能继续走原流程。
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
            # 申诉未决时禁止提交新修订：等待申诉结论，避免新旧修订在审核队列里并存。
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
            # Gold 命中情况与风控 flags 不进专家接口，防止专家反推质检题与反作弊规则。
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
