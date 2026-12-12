<script setup>
import { ArrowRight, ArrowUpRight, MessageCircle, ShieldCheck, ThumbsDown, ThumbsUp } from "lucide-vue-next";
import { canManage, openModal, pendingFeedback, s } from "../workspace";
import { openHistory } from "../features/ask";
import { STATUSES, date } from "../lib/format";

/** 打开审核弹窗。 */
function review(item) {
  s.review = { id: item.id, status: "resolved", reply: "" };
  openModal("review");
}
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">LEARNING FEEDBACK</div>
      <h2>学习反馈</h2>
      <p>
        {{ canManage ? "从真实提问中发现资料缺口，让知识库持续完善。" : "你提出的每条意见，都能帮助课程知识库变得更好。" }}
      </p>
    </div>
    <span class="count-label">{{ pendingFeedback }} 条待审核</span>
  </div>
  <div class="feedback-list">
    <article v-for="item in s.feedback" :key="item.id" class="panel feedback-card">
      <div class="feedback-top">
        <span class="avatar small-avatar">{{ item.user_name.slice(0, 1) }}</span><strong>{{ item.user_name }}</strong
        ><span class="rating-label" :class="{ negative: item.rating < 0 }"
          ><ThumbsUp v-if="item.rating > 0" :size="14" /><ThumbsDown v-else :size="14" />{{
            item.rating > 0 ? "有帮助" : "需改进"
          }}</span
        ><span class="status-pill" :class="item.status">{{ STATUSES[item.status] }}</span
        ><small>{{ date(item.created_at) }}</small>
      </div>
      <button class="feedback-question" @click="openHistory({ id: item.question_id })">
        {{ item.question }} <ArrowUpRight :size="15" />
      </button>
      <p>{{ item.comment || "未填写补充说明" }}</p>
      <div v-if="item.reply" class="review-reply">
        <ShieldCheck :size="15" /><span><strong>教师处理说明</strong>{{ item.reply }}</span>
      </div>
      <button v-if="canManage && item.status === 'pending'" class="secondary small" @click="review(item)">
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
