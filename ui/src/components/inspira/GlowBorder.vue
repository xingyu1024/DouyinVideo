<script setup>
/**
 * 发光描边。改自 Inspira UI 的 `glow-border`：一圈缓慢转动的锥形渐变（conic
 * gradient）只露出边框那一条，悬浮时点亮。
 *
 * 与原件的两处不同，都是本项目的硬约束逼出来的：
 *   1. **不包裹内容**。原件是个 wrapper，要替宿主画背景与圆角，那等于越过
 *      "组件外观只走 Naive UI API"这条线去改按钮/卡片长相。这里和 BorderBeam
 *      一样做成纯覆盖层：宿主自己 `position: relative` + 有圆角，本组件 absolute
 *      贴上去，`pointer-events: none`，不参与布局也不吃掉点击。
 *   2. 原件的色值与 blur 全写在 Tailwind 任意属性里（`#0000002d` 之类），
 *      这里一律换成 var(--brand) / var(--alt)，样式守卫的色值字面量那条才拦得住。
 *
 * 转动怎么做：锥形渐变本身没法用 background-position 转，`@property` 注册一个
 * 可动画角度又要依赖 CSSOM 注册时序。所以取更笨也更稳的一招——把一块超尺寸的
 * 方形渐变整块转起来，外面那层 mask 只留边框那一圈，于是"转"这件事被裁成
 * "颜色沿边框扫过"。
 *
 * 悬浮点亮靠一条全局规则（styles/index.css）：覆盖层恒为宿主的直接子元素，
 * `:hover > .glow-border` 就够了，不必让组件知道宿主叫什么、也不必 JS 监听。
 *
 * 3. **平时不转**（P7）：锥形渐变默认停在 `paused`，指针进宿主或键盘聚焦才转。
 * 按方案 §6.3 的口径，"运行前常驻动画 = 0 个"——面板描边在三页各转一根，
 * 那是三份白烧的合成帧，而它静止时本来也只是一道很淡的边（idle 0.2），
 * 转与不转读不出差别；真需要它的时刻恰恰是指针停在面板上那一下。
 */
import { computed } from "vue";

const props = defineProps({
  /** 转一圈的秒数。 */
  duration: { type: Number, default: 9 },
  /** 描边厚度（px）。 */
  width: { type: Number, default: 1 },
  /** 静止时的亮度，0 表示平时完全不亮、只在悬浮时出现。 */
  opacity: { type: Number, default: 0.45 },
  /** 悬浮时抬到多亮。 */
  hotOpacity: { type: Number, default: 0.95 },
  colorA: { type: String, default: "var(--brand)" },
  colorB: { type: String, default: "var(--alt)" },
});

const cssVars = computed(() => ({
  "--gb-duration": `${props.duration}s`,
  "--gb-width": `${props.width}px`,
  "--gb-idle": props.opacity,
  "--gb-hot": props.hotOpacity,
  "--gb-a": props.colorA,
  "--gb-b": props.colorB,
}));
</script>

<template>
  <span class="glow-border" :style="cssVars" aria-hidden="true">
    <span class="gb-slab" />
  </span>
</template>

<style scoped>
.glow-border {
  pointer-events: none;
  position: absolute;
  inset: 0;
  border-radius: inherit;
  /* padding 决定环的厚度：mask 取 content-box 与 border-box 的差集，
     于是只剩最外圈这一条。box-sizing 在 index.css 里全局是 border-box。 */
  padding: var(--gb-width);
  overflow: hidden;
  opacity: var(--gb-idle);
  transition: opacity var(--mo-normal) var(--ease);
  mask: linear-gradient(white, white) content-box, linear-gradient(white, white);
  mask-composite: exclude;
}

.gb-slab {
  position: absolute;
  left: 50%;
  top: 50%;
  width: 160%;
  aspect-ratio: 1;
  translate: -50% -50%;
  background: conic-gradient(
    from 0deg,
    var(--gb-a),
    transparent 22%,
    var(--gb-b) 45%,
    transparent 68%,
    var(--gb-a)
  );
  animation: gb-spin var(--gb-duration) linear infinite;
  /* 默认停住。`infinite` 只是"转起来时一直转"，真跑不跑看这条 ——
     宿主 hover / focus-within 时由 index.css 的全局规则把它改成 running
     （跨文件规则必须带 !important，SFC scoped 样式是无分层的，见那条注释）。 */
  animation-play-state: var(--gb-play, paused);
}

@keyframes gb-spin {
  to {
    rotate: 360deg;
  }
}

@media (prefers-reduced-motion: reduce) {
  /* 停转但不停光：描边还在，只是不再扫 —— 关掉动效不该把信息一起关掉 */
  .gb-slab {
    animation: none;
  }
}
</style>
