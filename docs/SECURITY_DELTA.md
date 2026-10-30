# ExpertFlow 2.0 安全差量

只读审查之后，又改了三处：专家看到的项目 `earned_cents` 只含本人合计，并去掉预算预留；已有租约代数时，不带代数的提交会被拒绝；任务隔离后不能继续提交。注册接口仍会在邮箱已存在时返回 409，这是原有行为，没有改。

只读审查 `expertflow/server.py`、`expertflow/service.py` 及相关测试。临时库核对了租约、隔离、项目合计、幂等键、导入预检和部分付款。审查当时未改业务代码。

没有高危项，也没有跨账号接管。下面 4 条为低严重度。第 5 条不存在。

## 1. 项目合计包含他人报酬

- 风险：已登录专家请求项目列表时，`stats.earned_cents` 是该项目全部应付合计。演示库中专家本人合计 4000 分，接口返回 8000 分。响应里没有他人姓名、单笔金额或付款批次。`ledger` 仍只返回本人分录，且专家的批次列表为空。
- 代码位置：`expertflow/service.py` 的 `projects`、`_project_stats`。入口是 `Handler.handle_request` 的 `GET /api/projects`。
- 严重程度：低。
- 测试：`tests/test_core.py` 的 `test_ledger_expert_scope` 覆盖账本范围。没有测试要求专家看到的 `earned_cents` 等于本人合计。

## 2. 未登录注册会区分邮箱是否已存在

- 风险：`POST /api/auth/register` 在邮箱已存在时返回 409，文案是「邮箱已注册」。密码重置对已知邮箱和未知邮箱返回同一组字段，`delivered` 为 false。公开招募只查询 `status='published'`。`GET /api/bootstrap` 在 demo 模式返回演示账号的 id、姓名、邮箱和角色，不含口令；其他模式是空数组，供登录页使用。
- 代码位置：`expertflow/service.py` 的 `register`；`expertflow/server.py` 的 `Handler.handle_request`。
- 严重程度：低。请求还要带本机 Host。
- 测试：重置有 `tests/test_http_v2.py` 的 `test_password_reset_hides_account_existence`，以及 `tests/test_v2.py` 的 `test_password_reset_does_not_send_mail_or_reveal_account`。注册的 409 分支没有对应测试。

## 3. 不传租约代数时，新租约仍可写入

- 风险：`_require_epoch` 在请求体没有 `lease_epoch` 时直接返回。临时库里同一专家释放后再领取，代数从 1 变为 3；带上旧代数提交得到 409；不带该字段的提交成功。不带该字段的草稿保存会写上新内容。另一名专家写同一作业得到 403。作业处于 `released` 或 `expired` 时，状态检查会拒绝写入。`docs/adr/0002-expiry-keeps-draft.md` 已把「缺字段不做代数比对」记为当前代价。
- 代码位置：`expertflow/service.py` 的 `_require_epoch`，调用方是 `draft` 和 `submit`。
- 严重程度：低。
- 测试：`tests/test_v2.py` 的 `test_expiry_keeps_draft_and_old_epoch_cannot_write` 锁定的是带上旧代数会被拒绝。

## 4. 任务隔离后，原领取人仍可提交

- 风险：`quarantine_task` 把任务标成 `quarantined`，且只有管理员能调用。新的领取会失败。已经领取的专家仍可提交。临时库中提交状态为 `pending`，任务状态仍是 `quarantined`。另一名专家读取该草稿得到 403。
- 代码位置：`expertflow/service.py` 的 `quarantine_task`。`submit`、`draft`、`task_detail` 不检查隔离状态。
- 严重程度：低。
- 测试：`tests/test_v2.py` 的 `test_quarantine_blocks_claim_and_cancel_refuses_started_work` 覆盖新领取，以及已有劳动时不能直接取消。没有覆盖隔离后的提交。

## 重点项里未发现可利用问题

### 密码重置与招募公开列表

- 风险：未发现可利用问题。`request_password_reset` 不按邮箱是否注册分叉，响应字段相同。`recruitment_list(public=True)` 以及非管理员的已登录列表，都只选出已发布记录，列是 `id`、`title`、`domain`、`status`、`capacity`、`body`、`created_at`。
- 代码位置：`request_password_reset`、`recruitment_list`；`Handler.handle_request` 的 `/api/auth/reset`、`/api/recruitment/public`。
- 严重程度：无。
- 测试：重置有服务层和 HTTP 测试。公开列表的列范围没有单独测试。

