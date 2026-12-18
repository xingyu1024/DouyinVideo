<script setup>
/**
 * 粒子背景。移植 Inspira UI（MIT）的 `particles-background`。
 *
 * 原件是一份 tsparticles 配置（`fpsLimit` + `interactivity.grab/push` + `links` +
 * `move.outModes: bounce` + `number.density`），落地要拖三个包（engine / slim / vue3）。
 * 本项目不用它：inspira 目录里 13 个组件全是**零依赖的本地改写**，为一个背景层拖进
 * 一个通用粒子引擎，换来的只是"能配更多参数"—— 而这里真正用到的参数一共四个。
 * 所以这份是画布上的直写：点阵 + 邻近连线 + 缓慢漂移碰壁反弹 + 指针吸附，
 * 原件的四个特征一个不少，代价是两百行。
 *
 * 与原件（以及本项目 Sparkles 那份）的六处不同：
 *   1. **颜色走令牌，而且在 JS 里现读**（canvas 不解析 `var()`）。这是本项目抄
 *      Inspira 的老规矩，见 Sparkles.vue。与它不同的是：背景层**常驻**，主题一换
 *      就得跟着换色，所以这里挂一枚 `data-theme` 的 MutationObserver ——
 *      `applyTokens` 换主题时会重写根元素上这个属性（theme/apply.js）。
 *   2. **密度按面积算，而且封顶**。原件把密度写死在配置里：2K 窗口上显稀、4K 上不封顶。
 *      这里是 `面积 / area` 取中再夹到 [min, max] —— 粒子数是性能预算，不是视觉效果
 *      （与走带条同级，见 docs/design-system.md §5）。
 *   3. **窗口不可见就停**。背景层是全屏常驻的，最小化到任务栏、切到别的应用之后
 *      还在烧帧是纯浪费。`visibilitychange` 一停一续。
 *   4. **减动效只画一帧**。原件照旧跑 rAF；这里 `reducedMotion` 为真时把当前这一帧
 *      画成静止的点阵（连线照画），不申请下一帧 —— 与 Sparkles "放完就停"同一个判断，
 *      只是它停在"燃尽"，这里停在"静止"。
 *   5. **指针吸附走 window 上的监听**，不是给自己加 `pointer-events`。这一层铺满整个
 *      窗口，一旦接点击，底下四页的按钮全废（BACKDROP_CONTRACT 钉着这一条）。
 *   6. 去掉 fpsLimit / 八种交互模式 / 预设变体这些原件的可配项，只留实际用到的 grab
 *      一种（push 那种"点一下冒四个粒子"在桌面应用里是噪音）。
 *
 * P13（用户报"全屏下滚动时 CPU 偏高"）又给这一层加了两条**跟着窗口面积走**的闸门。
 * 粒子数上面已经封顶了，可账单还随画布面积涨：4K + HiDPI 下画布是上千万设备像素，
 * 每帧清一次再重画一遍，24 寸和 27 寸的差别直接变成 CPU 的差别。所以：
 *   · **内部绘制分辨率封顶**（`MAX_PIXELS`）——超了按面积等比缩，交给 CSS 拉伸。
 *     点与线本来就是软的，"按真实 DPR 铺满"换不来任何看得见的东西。
 *   · **帧率降到 30fps**（`FRAME_GAP`）——漂移是 0.3px/帧（60fps 基准），用时间步长
 *     补偿之后肉眼无差，主线程的工作量却少一半。
 * 两条都不改观感，只把这一层的账单钉死。
 *
 * 用法：绝对铺满宿主（宿主 position: fixed/absolute），纯装饰、不吃指针。
 */
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { reducedMotion } from "../../theme/motion";

const props = defineProps({
  /** 每颗粒子摊到的面积（px²）—— 密度由窗口大小自己算。 */
  area: { type: Number, default: 11000 },
  /** 粒子数下限：小窗口里也得有东西在动，否则读成"背景挂了"。 */
  min: { type: Number, default: 30 },
  /** 粒子数上限：面积再大也不加（性能预算）。 */
  max: { type: Number, default: 96 },
  /** 漂移速度（px/帧，60fps 基准）。 */
  speed: { type: Number, default: 0.3 },
  /** 连线距离（px）。原件是 150。 */
  link: { type: Number, default: 132 },
  /** 指针吸附半径（px）。原件 grab 是 400，对背景层太重。 */
  grab: { type: Number, default: 170 },
  /** 取色令牌。名字改了没关系，值是运行时从根元素读的。 */
  color: { type: String, default: "var(--particle)" },
});

