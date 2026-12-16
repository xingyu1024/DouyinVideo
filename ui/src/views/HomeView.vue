<script setup>
/**
 * 主页 —— 发射台。
 *
 * 只剩一行：粘贴链接、识别、发射。旧的"三段式"（命令带 + 状态带 + 封面带）
 * 于 2026-10-07 拆开了，两段各有更合适的去处：
 *
 *   · 状态带（三格 + 流水线）→ **顶栏**。那条线说的是"这台机器的通路通不通"，
 *     跟"当前在看哪一页"无关；塞在主页里，等于其余四页全都看不到它。
 *   · 封面带（刚刚下好）→ 独立的**媒体库**页。那面横带只显示最近 20 条，
 *     而"翻翻我下过什么"是个真实的浏览动作：它要分页、要按类型收窄、
 *     要在全屏下真的铺开。
 *
 * 为什么主页可以只有一行：这台界面的第一屏要回答的是"我要下什么"。
 * 库里有多少东西是媒体库的事，机器通不通是顶栏的事 —— 一屏只回答一个问题，
 * 比什么都放一点好读。空出来的地方交给背景层（静态网格 + 四周收暗）。
 *
 * 三条旧约定一条都没动：
 *   · 粘贴即识别、按钮文案跟着识别结果变、认出主播时多一个「只加入清单」；
 *   · 失败不弹满屏红字，是一条可关的窄条 + 一个就近动作；
 *   · **识别不出就停下提示，绝不兜底猜模式**（曾写 `mode || "single"`，
 *     把"识别失败"变成"必然失败的任务"）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { NButton, NInput } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import GlowingInput from "../components/inspira/GlowingInput.vue";
import QueueHint from "../components/QueueHint.vue";
import ShimmerButton from "../components/inspira/ShimmerButton.vue";
import {
  KIND_ACTION, KIND_MODE, diagnose, openBrowser, recognize, resolveUrl, session, startTask, task,
} from "../api";

const url = ref("");
const urlInput = ref(null);
const info = ref(null);
const failure = ref(null);
const busy = ref(false);
const dragging = ref(false);
let timer = null;

const canStart = computed(() => url.value.trim().length > 0 && !busy.value);
const actionText = computed(() => info.value?.action || "开始下载");

/* 「只加入清单」：认出来是主播主页才给这个按钮（短链要等异步展开完才认得出来）。
   它是任务不是写库——内核也得开一次页面才知道昵称，所以同样受任务槽约束。 */
const canRegister = computed(() => !busy.value && info.value?.ok
  && info.value?.kind === "home");

/** 本地引擎状态位：任务跑起来时切成「下载中 · N%」（原型同款，青色 live 点），
    没跑就只说引擎通没通。进度优先取当前这一步，其次取整批。 */
const engine = computed(() => {
  if (task.running) {
    const src = (task.step.total || 0) > 0 ? task.step : task.progress;
    const pct = (src.total || 0) > 0
      ? Math.min(100, Math.round((src.completed / src.total) * 100))
      : null;
    return { live: true, text: pct === null ? "下载中" : `下载中 · ${pct}%` };
  }
  return {
    live: false,
    text: session.connected ? "本地引擎 · 就绪" : "本地引擎 · 未连接",
  };
});

async function registerOnly() {
  if (!canRegister.value) return;
  await run("author", info.value.url);
}

/* —— 拖入链接：把浏览器/聊天窗口里拖过来的链接当成粘贴处理 ——
   只接文本/URI，不接文件（文件拖进来不启动任何外部程序）。 */
function hasTextPayload(event) {
  const types = Array.from(event.dataTransfer?.types || []);
  return types.includes("text/plain") || types.includes("text/uri-list");
}

function onDragOver(event) {
  if (!hasTextPayload(event)) return;
  event.preventDefault();
  if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
  dragging.value = true;
}

function onDragLeave(event) {
  // 只有真的离开整个发射台才收掉高亮（在子元素之间移动会反复触发 dragleave）
  if (!event.currentTarget.contains(event.relatedTarget)) dragging.value = false;
}

function onDrop(event) {
  event.preventDefault();
  dragging.value = false;
  const raw = event.dataTransfer?.getData("text/uri-list")
    || event.dataTransfer?.getData("text/plain")
    || "";
  const text = raw.split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line && !line.startsWith("#")) || "";
  if (!text) return;
  url.value = text;
  onInput();
  nextTick(() => urlInput.value?.focus());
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
  // 进主页就能直接粘贴 / 打字，不用先点一下输入框（发射台是这一页唯一要做的事）
  nextTick(() => urlInput.value?.focus());
});

onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <div
    class="home" data-page="home"
    @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop"
  >
    <div class="home-stack">
    <!-- margin:auto 而不是 justify-content:center —— 前者在内容比容器高时
         不会把上半截顶到滚动区外面去，窗口压到很矮也切不到输入框。 -->
    <section class="launcher" :class="{ 'is-drop': dragging }" data-test="home-command">
      <div class="hero">
        <div class="hero-mark"><AppIcon name="play" :size="20" /></div>
        <div class="hero-copy">
          <span class="hero-title">抖音作品下载器</span>
          <span class="hero-sub">粘贴作品或主播主页链接，一次收好</span>
        </div>
        <span class="engine-chip" :class="{ live: engine.live }" data-test="home-engine-chip">
          <i class="engine-dot" :class="{ on: session.connected, live: engine.live }" />
          {{ engine.text }}
        </span>
      </div>
      <!-- 融合式命令条：GlowingInput 是整条栏的外壳，内层那口内凹井就是「命令槽」。
           输入框铺在井里、红主按钮内嵌在右端——三者同高同圆角，不再像三个控件并排。
           追光（focus-within 才亮）与扫光都保留，只是从「各亮各的」收进同一条栏。 -->
      <GlowingInput class="cmd-bar">
        <div class="bar">
          <AppIcon name="link" :size="16" class="bar-icon" />
          <n-input
            ref="urlInput"
            v-model:value="url"
            :bordered="false"
            size="large"
            clearable
            placeholder="粘贴作品或主播主页链接，也可以直接粘整段分享文案"
            aria-label="抖音作品或主播主页链接"
            data-test="home-url"
            class="bar-input"
            @input="onInput"
            @keyup.enter="start"
          />
          <ShimmerButton
            class="bar-go"
            border-radius="var(--r-md)"
            background="linear-gradient(135deg, var(--brand-hover), var(--brand))"
            data-test="home-start"
            :disabled="!canStart"
            :loading="busy"
            @click="start"
          >
            {{ actionText }}
          </ShimmerButton>
        </div>
      </GlowingInput>

      <!-- 命令栏下方：左边是识别/失败反馈，右边是「只加入清单」动作，同一行各司其职。
           「只加入清单」从主按钮位降级为文字按钮，不再和「下载整页」抢同一排。 -->
      <div
        v-if="failure || info?.ok || info?.empty === false || canRegister"
        class="under-row"
      >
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

        <div v-else class="echo" aria-hidden="true" />

        <n-button
          v-if="canRegister"
          class="reg-btn"
          size="small"
          quaternary
          data-test="home-register"
          @click="registerOnly"
        >
          只加入清单
        </n-button>
      </div>

      <!-- 输入提示：支持的链接类型与粘贴快捷键，安静地放在命令条下面 -->
      <div class="bar-hints">
        <span class="hint-left"><i class="hint-dot" aria-hidden="true" />支持 作品链接 · 主播主页 · 合集 · 整段分享文案</span>
        <span class="hint-kbd">Ctrl + V 直接粘贴</span>
      </div>

      <!-- 事前排队预告：与主页清单共用 QueueHint，点「开始下载」之前就能看见。
           单独占一行而不是挤进 .under-row —— 那一行左边要留给「已识别：X」，
           抢掉它用户就看不见自己粘的是什么了。 -->
      <QueueHint v-if="task.running" data-test="home-queue-hint" />
    </section>

    <p class="home-foot">所有作品只保存在本地 · 自动识别链接类型 · 自动去重</p>
    </div>
  </div>
</template>

<style scoped>
/*
  发射台：整块内容在窗口里居中。
  .home 在两层 flex 容器内，必须 min-h-0 否则窗口缩小时不肯塌。
*/
.home {
  display: flex;
  height: 100%;
  min-height: 0;
  padding: 28px 30px;
  overflow-y: auto;
}
.home-stack {
  position: relative;
  width: 100%;
  max-width: 700px;
  margin: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
/* 上下都 auto = 垂直水平同时居中；内容比窗口高时它退化成"从顶部开始排"，
   不会像 justify-content:center 那样把第一行顶到滚动区上面。
   融合式命令条把层级反过来讲：发射台本身是「抬起面板」（玻璃面 + 顶部内高光），
   命令栏才是「内凹井」——井嵌在面板里，比原来"井里再套一口浅井"读得清。 */
.launcher {
  position: relative;
  width: 100%;
  padding: 24px 26px 22px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-lg);
  border: 1px solid color-mix(in srgb, var(--brand) 26%, var(--line-strong));
  border-radius: calc(var(--r-lg) + 2px);
  background: var(--glass);
  background-color: var(--surface-glass);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
  box-shadow:
    inset 0 1px 0 var(--edge-top),
    var(--panel-shadow),
    0 0 80px color-mix(in srgb, var(--brand) 10%, transparent);
  overflow: hidden;
}
/* 一圈很淡的品牌红 → 辅助青描边：只做边，不往卡片里漏色。 */
.launcher::before {
  content: "";
  position: absolute;
  inset: 0;
  border-radius: inherit;
  padding: 1px;
  background: linear-gradient(
    118deg,
    color-mix(in srgb, var(--brand) 55%, transparent),
    transparent 36%,
    transparent 66%,
    color-mix(in srgb, var(--alt) 32%, transparent)
  );
  -webkit-mask:
    linear-gradient(var(--on-brand) 0 0) content-box,
    linear-gradient(var(--on-brand) 0 0);
  -webkit-mask-composite: xor;
  mask-composite: exclude;
  pointer-events: none;
}
.launcher > * {
  position: relative;
  z-index: 1;
}
.hero {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}
.hero-mark {
  width: 48px;
  height: 48px;
  flex: none;
  display: grid;
  place-items: center;
  border-radius: 14px;
  color: var(--on-brand);
  background: linear-gradient(140deg, var(--brand-hover), var(--brand-active) 72%);
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--on-brand) 30%, transparent),
    0 10px 24px -8px var(--glow-brand);
}
.hero-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.hero-title {
  font-size: var(--fs-h3);
  line-height: var(--lh-h3);
  font-weight: var(--fw-semibold);
  color: var(--text-1);
  letter-spacing: 0.01em;
}
.hero-sub {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
}
.engine-chip {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 9px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  background: color-mix(in srgb, var(--bg-surface) 55%, transparent);
  color: var(--text-2);
  font-size: var(--fs-note);
  line-height: 1;
  white-space: nowrap;
}
.engine-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-3);
  flex: none;
}
.engine-dot.on {
  background: var(--ok);
  box-shadow: 0 0 0 3px var(--ok-soft);
}
/* 跑起来时：胶囊切品牌浅底，点换成辅助青（与顶栏状态灯同一套语言）。
   常驻动画预算已满（走带条 + 流水线），这里只换色不呼吸。 */
