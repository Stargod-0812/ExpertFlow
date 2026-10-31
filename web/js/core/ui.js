// 界面组件与弹窗基建：按钮、徽章、表单字段、指标卡、页头、提示条、模态框。
// 关键规则：
// - 所有按钮通过 data-action + data-id 发声，真正的处理在 app.js 的事件代理里，
//   组件本身不绑定事件——这样 innerHTML 重绘后事件依然有效；
// - 全站只有一个 <dialog id="modal"> 实例（见 index.html），modal() 负责填充并
//   showModal()，closeModal() 关闭；表单型弹窗的提交回调经 getModalSubmit() 取出；
// - toast 也是单实例，错误提示停留更久（6s），普通提示 3.5s。

import { $, esc, icon } from "./dom.js";
import { statusNames } from "./dicts.js";

// 状态 → 颜色：绿=终态向好，琥珀=待处理，红=退回/失败，蓝=资金流转中。
// 未识别的状态不给颜色，但文案仍会经 statusNames 翻译。
export function pill(status, label) {
  const cls = [
    "active",
    "approved",
    "accepted",
    "completed",
    "delivered",
    "resolved",
    "overturned",
  ].includes(status)
    ? "green"
    : [
          "pending",
          "submitted",
          "rework",
          "adjudication",
          "prepared",
          "payable",
          "open",
        ].includes(status)
      ? "amber"
      : ["rejected", "suspended", "failed"].includes(status)
        ? "red"
        : ["batched", "externally_paid"].includes(status)
          ? "blue"
          : "";
  return `<span class="pill dot ${cls}">${esc(label || statusNames[status] || status)}</span>`;
}

export const btn = (label, action, id = "", cls = "", ico = "") =>
  `<button type="button" class="btn ${cls}" data-action="${esc(action)}" data-id="${esc(id)}">${ico ? icon(ico) : ""}${esc(label)}</button>`;

// 页面内跳转用真实 <a href="#...">，交给 hashchange 路由；不挂 data-action。
export const linkbtn = (label, href, cls = "", ico = "") =>
  `<a class="btn ${cls}" href="${esc(href)}">${ico ? icon(ico) : ""}${esc(label)}</a>`;

export const empty = (title, description = "暂无记录。") =>
  `<div class="empty">${icon("folder")}<h3>${esc(title)}</h3><p>${esc(description)}</p></div>`;

// 表单字段统一 id="f-<name>"，change 事件代理靠这个约定联动（如 f-labels）。
export const field = (name, label, value = "", type = "text", opts = {}) =>
  `<div class="field ${opts.full ? "full" : ""}"><label for="f-${esc(name)}">${esc(label)}</label>${
    type === "textarea"
      ? `<textarea id="f-${esc(name)}" name="${esc(name)}" rows="${opts.rows || 4}" ${opts.required ? "required" : ""} class="${opts.code ? "code" : ""}" placeholder="${esc(opts.placeholder || "")}">${esc(value)}</textarea>`
      : `<input id="f-${esc(name)}" name="${esc(name)}" value="${esc(value)}" type="${type}" ${opts.required ? "required" : ""} ${opts.min != null ? `min="${opts.min}"` : ""} ${opts.max != null ? `max="${opts.max}"` : ""} ${opts.step ? `step="${opts.step}"` : ""} placeholder="${esc(opts.placeholder || "")}">`
  }${opts.help ? `<small>${esc(opts.help)}</small>` : ""}</div>`;

export const select = (name, label, items, value = "") =>
  `<div class="field"><label for="f-${esc(name)}">${esc(label)}</label><select id="f-${esc(name)}" name="${esc(name)}">${Object.entries(
    items,
  )
    .map(
      ([k, v]) =>
        `<option value="${esc(k)}" ${k === String(value) ? "selected" : ""}>${esc(v)}</option>`,
    )
    .join("")}</select></div>`;

export const metric = (label, value, note, ico = "chart") =>
  `<div class="metric"><div class="metric-label">${esc(label)}${icon(ico)}</div><div class="metric-value">${esc(value)}</div><div class="metric-note">${esc(note)}</div></div>`;

export const pageHead = (eyebrow, title, sub, actions = "") =>
  `<div class="page-head"><div><div class="eyebrow">${esc(eyebrow)}</div><h1>${esc(title)}</h1><p>${esc(sub)}</p></div><div class="actions">${actions}</div></div>`;

let toastTimer;
export function toast(message, error = false) {
  const t = $("#toast");
  t.textContent = message;
  t.className = "show" + (error ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), error ? 6000 : 3500);
}

// 总览页七天提交/验收柱状图，纯 div 实现，无图表库（CSP 与零依赖约束）。
export function chart(daily) {
  const max = Math.max(1, ...daily.map((x) => x.submitted));
  return `<div class="bar-chart" role="img" aria-label="过去七天提交与当前通过审核的修订数">${daily
    .map(
      (d) =>
        `<div class="bar-group"><div class="bar" style="height:${(d.submitted / max) * 100}%" title="${d.day} 提交 ${d.submitted}"></div><div class="bar dark" style="height:${(d.accepted / max) * 100}%" title="${d.day} 通过 ${d.accepted}"></div><div class="bar-label">${esc(d.day)}</div></div>`,
    )
    .join("")}</div>`;
}

export function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

// 当前弹窗的提交回调；dialog-form 的 submit 由 app.js 统一代理到这里。
let modalSubmit = null;
export function getModalSubmit() {
  return modalSubmit;
}

export function modal(title, subtitle, body, onSubmit = null, wide = false) {
  const d = $("#modal");
  d.className = wide ? "wide" : "";
  modalSubmit = onSubmit;
  // 有提交回调时包一层 <form id="dialog-form">，提交与校验走原生表单语义。
  $("#modal-content").innerHTML =
    `<div class="modal-head"><div><h2>${esc(title)}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ""}</div><button type="button" class="icon-btn" data-action="close-modal" aria-label="关闭">${icon("close")}</button></div><div class="modal-body">${onSubmit ? `<form id="dialog-form">${body}<p class="form-error" id="dialog-error"></p></form>` : body}</div>`;
  if (!d.open) d.showModal();
}

export function closeModal() {
  $("#modal").close();
  modalSubmit = null;
}

export function formFooter(label = "确认保存") {
  return `<div class="form-actions">${btn("取消", "close-modal")}<button class="btn primary" type="submit">${esc(label)}</button></div>`;
}
