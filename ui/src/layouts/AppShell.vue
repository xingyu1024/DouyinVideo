<script setup>
/**
 * 应用外壳：自绘标题栏 + 64px 图标轨 + 页面容器 + 内嵌浏览器停靠面板 + 底部走带条。
 *
 * 标题栏是自绘的（Electron 侧 frame: false），所以拖拽区必须用
 * `-webkit-app-region: drag` 标出来，里面的按钮一律加 `app-no-drag` ——
 * 少了这一条按钮就点不动，这是无边框窗口最常见的翻车点。
 *
 * 这一版把外壳当"机器"重排了三件事：
 *   侧栏  186px 带字 → 64px 图标轨。标签只在悬停时从右侧浮出（纯 CSS，
 *         不包 tooltip），计数干脆不放在这里 —— 侧栏管"去哪"，数字归页面标题。
 *   标题栏 只留品牌、状态灯、两个功能图标、窗口控制。接管状态改成浏览器按钮自己的
 *         亮法：遥测回到它描述的那个东西身上。cookie 条数这类读数不在界面上常驻
 *         （要看去设置页），侧栏那枚账号位只剩头像 + 登录点。
 *   任务条 从标题栏下面移到窗口下沿（走带条），出现/消失不再推动内容区。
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
import StatusPipeline from "../components/StatusPipeline.vue";
import TaskBar from "../components/TaskBar.vue";
import TaskDetailDrawer from "../components/TaskDetailDrawer.vue";
import UpdateDialog from "../components/UpdateDialog.vue";
import AppBackground from "../components/AppBackground.vue";
import CardSpotlight from "../components/inspira/CardSpotlight.vue";
import { answerAsk, browser, dialogOpen, dialogStyle, downloading, hasDesktop, hasNews, loggedIn, openBrowser, popOverlay, post, pushOverlay, ready, session, task, taskbarHidden, taskbarTall, update } from "../api";
import { parkBrowserView } from "../utils/browser-view";
import { avatarChar as pickAvatarChar } from "../utils/format";

const router = useRouter();
const route = useRoute();
const win = window.desktopAPI?.windowControl;

/**
 * 图标轨的项。没有 badge：计数在各自页面的标题旁边，侧栏只回答"去哪"。
 * 186px 那版把"主页清单 30"摆在轨道里，于是每一页的数字都要在这里再占一行，
 * 而这里看到的 30 和页面标题上的 30 是同一个数——重复不是信息。
 *
 * 顺序就是"从入口到仓库"：主页是发射台，媒体库是刚下下来的东西，
 * 主页清单管"跟着谁"，下载记录管"哪一次下的"，设置收尾。
 */
const NAV = [
  { key: "home", label: "主页", icon: "home", path: "/" },
  { key: "media", label: "媒体库", icon: "gallery", path: "/media" },
  { key: "authors", label: "主页清单", icon: "list", path: "/authors" },
  { key: "records", label: "下载记录", icon: "history", path: "/records" },
  { key: "settings", label: "设置", icon: "settings", path: "/settings" },
];

const current = computed(() => route.meta?.view || "home");

/**
 * 侧栏选中光条的位置下标。
 *
 * 光条是 .nav 里**唯一一个**绝对定位元素，靠 translateY 滑到当前项 ——
 * 不用每一项各画一根 ::before，因为"会滑"才是这条光的信息量：
 * 指针一进侧栏，眼睛能跟着光知道界面切到了哪一页。
 * 一档的位移量在样式里由 --nav-item-h 与 --nav-gap 算出来，这里只给下标。
 */
const navIndex = computed(() => {
  const i = NAV.findIndex((item) => item.key === current.value);
  return i < 0 ? 0 : i;
});

function go(item) {
  if (route.path !== item.path) router.push(item.path);
}

/**
 * 侧栏更新入口的提示：包下好了就说"重启"，下载中报百分比，其余只说"有新版"。
 * 图标轨上只剩那颗点，所以这句话整个挪进 tooltip；下载中也要有这条路 ——
 * 弹框收起来之后，这是唯一的回路。
 */
