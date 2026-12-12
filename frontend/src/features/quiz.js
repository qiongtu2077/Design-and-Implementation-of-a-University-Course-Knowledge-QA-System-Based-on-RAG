import { computed } from "vue";
import { api, fail, notify, onCourseChange, onPoll, onReset, onTab, s } from "../workspace";

/** 智能刷题状态：知识点树、出题表单、当前试卷与作答草稿、历史练习。 */
Object.assign(s, {
  knowledgeTree: [],
  quizzes: [],
  quiz: null,
  quizAnswers: {},
  quizBusy: false,
  quizForm: {
    points: [],
    custom: "",
    types: ["single_choice"],
    count: 5,
    mix: false,
    typeCounts: { single_choice: 3, multiple_choice: 2, short_answer: 0, essay: 0 },
  },
});

export const TYPE_ORDER = ["single_choice", "multiple_choice", "short_answer", "essay"];

/** 自定义配比的合计题量。 */
export const mixTotal = computed(() =>
  s.quizForm.types.reduce((sum, type) => sum + (Number(s.quizForm.typeCounts[type]) || 0), 0),
);

/** 当前试卷已作答题数。 */
export const answeredCount = computed(() => {
  if (!s.quiz) return 0;
  return s.quiz.items.filter((item) => {
    const value = s.quizAnswers[item.id];
    return Array.isArray(value) ? value.length : (value || "").trim();
  }).length;
});

/** 读取知识点树与本人练习记录。 */
export async function loadQuizData() {
  if (!s.courseId) return;
  const id = s.courseId;
  const [tree, quizzes] = await Promise.all([
    api(`/courses/${id}/knowledge-points`),
    api(`/quizzes?course_id=${id}`),
  ]);
  if (id !== s.courseId) return;
  s.knowledgeTree = tree;
  s.quizzes = quizzes;
}

/** 勾选或取消一个知识点（最多 10 个）。 */
export function togglePoint(heading) {
  const points = s.quizForm.points;
  const index = points.indexOf(heading);
  if (index >= 0) points.splice(index, 1);
  else if (points.length < 10) points.push(heading);
  else notify("每次最多选择 10 个知识点");
}

/** 切换题型；至少保留一种。 */
export function toggleType(type) {
  const types = s.quizForm.types;
  const index = types.indexOf(type);
  if (index >= 0) {
    if (types.length > 1) types.splice(index, 1);
  } else types.push(type);
  s.quizForm.types = TYPE_ORDER.filter((item) => types.includes(item));
}

/** 提交出题请求，后台分批生成，前端轮询进度。 */
export async function generateQuiz() {
  const form = s.quizForm;
  const count = form.mix && form.types.length > 1 ? mixTotal.value : Number(form.count);
  const body = {
    course_id: s.courseId,
    knowledge_points: form.points,
    custom_topic: form.custom.trim(),
    question_types: form.types,
    count,
  };
  if (form.mix && form.types.length > 1)
    body.type_counts = Object.fromEntries(
      form.types.map((type) => [type, Number(form.typeCounts[type]) || 0]),
    );
  s.quizBusy = true;
  s.error = "";
  try {
    const created = await api("/quizzes/generate", {
      method: "POST",
      body: JSON.stringify(body),
    });
    await openQuiz(created.id);
    await loadQuizData();
    notify("正在基于课件出题，完成后即可作答");
  } catch (error) {
    fail(error);
  } finally {
    s.quizBusy = false;
  }
}

/** 打开一份练习；作答中的试卷保留本地草稿。 */
export async function openQuiz(id) {
  try {
    const quiz = await api(`/quizzes/${id}`);
    if (s.quiz?.id !== id) s.quizAnswers = {};
    s.quiz = quiz;
    for (const item of quiz.items)
      if (!(item.id in s.quizAnswers))
        s.quizAnswers[item.id] = item.question_type.endsWith("choice") ? [] : "";
  } catch (error) {
    fail(error);
  }
}

/** 选择题作答：单选替换，多选切换。 */
export function choose(item, letter) {
  if (s.quiz.status !== "in_progress" || s.quiz.user_id !== s.user?.id) return;
  const current = s.quizAnswers[item.id] || [];
  if (item.question_type === "single_choice") s.quizAnswers[item.id] = [letter];
  else
    s.quizAnswers[item.id] = current.includes(letter)
      ? current.filter((value) => value !== letter)
      : [...current, letter].sort();
}

/** 交卷：客观题即时判分，主观题转入后台批改。 */
export async function submitQuiz() {
  s.quizBusy = true;
  s.error = "";
  try {
    const answers = s.quiz.items.map((item) => ({
      item_id: item.id,
      answer: s.quizAnswers[item.id] ?? "",
    }));
    const result = await api(`/quizzes/${s.quiz.id}/submit`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    });
    s.modal = "";
    await openQuiz(s.quiz.id);
    await loadQuizData();
    notify(result.status === "graded" ? "已完成判分" : "客观题已判分，主观题正在批改");
  } catch (error) {
    fail(error);
  } finally {
    s.quizBusy = false;
  }
}

/** 删除一份练习记录。 */
export async function deleteQuiz() {
  const target = s.target;
  try {
    await api(`/quizzes/${target.id}`, { method: "DELETE" });
    s.modal = "";
    if (s.quiz?.id === target.id) s.quiz = null;
    await loadQuizData();
    notify("练习记录已删除");
  } catch (error) {
    fail(error);
  }
}

/** 回到出题面板。 */
export function closeQuiz() {
  s.quiz = null;
  s.quizAnswers = {};
}

onCourseChange(() => {
  s.quiz = null;
  s.quizAnswers = {};
  s.knowledgeTree = [];
  s.quizzes = [];
  s.quizForm.points = [];
});
onTab("quiz", loadQuizData);
onPoll(async () => {
  if (s.tab !== "quiz") return;
  if (s.quiz && ["generating", "grading"].includes(s.quiz.status)) {
    await openQuiz(s.quiz.id);
    if (!["generating", "grading"].includes(s.quiz.status)) await loadQuizData();
  } else if (s.quizzes.some((item) => ["generating", "grading"].includes(item.status)))
    await loadQuizData();
});
onReset(() => Object.assign(s, { quiz: null, quizzes: [], knowledgeTree: [], quizAnswers: {} }));
