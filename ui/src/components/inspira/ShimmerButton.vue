<script setup>
/**
 * 主操作按钮。改自 Inspira UI（MIT）的 `shimmer-button`：一层 conic 渐变沿
 * 按钮横向扫过，被内嵌的实心底盖住后只剩边缘那一圈"跑光的边"。
 *
 * 与原件的六处不同：
 *   1. **颜色全部走令牌**。原件默认黑底 `rgba(0,0,0,1)` + 白光 `#ffffff` +
 *      `border-white/10` + `dark:text-black`，在这里既过不了色值字面量守卫，
 *      也不是本项目的按钮（主按钮是品牌红底 + 白字）。默认改成
 *      `var(--brand)` / `var(--sheen)` / `var(--on-brand)` / `var(--edge-top)`。
 *   2. **常驻动画降到悬停才动**。动效预算（`docs/design-system.md` §5）要求
 *      静止时零常驻动画，原件那圈光是一进页面就一直在跑的。这里光层默认
 *      `opacity:0`、动画 `paused`，`:hover` / `:focus-visible` 才起来；
 *      保留 paused 而不是删动画，指针一进就能接着这一轮走完。
 *   3. `border-radius` 从胶囊 100px 收到令牌的 `var(--r-lg)`——控制台上的按钮
 *      是控件不是药丸。
 *   4. Tailwind 那一串任意属性换成作用域 CSS（容器查询用 `container-type` 声明，
 *      `cqh/cqw` 单位照常可用）。
 *   5. 补 `disabled` / `loading`：原件不表不可点，而首页那颗「开始采集」大部分
 *      时间就是不可点的，没有禁用态等于让用户去撞一堵墙。
 *   6. 按下去只移内容不移外壳（原件 `active:translate-y-px` 会带着边框一起抖）。
 *
 * 用法：内容放默认插槽，`data-test` 之类的属性直接落到 `<button>` 上。
 */
import { computed } from "vue";

const props = defineProps({
  /** 扫光颜色。 */
  shimmerColor: { type: String, default: "var(--sheen)" },
  /** 按钮底色（也是盖住扫光的那层，只留边上一圈）。 */
  background: { type: String, default: "var(--brand)" },
  /** 文字与转环颜色。 */
  textColor: { type: String, default: "var(--on-brand)" },
  borderColor: { type: String, default: "var(--edge-top)" },
  /** 扫光露出的边宽（相对字号）。 */
  shimmerSize: { type: String, default: "0.06em" },
  /** 扫一趟的时长。 */
  shimmerDuration: { type: String, default: "2.4s" },
  borderRadius: { type: String, default: "var(--r-lg)" },
  type: { type: String, default: "button" },
  disabled: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
});

const cssVars = computed(() => ({
  "--sb-spread": "90deg",
  "--sb-shimmer": props.shimmerColor,
  "--sb-bg": props.background,
  "--sb-fg": props.textColor,
  "--sb-border": props.borderColor,
  "--sb-radius": props.borderRadius,
  "--sb-cut": props.shimmerSize,
  "--sb-speed": props.shimmerDuration,
}));

const inert = computed(() => props.disabled || props.loading);
</script>

<template>
  <button class="shimmer-btn" :class="{ 'is-inert': inert }" :style="cssVars" :type="type" :disabled="inert">
    <div class="shimmer-clip" aria-hidden="true">
      <div class="shimmer-slide">
        <div class="shimmer-spin" />
      </div>
    </div>
    <span class="shimmer-content">
      <slot />
    </span>
    <span v-if="loading" class="shimmer-ring" aria-hidden="true" />
  </button>
</template>

<style scoped>
.shimmer-btn {
  position: relative;
  z-index: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  cursor: pointer;
  border: 1px solid var(--sb-border);
  border-radius: var(--sb-radius);
  padding: 0 var(--sp-lg);
  height: var(--ctl-h);
  color: var(--sb-fg);
  background: transparent;
  white-space: nowrap;
  font-weight: var(--fw-medium);
  transition: filter var(--mo-fast) var(--ease), box-shadow var(--mo-normal) var(--ease);
}