const updateTip = computed(() => {
  if (ready.value) return "新版本已下载好，点击重启安装";
  if (downloading.value) return `新版下载中 ${update.percent}%，点击查看详情`;
  return "有新版本可用，点击查看详情并决定是否更新";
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
  // 断点续传：用户按了停止 —— 进度还在，走带条与记录页都给「继续」入口。
  // 说明位（detail）由 state 事件的原文接管："进度已保留，可以继续"。
  stopped: { text: "已停止", tone: "warn" },
  finished: { text: "已完成", tone: "ok" },
  failed: { text: "失败", tone: "err" },
};

const status = computed(() => {
  if (session.connecting) return { text: "连接中…", tone: "" };
  if (!session.connected) return { text: "内核未连接", tone: "err" };
  return STATUS[task.state] || STATUS.idle;
});

/**
 * 状态胶囊后面那半句说明。
 *
 * 只在**没在跑**的时候出现：跑起来之后任务名与进度都在底部走带条上，
 * 标题栏再报一遍就是同一件事的两个出处，一改就漏改。
 * 跑完那一下还是要说（"完成 48 / 48"这类），否则点完停止就什么都不剩了。
 */
const statusNote = computed(() => (!task.running ? task.detail || "" : ""));

const detailOpen = ref(false);

/* —— 图标轨底部的账号位 ——
   登录态与主页的「去登录」同一个口径，都以内核的 logged_in 为准（看有没有
   sessionid 之类的凭据，而不是 cookie 条数）。

   这一版把 tooltip 整个撤了：那串"已登录 · 62 条 Cookie · 配置库 v4 · 打开内嵌
   浏览器"横着伸进内容区两三百像素，读起来像公告栏，而且后两项本来就不是账号的事
   （配置库版本设置页「数据与诊断」已经报了）。悬停改成照导航那几枚的标签浮出
   「账号」两个字 —— 图标轨上没有放文字的位置，但"这枚能点"总得说一句。
   cookie 条数这类读数不再常驻：要看去设置页，那里是它们该待的地方。 */
const accountName = computed(() => session.health.account?.nickname || "");
const accountAvatar = computed(() => session.health.account?.avatar_url || "");

/** 头像直链是抖音 CDN 的**签名地址**（带 x-expires，实测约 47 小时就失效）：
    坏了先安静退回字母章，同时带 force 再向内核要一次 —— 一张新的直链。
    每个直链只追要一次（直链换新后计数复位），追要也没用就一直停在字母章。 */
const avatarBroken = ref(false);
let avatarRefetched = false;
watch(accountAvatar, () => {
  avatarBroken.value = false;
  avatarRefetched = false;
});

function onAvatarError() {
  avatarBroken.value = true;
  if (avatarRefetched) return;
  avatarRefetched = true;
  post("/api/account/refresh", { force: true }).catch(() => {});
}

/** 字母章：取昵称首个字符，与主页清单共用 utils/format.avatarChar；没昵称时用「抖」。 */
const avatarChar = computed(() => pickAvatarChar(accountName.value, "抖"));

/** 没有 tooltip 不等于没有名字：读屏与键盘焦点要靠 aria-label 知道这枚是什么。 */
const accountLabel = computed(() =>
  loggedIn.value
    ? `账号${accountName.value ? " · " + accountName.value : ""} · 打开内嵌浏览器`
    : "账号 · 未登录，点此扫码登录");

function openAccount() {
  openBrowser(loggedIn.value ? "manual" : "login");
}

/**
 * 停靠面板让开的两条边。
 *
 * 它和它的遮罩都必须让开应用自己的外壳 —— 遮罩是 position:fixed + inset:0 +
 * z-index:100，一旦盖住外壳，标题栏和走带条上的按钮就全被它吃掉：点"任务详情"
 * 只会命中遮罩变成"收起浏览器"，连窗口的最小化/关闭都点不动。
 *
 * 顶边现在恒等于标题栏：任务条搬到了窗口下沿，不再从上面压它。
 * 底边跟着走带条的高度走，判据必须和 TaskBar 的挂载条件读**同一个**
 * （见 stores/task.js 的 taskbarTall）——两处各判一次就会差一截，
 * 而原生视图盖住条子是 z-index 救不回来的。stopped 态条子也在（断点
 * 续传的「继续」入口），底边照常让开；此时高度恒为单根（taskbarTall
 * 认 task.running，停了不成立）。
 */
const dockTop = "var(--titlebar-h)";
const dockBottom = computed(() => {
  if (taskbarHidden.value || (!task.running && !task.stoppedRun)) return "0px";
  return `var(${taskbarTall.value ? "--transport-h-tall" : "--transport-h"})`;
});

// 内核提问：模态开着时把原生浏览器视图挪走（原生层不吃 z-index），输入值本地暂存
const askValue = ref("");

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
    class="app-shell isolate flex h-full flex-col overflow-hidden bg-base text-t1"
    :style="{ '--dock-top': dockTop, '--dock-bottom': dockBottom }"
  >
    <!-- 全局背景层：静态网格 + 四周收暗。负 z-index 落在外壳底色之上、
         面板底色之下；isolate 是为了让它别钻到外壳底色下面去。 -->
    <AppBackground />

    <!-- ---------------------------------------------------------- 标题栏 -->
    <header
      class="app-drag flex h-[var(--titlebar-h)] shrink-0 items-center justify-between border-b border-line bg-surface pl-2 pr-0"
      data-test="titlebar"
    >
      <div class="flex min-w-0 items-center gap-3">
        <div class="brand-mark grid size-7 shrink-0 place-items-center rounded-md">
          <AppIcon name="play" :size="15" />
        </div>
        <span class="t-body t-strong t-glow whitespace-nowrap">抖音作品下载器</span>

        <span class="h-4 w-px bg-line" />

        <!-- 状态灯：跑与不跑、等什么、成没成，一眼一个颜色。
             任务名与进度不在这儿 —— 它们在底部走带条上，那里才有位置画轨。 -->
        <div
          class="pill"
          :class="status.tone ? `tone-${status.tone}` : ''"
          data-test="status-pill"
        >
          <span class="dot" :class="task.running ? 'live' : ''" />
          <span>{{ status.text }}</span>
          <template v-if="statusNote">
            <span class="h-3 w-px bg-[var(--line-strong)]" />
            <!-- 240 → 200px（P8）：标题栏中间让给了流水线，这半句说明不是唯一出处
                 （任务详情抽屉里有完整的一份），所以它先让位。 -->
            <span class="t-dim clip max-w-[200px]">{{ statusNote }}</span>
          </template>
        </div>
      </div>

      <!-- 整机仪表条：流水线常驻居中（P8 从主页搬上来）。
           放在标题栏而不是某一页里，是因为它说的是"这台机器的通路通不通"——
           任何一页都可能想知道内核连上没有，而它跟"当前在看哪一页"无关。
           中间这层 flex-1 是让它**真正居中**：直接当 justify-between 的中间项会
           被左右两侧的宽度差推得偏右。 -->
      <div class="flex min-w-0 flex-1 justify-center">
        <StatusPipeline />
      </div>

      <div class="app-no-drag flex shrink-0 items-center gap-1">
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

        <!-- 接管状态画在按钮自己身上：这颗插头只描述内嵌浏览器，
             原来它和 cookie 条数是标题栏右侧两行灰字，谁看了都不知道该点。 -->
        <n-tooltip v-if="!browser.open" trigger="hover" placement="bottom">
          <template #trigger>
            <n-button quaternary size="small" circle @click="openBrowser('manual')">
              <template #icon><AppIcon name="globe" :size="15" /></template>
            </n-button>
          </template>
          打开内嵌浏览器（登录 / 查看页面）
        </n-tooltip>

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
          :aria-label="item.label"
          :aria-current="current === item.key ? 'page' : undefined"
          @click="go(item)"
        >
          <!-- 光标追光：只在掠过时亮一点，选中态仍走品牌浅底，不抢语义 -->
          <CardSpotlight />
          <AppIcon :name="item.icon" :size="19" />
          <!-- 标签浮出：图标轨上不放文字，但"这摞横线是什么"不能靠猜。
               绝对定位贴在主人右侧、不吃点击，所以 .nav 必须 overflow: visible，
               否则浮出框会被侧栏自己的滚动裁掉。 -->
          <span class="nav-label" aria-hidden="true">{{ item.label }}</span>
        </button>

        <div class="mt-auto nav-foot">
          <!-- 后台自动检查发现新版时只亮这一条，不弹框打断人（弹框留给手动检查）。
               放在侧栏底部而不是标题栏：那里已经挤了状态灯和窗口按钮。 -->
          <n-tooltip v-if="hasNews" trigger="hover" placement="right">
            <template #trigger>
              <button class="rail-btn" data-test="update-chip" @click="openUpdate">
                <span class="update-dot" :class="{ ready }" />
              </button>
            </template>
            {{ updateTip }}
          </n-tooltip>

          <!-- 账号位：真头像 + 右下角一枚登录小点，悬停浮出「账号」（与导航那几枚
               同一套标签）。画面来自抖音 CDN，这是全站唯一一处站外取图 —— 用户
               2026-10-07 明确"头像可以站外取图"；媒体墙那条禁令照旧。
               `referrerpolicy="no-referrer"`：不把本机源（http://127.0.0.1:端口）递给
               第三方。注意这**不是**为了绕防盗链 —— 实测这张签名直链带不带 Referer
               都是 200，Referer 那套规则管的是作品 CDN，不是头像。 -->
          <button
            class="rail-btn account" :class="{ on: loggedIn }"
            data-test="account-card" :aria-label="accountLabel" @click="openAccount"
          >
            <img
              v-if="accountAvatar && !avatarBroken"
              class="account-photo" :src="accountAvatar"
              referrerpolicy="no-referrer" alt="" @error="onAvatarError"
            >
            <span v-else class="account-avatar">{{ avatarChar }}</span>
            <span class="account-state" :class="{ on: loggedIn }" />
            <span class="nav-label" aria-hidden="true">账号</span>
          </button>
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

    <!-- ---------------------------------------------------- 底部走带条 -->
    <!-- 断点续传：停止后条子不消失，转 stopped 态给「继续」入口（task.stoppedRun），
         挂载判据与 dockBottom 同一个（见上），「加入主页清单」仍旧整条收起 -->
    <TaskBar v-if="(task.running || task.stoppedRun) && !taskbarHidden" @detail="detailOpen = true" />

    <!-- 内核提问：需要用户当场输入的情境（例如等待超时后重新索取链接）。
         走 Naive 的模态而不是自己搭浮层 —— 遮罩、焦点陷阱、Esc 都由组件负责。 -->
    <n-modal
      :show="Boolean(task.ask)" preset="card" :style="dialogStyle" :bordered="false"
      :mask-closable="false" :closable="false" data-test="ask-modal"
    >
      <template #header>
        <div class="flex items-center gap-2">
          <AppIcon name="terminal" :size="16" />
          <span>需要输入</span>
        </div>
      </template>
      <!-- 间距交给全局的 .fields：弹窗内容 teleport 到 body，scoped 里写不上。 -->
      <div class="fields">
        <p class="m-0 t-body t-mute">{{ task.ask?.prompt }}</p>
        <n-input
          v-model:value="askValue" placeholder="输入后回车提交，留空表示跳过"
          data-test="ask-input" @keyup.enter="submitAsk"
        />
        <div class="flex justify-end gap-2">
          <n-button size="small" data-test="ask-skip" @click="answerAsk('')">跳过</n-button>
          <n-button size="small" type="primary" data-test="ask-submit" @click="submitAsk">
            提交
          </n-button>
        </div>
      </div>
    </n-modal>

    <TaskDetailDrawer v-model:show="detailOpen" />

    <!-- 更新弹框挂在外壳上：它不属于任何一页，自动检查发现新版时人在哪都点得到。 -->
    <UpdateDialog />
  </div>
</template>

<style scoped>
/* 外壳氛围：两团静态的冷暖光，让黑底不再是一整块死黑；不做动画。 */
.app-shell {
  background-color: var(--bg-base);
  background-image:
    radial-gradient(1100px 620px at 84% -12%, var(--ambient-a), transparent 64%),
    radial-gradient(900px 560px at 4% 112%, var(--ambient-b), transparent 68%);
}
header[data-test="titlebar"] {
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--bg-elevated) 62%, transparent) 0%,
    var(--bg-surface) 100%
  );
  border-bottom-color: var(--line);
}
header[data-test="titlebar"] .brand-mark {
  width: 30px;
  height: 30px;
  background: linear-gradient(135deg, var(--brand-hover), var(--brand-active));
  color: var(--on-brand);
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--on-brand) 30%, transparent),
    0 0 0 1px color-mix(in srgb, var(--brand) 35%, transparent),
    0 6px 18px color-mix(in srgb, var(--brand) 35%, transparent);
}
header[data-test="titlebar"] .t-glow {
  background-image: none;
  -webkit-text-fill-color: var(--text-1);
  color: var(--text-1);
  letter-spacing: 0.01em;
}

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
  border-radius: var(--r-pill);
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