/** 连线的透明度相对粒子本身再压一半 —— 线是"点之间的关系"，不该比点还亮。 */
const LINK_ALPHA = 0.5;
/** 指针那几根线再轻一点。 */
const GRAB_ALPHA = 0.55;
const TAU = Math.PI * 2;
/** 连线按透明度分档批量描边：原来每根线一次 beginPath/stroke（一帧几百次调用），
 *  分 5 档后一帧最多 5 次 stroke；中点取档位代表值，肉眼分不出差别。 */
const LINK_LEVELS = 5;
const GRAB_LEVELS = 4;
/** 滚动时暂停多久（毫秒）。滚动本身在合成/主线程上已经很忙，背景层让路；
 *  停手后自动恢复，用户感觉不到它停过。 */
const SCROLL_PAUSE_MS = 180;

/** 画布设备像素的上限（约 2MP）。4K + HiDPI 的铺满式画布有上千万像素，
 *  每帧 `clearRect` + 重画的代价随面积线性涨，而这一层只有稀而软的点与线。
 *  超了就按面积等比缩、由 CSS 拉伸回来 —— 观感无差，账单封顶。 */
const MAX_PIXELS = 2_000_000;
/** 设备像素比的上限。3 倍屏上再乘一遍面积是纯浪费。 */
const MAX_DPR = 2;
/** 帧率闸门（秒）。原件的 fpsLimit 是 60；这里 30 —— 用时间步长补偿速度，
 *  看起来一模一样，主线程少跑一半。留一点余量，免得 60Hz 上抖成 20fps。 */
const FRAME_GAP = 1 / 31;

const rootRef = ref(null);
const canvasRef = ref(null);

let ctx = null;
let raf = null;
/** 上一帧的时间戳（ms）。`frame` 靠它把 30fps 的闸门与步长算出来。 */
let last = 0;
let ro = null;
let mo = null;
let themeWatch = null;
/** 现读到的颜色串。主题变了要重新读一次。 */
let ink = "";
/** @type {{x:number,y:number,vx:number,vy:number,r:number}[]} */
let dots = [];
const size = { w: 0, h: 0 };
const pointer = { x: 0, y: 0, on: false };
/** 滚动暂停到哪个时间点（performance.now 基准）与恢复定时器。 */
let pausedUntil = 0;
let pauseTimer = 0;

/** canvas 只认具体的颜色串，令牌里的 `var(--x)` 要现读成计算值。
 *  兜底写 `transparent` 而不是某个具体色值：令牌真读不到时该画的是"什么都没画"，
 *  而不是一个凭空的颜色（写死色值也会撞上"业务代码零色值字面量"那条守卫）。 */
function resolveInk() {
  const raw = props.color.trim();
  if (!raw.startsWith("var(")) return raw;
  const name = raw.slice(4, -1).trim();
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
    || "transparent";
}

function targetCount() {
  const byArea = Math.round((size.w * size.h) / props.area);
  return Math.max(props.min, Math.min(props.max, byArea));
}

/** 撒粒子。`keep` 时保留已经飞着的那些，只补差额或裁掉多余的（resize 走这条）。 */
function seed(keep) {
  const want = targetCount();
  if (!keep || !dots.length) dots = [];
  while (dots.length > want) dots.pop();
  while (dots.length < want) {
    const angle = Math.random() * TAU;
    const speed = props.speed * (0.45 + Math.random() * 0.9);
    dots.push({
      x: Math.random() * size.w,
      y: Math.random() * size.h,
      vx: Math.cos(angle) * speed,
      vy: Math.sin(angle) * speed,
      // 半径 0.6~1.8：比 1px 网格线明显，但远不到"星点"那种主张
      r: 0.6 + Math.random() * 1.2,
    });
  }
}