.engine-chip.live {
  border-color: color-mix(in srgb, var(--brand) 32%, transparent);
  background: var(--brand-soft);
  color: var(--brand-text);
}
.engine-dot.live {
  background: var(--alt);
  box-shadow: 0 0 0 3px var(--alt-soft);
}
.launcher.is-drop {
  border-color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand-soft), 0 0 24px var(--glow-brand);
}
/* 命令栏独占一行、宽度铺满（column flex 默认 stretch），所以这里**不能**给
   flex: 1 1 <basis>——那是纵向主轴，basis 会变成高度把栏拉成 320px 高。
   :deep 把 GlowingInput 的内层从 --input-bg 改判成井色 + 井口内阴影，
   于是红按钮内嵌在井里，靠材质落差而不是靠发光讲层级。 */
.cmd-bar {
  flex: none;
  min-width: 0;
}
.cmd-bar :deep(.glowing-inner) {
  background: var(--bg-well);
  box-shadow:
    inset 0 2px 8px var(--well-depth),
    0 1px 0 var(--edge-top);
}
.bar {
  display: flex;
  align-items: center;
  gap: var(--sp-md);
  height: 58px;
  padding: 0 6px 0 var(--sp-lg);
}
.bar-input :deep(.n-input__input-el),
.bar-input :deep(.n-input__placeholder) {
  font-size: var(--fs-h3);
}
.bar-icon {
  flex: none;
  color: var(--text-2);
}
.bar-input {
  flex: 1;
  min-width: 0;
}
.bar-input :deep(.n-input) {
  background: transparent;
}
/* 内嵌主按钮从令牌的 28px 抬到 38px，跟 large 输入框同基线；
   上下各留 5px 缝到井口，就是"嵌进去"而不是"贴在旁边"。 */
.cmd-bar :deep(.shimmer-btn) {
  height: 46px;
  padding: 0 var(--sp-xl);
}
.cmd-bar :deep(.shimmer-btn:not(.is-inert)) {
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--on-brand) 30%, transparent),
    0 8px 22px color-mix(in srgb, var(--brand) 34%, transparent);
}
/* 命令栏下方那一行：左侧识别/失败反馈吃满剩余宽度，右侧「只加入清单」贴右。 */
.under-row {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-height: 20px;
}
.echo {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: 1;
  min-width: 0;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
}
.is-failure {
  color: var(--err);
}
/* 识别行：标签「已识别：X」不许换行，长 URL 那一截吃掉剩余宽度并省略号截断。
   否则右侧「只加入清单」一挤，标签就被压成两行。 */
.echo > span:not(.clip) {
  flex: none;
  white-space: nowrap;
}
.echo > .clip {
  flex: 1 1 auto;
  min-width: 0;
}
.reg-btn {
  flex: none;
}
.bar-hints {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
  min-width: 0;
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
.hint-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hint-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--alt);
  box-shadow: 0 0 8px var(--glow-alt);
  flex: none;
}
.hint-kbd {
  flex: none;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: color-mix(in srgb, var(--bg-surface) 55%, transparent);
  color: var(--text-2);
  font-family: var(--font-display);
  font-size: var(--fs-note);
  line-height: 1.4;
  white-space: nowrap;
}
.home-foot {
  position: absolute;
  left: 0;
  right: 0;
  top: calc(100% + 14px);
  margin: 0;
  text-align: center;
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
@media (max-width: 720px) {
  .home {
    padding: 20px 16px;
  }
  .launcher {
    padding: 20px 16px 18px;
  }
  .engine-chip {
    display: none;
  }
  .bar-hints {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }
  .home-foot {
    position: static;
  }
}
</style>
