# 人员复核

下面原文是当时的 8 条判断。随后的提交已经改了其中的行为：账目更正进入批次净额、冻结保存正文且停用后不能下载、隔离恢复回到原状态、相同题目拒绝导入、取消未开始任务退回预算、停用放开返工名额、取消中的作业不会被写成成功。结算页显示净额。预检会标出超预算、缺失附件和重复题。已完成任务可以隔离并退出当前导出。同一来源组一旦有 eval 样本，训练导出不再包含该组。

仍没有做完的是：来源组会拦住 DPO、SFT 和 LabelLLM 的训练行，但仍不是完整泄漏分组模型；188 个动作没有逐条做成独立流程；没有 PostgreSQL、Mac/Windows、真实出款、邮件和上游实机。账目更正已经可以申诉：申诉期间不计入净额，也不能进入批次。

# 当时的 8 处

只读对照 `expertflow/service.py`、`web/app.js`、`artifacts/verification/ACCEPTANCE.md`，以及计划书 `07_DOMAIN_AND_STATE.md` 的不变量段（仓库内没有 `docs/07`）。下面 8 条都会让操作者按界面或按现有测试得出错误结论，或者让 INV-05、INV-07、INV-09、INV-13 和作业取消在代码里没有落地。不改需求，也不把本地单实例说成已经超过别的产品。

验收记录里的「已测」只覆盖该表点名的断言。某条行为已经有测试锁住的，放在文末，不计入这 8 条。

## 1. 批准账目更正不追加应付

`Service.approve_adjustment` 在第二人批准后只执行 `UPDATE ledger_adjustments SET status=?, approved_by=?, resolved_at=?`，然后审计。它不插入新的 `ledger` 行，也不改任何应付的可支付余额。`Service.ledger` 的 `totals` 只按 `ledger.status` 对 `ledger.amount_cents` 求和，读不到已批准的 `amount_cents`。负向更正批完以后，原应付仍是 `payable`，`Service.create_batch` 仍可以整笔划进批次。

INV-05 要求欺诈或账务错误走「有证据、可申诉、双人批准的调整」，调整是追加分录。双人批准这一半有测试。追加分录和申诉没有：全库没有针对 `ledger_adjustments` 的申诉函数。`web/app.js` 的 `adjustmentsView` 让人填「调整金额」并点批准；点击处理里的 `adjust-approve` 分支提示「已批准。原始应付金额没有改写。」批准状态会变成 `approved`，结算合计不动。多条待批时，这个分支用 `document.querySelector('.review-card textarea')` 取第一张卡片的说明，交给 `approve_adjustment` 写进审计。点第二张卡片时，审计里的证据是第一张的句子。

`tests/test_v2.py` 的 `test_adjustment_requires_second_person_and_keeps_base_entry` 锁住的是申请人不能自批，以及原行 `amount_cents` 不变。它没有断言批准后出现可支付的追加分录。

## 2. 冻结和撤销不停止导出

`Service.freeze_dataset` 调用 `Service.export_data` 算出正文，只把 `manifest_hash` 和 `item_count` 写入 `datasets`，不保存当时的行。`Service.revoke_dataset` 把该行状态改成 `revoked` 并保留哈希。`Service.export_data` 按当前 `tasks.status=='completed'` 且非 Gold 重新组文件，函数体内不读 `datasets`。

之后再完成一条任务，项目上的 JSONL / DPO / SFT / eval 下载会变长，冻结行的哈希仍是旧值。撤销之后下载仍返回这些已完成任务。`web/app.js` 的 `datasetView` 写着「撤销后停止分发，不改写原来的摘要」。摘要哈希确实不改；分发没有停。

`Service.quarantine_task` 只接受 `open` 和 `adjudication`。已经 `completed` 的任务返回 409，继续留在 `export_data` 的输出里。计划书要求任意可生产状态都能按权限隔离，隔离不能直接变成已交付。现在已交付的样本没有隔离入口。

`tests/test_v2.py` 的 `test_dataset_freeze_excludes_gold_and_can_be_revoked_without_rewrite` 锁住的是冻结导出不含 Gold，以及撤销后 `manifest_hash` 相同。它没有断言撤销后 `export_data` 为空，也没有断言冻结后的下载字节保持不变。

