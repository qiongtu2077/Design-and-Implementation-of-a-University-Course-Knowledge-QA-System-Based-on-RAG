<script setup>
import { computed, ref } from "vue";
import { ArrowUpRight, Columns2, LoaderCircle, ScanSearch } from "lucide-vue-next";
import { inspectSource, s } from "../workspace";
import { loadChunks, readyVersions, runDebug } from "../features/diagnostics";
import { duration, pageRange } from "../lib/format";

const view = computed(() => s.chunkView);
const expanded = ref(new Set());
const selection = computed(() => s.debug.result?.selection);

/** 两侧共同覆盖的页码，用于按页对照切分边界。 */
const pages = computed(() => {
  const all = new Set();
  for (const side of [view.value.fixed, view.value.structure])
    for (const chunk of side?.chunks || []) for (let page = chunk.page_start; page <= chunk.page_end; page++) all.add(page);
  return [...all].sort((a, b) => a - b);
});

/** 按所选页过滤片段（0 表示全部）。 */
function filtered(side) {
  const chunks = side?.chunks || [];
  const page = Number(view.value.page);
  return page ? chunks.filter((chunk) => chunk.page_start <= page && chunk.page_end >= page) : chunks;
}

/** 展开或收起一个片段的全文。 */
function toggle(id) {
  const next = new Set(expanded.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  expanded.value = next;
}

const channels = [
  { key: "bm25", label: "BM25 关键词", score: "keyword_score", hint: "Lucene 非负 IDF" },
  { key: "vector", label: "BGE-M3 向量", score: "semantic_score", hint: "余弦相似度" },
  { key: "hybrid", label: "RRF 融合", score: "rrf_score", hint: "k = 60" },
];

/** 打开候选片段原文并高亮。 */
function open(candidate) {
  inspectSource(candidate);
}
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">RETRIEVAL DIAGNOSTICS</div>
      <h2>检索诊断<span class="tiny-badge">不调用生成模型</span></h2>
      <p>同屏对比固定分块与结构分块的切分边界，并查看同一问题在三路检索中的得分与名次。</p>
    </div>
  </div>

  <section class="panel debug-panel">
    <div class="section-mini-heading"><h3><ScanSearch :size="16" /> 三路检索打分</h3></div>
    <form class="debug-form" @submit.prevent="runDebug">
      <input v-model="s.debug.question" maxlength="1000" placeholder="输入一个课程问题，例如：TCP 如何保证可靠传输？" aria-label="诊断问题" />
      <select v-model="s.debug.strategy" aria-label="分块方式" @change="s.debug.result = null; s.debug.enhanced = false">
        <option value="structure">结构感知分块</option>
        <option value="fixed">固定长度分块</option>
      </select>
      <select v-model.number="s.debug.top_k" aria-label="返回条数">
        <option v-for="k in [3, 5, 10]" :key="k" :value="k">Top {{ k }}</option>
      </select>
      <button class="primary" :disabled="s.debug.busy || s.debug.question.trim().length < 2">
        <LoaderCircle v-if="s.debug.busy" :size="15" class="spin" /><ScanSearch v-else :size="15" /> 诊断
      </button>
    </form>
    <label v-if="s.system.evidence_study?.enabled && s.debug.strategy === 'structure'" class="selection-option">
      <input type="checkbox" v-model="s.debug.enhanced" :disabled="s.debug.busy" @change="s.debug.result = null" /> 同时预览证据筛选过程
    </label>
    <template v-if="s.debug.result">
      <p class="panel-note">
        候选池 {{ s.debug.result.chunk_count }} 个片段 · 耗时 {{ duration(s.debug.result.elapsed_ms) }} ·
        名次一栏依次为 BM25 / 向量 / 融合中的位置（— 表示未进入该路前 20）
      </p>
      <div class="debug-columns">
        <section v-for="channel in channels" :key="channel.key" class="debug-column">
          <h4>{{ channel.label }}<small>{{ channel.hint }}</small></h4>
          <button v-for="candidate in s.debug.result[channel.key]" :key="candidate.id" class="debug-card" @click="open(candidate)">
            <div>
              <span class="evidence-number">{{ candidate.rank }}</span><strong>{{ candidate.document_name }}</strong><ArrowUpRight :size="13" />
            </div>
            <small class="source-location">v{{ candidate.version }} · {{ pageRange(candidate) }}{{ candidate.heading ? ` · ${candidate.heading}` : "" }}</small>
            <dl class="score-line">
              <div :class="{ lead: channel.key === 'bm25' }"><dt>BM25</dt><dd>{{ candidate.keyword_score.toFixed(3) }}</dd></div>
              <div :class="{ lead: channel.key === 'vector' }"><dt>向量</dt><dd>{{ candidate.vector_rank ? candidate.semantic_score.toFixed(3) : '未召回' }}</dd></div>
              <div :class="{ lead: channel.key === 'hybrid' }"><dt>RRF</dt><dd>{{ candidate.rrf_score.toFixed(4) }}</dd></div>
            </dl>
            <small class="rank-line"
              >名次 {{ candidate.bm25_rank ?? "—" }} / {{ candidate.vector_rank ?? "—" }} / {{ candidate.hybrid_rank ?? "—" }}</small
            >
            <p>{{ candidate.text }}</p>
          </button>
          <p v-if="!s.debug.result[channel.key].length" class="empty-compact">无候选</p>
        </section>
      </div>
      <section v-if="selection" class="selection-review">
        <div class="section-mini-heading"><h3>证据筛选</h3><span>{{ selection.characters }} / {{ selection.budget }} 字符</span></div>
        <p class="panel-note">重复 {{ selection.repeated }} 条 · {{ selection.parts.fallback || selection.parts.aspects.join("、") }}</p>
        <details v-for="item in selection.decisions" :key="item.id">
          <summary>
            融合第 {{ item.rank }} 名 · {{ item.selected ? '入选 [' + item.selected + ']' : '未选' }} · {{ item.reason }}
            <span v-if="item.additions.length"> · {{ item.additions.join('，') }}</span>
          </summary>
          <button type="button" class="debug-card" @click="open(selection.candidates[item.rank - 1])">
            <strong>{{ selection.candidates[item.rank - 1].document_name }} · {{ pageRange(selection.candidates[item.rank - 1]) }}</strong>
            <p>{{ selection.candidates[item.rank - 1].text }}</p>
          </button>
        </details>
      </section>
    </template>
  </section>

  <section class="panel chunk-panel">
    <div class="section-mini-heading">
      <h3><Columns2 :size="16" /> 分块对比</h3>
      <div class="chunk-controls">
        <select :value="view.versionId" aria-label="选择资料版本" @change="loadChunks($event.target.value)">
          <option value="">选择资料</option>
          <option v-for="item in readyVersions" :key="item.document_id" :value="item.version_id || ''" :disabled="!item.version_id">
            {{ item.name }} · v{{ item.version }}{{ item.version_id ? "" : "（新版本处理中，可在资料详情中对比）" }}
          </option>
        </select>
        <select v-model.number="view.page" aria-label="按页筛选" :disabled="!pages.length">
          <option :value="0">全部页面</option>
          <option v-for="page in pages" :key="page" :value="page">第 {{ page }} 页</option>
        </select>
      </div>
    </div>
    <p v-if="view.busy" class="muted"><LoaderCircle :size="14" class="spin" /> 正在读取片段…</p>
    <div v-else-if="view.fixed && view.structure" class="chunk-columns">
      <section v-for="side in [view.fixed, view.structure]" :key="side.strategy" class="chunk-column">
        <header>
          <h4>{{ side.strategy === "fixed" ? "固定长度分块" : "结构感知分块" }}</h4>
          <p>
            {{ side.count }} 个片段 · 平均 {{ side.mean_length }} 字 · 跨页 {{ side.cross_page }} · 带章节标题
            {{ side.with_heading }}
          </p>
        </header>
        <article
          v-for="chunk in filtered(side)"
          :key="chunk.id"
          class="chunk-card"
          :class="{ open: expanded.has(chunk.id), cross: chunk.page_end > chunk.page_start }"
          @click="toggle(chunk.id)"
        >
          <div class="chunk-meta">
            <b>#{{ chunk.seq }}</b><span>{{ pageRange(chunk) }}</span><span>{{ chunk.char_len }} 字</span>
            <span v-if="chunk.page_end > chunk.page_start" class="tiny-badge">跨页合并</span>
          </div>
          <strong v-if="chunk.heading" class="chunk-heading">{{ chunk.heading }}</strong>
          <p>{{ chunk.text }}</p>
        </article>
        <p v-if="!filtered(side).length" class="empty-compact">该页没有片段</p>
      </section>
    </div>
    <p v-else class="empty-compact">选择一份已发布的资料，左右对照两种分块的切分结果。</p>
  </section>
</template>

<style scoped>
.selection-option, .selection-review { display: block; margin-top: 16px; }
.selection-review details { padding: 10px 0; border-top: 1px solid var(--line); }
.selection-review summary { cursor: pointer; line-height: 1.7; overflow-wrap: anywhere; }
.selection-review .debug-card { width: 100%; margin-top: 8px; }
</style>
