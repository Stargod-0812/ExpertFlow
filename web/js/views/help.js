// 使用指南：静态的业务流程说明与运行边界声明。
// 这页是产品「诚实边界」的集中陈述：哪些是合成数据、哪些能力不存在
// （真实支付、SSO、模型训练、公网部署）。demo 模式列出全部演示账号，
// 空白工作区则指向 bootstrap 凭据文件——内容随 boot.mode 切换。

import { esc } from "../core/dom.js";
import { roles } from "../core/dicts.js";
import { state } from "../core/state.js";
import { pageHead } from "../core/ui.js";

export function helpView() {
  return (
    pageHead(
      "GETTING STARTED",
      "使用指南",
      "一个可运行的专家作业闭环。首次体验建议按下面的业务顺序操作。",
    ) +
    `<div class="equal-col"><div class="panel"><div class="panel-head"><h2>从领取到交付</h2></div><div class="panel-body prose"><p><b>1 · 运营</b>　创建项目，设置领域、任务类型、报酬、复标人数与规则。导入 JSON / JSONL / CSV，发布后才可领取。</p><p><b>2 · 专家</b>　通过入驻审核与领域测验后，从任务大厅领取任务。支持草稿自动保存、租约回收和退回修订。</p><p><b>3 · 质量</b>　逐项核查提交与风险信号。通过后生成应付；分歧需仲裁；申诉由另一人复核。</p><p><b>4 · 结算</b>　选择应付记录建立批次，在外部付款。另一账号核验凭证后登记，系统本身不会转账。</p><p><b>5 · 回流</b>　导出验收数据，或导入模型预测与独立 eval 真值比较。训练集、评测集与 Gold 题分开处理。</p></div></div><div class="panel"><div class="panel-head"><h2>运行边界</h2></div><div class="panel-body prose"><p>仅运行于本机，四种角色的权限在服务端校验。演示模式允许切换身份；空白工作区关闭此入口。</p><p>演示姓名、任务、记录与模型表现均为合成材料。内置资格测验只验证产品流程，不构成真实职业认证。</p><p>支持文本判断与图片/音频附件。没有目标框、视频时间轴或语音转写编辑器。</p><p>没有线上招募投放、邮箱验证、SSO、税务、真实支付、模型训练与公共互联网部署。请先阅读项目内的部署与安全说明。</p><p>停止服务按 Ctrl+C。数据保存在 <code>data/demo</code> 或 <code>data/local</code>，重启保留。不要把含真实数据的工作区直接公开。</p></div></div></div><div class="panel"><div class="panel-head"><h2>演示账号</h2></div><div class="panel-body">${state.boot.mode === "demo" ? `<p>右上角可直接切换 7 个虚构身份；也可用邮箱登录。演示统一密码 <code>ExpertFlow-Demo-2026!</code>。</p><div class="table-wrap"><table><thead><tr><th>角色</th><th>邮箱</th></tr></thead><tbody>${state.boot.demo_accounts.map((u) => `<tr><td>${esc(u.name)} · ${roles[u.role]}</td><td>${esc(u.email)}</td></tr>`).join("")}</tbody></table></div>` : "<p>这是空白工作区。初始管理员密码位于数据目录的 bootstrap-credentials.txt；请登录后修改并删除该文件。</p>"}</div></div>`
  );
}
