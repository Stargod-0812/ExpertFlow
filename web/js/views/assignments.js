// 我的作业（专家视角）：名下全部作业关系的列表。
// assignmentTable 同时被总览页复用（专家总览展示「进行中作业」），因此保持
// 纯函数：只依赖入参，不读全局状态，方便任意页面嵌入。
// 关键业务点：报酬与规则在领取时已冻结到 assignment 上，表里的金额不会随
// 项目改价变化；租约截止时间只对 claimed（作业中）状态展示。

import { esc, money, date } from "../core/dom.js";
import { api } from "../core/api.js";
import { pill, linkbtn, empty, pageHead } from "../core/ui.js";

export function assignmentTable(ts) {
  return ts.length
    ? `<div class="table-wrap"><table><thead><tr><th>任务 / 项目</th><th>状态</th><th>报酬</th><th>租约截止</th><th></th></tr></thead><tbody>${ts
        .map(
          (t) =>
            `<tr><td class="wrap"><strong>${esc(t.external_id)}</strong><span class="sub">${esc(t.project_name)}</span></td><td>${pill(t.assignment.state)}</td><td>${money(t.assignment.reward_cents)}</td><td>${t.assignment.state === "claimed" ? date(t.assignment.expires_at) : "—"}</td><td>${linkbtn(["claimed", "rework"].includes(t.assignment.state) ? "继续作业" : "查看记录", "#work/" + t.id, "text small", "arrow")}</td></tr>`,
        )
        .join("")}</tbody></table></div>`
    : empty("暂无作业", "前往任务大厅领取一个匹配任务。");
}

export async function assignmentsView() {
  const ts = await api("/assignments");
  return (
    pageHead(
      "MY ASSIGNMENTS",
      "我的作业",
      "在这里继续草稿、提交修订，查看审核依据或提出申诉。",
      linkbtn("领取新任务", "#market", "primary", "plus"),
    ) + `<div class="panel">${assignmentTable(ts)}</div>`
  );
}
