<script setup>
/**
 * 悬停信息卡。改自 Inspira UI（MIT）的 `animated-tooltip`：指针停在某块表面上时，
 * 上方浮出一张跟着指针轻微偏转的小卡，用来放那块表面上写不下的字。
 *
 * 与原件的四处不同：
 *   1. **它是壳，不是头像堆**。原件自己 `v-for` 渲染一串 `-mr-4` 相互叠住的
 *      圆头像（那是"团队页"的画法），卡片贴在其中一个上面。本项目的用法是
 *      封面横带：一块矩形缩略图配一行写不下的标题。所以被悬停的东西交回默认
 *      插槽，组件只管那张浮卡。
 *   2. **居中不吃 transform**。原件用 `left-1/2 -translate-x-1/2` 居中，又把
 *      `translateX / rotate` 交给 Motion 写进同一个 transform —— 两边只能活
 *      一个。这里居中走 `left:0; right:0; width:max-content; margin-inline:auto`，
 *      偏转走自定义属性 + `transform`，入场/离场走独立的 `translate` / `scale`
 *      属性，两套互不覆盖。
 *   3. **颜色走令牌，并且去掉那两条彩边**。原件卡底是 emerald 与 sky 两道
 *      渐变 hairline（`via-emerald-500` / `via-sky-500`），方案 §3.2 定了
 *      主色全局唯一、功能色只表语义 —— 装饰用的第三种色相不能进来。改成一道
 *      `--line-strong` 实线；`bg-black` / `text-white` 换成 `--bg-elevated` /
 *      `--text-1`，浅色主题下才不是一块黑斑。
 *   4. **不引 motion-v**。原件的弹簧入场改成本地 CSS 过渡（Vue 内置 `<Transition>`），
 *      把 motion-v / motion-dom（打包里 100KB+ 的投影引擎）从整条媒体库首屏里请出去；
 *      减动效由全局 `html[data-motion="reduced"]` 规则压平，与其它组件同一口径。
 *
 * 用法：宿主给 `position: relative`（本组件已带），卡浮在宿主上方 8px。
 */
import { computed, onBeforeUnmount, ref } from "vue";

defineProps({
  /** 主行：一般是作品标题。 */
  label: { type: String, default: "" },
  /** 副行：作者、体积、时间这类次级信息。 */
  caption: { type: String, default: "" },
});

const hostRef = ref(null);
const shown = ref(false);
/** 指针相对宿主中心的偏移（px），用来做那一点偏转。 */
const offset = ref(0);
/** 悬停期间盒子只量一次；pointermove 按帧合并写 offset，避免每个鼠标事件都
 *  读一次布局（getBoundingClientRect）并触发一次组件重渲染。 */
let hostBox = null;
let pendingX = 0;
let raf = 0;

function flush() {
  raf = 0;
  if (!hostBox) return;
  offset.value = pendingX - (hostBox.left + hostBox.width / 2);
}

function place(event) {
  pendingX = event.clientX;
  if (!raf) raf = requestAnimationFrame(flush);
}

function enter(event) {
  hostBox = hostRef.value ? hostRef.value.getBoundingClientRect() : null;
  pendingX = event.clientX;
  offset.value = event.clientX - (hostBox ? hostBox.left + hostBox.width / 2 : 0);
  shown.value = true;
}

function leave() {
  shown.value = false;
  hostBox = null;
  if (raf) {
    cancelAnimationFrame(raf);
    raf = 0;
  }
}

onBeforeUnmount(() => {
  if (raf) cancelAnimationFrame(raf);
  raf = 0;
});

const lean = computed(() => ({
  "--tip-x": `${(offset.value / 100) * 18}px`,
  "--tip-r": `${(offset.value / 100) * 6}deg`,
}));
</script>

<template>
  <div
    ref="hostRef"
    class="tooltip-host"
    @mouseenter="enter"
    @mousemove="place"
    @mouseleave="leave"
  >
    <slot />
    <Transition name="tip-pop">
      <div
        v-if="shown && (label || caption)"
        class="tooltip-card"
        :style="lean"
        aria-hidden="true"
      >
        <span class="tooltip-label clip">{{ label }}</span>
        <span v-if="caption" class="tooltip-caption clip">{{ caption }}</span>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.tooltip-host {
  position: relative;
}
/* 悬停时把宿主提到相邻缩略图之上，卡才压得住旁边那一格 */
.tooltip-host:hover {
  z-index: 30;
}
.tooltip-card {
  position: absolute;
  bottom: calc(100% + 8px);
  /* 居中不吃 transform：见文件头第 2 条 */
  left: 0;
  right: 0;
  width: max-content;
  max-width: 260px;
  margin-inline: auto;
  transform-origin: 50% 100%;
  transform: translateX(var(--tip-x, 0px)) rotate(var(--tip-r, 0deg));
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 10px;
  border: 1px solid var(--line);
  border-bottom-color: var(--line-strong);
  border-radius: var(--r-md);
  background: var(--bg-elevated);
  box-shadow: var(--sh-heavy), inset 0 1px 0 var(--edge-top);
  pointer-events: none;
  white-space: nowrap;
}
/* 入场/离场走独立 translate/scale 属性，与上面的偏转 transform 叠加不冲突 */
.tip-pop-enter-active,
.tip-pop-leave-active {
  transition:
    opacity var(--mo-fast) var(--ease),
    translate var(--mo-normal) cubic-bezier(0.2, 1.15, 0.3, 1),
    scale var(--mo-normal) cubic-bezier(0.2, 1.15, 0.3, 1);
}
.tip-pop-enter-from,
.tip-pop-leave-to {
  opacity: 0;
  translate: 0 12px;
  scale: 0.94;
}
.tip-pop-enter-to,
.tip-pop-leave-from {
  opacity: 1;
  translate: 0 0;
  scale: 1;
}
.tooltip-label {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-1);
}
.tooltip-caption {
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-3);
}
</style>
