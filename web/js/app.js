// 应用入口：路由、页面框架、全局事件代理与启动引导。
// 架构约定（全站只有这一套，学习者记住它就能读懂任何页面）：
// - 视图函数返回 HTML 字符串，render() 统一塞进 frame() 的布局里；
// - 事件全部走 document 上的代理（click/submit/input/change），组件只声明
//   data-action / data-id——innerHTML 重绘不会丢失事件，也不存在重复绑定；
// - 路由是 hash（#page/id）。切换路由前先兜底保存作业草稿，保存失败则
//   回退 hash 留在当前页，不丢专家已写内容；
// - 本文件被各视图 import（go/render），形成 ES 模块循环引用；因为双方都
//   只在运行期调用函数声明（已提升），加载顺序是安全的。

import { $, $$, esc, icon } from "./core/dom.js";
import { roles } from "./core/dicts.js";
import { state, refreshMe } from "./core/state.js";
import { api } from "./core/api.js";
import {
  btn,
  empty,
  field,
  pageHead,
  toast,
  formData,
  modal,
  closeModal,
  formFooter,
  getModalSubmit,
} from "./core/ui.js";
import { loginView, showRegister } from "./views/login.js";
import { overview } from "./views/overview.js";
import {
  projectsView,
  projectTable,
  newProject,
  projectDetail,
  importModal,
  configModal,
  exportModal,
  assignModal,
  aggregateModal,
} from "./views/projects.js";
import {
  expertsView,
  expertTable,
  showProfile,
  invite,
  applicationModal,
  qualificationView,
  examModal,
} from "./views/experts.js";
import { marketView, marketCards } from "./views/market.js";
import { assignmentsView } from "./views/assignments.js";
import {
  workView,
  taskView,
  readWorkForm,
  saveDraft,
  scheduleDraftSave,
  cancelDraftSave,
} from "./views/work.js";
import {
  qualityView,
  reviewModal,
  adjudicationModal,
  appealModal,
  resolveAppeal,
} from "./views/quality.js";
import { settlementView, confirmBatch } from "./views/settlement.js";
import { analyticsView, experimentModal } from "./views/analytics.js";
import { feedbackView, feedbackModal } from "./views/feedback.js";
import { integrationsView } from "./views/integrations.js";
import { auditView } from "./views/audit.js";
import { helpView } from "./views/help.js";
import {
  accountView,
  passwordModal,
  switchModal,
  userStatusModal,
} from "./views/account.js";

// —— 导航与页面框架 ——

// 导航项按角色裁剪：专家不看项目/质量/分析，财务不看质量，
// 管理专属「集成与运行 / 审计记录」单独成组。真正的权限校验在服务端，
// 这里只是让界面不出现注定 403 的入口。
function nav() {
  const user = state.user;
  const items = [["overview", "grid", "工作总览"]];
  if (user.role !== "expert") items.push(["projects", "folder", "项目与任务"]);
  if (["admin", "reviewer"].includes(user.role))
    items.push(
      ["experts", "people", "专家网络"],
      ["quality", "shield", "质量中心"],
    );
  if (user.role === "expert")
    items.push(
      ["market", "briefcase", "任务大厅"],
      ["assignments", "file", "我的作业"],
      ["qualification", "shield", "能力认证"],
    );
  if (["admin", "finance", "expert"].includes(user.role))
    items.push([
      "settlement",
      "wallet",
      user.role === "expert" ? "我的报酬" : "结算账本",
    ]);
  if (user.role !== "expert") items.push(["analytics", "chart", "数据与评测"]);
  items.push(["feedback", "message", "反馈与改进"]);
  return items;
}