/* ---------------------------------------------------------- 64px 图标轨
   项高与间距在这里定死，光条的位移由这两个数算出来 —— 原来 36px 项高写在
   .nav-item、38px 一档写在 .nav-rail，改一个忘另一个光条就错位半格。 */
.nav {
  --nav-item-h: 40px;
  --nav-gap: 4px;
  position: relative;
  width: var(--nav-w);
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--nav-gap);
  padding: var(--sp-md) 0;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--bg-surface) 86%, var(--bg-elevated)) 0%,
    var(--bg-surface) 100%
  );
  border-right: 1px solid var(--line);
  /* 必须是 visible：标签浮出框贴在主人右侧、伸到轨道外面，
     侧栏一开 overflow 就把它裁成半截字。四项 + 底部两枚，任何窗口高度都放得下。 */
  overflow: visible;
}
.nav-item {
  position: relative;
  display: grid;
  place-items: center;
  width: var(--nav-item-h);
  height: var(--nav-item-h);
  border: none;
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text-2);
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
.nav-item.active {
  background: linear-gradient(
    135deg,
    color-mix(in srgb, var(--brand) 30%, transparent) 0%,
    color-mix(in srgb, var(--brand) 12%, transparent) 100%
  );
  color: var(--text-1);
  box-shadow:
    inset 0 0 0 1px color-mix(in srgb, var(--brand) 45%, transparent),
    0 8px 20px color-mix(in srgb, var(--brand) 20%, transparent);
}
/* 选中光条：从 ::before 的一小截竖条换成整条唯一的绝对定位元素。
   只有"会滑"才传递信息 —— 每行各自画一根的话，切换时是两处颜色同时变，
   看不出界面去了哪。位移只走 transform，不碰 top/height。 */
