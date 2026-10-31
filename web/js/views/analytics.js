// 数据与评测：生产指标、任务漏斗、风险信号分布、模型预测离线对比。
// 关键业务边界：
// - 对比实验只在「已验收的 eval 切分」上计算；训练切分与 Gold 题不进真值，
//   导入的预测漏答会直接拉低全量准确率——指标口径在页面底部公开；
// - 平台不调用、不训练任何模型，实验报告含真值快照哈希，便于事后核对
//   「当时评测用的是哪一版真值」；
// - 演示模式下所有指标均为合成数据（页面有明示）。

import { esc, icon, money, pct, date } from "../core/dom.js";
import { flags } from "../core/dicts.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import {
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
import { render } from "../app.js";

export async function analyticsView() {
  const [d, exps, ps] = await Promise.all([
    api("/analytics"),
    api("/experiments"),
    api("/projects"),
  ]);
  // projects 缓存给 experimentModal 的项目下拉框。
  state.analytics = d;
  state.experiments = exps;
  state.projects = ps;
  const max = Math.max(1, ...Object.values(d.funnel));
  return (
    pageHead(
      "ANALYTICS & EVALUATION",
      "数据与评测",
      "从作业质量、交付周期到独立评测，追踪每一次迭代是否改善了结果。",
      state.user.role !== "finance"
        ? btn("导入预测做对比", "experiment", "", "primary", "plus")
        : "",
    ) +
    `<div class="metrics">${metric("最终完成任务", d.completed, "已达共识或完成仲裁", "check")}${metric("修订验收通过率", pct(d.acceptance_rate), "按已审核修订计算，包含返工", "shield")}${metric("每完成任务应付成本", d.cost_per_completed_cents == null ? "—" : money(d.cost_per_completed_cents), "全量应付 / 完成任务数", "wallet")}${metric("交付周期中位数", d.median_cycle_hours == null ? "—" : d.median_cycle_hours.toFixed(1) + "h", "从任务导入到最终完成", "clock")}</div><div class="equal-col"><div class="panel"><div class="panel-head"><h2>任务流转漏斗</h2><span class="muted tiny">任务去重口径</span></div><div class="panel-body">${Object.entries(
      d.funnel,
    )
      .map(
        ([k, v]) =>
          `<div class="funnel-row"><div><span>${esc({ imported: "已导入", claimed: "曾被领取", submitted: "曾被提交", completed: "最终完成" }[k])}</span><strong>${v}</strong></div><div class="track"><div style="width:${(100 * v) / max}%"></div></div></div>`,
      )
      .join(
        "",
      )}</div></div><div class="panel"><div class="panel-head"><h2>规则风险信号</h2><span class="muted tiny">信号不等于质量结论</span></div><div class="panel-body">${
      Object.keys(d.flag_counts).length
        ? Object.entries(d.flag_counts)
            .map(
              ([k, v]) =>
                `<div class="qa-item"><span class="qa-icon">${icon("shield")}</span><div><h3>${esc(flags[k] || k)}</h3><p>包含历史修订，交由审核员核查</p></div><strong>${v}</strong></div>`,
            )
            .join("")
        : empty("未记录风险信号")
    }</div></div></div><div class="panel"><div class="panel-head"><h2>模型预测对比实验</h2><span class="muted tiny">独立 eval 切分 · 不调用或训练模型</span></div><div class="panel-body">${
      exps.length
        ? exps
            .map(
              (e) =>
                `<div class="review-card"><header><h3>${esc(e.name)}</h3><span class="spacer"></span><span class="muted tiny">${date(e.created_at)}</span></header><p class="muted tiny">已验收评测样本 ${e.report.evaluation_size} 条 · 真值快照 ${esc(e.report.golden_set_hash.slice(0, 14))}</p><div class="table-wrap"><table><thead><tr><th>模型标识</th><th>全量准确率</th><th>覆盖率</th><th>已覆盖准确率</th><th>正确 / 全量</th></tr></thead><tbody>${e.report.models.map((m) => `<tr><td>${esc(m.model)}</td><td><strong>${pct(m.accuracy)}</strong></td><td>${pct(m.coverage)}</td><td>${pct(m.accuracy_on_covered)}</td><td>${m.correct} / ${e.report.evaluation_size}</td></tr>`).join("")}</tbody></table></div></div>`,
            )
            .join("")
        : empty("还没有对比实验", "导入模型预测，与已验收的独立 eval 样本比较。")
    }</div></div><details class="panel"><summary class="panel-head">指标口径与边界</summary><div class="panel-body"><dl class="detail-list">${Object.entries(
      d.definitions,
    )
      .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`)
      .join(
        "",
      )}</dl><p class="muted">演示工作区所有人员、样本、时间与实验表现均为合成数据，不代表真实模型水平。</p></div></details>`
  );
}

// 撰写类（text）项目没有离散标签，无法做准确率对比，直接排除。
export function experimentModal() {
  const ps = state.projects.filter((p) => p.task_type !== "text");
  if (!ps.length) {
    toast("先创建并验收独立 eval 样本。", true);
    return;
  }
  modal(
    "对比模型预测",
    "输入已经获得的预测标签；系统只在验收完成的 eval 样本上计算。",
    `${field("name", "实验名称", "候选模型离线对比", "text", { required: true })}${select("project_id", "评测项目", Object.fromEntries(ps.map((p) => [p.id, p.name])), ps[0].id)}<div class="notice info">每条记录包含 model、external_id、label。漏答会降低全量准确率；训练切分与 Gold 题不会进入评测真值。</div>${field("predictions", "模型预测 JSON 数组", '[\n  {"model":"baseline","external_id":"CODE-001","label":"B"},\n  {"model":"candidate","external_id":"CODE-001","label":"B"}\n]', "textarea", { required: true, code: true, rows: 9 })}${formFooter("运行离线对比")}`,
    async (form) => {
      const d = formData(form);
      d.predictions = JSON.parse(d.predictions);
      await api("/experiments", "POST", d);
      closeModal();
      toast("评测完成，已保留真值快照摘要与覆盖率。");
      render();
    },
    true,
  );
}
