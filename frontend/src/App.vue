<script setup>
import { computed, onMounted, onUnmounted, watch } from "vue";
import { Check, ChevronRight, LoaderCircle, Pencil, Trash2, X } from "lucide-vue-next";
import { canManage, course, editCourse, openModal, s, startWorkspace, stopWorkspace } from "./workspace";
import LoginPage from "./views/LoginPage.vue";
import AppSidebar from "./components/AppSidebar.vue";
import AppDrawer from "./components/AppDrawer.vue";
import AppModals from "./components/AppModals.vue";
import AskView from "./views/AskView.vue";
import QuizView from "./views/QuizView.vue";
import DocumentsView from "./views/DocumentsView.vue";
import HistoryView from "./views/HistoryView.vue";
import ClassesView from "./views/ClassesView.vue";
import OverviewView from "./views/OverviewView.vue";
import DiagnosticsView from "./views/DiagnosticsView.vue";
import ExperimentsView from "./views/ExperimentsView.vue";
import FeedbackView from "./views/FeedbackView.vue";
import SettingsView from "./views/SettingsView.vue";

const VIEWS = {
  ask: AskView,
  quiz: QuizView,
  documents: DocumentsView,
  history: HistoryView,
  classes: ClassesView,
  overview: OverviewView,
  diagnostics: DiagnosticsView,
  experiments: ExperimentsView,
  feedback: FeedbackView,
  settings: SettingsView,
};
const TITLES = {
  ask: "课程问答",
  quiz: "智能刷题",
  documents: "课程资料",
  history: "问答记录",
  classes: "班级",
  overview: "教学概览",
  diagnostics: "检索诊断",
  experiments: "对比实验",
  feedback: "学习反馈",
  settings: "运行状态",
};
/** 教师专属页面在无权限课程中回退到问答页。 */
const TEACHER_ONLY = new Set(["overview", "diagnostics", "experiments"]);
const view = computed(() => (TEACHER_ONLY.has(s.tab) && !canManage.value ? AskView : VIEWS[s.tab] || AskView));
const deviceLabel = computed(() =>
  s.system.gpu_active ? "GPU 推理已连接" : s.system.ready ? "本地模型已连接" : "模型待连接",
);

/** 打开删除课程确认。 */
function confirmDelete() {
  s.deleteConfirm = "";
  openModal("course-delete");
}

/** 切换页面时回到顶部，避免沿用上一页的滚动位置。 */
watch(
  () => s.tab,
  () => window.scrollTo({ top: 0 }),
);

onMounted(startWorkspace);
onUnmounted(stopWorkspace);
</script>

<template>
  <div v-if="!s.ready" class="boot"><LoaderCircle class="spin" /> 正在打开知课…</div>
  <LoginPage v-else-if="!s.user" />
  <div v-else class="workspace">
    <AppSidebar />
    <div class="main-shell">
      <header class="topbar">
        <div class="breadcrumbs">
          <span>{{ course?.name || "学习空间" }}</span><ChevronRight :size="13" /><strong>{{ TITLES[s.tab] }}</strong>
        </div>
        <div class="topbar-right">
          <template v-if="canManage">
            <span class="course-code" :title="course.description">{{ course.code }}</span>
            <button class="icon-button" aria-label="编辑课程" title="编辑课程信息" @click="editCourse()"><Pencil :size="15" /></button>
            <button class="icon-button" aria-label="删除课程" title="删除课程" @click="confirmDelete()"><Trash2 :size="15" /></button>
            <span class="topbar-divider"></span>
          </template>
          <span class="local-badge"><span class="status-dot" :class="{ offline: !s.system.ready }"></span>{{ deviceLabel }}</span>
        </div>
      </header>
      <div v-if="s.error && !s.modal" class="error-banner" role="alert">
        <span>{{ s.error }}</span
        ><button class="icon-button" aria-label="关闭错误提示" @click="s.error = ''"><X :size="16" /></button>
      </div>
      <main class="main-content" :class="{ 'ask-content': s.tab === 'ask' }">
        <component :is="view" />
        <footer class="content-footer">
          <span>知课 · 让学习有迹可循</span><span>课程资料驱动 · 答案来源可查</span>
        </footer>
      </main>
    </div>
    <AppDrawer />
    <AppModals />
  </div>
  <div v-if="s.notice" class="toast" role="status"><Check :size="17" />{{ s.notice }}</div>
</template>