.nav-rail {
  position: absolute;
  left: 0;
  /* 竖直方向居中到第一项：侧栏内边距 + (项高 - 光条高) / 2 */
  top: calc(var(--sp-md) + (var(--nav-item-h) - 22px) / 2);
  width: 3px;
  height: 22px;
  border-radius: 0 3px 3px 0;
  background: var(--brand);
  /* 内圈品牌红、外圈点缀青：两层不同半径的辉光叠一起，
     单色光晕在深空底上看着像没开灯，双色才有"这条边在发光"的感觉 */
  box-shadow: 0 0 8px var(--glow-brand), 0 0 18px var(--glow-alt);
  transform: translateY(calc(var(--nav-index) * (var(--nav-item-h) + var(--nav-gap))));
  transition: transform var(--mo-normal) var(--ease);
  pointer-events: none;
  z-index: 1;
}
@media (prefers-reduced-motion: reduce) {
  .nav-rail {
    transition: none;
  }
}

/* 悬停浮出的标签：图标轨唯一的文字来源。
   不吃点击（pointer-events: none），否则移出的一瞬间会把按钮的 hover 抢回去。 */
.nav-label {
  position: absolute;
  left: calc(100% + 10px);
  top: 50%;
  z-index: 6;
  padding: 4px 9px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--bg-elevated);
  box-shadow: var(--sh-light);
  color: var(--text-1);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  white-space: nowrap;
  opacity: 0;
  transform: translate(-4px, -50%);
  pointer-events: none;
  transition: opacity var(--mo-fast) var(--ease), transform var(--mo-fast) var(--ease);
}
.nav-item:hover .nav-label,
.nav-item:focus-visible .nav-label,
/* 轨底那枚账号位共用这套标签：它和导航项一样是"图标轨上没有文字"的位置。 */
.rail-btn:hover .nav-label,
.rail-btn:focus-visible .nav-label {
  opacity: 1;
  transform: translate(0, -50%);
}
@media (prefers-reduced-motion: reduce) {
  .nav-label {
    transition: none;
  }
}

