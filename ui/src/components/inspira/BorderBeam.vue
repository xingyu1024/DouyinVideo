<script setup>
/**
 * 边框流光。改自 Inspira UI（Aceternity / Magic UI 的 Vue 移植，MIT）的
 * `border-beam`：一道渐变色的小方块沿元素外圈跑一圈，靠 CSS `offset-path`
 * 描边，不需要任何 JS 与动画库。
 *
 * 与原件的三处不同，都是本项目的硬约束逼出来的：
 *   1. 颜色不吃 props 里的字面量，默认走主题令牌 var(--beam-from/to)，
 *      否则 `tests/test_ui_style.py` 的色值字面量守卫直接拦下；
 *   2. 原件那一长串 Tailwind 任意属性（[offset-path:...]、mask-intersect!）
 *      换成普通 CSS —— 可读性是一方面，样式守卫扫的是源码行，任意属性里
 *      夹一个 rgba() 就会误伤；
 *   3. 补了 prefers-reduced-motion：项目动效约定是"只用于状态变更"，
 *      用户关了动效就不该有一圈东西在跑。
 *
 * 用法：父元素必须 relative + 有圆角，本组件 absolute 贴上去（rounded inherit）。
 */
import { computed } from "vue";

const props = defineProps({
  /** 流光方块的边长（px）。越大光带越长。 */
  size: { type: Number, default: 160 },
  /** 跑一圈的秒数。 */
  duration: { type: Number, default: 8 },
  /** 描边宽度（px）。 */
  borderWidth: { type: Number, default: 1 },
  /** 光块锚在边框上的百分比位置。 */
  anchor: { type: Number, default: 90 },
  colorFrom: { type: String, default: "var(--beam-from)" },
  colorTo: { type: String, default: "var(--beam-to)" },
  delay: { type: Number, default: 0 },
});

const cssVars = computed(() => ({
  "--bb-size": props.size,
  "--bb-duration": `${props.duration}s`,
  "--bb-border-width": props.borderWidth,
  "--bb-anchor": props.anchor,
  "--bb-from": props.colorFrom,
  "--bb-to": props.colorTo,
  "--bb-delay": `${props.delay}s`,
}));
</script>

<template>
  <div class="border-beam" :style="cssVars" aria-hidden="true" />
</template>

<style scoped>
.border-beam {
  pointer-events: none;
  position: absolute;
  inset: 0;
  border-radius: inherit;
  border: calc(var(--bb-border-width) * 1px) solid transparent;
  /* 两层 mask 取交集：内层全透明、外层全实色，clip 分别落在 padding-box 与
     border-box，交集就只剩边框那一圈 —— 光才不会漏进内容区。 */
  mask: linear-gradient(transparent, transparent), linear-gradient(white, white);
  mask-clip: padding-box, border-box;
  mask-composite: intersect;
}

.border-beam::after {
  content: "";
  position: absolute;
  aspect-ratio: 1;
  width: calc(var(--bb-size) * 1px);
  background: linear-gradient(to left, var(--bb-from), var(--bb-to), transparent);
  offset-anchor: calc(var(--bb-anchor) * 1%) 50%;
  offset-path: rect(0 auto auto 0 round calc(var(--bb-size) * 1px));
  animation: border-beam-travel var(--bb-duration) linear infinite;
  animation-delay: var(--bb-delay);
}

@keyframes border-beam-travel {
  to {
    offset-distance: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  .border-beam::after {
    animation: none;
    opacity: 0;
  }
}
</style>
