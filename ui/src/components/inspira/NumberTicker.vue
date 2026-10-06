<script setup>
/**
 * 数字滚动。对应 Inspira UI 的 `number-ticker`，但**不装 @vueuse/core**：
 * 原件的动画全靠 `useTransition`，为一个小计数器引一整包响应式工具库不值，
 * 这里十几行 requestAnimationFrame 就够（同 D96 里"抄改不装包"的口径）。
 *
 * 用武之地只有一个：数字**变化时**让人眼跟得上。所以它只在会动的统计位上出现
 * （清单页的筛选计数、记录页的条数），静态数字一律直接写，别为了炫而滚。
 *
 * 两个容易忽略的点：
 *   - 等宽数字（tabular-nums）是必须的，否则 9→10 那一帧整行会横向抖一下；
 *   - 值连续变化时要从"当前显示的那个数"接着滚，不能每次都从 0 起跳 ——
 *     SSE 连着推两次刷新时，从 0 起跳看着像数字在抽搐。
 */
import { onBeforeUnmount, ref, watch } from "vue";
import { reducedMotion } from "../../theme/motion";

const props = defineProps({
  value: { type: Number, default: 0 },
  /** 滚一次的毫秒数。 */
  duration: { type: Number, default: 700 },
  decimals: { type: Number, default: 0 },
});

const shown = ref(props.value);
let raf = 0;

/* 关掉动效就一步到位：这是无障碍约定，不是"动画慢一点"。
   reducedMotion 来自 theme/motion.js —— 系统 prefers-reduced-motion 与设置里的
   「减动效」合成一个答案，且是响应式的：正在滚的这一下也要立刻停在目标值上。 */

function format(n) {
  return n.toFixed(props.decimals);
}

function rollTo(target) {
  cancelAnimationFrame(raf);
  const from = shown.value;
  const delta = target - from;
  if (reducedMotion.value || delta === 0 || !Number.isFinite(target)) {
    shown.value = Number.isFinite(target) ? target : 0;
    return;
  }
  const start = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - start) / props.duration);
    // easeOutCubic：起步快、收尾稳，读数的人能在减速段看清末位
    const eased = 1 - (1 - t) ** 3;
    shown.value = from + delta * eased;
    if (t < 1) raf = requestAnimationFrame(step);
    else shown.value = target;
  };
  raf = requestAnimationFrame(step);
}

watch(() => props.value, rollTo, { immediate: true });
watch(reducedMotion, (on) => {
  if (!on) return;
  cancelAnimationFrame(raf);
  shown.value = props.value;
});

onBeforeUnmount(() => cancelAnimationFrame(raf));
</script>

<template>
  <span class="num-ticker">{{ format(shown) }}</span>
</template>

<style scoped>
.num-ticker {
  font-variant-numeric: tabular-nums;
}
</style>
