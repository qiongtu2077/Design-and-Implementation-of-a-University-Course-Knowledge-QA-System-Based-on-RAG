<script setup>
import { computed, ref } from "vue";
import { CircleHelp, Download, FileText, Filter, FlaskConical, Layers, LoaderCircle, Trash2, Upload } from "lucide-vue-next";
import { download, openModal, s } from "../workspace";
import {
  applyFilter,
  currentExperiment,
  importDataset,
  importScores,
  loadComparison,
  saveScore,
  selectExperiment,
  selectItem,
  selectedItem,
  startExperiment,
  visibleItems,
} from "../features/experiments";
import GroupedBars from "../components/charts/GroupedBars.vue";
import MeterBar from "../components/charts/MeterBar.vue";
import { GROUP_COLORS } from "../lib/palette";
import { STATUSES, date, decimal, duration, percent } from "../lib/format";
import { markdown } from "../lib/markdown";

const datasetInput = ref(null);
const scoreInput = ref(null);
const run = computed(() => currentExperiment.value);
const result = computed(() => s.experimentDetail?.id === run.value?.id ? s.experimentDetail.result : run.value?.result || {});
const groups = computed(() => result.value.groups || []);
const direct = computed(() => result.value.direct_summary);
const generated = computed(() => groups.value.some((group) => group.mean_generation_ms != null));
const original = computed(() => [
  { key: "fixed_vector", label: "固定分块 + 向量", note: "基础 RAG" },
  { key: "structure_vector", label: "结构分块 + 向量", note: "比较分块方式" },
  { key: "structure_bm25", label: "结构分块 + BM25", note: "比较关键词与语义" },
  { key: "structure_hybrid", label: "结构分块 + 融合", note: "比较 RRF 融合" },
  ...(s.system.rerank?.enabled
    ? [{ key: "structure_hybrid_rerank", label: "融合 + 重排序", note: s.system.rerank.loaded ? "Cross-Encoder Top20→5" : "重排模型未加载" }]
    : []),
]);

/** 配置区预览即将运行的组，已完成的统计只从实验快照取值。 */
const planned = computed(() => {
  const study = s.system.evidence_study;
  if (!study?.enabled || s.studyProfile === "legacy") return original.value;
  if (s.studyProfile === "confirmation") {
    return [original.value[2], original.value[3], {key: study.stage, label: study.stages[study.stage], note: "冻结方案"},
      {key: "direct_baseline", label: "直接回答", note: "无课程证据"}];
  }
  return Object.entries(study.stages).slice(0, s.generateAnswers ? 6 : 3).map(([key, label], index) => ({
    key, label, note: ["同批候选", "排除严格重复", "补充遗漏方面", "只取完整原文", "允许部分回答", "原句编号核对"][index],
  }));
});

/** 组别序列：颜色跟随组别键。 */
const series = computed(() =>
  groups.value.map((group) => ({ key: group.key, label: group.label, color: GROUP_COLORS[group.key] || "#7d8a83" })),
);
const byKey = computed(() => Object.fromEntries(groups.value.map((group) => [group.key, group])));
const labels = computed(() => ({
  ...Object.fromEntries((result.value.group_plan || []).map((group) => [group.key, group.label])),
  ...Object.fromEntries(groups.value.map((group) => [group.key, group.label])),
  ...(direct.value ? { direct_baseline: "直接问答基线（无检索）" } : {}),
}));

/** 图一：两个检索指标并列。 */
const retrievalCategories = [
  { key: "hit_at_5", label: "Hit@5" },
  { key: "mrr", label: "MRR" },
];
const retrievalValue = (metric, group) => byKey.value[group]?.[metric] ?? null;
const metricFormat = (value, _group, metric) => (metric === "mrr" ? decimal(value) : percent(value));

/** 图二：分题型表现（可切换指标）。 */
const categoryMetrics = computed(() => [
  { key: "hit_at_5", label: "Hit@5" },
  { key: "mrr", label: "MRR" },
  ...(generated.value ? [{ key: "correctness_rate", label: "回答正确率" }] : []),
]);
const categoryNames = computed(() => [...new Set((result.value.categories || []).map((row) => row.category))]);
const categoryCategories = computed(() => categoryNames.value.map((name) => ({ key: name, label: name })));
const categoryValue = (category, group) =>
  (result.value.categories || []).find((row) => row.category === category && row.group === group)?.[s.categoryMetric] ?? null;
