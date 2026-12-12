<script setup>
import { computed } from "vue";
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  BookMarked,
  Check,
  CircleCheck,
  CircleX,
  ClipboardCheck,
  LoaderCircle,
  NotebookPen,
  Sparkles,
  Trash2,
  TriangleAlert,
} from "lucide-vue-next";
import { course, inspectSource, isTeacher, navigate, openModal, s } from "../workspace";
import {
  TYPE_ORDER,
  answeredCount,
  choose,
  closeQuiz,
  generateQuiz,
  mixTotal,
  openQuiz,
  toggleType,
  togglePoint,
} from "../features/quiz";
import MeterBar from "../components/charts/MeterBar.vue";
import { QUESTION_TYPES, STATUSES, date, pageRange, percent, score } from "../lib/format";

const LETTERS = "ABCD";
const quiz = computed(() => s.quiz);
const revealed = computed(() => quiz.value?.status === "graded");
/** 教师从班级学情下钻查看学生答卷：只读，可核对原文。 */
const readOnly = computed(() => !!quiz.value && quiz.value.user_id !== s.user?.id);
const answering = computed(() => quiz.value?.status === "in_progress" && !readOnly.value);
const canGenerate = computed(() => {
  const form = s.quizForm;
  const topicOk = form.points.length > 0 || form.custom.trim().length > 0;
  const countOk = form.mix && form.types.length > 1 ? mixTotal.value >= 1 && mixTotal.value <= 20 : form.count >= 1 && form.count <= 20;
  return topicOk && countOk && !s.quizBusy && !s.quizzes.some((item) => item.status === "generating");
});

/** 题目判分结果的标签。 */
function verdict(item) {
  if (item.is_correct === 2) return { label: "正确", tone: "good", icon: CircleCheck };
  if (item.is_correct === 1) return { label: "部分正确", tone: "partial", icon: TriangleAlert };
  return { label: "错误", tone: "bad", icon: CircleX };
}

/** 选择题选项的展示状态。 */
function optionState(item, letter) {
  const submitted = Array.isArray(item.student_answer) && item.student_answer.includes(letter);
  const chosen = readOnly.value ? submitted : (s.quizAnswers[item.id] || []).includes(letter) || submitted;
  if (!revealed.value) return chosen ? "chosen" : "";
  const correct = item.correct_answer.includes(letter);
  if (correct) return chosen ? "correct chosen" : "correct";
  return chosen ? "wrong chosen" : "";
}

/** 主观题逐条采分点判定（旧记录没有逐条判定时，按答出 / 遗漏两组列出）。 */
function pointRows(item) {
  const feedback = item.ai_feedback || {};
  if (Array.isArray(feedback.judgements) && Array.isArray(item.scoring_points))
    return item.scoring_points.map((text, index) => ({
      text,
      hit: !!feedback.judgements[index]?.hit,
      quote: feedback.judgements[index]?.hit ? feedback.judgements[index].quote : "",
    }));
  return [
    ...(feedback.hit_points || []).map((text) => ({ text, hit: true, quote: "" })),
    ...(feedback.missing_points || []).map((text) => ({ text, hit: false, quote: "" })),
  ];
}

