<script setup>
/**
 * 光标追光。改自 Inspira UI（Aceternity / Magic UI 的 Vue 移植，MIT）的
 * `card-spotlight`：一层跟着鼠标走的径向渐变，hover 淡入、移开淡出。
 *
 * 与原件最大的不同：原件**自己就是卡片**（带边框、带底色、包着 slot），
 * 这里改成贴进任何 `relative` 容器里的一层光。原因是本项目的导航项、账号卡
 * 本来就有自己的边框、底色和 hover 态，再套一层卡片壳只会把布局与语义搅乱；
 * 而"光跟着光标走"这个效果本身与容器是谁无关。
 *
 * 因此鼠标事件挂在**父元素**上：本组件只是父元素里的一层 absolute 覆盖，
 * 坐标按父元素的 rect 换算。父元素需要 `relative overflow-hidden`。
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

const props = defineProps({
  /** 光斑半径（px）。 */
  gradientSize: { type: Number, default: 160 },
  /** 光斑颜色。默认走令牌，深色是品牌红的一点点光、浅色几乎看不见。 */
  gradientColor: { type: String, default: "var(--glow-brand)" },
  /** 亮起时的不透明度上限。 */
  opacity: { type: Number, default: 1 },
});

const root = ref(null);
const hovering = ref(false);
const mouseX = ref(-10000);
const mouseY = ref(-10000);
let host = null;
/** 悬停期间盒子只量一次，pointermove 按帧合并写坐标：导航项一掠过就是几十个
 *  mousemove，之前每个事件都读一次布局并触发一次组件重渲染。 */
let hostRect = null;
let raf = 0;
let px = 0;
let py = 0;

function onMove(event) {
  if (!host) return;
  if (!hostRect) hostRect = host.getBoundingClientRect();
  px = event.clientX - hostRect.left;
  py = event.clientY - hostRect.top;
  hovering.value = true;
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = 0;
    mouseX.value = px;
    mouseY.value = py;
  });
}

function onLeave() {
  hovering.value = false;
  hostRect = null;
  if (raf) {
    cancelAnimationFrame(raf);
    raf = 0;
  }
  mouseX.value = -props.gradientSize * 10;
  mouseY.value = -props.gradientSize * 10;
}

onMounted(() => {
  host = root.value ? root.value.parentElement : null;
  if (!host) return;
  host.addEventListener("mousemove", onMove);
  host.addEventListener("mouseleave", onLeave);
});

onBeforeUnmount(() => {
  if (raf) {
    cancelAnimationFrame(raf);
    raf = 0;
  }
  if (!host) return;
  host.removeEventListener("mousemove", onMove);
  host.removeEventListener("mouseleave", onLeave);
});

const background = computed(() => (
  `radial-gradient(circle at ${mouseX.value}px ${mouseY.value}px, ${props.gradientColor} 0%, transparent 70%)`
));

const cssVars = computed(() => ({ "--cs-opacity": props.opacity }));
</script>

<template>
  <div
    ref="root" class="card-spotlight" :class="{ on: hovering }"
    :style="[cssVars, { background }]" aria-hidden="true"
  />
</template>

<style scoped>
.card-spotlight {
  pointer-events: none;
  position: absolute;
  inset: 0;
  border-radius: inherit;
  opacity: 0;
  transition: opacity var(--mo-normal) var(--ease);
}

.card-spotlight.on {
  opacity: var(--cs-opacity);
}
</style>