function frame(content) {
  const route = location.hash.slice(1).split("/")[0] || "overview";
  state.page = route;
  const title =
    nav().find((i) => i[0] === route)?.[2] ||
    {
      project: "项目详情",
      work: "专家工作台",
      task: "任务详情",
      integrations: "集成与运行",
      audit: "审计记录",
      help: "使用指南",
      account: "账号设置",
    }[route] ||
    "工作区";
  $("#app").innerHTML =
    `<aside class="sidebar"><a href="#overview" class="brand"><div class="brand-mark">E</div><div><div class="brand-title">ExpertFlow</div><small>HUMAN INTELLIGENCE OPS</small></div></a><div class="nav-label">工作空间</div><nav>${nav()
      .map(
        ([p, i, t]) =>
          `<a href="#${p}" class="nav-item ${p === route || (p === "projects" && route === "project") || (p === "assignments" && route === "work") ? "active" : ""}">${icon(i)}${t}</a>`,
      )
      .join(
        "",
      )}</nav>${state.user.role === "admin" ? `<div class="nav-label">管理</div><a href="#integrations" class="nav-item ${route === "integrations" ? "active" : ""}">${icon("link")}集成与运行</a><a href="#audit" class="nav-item ${route === "audit" ? "active" : ""}">${icon("file")}审计记录</a>` : ""}<div class="sidebar-bottom"><a href="#help" class="nav-item">${icon("help")}使用指南</a><div class="sidebar-note"><span class="local-dot"></span>本地工作区 · v1.0.0<br>SQLite 持久化 / 无外部模型调用</div></div></aside><div class="main"><header class="topbar"><button class="icon-btn mobile-menu" data-action="menu" aria-label="展开导航">${icon("menu")}</button><div class="crumb">工作空间 <span class="muted"> / </span> <b>${esc(title)}</b></div><div class="top-actions"><span class="mode-badge">${state.boot.mode === "demo" ? "合成演示数据" : "独立本地数据"}</span>${state.boot.mode === "demo" ? btn("切换角色", "switch", "", "text small") : ""}<div class="divider"></div><button class="account" data-action="account"><span class="avatar">${esc(state.user.name[0])}</span><span><strong>${esc(state.user.name)}</strong><small>${roles[state.user.role]}</small></span></button><button class="icon-btn" data-action="logout" title="退出登录" aria-label="退出登录">${icon("logout")}</button></div></header><main class="page">${content}</main></div>`;
}

// hash 相同不会触发 hashchange，需要手动重渲染（例如提交后回到当前页）。
export function go(path) {
  if (location.hash === "#" + path) render();
  else location.hash = path;
}

// —— 路由 ——

let previousHash = location.hash || "#overview";
export async function render() {
  if (!state.user) {
    loginView();
    return;
  }
  // routeSeq 防竞态：慢请求返回时若已切到新路由，丢弃过期渲染结果。
  const seq = ++state.routeSeq;
  const path = (location.hash.slice(1) || "overview").split("/");
  // 离开作业台前清掉作业现场；草稿已由 hashchange/动作处理器提前保存。
  state.work = null;
  state.dirty = false;
  frame('<div class="loading">正在读取工作区…</div>');
  try {
    let html;
    switch (path[0]) {
      case "overview":
        html = await overview();
        break;
      case "projects":
        html = await projectsView();
        break;
      case "project":
        html = await projectDetail(path[1]);
        break;
      case "experts":
        html = await expertsView();
        break;
      case "qualification":
        html = await qualificationView();
        break;
      case "market":
        html = await marketView();
        break;
      case "assignments":
        html = await assignmentsView();
        break;
      case "work":
        html = await workView(path[1]);
        break;
      case "task":
        html = await taskView(path[1]);
        break;
      case "quality":
        html = await qualityView();
        break;
      case "settlement":
        html = await settlementView();
        break;
      case "analytics":
        html = await analyticsView();
        break;
      case "feedback":
        html = await feedbackView();
        break;
      case "integrations":
        html = await integrationsView();
        break;
      case "audit":
        html = await auditView();
        break;
      case "help":
        html = helpView();
        break;
      case "account":
        html = accountView();
        break;
      default:
        html = empty("页面不存在", "请从左侧导航进入工作区。");
    }
    if (seq === state.routeSeq) {
      frame(html);
      window.scrollTo(0, 0);
    }
  } catch (e) {
    if (seq !== state.routeSeq) return;
    if (e.status === 401) {
      // 会话过期：回到登录页，不展示技术错误。
      state.user = null;
      loginView();
    } else {
      frame(
        pageHead("REQUEST FAILED", "暂时无法打开", e.message) +
          btn("重新加载", "refresh", "", "primary"),
      );
    }
  }
}

