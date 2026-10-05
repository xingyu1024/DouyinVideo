<script setup>
/**
 * 主页 —— 打开软件的第一屏。
 *
 * 用户对它的要求是字面意义的极简：**除输入框与开始按钮外不允许有任何元素**。
 * 因此这里没有欢迎语、没有 logo、没有统计、也没有常驻的内嵌浏览器。
 * 唯一的几处"破例"是用户后来确认过的：
 *   ① 一行识别结果（粘贴后才出现，告诉你这一按会下什么）；
 *   ② 一行"最近下载"（折叠式，默认 1 条）—— 填空白 + 给"程序在工作"的安全感；
 *   ③ 「只加入清单」（2026-09-26 用户点名要）——只在认出是主播主页时出现，
 *      把建档和采集拆开：先攒进主页清单，作品留着以后统一采。
 *
 * "不允许有任何元素"说的是**内容元素**。光效覆盖层（GlowBorder / SheenSweep）
 * 是 aria-hidden、pointer-events:none、一个字节文字都没有的装饰层，不算元素：
 * 输入行原本是一个悬在空场里的裸控件，给它一圈边框光是把它读成"这是操作台"，
 * 加的不是东西而是归属（2026-10-06，见 docs/界面.md §6）。
 *
 * 「我的喜欢 / 我的收藏」两个免链接入口已于 2026-09-25 按用户要求撤掉：
 * 这两个功能暂时不做，摆在首屏反而是噪音。模式相关代码（KIND_MODE）没删，
 * 以后要恢复只需把入口加回来。
 *
 * 失败时不弹满屏红字：换成一条可关闭的窄条，给出「就近能做的事」，
 * 见 utils/errors.js 的特征映射。
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { NButton, NInput } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaPreview from "../components/MediaPreview.vue";
import GlowBorder from "../components/inspira/GlowBorder.vue";
import SheenSweep from "../components/inspira/SheenSweep.vue";
import { canPreview, mediaLabel } from "../utils/media";
import {
  KIND_ACTION, KIND_MODE, RECENT_LIMIT, data, diagnose, fmt, loggedIn, openBrowser,
  openPath, recognize, resolveUrl, session, startTask, task, refreshRecent,
} from "../api";

const url = ref("");
const info = ref(null);
const failure = ref(null);
const busy = ref(false);
let timer = null;

/* —— 最近下载：极简填空白，给用户"程序在工作"的安全感 ——
   数据走独立的 recent store：不能借 records 的分页状态（会把记录页的
   每页条数一起改掉），也不能借它的行（记录页翻到哪页这里就该跟哪页）。
   取多少条由 store 的 RECENT_LIMIT 定（20）—— 任务结束后的自动刷新也用它，
   两边各写一个数字的话，那边用默认的 3 条就会把展开后的列表截回去。 */
const RECENT_VISIBLE = 5;
const recentExpanded = ref(false);
const recentRows = computed(() => data.recent.rows || []);
// 折叠时只留 1 行；展开后全部行都在 DOM 里，靠 CSS 限高 5 行 + 滚动
const recent = computed(() =>
  recentRows.value.slice(0, recentExpanded.value ? RECENT_LIMIT : 1));
const hasRecent = computed(() => recentRows.value.length > 0);
const recentScrollable = computed(
  () => recentExpanded.value && recentRows.value.length > RECENT_VISIBLE
);
// 与侧栏账号卡同一个口径：看有没有登录凭据，而不是 cookie 条数
const notLoggedIn = computed(() => !loggedIn.value);

/* —— 点击最近下载直接预览（与下载记录页同一个组件） —— */
const previewShow = ref(false);
const previewRow = ref(null);

function openRecent(row) {
  if (canPreview(row)) {
    previewRow.value = row;
    previewShow.value = true;
    return;
  }
  // 文件已不在时既不弹空预览，也不去打开外部程序；只有"类型不认识但文件在"
  // 才退回资源管理器。
  if (row?.file_exists !== false && row?.file_path) openPath(row.file_path);
}

const canStart = computed(() => url.value.trim().length > 0 && !busy.value);
const actionText = computed(() => info.value?.action || "开始下载");

/* 「只加入清单」：认出来是主播主页才给这个按钮（短链要等异步展开完才认得出来）。
   它是任务不是写库——内核也得开一次页面才知道昵称，所以同样受任务槽约束。 */
const canRegister = computed(() => !busy.value && info.value?.ok
  && info.value?.kind === "home");

async function registerOnly() {
  if (!canRegister.value) return;
  await run("author", info.value.url);
}

/** 输入即识别：先用本地规则给即时反馈，短链再异步让内核展开一次。 */
function onInput() {
  failure.value = null;
  info.value = recognize(url.value);
  clearTimeout(timer);
  const current = info.value;
  if (!current?.ok || current.kind !== "short") return;
  timer = setTimeout(async () => {
    const result = await resolveUrl(current.url);
    // 期间用户可能又改了输入，结果过期就丢掉
    if (!result.ok || recognize(url.value).url !== current.url) return;
    info.value = {
      ...current,
      kind: result.kind,
      label: result.label,
      url: result.url,
      mode: KIND_MODE[result.kind] || "",
      action: KIND_ACTION[result.kind] || "开始下载",
    };
  }, 500);
}

