// 任务大厅（专家视角）：服务端按「入驻已通过 + 领域认证」过滤后的可领取任务。
// 关键业务点：未通过入驻审核的专家看不到任务列表，只有引导提示——
// 接单资格 = 入驻审核通过 ∧ 领域测验通过，两道检查相互独立（见 experts.js）。
// marketCards 单独导出，供顶栏搜索框在客户端过滤后重绘（state.market 为数据源）。

import { esc, money } from "../core/dom.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import { pill, btn, linkbtn, empty, pageHead } from "../core/ui.js";

export async function marketView() {
  if (state.user.status !== "approved")
    return (
      pageHead(
        "TASK MARKET",
        "任务大厅",
        "可领取任务会根据准入状态与领域认证自动筛选。",
      ) +
      `<div class="notice">你的入驻申请尚未通过，暂时不能领取任务。${linkbtn("先完成能力测验", "#qualification", "text small")}</div>`
    );
  const ts = await api("/tasks/available");
  state.market = ts;
  return (
    pageHead(
      "TASK MARKET",
      "任务大厅",
      "以下任务与你已认证的领域匹配。领取后按冻结版本作业，验收通过后计入报酬。",
      linkbtn("我的作业", "#assignments", "", "file"),
    ) +
    `<div class="toolbar"><input id="market-search" class="search" placeholder="搜索任务或项目" type="search" aria-label="搜索任务"><span class="filter-count">${ts.length} 个可领取任务 · 同时持有上限 5 个</span></div><div id="market-cards">${marketCards(ts)}</div>`
  );
}

export function marketCards(ts) {
  return ts.length
    ? `<div class="grid-cards">${ts
        .map(
          (t) =>
            `<div class="card"><div class="actions"><span class="pill">${esc(state.boot.domains[t.domain])}</span><span class="pill ${t.config.risk === "high" ? "amber" : ""}">${t.config.risk === "high" ? "高风险复审" : esc(state.boot.task_types[t.task_type])}</span></div><h3>${esc(t.external_id)}</h3><p style="min-height:65px">${esc(t.preview)}</p><div class="card-meta"><span class="muted tiny">${esc(t.project_name)} · v${t.version}</span></div><div class="card-footer"><div><strong>${money(t.config.reward_cents)}</strong><small class="muted"> / 份</small><div class="tiny muted">剩余 ${t.slots} 个名额 · ${t.config.lease_minutes} 分钟</div></div>${btn("领取", "claim", t.id, "primary small", "arrow")}</div></div>`,
        )
        .join("")}</div>`
    : empty(
        "当前没有可领取任务",
        "完成更多领域认证，或等待运营人员发布新任务。",
      );
}