## 3. 解除隔离把待仲裁退回待领取

`Service.quarantine_task` 允许把 `adjudication` 改成 `quarantined`。`Service.restore_task` 不看隔离前的状态，一律 `UPDATE tasks SET status='open'`。恢复原因只是一段至少 5 个字的文本，没有重新校验样本。

待仲裁任务上通常已经有多名 `accepted` 作业，名额已被占满。恢复后 `Service.adjudicate` 因状态不是 `adjudication` 返回 409，`Service.review_queue` 的仲裁列表只查 `status='adjudication'`，这条分歧从质量队列消失。`Service.export_data` 又要求 `completed`，所以它也进不了交付。界面上的状态是「待领取」，剩余名额是 0。

`tests/test_v2.py` 的 `test_quarantine_blocks_claim_and_cancel_refuses_started_work` 只对从未领取、状态为 `open` 的任务调用 `restore_task`。它没有覆盖从仲裁中隔离再恢复。

## 4. 精确重复只在跨切分时拒绝，预检两种都不拒绝

`Service.import_tasks` 内部的 `fingerprint` 只哈希 `prompt`、两个回答、`context` 和附件。同一项目里切分不同才 `require` 失败。切分相同的两行，外部编号不同就会各插入一道任务，随后可以分别领取、验收并进入训练导出。哈希里没有 `source_group`。INV-09 要求按 `source_group` 做训练/评测隔离，精确哈希冲突是强阻塞。跨切分这一种冲突有测试；同一切分的精确冲突，以及来源分组，没有。

`Service.preview_import` 不计算这枚指纹，也不看预算和附件是否存在。跨切分的两行、超出 `budget_cents` 的一批、指向不存在附件的一行，预检都可以是 `status='ready'`、`will_publish=false`。确认导入再由 `import_tasks` 整批拒绝，或在同一切分时真的写成两道题。`web/app.js` 点击处理里的 `import-preview` 分支把 `summary.ready` 显示成「可导入」。

`tests/test_core.py` 的 `test_exact_duplicate_cross_split_rejected` 只锁跨切分导入失败。`test_import_preview_does_not_publish_rows` 只锁预检不写任务。

## 5. 弹窗导入丢掉预检的映射和排除勾选，导入页把排除条数印成对象

`web/app.js` 的 `importModal` 把列映射放在只有 `data-map`、没有 `name` 的输入上。预检出错误时，`import-preview` 分支会插入 `#exclude-invalid`，文案是「排除这些错误行，只导入其余行。这个选择会写入审计。」弹窗主按钮走 `importModal` 的提交回调，`formData(form)` 里没有 `mapping`，也没有 `exclude_invalid`。服务端因此按未映射的列导入；有错误行时因为缺少布尔 `True` 而整批回滚。操作者勾过的排除没有进入 `Service.import_tasks` 的审计。

导入页的 `import-commit` 分支会在勾选时发送 `exclude_invalid: true`。这一段和布尔开关的约定一致。同一请求仍只有 `content` 和 `format`。`state.importPreview` 不保存预检用过的 `mapping`。`Service.import_tasks` 返回的 `excluded` 是对象数组。该分支把这个数组直接拼进 `state.receipt` 和 toast，页面上的句子是「排除 [object Object] 条」，不是条数。空数组则会变成「排除  条」。`frame` 会把这条回执继续画在后续页面上。

`tests/test_import_exclusion.py` 锁住的是直接调用 `import_tasks` 时，布尔 `True` 才排除并写入审计，字符串 `"true"` 整批回滚。它不经过 `importModal` 或 `import-commit`。

## 6. 取消未开始任务不释放预算预留

`Service.cancel_task` 在没有有效作业且状态为 `open` 时，把任务改成 `cancelled`。`Service.import_tasks` 和 `Service.update_config` 计算已占用预算时，对 `tasks` 全表求和：`reward_cents * redundancy`，不排除 `cancelled`。`Service._project_stats` 的 `reserved_cents` 用同一公式。项目页「预留作业预算」因此不下降，下一次导入仍可能返回「项目预算不足」。

