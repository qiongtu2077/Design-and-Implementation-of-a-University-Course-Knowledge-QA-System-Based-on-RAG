/** 页面通用的时间、比例、页码与题型格式化。 */

export const STATUSES = {
  ready: "已就绪",
  processing: "处理中",
  queued: "等待处理",
  failed: "处理失败",
  pending: "待审核",
  resolved: "已处理",
  dismissed: "已说明",
  running: "运行中",
  completed: "已完成",
  generating: "出题中",
  in_progress: "待作答",
  grading: "批改中",
  graded: "已批改",
};

export const QUESTION_TYPES = {
  single_choice: "单选题",
  multiple_choice: "多选题",
  short_answer: "简答题",
  essay: "综合题",
};

export const STAGES = {
  retrieving: "正在课程资料中检索依据",
  generating: "正在依据证据组织回答",
  validating: "正在核验每条引用",
  failed: "本轮未完成",
};

export const PROCESS_STAGES = {
  parsing: "解析页面",
  embedding: "生成向量",
  done: "完成",
};

/** 月-日 时:分 的本地时间。 */
export function date(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** 比例显示为百分数；null 表示暂无数据。 */
export function percent(value, digits = 1) {
  return value == null ? "—" : `${(value * 100).toFixed(digits)}%`;
}

/** 0–1 分数保留三位小数。 */
export function decimal(value, digits = 3) {
  return value == null ? "—" : Number(value).toFixed(digits);
}

/** 毫秒耗时：一秒以上显示秒。 */
export function duration(ms) {
  if (ms == null) return "—";
  if (ms < 1) return "<1 ms";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} 秒` : `${Math.round(ms)} ms`;
}

/** 资料是否为幻灯片类（页码显示为“张”）。 */
export function isSlides(filename = "") {
  return /\.(pptx?|PPTX?)$/.test(filename);
}

/** 证据或片段的页码范围文字。 */
export function pageRange(item, filename = item?.filename) {
  if (!item) return "";
  const range =
    item.page_end > item.page_start
      ? `${item.page_start}–${item.page_end}`
      : `${item.page_start}`;
  return isSlides(filename) ? `幻灯片 ${range}` : `第 ${range} 页`;
}

/** 分数去掉多余的小数位。 */
export function score(value) {
  if (value == null) return "—";
  return Number.isInteger(value) ? `${value}` : Number(value).toFixed(1);
}
