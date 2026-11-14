import { computed, reactive, onMounted, onUnmounted } from "vue";

/** 组织课程工作台的业务状态、请求与页面操作。 */
export function useWorkspace() {
  const s = reactive({
    token: sessionStorage.getItem("ragqa-token") || "",
    user: null,
    ready: false,
    loginBusy: false,
    login: { username: "teacher", password: "teacher123", name: "" },
    register: false,
    tab: "ask",
    courseId: "",
    courses: [],
    documents: [],
    history: [],
    feedback: [],
    experiments: [],
    experimentId: "",
    system: {},
    modelForm: { chat_model: "", keep_alive: "30s" },
    systemBusy: "",
    question: "",
    answer: null,
    asking: false,
    strategy: "structure",
    mode: "hybrid",
    showOptions: false,
    search: "",
    notice: "",
    error: "",
    uploadBusy: false,
    updateId: "",
    drawer: null,
    modal: "",
    courseForm: { name: "", code: "", description: "" },
    feedbackComment: "",
    feedbackRating: 1,
    split: "test",
    generateAnswers: false,
    dataset: null,
    experimentBusy: false,
    review: { id: "", status: "resolved", reply: "" },
  });
  const course = computed(() =>
    s.courses.find((item) => item.id === s.courseId),
  );
  const canManage = computed(
    () => s.user?.role === "teacher" && course.value?.teacher_id === s.user.id,
  );
  const visibleDocuments = computed(() =>
    s.documents.filter((item) =>
      item.name.toLowerCase().includes(s.search.toLowerCase()),
    ),
  );
  const suggestions = [
    "TCP 和 UDP 有什么区别？",
    "TCP 三次握手是如何建立连接的？",
    "ARP 如何完成地址解析？",
    "发送时延和传播时延有什么区别？",
  ];
  let timer, noticeTimer;

  // -------------------- 请求与状态提示 -------------------- //
  /** 请求明确的后端 API 契约并显示可读错误。 */
  async function api(path, options = {}) {
    const headers = {
      ...(s.token ? { Authorization: `Bearer ${s.token}` } : {}),
      ...options.headers,
    };
    if (options.body && !(options.body instanceof FormData))
      headers["Content-Type"] = "application/json";
    const response = await fetch(`/api${path}`, { ...options, headers });
    if (!response.ok) {
      const data = await response.json();
      if (response.status === 401 && !path.includes("/auth/login"))
        signOut(false);
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : data.detail.map((item) => item.msg).join("；"),
      );
    }
    return response.json();
  }

  /** 在页面中显示一次操作结果。 */
  function notify(message) {
    s.notice = message;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => {
      s.notice = "";
    }, 4000);
  }

  /** 将失败请求写入持续可见的错误提示。 */
  function fail(error) {
    s.error = error.message;
  }

  // -------------------- 课程上下文与身份 -------------------- //
  /** 加载当前课程各业务视图，角色决定教师数据的可见范围。 */
  async function loadCourse() {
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

  /** 切换课程时清空当前问题，确保页面证据归属一致。 */
  async function selectCourse(id) {
    if (s.asking) {
      notify("请等待当前回答完成后切换课程");
      return;
    }
    s.courseId = id;
    sessionStorage.setItem("ragqa-course", id);
    s.answer = null;
    s.question = "";
    s.dataset = null;
    try {
      await loadCourse();
    } catch (error) {
      fail(error);
    }
  }

  /** 加载身份、课程及实际模型服务状态。 */
  async function initialize() {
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

  /** 登录或注册学生账号后进入课程工作台。 */
  async function signIn() {
    s.loginBusy = true;
    s.error = "";
    try {
      const data = await api(s.register ? "/auth/register" : "/auth/login", {
        method: "POST",
        body: JSON.stringify(s.login),
      });
      s.token = data.token;
      sessionStorage.setItem("ragqa-token", data.token);
      await initialize();
    } catch (error) {
      fail(error);
    } finally {
      s.loginBusy = false;
    }
  }

  /** 撤销登录并清空当前用户的页面状态。 */
  async function signOut(revoke = true) {
    if (revoke && s.token)
      await api("/auth/logout", { method: "POST" }).catch(fail);
    s.token = "";
    s.user = null;
    s.answer = null;
    s.drawer = null;
    s.modal = "";
    s.tab = "ask";
    s.courses = [];
    s.documents = [];
    s.history = [];
    s.feedback = [];
    s.experiments = [];
    sessionStorage.removeItem("ragqa-token");
  }

  /** 切换业务页面并刷新可变数据。 */
  async function navigate(tab) {
    s.tab = tab;
    s.search = "";
    s.error = "";
    try {
      if (tab === "settings") await refreshSystem(true);
      else await loadCourse();
    } catch (error) {
      fail(error);
    }
  }

  // -------------------- 模型与资源控制 -------------------- //
  /** 刷新实际驻留状态，只有进入页面时同步设置表单。 */
  async function refreshSystem(syncForm = false) {
    s.system = await api("/system");
    if (syncForm) {
      s.modelForm = {
        chat_model: s.system.chat_model,
        keep_alive: s.system.keep_alive,
      };
    }
  }

  /** 保存回答模型与驻留时间，新的请求立即使用该配置。 */
  async function saveModelSettings() {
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

  /** 卸载本系统驻留模型并显示 Ollama 返回的实际释放结果。 */
  async function releaseModels() {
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

  // -------------------- 问答交互 -------------------- //
  /** 使用选定的真实检索与生成配置提交问题。 */
  async function ask(text = s.question) {
    if (!text.trim() || s.asking || !s.courseId) return;
    s.question = text;
    s.asking = true;
    s.error = "";
    s.tab = "ask";
    s.answer = null;
    try {
      s.answer = await api("/questions", {
        method: "POST",
        body: JSON.stringify({
          course_id: s.courseId,
          question: text,
          strategy: s.strategy,
          mode: s.mode,
        }),
      });
      s.feedbackComment = "";
      await loadCourse();
      await refreshSystem();
    } catch (error) {
      fail(error);
    } finally {
      s.asking = false;
    }
  }

  /** 展开带历史证据快照的一次回答。 */
  async function openHistory(id) {
    try {
      s.answer = await api(`/questions/${id}`);
      s.question = s.answer.question;
      s.tab = "ask";
    } catch (error) {
      fail(error);
    }
  }

  // -------------------- 课程与资料管理 -------------------- //
  /** 保存课程信息并自动切换到新课程。 */
  async function createCourse() {
    try {
      const created = await api("/courses", {
        method: "POST",
        body: JSON.stringify(s.courseForm),
      });
      s.courses = await api("/courses");
      s.modal = "";
      await selectCourse(created.id);
      s.courseForm = { name: "", code: "", description: "" };
      notify("课程已创建，可以上传第一份资料了");
    } catch (error) {
      fail(error);
    }
  }

  /** 上传文件或替换选定资料，处理状态由后台持续更新。 */
  async function upload(event) {
    const file = event.target.files[0];
    if (!file) return;
    s.uploadBusy = true;
    s.error = "";
    const form = new FormData();
    form.append("file", file);
    try {
      await api(
        `/courses/${s.courseId}/documents${s.updateId ? `?document_id=${s.updateId}` : ""}`,
        { method: "POST", body: form },
      );
      notify("资料已上传，正在解析与构建索引");
      await loadCourse();
    } catch (error) {
      fail(error);
    } finally {
      s.uploadBusy = false;
      s.updateId = "";
      event.target.value = "";
    }
  }

  /** 删除已明确选中的资料。 */
  async function removeDocument() {
    try {
      await api(`/documents/${s.drawer.id}`, { method: "DELETE" });
      s.modal = "";
      s.drawer = null;
      await loadCourse();
      s.courses = await api("/courses");
      notify("资料及索引已删除，历史证据仍保留");
    } catch (error) {
      fail(error);
    }
  }

  /** 重试资料处理失败的最新版本。 */
  async function retry(item) {
    try {
      await api(`/versions/${item.version_id}/retry`, { method: "POST" });
      await loadCourse();
      notify("已重新开始处理");
    } catch (error) {
      fail(error);
    }
  }

  /** 展开资料的完整版本处理记录。 */
  async function inspectDocument(item) {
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

  /** 从证据卡打开对应版本与页码的原文。 */
  async function inspectSource(item) {
    try {
      s.drawer = {
        ...(await api(`/sources/${item.version_id}/${item.page_start}`)),
        type: "source",
        version_id: item.version_id,
      };
    } catch (error) {
      fail(error);
    }
  }

  /** 使用认证请求下载资料、实验结果或标注模板。 */
  async function download(path, filename) {
    try {
      const response = await fetch(`/api${path}`, {
        headers: { Authorization: `Bearer ${s.token}` },
      });
      if (!response.ok) throw new Error((await response.json()).detail);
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

  // -------------------- 反馈审核与对比实验 -------------------- //
  /** 将回答意见提交给任课教师审核。 */
  async function submitFeedback() {
    try {
      await api(`/questions/${s.answer.id}/feedback`, {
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

  /** 保存教师审核状态和具体处理说明。 */
  async function reviewFeedback() {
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

  /** 导入教师提供的真实课程 JSON 标注文件。 */
  async function importDataset(event) {
    try {
      s.dataset = JSON.parse(await event.target.files[0].text());
      notify(`已导入：${s.dataset.name}`);
    } catch (error) {
      s.error = `标注文件读取失败：${error.message}`;
    }
    event.target.value = "";
  }

  /** 创建可后台追踪的四组检索与可选生成实验。 */
  async function startExperiment() {
    s.experimentBusy = true;
    s.error = "";
    try {
      const experiment = await api("/experiments", {
        method: "POST",
        body: JSON.stringify({
          course_id: s.courseId,
          split: s.split,
          generate_answers: s.generateAnswers,
          dataset: s.dataset,
        }),
      });
      s.experimentId = experiment.id;
      await loadCourse();
      notify("实验已开始，完成后可导出逐题结果与评分表");
    } catch (error) {
      fail(error);
    } finally {
      s.experimentBusy = false;
    }
  }

  // -------------------- 页面生命周期 -------------------- //
  /** 格式化本地时间供历史记录与资料版本展示。 */
  function date(value) {
    return new Date(value).toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  onMounted(async () => {
    if (s.token) await initialize();
    else s.ready = true;
    timer = setInterval(async () => {
      if (!s.user) return;
      try {
        if (s.tab === "settings" && !s.systemBusy) await refreshSystem();
        if (
          s.courseId &&
          (s.documents.some((item) =>
            ["queued", "processing"].includes(item.status),
          ) ||
            s.experiments.some((item) => item.status === "running"))
        ) {
          await loadCourse();
          s.courses = await api("/courses");
        }
      } catch (error) {
        fail(error);
      }
    }, 4000);
  });
  onUnmounted(() => {
    clearInterval(timer);
    clearTimeout(noticeTimer);
  });
  return {
    s,
    course,
    canManage,
    visibleDocuments,
    suggestions,
    api,
    notify,
    fail,
    loadCourse,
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
  };
}
