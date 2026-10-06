<script setup>
/**
 * 主页 —— 打开软件的第一屏，播控台的**主控段**。
 *
 * 三段读法从上到下是「要做什么 → 机器现在什么状态 → 刚刚做完了什么」：
 *   ① 命令带   粘贴链接、识别、发射。输入框套 `GlowingInput`（聚焦才亮的那圈边
 *              = 键盘在这儿），主按钮是 `ShimmerButton`（悬停才扫的那道光 = 主操作）。
 *   ② 状态三格 内核 / 浏览器接管 / 登录态。这三样以前藏在标题栏的小字里，
 *              是"排查时才看"的东西；它们其实决定"这一按到底会不会动"，
 *              所以抬到一级。下面那条流水线把任务真实的四步走画出来，
 *              跑起来时只有一道束流（`AnimatedBeam`）骑在当前那一段上。
 *   ③ 封面横带 刚刚下好的作品，本地文件直接出画面。
 *
 * 旧口径是"字面极简：除输入框与开始按钮外不允许有任何元素"，2026-10-06 用户
 * 批准推翻（`docs/UI重构方案.md` 决策点 2、D98）。三条留下的旧约定：
 *   · 粘贴即识别、按钮文案跟着识别结果变、认出主播时多一个「只加入清单」；
 *   · 失败不弹满屏红字，是一条可关的窄条 + 一个就近动作；
 *   · 「我的喜欢 / 我的收藏」两个免链接入口已撤（2026-09-25），不要加回来。
 *
 * 流水线只有**一道**束流，不是一个预算宽松的装饰：常驻动画的数量见
 * `docs/UI重构方案.md` §6.3，运行前 0 个、运行中走带条 1 + 流水线 1。
 * 所以 `leg` 只会挑当前那一段画，段与段之间靠节点自身的亮起来表"已经走过"。
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { NButton, NInput } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaPreview from "../components/MediaPreview.vue";
import AnimatedBeam from "../components/inspira/AnimatedBeam.vue";
import AnimatedTooltip from "../components/inspira/AnimatedTooltip.vue";
import GlowingInput from "../components/inspira/GlowingInput.vue";
import ShimmerButton from "../components/inspira/ShimmerButton.vue";
import Sparkles from "../components/inspira/Sparkles.vue";
import { canPreview, mediaLabel, previewTag } from "../utils/media";
import {
  KIND_ACTION, KIND_MODE, RECENT_LIMIT, browser, data, diagnose, fmt, loggedIn,
  mediaSrc, openBrowser, openPath, recognize, resolveUrl, session, startTask, task, refreshRecent,
} from "../api";

const router = useRouter();

const url = ref("");
const info = ref(null);
const failure = ref(null);
const busy = ref(false);
let timer = null;

/* —— 状态三格：决定"这一按到底会不会动"的三件事 —— */
const nickname = computed(() => session.health.account?.nickname || "");
const cookieCount = computed(() => session.health.cookies || 0);

const cells = computed(() => [
  {
    key: "kernel",
    label: "内核",
    icon: "server",
    tone: session.connected ? "ok" : "err",
    value: session.connected ? "在线" : "未连接",
    note: session.system.version ? `v${session.system.version}` : "等待握手",
    action: "",
  },
  {
    key: "browser",
    label: "浏览器接管",
    icon: "globe",
    tone: browser.attached ? "ok" : "idle",
    value: browser.attached ? "已接管" : "未接管",
    note: browser.attached ? "可以驱动页面" : "采集时才接管",
    action: "",
  },
  {
    key: "login",
    label: "登录态",
    icon: "key",
    tone: loggedIn.value ? "ok" : "warn",
    // 与侧栏账号卡同一个口径：看有没有登录凭据，而不是 cookie 条数
    value: loggedIn.value ? nickname.value || "已登录" : "未登录",
    note: loggedIn.value ? `已存 ${cookieCount.value} 条 Cookie` : "采集需要登录",
    action: loggedIn.value ? "" : "去登录",
  },
]);

/* —— 流水线：链接 → 内核 → 浏览器 → 落盘 ——
   四个节点恒在（它们说的是这台机器的通路，不是当前有没有任务），
   束流只在 running 时出现，并且只画当前那一段。 */
const NODES = [
  { key: "link", label: "链接", icon: "link" },
  { key: "kernel", label: "内核", icon: "server" },
  { key: "browser", label: "浏览器", icon: "globe" },
  { key: "disk", label: "落盘", icon: "save" },
];

const pipeRef = ref(null);
const nodeEls = ref([]);
function setNodeEl(index, el) {
  nodeEls.value[index] = el;
}

