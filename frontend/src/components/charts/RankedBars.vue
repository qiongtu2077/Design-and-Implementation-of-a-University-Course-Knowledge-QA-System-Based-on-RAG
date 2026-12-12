<script setup>
import { AlertTriangle } from "lucide-vue-next";
import { SERIES_COLOR, STATUS_SERIOUS, TRACK_COLOR } from "../../lib/palette";

/**
 * 横向排行条（meter list）：每行名称、同色系轨道上的量值条与数值。
 * flag 行用状态色并同时显示图标与文字标签；threshold 画一条实线参考线。
 */
const props = defineProps({
  rows: { type: Array, required: true },
  max: { type: Number, default: 1 },
  threshold: { type: Number, default: null },
  thresholdLabel: { type: String, default: "" },
  flagLabel: { type: String, default: "薄弱" },
  caption: { type: String, required: true },
  clickable: { type: Boolean, default: false },
  emptyText: { type: String, default: "暂无数据" },
});
const emit = defineEmits(["select"]);

/** 量值占轨道的百分比。 */
function width(value) {
  if (value == null || !props.max) return 0;
  return Math.max(0, Math.min(100, (value / props.max) * 100));
}
</script>

<template>
  <figure class="ranked" :aria-label="caption">
    <p v-if="threshold != null" class="ranked-key">
      <i></i>{{ thresholdLabel }}
    </p>
    <ol v-if="rows.length">
      <li
        v-for="row in rows"
        :key="row.key"
        :class="{ flagged: row.flag, clickable }"
        :tabindex="clickable ? 0 : undefined"
        :role="clickable ? 'button' : undefined"
        @click="clickable && emit('select', row)"
        @keydown.enter="clickable && emit('select', row)"
      >
        <span class="ranked-name" :title="row.label">{{ row.label }}</span>
        <span class="ranked-track" :style="{ background: TRACK_COLOR }">
          <i
            v-if="row.value != null"
            :style="{ width: `${width(row.value)}%`, background: row.flag ? STATUS_SERIOUS : SERIES_COLOR }"
          ></i>
          <b v-if="threshold != null" class="ranked-threshold" :style="{ left: `${width(threshold)}%` }"></b>
        </span>
        <span class="ranked-figure tabular">{{ row.display }}</span>
        <span v-if="row.flag" class="ranked-flag"><AlertTriangle :size="12" />{{ flagLabel }}</span>
        <small v-if="row.note" class="ranked-note">{{ row.note }}</small>
      </li>
    </ol>
    <p v-else class="empty-compact">{{ emptyText }}</p>
  </figure>
</template>