.nav-foot {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--nav-gap);
  /* 分隔线不再用 border-t：64px 轨里一条通宽横线读起来像"下面不能点了" */
  padding-top: var(--sp-md);
  margin-top: var(--sp-sm);
}

/* 轨底两枚按钮共用一套壳：更新灯与账号头像都是"点开才有内容"的入口。 */
.rail-btn {
  position: relative;
  display: grid;
  place-items: center;
  width: var(--nav-item-h);
  height: var(--nav-item-h);
  border: 1px solid transparent;
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text-2);
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), border-color var(--mo-fast) var(--ease);
}
.rail-btn:hover {
  background: var(--bg-hover);
  border-color: var(--line-strong);
}

/* 更新入口：一条能点的灯，不是徽章。它只在"确实有新版"时出现，
   所以出现即有意义，不需要再靠颜色喊。 */
.update-dot {
  flex: none;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--brand);
  box-shadow: 0 0 10px var(--glow-brand);
  animation: update-pulse 2s var(--ease) infinite;
}
/* 下载完了就不用再催了：静止的绿点表示"就绪，等你决定" */
.update-dot.ready {
  background: var(--ok);
  animation: none;
}

@keyframes update-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

/* 账号位：图标轨上只剩这枚头像。登录态用头像着色 + 右下角一枚小点表达。
   有真头像画真头像（.account-photo），没有就退成昵称首字这一枚 —— 两者同一
   尺寸同一圆心，切换时轨上不会跳一下。 */
.account-avatar {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--bg-hover);
  color: var(--text-3);
  font-size: var(--fs-note);
  font-weight: var(--fw-medium);
  line-height: 1;
}
.account-photo {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 1px solid var(--line);
  background: var(--bg-hover);
  object-fit: cover;
}
.account.on .account-avatar {
  background: var(--brand-soft);
  color: var(--brand-text);
}
/* 真头像没有底色可着色，登录态改由这一圈边界说（与小点同进同退） */
.account.on .account-photo {
  border-color: var(--brand);
}
.account-state {
  position: absolute;
  right: 5px;
  bottom: 5px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text-3);
  border: 2px solid var(--bg-surface);
}
.account-state.on {
  background: var(--ok);
}

/* 窄窗：标题栏那半句说明先让位。图标轨已经是 64px，没有可收的了。 */
@media (max-width: 900px) {
  .pill {
    max-width: 200px;
  }
}
</style>
