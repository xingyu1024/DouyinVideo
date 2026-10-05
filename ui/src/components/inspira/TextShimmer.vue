<script setup>
/**
 * 文字流光。改自 Inspira UI 的 `text-shimmer`：一道高光沿字面慢慢扫过，
 * 靠 background-clip: text 把渐变"印"到字形上。
 *
 * 和另外几个覆盖层组件不同，这个**必须包住文字** —— 效果长在字上，
 * 做成覆盖层就只能盖住字、改不了字。所以它是个 inline 元素，用在
 * "正在发生但还没结束"的短文案上（识别中、连接中），不拿它去做正文。
 *
 * 基色默认吃 var(--text-3)：会被它点亮的字本来就该是弱化的一档，
 * 正文用流光等于让一句话抢整屏的注意力。
 */
import { computed } from "vue";

const props = defineProps({
  /** 扫一次的秒数。 */
  duration: { type: Number, default: 2.4 },
  /** 字面底色（也是高光的起点/终点）。 */
  base: { type: String, default: "var(--text-3)" },
  /** 高光那一档的颜色。 */
  highlight: { type: String, default: "var(--brand-text)" },
});

const cssVars = computed(() => ({
  "--ts-duration": `${props.duration}s`,
  "--ts-base": props.base,
  "--ts-highlight": props.highlight,
}));
</script>

<template>
  <span class="text-shimmer" :style="cssVars"><slot /></span>
</template>

<style scoped>
.text-shimmer {
  background-image: linear-gradient(
    100deg,
    var(--ts-base) 35%,
    var(--ts-highlight) 50%,
    var(--ts-base) 65%
  );
  background-size: 240% 100%;
  background-repeat: no-repeat;
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
  animation: text-shimmer-sweep var(--ts-duration) linear infinite;
}

@keyframes text-shimmer-sweep {
  from {
    background-position: 120% 0;
  }
  to {
    background-position: -20% 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  /* 停在后片的基色上：字仍然完整可读，只是不再扫 */
  .text-shimmer {
    animation: none;
    background-image: none;
    color: var(--ts-base);
  }
}
</style>
