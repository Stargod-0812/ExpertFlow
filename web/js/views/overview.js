// 工作总览：登录后的落地页，按角色分两套内容。
// 专家看到自己的提交/验收/报酬与进行中作业；运营与审核看到全局指标、
// 趋势图与待办（待审核、待仲裁、入驻申请）。数据全部来自 /api/dashboard。
// 注意：总览里的作业表只筛「进行中」三种状态，已完成的不占用首屏。

import { esc, icon, money, pct, date } from "../core/dom.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import { statusNames } from "../core/dicts.js";
import {
  pill,
  btn,
  linkbtn,
  metric,
  pageHead,
  chart,
} from "../core/ui.js";
import { projectTable } from "./projects.js";
import { assignmentTable } from "./assignments.js";

// 审计动作 → 人话。只用于总览「最近活动」列表，未收录的 action 原样显示。
function actionLabel(action) {
  const map = {
    "submission.created": "提交了作业",
    "review.accepted": "通过了一份作业",
    "review.rejected": "退回了一份作业",
    "task.adjudicated": "完成了任务仲裁",
    "assignment.claimed": "领取了任务",
    "project.created": "创建了项目",
    "tasks.imported": "导入了一批任务",
    "payout.prepared": "生成了结算批次",
    "payout.external_acknowledgement": "登记了外部付款凭证",
    "expert.applied": "提交了入驻申请",
    "application.approved": "通过了专家入驻",
    "experiment.compared": "完成了模型对比",
    "feedback.created": "提交了产品反馈",
    "auth.demo_login": "切换了演示角色",
    "auth.login": "登录了工作区",
    "demo.synthetic_seed": "生成了合成演示数据",
  };
  return map[action] || action;
}