/** 束流当前骑在哪一段（0=链接→内核，1=内核→浏览器，2=浏览器→落盘）；-1 = 没在跑。 */
const leg = computed(() => {
  if (!task.running) return -1;
  const state = task.state;
  if (state === "downloading") return 2;
  if (["collecting", "waiting_login", "waiting_captcha"].includes(state)) return 1;
  return 0;
});

const beamFrom = computed(() => (leg.value >= 0 ? nodeEls.value[leg.value] : null));
const beamTo = computed(() => (leg.value >= 0 ? nodeEls.value[leg.value + 1] : null));

function nodeClass(index) {
  if (leg.value < 0) return "idle";
  if (index === leg.value || index === leg.value + 1) return "now";
  return index < leg.value ? "passed" : "next";
}

/* —— 封面横带 ——
   数据走独立的 recent store：不能借 records 的分页状态（会把记录页的每页条数
   一起改掉），也不能借它的行（记录页翻到哪页这里就该跟哪页）。
   横带画的就是 store 里那几条，**不再自己切一刀**：取多少条由 `RECENT_LIMIT`
   单源决定（20）—— 任务结束后的自动刷新也用它，两边各写一个数字的话，
   那边用默认的 3 条就会把横带截短。 */
const recentRows = computed(() => data.recent.rows || []);
const hasRecent = computed(() => recentRows.value.length > 0);
const tiles = computed(() => recentRows.value);

/** 这一格拿什么出画面：视频抽首帧、图片直接来，音频和不认识的类型只有图标。 */
function thumbOf(row) {
  if (row?.file_exists === false) return "";
  const tag = previewTag(row);
  return tag === "video" || tag === "img" ? mediaSrc(row) : "";
}

function captionOf(row) {
  const parts = [row.author_name || "未知作者"];
  if (row.file_size) parts.push(fmt.fmtBytes(row.file_size));
  parts.push(mediaLabel(row));
  if (row.file_exists === false) parts.push("文件已不在磁盘上");
  return parts.filter(Boolean).join(" · ");
}

/** 悬停浮卡之外的原生提示：文件不在时要说清"点了不会预览"，别让人以为预览坏了。 */
function tileHint(row) {
  if (row?.file_exists === false) return "文件已不在磁盘上（可能被移动或删除）";
  return row?.file_path ? "点击预览" : "";
}

