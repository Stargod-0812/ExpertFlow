# ExpertFlow · 专家作业与模型评测平台

**交付版本：2.0.0 / 2026-10-30。** 一个实际可运行、可修改的本地专家作业平台。包含运营、专家、质量审核、结算四种角色，业务写入持久化到 SQLite。核心运行只需要 **Python 3.10+ 和现代浏览器**，不需要 pip、Node、Docker、模型密钥或外部数据库。

这是独立实现的本地业务核心，附带 LabelLLM 文件桥接、Crowd-Kit 可选适配和 Langfuse 评分投递适配。**它不是 LabelLLM Fork，也不包含三个上游平台的完整部署。** 当前可用于演示、产品验证和本地受控试用。启动横幅与 `/api/health` 的版本为 `2.0.0`，`productionReady=false`。真实支付未接通，邮件未配置，模型辅助接口固定返回未启用。

域服务仍是 Python 标准库 + SQLite，本地入口仍是 `python3 run.py`。没有引入 FastAPI，也没有 React / Vite 构建。决定与代价见 `docs/adr/`。验收表见 `artifacts/verification/ACCEPTANCE.md`。缺凭据与不可逆操作见 `BLOCKERS.md`。

## 第一次运行

解压 ZIP 后进入 `ExpertFlow` 文件夹。Mac 双击 `start.command`；Windows 双击 `start.bat`。也可以直接运行：

```bash
python3 run.py --open
```

浏览器地址为 `http://127.0.0.1:8765`。Python 命令在 Windows 通常为 `py -3`。Mac 因文件执行权限而不能双击时，在终端运行 `bash start.sh`，无需降低系统安全设置。

默认启动演示工作区，首次自动创建 **7 个虚构账号、4 类项目、30 条任务**，已有作业、返工、待审核、分歧仲裁、结算批次、反馈和评测实验。右上角可直接切换角色。统一演示密码：`ExpertFlow-Demo-2026!`。只有演示模式允许免密码切换；不要把真实或机密数据放入演示工作区。

| 演示身份 | 邮箱 | 用途 |
|---|---|---|
| 运营管理员 | admin@expertflow.local | 项目、任务、专家、规则、集成与审计 |
| 质量负责人 | reviewer@expertflow.local | 验收、返工、分歧仲裁、独立复核 |
| 结算负责人 | finance@expertflow.local | 应付账本、批次与外部凭证核验 |
| 陈予安 / 林知夏 / 周砚 | expert1 / expert2 / expert3 @expertflow.local | 专家领取、作业、申诉、个人报酬 |
| 待入驻专家 | applicant@expertflow.local | 能力测验与入驻审核 |

运行窗口中按 `Ctrl+C` 停止。数据默认保存在 `data/demo`，重启保留，不会重置。端口占用时加 `--port 8766`。启动过程如果被中断而留下不完整初始化，会明确报错；保留原目录并用新的 `--data-dir` 启动，不会自动删除数据。

## 使用自己的空白工作区

```bash
python3 run.py --mode local --open
```

首次仅生成管理员，随机初始密码写入 `data/local/bootstrap-credentials.txt`。登录后在账号设置修改密码并删除该文件。**空白工作区与演示数据分离，关闭演示身份切换。** 登录页可申请专家；管理员可邀请审核、财务和专家成员。专家邀请通过后仍需通过领域测验。真实项目需把内置演示题库替换为私有且可信的认证体系。

本版只绑定回环地址，不提供远程专家访问。多人角色可在本机不同浏览器会话中验证；实际远程协作需要另外完成 TLS、身份体系、服务部署与安全验收。

## 推荐体验路径

先以管理员进入“质量中心”，查看种子数据中的待审核、返工和分歧。再切换到专家，在“任务大厅”领取一条题目，选择结论、填写二元 Rubric 和理由，保存草稿或提交。切回审核员验收，回到“结算账本”查看新增应付。

管理员勾选应付记录生成批次后，**换财务账号**核验外部凭证。该操作只登记外部付款结果，系统不会转账。部分金额核验后的状态是 `partially_confirmed`，剩余金额未覆盖前不算全额完成。最后从项目详情导出 DPO、SFT 或独立评测集，在“数据与评测”导入已有模型预测做比较。

更完整的演示脚本见 [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md)。

## 产品不变量

- 正式提交按该作业已有修订的最大编号加一插入新记录，原修订保留、不被覆盖。
- 领取到期后作业状态变为 `expired` 并释放作业权，该作业上的草稿仍保留。
- 审核通过会为该作业生成应付记录；任务的数据集最终结论要等冗余份数到齐且结论一致，或经仲裁写入 `final_label`，因此单次通过不等于最终结论。
- 分歧仲裁只选定任务的最终提交版本，已验收的少数意见不会被自动拒付。
- 外部凭证累计金额未达到批次总额时状态为 `partially_confirmed`，这不算全额完成，系统只登记核验、不转账。
- 没有 Langfuse 真实凭据时外部评分投递保持关闭，`/api/health` 与集成状态中的 `productionReady` 为 false。

