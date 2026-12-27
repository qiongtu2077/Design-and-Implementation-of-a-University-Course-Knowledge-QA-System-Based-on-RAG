<script setup>
import { computed, nextTick, ref, watch } from "vue";
import {
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronDown,
  CircleStop,
  Clock3,
  FileText,
  Layers,
  LibraryBig,
  LoaderCircle,
  MessagesSquare,
  Pencil,
  Plus,
  Presentation,
  Quote,
  RefreshCw,
  Search,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
  Trash2,
} from "lucide-vue-next";
import { canManage, course, inspectDocument, inspectSource, navigate, openModal, rate, s } from "../workspace";
import {
  activeTurn,
  ask,
  newConversation,
  openConversation,
  renameConversation,
  retryPending,
  stopAsking,
  streamedText,
  streaming,
} from "../features/ask";
import { STAGES, date, duration, isSlides, pageRange } from "../lib/format";
import { markdown } from "../lib/markdown";
import { sentenceSource } from "../lib/highlight";

const suggestions = [
  "TCP 和 UDP 有什么区别？",
  "TCP 三次握手是如何建立连接的？",
  "ARP 如何完成地址解析？",
  "发送时延和传播时延有什么区别？",
];
const flow = ref(null);
const hasTurns = computed(() => s.turns.length > 0 || !!s.pending);
const readyDocuments = computed(() => s.documents.filter((item) => item.current_version > 0));

/** 生成阶段的进度步骤（检索 → 生成 → 核验）。 */
const steps = [
  { key: "retrieving", label: "检索证据" },
  { key: "generating", label: "组织回答" },
  { key: "validating", label: "核验引用" },
];
function stepState(pending, key) {
  const order = steps.map((step) => step.key);
  const current = order.indexOf(pending.stage);
  const index = order.indexOf(key);
  if (pending.stage === "failed") return index === 0 && pending.evidence.length ? "done" : "";
  return index < current ? "done" : index === current ? "active" : "";
}

/** 点击回答中的引用角标，打开该轮对应编号的证据原文。 */
function openCitation(event, turn) {
  const number = Number(event.target?.dataset?.cite);
  if (!number) return;
  const item = turn.evidence.find((evidence) => evidence.number === number);
  if (item) inspectSource(item);
}

/** 同一片段可在不同结论引用不同句子，只跳到本次实际引文。 */
function openSentence(turn, number) {
  const source = sentenceSource(turn, number);
  if (source) inspectSource(source);
}

/** 选中一轮回答，证据侧栏随之切换。 */
function focusTurn(id) {
  s.activeTurnId = id;
}

/** 教师从反馈页查看的学生问答：只读，不显示本人评价按钮。 */
function isOthers(turn) {
  return !!turn.user_id && turn.user_id !== s.user?.id;
}

/** 回答的耗时说明。 */
function timing(turn) {
  return `${duration(turn.retrieval_ms + turn.generation_ms)} · 检索 ${duration(turn.retrieval_ms)}`;
}

/** 拒答依据：门槛未通过时给出度量与门槛；门槛已放行时说明是模型判定证据不足还是引用无法核验。 */
function guardNote(turn) {
  const guard = turn.config?.guard;
  if (!turn.refused || !guard) return "";
  if (guard.type === "no_evidence") return "未检索到相关片段";
  if (guard.type === "no_schedule") return "材料提及此事，但未提供明确的时间或期限";
  if (guard.type === "no_semantic_hit") return "入选片段没有进入语义检索候选，无法确认相关性";
  const bm25 = guard.type === "bm25_coverage";
  const show = (value) => (bm25 ? `${(value * 100).toFixed(0)}%` : value);
  const measure = `${bm25 ? "关键词覆盖率" : "最高语义相似度"} ${show(guard.value)}`;
  const passed = guard.passed ?? guard.value >= guard.threshold;
  if (!passed) return `${measure}，低于门槛 ${show(guard.threshold)}`;
  const reason = turn.config?.refusal_reason ?? (turn.answer?.startsWith("模型未提供可核验") ? "unverified" : "insufficient");
  return reason === "unverified"
    ? `${measure} 已达门槛 ${show(guard.threshold)}，但模型未给出可核验的有效引用`
    : `${measure} 已达门槛 ${show(guard.threshold)}，但模型判断检索到的片段不足以回答`;
}

/** 新内容出现时滚到对话底部。 */
watch(
  () => [s.turns.length, s.pending?.claims.length, s.pending?.stage],
  async () => {
    await nextTick();
    flow.value?.lastElementChild?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  },
);

/** 动态出现的输入框自动聚焦。 */
const vFocus = { mounted: (element) => element.focus() };

