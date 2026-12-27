import { computed } from "vue";
import {
  api,
  fail,
  loadCourse,
  notify,
  onCourseChange,
  onPoll,
  onReset,
  onTab,
  s,
  uploadForm,
} from "../workspace";

/** 对比实验状态：配置、选中的实验详情、逐题筛选与评分草稿。 */
Object.assign(s, {
  split: "test",
  generateAnswers: false,
  studyProfile: "legacy",
  comparison: null,
  dataset: null,
  experimentBusy: false,
  experimentId: "",
  experimentDetail: null,
  experimentFilter: { group: "", bad: false, category: "", search: "", review: "" },
  selectedItemId: "",
  scoreDraft: null,
  scorer: "",
  scoreBusy: false,
  categoryMetric: "hit_at_5",
});

/** 当前查看的实验：显式选择的，否则最近一次。 */
export const currentExperiment = computed(
  () =>
    s.experiments.find((item) => item.id === s.experimentId) ||
    s.experiments[0] ||
    null,
);

/** 逐题列表按题型与关键词在前端二次过滤。 */
export const visibleItems = computed(() => {
  const items = s.experimentDetail?.items || [];
  const { category, search } = s.experimentFilter;
  const keyword = search.trim().toLowerCase();
  return items.filter(
    (item) =>
      (!category || item.sample.category === category) &&
      (s.experimentFilter.review === "" || (s.experimentFilter.review === "partial" ? item.answer_status === "partial" : item.review_pending)) &&
      (!keyword ||
        item.sample.question.toLowerCase().includes(keyword) ||
        item.sample.id.toLowerCase().includes(keyword)),
  );
});

export const selectedItem = computed(
  () => visibleItems.value.find((item) => item.id === s.selectedItemId) || null,
);

/** 读取一次实验的逐题明细（按组别 / 失败案例在后端过滤）。 */
export async function loadExperimentDetail(id = currentExperiment.value?.id) {
  if (!id) {
    s.experimentDetail = null;
    return;
  }
  const { group, bad } = s.experimentFilter;
  const query = new URLSearchParams();
  if (group) query.set("group", group);
  if (bad) query.set("bad", "true");
  const detail = await api(`/experiments/${id}?${query}`);
  if (id !== currentExperiment.value?.id) return;
  s.experimentDetail = detail;
  if (!detail.items.some((item) => item.id === s.selectedItemId))
    selectItem(detail.items[0] || null);
}

/** 切换查看的实验记录。 */
export async function selectExperiment(id) {
  s.experimentFilter.group = "";
  s.comparison = null;
  s.experimentId = id;
  s.selectedItemId = "";
  try {
    await loadExperimentDetail(id || currentExperiment.value?.id);
  } catch (error) {
    fail(error);
  }
}

/** 应用组别 / 失败案例筛选。 */
export async function applyFilter() {
  try {
    await loadExperimentDetail();
  } catch (error) {
    fail(error);
  }
}

/** 选中一道题并准备评分草稿。 */
export function selectItem(item) {
  s.comparison = null;
  s.selectedItemId = item?.id || "";
  s.scoreDraft = item
    ? {
        human_correctness: item.human_correctness,
        human_citation_support: item.human_citation_support,
        direct_refused: item.direct_refused,
        human_notes: item.human_notes || "",
      }
    : null;
}

/** 按需读取同一题的实际输入，切换记录时忽略过期响应。 */
export async function loadComparison() {
  const id = s.experimentDetail.id;
  const itemId = s.selectedItemId;
  const sample = selectedItem.value.sample_id;
  try {
    const data = await api(`/experiments/${id}/comparison?sample_id=${encodeURIComponent(sample)}`);
    if (id === s.experimentDetail?.id && itemId === s.selectedItemId) s.comparison = data;
  } catch (error) {
    fail(error);
  }
}

/** 导入教师提供的 JSON 标注文件。 */
export async function importDataset(file) {
  if (!file) return;
  try {
    s.dataset = JSON.parse(await file.text());
    notify(`已导入：${s.dataset.name}（${s.dataset.samples?.length || 0} 题）`);
  } catch (error) {
    s.error = `标注文件读取失败：${error.message}`;
  }
}

