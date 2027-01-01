<script setup>
/**
 * 内嵌浏览器停靠面板。
 *
 * **它不常驻**（用户明确要求）：只在两种情况下展开 ——
 *   ① 内核进入「等待登录 / 等待验证」，需要人工介入；
 *   ② 用户在主页清单里点了主播链接。
 * 用完可以收起，收起后原生视图被挪到窗口左上角 1×1 像素处（仍在渲染，见
 * utils/browser-view.js 里的解释）。
 *
 * 这里只做三件事：量矩形、上报矩形、把地址栏的导航请求转给内核。
 * 真正的页面在 Electron 的原生层里，Vue 碰不到它。
 *
 * 任务详情与实时日志永远挂在下方（TaskDetailPanels）——
 * 用户要求"打开浏览器就能看到"，不再要求任务正在跑；没跑时那两块显示空态。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { NButton, NInput, NTooltip } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import TaskDetailPanels from "./TaskDetailPanels.vue";
import { browser, closeBrowser, openInBrowser, overlayOpen } from "../api";
import { parkBrowserView, syncBrowserBounds } from "../utils/browser-view";

const holder = ref(null);
const target = ref("https://www.douyin.com/user/self");
const inDesktop = Boolean(window.desktopAPI);
/** 放大到占满窗口宽度：浏览器视图跟着变宽，下方任务详情与实时日志仍在。 */
const maximized = ref(false);
/** 全屏浏览：浏览器视图占满整个抽屉（隐藏地址栏与下方详情/日志），保留顶部按钮可退出。 */
const fullscreen = ref(false);
let observer = null;

const REASONS = {
  login: { text: "登录状态已失效，请在这里扫码登录", tone: "warn" },
  captcha: { text: "需要完成一次人机验证", tone: "warn" },
  link: { text: "正在内嵌浏览器里打开主播主页", tone: "" },
  manual: { text: "登录与人机验证都在这个区域完成", tone: "" },
};

const notice = computed(() => REASONS[browser.reason] || REASONS.manual);

function sync() {
  // 模态打开期间原生层会盖住对话框，先把它挪走，关掉后再量一次
  if (overlayOpen.value) return parkBrowserView();
  return syncBrowserBounds(holder.value);
}

async function go(url) {
  const value = String(url ?? target.value).trim();
  if (!value) return;
  target.value = value;
  await openInBrowser(value);
}

function align() {
  sync();
}

watch(
  () => browser.open,
  async (open) => {
    await nextTick();
    if (open) setTimeout(sync, 30);
    else {
      maximized.value = false;
      fullscreen.value = false;
      parkBrowserView();
    }
  }
);

async function toggleMaximized() {
  // 全屏时点放大 = 退出全屏并转到「放大」态：抽屉保持占满窗口宽度，
  // 同时把下方任务详情与实时日志调出来（全屏把它们收起了）。
  if (fullscreen.value) {
    fullscreen.value = false;
    maximized.value = true;
  } else {
    maximized.value = !maximized.value;
  }
  await nextTick();
  sync();
}

async function toggleFullscreen() {
  fullscreen.value = !fullscreen.value;
  await nextTick();
  sync();
}

watch(overlayOpen, async (open) => {
  await nextTick();
  if (open) parkBrowserView();
  else setTimeout(sync, 60);
});

// holder 在 v-if 里，会随 browser.open 反复挂载/卸载，观察对象得跟着换。
// 只靠 window.resize 不够：任务条出现或消失（--dock-top 变）、下方详情区展开
// 收起，都会让占位区移动或变高而窗口尺寸没变 —— 不盯着它，原生视图就会停在
// 旧位置，和 Vue 画的框错开。
watch(holder, (el, prev) => {
  if (prev) observer?.unobserve(prev);
  if (el) observer?.observe(el);
});

