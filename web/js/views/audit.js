// 审计记录（仅管理员可见）：关键写操作的链式摘要日志，最近 500 条。
// 每条记录的前后摘要相连（类似区块链），可检测意外或局部篡改；
// 但页面明示其边界：数据库管理员仍能重算整条链，它不能替代外部
// 不可变审计存储。「校验摘要链」按钮调用服务端只读校验并弹窗展示结果。

import { esc, date, short } from "../core/dom.js";
import { api } from "../core/api.js";
import { btn, pageHead } from "../core/ui.js";

export async function auditView() {
  const rows = await api("/audit");
  return (
    pageHead(
      "AUDIT TRAIL",
      "审计记录",
      "关键写操作记录操作者、时间、对象与前后相连的摘要。最近 500 条在此显示。",
      btn("校验摘要链", "verify-audit", "", "", "shield"),
    ) +
    `<div class="notice info">摘要链可检测意外或局部修改。数据库管理员仍能重算整条链；此机制不能替代外部不可变审计存储。</div><div class="panel"><div class="table-wrap"><table><thead><tr><th>时间</th><th>操作者</th><th>事件</th><th>对象</th><th>详情</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${date(r.created_at)}</td><td>${esc(r.actor_name || r.actor_id)}</td><td class="mono tiny">${esc(r.action)}</td><td class="mono tiny">${esc(short(r.entity_id))}</td><td class="wrap tiny">${esc(JSON.stringify(r.details))}</td></tr>`).join("")}</tbody></table></div></div>`
  );
}
