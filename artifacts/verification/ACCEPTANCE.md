# ExpertFlow 2.0.0 验收记录

日期：2026-10-30。范围：本地单实例，Python 标准库 + SQLite，入口 `python3 run.py`。`/api/health` 的版本为 `2.0.0`，`productionReady` 为 false。

本文件记录 2026-10-30 收口时的复跑结果。`evidence/unit-tests.txt` 与 `evidence/acceptance.json` 仍是 1.0.0 的历史日志，不能代替这次记录。这次的浏览器报告在 `artifacts/verification/browser/browser-report.json`。

单元测试：`python3 -m unittest discover -s tests` **125 项通过，1 项跳过**（未安装 Crowd-Kit）。另有人员复核后补上的保护：取消未开始任务会退回预算；相同题目不能再导入第二道；从裁决中隔离再恢复仍回到裁决；冻结版本保存当时正文，停用后不能下载；运行中取消的作业不会被写成成功；停用账号会放开没有未结申诉的返工名额；已批准的账目更正改变批次净额，不改原应付。动作字面量测试已通过，界面不再写出 `ACT.UI.`。浏览器使用本机 Google Chrome 直连 `127.0.0.1`，不是渲染桥。报告 `passed=true`，`page_errors` 为空，`external_payments_executed=false`。覆盖创建、导入、发布、指派、草稿保存再打开、提交、无默认结论的审核、批次、另一账号核验凭证、测验、入驻审核、规则改版、导入预检、招募发布、后台作业、团队自检、通知，以及 390px 导航。审核、裁决和申诉有独立页面，决定不预选。Mac、Windows、PostgreSQL 和竞品对比仍未测。

## 已测

| 项 | 状态 | 说明 |
|---|---|---|
| 单元测试合计 | 已测 | 125 项通过，1 项跳过（未安装 Crowd-Kit）。预检会标出超预算和缺失附件；已完成任务隔离后退出当前导出，恢复后回到完成；同一来源组有 eval 时不再进入训练导出。 |
| 到期不清稿，旧 `lease_epoch` 不能写 | 已测 | 到期后原稿仍在。已有租约代数时，旧代数或不带代数的提交都是 409。没有租约记录的旧行仍可写，避免把历史演示作业卡死。 |
| 部分付款核验 | 已测 | `test_partial_payment_is_not_fully_confirmed`。不足额状态为 `partially_confirmed`，`fully_confirmed` 为假，账本行不是 `externally_paid`。凑满后才全额核验。创建人不能自己核验。 |
| 账目更正 | 已测 | `test_adjustment_requires_second_person_and_keeps_base_entry`。申请人不能自批；批准后原始应付 `amount_cents` 不变。 |
| 导入预检不落库 | 已测 | `test_import_preview_does_not_publish_rows`。`will_publish` 为假，预检后项目任务数为 0。 |
| 数据集冻结与撤销 | 已测 | `test_dataset_freeze_excludes_gold_and_can_be_revoked_without_rewrite`。冻结导出排除 Gold；撤销后 `manifest_hash` 与冻结时相同，状态为 `revoked`。 |
| 任务隔离与取消 | 已测 | 隔离后不能新领取，也不能提交已领取作业。已有劳动的任务不能直接取消。 |
| 后台作业 | 已测 | `test_job_survives_new_process_and_can_be_cancelled`。作业写入 SQLite，新进程仍能看到 `queued`。取消后 pump 不会把它标成成功。另一条未取消作业仍可成功。 |
| 通知只给本人 | 已测 | `test_notifications_are_private`。验收通知出现在作业专家自己的列表；另一专家的列表里没有该用户的通知。 |
| 密码重置不发信 | 已测 | `test_password_reset_does_not_send_mail_or_reveal_account`。`delivered` 为假。未知邮箱与已知邮箱返回同一句说明。邮件通道未配置。 |
| 模型辅助保持关闭 | 已测 | `test_model_assist_stays_closed`。`enabled` 为假，响应不包含生成的规则建议。 |
| `productionReady` | 已测 | `test_health_is_not_production_ready`。版本 `2.0.0`，`productionReady` 为 false，`payouts` 为 `ledger_only`。 |
| 1.0 服务端回归仍在同一记录中 | 已测 | 领取并发、权限、CSRF、版本冻结、申诉、账本幂等、切分导出、集成契约（本地模拟）和备份恢复仍由 `tests/test_core.py`、`tests/test_http.py`、`tests/test_backup.py` 覆盖，并计入上述 125 项通过（Crowd-Kit 那一项除外）。 |

## 未测

| 项 | 状态 | 说明 |
|---|---|---|
| 浏览器全链路 | 已测 | 2026-10-30 22:03（北京时间）用 Google Chrome 直连再次跑通 `scripts/browser_verify.py`。见 `artifacts/verification/browser/browser-report.json`。未使用渲染桥。 |
| 视觉令牌与 CSS 观感 | 部分 | `web/style.css` 已按令牌改成浅色工作台，并覆盖 `inbox` 与 `focus-work`。浏览器流程在 1440 与 390 宽度下没有页面报错，也没有整页横向溢出断言失败。没有人工走查每个空态和读屏，不能写成视觉验收完成。 |
| 界面行为的浏览器点击 | 已测 | 审核和准入弹窗在手选之前，`#f-decision` 为空。创建按钮的 `data-action-id` 为 `ACT.PROJECT.NEW`。首页标题仍是「工作总览」。专家首页不再使用 `hero`。 |
| Mac / Windows 原生运行 | 未测 | 没有 Mac/Windows 原生测试。 |
| PostgreSQL 压测 | 未测 | 没有 PostgreSQL 压测。业务库仍是 SQLite。 |
| 竞品与用户对比 | 未测 | 没有真实竞品账号，也没有用户对比。不能写成已全面超过。 |
| LabelLLM 上游实机 | 未测 | 仍是文件桥。没有上游工作台实机。文件契约测试不等于上游导入成功。 |
| Langfuse 真实服务 | 未测 | 仍是手动 outbox。本地模拟 HTTP 契约已测；真实账户与真实 trace 未测。 |
| Crowd-Kit 实机 | 未测 | 未安装则跳过。跳过不是实机通过。 |
| 真实出款 | 未测 | 见阻塞。账本核验已测，转账未测。 |
| 邮件投递 | 未测 | 见阻塞。重置请求的“只记录、不发信”已测；真正发信未测。 |
| 动作字面量契约 | 已测 | `tests/test_contract_ids.py` 通过。界面引用的 `ACT.*` 都在规格的 188 个动作里。并没有实现全部 188 个动作。 |
| Docker、Python 3.10 实机 | 未测 | 1.0 记录里这两项就未实机验证。本次没有新的通过记录。 |

## 阻塞

只列缺凭据或不可逆操作。未做完的产品功能（例如模型辅助保持关闭、视觉令牌未改完、没有 Vite）不写进本表。细节在仓库根目录 `BLOCKERS.md`。

| 项 | 状态 | 说明 |
|---|---|---|
| 真实出款供应商 | 阻塞 | 无供应商、无划款凭据。`payment_provider` 为 `none`。接通后即可能发生不可逆转账。 |
| 邮件通道 | 阻塞 | 未配置。密码重置只落库，`delivered` 为 false。 |
| 上游三件套实机 | 阻塞 | LabelLLM 无上游实机；Langfuse 无真实凭据与服务；Crowd-Kit 未安装则无法做实机调用。 |
| 竞品对比 | 阻塞 | 没有可登录的真实竞品账号，也没有用户对照样本。不能写成已全面超过。 |