async function run(mode, target) {
  failure.value = null;
  busy.value = true;
  const result = await startTask(mode, target);
  busy.value = false;
  if (!result.ok) failure.value = diagnose(result.error);
  else url.value = "";
}

async function start() {
  if (!canStart.value) return;
  let current = info.value || recognize(url.value);
  if (!current.ok) {
    failure.value = { text: "没识别出抖音链接，检查一下粘贴的内容", action: "reinput",
                      actionLabel: "重新输入", raw: "" };
    return;
  }
  // 短链还没展开完就点了按钮：当场补一次，避免把短链当主页处理。
  // 这一步要联网跳一次（最多几秒），期间按钮转圈，否则点了像没反应。
  if (current.kind === "short") {
    busy.value = true;
    const resolved = await resolveUrl(current.url);
    busy.value = false;
    if (resolved.ok) {
      current = {
        ...current,
        kind: resolved.kind,
        url: resolved.url,
        mode: KIND_MODE[resolved.kind] || "",
      };
    }
  }
  // 这里**不能**兜底成 "single"：短链没展开成功时类型是 short，
  // 一旦默认走单条下载，主页链接就会被当成作品页去解析，报
  // "作品数据解析失败"，用户根本看不出是识别环节出错（2026-09-24 真机踩到）。
  if (!current.mode) {
    failure.value = {
      text: "这个短链没能展开，暂时判断不出是主页还是作品。请打开抖音重新复制一次链接，或改用完整链接。",
      action: "reinput",
      actionLabel: "重新输入",
      raw: "",
    };
    return;
  }
  await run(current.mode, current.url);
}

/** 失败条上的动作按钮：能就地解决的绝不把用户甩到别的页面。 */
function act() {
  const action = failure.value?.action;
  if (action === "login") {
    openBrowser(failure.value.raw.includes("验证") ? "captcha" : "login");
    failure.value = null;
  } else if (action === "retry") {
    start();
  } else if (action === "reinput") {
    url.value = "";
    info.value = null;
    failure.value = null;
  } else {
    failure.value = null;
  }
}

onMounted(() => {
  refreshRecent(RECENT_LIMIT);
});

onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <div class="home" data-page="home">
    <div class="stack">
      <!-- 未登录引导条：品牌色 10% 底 + 左侧竖条，不弹模态 -->
      <div v-if="notLoggedIn" class="login-bar" data-test="login-bar">
        <span class="login-bar-bar" />
        <AppIcon name="key" :size="14" />
        <span class="clip">还没登录抖音，采集需要登录状态</span>
        <n-button size="tiny" type="primary" ghost @click="openBrowser('login')">去登录</n-button>
      </div>

      <div class="input-row">
        <!-- 命令条的两层光：边框一圈慢变色，表面在指针经过时斜掠一道高光。
             都是覆盖层，不进 flex 流，也不接点击。 -->
        <GlowBorder :duration="11" :width="1" :opacity="0.32" />
        <SheenSweep :duration="4.2" :band="0.28" />
        <n-input
          v-model:value="url" size="large" clearable class="url-input"
          placeholder="粘贴作品或主播主页链接，也可以直接粘整段分享文案"
          data-test="home-url"
          @input="onInput"
          @keyup.enter="start"
        >
          <template #prefix>
            <AppIcon name="link" :size="16" />
          </template>
        </n-input>
        <n-button
          type="primary" size="large" :loading="busy" :disabled="!canStart"
          data-test="home-start" @click="start"
        >
          {{ actionText }}
        </n-button>
        <n-button
          v-if="canRegister" size="large" quaternary
          data-test="home-register" @click="registerOnly"
        >
          只加入清单
        </n-button>
      </div>

      <!-- 失败：一条窄条 + 一个就近动作，不用满屏红字 -->
      <div v-if="failure" class="failure" data-test="home-failure">
        <AppIcon name="warning" :size="14" />
        <span class="clip flex-1">{{ failure.text }}</span>
        <n-button v-if="failure.actionLabel" quaternary size="tiny" @click="act">
          {{ failure.actionLabel }}
        </n-button>
        <n-button quaternary size="tiny" @click="failure = null">
          <template #icon><AppIcon name="close" :size="12" /></template>
        </n-button>
      </div>

      <!-- 识别结果：只在粘贴后出现，告诉你这一按会下什么 -->
      <div
        v-else-if="info?.ok || info?.empty === false" class="recognized"
        data-test="home-recognized" :data-kind="info?.kind || ''"
      >
        <template v-if="info?.ok">
          <AppIcon
            :name="info.kind === 'video' ? 'play' : info.kind === 'collection' ? 'album' : 'home'"
            :size="13"
          />
          <span>已识别：{{ info.label }}</span>
          <span class="clip t-dim" :title="info.url">{{ info.url }}</span>
        </template>
        <template v-else>
          <AppIcon name="warning" :size="13" />
          <span>没识别出抖音链接</span>
        </template>
      </div>

      <!-- 最近下载：折叠式，默认 1 条，展开后限高 5 行可滚动。填空白 + 给安全感 -->
      <div v-if="hasRecent" class="recent" data-test="recent">
        <div class="recent-head">
          <span class="recent-title"><AppIcon name="download" :size="12" /> 最近下载</span>
          <n-button
            quaternary size="tiny" class="recent-toggle"
            data-test="recent-toggle" @click="recentExpanded = !recentExpanded"
          >
            {{ recentExpanded ? "收起" : `查看全部 ${data.recent.count} 条` }}
            <AppIcon :name="recentExpanded ? 'chevronDown' : 'chevronRight'" :size="12" />
          </n-button>
        </div>
        <div class="recent-list" :class="{ scrollable: recentScrollable }">
          <div
            v-for="row in recent" :key="row.id" class="recent-item"
            :title="row.file_path ? '点击预览' : ''"
            :data-media="row.media_type || ''"
            :data-file-exists="row.file_exists === false ? 'false' : 'true'"
            data-test="recent-item" @click="openRecent(row)"
          >
            <span class="recent-author clip">{{ row.author_name || "未知作者" }}</span>
            <span class="recent-dot" />
            <span class="recent-title-text clip">{{ row.title || mediaLabel(row) }}</span>
            <span class="recent-meta mono">{{ fmt.fmtBytes(row.file_size) }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 预览弹窗：与下载记录页共用 -->
    <MediaPreview v-model:show="previewShow" :row="previewRow" />
  </div>
</template>

<style scoped>
/*
  .home 在两层 flex 容器内，必须 min-h-0 否则窗口缩小时不肯塌。
  用 flex-col + items-center justify-center 替代 grid place-items，
  和父容器 flex 链更兼容。
*/
.home {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  min-height: 0;
  padding: var(--sp-xl);
}
.stack {
  width: 100%;
  max-width: 640px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  /* 略微高于视觉中心，像搜索框那样的位置 */
  margin-top: -8vh;
}
.input-row {
  position: relative;
  display: flex;
  gap: var(--sp-sm);
  flex-wrap: wrap;
  /* 原来输入框和按钮是直接摊在空场上的裸控件，四周什么都没有 ——
     首屏看着像"还没加载完"。收成一条命令条：加边框、加表面、加内边距，
     元素一个没多，只是把它们归成"这是一处操作台"。 */
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
}
/*
  输入框吃满剩余宽度，主按钮跟在同一行 —— 注释里那句「像搜索框那样的位置」
  说的是这种长相。不能靠默认值：Naive 的 n-input 是 width:100%，在
  flex-wrap 容器里换行是按各元素的假设宽度算的，它一个人就等于整行，
  按钮必然被挤到第二行左对齐（2026-10-04 的 docs/images/ui-home.png 就是这样）。
  改成按 240px 起算再伸缩：够宽就同排，窗口窄到放不下时仍旧换行。
*/
.url-input {
  flex: 1 1 240px;
  min-width: 0;
}
.recognized,
.failure {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-height: 20px;
  padding: 0 var(--sp-xs);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
}
.failure {
  color: var(--err);
}
/* —— 未登录引导条 —— */
.login-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: 8px 12px 8px 0;
  border-radius: var(--r-md);
  background: var(--brand-soft);
  color: var(--text-1);
  font-size: var(--fs-aux);
  overflow: hidden;
}
.login-bar-bar {
  width: 3px;
  align-self: stretch;
  background: var(--brand);
  flex: none;
}

/* —— 最近下载预览 —— */
.recent {
  margin-top: var(--sp-sm);
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-surface);
}
.recent-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--sp-xs);
}
.recent-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-note);
  color: var(--text-3);
  font-weight: 500;
}
.recent-toggle {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.recent-toggle:hover {
  color: var(--brand-text);
}
.recent-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
/* 展开后限高 5 行、多出来的在卡片里滚 —— 行数按 26px 行高 + 2px 间隙算，
   改行高时这个数字要跟着改，否则会露出半行 */
.recent-list.scrollable {
  max-height: calc(26px * 5 + 2px * 4);
  overflow-y: auto;
  padding-right: 2px;
}
.recent-item {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: 4px 6px;
  border-radius: var(--r-sm);
  font-size: var(--fs-aux);
  /* 行高写死 18px（= lh-aux）配合上面的 26px 行高算 5 行限高；
     不写的话行高由字体决定，"5 行"会露出半行 */
  line-height: var(--lh-aux);
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease);
}
.recent-item:hover {
  background: var(--bg-hover);
}
.recent-author {
  color: var(--text-2);
  max-width: 120px;
  flex: none;
}
.recent-dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--text-3);
  flex: none;
}
.recent-title-text {
  color: var(--text-1);
  flex: 1;
  min-width: 0;
}
.recent-meta {
  color: var(--text-3);
  flex: none;
  font-size: var(--fs-note);
}
</style>
