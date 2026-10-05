<script setup>
/**
 * 极光带。对应 Inspira UI 的 `aurora-background`，但只取它**背景那一层**。
 *
 * 原件把内容包在里面、用 motion-v 的 `<Motion while-in-view>` 做入场淡入。
 * 这里两样都不要：
 *   - motion-v 是一整包动画运行时，只为一条背景带引它不划算（同 D96 不取
 *     Aurora/Particles 的理由）；
 *   - 包裹内容会跟着滚动容器走，而这条带子恒在窗口顶部、不随页面滚。
 *
 * 动的是 transform，不是 background-position。这条是性能上的关键：
 * 一个 blur(60px) 的层如果每帧改 background-position，等于每帧重画一遍渐变
 * 再重跑一次高斯模糊，主窗里同时挂着表格与内嵌浏览器时会直接掉帧。
 * 改成 translate/scale 后模糊结果被烘进合成层，动画只是挪动那一层。
 *
 * 颜色两端仍是品牌红与辅助青（--aurora-a / --aurora-b），不引第三种色相。
 */
import { computed } from "vue";

const props = defineProps({
  /** 一个来回的秒数。 */
  speed: { type: Number, default: 34 },
  opacity: { type: Number, default: 1 },
  animate: { type: Boolean, default: true },
});

const cssVars = computed(() => ({
  "--au-speed": `${props.speed}s`,
  "--au-opacity": props.opacity,
}));
</script>

<template>
  <div class="aurora-band" :class="{ move: animate }" :style="cssVars" aria-hidden="true" />
</template>

<style scoped>
.aurora-band {
  pointer-events: none;
  position: absolute;
  left: -30%;
  right: -30%;
  top: -22%;
  height: 58%;
  opacity: var(--au-opacity);
  background: linear-gradient(
    100deg,
    transparent 6%,
    var(--aurora-a) 30%,
    var(--aurora-b) 52%,
    transparent 82%
  );
  filter: blur(64px) saturate(1.2);
  transform: translate3d(-8%, 0, 0) rotate(-4deg) scale(1.05);
}

.aurora-band.move {
  animation: aurora-drift var(--au-speed) ease-in-out infinite alternate;
  will-change: transform;
}

@keyframes aurora-drift {
  from {
    transform: translate3d(-8%, 0, 0) rotate(-4deg) scale(1.05);
  }
  to {
    transform: translate3d(8%, 6%, 0) rotate(3deg) scale(1.18);
  }
}

@media (prefers-reduced-motion: reduce) {
  .aurora-band.move {
    animation: none;
  }
}
</style>