// —— 全局事件代理 ——

// 点击：所有 data-action 的统一分发。处理期间禁用触发按钮防重复提交，
// 异常一律 toast（不冒泡成白屏）。
document.addEventListener("click", async (event) => {
  const b = event.target.closest("[data-action]");
  if (!b) return;
  event.preventDefault();
  const action = b.dataset.action,
    id = b.dataset.id || "";
  if (b.disabled) return;
  b.disabled = true;
  try {
    switch (action) {
      case "menu":
        $(".sidebar").classList.toggle("open");
        break;
      case "close-modal":
        closeModal();
        break;
      case "refresh":
        await saveDraft();
        await render();
        break;
      case "account":
        go("account");
        break;
      case "password":
        passwordModal();
        break;
      case "switch":
        await saveDraft();
        switchModal();
        break;
      case "register":
        showRegister();
        break;
      case "demo-login":
        await saveDraft();
        state.work = null;
        state.dirty = false;
        await api("/auth/demo", "POST", { id });
        await refreshMe();
        closeModal();
        go("overview");
        break;
      case "logout":
        await saveDraft();
        await api("/auth/logout", "POST", {});
        state.user = null;
        state.csrf = null;
        state.work = null;
        loginView();
        break;
      case "new-project":
        newProject();
        break;
      case "import":
        importModal();
        break;
      case "config":
        configModal();
        break;
      case "export":
        exportModal(id || state.project.id);
        break;
      case "project-active":
      case "project-paused":
      case "project-closed":
        await api("/projects/" + id + "/status", "POST", {
          status: action.slice(8),
        });
        toast("项目状态已更新。");
        await render();
        break;
      case "pstatus":
        await api("/projects/" + state.project.id + "/status", "POST", {
          status: id,
        });
        toast("项目状态已更新。");
        await render();
        break;
      case "assign":
        assignModal(id);
        break;
      case "aggregate":
        await aggregateModal(id || state.project.id);
        break;
      case "invite":
        invite();
        break;
      case "profile":
        showProfile(id);
        break;
      case "application":
        applicationModal(id);
        break;
      case "user-status":
        userStatusModal(id);
        break;
      case "exam":
        examModal(id);
        break;
      case "claim": {
        await api("/tasks/" + id + "/claim", "POST", {});
        toast("领取成功，报酬与规则版本已冻结。");
        go("work/" + id);
        break;
      }
      case "save-draft":
        await saveDraft();
        toast("草稿已保存。");
        break;
      case "release":
        await api("/assignments/" + id + "/release", "POST", {});
        state.dirty = false;
        state.work = null;
        toast("任务已释放。");
        go("assignments");
        break;
      case "reclaim":
        modal(
          "回收待修订作业",
          "名额重新开放；保留原始提交与审核记录，未通过的作业不计应付。",
          field("reason", "回收原因", "", "textarea", { required: true }) +
            formFooter("确认回收"),
          async (form) => {
            await api(
              "/assignments/" + id + "/reclaim",
              "POST",
              formData(form),
            );
            closeModal();
            toast("名额已回收。");
            render();
          },
        );
        break;
      case "review":
        await reviewModal(id);
        break;
      case "adjudicate":
        await adjudicationModal(id);
        break;
      case "appeal":
        appealModal(id);
        break;
      case "resolve-appeal":
        resolveAppeal(id);
        break;
      case "create-batch": {
        const ids = $$('input[name="ledger-item"]:checked').map((e) => e.value);
        if (!ids.length) throw new Error("请先勾选至少一条待结算记录。");
        await api("/payouts", "POST", { ledger_ids: ids });
        toast("批次已创建，等待另一账号核验外部凭证。");
        await render();
        break;
      }
      case "confirm-batch":
        confirmBatch(id);
        break;
      case "cancel-batch":
        modal(
          "撤销未付款批次",
          "该批次记录会保留，应付明细将恢复为待结算。",
          formFooter("确认撤销"),
          async () => {
            await api("/payouts/" + id + "/cancel", "POST", {});
            closeModal();
            toast("批次已撤销。");
            render();
          },
        );
        break;
      case "experiment":
        experimentModal();
        break;
      case "new-feedback":
        feedbackModal();
        break;
      case "update-feedback":
        feedbackModal(id);
        break;
      case "sync": {
        const r = await api("/integrations/sync", "POST", {});
        toast("已处理 " + r.results.length + " 条，请查看投递状态。");
        await render();
        break;
      }
      case "verify-audit": {
        const r = await api("/audit/verify");
        modal(
          "审计链校验",
          r.valid
            ? "所有已检查记录的摘要相连且匹配。"
            : "发现摘要异常，请停止写入并核查备份。",
          `<pre class="note-block">${esc(JSON.stringify(r, null, 2))}</pre>`,
        );
        break;
      }
      default:
        throw new Error("操作尚未识别：" + action);
    }
  } catch (e) {
    toast(e.message, true);
  } finally {
    b.disabled = false;
  }
});

