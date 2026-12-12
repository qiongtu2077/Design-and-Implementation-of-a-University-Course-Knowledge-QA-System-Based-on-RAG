<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { CHART_INK } from "../../lib/palette";

/**
 * 分组柱状图：类别沿横轴，序列（实验组别）以固定颜色并列。
 * 细柱（≤24px）、顶端 4px 圆角、相邻柱 2px 间隙、发丝网格；
 * 图例常驻，每类只标注最高值，悬停 / 键盘聚焦显示数值，另附表格视图。
 */
const props = defineProps({
  categories: { type: Array, required: true },
  series: { type: Array, required: true },
  value: { type: Function, required: true },
  max: { type: Number, default: 1 },
  ticks: { type: Array, default: () => [0, 0.25, 0.5, 0.75, 1] },
  format: { type: Function, default: (value) => `${(value * 100).toFixed(1)}%` },
  tickFormat: { type: Function, default: (value) => `${Math.round(value * 100)}%` },
  height: { type: Number, default: 210 },
  caption: { type: String, required: true },
  emptyLabel: { type: String, default: "暂无数据" },
});

const box = ref(null);
const width = ref(640);
const hover = ref(null);
const showTable = ref(false);
let observer;

onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    width.value = Math.max(280, Math.floor(entry.contentRect.width));
  });
  observer.observe(box.value);
});
onBeforeUnmount(() => observer?.disconnect());

const margin = { top: 22, right: 8, bottom: 34, left: 42 };
const plot = computed(() => ({
  x: margin.left,
  y: margin.top,
  w: width.value - margin.left - margin.right,
  h: props.height,
}));
const svgHeight = computed(() => props.height + margin.top + margin.bottom);

/** 把数值映射为纵坐标。 */
function yOf(value) {
  const clamped = Math.max(0, Math.min(value, props.max));
  return plot.value.y + plot.value.h * (1 - clamped / props.max);
}

/** 顶端圆角、底部直角的柱形路径。 */
function barPath(x, y, w, base) {
  const r = Math.min(4, w / 2, base - y);
  if (base - y <= 0.5) return "";
  return `M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${base}Z`;
}

const bars = computed(() => {
  const { x, w } = plot.value;
  const base = plot.value.y + plot.value.h;
  const band = w / props.categories.length;
  const count = props.series.length;
  const gap = 2;
  const barWidth = Math.max(4, Math.min(24, (band * 0.72 - gap * (count - 1)) / count));
  const groupWidth = barWidth * count + gap * (count - 1);
  // 每类只放一个数值标签；类别太窄放不下时只保留悬停与表格，避免标签互相压住。
  const roomForLabel = band >= 44;
  return props.categories.map((category, ci) => {
    const left = x + band * ci + (band - groupWidth) / 2;
    const values = props.series.map((serie) => props.value(category.key, serie.key));
    const best = Math.max(...values.filter((value) => value != null), -Infinity);
    // 最高值并列且相邻时，标签居中放在这一段并列柱的上方，表示它们取同一数值。
    const first = values.findIndex((value) => value != null && value === best);
    let last = first;
    while (last + 1 < values.length && values[last + 1] === best) last += 1;
    const label =
      roomForLabel && first >= 0 && best > 0
        ? {
            x: left + first * (barWidth + gap) + ((last - first + 1) * barWidth + (last - first) * gap) / 2,
            y: yOf(best) - 6,
            text: props.format(best, props.series[first].key, category.key),
          }
        : null;
    return {
      category,
      center: x + band * ci + band / 2,
      label,
      items: props.series.map((serie, si) => {
        const value = values[si];
        const bx = left + si * (barWidth + gap);
        const top = value == null ? base : yOf(value);
        return {
          key: `${category.key}-${serie.key}`,
          serie,
          value,
          x: bx,
          width: barWidth,
          path: value == null ? "" : barPath(bx, top, barWidth, base),
          top,
          hit: { x: bx - gap / 2, width: barWidth + gap },
        };
      }),
    };
  });
});

/** 显示提示框：数值在前、组别与类别在后。 */
function show(group, item) {
  hover.value = {
    x: item.x + item.width / 2,
    y: item.value == null ? plot.value.y + plot.value.h - 8 : item.top,
    value: item.value == null ? props.emptyLabel : props.format(item.value, item.serie.key, group.category.key),
    serie: item.serie.label,
    color: item.serie.color,
    category: group.category.label,
  };
}

