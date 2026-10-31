// 项目与任务（运营视角）：项目列表、项目详情、规则配置与任务导入/导出。
// 关键业务规则：
// - 规则与单价在任务导入时冻结为快照，之后改规则只影响新导入的任务，
//   旧任务仍按旧版本验收——所以「修改规则」实际是新建一个规则版本；
// - 预算硬约束：导入任务的成本（单价 × 复标份数）累计不能超过项目预算；
// - Gold 标准题用于抽检专家质量，只在运营/审核视角可见，不进专家接口；
// - 一致性统计（aggregateModal）只是风险信号，不会自动通过验收或覆盖仲裁。

import { esc, icon, money, pct, date, short } from "../core/dom.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import {
  pill,
  btn,
  linkbtn,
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
import { go, render } from "../app.js";

export async function projectsView() {
  const ps = await api("/projects");
  // 缓存在 state 供顶栏搜索框做客户端过滤（见 app.js 的 input 代理）。
  state.projects = ps;
  return (
    pageHead(
      "PROJECTS & TASKS",
      "项目与任务",
      "配置作业规则、冻结任务版本，让不同数据生产场景共享同一套流程。",
      state.user.role === "admin"
        ? btn("创建项目", "new-project", "", "primary", "plus")
        : "",
    ) +
    `<div class="toolbar"><input class="search" id="project-search" type="search" placeholder="搜索项目名称或描述" aria-label="搜索项目"><span class="filter-count">${ps.length} 个项目</span></div><div id="project-list">${projectTable(ps)}</div>`
  );
}

export function projectTable(projects) {
  if (!projects.length)
    return empty("还没有项目", "创建项目，配置评价标准，再导入第一批任务。");
  return `<div class="table-wrap"><table><thead><tr><th>项目名称</th><th>状态</th><th>任务进度</th><th>应付报酬</th><th></th></tr></thead><tbody>${projects
    .map(
      (p, i) =>
        `<tr><td class="wrap"><div class="project-cell"><span class="project-icon ${i % 3 === 1 ? "alt" : i % 3 === 2 ? "warm" : ""}">${p.task_type === "preference" ? "A/B" : p.task_type === "text" ? "SFT" : p.task_type === "rubric" ? "0/1" : "CLS"}</span><div><a href="#project/${p.id}"><strong>${esc(p.name)}</strong></a><span class="sub">${esc(state.boot.domains[p.domain])} · 规则 v${p.version}</span></div></div></td><td>${pill(p.status)}</td><td><span>${p.stats.completed} <span class="muted">/ ${p.stats.tasks}</span></span><div class="progress"><span style="width:${p.stats.tasks ? (p.stats.completed / p.stats.tasks) * 100 : 0}%"></span></div></td><td>${money(p.stats.earned_cents)}</td><td><a href="#project/${p.id}" class="icon-btn" aria-label="打开${esc(p.name)}">${icon("arrow")}</a></td></tr>`,
    )
    .join("")}</tbody></table></div>`;
}

// 规则表单在项目创建与新建版本两处复用；labels 默认值随任务类型变化。
function configForm(conf = {}, taskType = "preference") {
  return `<div class="form-grid">${field("reward", "单份验收报酬（元）", (conf.reward_cents || 500) / 100, "number", { min: 0.01, step: 0.01, required: true })}${field("budget", "项目预算上限（元）", (conf.budget_cents || 100000) / 100, "number", { min: 0.01, step: 0.01, required: true })}${field("redundancy", "每题独立作业份数", conf.redundancy || 2, "number", { min: 1, max: 5, required: true })}${field("lease_minutes", "领取租约（分钟）", conf.lease_minutes || 120, "number", { min: 5, max: 10080, required: true })}${select("risk", "风险等级", { standard: "常规 · 人工验收", high: "高风险 · 强制显示风险标记" }, conf.risk || "standard")}${field("min_rationale", "建议最少理由字数", conf.min_rationale || 20, "number", { min: 5, max: 500, required: true })}${field("labels", "标签（英文逗号分隔）", (conf.labels || (taskType === "text" ? ["COMPLETE"] : taskType === "rubric" ? ["PASS", "FAIL"] : taskType === "classification" ? ["正向", "负向", "中立"] : ["A", "B", "TIE", "NEITHER"])).join(","), "text", { full: true, required: true, help: "偏好固定为 A,B,TIE,NEITHER；撰写固定为 COMPLETE。" })}${field("criteria", "评价维度（逗号分隔）", (conf.criteria || ["事实准确", "遵循任务", "理由充分"]).join(","), "text", { full: true, required: true, help: "每项使用 0/1 记录，不自动决定专家作业是否通过。" })}${field("instructions", "作业指引", conf.instructions || "请独立判断，使用具体证据说明结论；存在疑问时提出复审。", "textarea", { full: true, required: true })}</div>`;
}

