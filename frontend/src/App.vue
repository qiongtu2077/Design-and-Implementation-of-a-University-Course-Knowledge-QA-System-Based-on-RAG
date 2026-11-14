<script setup>
import { computed, ref } from "vue";
import { marked } from "marked";
import DOMPurify from "dompurify";
import {
  BookOpen,
  MessageSquare,
  LibraryBig,
  History,
  FlaskConical,
  MessageCircle,
  Settings2,
  Plus,
  Search,
  Upload,
  FileText,
  Presentation,
  Check,
  X,
  LogOut,
  ShieldCheck,
  Download,
  LoaderCircle,
  ArrowRight,
  ArrowUpRight,
  ThumbsUp,
  ThumbsDown,
  Layers,
  Clock3,
  Trash2,
  RefreshCw,
  ChevronRight,
  ChevronDown,
  Quote,
  CircleHelp,
} from "lucide-vue-next";
import { useWorkspace } from "./workspace";

const {
  s,
  course,
  canManage,
  visibleDocuments,
  suggestions,
  notify,
  fail,
  selectCourse,
  signIn,
  signOut,
  navigate,
  refreshSystem,
  saveModelSettings,
  releaseModels,
  ask,
  openHistory,
  createCourse,
  upload,
  removeDocument,
  retry,
  inspectDocument,
  inspectSource,
  download,
  submitFeedback,
  reviewFeedback,
  importDataset,
  startExperiment,
  date,
} = useWorkspace();
const uploadInput = ref(null);
const datasetInput = ref(null);
const navigation = [
  { id: "ask", name: "课程问答", icon: MessageSquare },
  { id: "documents", name: "课程资料", icon: LibraryBig },
  { id: "history", name: "问答记录", icon: History },
  { id: "experiments", name: "对比实验", icon: FlaskConical },
  { id: "feedback", name: "学习反馈", icon: MessageCircle },
];
const titles = {
  ask: "课程问答",
  documents: "课程资料",
  history: "问答记录",
  experiments: "对比实验",
  feedback: "学习反馈",
  settings: "运行状态",
};
const statuses = {
  ready: "已就绪",
  processing: "处理中",
  queued: "等待处理",
  failed: "处理失败",
  pending: "待审核",
  resolved: "已处理",
  dismissed: "已说明",
  running: "运行中",
  completed: "已完成",
};
const pendingFeedback = computed(
  () => s.feedback.filter((item) => item.status === "pending").length,
);
const currentExperiment = computed(
  () =>
    s.experiments.find((item) => item.id === s.experimentId) ||
    s.experiments[0],
);
const deviceLabel = computed(() =>
  s.system.gpu_active
    ? "GPU 推理已连接"
    : s.system.ready
      ? "本地模型已连接"
      : "模型待连接",
);

/** 仅渲染经过清理的 Markdown，避免资料内容生成可执行 HTML。 */
function markdown(text) {
  return DOMPurify.sanitize(marked.parse(text));
}

/** 打开系统文件选择器，选择新增资料或更新指定资料。 */
function chooseFile(id = "") {
  s.updateId = id;
  uploadInput.value.click();
}

/** 使用预设演示身份填充登录表单。 */
function demoLogin(role) {
  s.register = false;
  s.login.username = role;
  s.login.password = `${role}123`;
}

/** 开始对当前答案的有帮助或需改进反馈。 */
function rate(value) {
  s.feedbackRating = value;
  s.feedbackComment = "";
  s.modal = "feedback";
}
</script>

