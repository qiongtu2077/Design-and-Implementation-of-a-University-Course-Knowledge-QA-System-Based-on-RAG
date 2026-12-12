<script setup>
import { onMounted, onUnmounted, ref } from "vue";
import { ChevronLeft, ChevronRight, Download, LoaderCircle, X } from "lucide-vue-next";
import { api, download, request } from "../workspace";
import { isSlides } from "../lib/format";

const { item } = defineProps({ item: { type: Object, required: true } });
defineEmits(["close"]);

const dialog = ref(null);
const version = ref(null);
const pdfUrl = ref("");
const page = ref(null);
const loading = ref(true);
const error = ref("");
const controller = new AbortController();
const { signal } = controller;

/** 打开列表中正在使用的版本，更新失败或尚未发布时仍阅读上一版。 */
async function openDocument() {
  dialog.value.showModal();
  try {
    // 列表的 version_id 指向最新上传，只有与发布版本不同才需要查询历史。
    if (item.version === item.current_version) {
      version.value = { id: item.version_id, filename: item.filename };
    } else {
      const versions = await api(`/documents/${item.id}/versions`, { signal });
      version.value = versions.find((entry) => entry.version === item.current_version);
      if (!version.value) throw new Error("当前版本已不存在，请刷新资料列表。");
    }

    if (/\.pdf$/i.test(version.value.filename) && navigator.pdfViewerEnabled) {
      // 浏览器内嵌阅读器不能直接附带认证头，先取得原件，再用临时地址展示。
      const response = await request(`/versions/${version.value.id}/download`, { signal });
      const pdf = await response.blob();
      if (!signal.aborted) pdfUrl.value = URL.createObjectURL(pdf);
    } else {
      await readPage(1);
    }
  } catch (err) {
    if (!signal.aborted) error.value = err.message;
  } finally {
    loading.value = false;
  }
}

/** 按需加载一页解析文本，翻页失败时保留上一次看到的内容。 */
async function readPage(number) {
  loading.value = true;
  error.value = "";
  try {
    page.value = await api(`/sources/${version.value.id}/${number}`, { signal });
  } catch (err) {
    if (!signal.aborted) error.value = err.message;
  } finally {
    loading.value = false;
  }
}

onMounted(openDocument);

/** 退出阅读时停止未完成的请求，并释放 PDF 占用的内存。 */
onUnmounted(() => {
  controller.abort();
  if (pdfUrl.value) URL.revokeObjectURL(pdfUrl.value);
});
</script>

<template>
  <dialog ref="dialog" class="reader" aria-labelledby="reader-title" @close="$emit('close')">
    <header>
      <h2 id="reader-title" :title="version?.filename || item.name">{{ version?.filename || item.name }}</h2>
      <span class="tiny-badge">v{{ item.current_version }}</span>
      <a v-if="pdfUrl" class="secondary small" :href="pdfUrl" :download="version.filename">
        <Download :size="15" /> 下载原件
      </a>
      <button
        v-else-if="version && (page || error)"
        class="secondary small"
        @click="download(`/versions/${version.id}/download`, version.filename)"
      >
        <Download :size="15" /> 下载原件
      </button>
      <button class="icon-button" autofocus aria-label="关闭文档" title="关闭文档" @click="dialog.close()">
        <X :size="20" />
      </button>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <iframe v-if="pdfUrl" :src="pdfUrl" :title="version.filename"></iframe>
    <template v-else-if="page">
      <article :key="page.number" tabindex="0" :aria-busy="loading">
        <p class="muted">{{ isSlides(version.filename) ? "幻灯片" : "文档" }} · 文本预览</p>
        <p class="page-text">{{ page.text || "本页没有可显示的文字，请下载原件查看。" }}</p>
      </article>
      <div class="source-pager">
        <button class="secondary small" :disabled="loading || !page.prev_page" @click="readPage(page.prev_page)">
          <ChevronLeft :size="14" /> 上一页
        </button>
        <span aria-live="polite">{{ page.number }} / {{ page.total_pages }}</span>
        <button class="secondary small" :disabled="loading || !page.next_page" @click="readPage(page.next_page)">
          下一页 <ChevronRight :size="14" />
        </button>
      </div>
    </template>
    <p v-else-if="loading" class="loading" role="status"><LoaderCircle class="spin" :size="18" /> 正在打开文档…</p>
  </dialog>
</template>

<style scoped>
.reader {
  width: min(1160px, 94vw);
  height: 92dvh;
  padding: 0;
  border: 0;
  border-radius: 14px;
  color: var(--text);
  background: #f8f9f7;
}
.reader[open] {
  display: flex;
  flex-direction: column;
}
.reader::backdrop {
  background: #142b25a6;
}
header, .source-pager {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 18px;
  margin: 0;
  background: white;
  border-bottom: 1px solid var(--line);
}
h2 {
  font-size: 15px;
  letter-spacing: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tiny-badge {
  margin-right: auto;
}
header a {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
iframe, article {
  flex: 1;
  width: 100%;
  min-height: 0;
  border: 0;
}
article {
  overflow: auto;
  padding: 32px max(20px, (100% - 760px) / 2);
}
.page-text {
  margin-top: 16px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 2;
  font-size: 16px;
}
.loading {
  display: flex;
  gap: 8px;
  margin: auto;
  color: var(--green);
}
[role="alert"] {
  padding: 16px;
  color: #a34631;
}
@media (max-width: 680px) {
  .reader {
    width: 100%;
    max-width: 100%;
    height: 100dvh;
    max-height: 100dvh;
    border-radius: 0;
  }
  header {
    padding: 10px;
    gap: 6px;
  }
}
</style>
