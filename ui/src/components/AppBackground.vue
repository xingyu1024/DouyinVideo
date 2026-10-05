<script setup>
/**
 * 全局背景层：一张慢慢漂的坐标网格 + 两团极淡的光晕（品牌红在左上、辅助青在右下）。
 *
 * 为什么是 fixed 且 z-index 为负：四页共用一套骨架，背景若跟着路由重绘，
 * 每次切页都会闪一下，比一直在那儿更吵。负 z-index 让它落在外壳底色之上、
 * 所有面板底色之下 —— 前提是外壳根节点建了 stacking context（AppShell 上的
 * `isolate`），否则它会钻到外壳底色下面去，等于没画。
 *
 * pointer-events 必须 none：它铺满整个窗口，一旦漏接点击，整屏按钮全废。
 *
 * 光晕不做主题开关：令牌里浅色一档的 alpha 已经压到 0.04~0.05，白底上几乎
 * 看不见，"浅色只保底对比度"这条承诺由令牌本身兑现，组件里不再写第二套判断。
 */
import PatternBackground from "./inspira/PatternBackground.vue";
</script>

<template>
  <div class="app-bg" aria-hidden="true">
    <PatternBackground :speed="90000" :cell="44" />
    <div class="app-bg-glow glow-brand" />
    <div class="app-bg-glow glow-alt" />
  </div>
</template>

<style scoped>
.app-bg {
  position: fixed;
  inset: 0;
  z-index: -1;
  pointer-events: none;
  overflow: hidden;
}

/* 两团光晕：大、糊、淡。blur 很贵但它是静态的，不进任何动画帧。 */
.app-bg-glow {
  position: absolute;
  width: 46vw;
  height: 46vw;
  border-radius: 50%;
  filter: blur(90px);
}

.glow-brand {
  top: -18vw;
  left: -10vw;
  background: var(--glow-brand);
}

.glow-alt {
  right: -14vw;
  bottom: -20vw;
  background: var(--glow-alt);
}
</style>