/** Esc 收起停靠面板；模态/抽屉开着时（overlayOpen）让它们先处理 Esc。 */
function onKeydown(event) {
  if (event.key !== "Escape" || !browser.open || overlayOpen.value) return;
  event.preventDefault();
  if (fullscreen.value) {
    fullscreen.value = false;
    nextTick(sync);
    return;
  }
  closeBrowser();
}

onMounted(() => {
  observer = new ResizeObserver(sync);
  if (holder.value) observer.observe(holder.value);
  window.addEventListener("resize", sync);
  window.addEventListener("scroll", sync, true);
  window.addEventListener("keydown", onKeydown);
  if (browser.open) nextTick(sync);
  else parkBrowserView();
});

onBeforeUnmount(() => {
  observer?.disconnect();
  window.removeEventListener("resize", sync);
  window.removeEventListener("scroll", sync, true);
  window.removeEventListener("keydown", onKeydown);
  parkBrowserView();
});
</script>

<template>
  <div v-if="browser.open" class="dock-wrap" data-test="browser-dock">
    <!-- 遮罩：点遮罩收起浏览器；任务详情抽屉的遮罩会盖住它，天然不重叠 -->
    <div class="dock-mask" @click="closeBrowser" />
    <aside class="dock" :class="{ maximized, fullscreen }">
      <div class="dock-head" :class="notice.tone ? `tone-${notice.tone}` : ''">
        <AppIcon :name="notice.tone === 'warn' ? 'warning' : 'globe'" :size="14" />
        <span class="clip t-aux">{{ notice.text }}</span>
        <span class="flex-1" />
        <n-tooltip trigger="hover">
          <template #trigger>
            <n-button
              quaternary size="tiny" data-test="browser-dock-max"
              :aria-pressed="maximized" @click="toggleMaximized"
            >
              <template #icon>
                <AppIcon :name="maximized ? 'contract' : 'expand'" :size="13" />
              </template>
              {{ maximized ? "还原" : "放大" }}
            </n-button>
          </template>
          {{ fullscreen ? "退出全屏并显示任务详情与实时日志"
            : (maximized ? "还原抽屉宽度" : "放大到占满窗口") }}
        </n-tooltip>
        <n-tooltip trigger="hover">
          <template #trigger>
            <n-button
              quaternary size="tiny" data-test="browser-dock-full"
              :aria-pressed="fullscreen" @click="toggleFullscreen"
            >
              <template #icon>
                <AppIcon :name="fullscreen ? 'exitFullscreen' : 'fullscreen'" :size="13" />
              </template>
              {{ fullscreen ? "退出全屏" : "全屏" }}
            </n-button>
          </template>
          {{ fullscreen ? "退出全屏，恢复任务详情与实时日志" : "全屏浏览，占满整个窗口并保留地址栏" }}
        </n-tooltip>
        <n-tooltip trigger="hover">
          <template #trigger>
            <n-button quaternary size="tiny" @click="closeBrowser">
              <template #icon><AppIcon name="close" :size="13" /></template>
              收起
            </n-button>
          </template>
          收起后浏览器仍在后台渲染，采集不受影响
        </n-tooltip>
      </div>

      <div class="dock-bar">
        <n-input
          v-model:value="target" size="small" placeholder="https://www.douyin.com/user/…"
          :spellcheck="false" @keyup.enter="go()"
        />
        <n-button size="small" @click="go()">打开</n-button>
        <n-tooltip trigger="hover">
          <template #trigger>
            <n-button quaternary size="small" circle @click="align">
              <template #icon><AppIcon name="refresh" :size="14" /></template>
            </n-button>
          </template>
          重新对齐显示区域
        </n-tooltip>
      </div>

      <div ref="holder" class="dock-view mat-well">
        <div v-if="!inDesktop" class="placeholder">
          <AppIcon name="globe" :size="22" />
          <span>在 Electron 客户端里，这里会显示真正的浏览器</span>
        </div>
      </div>

      <!-- 任务详情与实时日志：打开浏览器就带出，占下方约 40% -->
      <div class="dock-detail">
        <div class="dock-detail-head">
          <AppIcon name="terminal" :size="14" />
          <span class="clip">任务详情与实时日志</span>
        </div>
        <TaskDetailPanels fill />
      </div>
    </aside>
  </div>
