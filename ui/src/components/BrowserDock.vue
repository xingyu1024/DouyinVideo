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
 * 任务运行中时，下方再挂一条任务详情与实时日志（TaskDetailPanels）——
 * 等待登录/验证本来就是任务跑起来才会发生的事，两件事一起看才有意义。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { NButton, NInput, NTooltip } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import TaskDetailPanels from "./TaskDetailPanels.vue";
import { browser, closeBrowser, openInBrowser, overlayOpen, task } from "../api";
import { parkBrowserView, syncBrowserBounds } from "../utils/browser-view";

const holder = ref(null);
const target = ref("https://www.douyin.com/user/self");
const inDesktop = Boolean(window.desktopAPI);
let observer = null;

const REASONS = {
  login: { text: "登录状态已失效，请在这里扫码登录", tone: "warn" },
  captcha: { text: "需要完成一次人机验证", tone: "warn" },
  link: { text: "正在内嵌浏览器里打开主播主页", tone: "" },
  manual: { text: "登录与人机验证都在这个区域完成", tone: "" },
};

const notice = computed(() => REASONS[browser.reason] || REASONS.manual);

// 任务详情与实时日志跟着浏览器一起带出，但只在任务真的在跑的时候。
// 点主播链接进来看看（reason === "link"）时底下压一大块日志纯属干扰。
const showDetail = computed(() => task.running);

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
    else parkBrowserView();
  }
);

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

onMounted(() => {
  observer = new ResizeObserver(sync);
  if (holder.value) observer.observe(holder.value);
  window.addEventListener("resize", sync);
  window.addEventListener("scroll", sync, true);
  if (browser.open) nextTick(sync);
  else parkBrowserView();
});

onBeforeUnmount(() => {
  observer?.disconnect();
  window.removeEventListener("resize", sync);
  window.removeEventListener("scroll", sync, true);
  parkBrowserView();
});
</script>

<template>
  <div v-if="browser.open" class="dock-wrap" data-test="browser-dock">
    <!-- 遮罩：点遮罩收起浏览器；任务详情抽屉的遮罩会盖住它，天然不重叠 -->
    <div class="dock-mask" @click="closeBrowser" />
    <aside class="dock">
      <div class="dock-head" :class="notice.tone ? `tone-${notice.tone}` : ''">
        <AppIcon :name="notice.tone === 'warn' ? 'warning' : 'globe'" :size="14" />
        <span class="clip t-aux">{{ notice.text }}</span>
        <span class="flex-1" />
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

      <div ref="holder" class="dock-view">
        <div v-if="!inDesktop" class="placeholder">
          <AppIcon name="globe" :size="22" />
          <span>在 Electron 客户端里，这里会显示真正的浏览器</span>
        </div>
      </div>

      <!-- 任务详情与实时日志：任务运行中随浏览器一起带出，占下方约 40% -->
      <div v-if="showDetail" class="dock-detail">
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
   顶边让开标题栏与任务条（--dock-top 由 AppShell 注入），遮罩才只压住
   内容区 —— 盖住外壳就会把"任务详情"和窗口按钮一起点不动。 */
.dock-wrap {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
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
  padding: 0 4px 0 0;
  color: var(--text-2);
}
.dock-head.tone-warn {
  color: var(--warn);
}
.dock-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
}
/* 浏览器与下方详情区按 3:2 分（约 60% / 40%）。详情区不在时它独自撑满。 */
.dock-view {
  position: relative;
  flex: 3 1 0;
  min-height: 120px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-base);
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
