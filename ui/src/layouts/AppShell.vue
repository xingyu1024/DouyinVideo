<script setup>
/**
 * 应用外壳：自绘标题栏 + 侧边导航 + 全局任务条 + 页面容器 + 内嵌浏览器停靠面板。
 *
 * 标题栏是自绘的（Electron 侧 frame: false），所以拖拽区必须用
 * `-webkit-app-region: drag` 标出来，里面的按钮一律加 `app-no-drag` ——
 * 少了这一条按钮就点不动，这是无边框窗口最常见的翻车点。
 *
 * 内嵌浏览器（Electron 原生层）**不常驻**：折叠时被挪到窗口左上角 1×1 像素处，
 * 只在需要人工介入（登录 / 人机验证）或用户点主页链接时才占位置。
 * 之所以是"挪成 1×1"而不是隐藏，是因为隐藏会让页面停止渲染、采集随之卡住。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { NButton, NInput, NModal, NTooltip } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import BrowserDock from "../components/BrowserDock.vue";
import TaskBar from "../components/TaskBar.vue";
import TaskDetailDrawer from "../components/TaskDetailDrawer.vue";
import UpdateDialog from "../components/UpdateDialog.vue";
import AppBackground from "../components/AppBackground.vue";
import CardSpotlight from "../components/inspira/CardSpotlight.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import { answerAsk, browser, data, dialogOpen, downloading, hasDesktop, hasNews, loggedIn, openBrowser, popOverlay, pushOverlay, ready, session, task, taskbarHidden, taskbarTall, update } from "../api";
import { parkBrowserView } from "../utils/browser-view";
import { avatarChar as pickAvatarChar } from "../utils/format";

const router = useRouter();
const route = useRoute();
const win = window.desktopAPI?.windowControl;

const NAV = [
  { key: "home", label: "主页", icon: "home", path: "/" },
  {
    key: "authors", label: "主页清单", icon: "list", path: "/authors",
    badge: () => data.authors.total,
  },
  {
    key: "records", label: "下载记录", icon: "history", path: "/records",
    badge: () => data.records.count,
  },
  { key: "settings", label: "设置", icon: "settings", path: "/settings" },
];

const current = computed(() => route.meta?.view || "home");

/**
 * 侧栏选中光条的位置下标。
 *
 * 光条是 .nav 里**唯一一个**绝对定位元素，靠 translateY 滑到当前项 ——
 * 不用每一项各画一根 ::before，因为"会滑"才是这条光的信息量：
 * 指针一进侧栏，眼睛能跟着光知道界面切到了哪一页。
 * 位移量按 36px 项高 + 2px 间距写死成 38px 一档，改任一个都要跟着改。
 */
const navIndex = computed(() => {
  const i = NAV.findIndex((item) => item.key === current.value);
  return i < 0 ? 0 : i;
});

function go(item) {
  if (route.path !== item.path) router.push(item.path);
}

function badgeOf(item) {
  const value = item.badge ? item.badge() : 0;
  return value > 0 ? value : 0;
}

/**
 * 侧栏更新入口的文案：包下好了就说"重启"，下载中报百分比，其余只说"有新版"。
 * 下载中也要有这条路 —— 弹框收起来之后，这是唯一的回路。
 */
const updateChipText = computed(() => {
  if (ready.value) return "重启安装新版";
  if (downloading.value) return `下载中 ${update.percent}%`;
  return "有新版本可用";
});

function openUpdate() {
  dialogOpen.value = true;
}

const STATUS = {
  idle: { text: "空闲", tone: "" },
  starting: { text: "启动中", tone: "brand" },
  waiting_login: { text: "等待登录", tone: "warn" },
  waiting_captcha: { text: "等待验证", tone: "warn" },
  collecting: { text: "采集中", tone: "alt" },
  // 检测更新只是开页面读计数，叫"采集中"会让人以为在下东西
  checking: { text: "检测中", tone: "alt" },
  downloading: { text: "下载中", tone: "alt" },
  paused: { text: "已暂停", tone: "warn" },
  finished: { text: "已完成", tone: "ok" },
  failed: { text: "失败", tone: "err" },
};

