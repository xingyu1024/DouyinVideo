<script setup>
/**
 * 全局背景层：一张静态网格 + 四周收暗。
 *
 * 只有两层，而且是 deliberate 的减法。上一版这里有四层——极光带、网格、
 * 两团光晕、收暗——叠出来的效果是"整个窗口在发光"，而发光是营销页的手法：
 * 它不表任何状态，跑与不跑一个样，四页看着都一样吵。这一版把光全部收回
 * 组件里（走带条、状态灯、进度脊），背景只留两件事：
 *
 *   网格   给留白处一个坐标系，让空的地方像"还没填"而不是"什么都没有"；
 *   收暗   四周压暗把视线推回内容，比给每块面板加边框含蓄。
 *
 * 网格**不再漂移**。常驻动画的预算是"运行前 0 个"（见 docs/UI重构方案.md §6.3），
 * 一张 90 秒才走一格的网格谁也看不见，但它每帧都在合成——窗口里还开着
 * 数据表和内置浏览器，那笔代价不该花在一个没人察觉的位移上。
 *
 * 为什么是 fixed 且 z-index 为负：四页共用一套骨架，背景若跟着路由重绘，
 * 每次切页都会闪一下，比一直在那儿更吵。负 z-index 让它落在外壳底色之上、
 * 所有面板底色之下 —— 前提是外壳根节点建了 stacking context（AppShell 上的
 * `isolate`），否则它会钻到外壳底色下面去，等于没画。
 *
 * pointer-events 必须 none：它铺满整个窗口，一旦漏接点击，整屏按钮全废。
 */
import PatternBackground from "./inspira/PatternBackground.vue";
</script>

<template>
  <div class="app-bg" aria-hidden="true">
    <PatternBackground :cell="44" />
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

/* 四周收暗：中间完全透明、边缘吃满 --vignette。
   用 120% x 90% 的椭圆而不是正圆 —— 窗口是横的，正圆会左右先黑、上下还亮。 */
.app-bg-vignette {
  position: absolute;
  inset: 0;
  background: radial-gradient(120% 90% at 50% 45%, transparent 42%, var(--vignette) 100%);
}
</style>
