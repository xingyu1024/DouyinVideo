<script setup>
/**
 * 网格背景。改自 Inspira UI（Aceternity / Magic UI 的 Vue 移植，MIT）的
 * `pattern-background`：两层 linear-gradient 画出的坐标系网格，靠
 * background-position 慢慢漂，纯 CSS、零依赖。
 *
 * 原件有 8 个漂移方向、点/格两种变体、还有一圈 cva 变体表；这里只留
 * "网格 + 向上漂一档"这一种 —— 其余方向与点阵在本项目一个都用不上，
 * 留着只是给样式守卫添扫描面积（YAGNI）。
 *
 * 漂移距离正好是一个格子：background-position 从 `0 cell` 走到 `0 0`，
 * 循环点首尾相接，看不出跳变。速度默认 90 秒一格，慢到意识不到在动，
 * 但截图对比时能看出"这张是活的"。
 */
import { computed } from "vue";

const props = defineProps({
  /** 漂一个格子要多少毫秒。 */
  speed: { type: Number, default: 90000 },
  /** 格子边长（px）。 */
  cell: { type: Number, default: 44 },
  animate: { type: Boolean, default: true },
});

const cssVars = computed(() => ({
  "--pb-speed": `${props.speed}ms`,
  "--pb-cell": `${props.cell}px`,
}));
</script>

<template>
  <div class="pattern-bg" :class="{ move: animate }" :style="cssVars" aria-hidden="true" />
</template>

<style scoped>
.pattern-bg {
  pointer-events: none;
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(to right, var(--grid-line) 1px, transparent 1px),
    linear-gradient(to bottom, var(--grid-line) 1px, transparent 1px);
  background-size: var(--pb-cell) var(--pb-cell);
}

.pattern-bg.move {
  animation: pattern-drift var(--pb-speed) linear infinite;
}

@keyframes pattern-drift {
  from {
    background-position: 0 var(--pb-cell);
  }
  to {
    background-position: 0 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .pattern-bg.move {
    animation: none;
  }
}
</style>
