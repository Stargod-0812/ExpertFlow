// 作业台（专家）与任务详情（运营/审核）：同一个任务的两种视角。
// - workView：专家作答界面。草稿每停止输入 1 秒自动保存（防抖在
//   scheduleDraftSave），路由切换/退出前也会兜底保存；租约倒计时由
//   app.js 的秒级定时器驱动，到期后任务会被服务端惰性回收；
// - taskView：运营/审核查看任务全貌，含 Gold 答案与各专家提交历史；
// - payloadView / historyView 两个视角共用：题干渲染与修订历史渲染。
// 独立性原则：专家在作答时看不到其他专家的结论（服务端也不下发）。

import { $, esc, icon, money, date, short } from "../core/dom.js";
import { statusNames } from "../core/dicts.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import { pill, btn, linkbtn, empty, field, pageHead, formData } from "../core/ui.js";

// 草稿防抖定时器。app.js 的 input 代理调 scheduleDraftSave，提交前调
// cancelDraftSave，避免「自动保存」与「提交」并发写同一份草稿。
let draftTimer;
export function scheduleDraftSave() {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => saveDraft().catch(() => {}), 1000);
}
export function cancelDraftSave() {
  clearTimeout(draftTimer);
}

export async function workView(id) {
  const t = await api("/tasks/" + id);
  state.work = t;
  const a = t.assignment,
    editable = ["claimed", "rework"].includes(a.state),
    draft = a.draft || {},
    last = t.submissions?.[0],
    // 回填优先级：已保存草稿 > 退回时取最近一次提交 > 空白。
    // 退回修订的场景下，专家应在上次结论基础上修改，而不是从零开始。
    defaults = Object.keys(draft).length
      ? draft
      : last && a.state === "rework"
        ? last
        : {};
  state.dirty = false;
  state.lastSaved = JSON.stringify({});
  return (
    pageHead(
      "EXPERT WORKBENCH",
      t.project_name,
      `${t.external_id} · 规则 v${t.version} · ${state.boot.task_types[t.task_type]}`,
      linkbtn("返回我的作业", "#assignments", "", "arrow"),
    ) +
    `<div class="toolbar">${pill(a.state)}<span class="pill">${money(a.reward_cents)} / 验收通过</span>${a.state === "claimed" ? `<span class="pill amber" id="lease-countdown" data-expires="${a.expires_at}">租约至 ${date(a.expires_at)}</span>` : ""}<span class="muted tiny">独立作业：其他专家的结论对你不可见。</span></div><div class="work-layout"><section>${payloadView(t)}<div class="panel"><div class="panel-head"><h2>作业指引 · v${t.version}</h2></div><div class="panel-body"><div class="prose">${esc(t.config.instructions)}</div></div></div>${t.submissions.length ? `<h2 style="margin-bottom:15px">提交与审核历史</h2>${historyView(t.submissions, true)}` : ""}</section><aside class="work-side"><div class="panel"><div class="panel-head"><h2>${editable ? "提交专业判断" : "作业状态"}</h2>${icon("shield")}</div><div class="panel-body">${
      editable
        ? `<form id="work-form"><div class="field"><label>最终结论</label><div class="label-options">${t.config.labels
            .map(
              (label, i) =>
                `<label class="label-option"><input type="radio" name="label" value="${esc(label)}" ${defaults.label === label ? "checked" : ""} required>${esc(label)}${i < 4 ? `<span class="kbd">${i + 1}</span>` : ""}</label>`,
            )
            .join("")}</div></div><h3 style="font-size:12px">逐项评价 · 0 / 1</h3>${t.config.criteria
            .map(
              (c, i) =>
                `<div class="rubric-row"><span>${esc(c)}</span><div class="rubric-options">${[1, 0]
                  .map(
                    (v) =>
                      `<label><input name="rubric_${i}" type="radio" value="${v}" ${defaults.rubric?.[c] === v ? "checked" : ""} required>${v} ${v ? "满足" : "不满足"}</label>`,
                  )
                  .join("")}</div></div>`,
            )
            .join("")}${t.task_type === "text" ? field("answer", "专家撰写答案", defaults.answer || "", "textarea", { required: true, rows: 8 }) : ""}<div class="margin-top">${field("rationale", "判断理由与具体证据", defaults.rationale || "", "textarea", { required: true, rows: 6, placeholder: "指出具体差异、证据与错误位置；避免只写“正确”或“更好”。", help: `建议至少 ${t.config.min_rationale} 字；规则检查只提示风险，最终由独立审核员验收。` })}</div><div class="work-save"><span class="saved" id="save-status">草稿自动保存</span>${btn("保存草稿", "save-draft", "", "text small")}</div><div class="form-actions">${a.state === "claimed" ? btn("释放任务", "release", a.id, "small") : ""}<button type="submit" class="btn primary">${icon("check")}提交审核</button></div><p class="form-error" id="work-error"></p></form>`
        : `<div class="notice info">${a.state === "accepted" ? "此作业已通过验收，报酬已进入应付账本。" : "你的作业已提交。审核结果会保留理由，并在需要时开放修订或申诉。"}</div>${linkbtn("查看我的报酬", "#settlement", "soft", "wallet")}`
    }</div></div></aside></div>`
  );
}