### 草稿、通知、Gold、他人报酬明细

- 风险：未发现可利用问题。`draft_history` 允许本人，以及 `admin`、`reviewer`；专家读取他人作业为 403（临时库已核对）。`notifications` 的列表和标记已读都带 `user_id`。专家的任务详情和可领列表没有 `gold_label`；该字段只在 `_task_view` 里加给 `admin` 和 `reviewer`。他人报酬的单笔明细见第 1 条的项目合计，账本明细本身未越权。
- 代码位置：`draft_history`、`notifications`、`_task_view`、`ledger`。
- 严重程度：无（合计见第 1 条）。
- 测试：`test_notifications_are_private`；`test_draft_persists_and_expert_isolation`；`test_ledger_expert_scope`。`draft_history` 的跨用户用例没有测试。

### 备份

- 风险：未发现可利用问题。`POST /api/ops/backup` 先执行 `role(user,'admin')`。目标路径是 `data_dir/backups/manual-<unix 时间>.sqlite3`，文件名来自整数时间。响应里的 `path` 只有文件名。`Database.backup` 写入该路径。按这段拼接方式，目标位于数据目录内。
- 代码位置：`Handler.handle_request`；`expertflow/db.py` 的 `Database.backup`。
- 严重程度：无。
- 测试：`tests/test_backup.py` 覆盖命令行 zip 的路径穿越和拒绝覆盖。没有 HTTP 测试断言非管理员不能调用这个接口。

### 幂等键

- 风险：未发现可利用问题。读写条件是 `user_id` 加 `idempotency_key`，主键也是这两列。临时库中，用户 A 的键对用户 B 读回执得到空；两个用户使用同一键会各自保存一条回执。同一用户用同一键发送不同正文得到 409。
- 代码位置：`read_receipt`、`save_receipt`；表 `command_receipts`。
- 严重程度：无。
- 测试：`test_idempotency_key_replays_same_body`、`tests/test_http_v2.py` 的 `test_job_idempotency_replays_same_id_and_conflicts`。没有跨用户用例。

### 部分付款

- 风险：未发现可利用问题。新凭证写入前检查批次 `created_by` 与当前用户不同。部分金额和补齐尾款都走 `confirm_batch`。临时库中，制单人核验 1 分以及核验剩余金额都是 403；另一账号可以记下部分核验，状态为 `partially_confirmed`。
- 代码位置：`confirm_batch`。
- 严重程度：无。
- 测试：`test_partial_payment_is_not_fully_confirmed`、`test_batch_two_person_confirmation_and_retry`。

### pump

- 风险：未发现可利用问题。`POST /api/jobs/pump` 在调用 `pump_jobs` 之前执行 `role(user,'admin')`。`expert`、`reviewer`、`finance` 不通过该检查。
- 代码位置：`Handler.handle_request`；`pump_jobs`。
- 严重程度：无。
- 测试：`test_expert_cannot_enqueue_maintenance_job` 覆盖入队。`test_job_survives_new_process_and_can_be_cancelled` 直接调用 `pump_jobs`，不经过 HTTP 的角色检查。没有「非管理员调用 pump 得到 403」的 HTTP 测试。

### 导入预检、冻结与撤销、账目更正、模型辅助

- 风险：未发现可利用问题。`preview_import` 仅 `admin`，专家调用为 403，且不入库。冻结允许 `admin` 与 `reviewer`，撤销仅 `admin`；jsonl 交付导出跳过带 `gold_label` 的任务。账目更正拒绝申请人审批自己的记录。`assist_disabled` 返回 `enabled: false`，不生成规则或审核结论。
- 代码位置：`preview_import`、`freeze_dataset`、`revoke_dataset`、`approve_adjustment`、`assist_disabled`。
- 严重程度：无。
- 测试：`test_import_preview_does_not_publish_rows`、`test_dataset_freeze_excludes_gold_and_can_be_revoked_without_rewrite`、`test_adjustment_requires_second_person_and_keeps_base_entry`、`test_model_assist_stays_closed`、`test_admin_assist_stays_disabled`。
