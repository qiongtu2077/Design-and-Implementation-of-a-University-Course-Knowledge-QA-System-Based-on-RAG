/**
 * 图表配色。分类色按固定顺序分配给实验组别，颜色跟随组别而非排名；
 * 已用 dataviz 校验脚本验证（浅色背景 #ffffff）：相邻色盲 ΔE 最差 8.8、
 * 常规视觉 ΔE 最差 17.5，均过门槛；芥黄 #c99a1a 对比度 2.59:1，
 * 因此每张图都提供图例与表格视图作为补充通道。
 */
export const GROUP_COLORS = {
  fixed_vector: "#3a78c2",
  structure_vector: "#e0782f",
  structure_bm25: "#1f9a7a",
  structure_hybrid: "#c99a1a",
  structure_hybrid_rerank: "#8b5fd0",
  dedup: "#3a78c2",
  complement: "#1f9a7a",
  units: "#e0782f",
  aspects: "#8b5fd0",
  sentences: "#864c68",
  direct_baseline: "#d0577f",
};

/** 单序列量值柱的颜色（品牌绿，对白色背景 ≥3:1 已校验）与同色系浅色轨道。 */
export const SERIES_COLOR = "#2b8a6a";
export const TRACK_COLOR = "#e3efe8";

/** 状态色：只表示“薄弱/需关注”，且总与图标、文字标签同时出现。 */
export const STATUS_SERIOUS = "#c8553d";

/** 图表框架墨色：网格、基线与次要文字。 */
export const CHART_INK = {
  grid: "#e8ece6",
  baseline: "#c7cfc3",
  text: "#263b34",
  muted: "#7d8a83",
};
