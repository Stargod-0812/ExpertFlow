// 服务端通信封装：全站唯一的 fetch 出口。
// 关键规则：
// - 写请求（非 GET）一律 JSON，并携带 state.csrf 作为 X-CSRF-Token——
//   服务端对 Cookie 会话做 CSRF 校验，缺 token 会被 403；
// - 无 body 的写请求也显式发 "{}"，因为服务端要求写请求必须是 JSON 对象；
// - 错误统一抛出带 status 的 Error，401 由路由层识别并退回登录页，
//   其余 message 直接来自服务端的 error 字段（已是用户可读中文）。

import { state } from "./state.js";

export async function api(path, method = "GET", data) {
  const headers = {};
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    if (state.csrf) headers["X-CSRF-Token"] = state.csrf;
  }
  const res = await fetch("/api" + path, {
    method,
    headers,
    credentials: "same-origin",
    body:
      data === undefined
        ? method === "GET"
          ? undefined
          : "{}"
        : JSON.stringify(data),
  });
  let body;
  try {
    body = await res.json();
  } catch {
    throw new Error("服务器返回格式异常，请查看启动终端日志。");
  }
  if (!res.ok) {
    const e = new Error(body.error || "请求失败");
    e.status = res.status;
    throw e;
  }
  return body;
}
