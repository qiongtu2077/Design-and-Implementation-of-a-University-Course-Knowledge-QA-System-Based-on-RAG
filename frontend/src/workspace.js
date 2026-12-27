import { computed, reactive } from "vue";

/** 课程工作台的共享状态：所有页面组件读写同一个响应式对象。 */
export const s = reactive({
  token: sessionStorage.getItem("ragqa-token") || "",
  user: null,
  ready: false,
  loginBusy: false,
  login: { username: "teacher", password: "teacher123", name: "", class_code: "" },
  register: false,
  tab: "ask",
  courseId: "",
  courses: [],
  documents: [],
  history: [],
  feedback: [],
  experiments: [],
  system: {},
  modelForm: { chat_model: "", keep_alive: "30s" },
  systemBusy: "",
  notice: "",
  error: "",
  search: "",
  uploadBusy: false,
  uploadProgress: 0,
  updateId: "",
  drawer: null,
  modal: "",
  target: null,
  courseForm: { name: "", code: "", description: "" },
  courseEdit: { name: "", description: "" },
  deleteConfirm: "",
  feedbackComment: "",
  feedbackRating: 1,
  feedbackTarget: "",
  review: { id: "", status: "resolved", reply: "" },
  passwordForm: { old_password: "", new_password: "", confirm: "" },
});

export const course = computed(() =>
  s.courses.find((item) => item.id === s.courseId),
);
export const isTeacher = computed(() => s.user?.role === "teacher");
/** 仅课程所属教师可管理资料、实验、班级与教学概览。 */
export const canManage = computed(
  () => isTeacher.value && course.value?.teacher_id === s.user?.id,
);
export const visibleDocuments = computed(() =>
  s.documents.filter((item) =>
    item.name.toLowerCase().includes(s.search.toLowerCase()),
  ),
);
export const pendingFeedback = computed(
  () => s.feedback.filter((item) => item.status === "pending").length,
);
export const maxUploadMb = computed(() => s.system.max_upload_mb || 500);

// 功能模块在导入时注册：切换课程、进入页面、定时轮询与退出登录时各自刷新或清理。
const courseHooks = [];
const tabHooks = {};
const pollers = [];
const resetHooks = [];
export const onCourseChange = (fn) => courseHooks.push(fn);
export const onTab = (tab, fn) => (tabHooks[tab] = fn);
export const onPoll = (fn) => pollers.push(fn);
export const onReset = (fn) => resetHooks.push(fn);
let timer, noticeTimer;

// -------------------- 请求与状态提示 -------------------- //
/** 把 FastAPI 的错误响应整理成可读的中文提示。 */
export function detailText(data, status) {
  const detail = data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail
      .map((item) => String(item.msg || "").replace(/^Value error, /, ""))
      .join("；");
  return status ? `请求失败（HTTP ${status}）` : "";
}

/** 读取失败响应的错误说明，非 JSON 响应给出状态码。 */
export async function errorMessage(response) {
  try {
    return detailText(await response.json(), response.status);
  } catch {
    return `请求失败（HTTP ${response.status}）`;
  }
}

/** 统一处理数据和文件请求的认证与错误，登录失效时退出工作台。 */
export async function request(path, options = {}) {
  const headers = {
    ...(s.token ? { Authorization: `Bearer ${s.token}` } : {}),
    ...options.headers,
  };
  if (options.body && !(options.body instanceof FormData))
    headers["Content-Type"] = "application/json";
  const response = await fetch(`/api${path}`, { ...options, headers });
  if (!response.ok) {
    const message = await errorMessage(response);
    if (response.status === 401 && !path.startsWith("/auth/login"))
      signOut(false);
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response;
}

/** 读取后端接口返回的 JSON 数据。 */
export async function api(path, options) {
  const response = await request(path, options);
  return response.json();
}

/** 带上传进度的表单提交（fetch 无法报告上传进度）。 */
export function uploadForm(path, form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${path}`);
    if (s.token) xhr.setRequestHeader("Authorization", `Bearer ${s.token}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      let data = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        data = null;
      }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data);
      if (xhr.status === 401) signOut(false);
      reject(new Error(detailText(data, xhr.status)));
    };
    xhr.onerror = () =>
      reject(
        new Error(
          "上传中断：网络连接失败，或服务器因文件超过大小上限提前关闭了连接",
        ),
      );
    xhr.send(form);
  });
}

