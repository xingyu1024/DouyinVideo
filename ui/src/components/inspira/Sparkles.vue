<script setup>
/**
 * 星尘。改自 Inspira UI（MIT）的 `sparkles`：canvas 上撒一把粒子，边漂边呼吸。
 * 本项目只用它一件事——空态那一下的"这里还是空的"。
 *
 * 与原件的六处不同：
 *   1. **放完就停**。原件挂载即 `resume()` 并让粒子绕回边界，是无限循环；
 *      动效预算（`docs/design-system.md` §5）要求静止时零常驻动画。这里给每颗
 *      粒子一条寿命，全部燃尽就自己停 rAF，`active` 再翻真可以重新撒一把。
 *   2. **颜色走令牌，而且在 JS 里现读**。canvas 不解析 `var()`，所以起飞前
 *      从根元素把计算值取出来。默认取中性的 `var(--line-strong)` 而不是品牌红：
 *      红留给主操作与选中，青留给"正在运行"，一把装饰用的星尘不配有语义色。
 *   3. **透明度改用 `globalAlpha`**。原件把 alpha 拼成 8 位十六进制接到颜色后面
 *      （`${color}${hex}`），这只对 `#rrggbb` 成立；令牌里大量是 `rgba(...)`，
 *      拼上去会得到一个非法颜色，canvas 静默保留上一次样式。
 *   4. **resize 不再叠变换**。原件每次 resize 都 `ctx.scale(dpr, dpr)`，而
 *      canvas 尺寸一变 transform 虽然会重置，但 `resizeCanvas` 在尺寸未变的
 *      那次调用里会把缩放叠上去。这里统一 `setTransform(dpr,0,0,dpr,0,0)`。
 *   5. 不带底色。原件整块铺 `background`，这里当装饰层，底交回宿主。
 *   6. 去掉 TS 与 `@vueuse/core` 的 `useRafFn`，改成自己的 rAF 句柄；组件本来
 *      就要自停，用不到 pause/resume 那层封装。
 *
 * 用法：绝对铺满宿主（宿主 `position: relative`），纯装饰、不吃指针。
 */
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { reducedMotion } from "../../theme/motion";

const props = defineProps({
  /** 翻真撒一把；播完自动归零，再翻一次可以再撒。 */
  active: { type: Boolean, default: true },
  particleColor: { type: String, default: "var(--line-strong)" },
  particleDensity: { type: Number, default: 42 },
  minSize: { type: Number, default: 0.8 },
  maxSize: { type: Number, default: 2.4 },
  speed: { type: Number, default: 3.2 },
  /** 一颗粒子的寿命（ms）。 */
  lifetime: { type: Number, default: 1600 },
});

const rootRef = ref(null);
const canvasRef = ref(null);

/* 减动效不撒这把星（theme/motion.js：系统 prefers-reduced-motion 或设置里的
   「减动效」任一为真）。原来是本地 computed 包一层 matchMedia —— 计算属性没有
   响应式依赖，第一次求值就永久定住了，当场切设置也不会跟着停。 */

let ctx = null;
let raf = null;
let observer = null;
let bornAt = 0;
/** @type {{x:number,y:number,size:number,vx:number,vy:number,phase:number,life:number}[]} */
let particles = [];

/** canvas 只认具体的颜色串，令牌里的 `var(--x)` 要现读成计算值。 */
function resolveColor() {
  const raw = props.particleColor.trim();
  if (!raw.startsWith("var(")) return raw;
  const name = raw.slice(4, -1).trim();
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "currentColor";
}

function resizeCanvas() {
  const canvas = canvasRef.value;
  const host = rootRef.value;
  if (!canvas || !host) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = host.getBoundingClientRect();
  canvas.width = Math.max(1, Math.round(rect.width * dpr));
  canvas.height = Math.max(1, Math.round(rect.height * dpr));
  canvas.style.width = `${rect.width}px`;
  canvas.style.height = `${rect.height}px`;
  if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function spawn() {
  const list = [];
  for (let i = 0; i < props.particleDensity; i += 1) {
    const variance = Math.random() * 0.3 + 0.7;
    const base = 0.05;
    list.push({
      x: Math.random() * 100,
      y: Math.random() * 100,
      size: Math.random() * (props.maxSize - props.minSize) + props.minSize,
      vx: (Math.random() - 0.5) * base * variance * props.speed,
      vy: ((Math.random() - 0.5) * base - base * 0.35) * variance * props.speed,
      phase: Math.random() * Math.PI * 2,
      life: Math.random() * 0.35 + 0.65,
    });
  }
  particles = list;
  bornAt = performance.now();
}

function frame(now) {
  const canvas = canvasRef.value;
  if (!ctx || !canvas) return;
  const age = (now - bornAt) / props.lifetime;
  if (age >= 1) {
    raf = null;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    return;
  }

  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  ctx.clearRect(0, 0, w, h);

  for (const p of particles) {
    p.x += p.vx;
    p.y += p.vy;
    p.phase += 0.02;
    if (p.x < -2) p.x = 102;
    if (p.x > 102) p.x = -2;
    if (p.y < -2) p.y = 102;
    if (p.y > 102) p.y = -2;

    // 起 15% 淡入，其余按寿命淡出；两头都不许硬切
    const fade = Math.min(1, age / 0.15) * Math.max(0, 1 - (age - 0.15) / 0.85);
    const twinkle = 0.35 + (Math.sin(p.phase) * 0.3 + 0.3);
    const alpha = Math.min(1, fade * twinkle * p.life);
    if (alpha <= 0.01) continue;

    ctx.globalAlpha = alpha;
    ctx.beginPath();
    ctx.arc((p.x * w) / 100, (p.y * h) / 100, p.size, 0, Math.PI * 2);
    ctx.fill();
  }

  ctx.globalAlpha = 1;
  raf = requestAnimationFrame(frame);
}

function burst() {
  if (reducedMotion.value) return;
  const host = rootRef.value;
  const canvas = canvasRef.value;
  if (!host || !canvas) return;
  if (!ctx) ctx = canvas.getContext("2d");
  resizeCanvas();
  ctx.fillStyle = resolveColor();
  spawn();
  if (raf === null) raf = requestAnimationFrame(frame);
}

watch(
  () => props.active,
  (on) => {
    if (on) burst();
  }
);

// 切到「减动效」时这一把还在空中 —— 停表并把已画的那帧擦掉，别留一片残星。
watch(reducedMotion, (on) => {
  if (!on) return;
  if (raf !== null) cancelAnimationFrame(raf);
  raf = null;
  const canvas = canvasRef.value;
  if (ctx && canvas) ctx.clearRect(0, 0, canvas.width, canvas.height);
});

onMounted(() => {
  const host = rootRef.value;
  if (!host) return;
  observer = new ResizeObserver(resizeCanvas);
  observer.observe(host);
  // 挂载即撒一把：空态组件本来就是"没有内容才出现"，出现这一下就是它全部的戏。
  if (props.active) burst();
});

onBeforeUnmount(() => {
  if (raf !== null) cancelAnimationFrame(raf);
  raf = null;
  observer?.disconnect();
  observer = null;
});

defineExpose({ burst });
</script>

<template>
  <div ref="rootRef" class="sparkles" aria-hidden="true">
    <canvas ref="canvasRef" class="sparkles-canvas" />
  </div>
</template>

<style scoped>
.sparkles {
  position: absolute;
  inset: 0;
  overflow: hidden;
  border-radius: inherit;
  pointer-events: none;
}
.sparkles-canvas {
  position: absolute;
  inset: 0;
}
</style>