/** 长类别名折成最多两行。 */
function lines(label) {
  const text = String(label);
  if (text.length <= 7) return [text];
  const first = text.slice(0, 7);
  const rest = text.slice(7);
  return [first, rest.length > 7 ? `${rest.slice(0, 6)}…` : rest];
}
</script>

<template>
  <figure class="viz-card">
    <div class="viz-head">
      <ul class="viz-legend" aria-label="图例">
        <li v-for="serie in series" :key="serie.key">
          <i :style="{ background: serie.color }"></i>{{ serie.label }}
        </li>
      </ul>
      <button type="button" class="viz-toggle" :aria-pressed="showTable" @click="showTable = !showTable">
        {{ showTable ? "图表" : "表格" }}
      </button>
    </div>
    <div v-show="!showTable" ref="box" class="viz-plot" @pointerleave="hover = null">
      <svg :width="width" :height="svgHeight" role="group" :aria-label="caption">
        <g aria-hidden="true">
          <template v-for="tick in ticks" :key="tick">
            <line
              :x1="plot.x"
              :x2="plot.x + plot.w"
              :y1="yOf(tick)"
              :y2="yOf(tick)"
              :stroke="tick === 0 ? CHART_INK.baseline : CHART_INK.grid"
              stroke-width="1"
              shape-rendering="crispEdges"
            />
            <text :x="plot.x - 8" :y="yOf(tick) + 3.5" text-anchor="end" class="viz-tick">
              {{ tickFormat(tick) }}
            </text>
          </template>
        </g>
        <g v-for="group in bars" :key="group.category.key">
          <g
            v-for="item in group.items"
            :key="item.key"
            class="viz-bar"
            tabindex="0"
            role="img"
            :aria-label="`${group.category.label} · ${item.serie.label}：${item.value == null ? emptyLabel : format(item.value, item.serie.key, group.category.key)}`"
            @pointerenter="show(group, item)"
            @focus="show(group, item)"
            @blur="hover = null"
          >
            <rect :x="item.hit.x" :y="plot.y" :width="item.hit.width" :height="plot.h" fill="transparent" />
            <path v-if="item.path" :d="item.path" :fill="item.serie.color" />
            <text
              v-else-if="item.value == null"
              :x="item.x + item.width / 2"
              :y="plot.y + plot.h - 4"
              text-anchor="middle"
              class="viz-empty"
            >
              –
            </text>
            <!-- 真实的 0（或接近 0、画不出柱高的值）直接标出数值，避免被误读为缺失。 -->
            <text v-else :x="item.x + item.width / 2" :y="plot.y + plot.h - 4" text-anchor="middle" class="viz-value" aria-hidden="true">
              {{ format(item.value, item.serie.key, group.category.key) }}
            </text>
          </g>
          <text v-if="group.label" :x="group.label.x" :y="group.label.y" text-anchor="middle" class="viz-value" aria-hidden="true">
            {{ group.label.text }}
          </text>
          <text
            v-for="(line, index) in lines(group.category.label)"
            :key="index"
            :x="group.center"
            :y="plot.y + plot.h + 16 + index * 13"
            text-anchor="middle"
            class="viz-label"
          >
            {{ line }}
          </text>
        </g>
      </svg>
      <div
        v-if="hover"
        class="viz-tooltip"
        :style="{ left: `${hover.x}px`, top: `${hover.y}px` }"
        role="status"
      >
        <strong>{{ hover.value }}</strong>
        <span><i :style="{ background: hover.color }"></i>{{ hover.serie }}</span>
        <small>{{ hover.category }}</small>
      </div>
    </div>
    <div v-if="showTable" class="viz-table">
      <table>
        <caption>{{ caption }}</caption>
        <thead>
          <tr>
            <th scope="col">类别</th>
            <th v-for="serie in series" :key="serie.key" scope="col">{{ serie.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="category in categories" :key="category.key">
            <th scope="row">{{ category.label }}</th>
            <td v-for="serie in series" :key="serie.key" class="tabular">
              {{
                value(category.key, serie.key) == null
                  ? "—"
                  : format(value(category.key, serie.key), serie.key, category.key)
              }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </figure>
</template>
