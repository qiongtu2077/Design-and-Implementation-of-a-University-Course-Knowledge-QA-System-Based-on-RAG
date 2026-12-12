<script setup>
import { ArrowRight, ArrowUpRight, BookOpen, Layers, LoaderCircle, Quote, ShieldCheck } from "lucide-vue-next";
import { s, signIn } from "../workspace";

/** 使用预设演示身份填充登录表单。 */
function demoLogin(role) {
  s.register = false;
  s.login.username = role;
  s.login.password = `${role}123`;
}

/** 在登录与学生注册之间切换。 */
function toggleRegister() {
  s.register = !s.register;
  s.error = "";
  if (s.register) Object.assign(s.login, { username: "", password: "", name: "", class_code: "" });
}
</script>

<template>
  <main class="login-page">
    <section class="login-story">
      <a class="brand" href="/"
        ><span class="brand-icon"><BookOpen :size="23" /></span
        ><span>知课<span class="brand-en">ZHIKE</span></span></a
      >
      <div class="login-copy">
        <div class="eyebrow">KNOWLEDGE, WITH A SOURCE.</div>
        <h1>让课程知识，<br />触手可及。</h1>
        <p>从一份讲义，到一个清晰的答案。<br />在你的课程资料中发现、理解与求证。</p>
        <div class="login-note">
          <ShieldCheck :size="20" /><span>基于课程资料回答 · 每条引用都可核查</span>
        </div>
      </div>
      <div class="login-art" aria-hidden="true">
        <div class="art-orbit orbit-one"></div>
        <div class="art-orbit orbit-two"></div>
        <div class="art-page"><BookOpen :size="54" :stroke-width="1" /><i></i><i></i><i></i></div>
        <span class="art-tag tag-a"><Quote :size="15" /> 答案有依据</span
        ><span class="art-tag tag-b"><Layers :size="16" /> 知识有联系</span
        ><span class="art-dot dot-a"></span><span class="art-dot dot-b"></span>
      </div>
      <div class="login-footer">高校课程知识问答系统 <span>RAGQA · v2.0</span></div>
    </section>
    <section class="login-form-section">
      <form class="login-form" @submit.prevent="signIn">
        <span class="small-label">你的课程学习空间</span>
        <h2>{{ s.register ? "创建学生账号" : "欢迎回到知课" }}</h2>
        <p>{{ s.register ? "注册后即可选择课程，开始探索知识。" : "登录后，开始一段有据可循的学习。" }}</p>
        <label v-if="s.register"
          >姓名<input v-model="s.login.name" required maxlength="50" autocomplete="name" placeholder="怎么称呼你"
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
            :autocomplete="s.register ? 'new-password' : 'current-password'"
            placeholder="至少 6 位"
        /></label>
        <label v-if="s.register"
          ><span>班级加入码 <small class="optional">选填</small></span
          ><input
            v-model="s.login.class_code"
            maxlength="30"
            autocomplete="off"
            placeholder="例如：CSNET2301，可稍后在“我的班级”中填写"
        /></label>
        <div v-if="s.error" class="inline-error" role="alert">{{ s.error }}</div>
        <button class="primary login-submit" :disabled="s.loginBusy">
          <LoaderCircle v-if="s.loginBusy" :size="17" class="spin" />{{
            s.register ? "注册并进入" : "进入学习空间"
          }}<ArrowRight :size="17" />
        </button>
        <button type="button" class="text-button register-toggle" @click="toggleRegister">
          {{ s.register ? "已有账号？返回登录" : "还没有账号？注册学生账号" }}
        </button>
        <div class="demo-accounts">
          <span>快速体验</span
          ><button type="button" @click="demoLogin('teacher')">教师账号 <ArrowUpRight :size="13" /></button
          ><button type="button" @click="demoLogin('student')">学生账号 <ArrowUpRight :size="13" /></button>
        </div>
        <p class="demo-hint">演示账号：teacher / teacher123<br />学生账号：student / student123</p>
      </form>
    </section>
  </main>
</template>