// 表单值 → 服务端 config：金额元转分；标签/维度支持中英文逗号。
// min_seconds 是提交的最短用时门槛，固定 10 秒，不暴露在表单里。
function parseConfig(d) {
  return {
    reward_cents: Math.round(Number(d.reward) * 100),
    budget_cents: Math.round(Number(d.budget) * 100),
    redundancy: Number(d.redundancy),
    lease_minutes: Number(d.lease_minutes),
    risk: d.risk,
    min_rationale: Number(d.min_rationale),
    min_seconds: 10,
    labels: d.labels
      .split(/[,，]/)
      .map((x) => x.trim())
      .filter(Boolean),
    criteria: d.criteria
      .split(/[,，]/)
      .map((x) => x.trim())
      .filter(Boolean),
    instructions: d.instructions,
  };
}

export function newProject() {
  modal(
    "创建项目",
    "先定义验收标准，再导入任务；当前规则会冻结到每条新任务。",
    `<div class="form-grid">${field("name", "项目名称", "", "text", { required: true, full: true })}${select("domain", "专业领域", state.boot.domains, "general")}${select("task_type", "任务类型", state.boot.task_types, "preference")}${field("description", "项目说明", "", "textarea", { full: true, rows: 2 })}</div><h3 style="margin:6px 0 17px">作业与质量规则</h3>${configForm()}${formFooter("创建项目")}`,
    async (form) => {
      const d = formData(form);
      const r = await api("/projects", "POST", {
        name: d.name,
        description: d.description,
        domain: d.domain,
        task_type: d.task_type,
        config: parseConfig(d),
      });
      closeModal();
      go("project/" + r.id);
      toast("项目已创建，请导入第一批任务。");
    },
    true,
  );
}

