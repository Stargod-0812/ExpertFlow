"""Synthetic demonstration data. All lifecycle records are created via real commands."""
import time
from .db import dumps,audit

CODING=[
 ('数据库并发领取任务时，如何避免两个人领取同一名额？','在事务中检查剩余名额，使用锁或原子条件更新，提交后返回。','在前端按钮上加一个 loading 状态就足够了。'),
 ('HTTP 请求重试时，如何避免同一笔报酬重复入账？','每次请求都重新生成一条流水，事后人工去重。','用稳定幂等键建立唯一约束，把状态变更与账本写入同一事务。'),
 ('任务评价标准更新后，已有作业应该使用哪个版本？','任务创建时快照评价标准与单价，新版本只影响新任务。','所有历史任务立刻套用最新标准，不需要保留旧版本。'),
 ('如何防止 Gold 标准答案泄漏给参与评测的专家？','只把答案藏在网页折叠区里。','服务端按角色过滤数据，专家接口从不返回 gold_label。'),
 ('模型生成 SQL 后，直接在生产数据库执行是否安全？','应该限制权限、检查语义与资源开销，在安全环境先验证。','模型足够先进就可以跳过验证步骤。'),
 ('训练集和评测集如何避免数据泄漏？','固定切分与数据版本，导出时严格分离，并检查重复样本。','使用同一批样本做训练和评测，方便指标对齐。'),
 ('专家的两次作业判断不一致，该怎么处理？','检查具体题目证据和评价规则，分歧无法消除时交由独立专家仲裁。','把较慢提交的答案删除。'),
 ('前端禁用按钮能否保证付款只执行一次？','可以，禁用按钮后绝对无法重复请求。','不能；需要服务端状态机、幂等键、事务和对账。'),
 ('当一个外部评测服务不可用时，怎样避免丢失评测结果？','将事件持久化到待发送队列，明确错误并支持重试。','忽略错误，让界面显示同步成功。'),
 ('如何评价新模型在固定评测集上的改进？','只选新模型回答过的题计算分数，不看漏答。','在相同冻结样本上比较结果，同时报告覆盖率与样本量。'),
 ('本地审计哈希链是否能防御数据库管理员的整体重写？','能，因为所有哈希都是 SHA-256。','不能；需要独立可信锚点或外部只追加存储才能强化保证。'),
 ('怎样控制专家任务的认领时效？','记录租约截止时间，过期后释放名额并保留事件记录。','把任务一直锁给第一个领取者，无论是否完成。')]


