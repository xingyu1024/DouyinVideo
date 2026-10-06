<script setup>
/**
 * 网格背景。改自 Inspira UI（Aceternity / Magic UI 的 Vue 移植，MIT）的
 * `pattern-background`：两层 linear-gradient 画出的坐标系网格，纯 CSS、零依赖。
 *
 * 原件有 8 个漂移方向、点/格两种变体、还有一圈 cva 变体表；这里只留"网格"
 * 一种 —— 其余方向与点阵在本项目一个都用不上，留着只是给样式守卫添扫描面积（YAGNI）。
 *
 * **不漂了**。上一版它 90 秒走一格，慢到谁也看不见，但那一格是每帧重绘的
 * background-position —— 常驻动画的预算是"运行前 0 个"（docs/UI重构方案.md §6.3），
 * 看不见却在烧帧的动画正是这条预算要砍的东西。所以漂移连同 speed / animate
 * 两个参数一起删掉，只留一张静止的坐标系。
 */
import { computed } from "vue";

const props = defineProps({
  /** 格子边长（px）。 */
  cell: { type: Number, default: 44 },
});

const cssVars = computed(() => ({
  "--pb-cell": `${props.cell}px`,
}));
</script>

<template>
  <div class="pattern-bg" :style="cssVars" aria-hidden="true" />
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
</style>
