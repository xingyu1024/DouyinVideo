<script setup>
/**
 * 文字流光。改自 Inspira UI 的 `text-shimmer`：一道高光沿字面慢慢扫过，
 * 靠 background-clip: text 把渐变"印"到字形上。
 *
 * 和另外几个覆盖层组件不同，这个**必须包住文字** —— 效果长在字上，
 * 做成覆盖层就只能盖住字、改不了字。所以它是个 inline 元素。
 *
 * 用途限定在页头那一个标题上（四页各一处），别拿它做正文或列表项：
 * 流光是在喊"看我"，一处屏幕喊两次就等于没喊。
 *
 * 基色默认吃 var(--text-1)：标题是整屏最亮的一档字，弱化反而把层级做反了
 * （第一版默认 --text-3，截图里"主页清单"比它旁边的说明文字还淡）。
 * 真要弱化一档的场景（状态行）在调用处显式传 base。
 *
 * **扫一次就停**（P7）：`infinite` 换成一次，`animationend` 之后摘掉渐变、字回到实色。
 * 方案 §6.3 的口径是"运行前常驻动画 = 0 个"，而这道流光原先在三页标题上一直扫 ——
 * 静态截图看不出差别，代价却是三份永不停止的合成帧。改成"进页面扫一道"，读起来
 * 正好是"这一屏刚到位"，也不再有"标题一直在闪"的观感。
 */
import { computed, ref } from "vue";

const props = defineProps({
  /** 扫一次的秒数。标题是常驻元素，节奏必须慢，2~3s 会像霓虹灯牌。 */
  duration: { type: Number, default: 4.2 },
  /** 字面底色（也是高光的起点/终点）。 */
  base: { type: String, default: "var(--text-1)" },
  /** 高光那一档的颜色。 */
  highlight: { type: String, default: "var(--brand-text)" },
});

const cssVars = computed(() => ({
  "--ts-duration": `${props.duration}s`,
  "--ts-base": props.base,
  "--ts-highlight": props.highlight,
}));

/** 扫完了。见 `.is-done` 那条：末帧的高光压在最后一个字上，留着不好看。 */
const done = ref(false);
</script>

<template>
  <span
    class="text-shimmer" :class="{ 'is-done': done }" :style="cssVars"
    @animationend="done = true"
  ><slot /></span>
</template>

<style scoped>
.text-shimmer {
  /* 高光只占字面 8% 的宽度（46%~54%）：原来 35%~65% 时半个词同时变红，
     读起来像整条标题在闪，而不是"有一道光扫过去"。 */
  background-image: linear-gradient(
    100deg,
    var(--ts-base) 46%,
    var(--ts-highlight) 50%,
    var(--ts-base) 54%
  );
  /* 图宽恒为字面的两倍、位置只在 0%~100% 之间走 —— 这两个数字是一对，
     不能各调各的：background-repeat 是 no-repeat，图一旦整块滑出字面，
     那一段就没有任何背景可裁，而 color 是 transparent，字直接消失
     （第一版 size 240% / 120%→-20% 时，标题末尾那个字每轮都会被啃掉一截）。
     size 200% 时偏移量 = p*(1-2) = -p，p∈[0,1] 让图始终盖满 [0,1] 的字面。 */
  background-size: 200% 100%;
  background-repeat: no-repeat;
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
  animation: text-shimmer-sweep var(--ts-duration) linear 1;
}

/* 扫完把渐变摘掉，字回到实色。
   为什么不靠 `animation-fill-mode` 停在末帧：末帧的 `background-position` 是 0%，
   而图宽 200%、可见区间只到 [0, 0.5]，高光（图内 50%）此刻正好压在最右边那个字上
   —— 留着等于给标题末尾挂一道永久的高光。也不能再把位置往前推：渐变整块滑出字面时
   `background-repeat: no-repeat` 没有背景可裁，`color: transparent` 会把字整段吃掉
   （D97 记的就是这个，最后一个字截断消失）。摘掉渐变是最干净的收法。 */
.text-shimmer.is-done {
  background-image: none;
  color: var(--ts-base);
}

@keyframes text-shimmer-sweep {
  /* 100% → 0%：高光从字面左端走到右端（见上面那条 size 与区间的对应关系） */
  from {
    background-position: 100% 0;
  }
  to {
    background-position: 0% 0;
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
