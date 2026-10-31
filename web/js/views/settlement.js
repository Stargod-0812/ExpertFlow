// 结算账本：应付明细与付款批次（财务/管理员视角），专家看到「我的报酬」。
// 关键业务规则（平台不碰钱）：
// - 验收通过即记账，每条作业只记一次（ledger 表 UNIQUE(assignment_id) 兜底）；
// - 支付状态与任务质量状态独立：报酬一旦被改判/撤销等，不回写任务结论；
// - 双人核验：批次创建与「外部付款凭证核验」必须是不同账号（服务端校验），
//   前端在弹窗里明示，避免同一人自审自核；
// - 系统全程不转账，只登记外部凭证编号。

import { esc, money, date, short } from "../core/dom.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import {
  pill,
  btn,
  linkbtn,
  empty,
  field,
  metric,
  pageHead,
  toast,
  formData,
  modal,
  closeModal,
  formFooter,
} from "../core/ui.js";
import { render } from "../app.js";

export async function settlementView() {
  const d = await api("/ledger");
  // 缓存给 confirmBatch 按批次 ID 找回金额。
  state.ledger = d;
  const manage = state.user.role !== "expert";
  return (
    pageHead(
      "SETTLEMENT",
      manage ? "结算账本" : "我的报酬",
      "验收通过即计入应付。每条作业只记账一次，支付状态与任务质量状态独立。",
      manage
        ? linkbtn("导出账本 CSV", "/api/payouts/export", "", "download")
        : "",
    ) +
    `<div class="notice">${esc(d.notice)} 批次创建与凭证核验须由不同账号完成。</div><div class="metrics" style="grid-template-columns:repeat(3,1fr)">${metric("待结算", money(d.totals.payable), "已验收，尚未创建付款批次", "wallet")}${metric("批次中", money(d.totals.batched), "等待外部支付与凭证核验", "clock")}${metric("已登记外部付款", money(d.totals.externally_paid), "仅记录已核验凭证，不代表平台转账", "check")}</div><div class="panel"><div class="panel-head"><h2>应付明细</h2>${manage ? btn("选中记录生成批次", "create-batch", "", "primary small", "plus") : ""}</div>${
      d.entries.length
        ? `<div class="table-wrap"><table><thead><tr>${manage ? '<th><input type="checkbox" id="select-ledger-all" aria-label="选择全部待结算记录"></th>' : ""}<th>专家 / 项目</th><th>作业编号</th><th>金额</th><th>状态</th><th>记账时间</th></tr></thead><tbody>${d.entries
            .map(
              (e) =>
                `<tr>${manage ? `<td>${e.status === "payable" ? `<input type="checkbox" name="ledger-item" value="${e.id}" aria-label="选择 ${esc(e.expert_name)} 的报酬">` : ""}</td>` : ""}<td class="wrap"><strong>${esc(e.expert_name)}</strong><span class="sub">${esc(e.project_name)}</span></td><td class="mono tiny">${esc(short(e.assignment_id))}</td><td><strong>${money(e.amount_cents)}</strong></td><td>${pill(e.status)}</td><td>${date(e.created_at)}</td></tr>`,
            )
            .join("")}</tbody></table></div>`
        : empty("暂无已验收报酬", "作业通过审核后自动生成不可重复的应付记录。")
    }</div>${
      manage
        ? `<div class="panel"><div class="panel-head"><h2>结算批次</h2><span class="muted tiny">先在外部付款，再由另一人核验凭证</span></div>${
            d.batches.length
              ? `<div class="table-wrap"><table><thead><tr><th>批次 / 创建人</th><th>金额</th><th>状态</th><th>外部凭证</th><th>操作</th></tr></thead><tbody>${d.batches
                  .map(
                    (b) =>
                      `<tr><td class="mono tiny">${esc(short(b.id))}<span class="sub">${esc(b.created_by)}</span></td><td>${money(b.total_cents)}</td><td>${pill(b.status)}</td><td class="wrap">${esc(b.external_ref || "—")}</td><td>${b.status === "prepared" ? `<div class="actions">${btn("核验凭证", "confirm-batch", b.id, "text small")}${btn("撤销", "cancel-batch", b.id, "text small")}</div>` : "—"}</td></tr>`,
                  )
                  .join("")}</tbody></table></div>`
              : empty("还没有结算批次")
          }</div>`
        : ""
    }`
  );
}

// 凭证核验表单要求逐字输入确认语，防止误点；核验人不能与创建人相同（服务端校验）。
export function confirmBatch(id) {
  const b = state.ledger.batches.find((x) => x.id === id);
  modal(
    "登记外部付款凭证",
    short(id) + " · " + money(b.total_cents),
    `<div class="notice">此操作不会转账。仅在你已经核查外部付款凭证与批次金额后确认；创建此批次的账号不能自行核验。</div>${field("external_ref", "外部付款凭证编号", "", "text", { required: true })}${field("confirmation", "输入「已核验外部付款凭证」", "", "text", { required: true })}${formFooter("确认已核验凭证")}`,
    async (form) => {
      await api("/payouts/" + id + "/confirm", "POST", formData(form));
      closeModal();
      toast("外部付款凭证已登记；未执行转账。");
      render();
    },
  );
}
