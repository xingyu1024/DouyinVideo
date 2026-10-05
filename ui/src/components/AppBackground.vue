<script setup>
/**
 * 全局背景层：一条慢慢游的极光带 + 一张漂移的坐标网格 + 两团光晕 + 四周收暗。
 *
 * 为什么是 fixed 且 z-index 为负：四页共用一套骨架，背景若跟着路由重绘，
 * 每次切页都会闪一下，比一直在那儿更吵。负 z-index 让它落在外壳底色之上、
 * 所有面板底色之下 —— 前提是外壳根节点建了 stacking context（AppShell 上的
 * `isolate`），否则它会钻到外壳底色下面去，等于没画。
 *
 * pointer-events 必须 none：它铺满整个窗口，一旦漏接点击，整屏按钮全废。
 *
 * 四层各管一件事，叠起来才有纵深（单层单独看都很轻）：
 *   极光带  窗口顶部一道横向流光，定"这台机器是活的"的基调；
 *   网格    给留白处一个坐标系，让空的地方像"还没填"而不是"什么都没有"；
 *   光晕    左上品牌红、右下辅助青，把纯平底色撑出冷暖两面；
 *   收暗    四周压暗把视线推回中间，比给内容加边框含蓄。
 *
 * 光效不做主题开关：令牌里浅色一档的 alpha 已经压到 0.04~0.06，白底上几乎
 * 看不见，"浅色只保底对比度"这条承诺由令牌本身兑现，组件里不再写第二套判断。
 */
import AuroraBand from "./inspira/AuroraBand.vue";
import PatternBackground from "./inspira/PatternBackground.vue";
</script>

<template>
  <div class="app-bg" aria-hidden="true">
    <AuroraBand :speed="34" :opacity="0.85" />
    <PatternBackground :speed="90000" :cell="44" />
    <div class="app-bg-glow glow-brand" />
    <div class="app-bg-glow glow-alt" />
    <div class="app-bg-vignette" />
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

/* 两团光晕：大、糊、淡。blur 很贵但它是静态的，不进任何动画帧。
   位置刻意推到角外一半：整团都在窗口里时，左上那团红会盖住内容区的头一屏，
   读起来像"这块屏坏了"而不是"有光源"（第一版 46vw / -18vw 就是这样）。 */
.app-bg-glow {
  position: absolute;
  width: 40vw;
  height: 40vw;
  border-radius: 50%;
  filter: blur(90px);
}

.glow-brand {
  top: -24vw;
  left: -16vw;
  background: var(--glow-brand);
}

.glow-alt {
  right: -20vw;
  bottom: -26vw;
  background: var(--glow-alt);
}

/* 四周收暗：中间完全透明、边缘吃满 --vignette。
   用 120% x 90% 的椭圆而不是正圆 —— 窗口是横的，正圆会左右先黑、上下还亮。 */
.app-bg-vignette {
  position: absolute;
  inset: 0;
  background: radial-gradient(120% 90% at 50% 45%, transparent 42%, var(--vignette) 100%);
}
</style>