## 已实现的业务能力

- 专家申请、入驻审核、领域测验、成员邀请、状态管理、质量画像与资格过滤。
- 四种任务：A/B 偏好、分类、二元 Rubric、SFT 答案撰写。任务规则/单价快照、配置版本、预算预留、JSON/JSONL/CSV 导入与去重、单项目精确重复跨 train/eval 检查、人工指派和自助领取。
- 事务内名额占用、重复领取保护、最多 5 个在手待提交任务、租约超时回收、持久化草稿、图片/音频附件、不可覆盖的提交修订。
- 到期不清稿：作业权释放后原稿仍在，重新领取会更换 `lease_epoch`，旧代数不能写入。
- 导入预检不落库。数据集冻结排除 Gold，撤销不改 manifest。任务隔离后不能领取。已有劳动的任务不能直接取消。
- Gold、理由长度、重复理由、速度、Rubric、分歧、疑似个人信息等规则信号；独立人工验收、返工、申诉与不同审核员复核；分歧仲裁；异常返工名额回收且保留历史。
- 每份已验收作业唯一应付记录、分级可见账本、结算批次、双人外部付款凭证核验、部分核验与全额核验分开、账目更正需第二人审批且不改原始应付金额、CSV 对账、批次撤销。
- 后台作业写入 SQLite。新进程仍能看到队列；取消后的作业不会被 pump 标成成功。通知只给本人。
- 密码重置只记录，不发信。模型辅助接口固定返回未启用。
- 真实数据库指标、质量漏斗、独立评测样本上的模型预测对比、覆盖率、真值摘要、反馈工单、角色审计、哈希链检查、备份恢复。

界面侧：操作按钮带 `data-action-id`；审核、申诉、准入没有默认结论；运营首页用待办替换宣传横幅；作业页为 `body` 加上 `focus-work`。视觉令牌由另一项任务改 CSS，本说明不把它当成已经视觉验收。

详细对应 JD 的实现及边界见 [docs/JD_ACCEPTANCE.md](docs/JD_ACCEPTANCE.md)。

## 测试与证据

```bash
python3 scripts/check.py
```

标准库测试不需要安装依赖。**单元测试记录：81 项通过，1 项跳过**（未安装 Crowd-Kit）。`evidence/unit-tests.txt` 与 `evidence/acceptance.json` 仍是 1.0.0 的 68 项通过、1 项跳过日志，本页没有把那份旧日志改写成 2.0 复跑结果。

**浏览器未复测。** 1.0 曾用 `python3 scripts/browser_verify.py --render-bridge` 跑过界面桥接；这次界面补丁之后，浏览器全链路没有重跑。不要把那份旧步骤数写成 2.0 已通过。常规环境可安装 Playwright 后运行：

```bash
python3 scripts/browser_verify.py
```

`--render-bridge` 仅是受限环境的测试选项，应用运行不使用桥接。交付环境记录过 Linux；Mac、Windows 原生测试没有做。没有 PostgreSQL 压测。没有真实竞品账号或用户对比。

## 上游项目如何复用

| 项目 | 本版实际做了什么 | 未完成的验证 |
|---|---|---|
| LabelLLM | 按上游 `DataCreate` / `Message` 数据结构做单题 JSONL 导入导出；固定 UUID、双回答、上下文元数据 | 仍是文件桥，没有上游实机；没有克隆、部署或工作台导入联调 |
| Crowd-Kit | 实现可选 `crowdkit.aggregation.MajorityVote` 调用；不可用时明确使用原生多数统计；并列不自动裁决 | 未安装则单元测试跳过；没有实机调用记录 |
| Langfuse | 验收后生成持久化评分 outbox；显式开关、手动发送、错误保留、可重试；本地模拟服务验证 HTTP 契约 | 仍是手动 outbox；无真实凭据/服务联调 |

外部服务不会自动发送数据。配置与许可证说明见 `docs/INTEGRATIONS.md` 和 `THIRD_PARTY.md`。

## 文件入口

`run.py` 启动；`expertflow/service.py` 业务规则；`db.py` 数据模型/事务/审计；`security.py` 登录和权限；`quality.py` 风险信号与聚合；`integrations.py` 适配；`server.py` HTTP；`web/` 完整本地界面（无构建步骤）；`tests/` 回归测试；`scripts/` 检查/浏览器/备份恢复；`examples/` 导入样本；`docs/` 产品与技术交接；`docs/adr/` 2.0 决定；`artifacts/verification/ACCEPTANCE.md` 已测 / 未测 / 阻塞；`BLOCKERS.md` 缺凭据与不可逆项；`evidence/` 1.0 测试记录。

不包含真实密钥、真实个人数据、运行数据库、外部平台源码、依赖安装目录或字体文件。自建代码使用 MIT License。