/* —— 点击直接预览（与下载记录页同一个组件） —— */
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
    <!-- ① 命令带：粘贴 → 识别 → 发射 -->
    <section class="band band-command" data-test="home-command">
      <div class="cmd-row">
        <GlowingInput class="cmd-input">
          <n-input
            v-model:value="url"
            :bordered="false"
            size="large"
            clearable
            placeholder="粘贴作品或主播主页链接，也可以直接粘整段分享文案"
            data-test="home-url"
            @input="onInput"
            @keyup.enter="start"
          >
            <template #prefix>
              <AppIcon name="link" :size="16" />
            </template>
          </n-input>
        </GlowingInput>
        <ShimmerButton data-test="home-start" :disabled="!canStart" :loading="busy" @click="start">
          {{ actionText }}
        </ShimmerButton>
        <n-button
          v-if="canRegister"
          size="large"
          quaternary
          data-test="home-register"
          @click="registerOnly"
        >
          只加入清单
        </n-button>
      </div>

      <!-- 失败：一条窄条 + 一个就近动作，不用满屏红字 -->
      <div v-if="failure" class="echo is-failure" data-test="home-failure">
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
        v-else-if="info?.ok || info?.empty === false"
        class="echo"
        data-test="home-recognized"
        :data-kind="info?.kind || ''"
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
    </section>

    <!-- ② 状态三格 + 流水线 -->
    <section class="band band-status" data-test="home-status">
      <div class="cells">
        <div
          v-for="cell in cells"
          :key="cell.key"
          class="cell"
          :class="`tone-${cell.tone}`"
          :data-test="`home-cell-${cell.key}`"
        >
          <span class="cell-lbl lbl">
            <AppIcon :name="cell.icon" :size="12" />
            {{ cell.label }}
          </span>
          <span class="cell-value clip">{{ cell.value }}</span>
          <span class="cell-note clip">
            {{ cell.note }}
            <n-button
              v-if="cell.action"
              text
              size="tiny"
              class="cell-action"
              :data-test="`home-${cell.key}-action`"
              @click="openBrowser(cell.key === 'login' ? 'login' : 'manual')"
            >
              {{ cell.action }}
            </n-button>
          </span>
        </div>
      </div>

      <div ref="pipeRef" class="pipeline" data-test="home-pipeline" :data-leg="leg">
        <AnimatedBeam
          v-if="leg >= 0 && beamFrom && beamTo"
          :key="leg"
          :container-ref="pipeRef"
          :from-ref="beamFrom"
          :to-ref="beamTo"
          :duration="2.6"
          :path-width="2"
          :path-opacity="0.5"
        />
        <div
          v-for="(node, index) in NODES"
          :key="node.key"
          :ref="(el) => setNodeEl(index, el)"
          class="node"
          :class="nodeClass(index)"
          :data-test="`home-node-${node.key}`"
        >
          <span class="node-dot" />
          <AppIcon :name="node.icon" :size="14" />
          <span class="node-label">{{ node.label }}</span>
        </div>
      </div>
    </section>

    <!-- ③ 封面横带 / 空态 -->
    <section class="band band-strip" :class="{ 'is-empty': !hasRecent }" data-test="home-strip">
      <div class="strip-head">
        <span class="lbl">刚刚下好</span>
        <n-button
          v-if="hasRecent"
          text
          size="tiny"
          class="strip-all"
          data-test="recent-all"
          @click="router.push({ name: 'records' })"
        >
          查看全部 {{ data.recent.count }} 条
          <AppIcon name="chevronRight" :size="12" />
        </n-button>
      </div>

      <!-- 库里一条都没有：一句引导 + 一次极淡的星尘（放完自己停，不是常驻粒子） -->
      <div v-if="!hasRecent" class="strip-empty">
        <Sparkles />
        <AppIcon name="download" :size="22" class="empty-icon" />
        <p class="empty-text">还没有作品落盘。把抖音链接粘到上面那条，剩下的交给这台机器。</p>
        <n-button v-if="!loggedIn" size="small" secondary type="primary" @click="openBrowser('login')">
          打开内嵌浏览器登录
        </n-button>
      </div>

      <div v-else class="strip-grid">
        <AnimatedTooltip
          v-for="row in tiles"
          :key="row.id"
          class="tile-host"
          :label="row.title || mediaLabel(row)"
          :caption="captionOf(row)"
        >
          <div
            class="tile"
            :class="{ 'is-missing': row.file_exists === false }"
            :title="tileHint(row)"
            :data-media="row.media_type || ''"
            :data-file-exists="row.file_exists === false ? 'false' : 'true'"
            data-test="recent-item"
            @click="openRecent(row)"
          >
            <video
              v-if="thumbOf(row) && previewTag(row) === 'video'"
              :src="thumbOf(row)"
              class="tile-media"
              preload="metadata"
              muted
              playsinline
            />
            <img
              v-else-if="thumbOf(row)"
              :src="thumbOf(row)"
              class="tile-media"
              alt=""
              loading="lazy"
            />
            <!-- 文件不在时也是一枚安静的文件夹，不是一屏小红三角：
                 整条横带都缺失时（数据根搬过家）三角会铺满一屏，读起来像界面坏了。
                 缺失这件事由虚线边框 + 灰角标 + 悬停浮卡副行说清。 -->
            <div v-else class="tile-fallback">
              <AppIcon name="folder" :size="18" />
            </div>
            <span class="tile-tag num">
              {{ mediaLabel(row, "作品") }}
              <template v-if="row.file_exists === false">· 不在</template>
            </span>
          </div>
        </AnimatedTooltip>
      </div>
    </section>

    <!-- 预览弹窗：与下载记录页共用 -->
    <MediaPreview v-model:show="previewShow" :row="previewRow" />
  </div>
</template>

<style scoped>
/*
  三段从窗口顶部往下排，横带吃掉剩余高度。
  .home 在两层 flex 容器内，必须 min-h-0 否则窗口缩小时不肯塌。
*/
.home {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  align-content: start;
  gap: var(--sp-lg);
  height: 100%;
  min-height: 0;
  padding: var(--sp-xl);
  overflow-y: auto;
}
.band {
  width: 100%;
  max-width: 1180px;
  margin-inline: auto;
}

/* --------------------------------------------------------------- ① 命令带 */
.band-command {
  padding: var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-well);
  /* 输入区是这一版第一次用"内凹"：井口那道内阴影让它读成嵌进面板，
     而不是浮在面板上（材质四档见 theme/tokens.js）*/
  box-shadow: inset 0 2px 6px var(--well-depth);
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}
.cmd-row {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex-wrap: wrap;
}
/*
  输入框吃满剩余宽度，主按钮跟在同一行。不能靠默认值：Naive 的 n-input 是
  width:100%，在 flex-wrap 容器里换行按各元素的假设宽度算，它一个人就等于
  整行，按钮必然被挤到第二行左对齐（2026-10-04 的 docs/images/ui-home.png）。
  按 240px 起算再伸缩：够宽就同排，窄到放不下时仍旧换行。
*/
.cmd-input {
  flex: 1 1 240px;
  min-width: 0;
  border-radius: var(--r-lg);
}
.cmd-input :deep(.n-input) {
  background: transparent;
}
.echo {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-height: 20px;
  padding: 0 var(--sp-xs);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
}
.is-failure {
  color: var(--err);
}