export async function projectDetail(id) {
  const p = await api("/projects/" + id);
  // 缓存给 import/config/export/assign/aggregate 等弹窗复用，避免重复拉取。
  state.project = p;
  const admin = state.user.role === "admin";
  return (
    pageHead(
      "PROJECT / " + short(id),
      p.name,
      p.description,
      `${admin ? btn("导入任务", "import", p.id, "primary", "upload") : ""}${admin ? btn("修改规则", "config", p.id, "", "settings") : ""}`,
    ) +
    `<div class="toolbar">${pill(p.status)}<span class="pill">${esc(state.boot.domains[p.domain])}</span><span class="pill">${esc(state.boot.task_types[p.task_type])}</span><span class="pill">规则 v${p.version}</span><div class="spacer"></div>${admin && p.status === "draft" ? btn("发布项目", "project-active", id, "soft") : ""}${admin && p.status === "active" ? btn("暂停新领取", "project-paused", id, "small") : ""}${admin && p.status === "paused" ? btn("恢复项目", "project-active", id, "soft") : ""}${admin && p.status !== "closed" ? btn("归档", "project-closed", id, "small") : ""}</div><div class="metrics">${metric("完成任务", p.stats.completed + " / " + p.stats.tasks, "完成全部验收，且已达成共识或仲裁", "check")}${metric("累计提交", p.stats.submissions, "包含返工修订历史", "file")}${metric("预留作业预算", money(p.stats.reserved_cents), "每题报酬 × 独立份数 × 任务数", "wallet")}${metric("已确认应付", money(p.stats.earned_cents), "预算上限 " + money(p.config.budget_cents), "chart")}</div><div class="notice info">已导入任务保留各自的规则快照与单价。修改规则仅影响之后导入的任务；暂停项目不阻止已经领取的作业提交。</div><div class="panel"><div class="panel-head"><div><h2>任务清单</h2><p>任务标识、作业名额与最终状态</p></div><div class="actions">${["admin", "reviewer"].includes(state.user.role) && p.task_type !== "text" ? btn("计算一致性", "aggregate", id, "small", "chart") : ""}${["admin", "reviewer"].includes(state.user.role) ? btn("导出数据", "export", id, "small", "download") : ""}</div></div>${
      p.tasks.length
        ? `<div class="table-wrap"><table><thead><tr><th>任务编号 / 内容</th><th>状态</th><th>剩余名额</th><th>规则</th><th>每份报酬</th><th></th></tr></thead><tbody>${p.tasks
            .map(
              (t) =>
                `<tr><td class="wrap"><strong>${esc(t.external_id)}</strong><span class="sub">${esc(t.preview)}</span></td><td>${pill(t.status)}</td><td>${t.slots} / ${t.config.redundancy}</td><td>v${t.version}${t.gold_label ? " · Gold" : ""}</td><td>${money(t.config.reward_cents)}</td><td>${["admin", "reviewer"].includes(state.user.role) ? linkbtn("查看", "#task/" + t.id, "text small") : ""}</td></tr>`,
            )
            .join("")}</tbody></table></div>`
        : empty(
            "尚未导入任务",
            "支持 JSONL、JSON、CSV 和受支持的 LabelLLM 单题文件。",
          )
    }</div><div class="equal-col"><div class="panel"><div class="panel-head"><div><h2>专家匹配建议</h2><p>认证领域硬过滤；验收历史与负载排序</p></div></div><div class="panel-body">${
      p.matches.length
        ? p.matches
            .map(
              (m) =>
                `<div class="qa-item"><span class="avatar">${esc(m.user.name[0])}</span><div><h3>${esc(m.user.name)} <span class="pill">${m.score.toFixed(1)} 分</span></h3><p>${esc(m.explanation)}</p></div>${admin && p.status === "active" ? btn("指派", "assign", m.user.id, "text small") : ""}</div>`,
            )
            .join("")
        : empty("暂无合格专家", "先完成领域认证与入驻审核。")
    }</div></div><div class="panel"><div class="panel-head"><h2>当前规则 · v${p.version}</h2></div><div class="panel-body"><dl class="detail-list"><dt>评价维度</dt><dd>${p.config.criteria.map(esc).join(" / ")}</dd><dt>允许结论</dt><dd>${p.config.labels.map(esc).join(" · ")}</dd><dt>领取时限</dt><dd>${p.config.lease_minutes} 分钟</dd><dt>风险等级</dt><dd>${p.config.risk === "high" ? "高风险" : "常规"}</dd><dt>作业指引</dt><dd>${esc(p.config.instructions)}</dd></dl><details><summary>查看 ${p.versions.length} 个规则版本</summary>${p.versions
      .map(
        (v) =>
          `<div class="key-value"><span>v${v.version} · ${date(v.created_at)}</span><span>${money(v.config.reward_cents)} / 份</span></div>`,
      )
      .join("")}</details></div></div></div>`
  );
}

// 导入弹窗预置一条示例，让运营直接看到目标格式；内容随任务类型切换。
function sampleTasks(p) {
  return [
    {
      external_id: "SAMPLE-" + Date.now(),
      prompt: "HTTP 请求重试时，如何避免同一笔报酬重复入账？",
      ...(p.task_type === "preference"
        ? {
            response_a:
              "使用稳定幂等键与数据库唯一约束，把状态变更和账本写入同一事务。",
            response_b: "禁用前端按钮即可保证不会重复入账。",
          }
        : {}),
      split: "train",
    },
  ];
}

export function importModal() {
  const p = state.project;
  modal(
    "导入任务",
    "单次最多 500 条；外部编号用于去重，新增任务成本不能超过项目预算。",
    `<div class="upload-zone"><label for="task-file">选择 JSONL / JSON / CSV 文件</label><input id="task-file" type="file" accept=".jsonl,.json,.csv,.txt"><small class="muted">文件只上传到当前本地工作区；请确认你有权处理其中的数据。</small></div>${select("format", "数据格式", { jsonl: "JSONL · 每行一个任务", json: "JSON · 数组", csv: "CSV · 带表头", labelllm: "LabelLLM · 单题 / 双回答文件" }, "jsonl")}${field(
      "content",
      "任务数据",
      sampleTasks(p)
        .map((x) => JSON.stringify(x))
        .join("\n"),
      "textarea",
      { required: true, code: true, rows: 8 },
    )}<details><summary>附件与字段说明</summary><p class="muted tiny">必填 prompt；偏好评测还需 response_a、response_b。可选 external_id、context、gold_label、split（train/eval）、trace_id、attachment_ids。</p><div class="upload-zone"><label for="attachment-file">先上传图片或音频，复制返回的 ID 到 attachment_ids</label><input id="attachment-file" type="file" accept=".png,.jpg,.jpeg,.webp,.wav,.mp3"><div id="attachment-result" class="mono"></div></div></details>${formFooter("验证并导入")}`,
    async (form) => {
      const r = await api(
        "/projects/" + p.id + "/tasks",
        "POST",
        formData(form),
      );
      closeModal();
      toast(`导入 ${r.created} 条，跳过 ${r.skipped} 条重复记录。`);
      render();
    },
    true,
  );
}