/** 开始重命名对话。 */
function startRename(item) {
  s.renamingId = item.id;
  s.renameText = item.title;
}
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">COURSE ASSISTANT</div>
      <h2>课程问答<span class="tiny-badge">基于知识库 · 多轮对话</span></h2>
    </div>
    <div class="conversation-controls">
      <div class="conversation-picker">
        <button
          class="secondary small"
          :aria-expanded="s.showConversations"
          :disabled="streaming"
          @click="s.showConversations = !s.showConversations"
        >
          <MessagesSquare :size="15" />
          <span class="conversation-title">{{ s.conversation?.title || "最近对话" }}</span>
          <ChevronDown :size="13" />
        </button>
        <div v-if="s.showConversations" class="conversation-menu" role="menu">
          <p v-if="!s.conversations.length" class="empty-compact">还没有对话，提一个问题就会自动创建。</p>
          <div
            v-for="item in s.conversations"
            :key="item.id"
            class="conversation-row"
            :class="{ current: s.conversation?.id === item.id }"
          >
            <form v-if="s.renamingId === item.id" @submit.prevent="renameConversation(item)">
              <input
                v-model="s.renameText"
                maxlength="60"
                aria-label="对话名称"
                v-focus
                @blur="renameConversation(item)"
                @keydown.esc="s.renamingId = ''"
              />
            </form>
            <button v-else class="conversation-open" role="menuitem" @click="openConversation(item.id)">
              <strong>{{ item.title }}</strong>
              <small>{{ item.turns }} 轮 · {{ date(item.updated_at) }}</small>
            </button>
            <button class="icon-button" aria-label="重命名对话" title="重命名" @click="startRename(item)">
              <Pencil :size="13" />
            </button>
            <button
              class="icon-button"
              aria-label="删除对话"
              title="删除对话（问答记录保留）"
              @click="openModal('conversation-delete', item)"
            >
              <Trash2 :size="13" />
            </button>
          </div>
        </div>
      </div>
      <button v-if="hasTurns" class="secondary small" :disabled="streaming" @click="newConversation()">
        <Plus :size="15" /> 新对话
      </button>
      <span v-else class="quiet-text"><ShieldCheck :size="15" /> 有来源，更可信</span>
    </div>
  </div>

  <section v-if="!hasTurns" class="welcome">
    <div class="welcome-mark">
      <BookOpen :size="28" :stroke-width="1.4" /><span class="mark-spark">✦</span>
    </div>
    <div class="eyebrow">从好奇开始，向知识靠近</div>
    <h1>每个问题，都值得一个<br /><span>有据可循</span>的答案。</h1>
    <p>在课程讲义与实验资料中寻找线索，<br class="mobile-break" />把复杂的知识，一点点弄明白。</p>
  </section>

  <section v-else class="answer-layout">
    <div ref="flow" class="conversation-flow">
      <article
        v-for="turn in s.turns"
        :key="turn.id"
        class="turn"
        :class="{ active: activeTurn?.id === turn.id }"
        @click="focusTurn(turn.id)"
      >
        <div class="question-card">
          <span class="small-label">{{ isOthers(turn) ? "学生提问" : "你的问题" }}</span>
          <h2>{{ turn.question }}</h2>
          <p v-if="turn.retrieval_query && turn.retrieval_query !== turn.question" class="rewrite-note">
            <Search :size="12" /> 结合上文检索：{{ turn.retrieval_query }}
          </p>
        </div>
        <div class="answer-card">
          <div class="answer-author">
            <span class="assistant-avatar"><BookOpen :size="20" /></span><strong>知课助教</strong
            ><span class="tiny-badge" :class="{ amber: turn.refused }">{{
              turn.answer_details?.status === "invalid" ? "引用无法核查" : turn.refused ? "依据不足" : turn.answer_details?.status === "partial" ? "部分作答" : "课程资料回答"
            }}</span>
          </div>
          <div v-if="!turn.refused && turn.answer_details?.items?.length" class="aspect-answer">
            <section v-for="part in turn.answer_details.items" :key="part.aspect">
              <h4 v-if="turn.answer_details.items.length > 1">{{ part.label }}</h4>
              <p v-for="(claim, index) in part.statements" :key="index">
                {{ claim.text }}<span v-if="claim.needs_calculation" class="panel-note">（推导值需核算）</span>
                <button v-for="n in claim.sentence_ids" :key="n" class="source-jump" type="button"
                  :aria-label="'查看依据 ' + n + '，第' + turn.answer_details.sources[n].pages.join('、') + '页'"
                  @click.stop="openSentence(turn, n)">[{{ turn.answer_details.sources[n].evidence }}] 第{{ turn.answer_details.sources[n].pages.join('、') }}页</button>
              </p>
              <p v-if="part.blocked.length" class="panel-note">该项有引用未通过核查。</p>
              <p v-else-if="!part.statements.length" class="panel-note">该项资料不足。</p>
            </section>
          </div>
          <div v-else class="markdown" @click="openCitation($event, turn)" v-html="markdown(turn.answer, true)"></div>
          <p v-if="turn.config?.fallback" class="panel-note">本轮使用原方案，{{ turn.config.fallback }}。</p>
          <p v-if="guardNote(turn)" class="guard-note">拒答依据：{{ guardNote(turn) }}</p>
          <div class="answer-footer">
            <span><Clock3 :size="13" /> {{ timing(turn) }} · {{ turn.tokens }} tokens</span>
            <div v-if="!isOthers(turn)">
              <button class="icon-button" aria-label="回答有帮助" title="有帮助" @click.stop="rate(turn.id, 1)">
                <ThumbsUp :size="16" /></button
              ><button class="icon-button" aria-label="回答需改进" title="需改进" @click.stop="rate(turn.id, -1)">
                <ThumbsDown :size="16" />
              </button>
            </div>
          </div>
        </div>
      </article>

      <article
        v-if="s.pending"
        class="turn pending"
        :class="{ active: activeTurn?.id === s.pending.id }"
        @click="focusTurn(s.pending.id)"
      >
        <div class="question-card">
          <span class="small-label">你的问题</span>
          <h2>{{ s.pending.question }}</h2>
          <p v-if="s.pending.rewritten" class="rewrite-note">
            <Search :size="12" /> 结合上文检索：{{ s.pending.query }}
          </p>
        </div>
        <div class="answer-card">
          <div class="answer-author">
            <span class="assistant-avatar"><BookOpen :size="20" /></span><strong>知课助教</strong>
            <ol class="stream-steps" aria-label="回答进度">
              <li v-for="step in steps" :key="step.key" :class="stepState(s.pending, step.key)">
                <Check v-if="stepState(s.pending, step.key) === 'done'" :size="11" />
                <LoaderCircle v-else-if="stepState(s.pending, step.key) === 'active'" :size="11" class="spin" />
                {{ step.label }}
              </li>
            </ol>
          </div>
          <div v-if="streamedText(s.pending)" class="markdown streaming" v-html="markdown(streamedText(s.pending), true)"></div>
          <p v-else-if="!s.pending.error" class="stream-wait">
            {{ STAGES[s.pending.stage] }}<span class="thinking-dots">…</span>
            <small v-if="s.pending.evidence.length">已找到 {{ s.pending.evidence.length }} 条证据，可在右侧先行查看</small>
          </p>
          <div v-if="s.pending.error" class="inline-error" role="alert">
            {{ s.pending.error }}
            <button class="text-button" @click.stop="retryPending()"><RefreshCw :size="13" /> 重新提问</button>
          </div>
          <div v-else class="answer-footer">
            <span>只展示已通过引用编号校验的要点，完成后以最终核验结果为准</span>
            <button class="secondary small" @click.stop="stopAsking()"><CircleStop :size="14" /> 停止生成</button>
          </div>
        </div>
      </article>
      <p class="answer-disclaimer"><ShieldCheck :size="13" /> 引用对应实际资料片段；点击角标或右侧证据可核对原文。</p>
    </div>

    <aside class="evidence-panel">
      <div class="evidence-heading">
        <span><Quote :size="16" /> {{ activeTurn && s.turns.length + (s.pending ? 1 : 0) > 1 ? "所选回答的证据" : "本次检索证据" }}</span
        ><b>{{ activeTurn?.evidence?.length || 0 }}</b>
      </div>
      <p class="evidence-hint">点击片段，查看对应版本的完整原文并高亮定位。</p>
      <p v-if="activeTurn?.firstEvidenceMs" class="evidence-hint">证据首包 {{ duration(activeTurn.firstEvidenceMs) }}</p>
      <button
        v-for="item in activeTurn?.evidence || []"
        :key="item.id"
        class="evidence-card"
        :class="{ cited: item.cited }"
        @click="inspectSource(item)"
      >
        <div>
          <span class="evidence-number">{{ item.number }}</span><strong>{{ item.document_name }}</strong
          ><ArrowUpRight :size="14" />
        </div>
        <span class="source-location"
          >v{{ item.version }} · {{ pageRange(item) }}
          <span v-if="item.cited" class="cited-label">已引用</span></span
        >
        <p>{{ item.text }}</p>
      </button>
      <div v-if="activeTurn && !activeTurn.evidence?.length" class="empty-compact">
        {{ activeTurn.stage === "retrieving" ? "正在检索…" : "本次没有检索到可用证据" }}
      </div>
    </aside>
  </section>

  <form class="question-composer" :class="{ 'after-answer': hasTurns }" @submit.prevent="ask()">
    <div class="composer-course">
      <span class="status-dot"></span>{{ course?.name || "请先选择课程" }}<span
        >· {{ course?.document_count || 0 }} 份已就绪资料<template v-if="s.conversation">
          · 追问会结合本对话最近 3 轮</template
        ></span
      >
    </div>
    <textarea
      v-model="s.question"
      aria-label="输入课程问题"
      :disabled="streaming || !s.courseId"
      :placeholder="hasTurns ? '继续追问，例如：它和 UDP 相比呢？' : '有什么想弄明白的？试着问一个课程问题…'"
      rows="2"
      maxlength="1000"
      @keydown.ctrl.enter.prevent="ask()"
    ></textarea>
    <div class="composer-bottom">
      <button type="button" class="retrieval-select" :aria-expanded="s.showOptions" @click="s.showOptions = !s.showOptions">
        <Layers :size="15" />{{ s.enhanced && s.system.evidence_study?.enabled ? "增强问答" : s.mode === "hybrid" ? "融合检索" : s.mode === "vector" ? "向量检索" : "关键词检索" }}<ChevronDown
          :size="13"
      /></button>
      <span class="composer-shortcut">Ctrl + Enter 发送</span>
      <button
        v-if="streaming"
        type="button"
        class="send-button"
        aria-label="停止生成"
        title="停止生成"
        @click="stopAsking()"
      >
        <CircleStop :size="20" />
      </button>
      <button v-else class="send-button" aria-label="发送问题" :disabled="s.question.trim().length < 2 || !s.courseId">
        <ArrowRight :size="22" />
      </button>
    </div>
    <div v-if="s.showOptions" class="retrieval-options">
      <label
        >分块方式<select v-model="s.strategy" @change="s.enhanced = false">
          <option value="structure">结构感知分块</option>
          <option value="fixed">固定长度分块</option>
        </select></label
      ><label
        >检索方式<select v-model="s.mode" @change="s.enhanced = false">
          <option value="hybrid">BM25 + 向量 · RRF 融合</option>
          <option value="vector">向量语义检索</option>
          <option value="bm25">BM25 关键词检索</option>
        </select></label
      >
      <label v-if="s.system.evidence_study?.enabled && s.strategy === 'structure' && s.mode === 'hybrid'">
        证据组织<select v-model="s.enhanced" aria-label="证据组织">
          <option :value="false">原方案</option>
          <option :value="true">增强问答 · {{ s.system.evidence_study.stages[s.system.evidence_study.stage] }}</option>
        </select>
      </label>
    </div>
  </form>

  <template v-if="!hasTurns">
    <div class="suggestions-title"><span>不妨从这里开始</span><span>探索 {{ course?.name || "课程" }}</span></div>
    <div class="suggestion-grid">
      <button v-for="(text, index) in suggestions" :key="text" :disabled="!s.courseId" @click="ask(text)">
        <span class="suggestion-index">0{{ index + 1 }}</span><span>{{ text }}</span><ArrowUpRight :size="16" />
      </button>
    </div>
    <div class="knowledge-overview">
      <div class="section-mini-heading">
        <span><LibraryBig :size="16" /> 你的课程知识库</span
        ><button @click="navigate('documents')">全部资料 <ArrowRight :size="14" /></button>
      </div>
      <div class="overview-documents">
        <button v-for="item in readyDocuments.slice(0, 2)" :key="item.id" @click="inspectDocument(item)">
          <span class="file-icon" :class="{ ppt: isSlides(item.filename) }"
            ><Presentation v-if="isSlides(item.filename)" :size="20" /><FileText v-else :size="20" /></span
          ><span
            ><strong>{{ item.name }}</strong
            ><small>{{ item.pages }} {{ isSlides(item.filename) ? "张幻灯片" : "页" }} · 已加入知识库</small></span
          ><span class="ready-tick"><Check :size="13" /></span>
        </button>
        <div v-if="!s.documents.length" class="empty-compact">
          {{ canManage ? "上传第一份课程资料，开始构建知识库。" : "教师尚未上传课程资料。" }}
        </div>
      </div>
    </div>
  </template>
</template>

<style scoped>
.aspect-answer { overflow-wrap: anywhere; line-height: 1.85; }
.aspect-answer section + section { border-top: 1px solid var(--line); margin-top: 12px; padding-top: 12px; }
.aspect-answer p, .aspect-answer h4 { margin: 4px 0; }
.source-jump { padding: 2px 7px; margin-inline-start: 5px; color: var(--green-dark); background: var(--mint); border-radius: 6px; font-size: 12px; }
.retrieval-options { flex-wrap: wrap; }
.retrieval-options label { min-width: min(100%, 145px); }
@media (max-width: 520px) {
  .page-heading { flex-wrap: wrap; gap: 12px; }
  .page-heading .conversation-controls { width: 100%; justify-content: space-between; }
  .page-heading h2 { white-space: nowrap; }
  .page-heading .tiny-badge { white-space: normal; }
}
</style>