/** 在页面底部显示一次操作结果。 */
export function notify(message) {
  s.notice = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (s.notice = ""), 4000);
}

/** 将失败请求写入持续可见的错误提示。 */
export function fail(error) {
  s.error = error.message || String(error);
}

/** 打开弹窗前清除旧错误，可附带操作对象。 */
export function openModal(name, target = null) {
  s.error = "";
  s.target = target;
  s.modal = name;
}

// -------------------- 课程上下文与身份 -------------------- //
/** 加载当前课程的共享数据；教师附带实验列表。 */
export async function loadCourse() {
  if (!s.courseId) return;
  const id = s.courseId;
  const paths = [
    `/courses/${id}/documents`,
    `/questions?course_id=${id}`,
    `/feedback?course_id=${id}`,
  ];
  if (canManage.value) paths.push(`/experiments?course_id=${id}`);
  const results = await Promise.all(paths.map((path) => api(path)));
  if (id !== s.courseId) return;
  [s.documents, s.history, s.feedback] = results;
  s.experiments = results[3] || [];
}

/** 重新读取课程列表（资料数、班级等统计）。 */
export async function refreshCourses() {
  s.courses = await api("/courses");
}

/** 切换课程：清空与旧课程绑定的页面状态后加载新课程数据。 */
export async function selectCourse(id) {
  s.courseId = id;
  sessionStorage.setItem("ragqa-course", id);
  s.drawer = null;
  try {
    for (const hook of courseHooks) hook();
    await loadCourse();
    await tabHooks[s.tab]?.();
  } catch (error) {
    fail(error);
  }
}

/** 加载身份、课程及实际模型服务状态。 */
export async function initialize() {
  try {
    s.user = await api("/auth/me");
    [s.courses] = await Promise.all([api("/courses"), refreshSystem(true)]);
    const saved = sessionStorage.getItem("ragqa-course");
    await selectCourse(
      s.courses.some((item) => item.id === saved)
        ? saved
        : s.courses[0]?.id || "",
    );
  } catch (error) {
    fail(error);
  } finally {
    s.ready = true;
  }
}

/** 登录或注册学生账号（可选班级加入码）后进入课程工作台。 */
export async function signIn() {
  s.loginBusy = true;
  s.error = "";
  try {
    const body = s.register
      ? { ...s.login, class_code: s.login.class_code.trim() || null }
      : { username: s.login.username, password: s.login.password };
    const data = await api(s.register ? "/auth/register" : "/auth/login", {
      method: "POST",
      body: JSON.stringify(body),
    });
    s.token = data.token;
    sessionStorage.setItem("ragqa-token", data.token);
    s.tab = "ask";
    await initialize();
  } catch (error) {
    fail(error);
  } finally {
    s.loginBusy = false;
  }
}

/** 撤销登录并清空当前用户的页面状态。 */
export async function signOut(revoke = true) {
  if (revoke && s.token)
    await api("/auth/logout", { method: "POST" }).catch(() => {});
  for (const hook of resetHooks) hook();
  Object.assign(s, {
    token: "",
    user: null,
    drawer: null,
    modal: "",
    tab: "ask",
    courseId: "",
    courses: [],
    documents: [],
    history: [],
    feedback: [],
    experiments: [],
  });
  sessionStorage.removeItem("ragqa-token");
}

/** 修改本人密码；成功后其他设备上的登录会话失效。 */
export async function changePassword() {
  const form = s.passwordForm;
  if (form.new_password !== form.confirm) {
    s.error = "两次输入的新密码不一致";
    return;
  }
  try {
    await api("/auth/change-password", {
      method: "POST",
      body: JSON.stringify({
        old_password: form.old_password,
        new_password: form.new_password,
      }),
    });
    s.modal = "";
    s.passwordForm = { old_password: "", new_password: "", confirm: "" };
    notify("密码已修改，其他设备上的登录已退出");
  } catch (error) {
    fail(error);
  }
}