function resize() {
  const host = rootRef.value;
  const canvas = canvasRef.value;
  if (!host || !canvas) return;
  const rect = host.getBoundingClientRect();
  size.w = Math.max(1, rect.width);
  size.h = Math.max(1, rect.height);
  // 内部绘制分辨率 = 设备像素比，但**两道封顶**：dpr 封到 MAX_DPR，
  // 总面积再封到 MAX_PIXELS（超了按面积等比缩）。绘制坐标仍按 CSS px 走，
  // 所以下面的几何、`link`/`grab` 这些像素半径都不用改。
  const dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
  const area = size.w * size.h * dpr * dpr;
  const scale = area > MAX_PIXELS ? dpr * Math.sqrt(MAX_PIXELS / area) : dpr;
  canvas.width = Math.max(1, Math.round(size.w * scale));
  canvas.height = Math.max(1, Math.round(size.h * scale));
  canvas.style.width = `${size.w}px`;
  canvas.style.height = `${size.h}px`;
  // setTransform 而不是 scale：尺寸没变的那次调用里 scale 会叠上去（Sparkles 那条）
  if (ctx) ctx.setTransform(scale, 0, 0, scale, 0, 0);
  seed(true);
  if (raf === null) paint();
}

/** 推进一帧。`k` 是"折合多少个 60fps 帧"，用来把速度换算到真实经过的时间上。 */
function step(k) {
  for (const d of dots) {
    d.x += d.vx * k;
    d.y += d.vy * k;
    // 碰壁反弹（原件的 outModes: bounce）—— 比绕回边界更"物理"，也不会在边上撕出断点
    if (d.x < 0) { d.x = 0; d.vx = Math.abs(d.vx); }
    else if (d.x > size.w) { d.x = size.w; d.vx = -Math.abs(d.vx); }
    if (d.y < 0) { d.y = 0; d.vy = Math.abs(d.vy); }
    else if (d.y > size.h) { d.y = size.h; d.vy = -Math.abs(d.vy); }
  }
}

function paint() {
  if (!ctx || !canvasRef.value) return;
  const link2 = props.link * props.link;
  const grab2 = props.grab * props.grab;
  ctx.clearRect(0, 0, size.w, size.h);
  ctx.lineWidth = 1;
  ctx.strokeStyle = ink;
  ctx.fillStyle = ink;

  /* 同档透明度的线合进一条 Path2D，一次 stroke 画完：
     原来每根线都要 beginPath + moveTo + lineTo + stroke，几百根线就是几百次
     画布调用；现在一帧最多 LINK_LEVELS + GRAB_LEVELS 次描边。 */
  const linkPaths = new Array(LINK_LEVELS).fill(null);
  const grabPaths = pointer.on ? new Array(GRAB_LEVELS).fill(null) : null;
  for (let i = 0; i < dots.length; i += 1) {
    const a = dots[i];
    for (let j = i + 1; j < dots.length; j += 1) {
      const b = dots[j];
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const d2 = dx * dx + dy * dy;
      if (d2 > link2) continue;
      const t = 1 - Math.sqrt(d2) / props.link;
      const level = Math.min(LINK_LEVELS - 1, Math.floor(t * LINK_LEVELS));
      const path = linkPaths[level] || (linkPaths[level] = new Path2D());
      path.moveTo(a.x, a.y);
      path.lineTo(b.x, b.y);
    }
    if (pointer.on) {
      // 写成 if 而不是 `continue`：这里的 continue 落在**外层**那个 i 循环上，
      // 只是碰巧这一轮后面没有别的语句才看着像"跳过这根线"。将来谁在后面补一行，
      // 就会变成"离指针远的粒子整颗不画"。
      const dx = a.x - pointer.x;
      const dy = a.y - pointer.y;
      const d2 = dx * dx + dy * dy;
      if (d2 <= grab2) {
        const t = 1 - Math.sqrt(d2) / props.grab;
        const level = Math.min(GRAB_LEVELS - 1, Math.floor(t * GRAB_LEVELS));
        const path = grabPaths[level] || (grabPaths[level] = new Path2D());
        path.moveTo(a.x, a.y);
        path.lineTo(pointer.x, pointer.y);
      }
    }
  }

  for (let level = 0; level < LINK_LEVELS; level += 1) {
    const path = linkPaths[level];
    if (!path) continue;
    ctx.globalAlpha = ((level + 0.5) / LINK_LEVELS) * LINK_ALPHA;
    ctx.stroke(path);
  }
  if (grabPaths) {
    for (let level = 0; level < GRAB_LEVELS; level += 1) {
      const path = grabPaths[level];
      if (!path) continue;
      ctx.globalAlpha = ((level + 0.5) / GRAB_LEVELS) * GRAB_ALPHA;
      ctx.stroke(path);
    }
  }

  ctx.globalAlpha = 1;
  ctx.beginPath();
  for (const d of dots) {
    ctx.moveTo(d.x + d.r, d.y);
    ctx.arc(d.x, d.y, d.r, 0, TAU);
  }
  ctx.fill();
}

