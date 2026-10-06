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
import { computed, ref } from "vue";
import { reducedMotion } from "../../theme/motion";

/* 减动效走 theme/motion.js：系统 prefers-reduced-motion 与设置里的「减动效」
   合成一个答案，而且是响应式的 —— 在设置页当场切档，还挂在屏上的格子要立刻停。 */

/** 侧身上限（度）。见文件头第 2 条。 */
const TILT = 3;

const hostEl = ref(null);
const inside = ref(false);
const state = ref({ x: 50, y: 50, rx: 0, ry: 0 });

function track(event) {
  const host = hostEl.value;
  if (!host) return;
  const box = host.getBoundingClientRect();
  if (!box.width || !box.height) return;
  const px = (event.clientX - box.left) / box.width;
  const py = (event.clientY - box.top) / box.height;
  state.value = {
    x: px * 100,
    y: py * 100,
    rx: (0.5 - py) * 2 * TILT,
    ry: (px - 0.5) * 2 * TILT,
  };
}

function enter(event) {
  inside.value = true;
  track(event);
}

function leave() {
  inside.value = false;
  state.value = { ...state.value, rx: 0, ry: 0 };
}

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
  perspective: 700px;
  border-radius: inherit;
}
.glare-body {
  position: relative;
  display: block;
  overflow: hidden;
  border-radius: inherit;
  transform: rotateX(var(--r-x)) rotateY(var(--r-y));
  transform-origin: 50% 50%;
  transition: transform var(--mo-slow) var(--ease);
  will-change: transform;
  background: var(--bg-surface);
}
.glare-sheen {
  position: absolute;
  inset: 0;
  z-index: 2;
  border-radius: inherit;
  pointer-events: none;
  mix-blend-mode: soft-light;
  opacity: var(--glare);
  background-image: radial-gradient(
    farthest-corner circle at var(--m-x) var(--m-y),
    var(--sheen) 0%,
    transparent 58%
  );
  transition: opacity var(--mo-normal) var(--ease);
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