/* 光层：绝对铺满，容器查询让它按按钮短边生成一个正方形再横扫 */
.shimmer-clip {
  position: absolute;
  inset: 0;
  z-index: -30;
  overflow: visible;
  filter: blur(2px);
  container-type: size;
  /* 预算：静止时不亮、动画停住，指针或键盘焦点进来才起来 */
  opacity: 0;
  transition: opacity var(--mo-normal) var(--ease);
}
.shimmer-slide {
  position: absolute;
  inset: 0;
  height: 100cqh;
  aspect-ratio: 1;
  border-radius: 0;
  animation: shimmer-slide var(--sb-speed) ease-in-out infinite alternate;
  animation-play-state: paused;
}
.shimmer-spin {
  position: absolute;
  inset: -100%;
  width: auto;
  transform: translate(0, 0) rotate(0deg);
  background: conic-gradient(
    from calc(270deg - (var(--sb-spread) * 0.5)),
    transparent 0,
    var(--sb-shimmer) var(--sb-spread),
    transparent var(--sb-spread)
  );
  animation: shimmer-spin calc(var(--sb-speed) * 2) infinite linear;
  animation-play-state: paused;
}

.shimmer-content {
  position: relative;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 0.5em;
  transition: transform var(--mo-fast) var(--ease);
}

/* 盖在光层上面的实心底：内缩 --sb-cut，于是只在边上一圈露出光 */
.shimmer-btn::before {
  content: "";
  position: absolute;
  inset: var(--sb-cut);
  z-index: -20;
  border-radius: var(--sb-radius);
  background: var(--sb-bg);
}

/* 键帽：顶上一道内高光、底下一道内暗部。
   暗部不能直接用 --well-depth（那是井口 55% 的黑，压在红底上会读成一块脏），
   也不能写死 rgba —— 见 test_ui_style.py【1】，所以拿 color-mix 把它调淡。 */
.shimmer-btn::after {
  content: "";
  position: absolute;
  inset: 0;
  z-index: 1;
  pointer-events: none;
  border-radius: inherit;
  box-shadow:
    inset 0 1px 0 var(--sb-border),
    inset 0 -6px 10px color-mix(in srgb, var(--well-depth) 34%, transparent);
}

.shimmer-btn:hover:not(.is-inert) .shimmer-clip,
.shimmer-btn:focus-visible .shimmer-clip {
  opacity: 1;
}
.shimmer-btn:hover:not(.is-inert) .shimmer-slide,
.shimmer-btn:focus-visible .shimmer-slide,
.shimmer-btn:hover:not(.is-inert) .shimmer-spin,
.shimmer-btn:focus-visible .shimmer-spin {
  animation-play-state: running;
}

.shimmer-btn:hover:not(.is-inert) {
  filter: brightness(1.06);
}
.shimmer-btn:active:not(.is-inert) .shimmer-content {
  transform: translateY(1px);
}
.shimmer-btn:focus-visible {
  outline: none;
  box-shadow: 0 0 0 3px var(--brand-soft);
}

.is-inert {
  cursor: not-allowed;
  opacity: 0.45;
  filter: saturate(0.5);
}

.shimmer-ring {
  position: relative;
  z-index: 2;
  width: 12px;
  height: 12px;
  border: 2px solid currentColor;
  border-top-color: transparent;
  border-radius: 50%;
  animation: sb-spin 720ms linear infinite;
}

@keyframes shimmer-slide {
  to {
    transform: translate(calc(100cqw - 100%), 0);
  }
}
@keyframes shimmer-spin {
  0% {
    transform: translateZ(0) rotate(0deg);
  }
  15%,
  35% {
    transform: translateZ(0) rotate(90deg);
  }
  65%,
  85% {
    transform: translateZ(0) rotate(270deg);
  }
  100% {
    transform: translateZ(0) rotate(360deg);
  }
}
@keyframes sb-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .shimmer-clip,
  .shimmer-ring {
    display: none;
  }
}
</style>
