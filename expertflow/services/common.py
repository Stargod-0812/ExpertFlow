"""业务层共享常量与行转换工具。

本模块只放各业务域共用的基础设施：演示账号与领域/任务类型字典、
SQLite 行到 API 字典的转换助手。不含任何业务规则；
表名只来自内部常量，绝不直接接受 HTTP 调用方输入。
"""
from __future__ import annotations
import json
from ..security import require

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
    # 对外用户视图：只暴露白名单字段，密码哈希等敏感列永不出层。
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