/** 打开题目绑定的课件原文。 */
function openEvidence(item) {
  const source = item.source_evidence;
  if (source?.version_id) inspectSource(source);
}
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">SMART PRACTICE</div>
      <h2>智能刷题<span class="tiny-badge">题目均出自课件原文</span></h2>
      <p>选择薄弱知识点，基于课程资料生成练习；客观题即时判分，主观题由本地模型按采分点批改。</p>
    </div>
    <button v-if="quiz && readOnly" class="secondary small" @click="closeQuiz(); navigate('classes')">
      <ArrowLeft :size="15" /> 返回班级学情
    </button>
    <button v-else-if="quiz" class="secondary small" @click="closeQuiz()"><ArrowLeft :size="15" /> 返回出题</button>
    <span v-else-if="course?.my_class" class="quiet-text"><BookMarked :size="15" /> 成绩计入 {{ course.my_class.class_name }}</span>
    <button v-else-if="!isTeacher" class="secondary small" @click="navigate('classes')">加入班级 <ArrowRight :size="14" /></button>
  </div>

  <!-- 出题面板 -->
  <div v-if="!quiz" class="quiz-setup">
    <section class="panel quiz-points">
      <div class="section-mini-heading">
        <h3>1. 选择知识点 <span class="count-label">已选 {{ s.quizForm.points.length }} / 10</span></h3>
        <button v-if="s.quizForm.points.length" @click="s.quizForm.points = []">清空</button>
      </div>
      <p class="panel-note">知识点来自当前已发布资料的章节标题，按资料与页码排列。</p>
      <div v-if="!s.knowledgeTree.length" class="empty-compact">课程暂无可出题的章节，请等待教师上传并发布资料。</div>
      <details v-for="(group, index) in s.knowledgeTree" :key="group.document_name" class="point-group" :open="index === 0">
        <summary>
          <strong>{{ group.document_name }}</strong><small>{{ group.points.length }} 个知识点</small>
        </summary>
        <div class="point-list">
          <button
            v-for="point in group.points"
            :key="point.heading"
            type="button"
            class="point-chip"
            :class="{ selected: s.quizForm.points.includes(point.heading) }"
            :aria-pressed="s.quizForm.points.includes(point.heading)"
            @click="togglePoint(point.heading)"
          >
            <Check v-if="s.quizForm.points.includes(point.heading)" :size="12" />{{ point.heading
            }}<small>p.{{ point.page }}</small>
          </button>
        </div>
      </details>
      <label class="custom-topic"
        >或填写薄弱主题<input
          v-model="s.quizForm.custom"
          maxlength="200"
          placeholder="例如：TCP 拥塞控制与流量控制的区别"
      /></label>
    </section>

    <section class="panel quiz-config">
      <h3>2. 题型与数量</h3>
      <div class="type-grid">
        <button
          v-for="type in TYPE_ORDER"
          :key="type"
          type="button"
          class="type-card"
          :class="{ selected: s.quizForm.types.includes(type) }"
          :aria-pressed="s.quizForm.types.includes(type)"
          @click="toggleType(type)"
        >
          <strong>{{ QUESTION_TYPES[type] }}</strong>
          <small>{{ { single_choice: "5 分 · 即时判分", multiple_choice: "5 分 · 漏选得一半", short_answer: "10 分 · 按采分点", essay: "15 分 · 综合论述" }[type] }}</small>
        </button>
      </div>
      <label v-if="s.quizForm.types.length > 1" class="checkbox-label mix-toggle"
        ><input v-model="s.quizForm.mix" type="checkbox" /><span>自定义各题型数量</span></label
      >
      <div v-if="s.quizForm.mix && s.quizForm.types.length > 1" class="mix-grid">
        <label v-for="type in s.quizForm.types" :key="type"
          >{{ QUESTION_TYPES[type] }}<input v-model.number="s.quizForm.typeCounts[type]" type="number" min="0" max="20"
        /></label>
        <p class="panel-note">合计 {{ mixTotal }} 题（1–20）</p>
      </div>
      <label v-else class="count-field"
        >题目数量<input v-model.number="s.quizForm.count" type="number" min="1" max="20"
      /><small>多种题型时平均分配。选择题会逐题复核，题量越大，等待时间越长。</small></label>
      <button class="primary full-width" :disabled="!canGenerate" @click="generateQuiz">
        <LoaderCircle v-if="s.quizBusy" :size="16" class="spin" /><Sparkles v-else :size="16" /> 基于课件生成练习
      </button>
      <p class="panel-note">每题附课件依据。重复题和未通过校验的题目会重新生成，合格题目不足时会显示实际题数。</p>
    </section>

    <section class="panel quiz-history">
      <div class="section-mini-heading">
        <h3>练习记录 <span class="count-label">{{ s.quizzes.length }}</span></h3>
      </div>
      <div v-if="!s.quizzes.length" class="empty-compact">还没有练习记录。</div>
      <div v-for="item in s.quizzes" :key="item.id" class="quiz-row">
        <button class="quiz-open" @click="openQuiz(item.id)">
          <strong>{{ item.topic }}</strong>
          <small
            >{{ date(item.created_at) }} · {{ item.question_count }} 题 ·
            {{ item.question_types.map((type) => QUESTION_TYPES[type]).join(" / ") }}</small
          >
        </button>
        <span class="status-pill" :class="{ graded: 'ready', in_progress: 'queued', failed: 'failed', generating: 'running', grading: 'running' }[item.status]">
          <LoaderCircle v-if="['generating', 'grading'].includes(item.status)" :size="11" class="spin" />{{
            STATUSES[item.status]
          }}</span
        >
        <span v-if="item.status === 'graded'" class="quiz-score tabular">{{ score(item.total_score) }} / {{ score(item.max_score) }}</span>
        <button
          class="icon-button"
          aria-label="删除练习"
          title="删除练习"
          :disabled="['generating', 'grading'].includes(item.status)"
          @click="openModal('quiz-delete', item)"
        >
          <Trash2 :size="14" />
        </button>
      </div>
    </section>
  </div>

  <!-- 生成中 -->
  <section v-else-if="quiz.status === 'generating'" class="panel quiz-progress">
    <LoaderCircle class="spin" :size="22" />
    <div>
      <strong>正在基于课件出题：{{ quiz.topic }}</strong>
      <p>正在核对课件依据并排除重复题。选择题还会打乱选项，重新作答复核。</p>
      <MeterBar :current="quiz.progress_current" :total="quiz.progress_total" :label="`已通过校验 ${quiz.progress_current} / ${quiz.progress_total} 题`" />
    </div>
  </section>

  <section v-else-if="quiz.status === 'failed'" class="panel">
    <p class="inline-error">出题失败：{{ quiz.error }}</p>
    <button class="secondary small" @click="closeQuiz()"><ArrowLeft :size="14" /> 返回重新出题</button>
  </section>

  <!-- 试卷 -->
  <template v-else>
    <section class="quiz-summary panel">
      <div>
        <span class="small-label"
          >{{ readOnly ? `${quiz.student_name} 的练习 · ` : "" }}{{ date(quiz.created_at) }} · {{ quiz.items.length }} 题</span
        >
        <h3>{{ quiz.topic }}</h3>
        <p v-for="note in quiz.config.notes" :key="note" class="panel-note">{{ note }}</p>
        <p v-if="quiz.error" class="panel-note">{{ quiz.error }}</p>
      </div>
      <div v-if="revealed" class="quiz-result">
        <strong>{{ score(quiz.total_score) }}<small> / {{ score(quiz.max_score) }}</small></strong>
        <span>得分率 {{ percent(quiz.accuracy) }}</span>
      </div>
      <div v-else-if="quiz.status === 'grading'" class="quiz-result grading">
        <LoaderCircle class="spin" :size="18" /><span>客观题已判分，主观题批改中…</span>
      </div>
      <div v-else-if="readOnly" class="quiz-result">
        <span>学生尚未交卷</span>
      </div>
      <div v-else class="quiz-result">
        <strong>{{ answeredCount }}<small> / {{ quiz.items.length }}</small></strong><span>已作答</span>
      </div>
    </section>

    <article v-for="item in quiz.items" :key="item.id" class="panel quiz-item" :class="revealed ? verdict(item).tone : ''">
      <header>
        <span class="quiz-index">{{ item.seq }}</span>
        <span class="tiny-badge">{{ QUESTION_TYPES[item.question_type] }} · {{ score(item.max_score) }} 分</span>
        <span class="quiz-point">{{ item.knowledge_point }}</span>
        <span v-if="revealed" class="verdict" :class="verdict(item).tone"
          ><component :is="verdict(item).icon" :size="14" />{{ verdict(item).label }} · {{ score(item.score) }} 分</span
        >
      </header>
      <p v-if="item.question_type === 'single_choice' && item.prompt.includes('（　　）')" class="panel-note">
        请选择与课件原文一致的选项，补全句子。
      </p>
      <p class="quiz-prompt">{{ item.prompt }}</p>
      <div v-if="item.question_type.endsWith('choice')" class="option-list">
        <button
          v-for="(option, index) in item.options"
          :key="index"
          type="button"
          class="option"
          :class="optionState(item, LETTERS[index])"
          :disabled="!answering"
          :aria-pressed="optionState(item, LETTERS[index]).includes('chosen')"
          @click="choose(item, LETTERS[index])"
        >
          <b>{{ LETTERS[index] }}</b><span>{{ option }}</span>
        </button>
        <small v-if="item.question_type === 'multiple_choice' && answering" class="panel-note">多选题：全部选对得满分，漏选得一半，错选不得分。</small>
      </div>
      <textarea
        v-else-if="answering"
        v-model="s.quizAnswers[item.id]"
        rows="4"
        maxlength="2000"
        :placeholder="item.question_type === 'essay' ? '分点论述，结合课件中的概念与例子' : '用自己的话写出要点'"
      ></textarea>
      <blockquote v-else class="student-answer">
        <small>{{ readOnly ? "学生作答" : "你的作答" }}</small>{{ item.student_answer || "（未作答）" }}
      </blockquote>

      <div v-if="revealed" class="quiz-explain">
        <p v-if="item.question_type.endsWith('choice')">
          <strong>正确答案：</strong>{{ [].concat(item.correct_answer).join("、") }}
        </p>
        <template v-else>
          <p><strong>参考答案：</strong>{{ Array.isArray(item.correct_answer) ? item.correct_answer.join("") : item.correct_answer }}</p>
          <div v-if="item.ai_feedback" class="grading-points">
            <p>
              <strong>采分点判定</strong>（答出 {{ pointRows(item).filter((row) => row.hit).length }} /
              {{ pointRows(item).length }}）
            </p>
            <ul>
              <li v-for="row in pointRows(item)" :key="row.text" :class="row.hit ? 'hit' : 'miss'">
                <CircleCheck v-if="row.hit" :size="13" /><CircleX v-else :size="13" />
                <span
                  >{{ row.text
                  }}<small v-if="row.quote">{{ readOnly ? "学生原话" : "你的原话" }}：“{{ row.quote }}”</small></span
                >
              </li>
            </ul>
            <p><strong>批改解析：</strong>{{ item.ai_feedback.analysis }}</p>
            <small class="panel-note">{{
              item.ai_feedback.method || "主观题由本地模型依据采分点与课件原文批改，仅供学习参考。"
            }}（AI 批改，仅供学习参考）</small>
          </div>
        </template>
        <p><strong>解析：</strong>{{ item.explanation }}</p>
      </div>
      <footer v-if="item.source_evidence">
        <button v-if="(revealed || readOnly) && item.source_evidence.version_id" class="text-button" @click="openEvidence(item)">
          <ArrowUpRight :size="13" /> 核对课件原文 · {{ item.source_evidence.document_name }} · {{ pageRange(item.source_evidence) }}
        </button>
        <span v-else class="panel-note">出题依据：{{ item.source_evidence.document_name }}{{ item.source_evidence.heading ? ` · ${item.source_evidence.heading}` : "" }}（交卷后可查看原文）</span>
      </footer>
    </article>

    <div v-if="answering" class="quiz-submit">
      <span>已作答 {{ answeredCount }} / {{ quiz.items.length }} 题</span>
      <button class="primary" :disabled="s.quizBusy" @click="openModal('quiz-submit')">
        <ClipboardCheck :size="16" /> 交卷并批改
      </button>
    </div>
  </template>

  <div v-if="!quiz && !s.knowledgeTree.length && !s.quizzes.length" class="empty-state large">
    <NotebookPen :size="34" />
    <h3>练习从课件开始</h3>
    <p>课程发布资料后，即可按章节知识点生成练习。</p>
  </div>
</template>
