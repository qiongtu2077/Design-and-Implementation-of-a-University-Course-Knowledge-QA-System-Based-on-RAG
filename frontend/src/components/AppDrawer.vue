<script setup>
import { computed, nextTick, ref, watch } from "vue";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  FileText,
  LoaderCircle,
  ScanText,
  Trash2,
  X,
} from "lucide-vue-next";
import { canManage, download, inspectSource, openModal, s } from "../workspace";
import { compareVersion } from "../features/diagnostics";
import MeterBar from "./charts/MeterBar.vue";
import { sourceRanges, segments } from "../lib/highlight";
import { PROCESS_STAGES, STATUSES, date, isSlides } from "../lib/format";

const textBox = ref(null);
const paging = ref(false);
const drawer = computed(() => s.drawer);

/** 证据覆盖范围内的页面才做高亮（翻到范围外只显示原文）。 */
const parts = computed(() => {
  const source = drawer.value;
  if (source?.type !== "source") return [];
  const ranges = source.snapshot ? [] : sourceRanges(source, source.evidence);
  return segments(source.text, ranges);
});
const highlighted = computed(() => parts.value.some((part) => part.mark));

/** 打开或翻页后把第一处高亮滚动到视野中央。 */
watch(
  () => [drawer.value?.version_id, drawer.value?.number, drawer.value?.evidence],
  async () => {
    await nextTick();
    textBox.value?.querySelector("mark")?.scrollIntoView({ block: "center", behavior: "smooth" });
  },
);

/** 翻到相邻页，保留触发打开的证据以便继续高亮。 */
async function turn(page) {
  if (page == null || paging.value) return;
  paging.value = true;
  await inspectSource(drawer.value.evidence || { version_id: drawer.value.version_id, page_start: page }, page);
  paging.value = false;
}

/** 处理明细里值得展示的摘要。 */
function details(version) {
  const value = version.details || {};
  const rows = [];
  if (value.parser) rows.push(["解析器", value.parser]);
  if (value.ocr_pages?.length) rows.push(["OCR 页", `${value.ocr_pages.length} 页（${value.ocr_pages.slice(0, 12).join("、")}${value.ocr_pages.length > 12 ? "…" : ""}）`]);
  if (value.unreadable_pages?.length) rows.push(["未能识别", `第 ${value.unreadable_pages.join("、")} 页`]);
  if (value.notes_slides) rows.push(["讲者备注", `${value.notes_slides} 张幻灯片`]);
  if (value.watermark_count) rows.push(["已过滤水印", `${value.watermark_count} 类`]);
  return rows;
}
</script>

