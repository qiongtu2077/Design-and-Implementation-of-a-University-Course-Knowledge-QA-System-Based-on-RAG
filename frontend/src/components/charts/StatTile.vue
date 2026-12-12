<script setup>
/** 统计卡：标签、数值（比例数字，非等宽）与一行说明。 */
defineProps({
  label: { type: String, required: true },
  value: { type: [String, Number], required: true },
  note: { type: String, default: "" },
});
</script>

<template>
  <div class="stat-tile">
    <span>{{ label }}</span>
    <strong>{{ value }}</strong>
    <small v-if="note">{{ note }}</small>
  </div>
</template>
