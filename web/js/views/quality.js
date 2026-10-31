// 质量中心：验收队列、分歧仲裁、申诉复核（审核员与管理员视角）。
// 关键业务规则：
// - 自动规则（flags）只做风险分流，验收/退回永远由人决定；
// - 验收通过即生成一笔不可重复的应付报酬（服务端 ledger 唯一约束兜底），
//   所以审核弹窗明确提示「生成一笔应付报酬」；
// - 申诉必须由不同于原审核人的人员复核（服务端校验），申诉期间阻断新修订；
// - 仲裁只在多名专家结论冲突时发生，选定最终版本但不撤销少数派的报酬。

import { esc, icon, money, date } from "../core/dom.js";
import { flags } from "../core/dicts.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import {
  pill,
  btn,
  empty,
  field,
  select,
  metric,
  pageHead,
  toast,
  formData,
  modal,
  closeModal,
  formFooter,
} from "../core/ui.js";
import { payloadView } from "./work.js";
import { render } from "../app.js";

export async function qualityView() {
  const d = await api("/reviews");
  // 缓存给 reviewModal / resolveAppeal 按 ID 找回完整记录。
  state.quality = d;
  return (
    pageHead(
      "QUALITY CONTROL",
      "质量中心",
      "自动规则只定位风险。验收、返工、分歧仲裁与申诉都由独立人员作出决定。",
      btn("刷新队列", "refresh", "", "", "refresh"),
    ) +
    `<div class="metrics" style="grid-template-columns:repeat(3,1fr)">${metric("待验收作业", d.submissions.length, "逐项核对规则与证据", "shield")}${metric("待仲裁任务", d.adjudications.length, "独立结论冲突时暂停最终数据导出", "people")}${metric("待处理申诉", d.appeals.length, "必须由不同于原审核人的人员处理", "message")}</div>${d.appeals.length ? `<div class="panel"><div class="panel-head"><h2>申诉队列</h2></div><div class="panel-body">${d.appeals.map((a) => `<div class="qa-item"><span class="qa-icon">${icon("message")}</span><div><h3>${esc(a.expert_name)} · ${esc(a.label)}</h3><p>${esc(a.reason)}</p></div>${btn("复核", "resolve-appeal", a.id, "soft small")}</div>`).join("")}</div></div>` : ""}${d.adjudications.length ? `<div class="panel"><div class="panel-head"><h2>需要仲裁的分歧</h2><span class="pill amber">${d.adjudications.length}</span></div><div class="panel-body">${d.adjudications.map((t) => `<div class="qa-item"><div class="qa-icon">${icon("people")}</div><div><h3>${esc(t.external_id)} · ${esc(t.project_name)}</h3><p>${esc(t.preview)}</p></div>${btn("查看并仲裁", "adjudicate", t.id, "soft small")}</div>`).join("")}</div></div>` : ""}<h2 style="margin-bottom:17px">等待质量验收</h2>${
      d.submissions.length
        ? d.submissions
            .map(
              (s) =>
                `<div class="review-card"><header><span class="avatar">${esc(s.expert_name[0])}</span><div><h3>${esc(s.expert_name)} <span class="pill">修订 ${s.revision}</span></h3><span class="muted tiny">${esc(s.project_name)} · ${esc(s.external_id)}</span></div><div class="spacer"></div><span class="pill blue">判断：${esc(s.label)}</span></header><p>${esc(s.payload.prompt)}</p><div class="review-flags">${s.flags.length ? s.flags.map((f) => `<span class="pill amber">${esc(flags[f] || f)}</span>`).join("") : '<span class="pill green">规则未发现风险 · 仍需人工验收</span>'}</div><div class="note-block">${esc(s.rationale)}</div><div class="actions"><span class="muted tiny">${date(s.created_at)} · 验收报酬 ${money(s.reward_cents)}</span><span class="spacer"></span>${btn("检查并审核", "review", s.id, "primary small", "shield")}</div></div>`,
            )
            .join("")
        : empty("当前审核队列已清空", "新作业提交后会出现在这里。")
    }`
  );
}

