<script setup>
import { ref } from "vue";
import {
  AlertTriangle,
  ArrowUpRight,
  BookOpen,
  Check,
  FileText,
  LibraryBig,
  LoaderCircle,
  Presentation,
  RefreshCw,
  Search,
  ShieldCheck,
  Upload,
} from "lucide-vue-next";
import {
  canManage,
  inspectDocument,
  maxUploadMb,
  retry,
  s,
  upload,
  visibleDocuments,
} from "../workspace";
import DocumentReader from "../components/DocumentReader.vue";
import MeterBar from "../components/charts/MeterBar.vue";
import { PROCESS_STAGES, STATUSES, date, isSlides } from "../lib/format";

const input = ref(null);
const reading = ref(null);
const ACCEPT = ".pdf,.pptx,.ppt,.docx,.md,.txt";

/** 打开文件选择器：新增资料或为指定资料上传新版本。 */
function choose(id = "") {
  s.updateId = id;
  input.value.click();
}

/** 选中文件后上传，并清空选择以便再次选择同一文件。 */
async function picked(event) {
  const file = event.target.files[0];
  event.target.value = "";
  await upload(file);
}

/** 处理中版本的进度文字。 */
function progressLabel(item) {
  const stage = PROCESS_STAGES[item.progress_stage] || (item.status === "queued" ? "排队中" : "准备中");
  return item.progress_total ? `${stage} ${item.progress_current} / ${item.progress_total}` : stage;
}
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">COURSE LIBRARY</div>
      <h2>课程资料</h2>
      <p>让教材、课件与实验指导，成为每个答案的依据。</p>
    </div>
    <button v-if="canManage" class="primary" :disabled="s.uploadBusy" @click="choose()">
      <Upload :size="16" /> 上传资料
    </button>
  </div>
  <input ref="input" type="file" hidden :accept="ACCEPT" @change="picked" />
  <button v-if="canManage" class="upload-zone" :disabled="s.uploadBusy" @click="choose()">
    <span class="upload-icon"><LoaderCircle v-if="s.uploadBusy" class="spin" /><Upload v-else :size="24" /></span>
    <strong>{{
      s.uploadBusy ? `正在上传资料… ${Math.round(s.uploadProgress * 100)}%` : "添加一份资料，连接更多知识"
    }}</strong>
    <span>点击选择文件 · PDF / PPTX / PPT / DOCX / Markdown / TXT · 单份不超过 {{ maxUploadMb }} MB</span>
    <small>扫描页自动 OCR，水印与页眉页脚自动过滤；部分页面识别不完整时会给出黄色告警。</small>
    <MeterBar
      v-if="s.uploadBusy"
      class="upload-meter"
      :current="Math.round(s.uploadProgress * 100)"
      :total="100"
      label="上传进度"
    />
  </button>
  <div class="library-toolbar">
    <h3>全部资料 <span>{{ s.documents.length }}</span></h3>
    <label class="search-box"
      ><Search :size="16" /><input v-model="s.search" aria-label="搜索课程资料" placeholder="搜索资料名称"
    /></label>
  </div>
  <div class="table-card">
    <table>
      <thead>
        <tr>
          <th>资料名称</th>
          <th>状态</th>
          <th>知识片段</th>
          <th>更新时间</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in visibleDocuments" :key="item.id">
          <td>
            <button class="file-name" @click="inspectDocument(item)">
              <span class="file-icon" :class="{ ppt: isSlides(item.filename) }"
                ><Presentation v-if="isSlides(item.filename)" :size="20" /><FileText v-else :size="20" /></span
              ><span
                ><strong>{{ item.name }}</strong
                ><small
                  >最新 v{{ item.version
                  }}<template v-if="item.current_version && item.current_version !== item.version">
                    · 使用中 v{{ item.current_version }}</template
                  >
                  · {{ item.pages }} 页/张</small
                ></span
              >
            </button>
            <p v-if="item.error" class="file-error">{{ item.error }}</p>
            <button
              v-if="item.warnings?.length"
              class="warning-chip"
              :title="item.warnings.join('\n')"
              @click="inspectDocument(item)"
            >
              <AlertTriangle :size="12" /> {{ item.warnings.length }} 条处理告警 · 查看
            </button>
          </td>
          <td>
            <span class="status-pill" :class="item.status"
              ><LoaderCircle v-if="['processing', 'queued'].includes(item.status)" :size="12" class="spin" /><Check
                v-else-if="item.status === 'ready'"
                :size="12"
              />{{ STATUSES[item.status] }}</span
            >
            <MeterBar
              v-if="['processing', 'queued'].includes(item.status)"
              class="row-meter"
              :current="item.progress_current"
              :total="item.progress_total"
              :label="progressLabel(item)"
            />
          </td>
          <td class="tabular">{{ item.chunks || "—" }}<small class="cell-note">两种分块合计</small></td>
          <td class="muted">{{ date(item.updated_at) }}</td>
          <td>
            <div class="table-actions">
              <button
                class="open-document"
                :aria-label="`打开文档 ${item.name}`"
                aria-haspopup="dialog"
                :title="item.current_version ? `打开文档 · v${item.current_version}` : '资料就绪后可打开'"
                :disabled="!item.current_version"
                @click="reading = item"
              >
                <BookOpen :size="15" /> 打开文档
              </button>
              <button
                class="icon-button"
                :aria-label="`查看 ${item.name}`"
                title="查看版本、告警与分块"
                @click="inspectDocument(item)"
              >
                <ArrowUpRight :size="17" /></button
              ><button
                v-if="canManage && item.status === 'failed'"
                class="icon-button"
                aria-label="重新处理"
                title="重新处理"
                @click="retry(item)"
              >
                <RefreshCw :size="16" /></button
              ><button
                v-if="canManage"
                class="icon-button"
                :aria-label="`更新 ${item.name}`"
                title="上传新版本"
                :disabled="['processing', 'queued'].includes(item.status) || s.uploadBusy"
                @click="choose(item.id)"
              >
                <Upload :size="16" />
              </button>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <div v-if="!visibleDocuments.length" class="empty-state">
      <LibraryBig :size="30" />
      <h3>{{ s.search ? "没有找到相关资料" : "知识库正等待第一份资料" }}</h3>
      <p>{{ s.search ? "试试其他名称。" : "上传后，系统会自动解析、分块并建立索引。" }}</p>
    </div>
  </div>
  <DocumentReader v-if="reading" :item="reading" @close="reading = null" />
  <div class="info-strip">
    <ShieldCheck :size="19" />
    <p>
      <strong>资料就绪后才参与回答。</strong
      >更新过程中继续使用旧的已就绪版本；处理失败不会覆盖旧版本；历史答案始终保留当时的版本和证据。
    </p>
  </div>
</template>