export async function overview() {
  const d = await api("/dashboard");
  if (d.expert) {
    const u = state.user;
    return (
      pageHead(
        "EXPERT WORKSPACE",
        "你的专业判断，从这里开始",
        "领取匹配领域的任务，独立提交证据，跟进审核与报酬。",
        linkbtn("浏览任务", "#market", "primary", "briefcase"),
      ) +
      `${u.status !== "approved" ? `<div class="notice">入驻状态：${esc(statusNames[u.status] || u.status)}。可先完成能力测验；通过入驻审核与领域认证后才能接单。</div>` : ""}<div class="metrics">${metric("累计提交", d.metrics.total, "仅统计各作业的最新修订", "file")}${metric("已验收", d.metrics.accepted, "审核通过后生成应付记录", "shield")}${metric("在手待提交", d.metrics.open_assignments, "最多同时持有 5 个任务", "clock")}${metric("待结算报酬", money(d.ledger.totals.payable), "不包含已进入付款批次的金额", "wallet")}</div><div class="hero"><div><h2>每条结论，都写清楚为什么。</h2><p>作业使用领取时冻结的规则与单价。无法判断时保留证据，交由独立审核员复核。</p></div><div class="actions">${linkbtn("能力认证", "#qualification", "", "shield")}</div></div><div class="panel"><div class="panel-head"><h2>我的进行中作业</h2>${linkbtn("全部作业", "#assignments", "text small")}</div>${assignmentTable(d.assignments.filter((t) => ["claimed", "rework", "submitted"].includes(t.assignment.state)))}</div>`
    );
  }
  return (
    pageHead(
      "OPERATIONS OVERVIEW",
      "工作总览",
      "把专家、任务与质量放在一起，持续交付可验收的数据。",
      state.user.role === "admin"
        ? btn("创建项目", "new-project", "", "primary", "plus")
        : btn("刷新数据", "refresh", "", "", "refresh"),
    ) +
    `<section class="hero"><div><div class="eyebrow" style="font-size:9px;margin-bottom:7px">HUMAN-IN-THE-LOOP</div><h2>让专业经验，进入模型改进的每一步。</h2><p>${d.pending_reviews} 份作业等待验收，${d.adjudications} 个任务需要仲裁。先解决质量分歧，再让数据进入下一轮评测。</p></div><div class="hero-motif">${"<i></i>".repeat(20)}</div></section><div class="metrics">${metric("任务总量", d.task_count, "覆盖偏好评测、分类、评分与撰写", "folder")}${metric("作业验收通过率", pct(d.acceptance_rate), "已通过修订 / 所有已审核修订", "shield")}${metric("活跃准入专家", d.approved_experts, `${d.applications_pending} 位专家等待入驻审核`, "people")}${metric("已确认应付", money(d.earned_cents), "由验收记录生成 · 无真实转账", "wallet")}</div><div class="two-col"><div class="panel panel-no-margin"><div class="panel-head"><div><h2>数据生产趋势</h2><p>过去 7 天 · 按提交日期统计修订</p></div><div class="legend"><span><i></i>提交</span><span><i class="dark"></i>已通过</span></div></div><div class="panel-body">${chart(d.daily)}</div></div><div class="panel panel-no-margin"><div class="panel-head"><div><h2>需要关注</h2><p>优先处理影响交付的事项</p></div><span class="pill amber">${d.pending_reviews + d.adjudications + d.applications_pending} 项</span></div><div class="panel-body"><div class="qa-item"><div class="qa-icon">${icon("shield")}</div><div><h3>${d.pending_reviews} 份作业待审核</h3><p>检查证据与 Rubric，决定验收或返工。</p></div>${["admin", "reviewer"].includes(state.user.role) ? linkbtn("处理", "#quality", "text small") : ""}</div><div class="qa-item"><div class="qa-icon">${icon("people")}</div><div><h3>${d.adjudications} 个任务存在分歧</h3><p>保留独立判断，交由审核员仲裁。</p></div>${["admin", "reviewer"].includes(state.user.role) ? linkbtn("查看", "#quality", "text small") : ""}</div><div class="qa-item"><div class="qa-icon">${icon("briefcase")}</div><div><h3>${d.applications_pending} 份入驻申请</h3><p>审核经验与资质，建立专家供给。</p></div>${state.user.role === "admin" ? linkbtn("审核", "#experts", "text small") : ""}</div></div></div></div><div class="panel"><div class="panel-head"><div><h2>项目运行情况</h2><p>${d.projects.length} 个项目 · 规则版本与任务进度可追溯</p></div>${linkbtn("全部项目", "#projects", "text small", "arrow")}</div>${projectTable(d.projects)}</div><div class="two-col"><div class="panel panel-no-margin"><div class="panel-head"><h2>交付漏斗</h2><span class="muted tiny">按独立任务计数</span></div><div class="panel-body"><div class="funnel">${Object.entries(
      {
        导入: d.funnel.imported,
        认领: d.funnel.claimed,
        提交: d.funnel.submitted,
        完成: d.funnel.completed,
      },
    )
      .map(
        ([k, v]) =>
          `<div class="funnel-step"><strong>${v}</strong><span>${k}</span></div>`,
      )
      .join(
        "",
      )}</div></div></div><div class="panel panel-no-margin"><div class="panel-head"><h2>最近活动</h2>${state.user.role === "admin" ? linkbtn("审计", "#audit", "text small") : ""}</div><div class="panel-body">${d.recent_activity
      .slice(0, 3)
      .map(
        (a) =>
          `<div class="activity"><span class="activity-dot"></span><div>${esc(a.actor_name || "系统")} ${esc(actionLabel(a.action))}<time>${date(a.created_at)}</time></div></div>`,
      )
      .join(
        "",
      )}</div></div></div><div class="footer-note">${state.boot.mode === "demo" ? "当前展示的是合成演示数据，指标仅用于验证产品流程。" : "指标来自当前本地工作区。"} 本地单实例版，不含公网生产验收。</div>`
  );
}
