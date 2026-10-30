# 架构与维护入口

## 用户路径和系统边界

运营把一批模型问答导入项目，冻结本轮规则与单价；已准入且领域合格的专家领取并独立作业。审核员核查证据及规则风险信号；验收生成应付，意见分歧进入任务级仲裁。财务处理账本和外部凭证。运营导出最终数据或将已有预测与独立 eval 样本比较。

所有状态都在服务端计算。前端只是渲染与操作入口；客户端隐藏按钮并不承担授权。项目没有构建步骤，浏览器使用原生 JS/CSS，服务端使用 Python 标准库与 SQLite。

```text
web/index.html + app.js + style.css
             │ 同源 JSON / Cookie + CSRF
expertflow/server.py         端点分派 / Host、Origin、体积、类型检查
             │
expertflow/service.py        角色 / 业务条件 / 状态机 / 原子命令
        ┌────┴───────────────┐
        db.py + SQLite       quality.py / integrations.py
        WAL / 事务 / 审计     内置统计 + 可选 Crowd-Kit
        附件本地文件          LabelLLM 文件桥 / 手动 Langfuse outbox
```

## 数据对象

**Project / ProjectVersion / Task。** 项目保存当前配置；每次改版保留历史。导入任务保存当时配置、版本、样本、Gold 标准和 train/eval 切分。旧任务不随当前项目配置改变。`(project_id, external_id)` 唯一防止重复导入。

**User / Application / ExamAttempt。** 成员角色与准入状态独立。领域资格保存在 certified，必须通过服务端资格检查。专家质量使用最新修订口径的通过/退回记录，以 `(通过 + 2)/(通过 + 退回 + 4)` 平滑，匹配分 `70 × 平滑率 + 30/(1 + 在手数)`。这是可解释排序；没有把资格考试当作真实专业认证。

**Assignment / Submission / Review / Appeal。** 任务与专家之间只有一个 Assignment；每次重新提交增加 revision，不覆盖旧内容。每题独立份数在领取事务中检查。提交后由另一个角色审核。申诉关联具体修订，原审核员不可处理自己的申诉结论。

**Ledger / PayoutBatch。** 每个 assignment 只有一个应付记录，以数据库唯一约束防止重复计酬。整数“分”计算金额。创建批次与确认凭证是两个权限动作；双人控制只针对账号，无法防止同一个自然人掌握两个账号，因此真实使用还需组织和身份控制。

**Audit / Outbox / Experiment。** 审计记录关键命令与哈希链；outbox 保存评分投递状态和错误；实验报告保存真值哈希、样本数、模型标识与各指标。当前未保存模型权重、训练超参或完整实验预测文件；原始预测输入需由调用方另行归档。

## 状态转换

```text
项目: draft → active ↔ paused → closed
任务: open → completed
             ↘ adjudication → completed
作业: claimed → submitted → accepted
                    ↘ rework → submitted
      claimed → released / expired → claimed
      rework  → released（管理员回收；不得存在待处理申诉）
提交: pending → accepted / rejected（新修订新增一行）
申诉: open → upheld / overturned
账本: payable → batched → externally_paid
                 ↘ payable（撤销尚未核验批次）
```

任务 open 包含尚未集齐全部通过验收作业的阶段；剩余名额根据有效 Assignment 动态计算。已验收意见不同会阻止最终任务完成。项目暂停禁止新领取，但允许已经领取的专家提交。租约回收是访问时触发，无独立后台调度进程。

## 原子性与失败处理

每个写业务命令使用 SQLite `BEGIN IMMEDIATE`，检查和写入在同一事务。并发抢最后名额、预算、应付、版本比较都由服务端处理。异常回滚事务；未提交的草稿独立保存。导入任一新增行非法会整批回滚；已存在的 external_id 跳过。

数据库写锁适用于本地小规模运行；没有验证高并发吞吐或 p99 时延。所有数据读取有明确业务范围，但部分列表全量读取，不能宣称可以处理百万条任务。导入单批最多 500；预测单批最多 5,000；同时在手待提交最多 5；上传单文件最多 8 MB；HTTP 请求体最多 12 MB。稳定运维需分页、队列、Postgres、监控与压力测试。

外发评分只在管理员点击手动同步时调用；每次最多 5 条，每条 8 秒超时。失败写入 outbox 并可重试。投递为至少一次，不宣称跨服务恰好一次。多人同时触发重试可能重复发送相同 ID，需要在目标服务核验实际幂等行为。

## 安全实现与缺口

- PBKDF2-SHA256 盐化密码哈希、随机会话、数据库仅保存会话摘要；12 小时有效期；改密/停用撤销会话；登录节流。
- Cookie HttpOnly / SameSite=Strict，所有业务写接口验证 CSRF；本机 Host、Origin 和 Fetch-Site 检查；JSON 类型和请求体限制；不接受跨域。
- 静态文件严格白名单；用户文本 HTML 转义；无外部脚本、字体或遥测；CSP；下载 CSV 处理公式前缀。
- Gold、其他专家提交、其他专家报酬通过服务端分权过滤。附件须已参与相关任务才可读取。
- 图片/音频仅检查允许的文件签名与体积，没有恶意内容扫描或媒体转码沙箱。不支持任意文档/HTML/SVG 上传。
- 本机 HTTP 无 TLS，Cookie 没有 Secure。不要直接公网暴露或把应用视为经过渗透测试的安全产品。
- 不含组织级防串通、设备指纹、实名验证、SSO/MFA、对称加密数据库或公网上线安全基线。

## 工程目录

`db.py` 定义 schema_version=1，无外部迁移框架。`service.py` 为业务规则单一入口；增加 API 时必须复用服务层权限校验。`quality.py` 允许替换任务风险策略；`EXAMS` 是公开演示题库。`DOMAINS` 是预置领域字典，可二次开发为可管理表。所有第三方连接集中在 `integrations.py`，禁用时核心流程完全可用。

建议扩展时维持现有不变量：旧任务规则不变、专家独立作业、提交修订不可覆盖、验收与最终共识分开、账本唯一、训练/评测切分隔离。单元测试和 HTTP 测试是回归基准。
