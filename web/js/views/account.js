// 账号设置与账号相关弹窗：修改密码、演示身份切换、成员停用/恢复。
// 关键规则：
// - 修改密码成功会撤销该账号所有会话（服务端），前端直接退回登录页；
// - 切换演示身份只在 demo 模式出现（入口在顶栏，由 app.js 按 mode 渲染），
//   空白工作区没有此快捷方式，必须真实登录；
// - 停用/恢复成员会释放其未提交的领取名额，按约定弹窗放在本文件
//   （数据来自 experts 页缓存的 state.experts）。

import { esc, icon } from "../core/dom.js";
import { roles } from "../core/dicts.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import {
  pill,
  btn,
  field,
  pageHead,
  toast,
  formData,
  modal,
  closeModal,
  formFooter,
} from "../core/ui.js";
import { loginView } from "./login.js";
import { render } from "../app.js";

export function accountView() {
  return (
    pageHead("ACCOUNT", "账号设置", state.user.email) +
    `<div class="panel" style="max-width:680px"><div class="panel-head"><h2>个人信息与安全</h2></div><div class="panel-body"><dl class="detail-list"><dt>姓名</dt><dd>${esc(state.user.name)}</dd><dt>角色</dt><dd>${roles[state.user.role]}</dd><dt>状态</dt><dd>${pill(state.user.status)}</dd></dl>${btn("修改密码", "password", "", "primary")}</div></div>`
  );
}

export function passwordModal() {
  modal(
    "修改密码",
    "修改成功后会撤销此账号的所有会话，并要求重新登录。",
    field("current_password", "当前密码", "", "password", { required: true }) +
      field("new_password", "新密码（10–200 字符）", "", "password", {
        required: true,
      }) +
      formFooter("修改并退出"),
    async (form) => {
      await api("/auth/password", "POST", formData(form));
      closeModal();
      state.user = null;
      state.csrf = null;
      loginView();
      toast("密码已更新，请重新登录。");
    },
  );
}

// demo 模式专用：切换身份即重新登录为另一个演示账号（demo-login 动作在 app.js 处理）。
export function switchModal() {
  modal(
    "切换演示身份",
    "仅演示模式提供此快捷入口，空白工作区必须使用真实账号登录。",
    `<div class="role-list">${state.boot.demo_accounts.map((u) => `<button class="role-option" data-action="demo-login" data-id="${u.id}"><span class="avatar">${esc(u.name[0])}</span><span><strong>${esc(u.name)}</strong><small>${roles[u.role]} · ${esc(u.email)}</small></span>${icon("arrow")}</button>`).join("")}</div>`,
  );
}

// 停用会撤销目标账号会话并释放其已领取但未提交的任务；恢复则回到已准入。
export function userStatusModal(id) {
  const u = state.experts.users.find((x) => x.id === id);
  modal(
    u.status === "suspended" ? "恢复账号" : "停用账号",
    u.name + " · 停用会撤销会话并释放已领取但未提交的任务。",
    field("reason", "操作原因", "", "textarea", { required: true }) +
      formFooter("确认"),
    async (form) => {
      await api("/users/" + id + "/status", "POST", {
        ...formData(form),
        status: u.status === "suspended" ? "approved" : "suspended",
      });
      closeModal();
      toast("账号状态已更新。");
      render();
    },
  );
}
