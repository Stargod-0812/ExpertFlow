# ExpertFlow · 专家作业与模型评测平台

**交付版本：1.0.0 / 2026-10-28。** 一个实际可运行、可修改的本地专家作业平台。包含运营、专家、质量审核、结算四种角色，业务写入持久化到 SQLite。核心运行只需要 **Python 3.10+ 和现代浏览器**，不需要 pip、Node、Docker、模型密钥或外部数据库。

这是独立实现的本地业务核心，附带 LabelLLM 文件桥接、Crowd-Kit 可选适配和 Langfuse 评分投递适配。**它不是 LabelLLM Fork，也不包含三个上游平台的完整部署。** 当前可用于演示、产品验证和本地受控试用；`productionReady=false`。真实支付、外部专业资质核验、多租户及公网部署不在已交付验收范围内。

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

管理员勾选应付记录生成批次后，**换财务账号**核验外部凭证。该操作只登记外部付款结果，系统不会转账。最后从项目详情导出 DPO、SFT 或独立评测集，在“数据与评测”导入已有模型预测做比较。

更完整的演示脚本见 [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md)。

## 已实现的业务能力

- 专家申请、入驻审核、领域测验、成员邀请、状态管理、质量画像与资格过滤。
- 四种任务：A/B 偏好、分类、二元 Rubric、SFT 答案撰写。任务规则/单价快照、配置版本、预算预留、JSON/JSONL/CSV 导入与去重、单项目精确重复跨 train/eval 检查、人工指派和自助领取。
- 事务内名额占用、重复领取保护、最多 5 个在手待提交任务、租约超时回收、持久化草稿、图片/音频附件、不可覆盖的提交修订。
- Gold、理由长度、重复理由、速度、Rubric、分歧、疑似个人信息等规则信号；独立人工验收、返工、申诉与不同审核员复核；分歧仲裁；异常返工名额回收且保留历史。
- 每份已验收作业唯一应付记录、分级可见账本、结算批次、双人外部付款凭证核验、CSV 对账、批次撤销。
- 真实数据库指标、质量漏斗、独立评测样本上的模型预测对比、覆盖率、真值摘要、反馈工单、角色审计、哈希链检查、备份恢复。

详细对应 JD 的实现及边界见 [docs/JD_ACCEPTANCE.md](docs/JD_ACCEPTANCE.md)。

## 测试与证据

```bash
python3 scripts/check.py
```

标准库测试不需要安装依赖。交付环境执行 **69 项测试：68 项通过，1 项明确跳过**（Crowd-Kit 未安装）。覆盖并发领取、权限、CSRF、版本冻结、回退、申诉、账本幂等、切分、导出、实验覆盖率、集成契约和备份恢复。详情见 `evidence/unit-tests.txt`。

浏览器流程也已经执行：完整创建→分发→草稿→提交→验收→账本→双人凭证核验；另检验入驻、测验、规则改版和 390 px 响应式布局。测试环境的 Chromium 禁止 URL 导航，因此采用 **Chromium DOM/JavaScript + 显式 Python 本地 HTTP 传输桥**。页面和真实后端均运行；浏览器原生网络/下载行为没有在此桥接模式中验证。真实 Cookie、Host、Origin、CSRF 行为由独立 HTTP 测试验证。未修改浏览器安全策略。

常规环境可安装 Playwright 后运行 `python3 scripts/browser_verify.py`，进行直接浏览器访问。`--render-bridge` 仅是受限环境的测试选项，应用运行不使用桥接。截图与报告在 `evidence/`。交付环境为 Linux / Python 3.13.5；Mac、Windows、Python 3.10 与 Docker 未实机验证。附带的跨平台 GitHub Actions 工作流未在你的仓库运行。

## 上游项目如何复用

| 项目 | 本版实际做了什么 | 未完成的验证 |
|---|---|---|
| LabelLLM | 按上游 `DataCreate` / `Message` 数据结构做单题 JSONL 导入导出；固定 UUID、双回答、上下文元数据 | 没有克隆、部署或进行上游工作台导入联调；不支持多轮无损迁移 |
| Crowd-Kit | 实现可选 `crowdkit.aggregation.MajorityVote` 调用；不可用时明确使用原生多数统计；并列不自动裁决 | 未安装上游依赖，实机测试跳过；不包含 Dawid-Skene 等可靠性估计 |
| Langfuse | 验收后生成持久化评分 outbox；显式开关、手动发送、错误保留、可重试；本地模拟服务验证 HTTP 契约 | 无真实凭据/服务联调；只向已有 trace 发送人工评分；不创建完整 Agent Trace |

外部服务不会自动发送数据。配置与许可证说明见 `docs/INTEGRATIONS.md` 和 `THIRD_PARTY.md`。

## 文件入口

`run.py` 启动；`expertflow/services/` 业务规则（按领域分包，`service.py` 兼容转发）；`db.py` 数据模型/事务/审计；`security.py` 登录和权限；`quality.py` 风险信号与聚合；`integrations.py` 适配；`server.py` HTTP；`web/js/` 完整本地界面（按页面分 ES 模块，无构建）；`tests/` 回归测试；`scripts/` 检查/浏览器/备份恢复；`examples/` 导入样本；`docs/` 产品与技术交接；`evidence/` 实际测试记录。

**按业务流程读代码、做练习，从 [docs/LEARNING.md](docs/LEARNING.md) 开始。**

不包含真实密钥、真实个人数据、运行数据库、外部平台源码、依赖安装目录或字体文件。自建代码使用 MIT License。
