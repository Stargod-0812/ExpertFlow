# ADR 0003：部分付款核验不算全额完成

## 问题

外部凭证金额小于批次总额时，批次和应付记成什么状态。不足额能否显示为已付清。账目更正能否改写原始应付金额，以及谁可以审批。

## 选项

1. 收到任意一张凭证，就把批次和应付改成 `externally_paid`。
2. 已核验金额小于总额时，状态为 `partially_confirmed`，剩余金额大于 0，不算全额完成。凑满总额后才是 `externally_paid`。原始应付金额保持不变；更正由另一人审批。
3. 用一笔调整直接改掉原始 `amount_cents`，让账面立刻变成 0 差额。

## 决定

采用选项 2。部分付款核验状态为 `partially_confirmed`，`fully_confirmed` 为假，不算全额完成。账目更正需要第二人审批，且不改原始应付金额。平台不发起转账。

## 理由

凭证金额和应付总额是两笔数。不足额若标成已付清，结算合计和导出都会把未结清批次当成完成。原始应付来自验收通过时的记账，更正若改同一行的金额，事后对不上“当时验收了多少”。

`confirm_batch` 把本次凭证金额累加到 `payment_evidence`。累计小于 `total_cents` 时，批次和该批次下的账本行都写成 `partially_confirmed`。累计覆盖总额时才写成 `externally_paid`，并带上 `fully_confirmed: true`。同一外部凭证号再次提交走幂等返回，不重复累加。批次创建人不能核验自己创建的批次。

`request_adjustment` 另记一条待审批调整，金额可以为负，且不能为 0。`approve_adjustment` 拒绝申请人自批。审批返回 `base_ledger_unchanged: true`。测试核对原始应付的 `amount_cents` 在批准后保持原值。

健康检查中 `payouts` 为 `ledger_only`。账本响应里的 `payment_provider` 为 `none`。界面文案写明部分核验不能视为已付清。

## 代价

财务要分次登记，才能把一批从部分核验推进到全额核验。`cancel_batch` 仍只允许撤销状态为 `prepared` 的批次；已经 `partially_confirmed` 的批次不走这条“尚未核验就退回应付”的路径。

调整审批当前锁住的是“不能自批”和“原始应付金额不变”。测试没有断言批准后已经插入一条新的已入账应付。把更正说成“账上已经多了一笔可支付余额”超出了已测范围。

真实出款供应商没有接入。任何 `externally_paid` 都只表示凭证核验登记完成。

## 反例

用 1 分钱的凭证把整批标成已全额核验。申请人批准自己的更正。为了让剩余变成 0 而修改原始应付的 `amount_cents`。把 `partially_confirmed` 或 `externally_paid` 说成平台已经向专家转账。创建批次的管理员自己完成剩余金额核验。

## 重评条件

接入真实出款供应商，并能拿到不可逆的付款回执之后，再映射供应商的部分成功、失败和冲正。映射之前，账本状态保持“核验记录”，`productionReady` 保持 false。缺供应商凭据的阻塞记在 `BLOCKERS.md`，不在本 ADR 里假借演示凭证充出款。

## 证据状态

已测：`tests/test_v2.py` 的 `test_partial_payment_is_not_fully_confirmed` 与 `test_adjustment_requires_second_person_and_keeps_base_entry`。`/api/health` 的 `productionReady` 为 false。真实出款未接。浏览器未复测。
