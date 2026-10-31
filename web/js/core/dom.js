// DOM 与格式化工具：整个前端唯一的「拼 HTML」出口。
// 关键规则：所有插进模板字符串的数据必须经过 esc()，这是唯一的 XSS 防线——
// 服务端返回的专家理由、任务文本都含用户输入，直接拼接会被注入。
// 金额以「分」存储和传输，展示时才除以 100，避免浮点误差进入账本。

export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];

export const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

// 线性图标路径（stroke 风格），key 即 icon(name) 的名字。
const iconPaths = {
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  folder: "M3 6h6l2 2h10v12H3z M3 6V4h6l2 2h10v2",
  people:
    "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M17 4a4 4 0 0 1 0 8 M22 21v-2a4 4 0 0 0-3-4",
  check: "M20 6 9 17l-5-5",
  shield: "M12 3 3 7v6c0 5 9 9 9 9s9-4 9-9V7z M8 12l3 3 5-6",
  wallet: "M3 6h17v15H3z M3 6V3h14v3 M15 11h6v5h-6z",
  chart: "M3 3v18h18 M7 16v-5 M12 16V7 M17 16V4",
  link: "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2",
  file: "M6 2h8l4 4v16H6z M14 2v5h5 M9 12h6 M9 16h6",
  message: "M21 4H3v13h5l4 4v-4h9z M7 8h10 M7 12h7",
  arrow: "M5 12h14 M13 6l6 6-6 6",
  plus: "M12 5v14 M5 12h14",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20 M12 6v6l4 2",
  download: "M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5",
  upload: "M12 16V4 M7 9l5-5 5 5 M4 16v5h16v-5",
  settings:
    "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v3 M12 19v3 M2 12h3 M19 12h3 M5 5l2 2 M17 17l2 2 M5 19l2-2 M17 7l2-2",
  close: "M6 6l12 12 M6 18 18 6",
  menu: "M4 6h16 M4 12h16 M4 18h16",
  help: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20 M9 8a3 3 0 0 1 6 0c0 2-3 2-3 5 M12 17h.01",
  logout: "M9 4H4v16h5 M12 12h9 M17 8l4 4-4 4",
  refresh: "M20 7V2l-3 3a9 9 0 1 0 3 12 M20 7h-5",
  briefcase: "M3 7h18v14H3z M8 7V3h8v4 M3 12c6 3 12 3 18 0",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12 M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
  bolt: "M13 2 4 14h7l-1 8 10-13h-7z",
};

// 未知图标名兜底为 file，避免某处笔误导致整块 UI 消失。
export const icon = (name) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${iconPaths[name] || iconPaths.file}"></path></svg>`;

// 分 → 人民币展示；n 为空按 0 处理，账本里不允许出现 NaN 字样。
export const money = (n) =>
  new Intl.NumberFormat("zh-CN", {
    style: "currency",
    currency: "CNY",
    minimumFractionDigits: 2,
  }).format((n || 0) / 100);

// 0-1 小数 → 百分比；null 显示 —，区分「没有数据」和「0%」。
export const pct = (n) => (n == null ? "—" : (n * 100).toFixed(1) + "%");

// 服务端时间是秒级 Unix 时间戳；空值同样显示 —。
export const date = (t) =>
  t
    ? new Date(t * 1000).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      })
    : "—";

// 长 ID（uuid）在表格里只显示前 10 位，完整值仍在 data 属性或详情页。
export const short = (v) => String(v ?? "").slice(0, 10);