// 审核弹窗需要完整题干（含 Gold 答案），列表数据不够，单独拉任务详情。
export async function reviewModal(id) {
  const s = state.quality.submissions.find((x) => x.id === id);
  const t = await api("/tasks/" + s.task_id);
  modal(
    "作业质量验收",
    s.expert_name + " · " + s.external_id,
    `<div class="review-columns"><div>${payloadView(t)}</div><div>${s.gold_label ? `<div class="notice">Gold 标准答案：${esc(s.gold_label)}</div>` : ""}<div class="review-flags">${s.flags.map((f) => `<span class="pill amber">${esc(flags[f] || f)}</span>`).join("")}</div><h3>专家结论：${esc(s.label)}</h3><div class="note-block">${esc(s.rationale)}</div>${s.answer ? `<div class="note-block">${esc(s.answer)}</div>` : ""}<dl class="detail-list">${Object.entries(
      s.rubric,
    )
      .map(
        ([k, v]) =>
          `<dt>${esc(k)}</dt><dd>${v} · ${v ? "满足" : "不满足"}</dd>`,
      )
      .join(
        "",
      )}</dl>${select("decision", "审核决定", { accepted: "通过验收 · 生成一笔应付报酬", rejected: "退回修订 · 保留具体依据" }, "accepted")}${field("note", "审核依据", "", "textarea", { required: true, placeholder: "写明核查的具体证据与需要改进之处。" })}</div></div>${formFooter("确认审核")}`,
    async (form) => {
      await api("/submissions/" + id + "/review", "POST", formData(form));
      closeModal();
      toast("审核已保存，账本与任务状态已同步更新。");
      render();
    },
    true,
  );
}

// 仲裁只在接受的提交中选最终版本；多数意见只是参考，仲裁依据必填。
export async function adjudicationModal(id) {
  const t = await api("/tasks/" + id);
  const accepted = t.submissions.filter((s) => s.status === "accepted");
  modal(
    "分歧仲裁",
    t.external_id + " · 选择最终交付版本，保留所有专家原始意见。",
    `<div class="notice">多数意见仅作参考。请依据任务证据和评价规则选择最终提交版本；已验收专家的劳动报酬不会因少数意见而被自动撤销。</div><div class="note-block">${esc(t.payload.prompt)}</div>${accepted.map((s) => `<label class="radio-row review-card"><input type="radio" name="submission_id" value="${s.id}" required><span><strong>${esc(s.expert_name)} · ${esc(s.label)}</strong><br>${esc(s.rationale)}${s.answer ? `<br>${esc(s.answer)}` : ""}</span></label>`).join("")}${field("note", "仲裁依据", "", "textarea", { required: true, placeholder: "至少 10 字，说明证据、规则与选择这一版本的原因。" })}${formFooter("保存最终结论")}`,
    async (form) => {
      await api("/tasks/" + id + "/adjudicate", "POST", formData(form));
      closeModal();
      toast("仲裁已完成，任务可进入最终数据导出。");
      render();
    },
    true,
  );
}

// 专家侧入口：对最近一次被退回的提交提申诉（按钮在 work.js 的 historyView）。
export function appealModal(id) {
  modal(
    "对审核结果提出申诉",
    "申诉期间不能同时提交新修订；由另一位审核人员处理。",
    field("reason", "申诉理由与依据", "", "textarea", {
      required: true,
      rows: 6,
    }) + formFooter("提交申诉"),
    async (form) => {
      await api("/submissions/" + id + "/appeal", "POST", formData(form));
      closeModal();
      toast("申诉已提交。");
      render();
    },
  );
}

// 复核人必须不同于原审核人（服务端校验）；改判通过同样生成应付记录。
export function resolveAppeal(id) {
  const a = state.quality.appeals.find((x) => x.id === id);
  modal(
    "申诉复核",
    a.expert_name + " · 独立复核",
    `<h3>原提交</h3><div class="note-block">${esc(a.rationale)}</div><h3>申诉理由</h3><div class="note-block">${esc(a.reason)}</div>${select("decision", "复核结论", { overturned: "改判通过 · 生成应付记录", upheld: "维持退回 · 允许专家继续修订" }, "upheld")}${field("note", "复核依据", "", "textarea", { required: true })}${formFooter("确认复核")}`,
    async (form) => {
      await api("/appeals/" + id + "/resolve", "POST", formData(form));
      closeModal();
      toast("申诉结论已保存。");
      render();
    },
  );
}