</template>

<style scoped>
/* 固定浮层容器：不占主内容布局空间，避免缩放时挤压表格。
   顶边让开标题栏、底边让开走带条（--dock-top / --dock-bottom 由 AppShell 注入），
   遮罩才只压住内容区 —— 盖住外壳就会把"停止"和窗口按钮一起点不动。 */
.dock-wrap {
  position: fixed;
  left: 0;
  right: 0;
  bottom: var(--dock-bottom, 0px);
  top: var(--dock-top, var(--titlebar-h));
  z-index: 100;
  pointer-events: none;
}
.dock-mask {
  position: absolute;
  inset: 0;
  background: var(--scrim);
  pointer-events: auto;
}
 .dock {
  position: absolute;
  right: 0;
  top: 0;
  bottom: 0;
  width: 46%;
  min-width: 380px;
  max-width: 760px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
  padding: var(--sp-md);
  background: var(--bg-surface);
  border-left: 1px solid var(--line);
  min-height: 0;
  pointer-events: auto;
  box-shadow: var(--sh-side);
}
.dock.maximized,
.dock.fullscreen {
  width: 100%;
  min-width: 0;
  max-width: none;
  border-left: 0;
  box-shadow: none;
}
/* 全屏浏览：抽屉铺满整个应用宽度，地址栏与顶部操作栏保留；只收起下方的
   任务详情与实时日志，让浏览器视图占满剩余高度（退出全屏即恢复）。 */
.dock.fullscreen {
  padding: 0;
  gap: 0;
}
.dock.fullscreen .dock-head {
  flex: none;
  padding: var(--sp-xs) var(--sp-sm);
}
.dock.fullscreen .dock-bar {
  flex: none;
  padding: var(--sp-sm) var(--sp-sm) 0;
}
.dock.fullscreen .dock-detail {
  display: none;
}
.dock.fullscreen .dock-view {
  flex: 1 1 0;
  min-height: 0;
  border-radius: 0;
}
/* 窄窗：dock 恒在右侧，只逐级压缩宽度。
   不改成底部面板 —— 它和内容区抢的是同一段纵向空间，一旦落到底部，
   表格就只剩一条缝（这正是之前"表格被挤到下面"的帮凶）。 */
@media (max-width: 1080px) {
  .dock {
    width: 50%;
    min-width: 320px;
  }
}
@media (max-width: 900px) {
  .dock {
    width: 58%;
    min-width: 260px;
    max-width: none;
  }
}
.dock-head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: var(--sp-xs) var(--sp-sm);
  border-radius: var(--r-sm);
  color: var(--text-2);
}
/* 「需要你动手」的提示得有分量：只把字染成黄色，跟上面那行说明看不出区别。
   两种状态用同一档内距，避免出现时整块抖一下。 */
.dock-head.tone-warn {
  color: var(--warn);
  background: var(--warn-soft);
}
.dock-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
}
/* 浏览器与下方详情区按 3:2 分（约 60% / 40%）。详情区不在时它独自撑满。
   原生视图贴的是这块的矩形，所以它的材质就是"屏幕"的材质：用全局 .mat-well
   收成一格，比 `--bg-base` 更深一档 —— 网页多为浅底，暗一格才像嵌在机身里。 */
.dock-view {
  position: relative;
  flex: 3 1 0;
  min-height: 120px;
  overflow: hidden;
}
.dock-detail {
  flex: 2 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-xs);
  padding-top: var(--sp-sm);
  border-top: 1px solid var(--line);
}
.dock-detail-head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
  color: var(--text-2);
  font-size: var(--fs-aux);
}
.placeholder {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-sm);
  color: var(--text-3);
  font-size: var(--fs-aux);
}
</style>