const status = computed(() => {
  if (session.connecting) return { text: "连接中…", tone: "" };
  if (!session.connected) return { text: "内核未连接", tone: "err" };
  return STATUS[task.state] || STATUS.idle;
});

const showTaskTitle = computed(() => task.running && task.label);
const detailOpen = ref(false);

/* —— 侧栏底部的账号卡 ——
   登录态与主页的「去登录」同一个口径，都以内核的 logged_in 为准（看有没有
   sessionid 之类的凭据，而不是 cookie 条数）。昵称是登录时从个人页顺手
   记下来的，读不到就只显示登录状态，不显示昵称。 */
const accountName = computed(() => session.health.account?.nickname || "");

/** 头像占位：取昵称首个字符，与主页清单共用 utils/format.avatarChar；没昵称时用「抖」。 */
const avatarChar = computed(() => pickAvatarChar(accountName.value, "抖"));

function openAccount() {
  openBrowser(loggedIn.value ? "manual" : "login");
}

// 内嵌浏览器停靠面板的顶边。它和它的遮罩都必须让开应用自己的"外壳"
// （标题栏 + 任务条）—— 遮罩是 position:fixed + inset:0 + z-index:100，
// 一旦盖住外壳，标题栏和任务条上的按钮就全被它吃掉：点"任务详情"只会
// 命中遮罩变成"收起浏览器"，连窗口的最小化/关闭都点不动。
const dockTop = computed(() => {
  if (!task.running || taskbarHidden.value) return "var(--titlebar-h)";
  // 任务条画几根就多高，停靠面板的顶边得跟着让开（见 TaskBar）。
  // 判据必须和 TaskBar 读同一个 computed：两处各判一次就会差一截，
  // 而原生视图盖住条子是 z-index 救不回来的。
  const bar = taskbarTall.value ? "--taskbar-h-tall" : "--taskbar-h";
  return `calc(var(--titlebar-h) + var(${bar}))`;
});

// 内核提问：模态开着时把原生浏览器视图挪走（原生层不吃 z-index），输入值本地暂存
const askValue = ref("");
const askStyle = { width: "var(--dialog-w)", maxWidth: "var(--dialog-max-vw)" };

/**
 * 遮罩计数按**状态迁移**加减，不按对象变化。
 *
 * task.ask 是整体替换的：内核连着问两次（第二次在前一个弹窗还开着时就到了）
 * 会让 watch 再次拿到一个真值。若照"见到真值就 push"写，就会 push 两次却只
 * pop 一次 —— 计数只增不减，原生视图被永久停在 1×1（见 stores/ui.js 的说明，
 * 表现是「去登录」点了没反应，只能重启界面）。
 */
let askOpen = false;
watch(
  () => task.ask,
  (ask) => {
    const now = Boolean(ask);
    if (now === askOpen) return;
    askOpen = now;
    if (now) {
      askValue.value = "";
      pushOverlay();
    } else {
      popOverlay();
    }
  }
);

// 提问弹窗还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => {
  if (askOpen) {
    askOpen = false;
    popOverlay();
  }
});

function submitAsk() {
  answerAsk(askValue.value);
}

onMounted(() => {
  // 启动时把原生视图停到角落，保证它不挡界面（停着的视图仍在渲染，采集不受影响）
  if (!browser.open) parkBrowserView();
});
</script>

