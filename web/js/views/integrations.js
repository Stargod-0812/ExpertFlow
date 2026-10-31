// 集成与运行（仅管理员可见）：外部能力的真实连接状态与评分投递队列。
// 页面本身是一种「诚实清单」：LabelLLM / Crowd-Kit / Langfuse 都是
// 代码级桥接，未做第三方联调，文案明确标注 Production ready: false——
// 学习者应注意到：集成状态是运行时探测出来的，不是静态宣传。
// 投递队列只外发验收分数与 trace 引用，不发送原始题目内容。

import { esc, icon, date, short } from "../core/dom.js";
import { api } from "../core/api.js";
import { pill, btn, empty, pageHead } from "../core/ui.js";

export async function integrationsView() {
  const d = await api("/integrations");
  return (
    pageHead(
      "INTEGRATIONS",
      "集成与运行",
      "核心工作区可完全离线使用。以下外部能力按实际配置与验证状态展示。",
    ) +
    `<div class="notice">本交付未部署 LabelLLM / Langfuse，也未实机安装 Crowd-Kit。代码级桥接与本地契约测试不能替代第三方服务联调。Production ready: false。</div><div class="grid-cards"><div class="card"><span class="project-icon">${icon("folder")}</span><h3>LabelLLM</h3><span class="pill blue">JSONL 文件桥接</span><p>${esc(d.labelllm.description)}<br>在项目详情导出或导入单题 A/B 格式。</p><span class="muted tiny">多轮工作流与账号不互通</span></div><div class="card"><span class="project-icon">${icon("people")}</span><h3>Crowd-Kit</h3>${pill(d.crowdkit_available ? "active" : "pending", d.crowdkit_available ? "已检测到 Python 包" : "使用内置统计")}<p>${esc(d.crowdkit.description)}</p><code>pip install -r integrations/requirements-crowdkit.txt</code></div><div class="card"><span class="project-icon">${icon("chart")}</span><h3>Langfuse</h3>${pill(d.langfuse.enabled && d.langfuse.configured ? "active" : "pending", d.langfuse.enabled && d.langfuse.configured ? "已配置 · 尚需联调" : "未启用外发")}<p>${esc(d.langfuse.description)}</p><span class="muted tiny">${esc(d.langfuse.base_url || "未设置服务地址")} · live verified: false</span></div></div><div class="equal-col margin-top"><div class="panel"><div class="panel-head"><h2>模型服务</h2><span class="pill">无在线调用</span></div><div class="panel-body"><p>${esc(d.model_provider.description)}</p><p class="muted">规则自动检查与风险分流不标记为大模型评分。</p></div></div><div class="panel"><div class="panel-head"><h2>资金操作</h2><span class="pill">未接支付渠道</span></div><div class="panel-body"><p>${esc(d.payments.description)}</p><p class="muted">付款凭证由不同于批次创建人的账号核验。</p></div></div></div><div class="panel"><div class="panel-head"><h2>评分投递队列</h2>${btn("手动投递 / 重试", "sync", "", "small", "refresh")}</div><div class="panel-body"><p class="muted tiny">仅发送已有 trace 的验收分数，不发送原始题目；外发必须设置环境开关。每次最多处理 5 条，失败保留错误与重试次数。</p></div>${
      d.outbox.length
        ? `<div class="table-wrap"><table><thead><tr><th>记录</th><th>状态</th><th>尝试次数</th><th>错误 / 送达时间</th></tr></thead><tbody>${d.outbox.map((o) => `<tr><td class="mono tiny">${esc(short(o.id))}</td><td>${pill(o.state)}</td><td>${o.attempts}</td><td class="wrap tiny">${esc(o.error || date(o.delivered_at))}</td></tr>`).join("")}</tbody></table></div>`
        : empty("没有待发送评分", "导入任务含 trace_id，且专家作业验收通过后生成投递记录。")
    }</div>`
  );
}
