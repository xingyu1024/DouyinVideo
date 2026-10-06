<script setup>
/**
 * 管道束流。改自 Inspira UI（MIT）的 `animated-beam`：沿一段二次贝塞尔路径
 * 跑一道渐变光，靠 SVG 自带的 `<animate>` 移动渐变两端，不需要动画库。
 *
 * 与原件的五处不同，都是本项目的约束逼出来的：
 *   1. **颜色不吃字面量**。原件默认 #FFAA40 / #9C40FF 两个色相，这里换成
 *      `var(--beam-from)` / `var(--beam-to)`。而 SVG 的 `stop-color`、`stroke`
 *      写成**属性**时不解析 `var()`（属性值不是 CSS 声明），所以光和路径都
 *      改成 class + 作用域样式，值从根 `<svg>` 的内联自定义属性继承下来。
 *   2. **几何是量出来的，不是算出来的**。原件把 rect 放进 computed，只靠
 *      ResizeObserver 触发；但 rect 不是响应式依赖，computed 一旦求过值就
 *      不会因为这些对象变化而失效。这里改成显式 `measure()` + `ref`，
 *      挂载、尺寸变化、from/to 换节点三种时机都主动量一次。
 *   3. **节点是 `v-if` 挂上来的**。原件建好观察器就不再管；本项目任务开跑才画
 *      束流，两端节点到位往往晚于容器，所以补了 nextTick 重算与对 from/to 的 watch。
 *   4. SVG 属性大小写：SFC 模板走 `setAttribute`，不像 HTML 解析器那样替你
 *      把 `key-times` 修成 `keyTimes`。写错不报错，只是静默回落到默认值，
 *      所以 `viewBox / gradientUnits / calcMode / keyTimes / keySplines / repeatCount`
 *      一律按规范拼。
 *   5. `prefers-reduced-motion` 下**只停束流、留路径**——这条线表的是
 *      "数据走这条路"，停动效不停信息。
 *
 * 用法：容器 `position: relative`，本组件绝对铺满它；fromRef / toRef 是容器内
 * 两个节点的 DOM 元素。坐标按三者各自的 rect 换算，所以节点在流里怎么排都行。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps({
  /** 束流所在的容器（绝对定位的那一层）。 */
  containerRef: { type: Object, default: null },
  fromRef: { type: Object, default: null },
  toRef: { type: Object, default: null },
  /** 控制点相对起点的纵向偏移（px），非零时路径变成弧线。 */
  curvature: { type: Number, default: 0 },
  /** 一趟秒数。 */
  duration: { type: Number, default: 4.5 },
  pathWidth: { type: Number, default: 2 },
  /** 底下那条静态路径的不透明度。 */
  pathOpacity: { type: Number, default: 0.3 },
  colorFrom: { type: String, default: "var(--beam-from)" },
  colorTo: { type: String, default: "var(--beam-to)" },
  trackColor: { type: String, default: "var(--line-strong)" },
  /** 反向：光从 to 跑回 from。 */
  reverse: { type: Boolean, default: false },
});

// 每张图的渐变 id 要唯一：同一条流线上并排几根束流，撞了 id 就会共用渐变。
const id = `beam-${Math.random().toString(36).slice(2, 10)}`;

const box = ref(null);

function measure() {
  const { containerRef: host, fromRef: from, toRef: to } = props;
  if (!host || !from || !to) {
    box.value = null;
    return;
  }
  const c = host.getBoundingClientRect();
  const a = from.getBoundingClientRect();
  const b = to.getBoundingClientRect();
  box.value = {
    width: c.width,
    height: c.height,
    startX: a.left - c.left + a.width / 2,
    startY: a.top - c.top + a.height / 2,
    endX: b.left - c.left + b.width / 2,
    endY: b.top - c.top + b.height / 2,
  };
}

const pathD = computed(() => {
  const g = box.value;
  if (!g) return "";
  return `M ${g.startX},${g.startY} Q ${(g.startX + g.endX) / 2},${g.startY - props.curvature} ${g.endX},${g.endY}`;
});

