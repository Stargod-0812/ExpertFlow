# 本地 HTTP API v1

基地址 `http://127.0.0.1:8765/api`。所有请求同源，写操作 `Content-Type: application/json`。登录返回 CSRF，同时设置 HttpOnly 会话 Cookie；后续业务写操作带 `X-CSRF-Token`。错误响应 `{error,code}`，业务状态冲突通常 409，越权 403，未登录 401，非法输入 400。不能使用客户端自带的 user_id 或 role 冒充身份。

| 路由 | 方法 | 权限 / 主要字段 |
|---|---|---|
| /health、/bootstrap | GET | 公共运行状态，非敏感配置；local 不列演示账号 |
| /auth/login | POST | email, password；登录节流 |
| /auth/register | POST | name,email,password,bio,domains[],consent:true；角色固定 expert |
| /auth/demo | POST | id；仅 demo |
| /me | GET | 当前成员与 CSRF |
| /auth/logout、/auth/password | POST | 密码接口 current_password,new_password；撤销所有会话 |
| /dashboard | GET | 按角色返回运营或专家视图 |
| /projects | GET / POST | 创建限 admin；name,description,domain,task_type,config |
| /projects/{id} | GET | admin/reviewer/finance；详情与匹配建议 |
| /projects/{id}/config | POST | admin；expected_version,config |
| /projects/{id}/status | POST | admin；status |
| /projects/{id}/tasks | POST | admin；items[]，或 format + content 字符串 |
| /projects/{id}/assign | POST | admin；expert_id,task_ids[]；事务内校验资格与容量 |
| /projects/{id}/aggregate | POST | admin/reviewer；backend:auto/native/crowdkit |
| /projects/{id}/export?format= | GET | admin/reviewer；jsonl/dpo/sft/eval/labelllm/tasks |
| /tasks/available | GET | approved expert，领域过滤 |
| /tasks/{id} | GET | admin/reviewer 或持有该任务的专家；expert 不返回 Gold/其他人作业 |
| /tasks/{id}/claim | POST | expert；空 JSON |
| /tasks/{id}/adjudicate | POST | admin/reviewer；submission_id,note |
| /assignments | GET | expert 本人作业 |
| /assignments/{id}/draft | POST | expert；label,rationale,answer,rubric，允许不完整 |
| /assignments/{id}/submit | POST | expert；完整 label,rationale,answer,rubric |
| /assignments/{id}/release | POST | expert；仅本人未提交 claimed |
| /assignments/{id}/reclaim | POST | admin；reason，未提交或待修订，不能有未决申诉 |
| /reviews | GET | admin/reviewer，待审核、分歧、申诉 |
| /submissions/{id}/review | POST | admin/reviewer；decision:accepted/rejected,note |
| /submissions/{id}/appeal | POST | expert 本人；reason |
| /appeals/{id}/resolve | POST | 与原审核人不同的 admin/reviewer；decision:overturned/upheld,note |
| /experts | GET | admin/reviewer；成员画像、入驻申请 |
| /users | POST | admin；name,email,password,role:expert/reviewer/finance |
| /users/{id}/status | POST | admin；status:approved/suspended,reason |
| /applications/{id}/review | POST | admin；decision:approved/rejected,note |
| /qualification | GET / POST | expert；POST domain,answers:{question_id:整数选项序号} |
| /ledger | GET | admin/finance 全量，expert 本人 |
| /payouts | POST | admin/finance；ledger_ids[] |
| /payouts/{id}/confirm | POST | 不同于创建人的 admin/finance；external_ref,confirmation |
| /payouts/{id}/cancel | POST | admin/finance；仅未核验批次 |
| /payouts/export | GET | admin/finance；CSV 对账 |
| /analytics | GET | admin/reviewer/finance |
| /experiments | GET / POST | POST admin/reviewer；name,project_id,predictions[] |
| /feedback | GET / POST | expert 仅本人，其他角色可读；POST content,category |
| /feedback/{id} | PATCH | admin；status,response |
| /audit、/audit/verify | GET | admin；最近 500 条 / 全链摘要校验 |
| /attachments | POST | admin；filename,content_base64；8 MB 上限 |
| /attachments/{id} | GET | 具备相关任务权限者；服务端读取媒体 |
| /integrations | GET | admin；配置状态、队列，不返回凭据 |
| /integrations/sync | POST | admin；显式外发开关、最多 5 条 |

## 配置示例

```json
{
  "name": "客服回答偏好",
  "description": "人工核验回答质量",
  "domain": "general",
  "task_type": "preference",
  "config": {
    "labels": ["A", "B", "TIE", "NEITHER"],
    "criteria": ["事实准确", "遵循任务", "理由充分"],
    "risk": "standard",
    "redundancy": 2,
    "reward_cents": 500,
    "budget_cents": 100000,
    "lease_minutes": 120,
    "min_rationale": 20,
    "min_seconds": 10,
    "instructions": "独立判断并指出可核查的证据。"
  }
}
```

`domain` 支持 coding/general/math，`task_type` 支持 preference/classification/rubric/text。分类标签可配；偏好固定 A/B/TIE/NEITHER，文本固定 COMPLETE。Rubric 为任意 1–10 个唯一维度的 0/1 值。价格与预算均用整数分，拒绝浮点金额。

提交示例：`{"label":"A","rationale":"回答 A 给出了事务和唯一约束的具体实现。","rubric":{"事实准确":1,"遵循任务":1,"理由充分":1}}`。文本任务另需 answer，至少 10 字。

任务导入至少包含 prompt；偏好另需 response_a/response_b。external_id 推荐显式设置。split 默认为 train；Gold 仅对支持离散标签的任务生效。CSV 附件列当前不自动解析 JSON 数组，需要复杂附件时使用 JSONL。

预测示例：`{"model":"candidate","external_id":"CODE-001","label":"A"}`。每模型每样本只能一条；只匹配当前已验收的 eval 真值，额外样本单独计数。

## 版本和可重复调用

领取和外部付款凭证确认有幂等处理；重复作业提交、重复审核、重复批次创建会返回状态冲突，客户端应刷新确认结果，不能盲目重试写入。任务导入用项目内 external_id 去重。配置改版使用 expected_version 乐观锁。

此文档描述实际实现，没有生成一份虚假的自动 OpenAPI 契约。字段验证和完整行为以服务层及回归测试为准。
