// 会话与全局状态：当前登录人、CSRF、引导数据，以及各页面缓存的数据集。
// state 是唯一可变全局单例；各视图把搜索过滤、弹窗回填需要的列表挂在这里
// （如 state.projects / state.experts），路由切换时由 app.js 负责清掉作业现场。
// 注意本模块与 api.js 互相 import（refreshMe 调 api，api 读 state.csrf）：
// 两边都只在函数被调用时才访问对方绑定，模块加载阶段不会触达未初始化值。

import { api } from "./api.js";

export const state = {
  user: null, // 当前登录人（含 role/status/certified），null 表示未登录
  csrf: null, // 非 GET 请求必须携带的 X-CSRF-Token
  boot: null, // /api/bootstrap：模式（demo/local）、领域与任务类型字典、演示账号
  page: "overview",
  work: null, // 作业台当前任务（含 assignment 与草稿）；离开作业台必须清空
  dirty: false, // 作业表单有未保存修改；触发 beforeunload 拦截与自动保存
  saving: false, // 草稿保存进行中，防止并发提交同一草稿
  routeSeq: 0, // 路由序号：慢请求返回晚于新路由时丢弃旧渲染
};

export function setSession(r) {
  state.user = r.user;
  state.csrf = r.csrf;
}

// 会话以 HttpOnly Cookie 为准，/me 同时轮换下发新的 CSRF。
export async function refreshMe() {
  setSession(await api("/me"));
}