def seed(s):
    admin=s.user('admin');reviewer=s.user('reviewer')
    p=s.create_project(admin,{'name':'代码助手 · 回答偏好评测','description':'以可验证的软件工程判断评估 A/B 回答，覆盖并发、幂等、权限和数据质量。所有素材为虚构演示。',
      'domain':'coding','task_type':'preference','config':{'reward_cents':800,'redundancy':2,'budget_cents':48000,'min_seconds':0}})['id']
    items=[{'external_id':f'CODE-{i+1:03}','prompt':a,'response_a':b,'response_b':c,
            'split':'eval' if i in (0,1,2) else 'train',**({'gold_label':'B'} if i==10 else {})} for i,(a,b,c) in enumerate(CODING)]
    ids=s.import_tasks(admin,p,{'items':items})['task_ids'];s.project_status(admin,p,{'status':'active'})
    choices=['A','B','A','B','A','A','A','B','A','B','B','A']
    for i in range(8):
        for expert in ('expert1','expert2'):
            u=s.user(expert);claimed=s.claim(u,ids[i]);a=claimed['id'];label=choices[i]
            if i==6 and expert=='expert2':label='B'
            payload={'label':label,'rationale':f'该回答明确解释了题目涉及的约束、执行方式与失败处理，能够在实际系统中验证。样本 {i+1} / {expert}。',
                     'rubric':{'事实准确':1,'遵循任务':1,'理由充分':1},'lease_epoch':claimed['lease_epoch']}
            sub=s.submit(u,a,payload)
            if i<4 or i==6:s.review(reviewer,sub['id'],{'decision':'accepted','note':'逐项核对规则和具体证据，提交结果满足当前版本的验收标准。'})
            elif i==7 and expert=='expert1':s.review(reviewer,sub['id'],{'decision':'rejected','note':'请进一步说明服务端如何保证幂等，补充事务边界和唯一约束的证据。'})
            if i in (4,5,7):break
    q=s.create_project(admin,{'name':'客服语料 · 意图分类','description':'把用户消息映射到稳定的服务意图，支持多专家独立分类和一致性校验。',
       'domain':'general','task_type':'classification','config':{'labels':['售后','物流','商品咨询'],'reward_cents':300,'redundancy':2,'budget_cents':18000,'min_seconds':0}})['id']
    prompts=['包裹显示签收但我没有收到。','这个杯子可以放进洗碗机吗？','衣服尺码太小了，希望换货。','订单已经三天没有更新物流了。','电池是否支持单独更换？','收到的商品有破损。','明天能送到吗？','是否有黑色款现货？']
    s.import_tasks(admin,q,{'items':[{'external_id':f'CS-{i+1:03}','prompt':v,'split':'eval' if i<2 else 'train'} for i,v in enumerate(prompts)]})
    s.project_status(admin,q,{'status':'active'})
    z=s.create_project(admin,{'name':'推理回答 · 二元 Rubric','description':'逐项记录事实、推导与结论是否满足要求；0/1 评分不代替最终人工复核。',
       'domain':'math','task_type':'rubric','config':{'criteria':['计算正确','解释完整','结论一致'],'reward_cents':1000,'risk':'high','redundancy':1,'budget_cents':24000}})['id']
    s.import_tasks(admin,z,{'items':[{'external_id':f'MATH-{i+1:03}','prompt':f'审核以下推理：有 10 个样本，其中 {i+3} 个通过，所以通过率为 {(i+3)*10}%。请检查计算与解释。','split':'eval' if i<2 else 'train'} for i in range(6)]})
    s.project_status(admin,z,{'status':'active'})
    w=s.create_project(admin,{'name':'专业答案 · SFT 撰写','description':'专家独立撰写可用于监督训练的答案，验收后导出 messages 格式。',
       'domain':'coding','task_type':'text','config':{'reward_cents':1500,'redundancy':1,'budget_cents':12000}})['id']
    s.import_tasks(admin,w,{'items':[{'external_id':f'SFT-{i+1:03}','prompt':prompt} for i,prompt in enumerate([
        '面向新工程师解释数据库事务的原子性，提供一个转账例子。','为任务系统设计一个清晰的超时回收策略。',
        '说明如何在 API 中实现最小权限与服务端鉴权。','解释训练集和评测集分离的意义与常见泄漏方式。'])]})
    s.project_status(admin,w,{'status':'active'})
    entries=s.ledger(admin)['entries'];s.create_batch(admin,{'ledger_ids':[x['id'] for x in entries[:2]]})
    s.feedback(s.user('expert1'),{'category':'experience','content':'希望在作业界面同时看到当前规则版本、预计报酬与草稿保存状态。'})
    s.create_experiment(admin,{'project_id':p,'name':'冻结评测集 · baseline vs candidate（合成）','predictions':[
       {'model':model,'external_id':f'CODE-{i+1:03}','label':label}
       for model,labels in [('baseline',['A','A','A']),('candidate',['A','B','A'])] for i,label in enumerate(labels)]})
    # Synthetic wall-clock timeline for demo analytics, never claimed as real usage.
    with s.db.transaction(True) as c:
        rows=list(c.execute('SELECT id,created_at,completed_at FROM tasks ORDER BY created_at'))
        for i,r in enumerate(rows):
            start=time.time()-(1+i%6)*86400
            c.execute('UPDATE tasks SET created_at=?,completed_at=? WHERE id=?',(start,start+3600*(1+i%4) if r['completed_at'] else None,r['id']))
        rows=list(c.execute('SELECT id FROM submissions ORDER BY created_at'))
        for i,r in enumerate(rows):c.execute('UPDATE submissions SET created_at=? WHERE id=?',(time.time()-(i%6)*86400-600,r['id']))
        audit(c,'system','demo.synthetic_seed','demo',{'synthetic_data':True,'projects':4,'tasks':30})
