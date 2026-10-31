// 专家网络与能力认证：成员列表、入驻申请审核、邀请账号、领域测验。
// 关键业务规则（也是全站权限模型的基础）：
// - 「入驻审核」与「领域认证」是两道独立检查：运营审核资质，测验验证领域能力，
//   两者都通过才能接单；测验通过不会自动通过入驻；
// - 专家可见的质量指标按「最新作业修订」口径，返工 history 不重复计数；
// - 停用账号会撤销会话并释放其名下未提交的任务（服务端保证），所以要求填原因；
// - 内置测验只用于验证产品流程，提示文案明确说明不代表真实职业认证。

import { esc, icon, pct, date } from "../core/dom.js";
import { roles } from "../core/dicts.js";
import { state, refreshMe } from "../core/state.js";
import { api } from "../core/api.js";
import {
  pill,
  btn,
  empty,
  field,
  select,
  pageHead,
  toast,
  formData,
  modal,
  closeModal,
  formFooter,
} from "../core/ui.js";
import { render } from "../app.js";

export async function expertsView() {
  const d = await api("/experts");
  // 缓存给档案弹窗、停用弹窗与搜索过滤复用。
  state.experts = d;
  const admin = state.user.role === "admin";
  const applications = d.applications.filter((a) => a.status === "pending");
  return (
    pageHead(
      "EXPERT NETWORK",
      "专家网络",
      "把入驻审核、领域认证与真实作业表现分开记录，匹配时同时考虑质量和负载。",
      admin ? btn("邀请账号", "invite", "", "primary", "plus") : "",
    ) +
    `${applications.length ? `<div class="panel"><div class="panel-head"><h2>待审核申请</h2><span class="pill amber">${applications.length} 份</span></div><div class="panel-body">${applications.map((a) => `<div class="qa-item"><span class="avatar">${esc(a.name[0])}</span><div><h3>${esc(a.name)} <span class="muted tiny">${esc(a.email)}</span></h3><p>${esc(a.statement)}</p></div>${admin ? btn("审核申请", "application", a.id, "soft small") : ""}</div>`).join("")}</div></div>` : ""}<div class="toolbar"><input id="expert-search" class="search" type="search" placeholder="搜索姓名、邮箱或领域" aria-label="搜索专家"><span class="filter-count">${d.users.filter((u) => u.role === "expert").length} 位专家 · ${d.users.length} 个账号</span></div><div class="panel"><div id="expert-table">${expertTable(d.users)}</div></div><div class="notice info">入驻通过与能力认证是两道独立检查。内置测验用于验收产品流程；用于真实项目时，需要替换成私有题库并核验专业资质。</div>`
  );
}

export function expertTable(users) {
  return `<div class="table-wrap"><table><thead><tr><th>成员</th><th>角色 / 状态</th><th>认证领域</th><th>已验收 / 已提交</th><th>作业通过率</th><th></th></tr></thead><tbody>${users
    .map(
      (u) =>
        `<tr><td><div class="avatar-row"><span class="avatar">${esc(u.name[0])}</span><div><strong>${esc(u.name)}</strong><span class="sub">${esc(u.email)}</span></div></div></td><td>${esc(roles[u.role])}<span class="sub">${pill(u.status)}</span></td><td>${u.certified.map((d) => `<span class="pill green">${esc(state.boot.domains[d] || d)}</span>`).join(" ") || '<span class="muted">尚未认证</span>'}</td><td>${u.metrics.accepted} / ${u.metrics.total}</td><td>${pct(u.metrics.acceptance_rate)}<span class="sub">最新作业修订口径</span></td><td>${btn("档案", "profile", u.id, "text small")}</td></tr>`,
    )
    .join("")}</tbody></table></div>`;
}

// 档案弹窗里的「匹配质量先验」是贝叶斯平滑值：(通过 + 2) / (通过 + 退回 + 4)，
// 样本少时向中性的 0.5 收缩，避免新专家因一两次退回被彻底压底。
export function showProfile(id) {
  const u = state.experts.users.find((x) => x.id === id);
  modal(
    u.name,
    "专家能力与运营状态",
    `<div class="profile-summary"><span class="avatar">${esc(u.name[0])}</span><div><h3>${esc(u.email)}</h3><p class="muted">${roles[u.role]} · ${date(u.created_at)}</p></div>${pill(u.status)}</div><div class="note-block">${esc(u.bio || "暂无个人说明")}</div><dl class="detail-list"><dt>申请领域</dt><dd>${u.domains.map((d) => esc(state.boot.domains[d])).join(" / ") || "—"}</dd><dt>已认证领域</dt><dd>${u.certified.map((d) => esc(state.boot.domains[d])).join(" / ") || "—"}</dd><dt>验收记录</dt><dd>${u.metrics.accepted} 通过 / ${u.metrics.rejected} 退回</dd><dt>当前负载</dt><dd>${u.metrics.open_assignments} 个待提交任务</dd><dt>匹配质量先验</dt><dd>${pct(u.metrics.smoothed_quality)} · (通过 + 2) / (通过 + 退回 + 4)</dd></dl>${state.user.role === "admin" && u.role !== "admin" && ["approved", "suspended"].includes(u.status) ? `<div class="form-actions">${btn(u.status === "suspended" ? "恢复账号" : "停用账号", "user-status", u.id, u.status === "suspended" ? "soft" : "danger")}</div>` : ""}`,
  );
}

