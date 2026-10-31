"""入驻与账号域：引导初始化、登录会话、注册审核、能力测验。

关键规则：
- 数据目录与运行模式（demo/空白）绑定，防止演示数据被误当生产数据继续使用；
- 专家必须先通过入驻审核、再通过对应领域测验（certified）才能领取任务；
- 内置题库只用于流程验收，不构成真实专业资质背书（见 qualification 的 notice）。
"""
from __future__ import annotations
import hashlib
import json
import secrets
import time
from ..db import audit,dumps
from ..security import Problem,require,uid,text,role,hash_password,valid_password,email_address,new_session,login
from ..quality import EXAMS
from .common import DOMAINS,DEMO_USERS,DEMO_PASSWORD,public_user,one

class OnboardingMixin:
    def _bootstrap(self):
        with self.db.transaction(True) as c:
            m=c.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
            if m:
                # 模式记录在数据目录里：同一目录换模式启动会直接拒绝，避免演示/真实数据混写。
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
            from ..seed import seed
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
        from ..security import check_password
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
                # 拉普拉斯平滑：新专家样本少时不至于被 0% 或 100% 的极端验收率误排。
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