// 把作业表单读成提交结构；rubric 的 key 是维度名（与配置快照对齐）。
export function readWorkForm() {
  const f = $("#work-form");
  if (!f || !state.work) return null;
  const raw = formData(f);
  return {
    label: raw.label || "",
    rationale: raw.rationale || "",
    answer: raw.answer || "",
    rubric: Object.fromEntries(
      state.work.config.criteria
        .filter((c, i) => raw["rubric_" + i] !== undefined)
        .map((c) => [
          c,
          Number(raw["rubric_" + state.work.config.criteria.indexOf(c)]),
        ]),
    ),
  };
}

// 自动保存只写草稿，不产生提交记录；保存期间表单又变脏则不覆盖状态文案。
// saving 重入时等 100ms 重试，保证「离开页面前那次保存」最终能发出去。
export async function saveDraft() {
  clearTimeout(draftTimer);
  if (!state.dirty || !state.work || !$("#work-form")) return;
  if (state.saving) {
    await new Promise((r) => setTimeout(r, 100));
    return saveDraft();
  }
  const data = readWorkForm();
  state.saving = true;
  const id = state.work.assignment.id;
  try {
    await api("/assignments/" + id + "/draft", "POST", data);
    if (JSON.stringify(readWorkForm()) === JSON.stringify(data)) {
      state.dirty = false;
      if ($("#save-status"))
        $("#save-status").textContent =
          "已保存 · " +
          new Date().toLocaleTimeString("zh-CN", { hour12: false });
    }
  } catch (e) {
    if ($("#save-status"))
      $("#save-status").textContent = "保存失败，请手动重试";
    throw e;
  } finally {
    state.saving = false;
  }
}

// 题干渲染：prompt 必出，context 折叠，附件按 ID 提供新窗口查看。
export function payloadView(t) {
  const p = t.payload;
  return `<div class="panel"><div class="panel-head"><h2>任务说明</h2><span class="pill">${esc(t.external_id)}</span></div><div class="panel-body"><div class="prompt">${esc(p.prompt)}</div>${p.context ? `<details class="margin-top" open><summary>参考材料</summary><div class="note-block">${esc(p.context)}</div></details>` : ""}${(p.attachment_ids || []).map((id) => `<div class="attachment-slot" data-attachment-id="${esc(id)}"><a class="btn text small" href="/api/attachments/${esc(id)}" target="_blank" rel="noopener">查看附件 ${esc(short(id))}</a></div>`).join("")}</div></div>${
    p.response_a || p.response_b
      ? `<div class="answer-grid">${["a", "b"]
          .filter((k) => p["response_" + k])
          .map(
            (k) =>
              `<div class="answer-card"><h3><span class="answer-letter">${k.toUpperCase()}</span>候选回答 ${k.toUpperCase()}</h3><div class="prose">${esc(p["response_" + k])}</div></div>`,
          )
          .join("")}</div>`
      : ""
  }`;
}

// 修订历史：专家视角（expert=true）允许对最近一次退回提申诉；
// 管理员视角允许回收处于待修订状态的作业（释放名额但不删除记录）。
export function historyView(subs, expert = false) {
  return subs
    .map(
      (s) =>
        `<div class="review-card"><header>${pill(s.status)}<strong class="tiny">修订 ${s.revision} · ${esc(s.label)}</strong><span class="spacer"></span><span class="muted tiny">${date(s.created_at)}</span></header><p class="prose">${esc(s.rationale)}</p>${s.answer ? `<div class="note-block">${esc(s.answer)}</div>` : ""}${s.reviews.map((r) => `<div class="note-block"><b>${esc(r.reviewer_name)} · ${esc(statusNames[r.decision] || r.decision)}</b><br>${esc(r.note)}</div>`).join("")}${s.appeal ? `<div class="notice">申诉：${esc(statusNames[s.appeal.status] || s.appeal.status)} · ${esc(s.appeal.reason)}${s.appeal.resolution ? `<br>处理：${esc(s.appeal.resolution)}` : ""}</div>` : ""}${!expert && state.user.role === "admin" && s.assignment_state === "rework" && s === subs.find((x) => x.assignment_id === s.assignment_id) ? btn("回收待修订作业", "reclaim", s.assignment_id, "text small") : ""}${expert && s.status === "rejected" && !s.appeal && s === subs[0] ? btn("对本次退回提出申诉", "appeal", s.id, "text small") : ""}</div>`,
    )
    .join("");
}

// 运营/审核的任务详情：含 Gold 答案与最终结论，这两样对专家接口都不可见。
export async function taskView(id) {
  const t = await api("/tasks/" + id);
  state.task = t;
  return (
    pageHead(
      "TASK INSPECTION",
      t.external_id,
      t.project_name,
      linkbtn("返回项目", "#project/" + t.project_id, "", "arrow"),
    ) +
    `<div class="toolbar">${pill(t.status)}<span class="pill">规则 v${t.version}</span><span class="pill">${esc(t.split)} 切分</span>${t.gold_label ? `<span class="pill amber">Gold 标准答案：${esc(t.gold_label)}</span>` : ""}${t.status === "adjudication" ? btn("处理分歧", "adjudicate", id, "primary small") : ""}</div><div class="work-layout"><div>${payloadView(t)}</div><div><h2 style="margin-bottom:16px">专家作业与审核</h2>${t.submissions.length ? historyView(t.submissions) : empty("尚无提交")}${t.final_label ? `<div class="notice info">最终结论：${esc(t.final_label)}${t.adjudication_note ? `<br>仲裁依据：${esc(t.adjudication_note)}` : ""}</div>` : ""}</div></div>`
  );
}