<template>
  <div
    class="isolate flex h-full flex-col overflow-hidden bg-base text-t1"
    :style="{ '--dock-top': dockTop }"
  >
    <!-- 全局背景层：网格 + 两团极淡的光。负 z-index 落在外壳底色之上、
         面板底色之下；isolate 是为了让它别钻到外壳底色下面去。 -->
    <AppBackground />

    <!-- ---------------------------------------------------------- 标题栏 -->
    <header
      class="app-drag flex h-[var(--titlebar-h)] shrink-0 items-center justify-between border-b border-line bg-surface pl-3"
      data-test="titlebar"
    >
      <div class="flex min-w-0 items-center gap-3">
        <div class="brand-mark grid size-7 shrink-0 place-items-center rounded-md">
          <AppIcon name="play" :size="15" />
        </div>
        <span class="t-body t-strong t-glow whitespace-nowrap">抖音作品下载器</span>

        <span class="h-4 w-px bg-line" />

        <div
          class="pill"
          :class="status.tone ? `tone-${status.tone}` : ''"
          data-test="status-pill"
        >
          <span class="dot" :class="task.running ? 'live' : ''" />
          <span>{{ status.text }}</span>
          <template v-if="showTaskTitle">
            <span class="h-3 w-px bg-[var(--line-strong)]" />
            <span class="t-dim clip max-w-[220px]">{{ task.label }}</span>
          </template>
          <template v-else-if="task.detail">
            <span class="h-3 w-px bg-[var(--line-strong)]" />
            <span class="t-dim clip max-w-[320px]">{{ task.detail }}</span>
          </template>
        </div>
      </div>

      <div class="app-no-drag flex items-center gap-1 pr-0">
        <!-- 任务详情常驻：以前只有打开内嵌浏览器才点得到，任务跑完或没开浏览器
             就彻底没入口了。它看的是实时日志与进度，本来就与浏览器无关。 -->
        <n-tooltip trigger="hover" placement="bottom">
          <template #trigger>
            <n-button
              quaternary size="small" circle @click="detailOpen = true"
              data-test="open-detail"
            >
              <template #icon><AppIcon name="terminal" :size="15" /></template>
            </n-button>
          </template>
          任务详情与实时日志
        </n-tooltip>

        <n-tooltip v-if="!browser.open" trigger="hover" placement="bottom">
          <template #trigger>
            <n-button quaternary size="small" circle @click="openBrowser('manual')">
              <template #icon><AppIcon name="globe" :size="15" /></template>
            </n-button>
          </template>
          打开内嵌浏览器（登录 / 查看页面）
        </n-tooltip>

        <!-- 功能图标（终端/浏览器）与状态图标（cookie/接管）分组 -->
        <span class="titlebar-divider" />

        <n-tooltip trigger="hover" placement="bottom">
          <template #trigger>
            <span class="meta" :class="{ on: (session.health.cookies || 0) > 0 }">
              <AppIcon name="key" :size="13" />
              {{ session.health.cookies || 0 }}
            </span>
          </template>
          已保存 {{ session.health.cookies || 0 }} 条 Cookie
        </n-tooltip>

        <span class="meta" :class="{ on: browser.attached }">
          <AppIcon name="plug" :size="13" />
          {{ browser.attached ? "已接管" : "未接管" }}
        </span>

        <div v-if="hasDesktop" class="ml-1 flex h-[var(--titlebar-h)] items-stretch">
          <button class="win-btn" title="最小化" @click="win.minimize()">
            <AppIcon name="minimize" :size="14" />
          </button>
          <button class="win-btn" title="最大化 / 还原" @click="win.toggleMaximize()">
            <AppIcon name="maximize" :size="12" />
          </button>
          <button class="win-btn close" title="关闭" @click="win.close()">
            <AppIcon name="close" :size="14" />
          </button>
        </div>
      </div>
    </header>

    <!-- ---------------------------------------------------------- 全局任务条 -->
    <TaskBar v-if="task.running && !taskbarHidden" @detail="detailOpen = true" />

    <!-- ---------------------------------------------------------- 主体 -->
    <div class="main-row flex min-h-0 flex-1">
      <nav class="nav" data-test="sidenav">
        <!-- 选中光条：一整条只有一处，靠 translateY 滑到当前项。
             放在按钮之前，绝对定位不参与 flex 布局，也不接点击。 -->
        <span class="nav-rail" :style="{ '--nav-index': navIndex }" aria-hidden="true" />
        <button
          v-for="item in NAV" :key="item.key"
          class="nav-item"
          :class="{ active: current === item.key }"
          :data-view="item.key"
          @click="go(item)"
        >
          <!-- 光标追光：只在掠过时亮一点，选中态仍走品牌浅底，不抢语义 -->
          <CardSpotlight />
          <AppIcon :name="item.icon" :size="17" />
          <span class="flex-1 text-left nav-label">{{ item.label }}</span>
          <!-- 计数会随 SSE 刷新跳变，滚动一下是为了让人眼跟得上：
               从 601 变 602 直接替换是看不出发生过变化的 -->
          <span v-if="badgeOf(item)" class="nav-badge">
            <NumberTicker :value="badgeOf(item)" />
          </span>
        </button>

        <div class="mt-auto border-t border-line pt-3 nav-foot">
          <!-- 后台自动检查发现新版时只亮这一条，不弹框打断人（弹框留给手动检查）。
               放在侧栏底部而不是标题栏：那里已经挤了状态胶囊和窗口按钮。 -->
          <n-tooltip v-if="hasNews" trigger="hover" placement="right">
            <template #trigger>
              <button class="update-chip" data-test="update-chip" @click="openUpdate">
                <span class="update-dot" :class="{ ready }" />
                <span class="update-text clip">{{ updateChipText }}</span>
              </button>
            </template>
            {{ ready ? "新版本已下载好，点击重启安装" : "点击查看详情并决定是否更新" }}
          </n-tooltip>

          <n-tooltip trigger="hover" placement="right">
            <template #trigger>
              <button
                class="account" :class="{ on: loggedIn }"
                data-test="account-card" @click="openAccount"
              >
                <CardSpotlight />
                <span class="account-avatar">{{ avatarChar }}</span>
                <span class="account-text">
                  <b class="account-name clip">
                    {{ accountName || (loggedIn ? "已登录" : "未登录") }}
                  </b>
                  <i class="account-state">{{ loggedIn ? "已登录" : "点此扫码登录" }}</i>
                </span>
              </button>
            </template>
            {{ loggedIn ? "打开内嵌浏览器" : "打开内嵌浏览器扫码登录" }}
            · 配置库 v{{ session.system.schema || "—" }}
          </n-tooltip>
        </div>
      </nav>

      <main class="relative min-h-0 min-w-0 flex-1 overflow-hidden">
        <!--
          关键：flex 子项必须 min-h-0 才能让 overflow 生效。
          缺了它窗口缩放时内容会把 flex 容器撑大，表格被底部/底部滚动条遮挡。
        -->
        <div class="h-full min-h-0 overflow-auto">
          <router-view v-slot="{ Component }">
            <transition name="page-fade" mode="out-in">
              <component :is="Component" />
            </transition>
          </router-view>
        </div>
      </main>

      <BrowserDock />
    </div>

    <!-- 内核提问：需要用户当场输入的情境（例如等待超时后重新索取链接）。
         走 Naive 的模态而不是自己搭浮层 —— 遮罩、焦点陷阱、Esc 都由组件负责。 -->
    <n-modal
      :show="Boolean(task.ask)" preset="card" :style="askStyle" :bordered="false"
      :mask-closable="false" :closable="false" data-test="ask-modal"
    >
      <template #header>
        <div class="flex items-center gap-2">
          <AppIcon name="terminal" :size="16" />
          <span>需要输入</span>
        </div>
      </template>
      <p class="t-body t-mute">{{ task.ask?.prompt }}</p>
      <n-input
        v-model:value="askValue" class="mt-3" placeholder="输入后回车提交，留空表示跳过"
        data-test="ask-input" @keyup.enter="submitAsk"
      />
      <div class="mt-3 flex justify-end gap-2">
        <n-button size="small" data-test="ask-skip" @click="answerAsk('')">跳过</n-button>
        <n-button size="small" type="primary" data-test="ask-submit" @click="submitAsk">
          提交
        </n-button>
      </div>
    </n-modal>

    <TaskDetailDrawer v-model:show="detailOpen" />

    <!-- 更新弹框挂在外壳上：它不属于任何一页，自动检查发现新版时人在哪都点得到。 -->
    <UpdateDialog />
  </div>