<template>
  <div v-if="drawer" class="drawer-backdrop" @click.self="s.drawer = null">
    <aside class="detail-drawer" role="dialog" aria-modal="true" :aria-label="drawer.type === 'source' ? '原文证据' : '资料详情'">
      <div class="drawer-header">
        <span>{{ drawer.type === "source" ? "原文证据" : "资料详情" }}</span
        ><button class="icon-button" aria-label="关闭详情" @click="s.drawer = null"><X :size="20" /></button>
      </div>

      <template v-if="drawer.type === 'source'">
        <div class="source-meta">
          <span v-if="drawer.snapshot" class="tiny-badge amber">原资料已删除，以下是回答时保存的原文</span>
          <span v-else class="tiny-badge">v{{ drawer.version }} · {{ isSlides(drawer.filename) ? "幻灯片" : "第" }} {{ drawer.number }}
            {{ isSlides(drawer.filename) ? "" : "页" }} / 共 {{ drawer.total_pages }}</span
          >
          <span v-if="drawer.ocr" class="tiny-badge amber"><ScanText :size="11" /> OCR 识别</span>
          <span v-if="highlighted" class="tiny-badge">{{ drawer.evidence?.source_spans?.length ? "已定位原文" : "片段近似定位" }}</span>
        </div>
        <h2>{{ drawer.document_name }}</h2>
        <p v-if="drawer.heading" class="source-heading">{{ drawer.heading }}</p>
        <div v-if="!drawer.snapshot" class="source-pager">
          <button class="secondary small" :disabled="drawer.prev_page == null || paging" @click="turn(drawer.prev_page)">
            <ChevronLeft :size="14" /> 上一页
          </button>
          <LoaderCircle v-if="paging" :size="14" class="spin" />
          <span>{{ drawer.number }} / {{ drawer.total_pages }}</span>
          <button class="secondary small" :disabled="drawer.next_page == null || paging" @click="turn(drawer.next_page)">
            下一页 <ChevronRight :size="14" />
          </button>
        </div>
        <p ref="textBox" class="source-full-text"><template v-for="(part, index) in parts" :key="index"><mark v-if="part.mark">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
        <p v-if="!drawer.snapshot && drawer.evidence && !highlighted && drawer.number >= drawer.evidence.page_start && drawer.number <= drawer.evidence.page_end" class="panel-note">
          证据片段经过分块重组，未能在本页逐字定位，请对照阅读。
        </p>
        <button v-if="!drawer.snapshot" class="secondary" @click="download(`/versions/${drawer.version_id}/download`, drawer.filename)">
          <Download :size="16" /> 下载该版本原文件
        </button>
      </template>

      <template v-else>
        <div class="drawer-file-icon"><FileText :size="34" /></div>
        <h2>{{ drawer.name }}</h2>
        <p class="muted">当前可检索：{{ drawer.current_version ? `v${drawer.current_version}` : "尚未就绪" }}</p>
        <h3 class="version-title">版本记录</h3>
        <article v-for="version in drawer.versions" :key="version.id" class="version-card">
          <div>
            <strong>版本 {{ version.version }}</strong
            ><span class="status-pill" :class="version.status">{{ STATUSES[version.status] }}</span>
          </div>
          <p>
            {{ date(version.created_at) }} · {{ version.pages }} 页/张 · {{ (version.processing_ms / 1000).toFixed(1) }} 秒
          </p>
          <small>{{ version.embedding_model }} · {{ version.chunks }} 个片段 · SHA256 {{ version.sha256.slice(0, 12) }}…</small>
          <MeterBar
            v-if="['queued', 'processing'].includes(version.status)"
            :current="version.progress_current"
            :total="version.progress_total"
            :label="`${PROCESS_STAGES[version.progress_stage] || '排队中'} ${version.progress_current} / ${version.progress_total}`"
          />
          <p v-if="version.error" class="file-error">{{ version.error }}</p>
          <ul v-if="version.warnings?.length" class="warning-list">
            <li v-for="warning in version.warnings" :key="warning"><AlertTriangle :size="12" />{{ warning }}</li>
          </ul>
          <dl v-if="details(version).length" class="version-details">
            <div v-for="[name, value] in details(version)" :key="name"><dt>{{ name }}</dt><dd>{{ value }}</dd></div>
          </dl>
          <details v-if="version.details?.watermarks?.length" class="watermark-list">
            <summary>查看已过滤的水印文本</summary>
            <p v-for="mark in version.details.watermarks" :key="mark.text">
              “{{ mark.text }}” <small>{{ mark.reason }} · {{ mark.pages }} 页</small>
            </p>
          </details>
          <div class="version-actions">
            <button class="text-button" @click="download(`/versions/${version.id}/download`, version.filename)">
              <Download :size="14" /> 下载原文件
            </button>
            <button v-if="canManage && version.status === 'ready'" class="text-button" @click="compareVersion(version.id)">
              <Columns2 :size="14" /> 分块对比
            </button>
          </div>
        </article>
        <button v-if="canManage" class="danger-button" @click="openModal('delete')">
          <Trash2 :size="16" /> 删除这份资料及索引
        </button>
      </template>
    </aside>
  </div>
</template>
