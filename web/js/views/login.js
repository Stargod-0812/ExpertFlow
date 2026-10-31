// 登录页与专家入驻申请。
// 关键规则：demo 模式展示四个演示账号一键登录（账号清单来自 /api/bootstrap）；
// 空白工作区（local 模式）只保留邮箱密码登录，并提示 bootstrap 凭据文件位置——
// 两种模式的入口差异完全由服务端下发的 boot.mode 决定，前端不做环境猜测。

import { $, $$, esc, icon } from "../core/dom.js";
import { roles } from "../core/dicts.js";
import { state, refreshMe } from "../core/state.js";
import { api } from "../core/api.js";
import { btn, field, formData, formFooter, modal, closeModal, toast } from "../core/ui.js";
import { go } from "../app.js";

export function loginView() {
  const b = state.boot;
  $("#app").innerHTML =
    `<div class="login"><section class="login-visual"><div class="brand"><div class="brand-mark">E</div><div><div class="brand-title">ExpertFlow</div><small>HUMAN INTELLIGENCE OPS</small></div></div><div><div class="eyebrow" style="color:#b4cda8;margin-bottom:17px">让每一份专业判断，都有依据</div><h1>从专家经验，<br>到可信的模型数据。</h1><p>把招募、作业、审核和结算放进同一个工作空间。每条结果可验收，每次修订可追溯。</p><div class="login-orbit"><div class="orbit-line"></div><div class="orbit-line"></div><div class="orbit-line"></div><div class="orbit-core">E</div><div class="orbit-node"></div></div></div><div class="login-footer">LOCAL-FIRST &nbsp; / &nbsp; EVIDENCE-DRIVEN &nbsp; / &nbsp; HUMAN REVIEW</div></section><section class="login-form"><div class="login-inner"><div class="eyebrow">YOUR EXPERT WORKSPACE</div><h2>进入工作空间</h2><p>专家作业与模型评测，完整闭环。</p>${
      b.mode === "demo"
        ? `<div class="notice info">当前为本地演示模式。选择一个角色即可体验；所有操作都会持久保存，不会产生真实转账。</div><div class="demo-grid">${b.demo_accounts
            .filter((a) =>
              ["admin", "reviewer", "expert1", "finance"].includes(a.id),
            )
            .map(
              (a) =>
                `<button class="demo-account" data-action="demo-login" data-id="${a.id}"><span class="avatar">${a.name[0]}</span><span><strong>${esc(a.name)}</strong><small>${roles[a.role]}</small></span></button>`,
            )
            .join("")}</div><div class="or">或使用邮箱与密码登录</div>`
        : `<div class="notice info">首次管理员账号见启动目录中的 <code>data/local/bootstrap-credentials.txt</code>。</div>`
    }<form id="login-form">${field("email", "邮箱", "", "email", { required: true, placeholder: "name@example.com" })}${field("password", "密码", "", "password", { required: true })}<p id="login-error" class="form-error"></p><button type="submit" class="btn primary">登录 ${icon("arrow")}</button></form><div style="text-align:center;margin-top:20px">${btn("申请成为专家", "register", "", "text")}</div><p class="footer-note">本地单实例版 · 非公网生产部署</p></div></section></div>`;
}

// 入驻申请提交后即建立会话（服务端直接登录新账号），下一步引导到能力测验。
export function showRegister() {
  modal(
    "申请成为专家",
    "提交申请后，完成领域测验并等待运营审核。",
    `<div class="form-grid">${field("name", "姓名", "", "text", { required: true })}${field("email", "邮箱", "", "email", { required: true })}${field("password", "密码（至少 10 位）", "", "password", { required: true, full: true })}<div class="field full"><label>申请领域</label><div class="checks">${Object.entries(
      state.boot.domains,
    )
      .map(
        ([k, v]) =>
          `<label><input type="checkbox" name="domains" value="${k}" ${k === "general" ? "checked" : ""}> ${esc(v)}</label>`,
      )
      .join(
        "",
      )}</div></div>${field("bio", "经验与申请说明", "", "textarea", { required: true, full: true, placeholder: "说明你擅长的领域、相关经验与希望参与的任务。" })}<label class="checks full"><input name="consent" type="checkbox" required>我同意平台保存申请与作业记录，并遵守任务保密与数据使用约定。</label></div>${formFooter("提交申请")}`,
    async (form) => {
      const d = formData(form);
      d.domains = $$("input[name=domains]:checked", form).map((x) => x.value);
      d.consent = !!d.consent;
      await api("/auth/register", "POST", d);
      await refreshMe();
      closeModal();
      go("qualification");
      toast("申请已提交，请完成能力测验。");
    },
  );
}