</template>

<style scoped>
/* 品牌标：底色仍走 --brand-soft，外面加一圈同色描边和一层外扩辉光。
   原来它是一块扁平的色块，跟标题栏其余文字一样平，标题栏就少了个视觉落点。 */
.brand-mark {
  background: var(--brand-soft);
  color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand-soft), 0 0 12px var(--glow-brand);
}

/* 状态胶囊：只有需要被注意的状态才着色，空闲时保持中性 */
.pill {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  height: 24px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 999px;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
  max-width: 520px;
  overflow: hidden;
  white-space: nowrap;
}
.pill .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-3);
  flex: none;
}
.pill .dot.live {
  background: var(--alt);
  box-shadow: 0 0 0 3px var(--alt-soft);
}
.tone-brand {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--text-1);
}
.tone-brand .dot {
  background: var(--brand);
}
.tone-alt {
  border-color: var(--alt);
  background: var(--alt-soft);
  color: var(--text-1);
}
.tone-ok {
  border-color: var(--ok);
  background: var(--ok-soft);
  color: var(--text-1);
}
.tone-ok .dot {
  background: var(--ok);
}
.tone-warn {
  border-color: var(--warn);
  background: var(--warn-soft);
  color: var(--text-1);
}
.tone-warn .dot {
  background: var(--warn);
}
.tone-err {
  border-color: var(--err);
  background: var(--err-soft);
  color: var(--text-1);
}
.tone-err .dot {
  background: var(--err);
}