/** 切换业务页面并刷新该页面的数据。 */
export async function navigate(tab) {
  s.tab = tab;
  s.search = "";
  s.error = "";
  try {
    if (tab === "settings") await refreshSystem(true);
    else await loadCourse();
    await tabHooks[tab]?.();
  } catch (error) {
    fail(error);
  }
}

// -------------------- 课程管理 -------------------- //
/** 创建课程并自动切换过去。 */
export async function createCourse() {
  try {
    const created = await api("/courses", {
      method: "POST",
      body: JSON.stringify(s.courseForm),
    });
    await refreshCourses();
    s.modal = "";
    await selectCourse(created.id);
    s.courseForm = { name: "", code: "", description: "" };
    notify("课程已创建，可以上传第一份资料了");
  } catch (error) {
    fail(error);
  }
}

/** 打开课程编辑弹窗并填入当前信息。 */
export function editCourse() {
  s.courseEdit = {
    name: course.value?.name || "",
    description: course.value?.description || "",
  };
  openModal("course-edit");
}

/** 保存课程名称与简介（课程代码不可修改）。 */
export async function updateCourse() {
  try {
    await api(`/courses/${s.courseId}`, {
      method: "PATCH",
      body: JSON.stringify(s.courseEdit),
    });
    await refreshCourses();
    s.modal = "";
    notify("课程信息已更新");
  } catch (error) {
    fail(error);
  }
}

/** 输入课程代码确认后删除课程，历史问答快照保留。 */
export async function deleteCourse() {
  try {
    const result = await api(
      `/courses/${s.courseId}?confirm=${encodeURIComponent(s.deleteConfirm)}`,
      { method: "DELETE" },
    );
    s.modal = "";
    s.deleteConfirm = "";
    await refreshCourses();
    await selectCourse(s.courses[0]?.id || "");
    notify(
      `课程已删除：${result.deleted.documents} 份资料、${result.deleted.classes} 个班级；${result.retained}`,
    );
  } catch (error) {
    fail(error);
  }
}

// -------------------- 资料管理 -------------------- //
/** 前端预检文件大小与格式，再带进度上传；处理状态由后台持续更新。 */
export async function upload(file) {
  if (!file) return;
  const limit = maxUploadMb.value;
  s.error = "";
  if (file.size > limit * 1024 * 1024) {
    s.error = `文件大小超过 ${limit} MB 上限，请压缩或拆分后上传`;
    return;
  }
  if (!file.size) {
    s.error = "请选择非空的资料文件";
    return;
  }
  s.uploadBusy = true;
  s.uploadProgress = 0;
  const form = new FormData();
  form.append("file", file);
  try {
    await uploadForm(
      `/courses/${s.courseId}/documents${s.updateId ? `?document_id=${s.updateId}` : ""}`,
      form,
      (value) => (s.uploadProgress = value),
    );
    notify("资料已上传，正在解析与构建索引");
    await loadCourse();
  } catch (error) {
    fail(error);
  } finally {
    s.uploadBusy = false;
    s.updateId = "";
  }
}

/** 删除抽屉中选中的资料。 */
export async function removeDocument() {
  try {
    await api(`/documents/${s.drawer.id}`, { method: "DELETE" });
    s.modal = "";
    s.drawer = null;
    await loadCourse();
    await refreshCourses();
    notify("资料及索引已删除，历史证据仍保留");
  } catch (error) {
    fail(error);
  }
}

/** 重试处理失败的最新版本。 */
export async function retry(item) {
  try {
    await api(`/versions/${item.version_id}/retry`, { method: "POST" });
    await loadCourse();
    notify("已重新开始处理");
  } catch (error) {
    fail(error);
  }
}

/** 展开资料的完整版本记录、告警与处理明细。 */
export async function inspectDocument(item) {
  try {
    s.drawer = {
      ...item,
      type: "versions",
      versions: await api(`/documents/${item.id}/versions`),
    };
  } catch (error) {
    fail(error);
  }
}