<template>
  <div v-if="!s.ready" class="boot">
    <LoaderCircle class="spin" /> 正在打开知课…
  </div>
  <main v-else-if="!s.user" class="login-page">
    <section class="login-story">
      <a class="brand" href="/"
        ><span class="brand-icon"><BookOpen :size="23" /></span
        ><span>知课<span class="brand-en">ZHIKE</span></span></a
      >
      <div class="login-copy">
        <div class="eyebrow">KNOWLEDGE, WITH A SOURCE.</div>
        <h1>让课程知识，<br />触手可及。</h1>
        <p>
          从一份讲义，到一个清晰的答案。<br />在你的课程资料中发现、理解与求证。
        </p>
        <div class="login-note">
          <ShieldCheck :size="20" /><span
            >基于课程资料回答 · 每条引用都可核查</span
          >
        </div>
      </div>
      <div class="login-art" aria-hidden="true">
        <div class="art-orbit orbit-one"></div>
        <div class="art-orbit orbit-two"></div>
        <div class="art-page">
          <BookOpen :size="54" :stroke-width="1" /><i></i><i></i><i></i>
        </div>
        <span class="art-tag tag-a"><Quote :size="15" /> 答案有依据</span
        ><span class="art-tag tag-b"><Layers :size="16" /> 知识有联系</span
        ><span class="art-dot dot-a"></span><span class="art-dot dot-b"></span>
      </div>
      <div class="login-footer">
        高校课程知识问答系统 <span>RAGQA · 2026</span>
      </div>
    </section>
    <section class="login-form-section">
      <form class="login-form" @submit.prevent="signIn">
        <span class="small-label">你的课程学习空间</span>
        <h2>{{ s.register ? "创建学生账号" : "欢迎回到知课" }}</h2>
        <p>
          {{
            s.register
              ? "注册后即可选择课程，开始探索知识。"
              : "登录后，开始一段有据可循的学习。"
          }}
        </p>
        <label v-if="s.register"
          >姓名<input
            v-model="s.login.name"
            required
            maxlength="50"
            autocomplete="name"
            placeholder="怎么称呼你"
        /></label>
        <label
          >用户名<input
            v-model="s.login.username"
            required
            maxlength="50"
            autocomplete="username"
            placeholder="请输入用户名"
        /></label>
        <label
          >密码<input
            v-model="s.login.password"
            type="password"
            required
            minlength="6"
            autocomplete="current-password"
            placeholder="请输入密码"
        /></label>
        <div v-if="s.error" class="inline-error" role="alert">
          {{ s.error }}
        </div>
        <button class="primary login-submit" :disabled="s.loginBusy">
          <LoaderCircle v-if="s.loginBusy" :size="17" class="spin" />{{
            s.register ? "注册并进入" : "进入学习空间"
          }}<ArrowRight :size="17" />
        </button>
        <button
          type="button"
          class="text-button register-toggle"
          @click="
            s.register = !s.register;
            s.error = '';
          "
        >
          {{ s.register ? "已有账号？返回登录" : "还没有账号？注册学生账号" }}
        </button>
        <div class="demo-accounts">
          <span>快速体验</span
          ><button type="button" @click="demoLogin('teacher')">
            教师账号 <ArrowUpRight :size="13" /></button
          ><button type="button" @click="demoLogin('student')">
            学生账号 <ArrowUpRight :size="13" />
          </button>
        </div>
        <p class="demo-hint">
          演示账号：teacher / teacher123<br />学生账号：student / student123
        </p>
      </form>
    </section>
  </main>

  <div v-else class="workspace">
    <aside class="sidebar">
      <a class="brand" href="/" @click.prevent="navigate('ask')"
        ><span class="brand-icon"><BookOpen :size="23" /></span
        ><span>知课<span class="brand-en">ZHIKE</span></span
        ><span class="brand-label">课程知识库</span></a
      >
      <div class="course-switch">
        <span class="nav-label">当前课程</span>
        <div class="select-wrap">
          <span class="course-monogram">{{
            course?.name?.slice(0, 1) || "课"
          }}</span><select
            aria-label="选择课程"
            :value="s.courseId"
            @change="selectCourse($event.target.value)"
          >
            <option v-for="item in s.courses" :key="item.id" :value="item.id">
              {{ item.name }}
            </option>
            <option v-if="!s.courses.length" value="">
              请创建课程
            </option></select
          ><ChevronDown :size="14" />
        </div>
        <button
          v-if="s.user.role === 'teacher'"
          class="new-course"
          @click="s.modal = 'course'"
        >
          <Plus :size="14" /> 创建课程
        </button>
      </div>
      <div class="nav-label workspace-label">学习空间</div>
      <nav class="navigation" aria-label="主导航">
        <template v-for="item in navigation" :key="item.id"
          ><button
            v-if="item.id !== 'experiments' || canManage"
            :class="{ active: s.tab === item.id }"
            @click="navigate(item.id)"
          >
            <component :is="item.icon" :size="19" :stroke-width="1.7" /><span>{{
              item.name
            }}</span
            ><span
              v-if="item.id === 'feedback' && pendingFeedback"
              class="nav-count"
              >{{ pendingFeedback }}</span
            ><ChevronRight
              v-else-if="s.tab === item.id"
              :size="14"
              class="nav-arrow"
            /></button
        ></template>
      </nav>
      <div class="sidebar-bottom">
        <div class="knowledge-note">
          <div class="note-icon"><Layers :size="19" /></div>
          <h4>让知识彼此连接</h4>
          <p>好问题，从一份好资料开始。<br />每次探索，都有原文可循。</p>
          <button @click="navigate('documents')">
            查看课程资料 <ArrowUpRight :size="14" />
          </button>
        </div>
        <button
          class="settings-link"
          :class="{ active: s.tab === 'settings' }"
          @click="navigate('settings')"
        >
          <Settings2 :size="18" /> 运行状态<span
            class="status-dot"
            :class="{ offline: !s.system.ready }"
          ></span>
        </button>
        <div class="profile">
          <span class="avatar">{{ s.user.name.slice(0, 1) }}</span>
          <div>
            <strong>{{ s.user.name }}</strong><span>{{
              s.user.role === "teacher" ? "教师工作台" : "学生学习空间"
            }}</span>
          </div>
          <button
            class="icon-button"
            aria-label="退出登录"
            title="退出登录"
            @click="signOut()"
          >
            <LogOut :size="16" />
          </button>
        </div>
      </div>
    </aside>

    <div class="main-shell">
      <header class="topbar">
        <div class="breadcrumbs">
          <span>学习空间</span><ChevronRight :size="13" /><strong>{{
            titles[s.tab]
          }}</strong>
        </div>
        <div class="topbar-right">
          <span class="local-badge"
            ><span
              class="status-dot"
              :class="{ offline: !s.system.ready }"
            ></span
            >{{ deviceLabel }}</span
          ><span class="topbar-divider"></span
          ><span class="semester">课程知识工作台</span><CircleHelp :size="18" />
        </div>
      </header>
      <div v-if="s.error" class="error-banner" role="alert">
        <span>{{ s.error }}</span><button
          class="icon-button"
          aria-label="关闭错误提示"
          @click="s.error = ''"
        >
          <X :size="16" />
        </button>
      </div>
      <main class="main-content" :class="{ 'ask-content': s.tab === 'ask' }">
        <template v-if="s.tab === 'ask'">
          <div class="page-heading">
            <div>
              <div class="eyebrow">COURSE ASSISTANT</div>
              <h2>课程问答<span class="tiny-badge">基于知识库</span></h2>
            </div>
            <button
              v-if="s.answer"
              class="secondary small"
              @click="
                s.answer = null;
                s.question = '';
              "
            >
              <Plus :size="15" /> 新问题</button
            ><span v-else class="quiet-text"
              ><ShieldCheck :size="15" /> 有来源，更可信</span
            >
          </div>
          <template v-if="!s.answer && !s.asking">
            <section class="welcome">
              <div class="welcome-mark">
                <BookOpen :size="28" :stroke-width="1.4" /><span
                  class="mark-spark"
                  >✦</span
                >
              </div>
              <div class="eyebrow">从好奇开始，向知识靠近</div>
              <h1>每个问题，都值得一个<br /><span>有据可循</span>的答案。</h1>
              <p>
                在课程讲义与实验资料中寻找线索，<br
                  class="mobile-break"
                />把复杂的知识，一点点弄明白。
              </p>
            </section>
          </template>
          <section v-if="s.asking" class="thinking-panel">
            <div class="assistant-avatar"><BookOpen :size="22" /></div>
            <div>
              <strong
                >正在课程资料中寻找依据<span class="thinking-dots"
                  >…</span
                ></strong
              >
              <p>检索相关片段，并结合原文组织回答</p>
            </div>
            <LoaderCircle :size="20" class="spin" />
          </section>
          <section v-if="s.answer" class="answer-layout">
            <div class="conversation">
              <div class="question-card">
                <span class="small-label">你的问题</span>
                <h2>{{ s.answer.question }}</h2>
              </div>
              <article class="answer-card">
                <div class="answer-author">
                  <span class="assistant-avatar"><BookOpen :size="20" /></span
                  ><strong>知课助教</strong
                  ><span
                    class="tiny-badge"
                    :class="{ amber: s.answer.refused }"
                    >{{ s.answer.refused ? "依据不足" : "课程资料回答" }}</span
                  >
                </div>
                <div class="markdown" v-html="markdown(s.answer.answer)"></div>
                <div class="answer-footer">
                  <span
                    ><Clock3 :size="13" />
                    {{
                      (
                        (s.answer.retrieval_ms + s.answer.generation_ms) /
                        1000
                      ).toFixed(1)
                    }}
                    秒 · {{ s.answer.tokens }} tokens</span
                  >
                  <div>
                    <button
                      class="icon-button"
                      aria-label="回答有帮助"
                      title="有帮助"
                      @click="rate(1)"
                    >
                      <ThumbsUp :size="16" /></button
                    ><button
                      class="icon-button"
                      aria-label="回答需改进"
                      title="需改进"
                      @click="rate(-1)"
                    >
                      <ThumbsDown :size="16" />
                    </button>
                  </div>
                </div>
              </article>
              <p class="answer-disclaimer">
                <ShieldCheck :size="13" />
                引用对应实际资料片段；请结合原文核对重要结论。
              </p>
            </div>
            <aside class="evidence-panel">
              <div class="evidence-heading">
                <span><Quote :size="16" /> 本次检索证据</span
                ><b>{{ s.answer.evidence.length }}</b>
              </div>
              <p class="evidence-hint">点击片段，查看对应版本的完整原文。</p>
              <button
                v-for="item in s.answer.evidence"
                :key="item.id"
                class="evidence-card"
                @click="inspectSource(item)"
              >
                <div>
                  <span class="evidence-number">{{
                    item.number
                  }}</span><strong>{{ item.document_name }}</strong
                  ><ArrowUpRight :size="14" />
                </div>
                <span class="source-location"
                  >v{{ item.version }} ·
                  {{ item.filename.endsWith(".pptx") ? "幻灯片" : "第" }}
                  {{ item.page_start
                  }}{{
                    item.page_end > item.page_start ? `–${item.page_end}` : ""
                  }}
                  {{ item.filename.endsWith(".pptx") ? "" : "页" }}
                  <span v-if="item.cited" class="cited-label"
                    >已引用</span
                  ></span
                >
                <p>{{ item.text }}</p>
              </button>
              <div v-if="!s.answer.evidence.length" class="empty-compact">
                本次没有检索到可用证据
              </div>
            </aside>
          </section>
          <form
            class="question-composer"
            :class="{ 'after-answer': s.answer }"
            @submit.prevent="ask()"
          >
            <div class="composer-course">
              <span class="status-dot"></span>{{ course?.name || "请先创建课程"
              }}<span>· {{ course?.document_count || 0 }} 份已就绪资料</span>
            </div>
            <textarea
              v-model="s.question"
              aria-label="输入课程问题"
              :disabled="s.asking || !s.courseId"
              placeholder="有什么想弄明白的？试着问一个课程问题…"
              rows="2"
              maxlength="1000"
              @keydown.ctrl.enter.prevent="ask()"
            ></textarea>
            <div class="composer-bottom">
              <button
                type="button"
                class="retrieval-select"
                :aria-expanded="s.showOptions"
                @click="s.showOptions = !s.showOptions"
              >
                <Layers :size="15" />{{
                  s.mode === "hybrid"
                    ? "融合检索"
                    : s.mode === "vector"
                      ? "向量检索"
                      : "关键词检索"
                }}<ChevronDown :size="13" /></button
              ><span class="composer-shortcut">Ctrl + Enter 发送</span
              ><button
                class="send-button"
                aria-label="发送问题"
                :disabled="
                  s.asking || s.question.trim().length < 2 || !s.courseId
                "
              >
                <LoaderCircle
                  v-if="s.asking"
                  :size="20"
                  class="spin"
                /><ArrowRight v-else :size="22" />
              </button>
            </div>
            <div v-if="s.showOptions" class="retrieval-options">
              <label
                >分块方式<select v-model="s.strategy">
                  <option value="structure">结构感知分块</option>
                  <option value="fixed">固定长度分块</option>
                </select></label
              ><label
                >检索方式<select v-model="s.mode">
                  <option value="hybrid">BM25 + 向量 · RRF 融合</option>
                  <option value="vector">向量语义检索</option>
                  <option value="bm25">BM25 关键词检索</option>
                </select></label
              >
            </div>
          </form>
          <template v-if="!s.answer && !s.asking"
            ><div class="suggestions-title">
              <span>不妨从这里开始</span
              ><span>探索 {{ course?.name || "课程" }}</span>
            </div>
            <div class="suggestion-grid">
              <button
                v-for="(text, index) in suggestions"
                :key="text"
                @click="ask(text)"
                :disabled="!s.courseId"
              >
                <span class="suggestion-index">0{{ index + 1 }}</span
                ><span>{{ text }}</span
                ><ArrowUpRight :size="16" />
              </button>
            </div>
            <div class="knowledge-overview">
              <div class="section-mini-heading">
                <span><LibraryBig :size="16" /> 你的课程知识库</span
                ><button @click="navigate('documents')">
                  全部资料 <ArrowRight :size="14" />
                </button>
              </div>
              <div class="overview-documents">
                <button
                  v-for="item in s.documents
                    .filter((item) => item.current_version > 0)
                    .slice(0, 2)"
                  :key="item.id"
                  @click="inspectDocument(item)"
                >
                  <span
                    class="file-icon"
                    :class="{ ppt: item.filename.endsWith('.pptx') }"
                    ><Presentation
                      v-if="item.filename.endsWith('.pptx')"
                      :size="20" /><FileText v-else :size="20" /></span
                  ><span
                    ><strong>{{ item.name }}</strong
                    ><small
                      >{{ item.pages }}
                      {{ item.filename.endsWith(".pptx") ? "张幻灯片" : "页" }}
                      · 已加入知识库</small
                    ></span
                  ><span class="ready-tick"><Check :size="13" /></span>
                </button>
                <div v-if="!s.documents.length" class="empty-compact">
                  {{
                    canManage
                      ? "上传第一份课程资料，开始构建知识库。"
                      : "教师尚未上传课程资料。"
                  }}
                </div>
              </div>
            </div></template
          >
        </template>

        <template v-else-if="s.tab === 'documents'">
          <div class="page-heading">
            <div>
              <div class="eyebrow">COURSE LIBRARY</div>
              <h2>课程资料</h2>
              <p>让教材、课件与实验指导，成为每个答案的依据。</p>
            </div>
            <button
              v-if="canManage"
              class="primary"
              :disabled="s.uploadBusy"
              @click="chooseFile()"
            >
              <Upload :size="16" /> 上传资料
            </button>
          </div>
          <input
            ref="uploadInput"
            type="file"
            hidden
            accept=".pdf,.pptx,.md,.txt"
            @change="upload"
          />
          <button
            v-if="canManage"
            class="upload-zone"
            :disabled="s.uploadBusy"
            @click="chooseFile()"
          >
            <span class="upload-icon"
              ><LoaderCircle v-if="s.uploadBusy" class="spin" /><Upload
                v-else
                :size="24" /></span
            ><strong>{{
              s.uploadBusy ? "正在上传资料…" : "添加一份资料，连接更多知识"
            }}</strong
            ><span
              >点击选择文件 · PDF / PPTX / Markdown / TXT · 单份不超过 25
              MB</span
            ><small>文本型资料可直接解析；扫描件与图片课件需先完成 OCR。</small>
          </button>
          <div class="library-toolbar">
            <h3>
              全部资料 <span>{{ s.documents.length }}</span>
            </h3>
            <label class="search-box"
              ><Search :size="16" /><input
                v-model="s.search"
                aria-label="搜索课程资料"
                placeholder="搜索资料名称"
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
                      <span
                        class="file-icon"
                        :class="{ ppt: item.filename.endsWith('.pptx') }"
                        ><Presentation
                          v-if="item.filename.endsWith('.pptx')"
                          :size="20" /><FileText v-else :size="20" /></span
                      ><span
                        ><strong>{{ item.name }}</strong
                        ><small
                          >最新 v{{ item.version
                          }}<template
                            v-if="
                              item.current_version &&
                              item.current_version !== item.version
                            "
                          >
                            · 使用中 v{{ item.current_version }}</template
                          >
                          · {{ item.pages }} 页/张</small
                        ></span
                      >
                    </button>
                    <p v-if="item.error" class="file-error">{{ item.error }}</p>
                  </td>
                  <td>
                    <span class="status-pill" :class="item.status"
                      ><LoaderCircle
                        v-if="['processing', 'queued'].includes(item.status)"
                        :size="12"
                        class="spin"
                      /><Check
                        v-else-if="item.status === 'ready'"
                        :size="12"
                      />{{ statuses[item.status] }}</span
                    >
                  </td>
                  <td class="tabular">
                    {{ item.chunks || "—"
                    }}<small class="cell-note">两种分块合计</small>
                  </td>
                  <td class="muted">{{ date(item.updated_at) }}</td>
                  <td>
                    <div class="table-actions">
                      <button
                        class="icon-button"
                        :aria-label="`查看 ${item.name}`"
                        title="查看资料版本"
                        @click="inspectDocument(item)"
                      >
                        <ArrowUpRight :size="17" /></button
                      ><button
                        v-if="canManage && item.status === 'failed'"
                        class="icon-button"
                        aria-label="重新处理"
                        @click="retry(item)"
                      >
                        <RefreshCw :size="16" /></button
                      ><button
                        v-if="canManage"
                        class="icon-button"
                        :aria-label="`更新 ${item.name}`"
                        title="上传新版本"
                        @click="chooseFile(item.id)"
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
              <h3>
                {{ s.search ? "没有找到相关资料" : "知识库正等待第一份资料" }}
              </h3>
              <p>
                {{
                  s.search
                    ? "试试其他名称。"
                    : "上传后，系统会自动解析、分块并建立索引。"
                }}
              </p>
            </div>
          </div>
          <div class="info-strip">
            <ShieldCheck :size="19" />
            <p>
              <strong>资料就绪后才参与回答。</strong
              >更新过程中继续使用旧的已就绪版本；历史答案始终保留当时的版本和证据。
            </p>
          </div>
        </template>

        <template v-else-if="s.tab === 'history'">
          <div class="page-heading">
            <div>
              <div class="eyebrow">LEARNING JOURNEY</div>
              <h2>问答记录</h2>
              <p>回到每一次提问，重新发现知识之间的联系。</p>
            </div>
            <span class="count-label">{{ s.history.length }} 次探索</span>
          </div>
          <div class="history-list">
            <button
              v-for="item in s.history"
              :key="item.id"
              class="history-card"
              @click="openHistory(item.id)"
            >
              <span class="history-icon"><MessageSquare :size="21" /></span>
              <div>
                <div class="history-top">
                  <h3>{{ item.question }}</h3>
                  <span>{{ date(item.created_at) }}</span>
                </div>
                <p>{{ item.answer }}</p>
                <div class="history-meta">
                  <span
                    class="status-pill"
                    :class="item.refused ? 'queued' : 'ready'"
                    >{{ item.refused ? "依据不足" : "已提供回答" }}</span><span
                    >{{
                      ((item.retrieval_ms + item.generation_ms) / 1000).toFixed(
                        1,
                      )
                    }}
                    秒</span
                  ><span v-if="item.rating">{{
                    item.rating === 1 ? "已评价 · 有帮助" : "已评价 · 需改进"
                  }}</span>
                </div>
              </div>
              <ChevronRight :size="18" />
            </button>
          </div>
          <div v-if="!s.history.length" class="empty-state large">
            <History :size="34" />
            <h3>你的学习足迹，从一个问题开始</h3>
            <p>每次问答都会保存原文证据，便于日后回顾。</p>
            <button class="primary" @click="navigate('ask')">
              开始提问 <ArrowRight :size="15" />
            </button>
          </div>
        </template>

        <template v-else-if="s.tab === 'experiments' && canManage">
          <div class="page-heading">
            <div>
              <div class="eyebrow">RETRIEVAL LAB</div>
              <h2>对比实验</h2>
              <p>固定语料与问题集，观察分块和检索方式带来的差异。</p>
            </div>
            <span class="tiny-badge"
              ><FlaskConical :size="13" /> 可复现实验</span
            >
          </div>
          <div class="experiment-groups">
            <div
              v-for="(label, index) in [
                '固定分块 + 向量',
                '结构分块 + 向量',
                '结构分块 + BM25',
                '结构分块 + 融合',
              ]"
              :key="label"
            >
              <span>GROUP 0{{ index + 1 }}</span
              ><Layers :size="23" /><strong>{{ label }}</strong
              ><small>{{
                [
                  "基础 RAG",
                  "比较分块方式",
                  "比较关键词与语义",
                  "比较 RRF 融合",
                ][index]
              }}</small>
            </div>
          </div>
          <section class="panel experiment-config">
            <div class="section-mini-heading">
              <h3>实验配置</h3>
              <button
                @click="download('/dataset/demo', 'dataset-template.json')"
              >
                <Download :size="14" /> 标注格式
              </button>
            </div>
            <div class="dataset-row">
              <span class="file-icon"><FileText :size="22" /></span>
              <div>
                <strong>{{
                  s.dataset?.name || "计算机网络演示问答集（120题）"
                }}</strong>
                <p>
                  {{
                    s.dataset
                      ? s.dataset.provenance
                      : "自编资料 · 100 道课程问题 + 20 道资料外问题 · 24 道开发 / 96 道测试"
                  }}
                </p>
              </div>
              <button class="secondary small" @click="datasetInput.click()">
                导入 JSON</button
              ><input
                ref="datasetInput"
                type="file"
                hidden
                accept=".json"
                @change="importDataset"
              />
            </div>
            <div class="experiment-options">
              <label
                >问题划分<select v-model="s.split">
                  <option value="test">测试集</option>
                  <option value="dev">开发集</option>
                </select></label
              ><label class="checkbox-label"
                ><input v-model="s.generateAnswers" type="checkbox" /><span
                  >同时运行回答生成与直接问答基线<small
                    >将调用本地生成模型，耗时较长；导出后按评分准则人工核对。</small
                  ></span
                ></label
              ><button
                class="primary"
                :disabled="
                  s.experimentBusy ||
                  s.experiments.some((item) => item.status === 'running')
                "
                @click="startExperiment"
              >
                <LoaderCircle
                  v-if="
                    s.experimentBusy ||
                    s.experiments.some((item) => item.status === 'running')
                  "
                  :size="16"
                  class="spin"
                /><FlaskConical v-else :size="16" /> 运行实验
              </button>
            </div>
          </section>
          <section v-if="currentExperiment" class="panel experiment-result">
            <div class="section-mini-heading">
              <h3>
                实验记录
                <span class="status-pill" :class="currentExperiment.status">{{
                  statuses[currentExperiment.status]
                }}</span>
              </h3>
              <select
                v-model="s.experimentId"
                aria-label="选择实验记录"
                class="experiment-history-select"
              >
                <option value="">最近一次实验</option>
                <option
                  v-for="run in s.experiments"
                  :key="run.id"
                  :value="run.id"
                >
                  {{ date(run.created_at) }} · {{ run.name }} ·
                  {{ run.result.split || "" }}
                </option>
              </select>
            </div>
            <p v-if="currentExperiment.error" class="inline-error">
              {{ currentExperiment.error }}
            </p>
            <div
              v-if="currentExperiment.result.groups?.length"
              class="result-table"
            >
              <table>
                <thead>
                  <tr>
                    <th>实验方案</th>
                    <th>Hit@5</th>
                    <th>MRR</th>
                    <th>平均检索耗时</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="group in currentExperiment.result.groups"
                    :key="group.key"
                  >
                    <td>{{ group.label }}</td>
                    <td>
                      <span class="metric-bar"
                        ><i
                          :style="{ width: `${(group.hit_at_5 || 0) * 100}%` }"
                        ></i></span
                      ><strong>{{
                        group.hit_at_5 == null
                          ? "—"
                          : `${(group.hit_at_5 * 100).toFixed(1)}%`
                      }}</strong>
                    </td>
                    <td>{{ group.mrr?.toFixed(3) ?? "—" }}</td>
                    <td>{{ group.mean_retrieval_ms.toFixed(1) }} ms</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="muted">
              正在生成查询向量，完成的组别会在这里显示。
            </p>
            <div class="result-footer">
              <p>
                Hit@5 与 MRR
                仅统计可回答问题。演示数据用于验证流程，正式结论需使用独立人工标注数据。
              </p>
              <button
                class="secondary small"
                @click="
                  download(
                    `/experiments/${currentExperiment.id}/export`,
                    'experiment.json',
                  )
                "
              >
                <Download :size="14" /> 原始 JSON</button
              ><button
                class="secondary small"
                @click="
                  download(
                    `/experiments/${currentExperiment.id}/export?format=csv`,
                    'human-scores.csv',
                  )
                "
              >
                <Download :size="14" /> 人工评分表
              </button>
            </div>
          </section>
          <div class="info-strip">
            <CircleHelp :size="19" />
            <p>
              引用编号有效只说明来源存在。回答正确性与引用是否支持结论，需要分别人工评分；系统不会把自动指标写成教学效果结论。
            </p>
          </div>
        </template>

        <template v-else-if="s.tab === 'feedback'">
          <div class="page-heading">
            <div>
              <div class="eyebrow">LEARNING FEEDBACK</div>
              <h2>学习反馈</h2>
              <p>
                {{
                  canManage
                    ? "从真实提问中发现资料缺口，让知识库持续完善。"
                    : "你提出的每条意见，都能帮助课程知识库变得更好。"
                }}
              </p>
            </div>
            <span class="count-label">{{ pendingFeedback }} 条待审核</span>
          </div>
          <div class="feedback-list">
            <article
              v-for="item in s.feedback"
              :key="item.id"
              class="panel feedback-card"
            >
              <div class="feedback-top">
                <span class="avatar small-avatar">{{
                  item.user_name.slice(0, 1)
                }}</span><strong>{{ item.user_name }}</strong
                ><span
                  class="rating-label"
                  :class="{ negative: item.rating < 0 }"
                  ><ThumbsUp v-if="item.rating > 0" :size="14" /><ThumbsDown
                    v-else
                    :size="14"
                  />{{ item.rating > 0 ? "有帮助" : "需改进" }}</span
                ><span class="status-pill" :class="item.status">{{
                  statuses[item.status]
                }}</span
                ><small>{{ date(item.created_at) }}</small>
              </div>
              <button
                class="feedback-question"
                @click="openHistory(item.question_id)"
              >
                {{ item.question }} <ArrowUpRight :size="15" />
              </button>
              <p>{{ item.comment || "未填写补充说明" }}</p>
              <div v-if="item.reply" class="review-reply">
                <ShieldCheck :size="15" /><span
                  ><strong>教师处理说明</strong>{{ item.reply }}</span
                >
              </div>
              <button
                v-if="canManage && item.status === 'pending'"
                class="secondary small"
                @click="
                  s.review = { id: item.id, status: 'resolved', reply: '' };
                  s.modal = 'review';
                "
              >
                审核并回复 <ArrowRight :size="14" />
              </button>
            </article>
          </div>
          <div v-if="!s.feedback.length" class="empty-state large">
            <MessageCircle :size="34" />
            <h3>暂时没有学习反馈</h3>
            <p>在回答下方点击“有帮助”或“需改进”，留下你的想法。</p>
          </div>
        </template>

        <template v-else-if="s.tab === 'settings'">
          <div class="page-heading">
            <div>
              <div class="eyebrow">SYSTEM STATUS</div>
              <h2>运行状态</h2>
              <p>了解当前知识库使用的模型与处理参数。</p>
            </div>
            <span
              class="status-pill"
              :class="s.system.ready ? 'ready' : 'failed'"
              ><span class="status-dot"></span
              >{{ s.system.ready ? "全部就绪" : "服务待连接" }}</span
            >
          </div>
          <p v-if="s.system.error" class="inline-error">{{ s.system.error }}</p>
          <section
            v-if="s.user.role === 'teacher'"
            class="panel model-controls"
          >
            <div class="model-controls-heading">
              <div>
                <h3>模型控制</h3>
                <p>切换回答模型，设置空闲时间，按需释放内存与显存。</p>
              </div>
              <button
                type="button"
                class="secondary small"
                :disabled="!!s.systemBusy"
                @click="refreshSystem().catch(fail)"
              >
                <RefreshCw :size="14" />刷新状态
              </button>
            </div>
            <form
              class="model-settings-form"
              @submit.prevent="saveModelSettings"
            >
              <label for="chat-model"
                >回答模型
                <select
                  id="chat-model"
                  v-model="s.modelForm.chat_model"
                  :disabled="!!s.systemBusy || !s.system.chat_models?.length"
                >
                  <option
                    v-for="name in s.system.chat_models"
                    :key="name"
                    :value="name"
                  >
                    {{ name }}
                  </option>
                </select>
              </label>
              <label for="keep-alive"
                >空闲驻留时间
                <select
                  id="keep-alive"
                  v-model="s.modelForm.keep_alive"
                  :disabled="!!s.systemBusy"
                >
                  <option value="30s">30 秒</option>
                  <option value="1m">1 分钟</option>
                  <option value="5m">5 分钟</option>
                  <option value="10m">10 分钟</option>
                </select>
              </label>
              <button
                class="primary"
                type="submit"
                :disabled="
                  !!s.systemBusy ||
                  !s.system.chat_models?.includes(s.modelForm.chat_model)
                "
              >
                <LoaderCircle
                  v-if="s.systemBusy === 'save'"
                  :size="16"
                  class="spin"
                />
                <RefreshCw v-else :size="16" />
                {{ s.systemBusy === "save" ? "正在保存" : "切换并保存" }}
              </button>
            </form>
            <p class="model-settings-help">
              保存后用于新的问答与实验；已开始的任务继续使用原模型。每次推理结束后按所选时间自动卸载，下次使用时重新加载。
            </p>
            <div class="model-release-row">
              <p>
                问答结束后可以立即释放模型。课程资料、向量索引和嵌入缓存会保留。
              </p>
              <button
                type="button"
                class="secondary"
                :disabled="
                  !!s.systemBusy || s.asking || !s.system.running?.length
                "
                @click="releaseModels"
              >
                <LoaderCircle
                  v-if="s.systemBusy === 'release'"
                  :size="16"
                  class="spin"
                />
                <Layers v-else :size="16" />
                {{ s.systemBusy === "release" ? "正在释放" : "释放模型" }}
              </button>
            </div>
          </section>
          <div class="system-grid">
            <article class="panel">
              <MessageSquare :size="25" /><span>回答生成模型</span
              ><strong>{{ s.system.chat_model }}</strong>
              <p>本地 Ollama · 温度 0 · 固定随机种子 42</p>
            </article>
            <article class="panel">
              <Layers :size="25" /><span>文本嵌入模型</span
              ><strong>{{ s.system.embedding_model }}</strong>
              <p>中文语义向量 · 课程范围过滤</p>
            </article>
            <article class="panel">
              <LibraryBig :size="25" /><span>向量与业务存储</span
              ><strong
                >{{ s.system.vector_database }} +
                {{ s.system.business_database }}</strong
              >
              <p>本地持久化 · 版本隔离 · 证据快照</p>
            </article>
          </div>
          <section class="panel parameters">
            <h3>知识处理与检索参数</h3>
            <dl>
              <div>
                <dt>分块长度上限</dt>
                <dd>{{ s.system.chunk_size }} 字符</dd>
              </div>
              <div>
                <dt>固定窗口重叠</dt>
                <dd>{{ s.system.chunk_overlap }} 字符</dd>
              </div>
              <div>
                <dt>最终证据预算</dt>
                <dd>{{ s.system.context_budget }} 字符</dd>
              </div>
              <div>
                <dt>语义检索最低相似度</dt>
                <dd>{{ s.system.min_similarity }}</dd>
              </div>
              <div>
                <dt>检索与融合</dt>
                <dd>Top 5 · 候选 20 · RRF k = 60</dd>
              </div>
              <div>
                <dt>资料格式</dt>
                <dd>PDF / PPTX / Markdown / TXT</dd>
              </div>
            </dl>
          </section>
        </template>
        <section
          v-if="s.tab === 'settings'"
          class="panel parameters"
          style="margin-top: 24px"
        >
          <h3>实际推理设备</h3>
          <dl>
            <div v-for="model in s.system.running" :key="model.name">
              <dt>{{ model.name }}</dt>
              <dd>
                <span
                  class="status-pill"
                  :class="model.gpu_percent === 100 ? 'ready' : 'failed'"
                  >{{ model.gpu_percent }}% GPU</span
                >
                · {{ (model.size_vram / 1024 ** 3).toFixed(2) }} GB 显存
                <small class="model-expiry"
                  >空闲自动释放：{{
                    new Date(model.expires_at).toLocaleTimeString("zh-CN")
                  }}</small
                >
              </dd>
            </div>
            <div v-if="!s.system.running?.length">
              <dt>模型尚未加载</dt>
              <dd>首次提问时加载到 GPU</dd>
            </div>
          </dl>
          <p
            class="muted"
            style="font-size: 11px; line-height: 1.9; margin-top: 14px"
          >
            相同文本复用持久化嵌入缓存；课程更新时刷新关键词索引。模型设备状态来自
            Ollama 实际显存分配。
          </p>
        </section>
        <footer class="content-footer">
          <span>知课 · 让学习有迹可循</span
          ><span>课程资料驱动 · 答案来源可查</span>
        </footer>
      </main>
    </div>

    <div v-if="s.drawer" class="drawer-backdrop" @click.self="s.drawer = null">
      <aside class="detail-drawer">
        <div class="drawer-header">
          <span>{{
            s.drawer.type === "source" ? "原文证据" : "资料详情"
          }}</span><button
            class="icon-button"
            aria-label="关闭详情"
            @click="s.drawer = null"
          >
            <X :size="20" />
          </button>
        </div>
        <template v-if="s.drawer.type === 'source'"
          ><span class="tiny-badge"
            >v{{ s.drawer.version }} ·
            {{ s.drawer.filename.endsWith(".pptx") ? "幻灯片" : "第" }}
            {{ s.drawer.number }}
            {{ s.drawer.filename.endsWith(".pptx") ? "" : "页" }}</span
          >
          <h2>{{ s.drawer.document_name }}</h2>
          <p class="source-full-text">{{ s.drawer.text }}</p>
          <button
            class="secondary"
            @click="
              download(
                `/versions/${s.drawer.version_id}/download`,
                s.drawer.filename,
              )
            "
          >
            <Download :size="16" /> 下载该版本原文件
          </button></template
        ><template v-else
          ><div class="drawer-file-icon"><FileText :size="34" /></div>
          <h2>{{ s.drawer.name }}</h2>
          <p class="muted">
            当前可检索：{{
              s.drawer.current_version
                ? `v${s.drawer.current_version}`
                : "尚未就绪"
            }}
          </p>
          <h3 class="version-title">版本记录</h3>
          <article
            v-for="version in s.drawer.versions"
            :key="version.id"
            class="version-card"
          >
            <div>
              <strong>版本 {{ version.version }}</strong
              ><span class="status-pill" :class="version.status">{{
                statuses[version.status]
              }}</span>
            </div>
            <p>
              {{ date(version.created_at) }} · {{ version.pages }} 页/张 ·
              {{ (version.processing_ms / 1000).toFixed(1) }} 秒
            </p>
            <small
              >{{ version.embedding_model }} ·
              {{ version.chunks }} 个片段</small
            >
            <p v-if="version.error" class="file-error">{{ version.error }}</p>
            <button
              class="text-button"
              @click="
                download(`/versions/${version.id}/download`, version.filename)
              "
            >
              <Download :size="14" /> 下载原文件
            </button>
          </article>
          <button
            v-if="canManage"
            class="danger-button"
            @click="s.modal = 'delete'"
          >
            <Trash2 :size="16" /> 删除这份资料及索引
          </button></template
        >
      </aside>
    </div>

    <div v-if="s.modal" class="modal-backdrop" @click.self="s.modal = ''">
      <section
        class="modal"
        role="dialog"
        aria-modal="true"
        :aria-label="
          {
            course: '创建课程',
            feedback: '提交反馈',
            review: '审核反馈',
            delete: '删除资料',
          }[s.modal]
        "
      >
        <button
          class="icon-button modal-close"
          aria-label="关闭弹窗"
          @click="s.modal = ''"
        >
          <X :size="19" />
        </button>
        <form v-if="s.modal === 'course'" @submit.prevent="createCourse">
          <span class="modal-icon"><BookOpen :size="24" /></span>
          <h2>创建一个课程空间</h2>
          <p>上传资料，让课程拥有自己的知识库。</p>
          <label
            >课程名称<input
              v-model="s.courseForm.name"
              required
              maxlength="100"
              placeholder="例如：数据库原理" /></label
          ><label
            >课程代码<input
              v-model="s.courseForm.code"
              required
              maxlength="30"
              placeholder="例如：CS-DB-01" /></label
          ><label
            >课程介绍<textarea
              v-model="s.courseForm.description"
              maxlength="1000"
              rows="3"
              placeholder="简要介绍课程内容"
            /></label
          ><button class="primary full-width">
            创建课程 <ArrowRight :size="16" />
          </button>
        </form>
        <form
          v-else-if="s.modal === 'feedback'"
          @submit.prevent="submitFeedback"
        >
          <span class="modal-icon"><MessageCircle :size="24" /></span>
          <h2>
            {{
              s.feedbackRating > 0
                ? "这个回答帮到你了吗？"
                : "告诉我们哪里需要改进"
            }}
          </h2>
          <p>意见将由任课教师审核，用于完善资料与测试问题。</p>
          <label
            >补充说明<textarea
              v-model="s.feedbackComment"
              rows="4"
              maxlength="1000"
              placeholder="例如：希望补充具体例子，或说明哪一处与教材不一致…"
            /></label
          ><button class="primary full-width">
            提交反馈 <ArrowRight :size="16" />
          </button>
        </form>
        <form v-else-if="s.modal === 'review'" @submit.prevent="reviewFeedback">
          <span class="modal-icon"><ShieldCheck :size="24" /></span>
          <h2>审核学习反馈</h2>
          <p>审核记录不会自动修改可信知识库。</p>
          <label
            >处理结果<select v-model="s.review.status">
              <option value="resolved">已处理 / 已采纳</option>
              <option value="dismissed">已说明 / 不采纳</option>
            </select></label
          ><label
            >处理说明<textarea
              v-model="s.review.reply"
              required
              rows="4"
              maxlength="1000"
              placeholder="记录核查结果与具体处理方式"
            /></label
          ><button class="primary full-width">
            保存审核结果 <Check :size="16" />
          </button>
        </form>
        <div v-else-if="s.modal === 'delete'">
          <span class="modal-icon danger"><Trash2 :size="24" /></span>
          <h2>删除这份课程资料？</h2>
          <p>
            将删除“{{
              s.drawer.name
            }}”的所有原文件、版本和检索索引。已有问答的证据快照仍会保留。
          </p>
          <div class="modal-actions">
            <button class="secondary" @click="s.modal = ''">保留资料</button
            ><button class="danger-button filled" @click="removeDocument">
              确认删除
            </button>
          </div>
        </div>
        <p v-if="s.error" class="inline-error" role="alert">{{ s.error }}</p>
      </section>
    </div>
    <div v-if="s.notice" class="toast" role="status">
      <Check :size="17" />{{ s.notice }}
    </div>
  </div>
</template>
