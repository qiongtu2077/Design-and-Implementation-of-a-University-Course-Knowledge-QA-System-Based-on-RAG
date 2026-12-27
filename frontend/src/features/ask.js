import { computed, reactive } from "vue";
import {
  api,
  errorMessage,
  fail,
  loadCourse,
  notify,
  onCourseChange,
  onReset,
  onTab,
  s,
} from "../workspace";
import { readEventStream } from "../lib/sse";

/** 多轮对话状态：当前对话、已完成的轮次、正在流式生成的一轮。 */
Object.assign(s, {
  question: "",
  strategy: "structure",
  mode: "hybrid",
  enhanced: false,
  showOptions: false,
  conversations: [],
  conversation: null,
  turns: [],
  pending: null,
  activeTurnId: "",
  showConversations: false,
  renamingId: "",
  renameText: "",
});
let controller = null;

/** 正在流式生成（尚未结束或失败）。 */
export const streaming = computed(
  () => !!s.pending && !s.pending.error && s.pending.stage !== "failed",
);

/** 证据侧栏展示的那一轮：默认最新一轮，可点选切换。 */
export const activeTurn = computed(() => {
  if (s.pending && s.activeTurnId === s.pending.id) return s.pending;
  return (
    s.turns.find((turn) => turn.id === s.activeTurnId) ||
    s.pending ||
    s.turns[s.turns.length - 1] ||
    null
  );
});

/** 流式要点按序拼接为与后端最终答案相同的格式。 */
export function streamedText(pending) {
  return pending.claims
    .filter((claim) => claim.text)
    .sort((left, right) => left.index - right.index)
    .map(
      (claim) =>
        claim.item ? claim.text : `${claim.text} ${claim.citations.map((number) => `[${number}]`).join("")}`,
    )
    .join("\n\n");
}

/** 清空对话界面状态。 */
function resetConversation() {
  s.conversation = null;
  s.turns = [];
  s.pending = null;
  s.activeTurnId = "";
  s.question = "";
  s.showConversations = false;
}

/** 开始新对话（不删除任何记录）；生成过程中不可切换。 */
export function newConversation() {
  if (!streaming.value) resetConversation();
}

/** 读取本人在当前课程的对话列表。 */
export async function loadConversations() {
  if (!s.courseId) return;
  const id = s.courseId;
  const rows = await api(`/conversations?course_id=${id}`);
  if (id === s.courseId) s.conversations = rows;
}

/** 打开一个对话的全部轮次；focus 为需要定位的问答 ID。 */
export async function openConversation(id, focus = "") {
  if (streaming.value) {
    notify("请等待当前回答完成");
    return;
  }
  try {
    const conversation = await api(`/conversations/${id}`);
    s.conversation = conversation;
    s.turns = conversation.turns;
    s.pending = null;
    s.activeTurnId = focus || conversation.turns.at(-1)?.id || "";
    s.showConversations = false;
    s.tab = "ask";
  } catch (error) {
    fail(error);
  }
}

/** 从问答记录打开：属于对话的进入对话，单轮历史作为只读一轮展示。 */
export async function openHistory(item) {
  if (item.conversation_id) return openConversation(item.conversation_id, item.id);
  if (streaming.value) return;
  try {
    const detail = await api(`/questions/${item.id || item}`);
    s.conversation = null;
    s.turns = [{ ...detail, refused: !!detail.refused }];
    s.pending = null;
    s.activeTurnId = detail.id;
    s.tab = "ask";
  } catch (error) {
    fail(error);
  }
}