// 提交：三个表单的统一入口——弹窗表单、登录表单、作业提交表单。
document.addEventListener("submit", async (event) => {
  const f = event.target;
  if (!["dialog-form", "login-form", "work-form"].includes(f.id)) return;
  event.preventDefault();
  const b = $('button[type="submit"]', f);
  if (b?.disabled) return;
  if (b) b.disabled = true;
  const err = $(".form-error", f);
  if (err) err.textContent = "";
  try {
    if (f.id === "dialog-form") {
      const fn = getModalSubmit();
      if (fn) await fn(f);
    } else if (f.id === "login-form") {
      await api("/auth/login", "POST", formData(f));
      await refreshMe();
      go("overview");
    } else {
      // 作业提交前先把最新草稿落库，服务端拿到的永远是最完整版本。
      cancelDraftSave();
      await saveDraft();
      await api(
        "/assignments/" + state.work.assignment.id + "/submit",
        "POST",
        readWorkForm(),
      );
      state.dirty = false;
      state.work = null;
      toast("作业已提交，等待独立验收。");
      await render();
    }
  } catch (e) {
    if (err) err.textContent = e.message;
    else toast(e.message, true);
  } finally {
    if (b) b.disabled = false;
  }
});

// 输入：作业表单标脏并 1 秒防抖自动保存；三个列表页做客户端即时过滤。
document.addEventListener("input", (event) => {
  const e = event.target;
  if (e.closest("#work-form")) {
    state.dirty = true;
    if ($("#save-status")) $("#save-status").textContent = "正在编辑…";
    scheduleDraftSave();
  }
  if (e.id === "project-search") {
    $("#project-list").innerHTML = projectTable(
      state.projects.filter((p) =>
        (p.name + " " + p.description)
          .toLowerCase()
          .includes(e.value.toLowerCase()),
      ),
    );
  }
  if (e.id === "market-search")
    $("#market-cards").innerHTML = marketCards(
      state.market.filter((t) =>
        (t.external_id + " " + t.project_name + " " + t.preview)
          .toLowerCase()
          .includes(e.value.toLowerCase()),
      ),
    );
  if (e.id === "expert-search")
    $("#expert-table").innerHTML = expertTable(
      state.experts.users.filter((u) =>
        (u.name + " " + u.email).toLowerCase().includes(e.value.toLowerCase()),
      ),
    );
});