INV-07 规定取消只释放未发生劳动的承诺，预算上限要覆盖未赚取承诺、已验收净应付和已确认的额外费用。未开始任务的承诺在取消后仍然占着上限。已有劳动不能直接取消这一点有测试，不能用来证明预算已经退回。

## 7. 停用账号不释放待修订名额

`web/app.js` 的 `userStatusModal` 写着「停用会撤销会话并释放已领取但未提交的任务。」`Service.user_status` 在 `suspended` 时会删会话，但 `UPDATE` 只覆盖 `state='claimed'`。`rework` 仍占着名额：`Service._claim` 把 `claimed` 和 `rework` 都算进「同时持有」和任务占位。被停用的人已无法登录，这份待修订作业继续挡住其他专家，也使 `Service.cancel_task` 因已有劳动而失败，直到有人另走 `Service.reclaim`。

`tests/test_core.py` 的 `test_suspend_revokes_session_and_releases_claim` 锁住的是会话撤销和 `claimed` 被释放。

## 8. 取消运行中的作业挡不住 pump 把它写成成功或重新排队

`Service.job_command` 允许取消 `queued` 和 `running`。`web/app.js` 的 `jobView` 对这两种状态都给出取消按钮，点击后提示「作业已取消。」`Service.pump_jobs` 在领取时把作业改成 `running`，执行结束后无条件 `UPDATE jobs SET status='succeeded'`，失败分支则写成 `queued` 或 `dead`。两条 `UPDATE` 都不检查当前是否已是 `cancelled`。

取消发生在 `Service._execute_job` 期间时，`dataset.freeze` 会先调用 `Service.freeze_dataset` 把数据集写入，然后状态被改成 `succeeded`。失败且尝试次数未到 3 时，已取消的作业会被改回 `queued`，下一轮再跑。`tests/test_v2.py` 的 `test_job_survives_new_process_and_can_be_cancelled` 锁住的是仍为 `queued`、尚未被 pump 领取时取消，随后 pump 不会把它标成成功。

## 已有测试、不计入这 8 条

这些行为容易和上面的缝混在一起。测试已经锁住的部分不再当作缺口。

- 部分核验不是全额、超出剩余金额会拒绝、同一批次同一凭证号不重复累加、制单人不能核验自己的批次：`Service.confirm_batch`。见 `test_partial_payment_is_not_fully_confirmed`、`tests/test_finance_truth.py`、`test_batch_two_person_confirmation_and_retry`。
- 有活动租约代数时，旧代数和缺字段都不能写；到期保留草稿：`Service._require_epoch`、`Service._expire`、`Service.draft`、`Service.submit`。见 `test_expiry_keeps_draft_and_old_epoch_cannot_write`。
- 隔离之后用当前代数提交返回 409，且不产生提交和账本：`Service.quarantine_task`、`Service.submit`。见 `test_quarantine_rejects_current_epoch_submit_without_ledger`。
- 最后一个名额并发只有一方领取成功：`Service._claim`。见 `test_claim_concurrency_last_slot`、`test_two_experts_only_one_takes_the_last_slot`。
- 验收重复调用不会生成第二笔基础应付：`Service.review`、`Service._accept`。见 `test_review_replay_cannot_duplicate_ledger`。
- 分歧未裁决时训练导出为空；裁决选定已验收版本后才导出。`Service.adjudicate` 不删除已有应付。见 `test_disagreement_requires_adjudication`。
- 申诉须由另一审核人处理，申诉未结时不能再提交：`Service.resolve_appeal`、`Service.submit`。见 `test_appeal_requires_independent_reviewer`。
- 专家账本和项目 `earned_cents` 不含他人金额：`Service.ledger`、`Service.projects`。见 `test_ledger_expert_scope`、`test_expert_ledger_and_project_earnings_exclude_others`。
- Gold 不进最终导出，eval 不进训练导出：`Service.export_data`。见 `test_gold_never_exported_as_final_data`、`test_eval_never_exported_to_training`。
- 预检不写任务；错误行只有布尔 `exclude_invalid is True` 才排除并记入审计：`Service.preview_import`、`Service.import_tasks`。见 `test_import_preview_does_not_publish_rows`、`tests/test_import_exclusion.py`。
