import { computed } from "vue";
import { api, fail, navigate, onCourseChange, onReset, onTab, s } from "../workspace";

/** 检索诊断与分块对比状态。 */
Object.assign(s, {
  debug: { question: "", strategy: "structure", top_k: 5, result: null, busy: false, enhanced: false },
  chunkView: { versionId: "", fixed: null, structure: null, busy: false, page: 0 },
});

/** 可做分块对比的版本：每份资料当前已发布的版本。 */
export const readyVersions = computed(() =>
  s.documents
    .filter((item) => item.current_version > 0)
    .map((item) => ({
      document_id: item.id,
      name: item.name,
      version: item.current_version,
      version_id: item.status === "ready" && item.version === item.current_version ? item.version_id : null,
    })),
);

/** 读取同一版本两种策略的全部片段。 */
export async function loadChunks(versionId) {
  const view = s.chunkView;
  view.versionId = versionId;
  view.page = 0;
  if (!versionId) {
    view.fixed = view.structure = null;
    return;
  }
  view.busy = true;
  try {
    const [fixed, structure] = await Promise.all([
      api(`/versions/${versionId}/chunks?strategy=fixed`),
      api(`/versions/${versionId}/chunks?strategy=structure`),
    ]);
    if (view.versionId !== versionId) return;
    view.fixed = fixed;
    view.structure = structure;
  } catch (error) {
    fail(error);
  } finally {
    view.busy = false;
  }
}

/** 从资料详情跳到分块对比。 */
export async function compareVersion(versionId) {
  s.drawer = null;
  await navigate("diagnostics");
  await loadChunks(versionId);
}

/** 三路检索打分明细（不调用生成模型）。 */
export async function runDebug() {
  const debug = s.debug;
  if (debug.question.trim().length < 2) return;
  debug.busy = true;
  s.error = "";
  const course = s.courseId;
  const strategy = debug.strategy;
  const enhanced = debug.enhanced && strategy === "structure" && s.system.evidence_study?.enabled;
  try {
    const result = await api(`/courses/${course}/retrieve-debug`, {
      method: "POST",
      body: JSON.stringify({
        question: debug.question.trim(),
        strategy: debug.strategy,
        evidence_mode: enhanced ? "enhanced" : "legacy",
        top_k: Number(debug.top_k),
      }),
    });
    if (course === s.courseId && strategy === debug.strategy) debug.result = result;
  } catch (error) {
    fail(error);
  } finally {
    debug.busy = false;
  }
}

onCourseChange(() => {
  s.debug.result = null;
  s.debug.enhanced = false;
  Object.assign(s.chunkView, { versionId: "", fixed: null, structure: null });
});
onTab("diagnostics", async () => {
  // 进入页面时默认展示第一份可对比资料。
  if (!s.chunkView.versionId) {
    const first = readyVersions.value.find((item) => item.version_id);
    if (first) await loadChunks(first.version_id);
  }
});
onReset(() => {
  s.debug.result = null;
  s.chunkView.fixed = s.chunkView.structure = null;
});