/* ------------------------------------------------------------ ② 状态与流水线 */
.band-status {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  padding: var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
  box-shadow: inset 0 1px 0 var(--edge-top);
}
.cells {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-sm);
}
.cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: var(--sp-sm) var(--sp-md);
  border-radius: var(--r-md);
  background: var(--bg-well);
  box-shadow: inset 0 1px 3px var(--well-depth);
}
.cell-lbl {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
.cell-value {
  font-size: var(--fs-h3);
  line-height: var(--lh-h3);
  font-weight: var(--fw-medium);
  color: var(--text-1);
}
.cell-note {
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-3);
}
.cell-action {
  margin-left: 6px;
  color: var(--brand-text);
}
/* 三格只表"通不通"：通是功能绿，不通才用会刺眼的颜色，没发生是中性 */
.tone-ok .cell-lbl {
  color: var(--ok);
}
.tone-err .cell-lbl {
  color: var(--err);
}
.tone-warn .cell-lbl {
  color: var(--warn);
}
.tone-idle .cell-lbl {
  color: var(--text-3);
}

.pipeline {
  position: relative;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  align-items: center;
  gap: var(--sp-sm);
  padding: var(--sp-sm) var(--sp-xs) 0;
}
.node {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-width: 0;
  color: var(--text-3);
  font-size: var(--fs-aux);
  transition: color var(--mo-normal) var(--ease);
}
.node-label {
  font-family: var(--font-display);
  letter-spacing: var(--track-label);
  text-transform: uppercase;
  font-size: var(--fs-note);
  white-space: nowrap;
}
.node-dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--fill-soft);
  transition: background var(--mo-normal) var(--ease), box-shadow var(--mo-normal) var(--ease);
}
/* 正在走的那一段：两端点亮。辅助青只在这里出现（它恒表"正在运行"）。 */
.node.now {
  color: var(--text-1);
}
.node.now .node-dot {
  background: var(--alt);
  box-shadow: 0 0 0 3px var(--alt-soft);
}
.node.passed {
  color: var(--text-2);
}
.node.passed .node-dot {
  background: var(--line-strong);
}

/* ------------------------------------------------------------- ③ 封面横带 */
.band-strip {
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
  min-height: 0;
}
.strip-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 var(--sp-xs);
}
.strip-all {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.strip-all:hover {
  color: var(--brand-text);
}
.strip-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  /* 行高跟着带子的高度走：30% 让三行刚好铺满，上下限兜住"只有一两行"和
     "窗口很高"两种极端（否则三枚封面会被 1fr 拉成三条竖幅）。 */
  grid-auto-rows: clamp(112px, 30%, 190px);
  align-content: safe center;
  gap: var(--sp-sm);
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
}
.tile-host {
  border-radius: var(--r-md);
  height: 100%;
}
.tile {
  position: relative;
  height: 100%;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--media-bg);
  cursor: pointer;
  transition: transform var(--mo-fast) var(--ease), border-color var(--mo-fast) var(--ease);
}
.tile:hover {
  border-color: var(--line-strong);
  transform: scale(1.03);
}
.tile-media {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.tile-fallback {
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  color: var(--text-3);
  background: var(--fill-soft);
}
.is-missing .tile-tag {
  color: var(--text-3);
}
/* 文件不在 = 虚线边 + 灰角标，不是一片会刺眼的黄。
   数据根搬过一次家时这里会整条全缺，二十枚 warn 读起来像界面在报警；
   "不在"这件事由虚线、悬停浮卡和 title 说清就够了。 */
.is-missing {
  border-style: dashed;
}
.tile-tag {
  position: absolute;
  right: 6px;
  bottom: 6px;
  padding: 1px 6px;
  border-radius: var(--r-pill);
  background: var(--scrim);
  color: var(--text-1);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}

/* 空库那一格不铺一整屏黑：井底 + 一句引导 + 一次撒完就停的星尘 */
.strip-empty {
  position: relative;
  isolation: isolate;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-sm);
  min-height: 180px;
  flex: 1 1 auto;
  padding: var(--sp-2xl);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-well);
  box-shadow: inset 0 2px 6px var(--well-depth);
  text-align: center;
}
.empty-icon {
  color: var(--text-3);
}
.empty-text {
  margin: 0;
  max-width: 42ch;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
}

@media (max-width: 900px) {
  .cells {
    grid-template-columns: minmax(0, 1fr);
  }
  .pipeline {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: var(--sp-md);
  }
}
</style>
