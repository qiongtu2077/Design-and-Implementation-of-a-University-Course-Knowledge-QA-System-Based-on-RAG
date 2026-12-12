<script setup>
import { computed } from "vue";
import { ArrowRight, MessageCircle } from "lucide-vue-next";
import { course, navigate, s } from "../workspace";
import RankedBars from "../components/charts/RankedBars.vue";
import StatTile from "../components/charts/StatTile.vue";
import TrendLine from "../components/charts/TrendLine.vue";
import { percent } from "../lib/format";

const overview = computed(() => s.overview);
const termRows = computed(() => {
  const terms = overview.value?.top_terms || [];
  const peak = Math.max(1, ...terms.map((term) => term.count));
  return terms.slice(0, 12).map((term) => ({
    key: term.term,
    label: term.term,
    value: term.count / peak,
    display: `${term.count} 次`,
  }));
});
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">TEACHING OVERVIEW</div>
      <h2>教学概览</h2>
      <p>{{ course?.name }} 的提问与练习概况，全部由数据库实时聚合。</p>
    </div>
  </div>
  <template v-if="overview">
    <div class="stat-row">
      <StatTile label="累计提问" :value="overview.question_count" :note="`${overview.asker_count} 位提问者 · ${overview.conversation_count} 个多轮对话`" />
      <StatTile label="拒答占比" :value="percent(overview.refusal_rate)" :note="`${overview.refused_count} 次因依据不足拒答`" />
      <StatTile label="待处理反馈" :value="overview.feedback.pending" :note="`累计 ${overview.feedback.total} 条 · 有帮助 ${overview.feedback.positive} / 需改进 ${overview.feedback.negative}`" />
      <StatTile
        label="已批改练习"
        :value="overview.quizzes.count"
        :note="overview.quizzes.average_accuracy == null ? `${overview.classes.classes} 个班级 · ${overview.classes.students} 名学生` : `平均得分率 ${percent(overview.quizzes.average_accuracy)}`"
      />
    </div>
    <div class="insight-grid">
      <section class="panel">
        <div class="section-mini-heading"><h3>近 14 天提问量</h3><span>按日（UTC）统计</span></div>
        <TrendLine :points="overview.trend" caption="近 14 天每日提问数" unit=" 次" />
      </section>
      <section class="panel">
        <div class="section-mini-heading"><h3>高频提问词</h3><span>去除停用词后的内容词</span></div>
        <RankedBars :rows="termRows" caption="高频提问词" empty-text="还没有学生提问" />
      </section>
    </div>
    <div class="insight-grid">
      <section class="panel">
        <div class="section-mini-heading"><h3>{{ overview.top_questions.some((item) => item.count > 1) ? "重复出现的问题" : "提问示例（暂无重复问题）" }}</h3></div>
        <ol class="top-questions">
          <li v-for="item in overview.top_questions" :key="item.question">
            <span>{{ item.question }}</span><b class="tabular">{{ item.count }} 次</b>
          </li>
        </ol>
        <p v-if="!overview.top_questions.length" class="empty-compact">还没有学生提问</p>
      </section>
      <section class="panel overview-side">
        <div class="section-mini-heading"><h3>知识库</h3></div>
        <dl class="mini-facts">
          <div><dt>已发布资料</dt><dd>{{ overview.documents.documents }} 份</dd></div>
          <div><dt>页面 / 幻灯片</dt><dd>{{ overview.documents.pages }}</dd></div>
          <div><dt>知识片段（两种分块）</dt><dd>{{ overview.documents.chunks }}</dd></div>
          <div><dt>授课班级</dt><dd>{{ overview.classes.classes }} 个 · {{ overview.classes.students }} 名学生</dd></div>
        </dl>
        <button v-if="overview.feedback.pending" class="secondary small" @click="navigate('feedback')">
          <MessageCircle :size="14" /> 处理 {{ overview.feedback.pending }} 条待审核反馈 <ArrowRight :size="14" />
        </button>
      </section>
    </div>
  </template>
  <p v-else class="muted">正在汇总…</p>
</template>