// 「修改规则」= 提交一个新版本（带乐观锁 expected_version），旧任务不受影响。
export function configModal() {
  const p = state.project;
  modal(
    "新建规则版本",
    "旧任务继续使用旧规则；只有之后导入的任务使用本次配置。",
    configForm(p.config, p.task_type) + formFooter("保存新版本"),
    async (form) => {
      const config = parseConfig(formData(form));
      const r = await api("/projects/" + p.id + "/config", "POST", {
        expected_version: p.version,
        config,
      });
      closeModal();
      toast(r.message);
      render();
    },
    true,
  );
}

// 导出是浏览器直接下载（<a download>），不走 api() 封装；权限由服务端按会话校验。
export function exportModal(id) {
  modal(
    "导出验收数据",
    "只有完成共识或仲裁的非 Gold 任务可进入最终数据集。",
    `<div class="notice info">训练集与 eval 切分保持隔离。DPO 只包含明确的 A/B 偏好，不包含平局；空文件表示当前没有满足条件的数据。</div><div class="grid-cards" style="grid-template-columns:1fr 1fr">${[
      ["jsonl", "完整验收结果", "含样本、理由、规则与来源"],
      ["dpo", "DPO 训练集", "train · chosen / rejected"],
      ["sft", "SFT 训练集", "train · messages 格式"],
      ["eval", "独立评测集", "eval · 冻结验收结论"],
      ["labelllm", "LabelLLM 文件桥接", "原始单题与候选回答；不导出 Gold 答案"],
      ["tasks", "原始任务备份", "含 Gold；仅授权运营/审核可用"],
    ]
      .map(
        ([fmt, title, desc]) =>
          `<div class="card"><h3 style="margin-top:0">${title}</h3><p>${desc}</p><div class="card-footer"><a class="btn small" href="/api/projects/${id}/export?format=${fmt}" download>${icon("download")}导出 JSONL</a></div></div>`,
      )
      .join("")}</div>`,
    null,
    true,
  );
}

// 指派入口在项目详情的「专家匹配建议」里，弹窗按约定就近放在本文件。
// 排序在服务端完成（认证领域硬过滤 + 平滑质量 + 当前负载），前端只展示解释。
export function assignModal(preselected = "") {
  const p = state.project;
  const es = p.matches || [];
  const ts = p.tasks.filter((t) => t.status === "open");
  if (!es.length || !ts.length) {
    toast("没有匹配专家或开放任务。", true);
    return;
  }
  modal(
    "向专家分配任务",
    "通过认证领域、平滑质量与当前负载进行解释性排序；分配仍检查容量与预算。",
    `${select("expert_id", "指定专家", Object.fromEntries(es.map((e) => [e.user.id, e.user.name + " · " + pct(e.metrics?.smoothed_quality) + " / 在手 " + (e.metrics?.open_assignments || 0) + " 项"])), preselected)}<div class="field"><label>选择任务（最多 5 项）</label>${ts
      .slice(0, 100)
      .map(
        (t) =>
          `<label class="radio-row"><input type="checkbox" name="task_ids" value="${t.id}"> ${esc(t.external_id)} · ${esc(t.preview)}</label>`,
      )
      .join("")}</div>${formFooter("确认分配")}`,
    async (form) => {
      const fd = new FormData(form);
      await api("/projects/" + p.id + "/assign", "POST", {
        expert_id: fd.get("expert_id"),
        task_ids: fd.getAll("task_ids"),
      });
      closeModal();
      toast("任务已分配。");
      render();
    },
    true,
  );
}

// 一致性统计（Dawid-Skene 等）在服务端计算，结果只作风险信号展示。
export async function aggregateModal(id) {
  const r = await api("/projects/" + id + "/aggregate", "POST", {
    backend: "auto",
  });
  modal(
    "标注一致性统计",
    "仅作风险信号，不会自动通过验收或覆盖人工仲裁。",
    `<div class="notice info">实际计算后端：${esc(r.backend || r.engine || "native")}。并列票不输出确定标签。</div><pre class="note-block code">${esc(JSON.stringify(r, null, 2))}</pre>`,
    null,
    true,
  );
}
