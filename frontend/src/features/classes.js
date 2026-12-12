import {
  api,
  canManage,
  fail,
  isTeacher,
  notify,
  onCourseChange,
  onPoll,
  onReset,
  onTab,
  refreshCourses,
  s,
} from "../workspace";

/** 班级与学情状态：教师的班级、看板、成员与下钻；学生的已加入班级。 */
Object.assign(s, {
  classes: [],
  classId: "",
  analytics: null,
  members: [],
  studentDetail: null,
  classForm: { name: "", code: "" },
  myClasses: [],
  joinCode: "",
  joinBusy: false,
  overview: null,
});

/** 教师：读取班级列表，默认选中第一个并加载其学情看板。 */
export async function loadClasses() {
  if (!s.courseId) return;
  if (!isTeacher.value) {
    s.myClasses = await api("/classes/my");
    return;
  }
  if (!canManage.value) return;
  const id = s.courseId;
  const rows = await api(`/courses/${id}/classes`);
  if (id !== s.courseId) return;
  s.classes = rows;
  if (!rows.some((item) => item.id === s.classId)) s.classId = rows[0]?.id || "";
  if (s.classId) await loadAnalytics();
  else s.analytics = null;
}

/** 读取当前班级的学情看板与成员。 */
export async function loadAnalytics() {
  if (!s.classId) return;
  const id = s.classId;
  const [analytics, members] = await Promise.all([
    api(`/classes/${id}/analytics`),
    api(`/classes/${id}/members`),
  ]);
  if (id !== s.classId) return;
  s.analytics = analytics;
  s.members = members;
}

/** 切换看板班级。 */
export async function selectClass(id) {
  s.classId = id;
  s.studentDetail = null;
  try {
    await loadAnalytics();
  } catch (error) {
    fail(error);
  }
}

/** 创建授课班级（加入码可留空自动生成）。 */
export async function createClass() {
  try {
    const body = { name: s.classForm.name.trim() };
    if (s.classForm.code.trim()) body.code = s.classForm.code.trim();
    const created = await api(`/courses/${s.courseId}/classes`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    s.modal = "";
    s.classForm = { name: "", code: "" };
    s.classId = created.id;
    await loadClasses();
    await refreshCourses();
    notify(`班级已创建，加入码 ${created.code}`);
  } catch (error) {
    fail(error);
  }
}

/** 删除班级（学生练习记录保留）。 */
export async function deleteClass() {
  try {
    await api(`/classes/${s.target.id}`, { method: "DELETE" });
    s.modal = "";
    if (s.classId === s.target.id) s.classId = "";
    await loadClasses();
    await refreshCourses();
    notify("班级已删除，学生的练习记录仍保留");
  } catch (error) {
    fail(error);
  }
}

/** 将学生移出当前班级。 */
export async function removeMember() {
  try {
    await api(`/classes/${s.classId}/members/${s.target.student_id}`, { method: "DELETE" });
    s.modal = "";
    s.studentDetail = null;
    await loadAnalytics();
    notify("已移出班级");
  } catch (error) {
    fail(error);
  }
}

/** 下钻查看班内某位学生的练习记录与薄弱知识点。 */
export async function openStudent(studentId) {
  try {
    s.studentDetail = await api(`/classes/${s.classId}/students/${studentId}`);
  } catch (error) {
    fail(error);
  }
}

/** 学生：凭加入码入班。 */
export async function joinClass() {
  const code = s.joinCode.trim();
  if (!code) return;
  s.joinBusy = true;
  s.error = "";
  try {
    const result = await api("/classes/join", {
      method: "POST",
      body: JSON.stringify({ code }),
    });
    s.joinCode = "";
    await refreshCourses();
    s.myClasses = await api("/classes/my");
    notify(
      result.joined
        ? `已加入「${result.course_name}」的${result.class_name}`
        : `你已在${result.class_name}中`,
    );
  } catch (error) {
    fail(error);
  } finally {
    s.joinBusy = false;
  }
}

/** 学生：退出班级（加错班时使用）。 */
export async function leaveClass() {
  try {
    await api(`/classes/${s.target.class_id}/membership`, { method: "DELETE" });
    s.modal = "";
    await refreshCourses();
    s.myClasses = await api("/classes/my");
    notify("已退出班级，历史练习记录保留");
  } catch (error) {
    fail(error);
  }
}

/** 教师：课程教学概览。 */
export async function loadOverview() {
  if (!canManage.value) return;
  const id = s.courseId;
  const overview = await api(`/courses/${id}/overview`);
  if (id === s.courseId) s.overview = overview;
}

onCourseChange(() => {
  Object.assign(s, { classes: [], classId: "", analytics: null, members: [], studentDetail: null, overview: null });
});
onTab("classes", loadClasses);
onTab("overview", loadOverview);
onPoll(async () => {
  // 学生练习批改完成后学情实时更新；看板页面保持每 3 秒刷新一次。
  if (s.tab === "classes" && s.classId && canManage.value) await loadAnalytics();
});
onReset(() => Object.assign(s, { classes: [], myClasses: [], analytics: null, overview: null }));
