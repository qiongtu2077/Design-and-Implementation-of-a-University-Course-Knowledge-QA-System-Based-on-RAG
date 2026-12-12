<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { CHART_INK, SERIES_COLOR } from "../../lib/palette";

/**
 * 单序列趋势线：2px 折线 + 10% 面积淡染，终点标注最新值；
 * 十字准线吸附到最近日期显示数值，方向键可逐日移动，并附表格视图。
 */
const props = defineProps({
  points: { type: Array, required: true },
  caption: { type: String, required: true },
  unit: { type: String, default: "" },
  height: { type: Number, default: 150 },
});

const box = ref(null);
const width = ref(560);
const index = ref(null);
const showTable = ref(false);
let observer;
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    width.value = Math.max(260, Math.floor(entry.contentRect.width));
  });
  observer.observe(box.value);
});
onBeforeUnmount(() => observer?.disconnect());

const margin = { top: 16, right: 30, bottom: 26, left: 30 };
/** 纵轴上限取不小于最大值的整洁整数。 */
const top = computed(() => {
  const peak = Math.max(1, ...props.points.map((point) => point.count));
  const step = peak <= 5 ? 1 : peak <= 20 ? 5 : peak <= 50 ? 10 : 10 ** Math.floor(Math.log10(peak));
  return Math.ceil(peak / step) * step;
});
/** 整数刻度：上限为偶数时加中线。 */
const ticks = computed(() => (top.value % 2 === 0 ? [0, top.value / 2, top.value] : [0, top.value]));
const geometry = computed(() => {
  const w = width.value - margin.left - margin.right;
  const h = props.height;
  const n = props.points.length;
  const xs = props.points.map((_, i) => margin.left + (n > 1 ? (w * i) / (n - 1) : w / 2));
  const ys = props.points.map((point) => margin.top + h * (1 - point.count / top.value));
  const line = xs.map((x, i) => `${i ? "L" : "M"}${x},${ys[i]}`).join("");
  const base = margin.top + h;
  const area = n ? `${line}L${xs[n - 1]},${base}L${xs[0]},${base}Z` : "";
  return { w, h, xs, ys, line, area, base };
});

/** 日期显示为 月-日。 */
const short = (value) => value.slice(5);

/** 指针吸附到最近的日期。 */
function move(event) {
  const rect = box.value.getBoundingClientRect();
  const x = event.clientX - rect.left;
  const { xs } = geometry.value;
  let best = 0;
  xs.forEach((value, i) => {
    if (Math.abs(value - x) < Math.abs(xs[best] - x)) best = i;
  });
  index.value = best;
}

/** 方向键逐日移动准线。 */
function key(event) {
  const n = props.points.length;
  if (!n) return;
  if (event.key === "ArrowRight") index.value = Math.min(n - 1, (index.value ?? -1) + 1);
  else if (event.key === "ArrowLeft") index.value = Math.max(0, (index.value ?? n) - 1);
}
</script>

<template>
  <figure class="viz-card trend">
    <div class="viz-head">
      <span class="viz-caption">{{ caption }}</span>
      <button type="button" class="viz-toggle" :aria-pressed="showTable" @click="showTable = !showTable">
        {{ showTable ? "图表" : "表格" }}
      </button>
    </div>
    <div
      v-show="!showTable"
      ref="box"
      class="viz-plot"
      tabindex="0"
      :aria-label="`${caption}，方向键查看每日数值`"
      @pointermove="move"
      @pointerleave="index = null"
      @keydown="key"
      @blur="index = null"
    >
      <svg :width="width" :height="height + margin.top + margin.bottom" aria-hidden="true">
        <line
          v-for="tick in ticks"
          :key="tick"
          :x1="margin.left"
          :x2="margin.left + geometry.w"
          :y1="margin.top + geometry.h * (1 - tick / top)"
          :y2="margin.top + geometry.h * (1 - tick / top)"
          :stroke="tick === 0 ? CHART_INK.baseline : CHART_INK.grid"
          shape-rendering="crispEdges"
        />
        <text
          v-for="tick in ticks"
          :key="`t${tick}`"
          :x="margin.left - 8"
          :y="margin.top + geometry.h * (1 - tick / top) + 3.5"
          text-anchor="end"
          class="viz-tick"
        >
          {{ tick }}
        </text>
        <path :d="geometry.area" :fill="SERIES_COLOR" fill-opacity="0.1" />
        <path :d="geometry.line" fill="none" :stroke="SERIES_COLOR" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
        <template v-if="points.length">
          <circle
            :cx="geometry.xs.at(-1)"
            :cy="geometry.ys.at(-1)"
            r="4"
            :fill="SERIES_COLOR"
            stroke="#fff"
            stroke-width="2"
          />
          <text :x="geometry.xs.at(-1) + 8" :y="geometry.ys.at(-1) + 4" class="viz-value">
            {{ points.at(-1).count }}
          </text>
          <text
            v-for="i in [0, Math.floor((points.length - 1) / 2), points.length - 1]"
            :key="`x${i}`"
            :x="geometry.xs[i]"
            :y="geometry.base + 17"
            :text-anchor="i === 0 ? 'start' : i === points.length - 1 ? 'end' : 'middle'"
            class="viz-label"
          >
            {{ short(points[i].date) }}
          </text>
        </template>
        <g v-if="index != null">
          <line
            :x1="geometry.xs[index]"
            :x2="geometry.xs[index]"
            :y1="margin.top"
            :y2="geometry.base"
            :stroke="CHART_INK.baseline"
            shape-rendering="crispEdges"
          />
          <circle :cx="geometry.xs[index]" :cy="geometry.ys[index]" r="4" :fill="SERIES_COLOR" stroke="#fff" stroke-width="2" />
        </g>
      </svg>
      <div
        v-if="index != null"
        class="viz-tooltip"
        :style="{ left: `${geometry.xs[index]}px`, top: `${geometry.ys[index]}px` }"
        role="status"
      >
        <strong>{{ points[index].count }}{{ unit }}</strong>
        <small>{{ points[index].date }}</small>
      </div>
    </div>
    <div v-if="showTable" class="viz-table">
      <table>
        <caption>{{ caption }}</caption>
        <thead>
          <tr><th scope="col">日期</th><th scope="col">数量</th></tr>
        </thead>
        <tbody>
          <tr v-for="point in points" :key="point.date">
            <th scope="row">{{ point.date }}</th>
            <td class="tabular">{{ point.count }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </figure>
</template>
