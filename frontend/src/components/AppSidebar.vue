<script setup>
import { computed } from "vue";
import {
  ArrowUpRight,
  BookOpen,
  ChevronDown,
  ChevronRight,
  FlaskConical,
  History,
  KeyRound,
  LayoutDashboard,
  Layers,
  LibraryBig,
  LogOut,
  MessageCircle,
  MessageSquare,
  NotebookPen,
  Plus,
  ScanSearch,
  Settings2,
  Users,
} from "lucide-vue-next";
import {
  canManage,
  course,
  isTeacher,
  navigate,
  notify,
  openModal,
  pendingFeedback,
  s,
  selectCourse,
  signOut,
} from "../workspace";
import { streaming } from "../features/ask";

/** 按角色组织导航：课程所属教师多出教学与实验工具。 */
const items = computed(() => {
  const list = [
    { id: "ask", name: "课程问答", icon: MessageSquare },
    { id: "quiz", name: "智能刷题", icon: NotebookPen },
    { id: "documents", name: "课程资料", icon: LibraryBig },
    { id: "history", name: "问答记录", icon: History },
  ];
  if (canManage.value)
    list.push(
      { id: "classes", name: "班级学情", icon: Users },
      { id: "overview", name: "教学概览", icon: LayoutDashboard },
      { id: "diagnostics", name: "检索诊断", icon: ScanSearch },
      { id: "experiments", name: "对比实验", icon: FlaskConical },
    );
  else if (!isTeacher.value) list.push({ id: "classes", name: "我的班级", icon: Users });
  list.push({ id: "feedback", name: "学习反馈", icon: MessageCircle });
  return list;
});

/** 生成回答时不切换课程，避免证据归属错乱。 */
function changeCourse(event) {
  if (streaming.value) {
    notify("请等待当前回答完成后再切换课程");
    event.target.value = s.courseId;
    return;
  }
  selectCourse(event.target.value);
}
</script>

<template>
  <aside class="sidebar">
    <a class="brand" href="/" @click.prevent="navigate('ask')"
      ><span class="brand-icon"><BookOpen :size="23" /></span
      ><span>知课<span class="brand-en">ZHIKE</span></span
      ><span class="brand-label">课程知识库</span></a
    >
    <div class="course-switch">
      <span class="nav-label">当前课程</span>
      <div class="select-wrap">
        <span class="course-monogram">{{ course?.name?.slice(0, 1) || "课" }}</span
        ><select aria-label="选择课程" :value="s.courseId" @change="changeCourse">
          <option v-for="item in s.courses" :key="item.id" :value="item.id">{{ item.name }}</option>
          <option v-if="!s.courses.length" value="">{{ isTeacher ? "请创建课程" : "暂无开放课程" }}</option></select
        ><ChevronDown :size="14" />
      </div>
      <span v-if="course?.my_class" class="my-class-chip" :title="`加入码 ${course.my_class.class_code}`">
        <Users :size="12" />{{ course.my_class.class_name }}
      </span>
      <button v-if="isTeacher" class="new-course" @click="openModal('course')"><Plus :size="14" /> 创建课程</button>
    </div>
    <div class="nav-label workspace-label">学习空间</div>
    <nav class="navigation" aria-label="主导航">
      <button
        v-for="item in items"
        :key="item.id"
        :class="{ active: s.tab === item.id }"
        :aria-current="s.tab === item.id ? 'page' : undefined"
        @click="navigate(item.id)"
      >
        <component :is="item.icon" :size="19" :stroke-width="1.7" /><span>{{ item.name }}</span
        ><span v-if="item.id === 'feedback' && pendingFeedback" class="nav-count">{{ pendingFeedback }}</span
        ><ChevronRight v-else-if="s.tab === item.id" :size="14" class="nav-arrow" />
      </button>
    </nav>
    <div class="sidebar-bottom">
      <div class="knowledge-note">
        <div class="note-icon"><Layers :size="19" /></div>
        <h4>让知识彼此连接</h4>
        <p>好问题，从一份好资料开始。<br />每次探索，都有原文可循。</p>
        <button @click="navigate('documents')">查看课程资料 <ArrowUpRight :size="14" /></button>
      </div>
      <button class="settings-link" :class="{ active: s.tab === 'settings' }" @click="navigate('settings')">
        <Settings2 :size="18" /> 运行状态<span class="status-dot" :class="{ offline: !s.system.ready }"></span>
      </button>
      <div class="profile">
        <span class="avatar">{{ s.user.name.slice(0, 1) }}</span>
        <div>
          <strong>{{ s.user.name }}</strong><span>{{ isTeacher ? "教师工作台" : "学生学习空间" }}</span>
        </div>
        <button class="icon-button" aria-label="修改密码" title="修改密码" @click="openModal('password')">
          <KeyRound :size="15" />
        </button>
        <button class="icon-button" aria-label="退出登录" title="退出登录" @click="signOut()">
          <LogOut :size="16" />
        </button>
      </div>
    </div>
  </aside>
</template>