// 变更：账本全选、任务文件读取、附件 base64 上传、任务类型联动默认标签。
document.addEventListener("change", async (event) => {
  const e = event.target;
  try {
    if (e.id === "select-ledger-all")
      $$('input[name="ledger-item"]').forEach((x) => (x.checked = e.checked));
    if (e.id === "task-file" && e.files[0]) {
      const file = e.files[0];
      if (file.size > 8 * 1024 * 1024)
        throw new Error("导入文件不能超过 8 MB。");
      $("#f-content").value = await file.text();
      if ($("#f-format"))
        $("#f-format").value = file.name.endsWith(".csv")
          ? "csv"
          : file.name.endsWith(".json")
            ? "json"
            : "jsonl";
    }
    if (e.id === "attachment-file" && e.files[0]) {
      const file = e.files[0];
      if (file.size > 8 * 1024 * 1024) throw new Error("附件不能超过 8 MB。");
      const base64 = await new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onload = () => resolve(r.result.split(",")[1]);
        r.onerror = reject;
        r.readAsDataURL(file);
      });
      const r = await api("/attachments", "POST", {
        filename: file.name,
        content_base64: base64,
      });
      $("#attachment-result").textContent =
        "附件 ID：" + r.id + "（加入记录 attachment_ids 数组）";
    }
    if (e.name === "task_type" && $("#f-labels")) {
      const maps = {
        preference: "A,B,TIE,NEITHER",
        classification: "售后,物流,商品咨询",
        rubric: "PASS,FAIL",
        text: "COMPLETE",
      };
      $("#f-labels").value = maps[e.value];
    }
  } catch (err) {
    toast(err.message, true);
  }
});

// 路由切换：先兜底保存草稿，失败则回退 hash 留在当前页。
window.addEventListener("hashchange", async () => {
  try {
    await saveDraft();
    previousHash = location.hash;
    await render();
  } catch (e) {
    toast("草稿未保存，已保留当前页面。" + e.message, true);
    history.replaceState(null, "", previousHash);
  }
});

// 有未保存草稿时拦截关闭/刷新页面。
window.addEventListener("beforeunload", (event) => {
  if (state.dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});

// 作业台快捷键：数字键 1-4 直接选第 N 个结论标签（只在非输入态生效）。
document.addEventListener("keydown", (event) => {
  if (
    !state.work ||
    !$("#work-form") ||
    event.target.closest("input,textarea,select") ||
    $("#modal").open
  )
    return;
  if (/^[1-4]$/.test(event.key)) {
    const input = $$('input[name="label"]')[Number(event.key) - 1];
    if (input) {
      input.checked = true;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }
});

// 租约倒计时：每秒刷新一次。到期后服务端会惰性回收名额，这里只提示。
setInterval(() => {
  const e = $("#lease-countdown");
  if (e) {
    const secs = Math.max(
      0,
      Math.floor(Number(e.dataset.expires) - Date.now() / 1000),
    );
    e.textContent = secs
      ? "租约剩余 " + Math.floor(secs / 60) + "分" + (secs % 60) + "秒"
      : "租约已到期 · 请刷新后重新领取";
  }
}, 1000);

// —— 启动引导 ——
// 先拿引导数据（模式/字典/演示账号），再尝试恢复会话；未登录进登录页。
(async () => {
  try {
    state.boot = await api("/bootstrap");
    try {
      await refreshMe();
    } catch (e) {
      if (e.status !== 401) throw e;
    }
    if (state.user) await render();
    else loginView();
  } catch (e) {
    $("#app").innerHTML =
      `<div class="empty"><h2>无法连接本地服务</h2><p>${esc(e.message)}</p><p>请通过启动脚本运行服务，不要直接双击 index.html。</p></div>`;
  }
})();
