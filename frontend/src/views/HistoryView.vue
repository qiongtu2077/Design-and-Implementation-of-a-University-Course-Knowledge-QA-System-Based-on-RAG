<script setup>
import { ArrowRight, ChevronRight, History, MessageSquare, MessagesSquare } from "lucide-vue-next";
import { navigate, s } from "../workspace";
import { openHistory } from "../features/ask";
import { date, duration } from "../lib/format";
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">LEARNING JOURNEY</div>
      <h2>问答记录</h2>
      <p>回到每一次提问，重新发现知识之间的联系。属于多轮对话的提问会在对话中打开。</p>
    </div>
    <span class="count-label">{{ s.history.length }} 次探索</span>
  </div>
  <div class="history-list">
    <button v-for="item in s.history" :key="item.id" class="history-card" @click="openHistory(item)">
      <span class="history-icon"
        ><MessagesSquare v-if="item.conversation_id" :size="21" /><MessageSquare v-else :size="21"
      /></span>
      <div>
        <div class="history-top">
          <h3>{{ item.question }}</h3>
          <span>{{ date(item.created_at) }}</span>
        </div>
        <p>{{ item.answer }}</p>
        <div class="history-meta">
          <span class="status-pill" :class="item.refused ? 'queued' : 'ready'">{{
            item.refused ? "依据不足" : "已提供回答"
          }}</span
          ><span>{{ duration(item.retrieval_ms + item.generation_ms) }}</span
          ><span v-if="item.conversation_id">对话第 {{ item.turn_index }} 轮</span
          ><span v-if="item.retrieval_query && item.retrieval_query !== item.question" class="history-rewrite"
            >检索问句：{{ item.retrieval_query }}</span
          ><span v-if="item.rating">{{ item.rating === 1 ? "已评价 · 有帮助" : "已评价 · 需改进" }}</span>
        </div>
      </div>
      <ChevronRight :size="18" />
    </button>
  </div>
  <div v-if="!s.history.length" class="empty-state large">
    <History :size="34" />
    <h3>你的学习足迹，从一个问题开始</h3>
    <p>每次问答都会保存原文证据，便于日后回顾。</p>
    <button class="primary" @click="navigate('ask')">开始提问 <ArrowRight :size="15" /></button>
  </div>
</template>