const categoryFormat = (value) => (s.categoryMetric === "mrr" ? decimal(value) : percent(value));

/** 图三：RAG 与直接问答（只在有生成结果时出现）。 */
const comparisonSeries = computed(() => [
  ...series.value,
  ...(direct.value ? [{ key: "direct_baseline", label: "直接问答（无检索）", color: GROUP_COLORS.direct_baseline }] : []),
]);
const comparisonCategories = [
  { key: "correctness_rate", label: "正确率" },
  { key: "correctness_full_rate", label: "满分率" },
  { key: "outside_refusal_rate", label: "资料外拒答率" },
];
const comparisonValue = (metric, group) =>
  (group === "direct_baseline" ? direct.value : byKey.value[group])?.[metric] ?? null;

const progressText = computed(() => {
  const item = run.value;
  if (!item) return "";
  return `${item.progress_stage || "排队中"}（${item.progress_current} / ${item.progress_total}）`;
});

/** 评分选项。 */
const levels = [
  { value: 2, label: "2 完全" },
  { value: 1, label: "1 部分" },
  { value: 0, label: "0 错误" },
];

/** 逐题列表行的状态摘要。 */
function itemStatus(item) {
  if (!item.generated) return item.sample.answerable ? (item.hit ? `命中 #${item.rank}` : "未命中") : "资料外";
  if (item.refused && !item.sample.answerable) return "已拒答";
  if (!item.review_pending) return "已评分";
  return "待评分";
}

/** 选择 CSV 后回导评分。 */
async function pickedScores(event) {
  const file = event.target.files[0];
  event.target.value = "";
  await importScores(file);
}