/* 着色态各配一圈同色辉光。胶囊一着色就是"需要被注意"，
   但只有边框和浅底时它仍是一块平的标签；让光从胶囊里渗出来才像"亮着"。
   一律取各自的 *-soft 令牌，不另调第五种颜色。 */
.tone-brand { box-shadow: 0 0 10px var(--brand-soft); }
.tone-alt   { box-shadow: 0 0 10px var(--alt-soft); }
.tone-ok    { box-shadow: 0 0 10px var(--ok-soft); }
.tone-warn  { box-shadow: 0 0 10px var(--warn-soft); }
.tone-err   { box-shadow: 0 0 10px var(--err-soft); }

.titlebar-divider {
  width: 1px;
  height: 18px;
  background: var(--line);
  margin: 0 4px;
  flex: none;
}

.meta {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 8px;
  border-radius: var(--r-sm);
  font-size: var(--fs-aux);
  color: var(--text-3);
}
.meta.on {
  color: var(--alt);
  background: var(--alt-soft);
}

.win-btn {
  width: 44px;
  border: none;
  background: transparent;
  color: var(--text-2);
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.win-btn:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
.win-btn.close:hover {
  background: var(--close-hover);
  color: var(--close-hover-text);
}

.nav {
  position: relative;
  width: var(--nav-w);
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--sp-md) var(--sp-sm);
  background: var(--bg-surface);
  border-right: 1px solid var(--line);
  overflow-y: auto;
}
.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 36px;
  padding: 0 10px;
  border: none;
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-body);
  font-weight: var(--fw-medium);
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
.nav-item.active {
  background: var(--brand-soft);
  color: var(--brand-text);
}
/* 选中光条：从 ::before 的一小截竖条换成整条唯一的绝对定位元素。
   只有"会滑"才传递信息 —— 每行各自画一根的话，切换时是两处颜色同时变，
   看不出界面去了哪。位移只走 transform，不碰 top/height。 */
.nav-rail {
  position: absolute;
  left: 0;
  top: calc(var(--sp-md) + 8px);
  width: 3px;
  height: 20px;
  border-radius: 0 3px 3px 0;
  background: var(--brand);
  /* 内圈品牌红、外圈点缀青：两层不同半径的辉光叠一起，
     单色光晕在深空底上看着像没开灯，双色才有"这条边在发光"的感觉 */
  box-shadow: 0 0 8px var(--glow-brand), 0 0 18px var(--glow-alt);
  transform: translateY(calc(var(--nav-index) * 38px));
  transition: transform var(--mo-normal) var(--ease);
  pointer-events: none;
  z-index: 1;
}
@media (prefers-reduced-motion: reduce) {
  .nav-rail {
    transition: none;
  }
}
.nav-badge {
  /* 弱化：只是个计数，不做成未读消息徽章 */
  color: var(--text-3);
  font-size: var(--fs-note);
  font-variant-numeric: tabular-nums;
  line-height: 1;
}
.nav-item.active .nav-badge {
  color: var(--brand-text);
  opacity: 0.7;
}