const size = computed(() => box.value || { width: 0, height: 0 });
// 光沿哪个轴跑：纵向距离大于横向就换到 y 上，否则渐变会横着扫出界。
const vertical = computed(() => {
  const g = box.value;
  if (!g) return false;
  return Math.abs(g.endY - g.startY) > Math.abs(g.endX - g.startX);
});
const backwards = computed(() => {
  const g = box.value;
  if (!g) return false;
  return vertical.value ? g.endY < g.startY : g.endX < g.startX;
});
const flipped = computed(() => props.reverse !== backwards.value);
// 渐变从"起点外"扫到"终点外"：两端各留一截透明，光才像从管子里进出而不是凭空出现
const fromValues = computed(() => (flipped.value ? "90%; -10%;" : "10%; 110%;"));
const toValues = computed(() => (flipped.value ? "100%; 0%;" : "0%; 100%;"));

const cssVars = computed(() => ({
  "--ab-from": props.colorFrom,
  "--ab-to": props.colorTo,
  "--ab-track": props.trackColor,
  "--ab-width": `${props.pathWidth}px`,
  "--ab-opacity": props.pathOpacity,
}));

let observer = null;
watch(
  () => props.containerRef,
  (host) => {
    observer?.disconnect();
    if (host) {
      observer = new ResizeObserver(measure);
      observer.observe(host);
    }
    measure();
  },
  { immediate: true }
);
watch(
  () => [props.fromRef, props.toRef],
  () => nextTick(measure)
);

onMounted(() => nextTick(measure));
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <svg
    class="beam"
    :style="cssVars"
    :width="size.width"
    :height="size.height"
    :viewBox="`0 0 ${size.width} ${size.height}`"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    aria-hidden="true"
  >
    <path class="track" :d="pathD" stroke-linecap="round" />
    <path class="live" :d="pathD" :stroke="`url(#${id})`" stroke-linecap="round" />
    <defs>
      <linearGradient :id="id" gradientUnits="userSpaceOnUse" x1="0%" x2="0%" y1="0%" y2="0%">
        <stop class="s0" offset="0%" />
        <stop class="s1" offset="0%" />
        <stop class="s2" offset="32.5%" />
        <stop class="s3" offset="100%" />
        <template v-if="!vertical">
          <animate
            attributeName="x1"
            :values="fromValues"
            :dur="`${duration}s`"
            keyTimes="0; 1"
            keySplines="0.16 1 0.3 1"
            calcMode="spline"
            repeatCount="indefinite"
          />
          <animate
            attributeName="x2"
            :values="toValues"
            :dur="`${duration}s`"
            keyTimes="0; 1"
            keySplines="0.16 1 0.3 1"
            calcMode="spline"
            repeatCount="indefinite"
          />
        </template>
        <template v-else>
          <animate
            attributeName="y1"
            :values="fromValues"
            :dur="`${duration}s`"
            keyTimes="0; 1"
            keySplines="0.16 1 0.3 1"
            calcMode="spline"
            repeatCount="indefinite"
          />
          <animate
            attributeName="y2"
            :values="toValues"
            :dur="`${duration}s`"
            keyTimes="0; 1"
            keySplines="0.16 1 0.3 1"
            calcMode="spline"
            repeatCount="indefinite"
          />
        </template>
      </linearGradient>
    </defs>
  </svg>
</template>

<style scoped>
.beam {
  pointer-events: none;
  position: absolute;
  inset: 0;
  border-radius: inherit;
  overflow: visible;
}
.track {
  stroke: var(--ab-track);
  stroke-width: var(--ab-width);
  stroke-opacity: var(--ab-opacity);
}
.live {
  stroke-width: var(--ab-width);
}
/* stop-color / stop-opacity 只能走 CSS：写成属性时 var() 不解析（见文件头第 1 条） */
.s0 {
  stop-color: var(--ab-from);
  stop-opacity: 0;
}
.s1 {
  stop-color: var(--ab-from);
}
.s2 {
  stop-color: var(--ab-to);
}
.s3 {
  stop-color: var(--ab-to);
  stop-opacity: 0;
}
@media (prefers-reduced-motion: reduce) {
  .live {
    display: none;
  }
}
</style>