/** 按服务能力启动原方案或受控实验，当前请求确定组别。 */
export async function startExperiment() {
  s.experimentBusy = true;
  s.comparison = null;
  s.selectedItemId = "";
  s.scoreDraft = null;
  s.error = "";
  try {
    const experiment = await api("/experiments", {
      method: "POST",
      body: JSON.stringify({
        course_id: s.courseId,
        split: s.split,
        generate_answers: s.generateAnswers,
        study_profile: s.system.evidence_study?.enabled ? s.studyProfile : "legacy",
        dataset: s.dataset,
      }),
    });
    s.experimentId = experiment.id;
    s.experimentFilter.group = "";
    s.comparison = null;
    s.experimentDetail = null;
    await loadCourse();
    notify(`实验已开始：${experiment.groups} 组检索方案`);
  } catch (error) {
    fail(error);
  } finally {
    s.experimentBusy = false;
  }
}

/** 保存当前题目的评分并重算聚合指标。 */
export async function saveScore(next = false) {
  const item = selectedItem.value;
  if (!item || !s.scoreDraft) return;
  s.scoreBusy = true;
  s.error = "";
  try {
    const draft = s.scoreDraft;
    const payload = { group: item.group, sample_id: item.sample.id, human_notes: draft.human_notes };
    if (item.group === "direct_baseline") {
      payload.human_correctness = item.sample.answerable ? draft.human_correctness : null;
      payload.direct_refused = item.sample.answerable ? null : draft.direct_refused;
    } else {
      payload.human_correctness = item.sample.answerable ? draft.human_correctness : null;
      payload.human_citation_support = item.refused === false ? draft.human_citation_support : null;
    }
    const result = await api(`/experiments/${s.experimentDetail.id}/scores`, {
      method: "PATCH",
      body: JSON.stringify({ items: [payload], scorer: s.scorer.trim() || null }),
    });
    Object.assign(item, {
      human_correctness: payload.human_correctness,
      human_citation_support: payload.human_citation_support,
      direct_refused: payload.direct_refused,
      human_notes: payload.human_notes,
      scored_at: new Date().toISOString(),
      scored_by: s.scorer.trim() || `人工评分（${s.user.name}）`,
    });
    const run = s.experiments.find((row) => row.id === s.experimentDetail.id);
    if (run) run.result = result;
    s.experimentDetail.result = result;
    item.review_pending = item.sample.answerable
      ? item.human_correctness == null || (item.refused === false && item.human_citation_support == null)
      : item.group === "direct_baseline" ? item.direct_refused == null : item.refused === false && item.human_citation_support == null;
    notify("评分已保存，聚合指标已重算");
    if (next) {
      const index = visibleItems.value.findIndex((row) => row.id === item.id);
      const following = visibleItems.value.slice(index + 1).find((row) => row.generated);
      if (following) selectItem(following);
    }
  } catch (error) {
    fail(error);
  } finally {
    s.scoreBusy = false;
  }
}

/** 回导离线评分 CSV（UTF-8 / GBK）。 */
export async function importScores(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  if (s.scorer.trim()) form.append("scorer", s.scorer.trim());
  s.scoreBusy = true;
  s.error = "";
  try {
    const result = await uploadForm(
      `/experiments/${s.experimentDetail.id}/import-scores`,
      form,
      () => {},
    );
    await loadCourse();
    await loadExperimentDetail(s.experimentDetail.id);
    notify(`已回导 ${result.updated} 条评分并重算指标`);
  } catch (error) {
    fail(error);
  } finally {
    s.scoreBusy = false;
  }
}

/** 删除已结束的实验。 */
export async function deleteExperiment() {
  try {
    await api(`/experiments/${s.target.id}`, { method: "DELETE" });
    s.modal = "";
    if (s.experimentId === s.target.id) s.experimentId = "";
    s.experimentDetail = null;
    await loadCourse();
    await loadExperimentDetail();
    notify("实验记录已删除");
  } catch (error) {
    fail(error);
  }
}

onCourseChange(() => {
  s.comparison = null;
  s.studyProfile = "legacy";
  Object.assign(s, { dataset: null, experimentId: "", experimentDetail: null, selectedItemId: "", scoreDraft: null });
});
onTab("experiments", () => loadExperimentDetail());
onPoll(async () => {
  // 运行中的实验每轮刷新逐题明细，完成后再取一次最终结果。
  const run = currentExperiment.value;
  if (s.tab !== "experiments" || !run) return;
  const detail = s.experimentDetail;
  if (run.status === "running" || (detail && detail.id === run.id && detail.status !== run.status))
    await loadExperimentDetail(run.id);
  else if (!detail || detail.id !== run.id) await loadExperimentDetail(run.id);
});
onReset(() => Object.assign(s, { experimentDetail: null, dataset: null, comparison: null, studyProfile: "legacy" }));
