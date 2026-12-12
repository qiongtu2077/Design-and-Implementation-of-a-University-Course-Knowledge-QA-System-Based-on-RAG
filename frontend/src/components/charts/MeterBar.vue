<script setup>
import { computed } from "vue";
import { SERIES_COLOR, TRACK_COLOR } from "../../lib/palette";

/** 进度条：同色系浅色轨道 + 品牌绿填充，附可读的进度文字。 */
const props = defineProps({
  current: { type: Number, default: 0 },
  total: { type: Number, default: 0 },
  label: { type: String, default: "" },
});
const ratio = computed(() => (props.total ? Math.min(1, props.current / props.total) : 0));
</script>

<template>
  <span
    class="meter"
    role="progressbar"
    :aria-valuenow="current"
    :aria-valuemin="0"
    :aria-valuemax="total || 1"
    :aria-label="label"
  >
    <span class="meter-track" :style="{ background: TRACK_COLOR }">
      <i :style="{ width: `${ratio * 100}%`, background: SERIES_COLOR }"></i>
    </span>
    <small v-if="label">{{ label }}</small>
  </span>
</template>