function frame(now) {
  raf = requestAnimationFrame(frame);
  if (!last) { last = now; return; }   // 第一帧只记时间，不画
  const elapsed = (now - last) / 1000;
  // 30fps 的闸门：屏幕是 60Hz 就隔一帧画一次。闸门在前，`paint` 才不会白跑。
  if (elapsed < FRAME_GAP) return;
  last = now;
  // 切回标签页 / 缩放窗口后 elapsed 会很大，夹一下，免得粒子"瞬移"出界再弹回来
  step(Math.min(3, elapsed * 60));
  paint();
}

function start() {
  if (raf !== null || reducedMotion.value || document.hidden) return;
  if (performance.now() < pausedUntil) return;
  if (!ctx) ctx = canvasRef.value?.getContext("2d") || null;
  if (!ctx) return;
  last = 0;
  raf = requestAnimationFrame(frame);
}

function stop() {
  if (raf === null) return;
  cancelAnimationFrame(raf);
  raf = null;
}

/** 滚动期间让路：停 rAF，停手 SCROLL_PAUSE_MS 后自动接上。 */
function pauseFor(ms = SCROLL_PAUSE_MS) {
  if (reducedMotion.value || document.hidden) return;
  const until = performance.now() + ms;
  if (until > pausedUntil) pausedUntil = until;
  if (raf !== null) stop();
  if (pauseTimer) clearTimeout(pauseTimer);
  pauseTimer = setTimeout(() => {
    pauseTimer = 0;
    const left = pausedUntil - performance.now();
    if (left > 0) {
      pauseFor(left);
      return;
    }
    start();
  }, Math.max(16, ms));
}

function onScroll() {
  pauseFor(SCROLL_PAUSE_MS);
}

/** 一帧都不跑的那些情形（减动效 / 窗口不可见）下，画面得是"当前状态的静帧"。 */
function syncStill() {
  stop();
  if (!ctx) ctx = canvasRef.value?.getContext("2d") || null;
  paint();
}

function onVisibility() {
  if (document.hidden) {
    stop();
  } else {
    pausedUntil = 0;
    start();
  }
}

function onPointerMove(event) {
  pointer.x = event.clientX;
  pointer.y = event.clientY;
  pointer.on = true;
}

function onPointerOut(event) {
  // 只在真的离开窗口时收线（relatedTarget 为空 = 出了文档）
  if (!event.relatedTarget) pointer.on = false;
}

watch(reducedMotion, (on) => {
  if (on) syncStill();
  else start();
});

onMounted(() => {
  const host = rootRef.value;
  const canvas = canvasRef.value;
  if (!host || !canvas) return;
  ctx = canvas.getContext("2d");
  ink = resolveInk();
  ro = new ResizeObserver(resize);
  ro.observe(host);
  // 换主题时重读一次颜色：背景层常驻，不能等下次挂载
  mo = new MutationObserver(() => {
    ink = resolveInk();
    if (raf === null) paint();
  });
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  window.addEventListener("pointermove", onPointerMove, { passive: true });
  document.addEventListener("pointerout", onPointerOut);
  document.addEventListener("visibilitychange", onVisibility);
  // capture 才能收到任意滚动容器的 scroll（scroll 不冒泡）；passive 不拖滚动。
  window.addEventListener("scroll", onScroll, { capture: true, passive: true });
  themeWatch = mo;
  resize();
  if (reducedMotion.value) syncStill();
  else start();
});

onBeforeUnmount(() => {
  stop();
  if (pauseTimer) {
    clearTimeout(pauseTimer);
    pauseTimer = 0;
  }
  ro?.disconnect();
  ro = null;
  themeWatch?.disconnect();
  themeWatch = null;
  mo = null;
  window.removeEventListener("pointermove", onPointerMove);
  document.removeEventListener("pointerout", onPointerOut);
  document.removeEventListener("visibilitychange", onVisibility);
  window.removeEventListener("scroll", onScroll, { capture: true });
  dots = [];
});
</script>

<template>
  <div ref="rootRef" class="particles-bg" aria-hidden="true">
    <canvas ref="canvasRef" class="particles-canvas" />
  </div>
</template>

<style scoped>
.particles-bg {
  position: absolute;
  inset: 0;
  overflow: hidden;
  pointer-events: none;
}
.particles-canvas {
  position: absolute;
  inset: 0;
}
</style>
