<script setup>
/**
 * 表面扫光。取自 Inspira UI 的 `shimmer-button` 里**贴在表面上那一层**——
 * 原件的按钮本体（背景、圆角、内边距）一概没要：那属于"组件外观"，
 * 本项目的口径是外观只走 Naive UI 的 themeOverrides，Tailwind 只管布局。
 *
 * 所以它和 BorderBeam / GlowBorder 是同一类东西：一个 `pointer-events: none`
 * 的纯覆盖层，宿主自己 `position: relative` + 有圆角，本组件铺满并裁住。
 *
 * 分工别搞混：
 *   BorderBeam   沿边框跑一圈的光   → 只给任务条（"正在干活"）
 *   GlowBorder   边框整圈慢慢变色   → 给可停留的面板与命令条
 *   SheenSweep   从表面上斜掠过高光 → 给主操作，一次扫一下，节奏最快
 *
 * 一道 band 用 translate 的百分比自己走位，不动 width/left，
 * 这样全程只有 transform 在变，合成层就能吃掉，不触发重排。
 */
import { computed } from "vue";

const props = defineProps({
  /** 扫一次（含停顿）的秒数。 */
  duration: { type: Number, default: 3.6 },
  /** 高光带占宿主宽度的比例。 */
  band: { type: Number, default: 0.34 },
  /** 倾斜角度（deg）。 */
  skew: { type: Number, default: 18 },
  /** 起始延迟，多个实例错开用。 */
  delay: { type: Number, default: 0 },
  color: { type: String, default: "var(--sheen)" },
});

const cssVars = computed(() => ({
  "--sh-duration": `${props.duration}s`,
  "--sh-band": `${props.band * 100}%`,
  "--sh-skew": `${props.skew}deg`,
  "--sh-delay": `${props.delay}s`,
  "--sh-color": props.color,
}));
</script>

<template>
  <span class="sheen" :style="cssVars" aria-hidden="true">
    <span class="sheen-band" />
  </span>
</template>

<style scoped>
.sheen {
  pointer-events: none;
  position: absolute;
  inset: 0;
  border-radius: inherit;
  overflow: hidden;
}

.sheen-band {
  position: absolute;
  top: -60%;
  bottom: -60%;
  left: 0;
  width: var(--sh-band);
  background: linear-gradient(100deg, transparent, var(--sh-color), transparent);
  animation: sheen-run var(--sh-duration) var(--ease) infinite;
  animation-delay: var(--sh-delay);
  will-change: transform;
}

@keyframes sheen-run {
  0% {
    transform: translateX(-120%) skewX(calc(var(--sh-skew) * -1));
    opacity: 0;
  }
  10% {
    opacity: 1;
  }
  45% {
    transform: translateX(360%) skewX(calc(var(--sh-skew) * -1));
    opacity: 0;
  }
  100% {
    transform: translateX(360%) skewX(calc(var(--sh-skew) * -1));
    opacity: 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .sheen-band {
    animation: none;
    opacity: 0;
  }
}
</style>