/** 选择标注 JSON。 */
async function pickedDataset(event) {
  const file = event.target.files[0];
  event.target.value = "";
  await importDataset(file);
}
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">RETRIEVAL LAB</div>
      <h2>对比实验</h2>
      <p>固定语料与问题集，观察分块、检索与重排带来的差异；回答质量由逐题评分得出。</p>
    </div>
    <span class="tiny-badge"><FlaskConical :size="13" /> 指标全部来自实际运行与评分</span>
  </div>

  <div class="experiment-groups" :class="{ five: planned.length === 5, six: planned.length === 6 }">
    <div v-for="(group, index) in planned" :key="group.key">
      <span>GROUP 0{{ index + 1 }}</span><i class="group-swatch" :style="{ background: GROUP_COLORS[group.key] }"></i
      ><Layers :size="23" /><strong>{{ group.label }}</strong><small>{{ group.note }}</small>
    </div>
  </div>

  <section class="panel experiment-config">
    <div class="section-mini-heading">
      <h3>实验配置</h3>
      <button @click="download('/dataset/demo', 'dataset-template.json')"><Download :size="14" /> 标注格式示例</button>
    </div>
    <div class="dataset-row">
      <span class="file-icon"><FileText :size="22" /></span>
      <div>
        <strong>{{ s.dataset?.name || "演示问答集（未导入时使用）" }}</strong>
        <p>
          {{
            s.dataset
              ? `${s.dataset.provenance} · ${s.dataset.samples?.length || 0} 题`
              : "内置演示标注仅用于验证流程；正式实验请导入独立标注的 JSON 数据集"
          }}
        </p>
      </div>
      <button class="secondary small" @click="datasetInput.click()"><Upload :size="13" /> 导入 JSON</button
      ><input ref="datasetInput" type="file" hidden accept=".json" @change="pickedDataset" />
    </div>
    <div class="experiment-options">
      <label v-if="s.system.evidence_study?.enabled">实验方案
        <select v-model="s.studyProfile" aria-label="实验方案" @change="s.generateAnswers = s.studyProfile !== 'legacy'">
          <option value="legacy">原实验</option>
          <option value="ablation">逐项对照</option>
          <option v-if="s.system.evidence_study.frozen" value="confirmation">冻结方案复验</option>
        </select>
      </label>
      <label
        >问题划分<select v-model="s.split">
          <option value="test">测试集</option>
          <option value="dev">开发集</option>
        </select></label
      ><label class="checkbox-label"
        ><input v-model="s.generateAnswers" type="checkbox" :disabled="s.studyProfile === 'confirmation'" /><span
          >{{ s.studyProfile === "ablation" ? "同时对比分项与原句回答" : "同时运行回答生成与直接问答基线" }}<small>将调用本地生成模型，完成后可逐题评分。</small></span
        ></label
      ><button
        class="primary"
        :disabled="s.experimentBusy || s.experiments.some((item) => item.status === 'running')"
        @click="startExperiment"
      >
        <LoaderCircle v-if="s.experimentBusy || s.experiments.some((item) => item.status === 'running')" :size="16" class="spin" /><FlaskConical
          v-else
          :size="16"
        />
        运行实验
      </button>
    </div>
  </section>

  <section v-if="run" class="panel experiment-result">
    <div class="section-mini-heading">
      <h3>
        实验记录 <span class="status-pill" :class="run.status">{{ STATUSES[run.status] }}</span>
      </h3>
      <div class="result-actions">
        <select :value="s.experimentId" aria-label="选择实验记录" class="experiment-history-select" @change="selectExperiment($event.target.value)">
          <option value="">最近一次实验</option>
          <option v-for="item in s.experiments" :key="item.id" :value="item.id">
            {{ date(item.created_at) }} · {{ item.name }} · {{ item.result.split || "" }}
          </option>
        </select>
        <button
          class="icon-button"
          aria-label="删除实验"
          title="删除实验记录"
          :disabled="run.status === 'running'"
          @click="openModal('experiment-delete', run)"
        >
          <Trash2 :size="15" />
        </button>
      </div>
    </div>
    <p v-if="run.error" class="inline-error">{{ run.error }}</p>
    <MeterBar v-if="run.status === 'running'" class="experiment-meter" :current="run.progress_current" :total="run.progress_total" :label="`正在评测：${progressText}`" />

    <dl v-if="result.dataset" class="provenance">
      <div><dt>数据集</dt><dd>{{ result.dataset }} · {{ result.split === "test" ? "测试集" : "开发集" }} {{ result.count }} 题</dd></div>
      <div><dt>标注来源</dt><dd>{{ result.provenance }}</dd></div>
      <div><dt>数据集 SHA256</dt><dd class="mono">{{ result.dataset_sha256 }}</dd></div>
      <div>
        <dt>语料版本</dt>
        <dd>
          <span v-for="doc in result.corpus || []" :key="doc[0]" class="corpus-chip" :title="`SHA256 ${doc[3]}`">{{ doc[1] }} v{{ doc[2] }}</span>
        </dd>
      </div>
      <div v-if="result.config">
        <dt>运行配置</dt>
        <dd>
          {{ result.config.embedding_model }} · {{ result.config.chat_model }} · 分块 {{ result.config.chunk_size }} / 重叠
          {{ result.config.chunk_overlap }} · Top {{ result.config.top_k }} · RRF k={{ result.config.rrf_k }}
          <template v-if="result.config.rerank?.enabled"> · 重排 {{ result.config.rerank.model }}（候选 {{ result.config.rerank.candidates }}）</template>
        </dd>
      </div>
      <div v-if="result.scoring?.gradable != null"><dt>评分来源</dt><dd>{{ result.scoring.provenance }}（{{ result.scoring.scored }} / {{ result.scoring.gradable }} 条已评）</dd></div>
    </dl>

    <template v-if="groups.length">
      <div class="result-table">
        <table>
          <thead>
            <tr>
              <th>实验方案</th>
              <th>Hit@5</th>
              <th>MRR</th>
              <th>平均检索耗时</th>
              <template v-if="generated">
                <th>正确性均分</th>
                <th>满分率</th>
                <th>引用支持率</th>
                <th>双满分</th>
                <th>资料外拒答率</th>
                <th>平均生成耗时</th>
                <th>平均 Token</th>
              </template>
            </tr>
          </thead>
          <tbody>
            <tr v-for="group in groups" :key="group.key">
              <td><i class="legend-dot" :style="{ background: GROUP_COLORS[group.key] }"></i>{{ group.label }}</td>
              <td class="tabular">{{ percent(group.hit_at_5) }}</td>
              <td class="tabular">{{ decimal(group.mrr) }}</td>
              <td class="tabular">{{ duration(group.mean_retrieval_ms) }}</td>
              <template v-if="generated">
                <td class="tabular">{{ group.correctness_mean == null ? "未评分" : `${decimal(group.correctness_mean, 2)} / 2（${group.scored_count} 题）` }}</td>
                <td class="tabular">{{ percent(group.correctness_full_rate) }}</td>
                <td class="tabular">{{ percent(group.citation_support_rate) }}</td>
                <td class="tabular">{{ group.joint_full_count == null ? "待评" : group.joint_full_count + " / " + group.answerable_count }}</td>
                <td class="tabular">{{ percent(group.outside_refusal_rate) }}</td>
                <td class="tabular">{{ duration(group.mean_generation_ms) }}</td>
                <td class="tabular">{{ group.mean_tokens == null ? "—" : Math.round(group.mean_tokens) }}</td>
              </template>
            </tr>
            <tr v-if="direct">
              <td><i class="legend-dot" :style="{ background: GROUP_COLORS.direct_baseline }"></i>{{ direct.label }}</td>
              <td>—</td>
              <td>—</td>
              <td>—</td>
              <td class="tabular">{{ direct.correctness_mean == null ? "未评分" : `${decimal(direct.correctness_mean, 2)} / 2（${direct.scored_count} 题）` }}</td>
              <td class="tabular">{{ percent(direct.correctness_full_rate) }}</td>
              <td>无引用</td>
              <td>—</td>
              <td class="tabular">{{ direct.outside_refusal_rate == null ? `未评定` : percent(direct.outside_refusal_rate) }}</td>
              <td class="tabular">{{ duration(direct.mean_generation_ms) }}</td>
              <td class="tabular">{{ direct.mean_tokens == null ? "—" : Math.round(direct.mean_tokens) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="chart-grid">
        <section>
          <h4>检索方案对比</h4>
          <p class="chart-note">仅统计可回答问题；Hit@5 为前 5 条命中标注页的比例，MRR 为首个相关片段名次倒数的均值。</p>
          <GroupedBars
            :categories="retrievalCategories"
            :series="series"
            :value="retrievalValue"
            :format="metricFormat"
            :tick-format="(value) => value.toFixed(2)"
            caption="各检索方案的 Hit@5 与 MRR"
          />
        </section>
        <section>
          <h4>
            分题型表现
            <select v-model="s.categoryMetric" aria-label="分题型指标">
              <option v-for="metric in categoryMetrics" :key="metric.key" :value="metric.key">{{ metric.label }}</option>
            </select>
          </h4>
          <p class="chart-note">资料外问题没有标注证据，不计入 Hit@5 / MRR。</p>
          <GroupedBars
            :categories="categoryCategories"
            :series="series"
            :value="categoryValue"
            :format="categoryFormat"
            :tick-format="(value) => (s.categoryMetric === 'mrr' ? value.toFixed(2) : `${Math.round(value * 100)}%`)"
            caption="不同题型下各检索方案的表现"
            empty-label="该题型暂无可计算样本"
          />
        </section>
        <section v-if="generated" class="wide">
          <h4>{{ direct ? "检索增强与直接问答" : "各方案回答质量" }}</h4>
          <p class="chart-note">得分率为正确性均分除以 2。资料外拒答率按系统拒答统计，直接问答由评分者判定。未评分的组别不显示柱形。</p>
          <GroupedBars
            :categories="comparisonCategories"
            :series="comparisonSeries"
            :value="comparisonValue"
            caption="RAG 各组与直接问答基线的正确率与资料外拒答率"
            empty-label="尚未评分"
          />
        </section>
      </div>
    </template>
    <p v-else class="muted">{{ run.status === "running" ? "正在运行，第一组完成后显示指标。" : "该实验没有可用结果。" }}</p>
  </section>

  <section v-if="run && s.experimentDetail" class="panel scoring-panel">
    <div class="section-mini-heading">
      <h3>逐题结果与评分</h3>
      <div class="result-actions">
        <button class="secondary small" @click="download(`/experiments/${run.id}/export`, `experiment-${run.id}.json`)">
          <Download :size="13" /> 完整 JSON</button
        ><button class="secondary small" @click="download(`/experiments/${run.id}/export?format=csv`, `scores-${run.id}.csv`)">
          <Download :size="13" /> 评分表 CSV</button
        ><button class="secondary small" :disabled="run.status !== 'completed' || s.scoreBusy" @click="scoreInput.click()">
          <Upload :size="13" /> 回导评分 CSV</button
        ><input ref="scoreInput" type="file" hidden accept=".csv" @change="pickedScores" />
      </div>
    </div>
    <div class="score-filters">
      <Filter :size="14" />
      <select v-model="s.experimentFilter.group" aria-label="按组别筛选" @change="applyFilter">
        <option value="">全部组别</option>
        <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
      </select>
      <select v-model="s.experimentFilter.category" aria-label="按题型筛选">
        <option value="">全部题型</option>
        <option v-for="name in categoryNames" :key="name" :value="name">{{ name }}</option>
      </select>
      <select v-model="s.experimentFilter.review" aria-label="按回答状态筛选">
        <option value="">全部状态</option><option value="partial">部分作答</option><option value="pending">评分未齐</option>
      </select>
      <label class="checkbox-label inline"><input v-model="s.experimentFilter.bad" type="checkbox" @change="applyFilter" /><span>只看失败案例</span></label>
      <input v-model="s.experimentFilter.search" class="score-search" placeholder="搜索题目或编号" aria-label="搜索题目" />
      <label class="scorer-field"
        >评分来源<input v-model="s.scorer" maxlength="100" :placeholder="`人工评分（${s.user.name}）`"
      /></label>
    </div>
    <p class="panel-note">
      失败案例：未命中、正确性或引用支持未满分、资料外问题未拒答。评分来源会随每条评分保存；由 AI 辅助评审时请如实填写（如“AI 评审（模型名）”），以便论文中区分。
    </p>
    <div class="scoring-layout">
      <ol class="score-list">
        <li v-for="item in visibleItems" :key="item.id">
          <button :class="{ active: item.id === s.selectedItemId, bad: item.bad }" @click="selectItem(item)">
            <i class="legend-dot" :style="{ background: GROUP_COLORS[item.group] }"></i>
            <span><strong>{{ item.sample.id }}</strong> {{ item.sample.question }}</span>
            <small>{{ item.sample.category }} · {{ itemStatus(item) }}</small>
          </button>
        </li>
        <li v-if="!visibleItems.length" class="empty-compact">没有符合条件的题目</li>
      </ol>
      <article v-if="selectedItem" class="score-detail">
        <header>
          <span class="tiny-badge">{{ labels[selectedItem.group] }}</span>
          <span class="tiny-badge" :class="{ amber: !selectedItem.sample.answerable }">{{ selectedItem.sample.category }}{{ selectedItem.sample.answerable ? "" : " · 资料外" }}</span>
          <span v-if="selectedItem.group !== 'direct_baseline'" class="tiny-badge">{{ selectedItem.hit ? `首个相关 #${selectedItem.rank}` : selectedItem.sample.answerable ? "前 5 未命中" : "无标注证据" }} · {{ duration(selectedItem.retrieval_ms) }}</span>
        </header>
        <h4>{{ selectedItem.sample.question }}</h4>
        <button type="button" class="secondary small" :disabled="s.experimentBusy || run.status === 'running' || s.experimentDetail.id !== run.id"
          @click="s.comparison ? s.comparison = null : loadComparison()">
          {{ s.comparison ? "收起同题对比" : "对照各组回答与模型输入" }}
        </button>
        <section v-if="s.comparison?.sample_id === selectedItem.sample_id" class="sample-comparison">
          <details v-for="entry in s.comparison.groups" :key="entry.id">
            <summary>{{ labels[entry.group] }} · {{ entry.refused ? "拒答" : entry.generated ? "已作答" : "仅检索" }}</summary>
            <p>{{ entry.answer }}</p>
            <p v-if="entry.trace?.fallback">回退原因 · {{ entry.trace.fallback }}</p>
            <p v-if="entry.trace?.repeated">去除 {{ entry.trace.repeated }} 个重复候选</p>
            <p v-if="entry.trace?.parts?.aspects">待答项 · {{ entry.trace.parts.aspects.join(' / ') }}</p>
            <div v-for="(message, index) in entry.messages" :key="index">
              <strong>{{ message.role === "system" ? "系统提示" : "模型输入" }}</strong><pre>{{ message.content }}</pre>
            </div>
            <p v-if="!entry.messages.length">本条记录没有发送回答请求或未保存输入。</p>
          </details>
        </section>
        <div class="reference-block">
          <p><strong>参考答案</strong>{{ selectedItem.sample.reference_answer || "（资料外问题，期望拒答）" }}</p>
          <p v-for="ref in selectedItem.sample.references" :key="ref.quote" class="reference-quote">
            <small>{{ ref.document_name }} · 第 {{ ref.page }} 页</small>“{{ ref.quote }}”
          </p>
        </div>
        <div v-if="selectedItem.generated" class="model-answer">
          <p class="small-label">
            模型回答 · {{ selectedItem.refused === true ? "系统拒答" : selectedItem.refused === false ? "已回答" : "直接问答" }} ·
            {{ duration(selectedItem.generation_ms) }} · {{ selectedItem.tokens }} tokens
          </p>
          <div class="markdown" v-html="markdown(selectedItem.answer)"></div>
        </div>
        <p v-else class="panel-note">本实验未运行回答生成，只统计检索指标。</p>
        <details v-if="selectedItem.retrieved?.length" class="retrieved-list">
          <summary>检索到的 {{ selectedItem.retrieved.length }} 个片段</summary>
          <div v-for="(hit, index) in selectedItem.retrieved" :key="hit.id" class="retrieved-item" :class="{ relevant: index + 1 === selectedItem.rank }">
            <small
              >#{{ index + 1 }} · {{ hit.document_name }} v{{ hit.version }} · 第 {{ hit.page_start }}{{ hit.page_end > hit.page_start ? `–${hit.page_end}` : "" }} 页 ·
              得分 {{ Number(hit.score).toFixed(4) }}<template v-if="hit.rerank_score != null"> · 重排 {{ Number(hit.rerank_score).toFixed(3) }}</template
              ><template v-if="index + 1 === selectedItem.rank"> · 首个相关</template></small
            >
            <p>{{ hit.text }}</p>
          </div>
        </details>
        <form v-if="selectedItem.generated && run.status === 'completed' && s.scoreDraft" class="score-form" @submit.prevent="saveScore(true)">
          <fieldset v-if="selectedItem.sample.answerable">
            <legend>回答正确性</legend>
            <label v-for="level in levels" :key="level.value" class="score-choice"
              ><input v-model="s.scoreDraft.human_correctness" type="radio" :value="level.value" />{{ level.label }}</label
            >
          </fieldset>
          <fieldset v-if="selectedItem.group !== 'direct_baseline' && selectedItem.refused === false">
            <legend>引用是否支持结论</legend>
            <label v-for="level in levels" :key="level.value" class="score-choice"
              ><input v-model="s.scoreDraft.human_citation_support" type="radio" :value="level.value" />{{ level.label }}</label
            >
          </fieldset>
          <fieldset v-if="selectedItem.group === 'direct_baseline' && !selectedItem.sample.answerable">
            <legend>直接问答是否拒答</legend>
            <label class="score-choice"><input v-model="s.scoreDraft.direct_refused" type="radio" :value="1" />1 已拒答</label>
            <label class="score-choice"><input v-model="s.scoreDraft.direct_refused" type="radio" :value="0" />0 未拒答</label>
          </fieldset>
          <label class="notes-field">评分备注<textarea v-model="s.scoreDraft.human_notes" rows="2" maxlength="2000" placeholder="例如：遗漏了第二个要点"></textarea></label>
          <p v-if="selectedItem.scored_at" class="panel-note">上次评分：{{ selectedItem.scored_by || "未署名" }} · {{ date(selectedItem.scored_at) }}</p>
          <div class="score-actions">
            <button type="button" class="secondary small" :disabled="s.scoreBusy" @click="saveScore(false)">保存</button>
            <button class="primary small" :disabled="s.scoreBusy">保存并下一题</button>
          </div>
        </form>
      </article>
    </div>
  </section>

  <div class="info-strip">
    <CircleHelp :size="19" />
    <p>
      引用编号有效只说明来源存在。回答正确性与引用是否支持结论需要分别评分；系统不会把自动指标写成教学效果结论，每条评分都记录评分来源。
    </p>
  </div>
</template>

<style scoped>
.sample-comparison { margin-block: 12px; }
.sample-comparison details { border-bottom: 1px solid var(--line); padding-block: 10px; }
.sample-comparison summary { cursor: pointer; color: var(--green-dark); }
.sample-comparison p, .sample-comparison pre { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; line-height: 1.75; }
.sample-comparison pre { background: var(--mint); padding: 12px; border-radius: 8px; }
.experiment-groups.six { grid-template-columns: repeat(auto-fit, minmax(138px, 1fr)); }
.experiment-options, .score-filters { flex-wrap: wrap; }
</style>
