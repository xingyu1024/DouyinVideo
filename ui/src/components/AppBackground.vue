<script setup>
/**
 * 全局背景层：一片粒子场 + 四周收暗。
 *
 * 只有两层，而且是 deliberate 的减法。上一版这里有四层——极光带、网格、
 * 两团光晕、收暗——叠出来的效果是"整个窗口在发光"，而发光是营销页的手法：
 * 它不表任何状态，跑与不跑一个样，四页看着都一样吵。这一版把光全部收回
 * 组件里（走带条、状态灯、进度脊），背景只留两件事：
 *
 *   粒子   给留白处一点"这台机器还活着"的动静，也让空的地方不像"什么都没有"；
 *   收暗   四周压暗把视线推回内容，比给每块面板加边框含蓄。
 *
 * P12：第一层从**静态网格**换成**粒子场**（用户口径：「背景不要有静态的方格了，
 * 改成用 inspira-ui 的动态背景 Particles Background」）。这是把"背景层要不要有
 * 生命"这个问题翻了个答案 —— 之前立这条规矩的理由是"它不表这台机器的状态"，
 * 而不是"它不好看"；现在要的是**氛围**本身，那就得让这一层动起来。代价记在
 * `docs/design-system.md` §5：这一层是**唯一**允许常驻跑帧的装饰，所以它必须
 * 自己停得住（减动效只画一帧、窗口不可见就停、密度按面积封顶），
 * 守卫也照这三条钉在源码上。
 *
 * 为什么是 fixed 且 z-index 为负：四页共用一套骨架，背景若跟着路由重绘，
 * 每次切页都会闪一下，比一直在那儿更吵。负 z-index 让它落在外壳底色之上、
 * 所有面板底色之下 —— 前提是外壳根节点建了 stacking context（AppShell 上的
 * `isolate`），否则它会钻到外壳底色下面去，等于没画。
 *
 * pointer-events 必须 none：它铺满整个窗口，一旦漏接点击，整屏按钮全废。
 * （粒子对指针的反应走 window 上的监听，不是靠这一层接事件。）
 */
import ParticlesBackground from "./inspira/ParticlesBackground.vue";
</script>

<template>
  <div class="app-bg" aria-hidden="true">
    <div class="app-bg-tint" />
    <ParticlesBackground />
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

/* 三团极淡的冷暖色雾：只给画面一点纵深，不抢内容。 */
.app-bg-tint {
  position: absolute;
  inset: 0;
  background:
    radial-gradient(56% 46% at 88% 10%, var(--tint-a), transparent 70%),
    radial-gradient(46% 42% at 8% 88%, var(--tint-b), transparent 72%),
    radial-gradient(40% 36% at 56% 102%, var(--tint-c), transparent 74%);
}

/* 四周收暗：中间完全透明、边缘吃满 --vignette。
   用 120% x 90% 的椭圆而不是正圆 —— 窗口是横的，正圆会左右先黑、上下还亮。 */
.app-bg-vignette {
  position: absolute;
  inset: 0;
  background: radial-gradient(120% 90% at 50% 45%, transparent 42%, var(--vignette) 100%);
}
</style>