/**
 * 打开对应版本的原文页。evidence 为触发打开的证据片段（含页码范围与文本），
 * 用于高亮与限定翻页范围内的继续高亮。
 */
export async function inspectSource(evidence, page = evidence.page_start) {
  try {
    const source = await api(`/sources/${evidence.version_id}/${page}`);
    s.drawer = { ...source, type: "source", version_id: evidence.version_id, evidence };
  } catch (error) {
    if (error.status === 404 && evidence.text) {
      s.drawer = { ...evidence, type: "source", number: page, evidence, snapshot: true };
      return;
    }
    fail(error);
  }
}

/** 使用认证请求下载资料、实验结果或标注模板。 */
export async function download(path, filename) {
  try {
    const response = await request(path);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    fail(error);
  }
}

// -------------------- 反馈审核 -------------------- //
/** 打开对某轮回答的评价弹窗。 */
export function rate(questionId, value) {
  s.feedbackTarget = questionId;
  s.feedbackRating = value;
  s.feedbackComment = "";
  openModal("feedback");
}

/** 将回答意见提交给任课教师审核。 */
export async function submitFeedback() {
  try {
    await api(`/questions/${s.feedbackTarget}/feedback`, {
      method: "POST",
      body: JSON.stringify({
        rating: s.feedbackRating,
        comment: s.feedbackComment,
      }),
    });
    s.modal = "";
    notify("感谢反馈，已提交教师审核");
    await loadCourse();
  } catch (error) {
    fail(error);
  }
}

/** 保存教师审核状态与处理说明（不改动知识库）。 */
export async function reviewFeedback() {
  try {
    await api(`/feedback/${s.review.id}`, {
      method: "PATCH",
      body: JSON.stringify(s.review),
    });
    s.modal = "";
    await loadCourse();
    notify("审核结果已保存");
  } catch (error) {
    fail(error);
  }
}

// -------------------- 模型与资源控制 -------------------- //
/** 刷新模型驻留状态，进入页面时同步设置表单。 */
export async function refreshSystem(syncForm = false) {
  s.system = await api("/system");
  if (syncForm)
    s.modelForm = {
      chat_model: s.system.chat_model,
      keep_alive: s.system.keep_alive,
    };
}

/** 保存回答模型与驻留时间。 */
export async function saveModelSettings() {
  s.systemBusy = "save";
  s.error = "";
  try {
    s.system = await api("/system/model", {
      method: "PATCH",
      body: JSON.stringify(s.modelForm),
    });
    notify(`已保存：${s.system.chat_model}，空闲驻留 ${s.system.keep_alive}`);
  } catch (error) {
    fail(error);
  } finally {
    s.systemBusy = "";
  }
}

/** 卸载本系统驻留的模型。 */
export async function releaseModels() {
  s.systemBusy = "release";
  s.error = "";
  try {
    const result = await api("/system/release", { method: "POST" });
    s.system = result.system;
    notify(
      result.released.length
        ? "模型已释放，下次提问时自动加载"
        : "当前没有需要释放的模型",
    );
  } catch (error) {
    fail(error);
  } finally {
    s.systemBusy = "";
  }
}

// -------------------- 生命周期 -------------------- //
/** 定时刷新：资料处理、实验运行与各功能模块登记的后台任务。 */
async function poll() {
  if (!s.user) return;
  try {
    if (s.tab === "settings" && !s.systemBusy) await refreshSystem();
    if (
      s.courseId &&
      (s.documents.some((item) => ["queued", "processing"].includes(item.status)) ||
        s.experiments.some((item) => item.status === "running"))
    ) {
      await loadCourse();
      await refreshCourses();
    }
    for (const poller of pollers) await poller();
  } catch (error) {
    fail(error);
  }
}

/** 应用挂载时恢复登录并开始轮询。 */
export async function startWorkspace() {
  if (s.token) await initialize();
  else s.ready = true;
  timer = setInterval(poll, 3000);
}

/** 应用卸载时停止计时器。 */
export function stopWorkspace() {
  clearInterval(timer);
  clearTimeout(noticeTimer);
}
