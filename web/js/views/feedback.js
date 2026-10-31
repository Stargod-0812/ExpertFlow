// 反馈与改进：所有角色可提交，管理员更新处理进展。
// 设计取向：问题、处理动作、结论保留在同一条记录里，而不是散落在
// 聊天工具中——这样「有没有人处理过」是可审计的。

import { esc, date } from "../core/dom.js";
import { state } from "../core/state.js";
import { api } from "../core/api.js";
import {
  pill,
  btn,
  empty,
  field,
  select,
  pageHead,
  toast,
  formData,
  modal,
  closeModal,
  formFooter,
} from "../core/ui.js";
import { render } from "../app.js";

const cats = {
  experience: "产品体验",
  quality: "质量标准",
  payment: "报酬结算",
  bug: "问题报告",
};

export async function feedbackView() {
  const fs = await api("/feedback");
  // 缓存给 feedbackModal 处理模式下回填。
  state.feedback = fs;
  return (
    pageHead(
      "FEEDBACK LOOP",
      "反馈与改进",
      "把具体问题、处理动作和结论保留在同一条记录中。",
      btn("提交反馈", "new-feedback", "", "primary", "plus"),
    ) +
    `${
      fs.length
        ? fs
            .map(
              (f) =>
                `<div class="review-card"><header><span class="pill">${cats[f.category]}</span>${pill(f.status, f.status === "open" ? "待处理" : undefined)}<span class="spacer"></span><span class="muted tiny">${esc(f.user_name)} · ${date(f.created_at)}</span></header><p class="prose">${esc(f.content)}</p>${f.response ? `<div class="note-block"><b>处理回复</b><br>${esc(f.response)}</div>` : ""}${state.user.role === "admin" ? `<div class="actions">${btn("更新处理进展", "update-feedback", f.id, "soft small")}</div>` : ""}</div>`,
            )
            .join("")
        : empty("还没有反馈", "记录一次具体的失败、困难或改进建议。")
    }`
  );
}

// 同一个弹窗复用两种形态：无 id 是提交新反馈，有 id 是管理员处理。
export function feedbackModal(id = "") {
  const f = state.feedback?.find((x) => x.id === id);
  modal(
    f ? "处理反馈" : "提交反馈",
    f ? f.user_name : "请描述发生场景、实际结果与期望结果。",
    f
      ? `<div class="note-block">${esc(f.content)}</div>${select("status", "处理状态", { open: "待处理", investigating: "处理中", resolved: "已解决" }, f.status)}${field("response", "处理动作与回复", f.response || "", "textarea", { required: true })}${formFooter("保存处理记录")}`
      : `${select("category", "反馈类型", { experience: "产品体验", quality: "质量标准", payment: "报酬结算", bug: "问题报告" })}${field("content", "反馈内容", "", "textarea", { required: true, rows: 6 })}${formFooter("提交反馈")}`,
    async (form) => {
      await api(
        "/feedback" + (id ? "/" + id : ""),
        id ? "PATCH" : "POST",
        formData(form),
      );
      closeModal();
      toast("反馈已保存。");
      render();
    },
  );
}
