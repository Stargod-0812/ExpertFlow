// 界面文案字典：把服务端返回的英文枚举值翻译成用户可见的中文。
// 集中放在一处是因为同一个状态（如 rework「待修订」）会在任务、作业、审核、
// 账本多个页面出现，翻译必须全站一致；新增枚举时也只改这里。
// 未收录的 key 会原样显示英文（见 ui.js 的 pill），便于发现漏配。

export const roles = {
  admin: "运营管理员",
  expert: "作业专家",
  reviewer: "质量审核",
  finance: "结算负责人",
};

export const statusNames = {
  draft: "草稿",
  active: "进行中",
  paused: "已暂停",
  closed: "已归档",
  open: "待领取",
  claimed: "作业中",
  submitted: "待审核",
  pending: "待审核",
  approved: "已准入",
  rejected: "已退回",
  accepted: "已验收",
  rework: "待修订",
  completed: "已完成",
  adjudication: "待仲裁",
  suspended: "已停用",
  payable: "待结算",
  batched: "批次中",
  externally_paid: "已登记外部付款",
  prepared: "待凭证核验",
  cancelled: "已撤销",
  overturned: "申诉改判",
  upheld: "维持原判",
  investigating: "处理中",
  resolved: "已解决",
  delivered: "已投递",
  failed: "投递失败",
};

// 服务端规则引擎打在提交上的风险信号。信号只是分流提示，
// 不构成质量结论——最终判定永远在人工审核手里。
export const flags = {
  gold_mismatch: "标准题不一致",
  short_rationale: "理由不足",
  high_risk: "高风险任务",
  disagreement: "专家分歧",
  fast_completion: "用时偏短",
  duplicate_rationale: "重复理由",
  rubric_failed: "维度未通过",
  possible_pii: "疑似个人信息",
};
