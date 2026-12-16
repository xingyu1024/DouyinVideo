<script setup>
/**
 * 高光卡。改自 Inspira UI（MIT）的 `glare-card`：指针在卡面上走，卡跟着微微侧身，
 * 面上跟着一道随指针散开的高光。
 *
 * 与原件的三处不同：
 *   1. **foil 那三层彩虹镀膜整个删掉**。原件的底子是
 *      `repeating-linear-gradient` 的红→黄→绿→青→蓝→紫七色 + 一张 SVG 箔纹，
 *      `background-blend-mode: hue` —— 那是一张"收藏卡"的皮，方案 §5.2 定了
 *      不新增色相、光效只在承担语义时出现。这里只留指针追的那道高光，
 *      颜色走 `--sheen`（深色是极淡的白，浅色自动翻成极淡的影）。
 *   2. **侧身幅度收到 3°，且不进入减动效**。原件按指针转 ±14°，配 320px 的
 *      收藏卡可以，这张卡旁边是行高 36px 的数据表：转多了字会糊，整屏都在晃。
 *      `prefers-reduced-motion` 与设置里的「减动效」下高光照给（它说的是"这是一张能点开的影像"），
 *      侧身与过渡取消。
 *   3. **尺寸交回宿主**。原件写死 `w-[320px] aspect-17/21`，本项目的网格是
 *      `auto-fill` 铺的，卡片宽与媒体比例由宿主定，这里只做"面"这一件事。
 *
 * 用法：宿主给宽度和 `position: relative`（本组件已带），内容放默认插槽；
 * 圆角跟着宿主走（`border-radius: inherit`），所以宿主自己那层圆角就是卡的圆角。
 */
import { computed, onBeforeUnmount, ref } from "vue";
import { reducedMotion } from "../../theme/motion";

/* 减动效走 theme/motion.js：系统 prefers-reduced-motion 与设置里的「减动效」
   合成一个答案，而且是响应式的 —— 在设置页当场切档，还挂在屏上的格子要立刻停。 */

/** 侧身上限（度）。见文件头第 2 条。 */
const TILT = 3;

const hostEl = ref(null);
const inside = ref(false);
const state = ref({ x: 50, y: 50, rx: 0, ry: 0 });
/** 指针进入时量一次盒子；move 里只记坐标，一帧最多写一次响应式状态。
 *  原来每次 pointermove 都 getBoundingClientRect + 换一份新 state，120Hz 鼠标
 *  会让这一格每秒重渲染上百次（媒体墙上悬停时最明显）。 */
let box = null;
let pending = null;
let raf = 0;

function flush() {
  raf = 0;
  if (!inside.value || !box || !pending) return;
  const { clientX, clientY } = pending;
  pending = null;
  if (!box.width || !box.height) return;
  const px = (clientX - box.left) / box.width;
  const py = (clientY - box.top) / box.height;
  state.value = {
    x: px * 100,
    y: py * 100,
    rx: (0.5 - py) * 2 * TILT,
    ry: (px - 0.5) * 2 * TILT,
  };
}

function track(event) {
  pending = { clientX: event.clientX, clientY: event.clientY };
  if (!raf) raf = requestAnimationFrame(flush);
}

function enter(event) {
  inside.value = true;
  box = hostEl.value ? hostEl.value.getBoundingClientRect() : null;
  track(event);
}

function leave() {
  inside.value = false;
  box = null;
  pending = null;
  if (raf) {
    cancelAnimationFrame(raf);
    raf = 0;
  }
  state.value = { ...state.value, rx: 0, ry: 0 };
}

onBeforeUnmount(() => {
  if (raf) cancelAnimationFrame(raf);
  raf = 0;
});

const cssVars = computed(() => ({
  "--m-x": `${state.value.x}%`,
  "--m-y": `${state.value.y}%`,
  "--r-x": `${state.value.rx}deg`,
  "--r-y": `${state.value.ry}deg`,
  "--glare": inside.value ? "1" : "0",
}));
</script>

<template>
  <div
    ref="hostEl"
    class="glare-card"
    :class="{ 'is-flat': reducedMotion }"
    :style="cssVars"
    @pointerenter="enter"
    @pointermove="track"
    @pointerleave="leave"
  >
    <div class="glare-body">
      <slot />
    </div>
    <span class="glare-sheen" aria-hidden="true" />
  </div>
</template>

<style scoped>
.glare-card {
  position: relative;
  isolation: isolate;
  border-radius: inherit;
}
.glare-body {
  position: relative;
  display: block;
  overflow: hidden;
  border-radius: inherit;
  /* perspective() 写在自身 transform 里，而不是父级 perspective：静止的格子
     不再各自常驻一个 3D 渲染上下文（媒体墙几十格时这是实打实的合成开销）。 */
  transform: perspective(700px) rotateX(var(--r-x)) rotateY(var(--r-y));
  transform-origin: 50% 50%;
  transition: transform var(--mo-slow) var(--ease);
  background: var(--bg-surface);
}
/* 只在指针落到这一格时才提升为合成层：常驻 will-change 会让墙上几十张卡
   同时各占一份 GPU 纹理，静止时白白吃显存。 */
.glare-card:hover .glare-body {
  will-change: transform;
}
.glare-sheen {
  position: absolute;
  inset: 0;
  z-index: 2;
  border-radius: inherit;
  pointer-events: none;
  opacity: var(--glare);
  background-image: radial-gradient(
    farthest-corner circle at var(--m-x) var(--m-y),
    var(--sheen) 0%,
    transparent 58%
  );
  transition: opacity var(--mo-normal) var(--ease);
}
/* 混合模式只在指针落上去时才启用：静止的几十格不用各自开一层混合。 */
.glare-card:hover .glare-sheen {
  mix-blend-mode: soft-light;
}
/* 减动效：不侧身、不过渡，高光仍然跟着指针（它是"可点开"的提示，不是炫技） */
.is-flat .glare-body,
.is-flat .glare-sheen {
  transition: none;
}
.is-flat .glare-body {
  transform: none;
}
</style>