// 邀请只创建账号；专家被邀请后仍须自己通过对应领域测验才能接单。
export function invite() {
  modal(
    "邀请工作区成员",
    "创建审核、结算或专家账号。专家账号仍需通过对应领域测验。",
    `<div class="form-grid">${field("name", "姓名", "", "text", { required: true })}${select("role", "角色", { expert: "作业专家", reviewer: "质量审核", finance: "结算负责人" }, "expert")}${field("email", "邮箱", "", "email", { required: true, full: true })}${field("password", "初始密码（至少 10 位）", "", "password", { required: true, full: true })}</div>${formFooter("创建账号")}`,
    async (form) => {
      await api("/users", "POST", formData(form));
      closeModal();
      toast("账号已创建，请通过安全渠道告知初始密码。");
      render();
    },
  );
}

export function applicationModal(id) {
  const a = state.experts.applications.find((x) => x.id === id);
  modal(
    "审核专家申请",
    a.name + " · " + a.email,
    `<div class="note-block">${esc(a.statement)}</div>${select("decision", "审核决定", { approved: "通过入驻（领域测验仍需独立通过）", rejected: "不通过本次申请" }, "approved")}${field("note", "审核说明", "", "textarea", { required: true, placeholder: "说明资质核验结论与允许参与的任务范围。" })}${formFooter("保存审核结论")}`,
    async (form) => {
      await api("/applications/" + id + "/review", "POST", formData(form));
      closeModal();
      toast("入驻审核已保存。");
      render();
    },
  );
}

// —— 能力认证（专家本人视角）——

export async function qualificationView() {
  const d = await api("/qualification");
  // 缓存题库，examModal 打开时不再请求。
  state.exams = d;
  return (
    pageHead(
      "QUALIFICATION",
      "能力认证",
      "通过领域测验，建立接单资格；入驻审核通过后即可领取匹配任务。",
    ) +
    `<div class="notice">${esc(d.notice)}</div><div class="status-line">当前入驻状态 ${pill(state.user.status)} <span class="muted tiny">测验通过不会自动通过入驻审核。</span></div><div class="grid-cards margin-top">${Object.entries(
      state.boot.domains,
    )
      .map(
        ([k, v]) =>
          `<div class="card"><span class="project-icon">${icon(k === "coding" ? "file" : k === "math" ? "chart" : "message")}</span><h3>${esc(v)}</h3><p>3 道基础题 · 正确率 ≥ 2/3 通过<br>每个领域 24 小时内最多尝试 3 次</p><div class="card-footer">${state.user.certified.includes(k) ? pill("approved", "已通过") : pill("pending", "未认证")}${btn(state.user.certified.includes(k) ? "查看题目" : "开始测验", "exam", k, "small")}</div></div>`,
      )
      .join(
        "",
      )}</div><div class="panel margin-top"><div class="panel-head"><h2>测验记录</h2></div>${d.attempts.length ? `<div class="table-wrap"><table><thead><tr><th>领域</th><th>正确率</th><th>结果</th><th>提交时间</th></tr></thead><tbody>${d.attempts.map((a) => `<tr><td>${esc(state.boot.domains[a.domain])}</td><td>${pct(a.score)}</td><td>${pill(a.passed ? "approved" : "rejected", a.passed ? "通过" : "未通过")}</td><td>${date(a.created_at)}</td></tr>`).join("")}</tbody></table></div>` : empty("还没有测验记录", "选择一个领域开始。")}</div>`
  );
}

// 评分在服务端进行，题目答案不回传前端；提交后刷新会话以更新 certified 列表。
export function examModal(domain) {
  const qs = state.exams.exams[domain];
  modal(
    state.boot.domains[domain] + " · 基础测验",
    "此内置题库用于流程演示，服务端评分不会向作业接口泄漏答案。",
    qs
      .map(
        (q, i) =>
          `<div class="skill-quiz"><h3>${i + 1}. ${esc(q.question)}</h3>${q.options.map((o, j) => `<label class="radio-row"><input type="radio" name="${q.id}" value="${j}" required> ${esc(o)}</label>`).join("")}</div>`,
      )
      .join("") + formFooter("提交测验"),
    async (form) => {
      const raw = formData(form),
        answers = Object.fromEntries(
          Object.entries(raw).map(([k, v]) => [k, Number(v)]),
        );
      const r = await api("/qualification", "POST", { domain, answers });
      await refreshMe();
      closeModal();
      toast(
        r.passed
          ? "测验通过，已更新领域认证。"
          : "本次未通过，正确率 " + pct(r.score),
      );
      render();
    },
  );
}