.nav-foot {
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}

/* 更新入口：一条能点的灯，不是徽章。它只在"确实有新版"时出现，
   所以出现即有意义，不需要再靠颜色喊。 */
.update-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  text-align: left;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), border-color var(--mo-fast) var(--ease);
}
.update-chip:hover {
  background: var(--bg-hover);
  border-color: var(--line-strong);
  color: var(--text-1);
}
.update-dot {
  flex: none;
  width: 7px;
  height: 7px;
  margin-left: 2px;
  border-radius: 50%;
  background: var(--brand);
  animation: update-pulse 2s var(--ease) infinite;
}
/* 下载完了就不用再催了：静止的绿点表示"就绪，等你决定" */
.update-dot.ready {
  background: var(--ok);
  animation: none;
}
.update-text {
  min-width: 0;
}

@keyframes update-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

/* 账号卡：把原来两行「配置库 / 任务历史」的调试式信息换成"我是谁、登没登录"。
   版本号降级进 tooltip —— 它是排查时才看的东西，不该占导航区最显眼的一行。 */
.account {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  text-align: left;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), border-color var(--mo-fast) var(--ease);
}
.account:hover {
  background: var(--bg-hover);
  border-color: var(--line-strong);
}
.account-avatar {
  flex: none;
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--bg-hover);
  color: var(--text-3);
  font-size: var(--fs-note);
  font-weight: var(--fw-medium);
  line-height: 1;
}
.account.on .account-avatar {
  background: var(--brand-soft);
  color: var(--brand-text);
}
.account-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.account-name {
  font-size: var(--fs-aux);
  font-weight: var(--fw-medium);
  color: var(--text-1);
  line-height: 1.3;
}
.account-state {
  font-style: normal;
  font-size: var(--fs-note);
  color: var(--text-3);
  line-height: 1.3;
}
.account.on .account-state {
  color: var(--ok);
}

/* 窄窗：侧栏收成纯图标栏，标题栏元信息逐级让位。

   这里**绝不能**把 .main-row 改成 column。.nav 是 width + flex:none 的定宽列，
   一旦主轴变纵向，它就退化成顶部块级元素，main 只能顺延到它下方 ——
   表格被整个挤到下面就是这么来的（Electron 的 minWidth 正好是 1080px，
   于是"最窄窗口"必然踩中）。侧栏恒在左侧，只收宽度。 */
@media (max-width: 1080px) {
  .nav {
    width: var(--nav-narrow);
    padding-inline: 6px;
  }
  .nav-item {
    padding: 0;
    justify-content: center;
  }
  /* 光条恒贴在侧栏左缘（left:0 相对的是 .nav 的 padding box），
     收窄时内边距从 8px 变 6px，它跟着往内挪，不需要另写一套坐标。 */
  .nav-label,
  .nav-badge {
    display: none;
  }
  /* 账号卡不藏起来：登录态是必须一眼可见的，收成只剩头像 */
  .account {
    justify-content: center;
    padding: 6px 0;
  }
  .account-text {
    display: none;
  }
  /* 更新入口同理：文字收掉，只剩那颗会呼吸的点，仍然点得开弹框 */
  .update-chip {
    justify-content: center;
    padding: 6px 0;
  }
  .update-text {
    display: none;
  }
  .pill {
    max-width: 300px;
  }
}
@media (max-width: 900px) {
  .meta,
  .pill .t-dim {
    display: none;
  }
  .pill {
    max-width: 200px;
  }
}
</style>