/** 重命名对话。 */
export async function renameConversation(item) {
  if (s.renamingId !== item.id) return;
  const title = s.renameText.trim();
  s.renamingId = "";
  if (!title || title === item.title) return;
  try {
    const updated = await api(`/conversations/${item.id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
    Object.assign(item, { title: updated.title });
    if (s.conversation?.id === item.id) s.conversation.title = updated.title;
  } catch (error) {
    fail(error);
  }
}

/** 删除对话分组；其中的问答仍保留在问答记录中。 */
export async function deleteConversation() {
  const item = s.target;
  try {
    await api(`/conversations/${item.id}`, { method: "DELETE" });
    s.modal = "";
    if (s.conversation?.id === item.id) newConversation();
    await loadConversations();
    await loadCourse();
    notify("对话已删除，其中的问答仍保留在问答记录中");
  } catch (error) {
    fail(error);
  }
}

/** 流式事件写入正在生成的一轮。 */
function apply(pending, event, data) {
  if (event === "status") pending.stage = data.stage;
  else if (event === "context") {
    pending.query = data.query;
    pending.rewritten = true;
  } else if (event === "evidence") {
    pending.evidence = data.evidence;
    pending.retrieval_ms = data.retrieval_ms;
    pending.firstEvidenceMs = Math.round(performance.now() - pending.started);
  } else if (event === "delta") {
    let claim = pending.claims.find((item) => item.index === data.claim);
    if (!claim) {
      claim = { index: data.claim, text: "", citations: data.citations };
      pending.claims.push(claim);
    }
    claim.text += data.text;
    if (data.item) claim.item = data.item;
    claim.citations = data.citations;
  } else if (event === "error") throw new Error(data.detail);
}

/**
 * 提交问题：首问自动建立对话，随后以 SSE 接收检索证据、阶段状态与
 * 已通过引用校验的要点增量，done 事件给出与同步接口一致的最终结果。
 */
export async function ask(text = s.question) {
  const question = (text || "").trim();
  if (question.length < 2 || streaming.value || !s.courseId) return;
  s.error = "";
  s.tab = "ask";
  s.showOptions = false;
  try {
    if (!s.conversation) {
      s.conversation = await api("/conversations", {
        method: "POST",
        body: JSON.stringify({ course_id: s.courseId }),
      });
      s.turns = [];
    }
  } catch (error) {
    fail(error);
    return;
  }
  const pending = reactive({
    id: `pending-${Date.now()}`,
    question,
    stage: "retrieving",
    evidence: [],
    claims: [],
    query: "",
    rewritten: false,
    error: "",
    started: performance.now(),
    firstEvidenceMs: null,
  });
  s.pending = pending;
  s.activeTurnId = pending.id;
  s.question = "";
  const local = (controller = new AbortController());
  try {
    const response = await fetch("/api/questions/stream", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${s.token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        course_id: s.courseId,
        question,
        strategy: s.strategy,
        mode: s.mode,
        evidence_mode: s.enhanced && s.system.evidence_study?.enabled && s.strategy === "structure" && s.mode === "hybrid" ? "enhanced" : "legacy",
        conversation_id: s.conversation.id,
      }),
      signal: local.signal,
    });
    if (!response.ok) throw new Error(await errorMessage(response));
    let result = null;
    await readEventStream(response, (event, data) => {
      if (event === "done") result = data;
      else apply(pending, event, data);
    });
    if (!result) throw new Error("回答流意外中断，本轮未保存，请重试");
    if (s.pending !== pending) return;
    result.firstEvidenceMs = pending.firstEvidenceMs;
    s.turns.push(result);
    s.pending = null;
    s.activeTurnId = result.id;
    loadConversations().catch(() => {});
    loadCourse().catch(() => {});
  } catch (error) {
    pending.stage = "failed";
    pending.claims = [];
    pending.error =
      error.name === "AbortError"
        ? "已停止生成，本轮未保存。"
        : error.message || String(error);
    if (s.pending === pending && !s.question) s.question = question;
  } finally {
    if (controller === local) controller = null;
  }
}

/** 停止当前生成：断开连接后后端不保存未完成的一轮。 */
export function stopAsking() {
  controller?.abort();
}

/** 丢弃失败的一轮并重新提问。 */
export function retryPending() {
  const question = s.pending?.question;
  s.pending = null;
  if (question) ask(question);
}

onCourseChange(() => {
  stopAsking();
  s.enhanced = false;
  resetConversation();
  s.conversations = [];
  loadConversations().catch(() => {});
});
onTab("ask", () => loadConversations());
onReset(() => {
  stopAsking();
  s.enhanced = false;
  Object.assign(s, { conversations: [], conversation: null, turns: [], pending: null, question: "" });
});
