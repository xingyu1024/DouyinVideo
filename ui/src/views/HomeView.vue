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
import { computed, onBeforeUnmount, ref } from "vue";
import { NButton, NInput } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import GlowingInput from "../components/inspira/GlowingInput.vue";
import QueueHint from "../components/QueueHint.vue";
import ShimmerButton from "../components/inspira/ShimmerButton.vue";
import {
  KIND_ACTION, KIND_MODE, diagnose, openBrowser, recognize, resolveUrl, startTask, task,
} from "../api";

const url = ref("");
const info = ref(null);
const failure = ref(null);
const busy = ref(false);
let timer = null;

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

onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <div class="home" data-page="home">
    <!-- margin:auto 而不是 justify-content:center —— 前者在内容比容器高时
         不会把上半截顶到滚动区外面去，窗口压到很矮也切不到输入框。 -->
    <section class="launcher" data-test="home-command">
      <div class="hero" aria-hidden="true">
        <div class="hero-mark"><AppIcon name="play" :size="20" /></div>
        <div class="hero-copy">
          <span class="hero-title">抖音作品下载器</span>
          <span class="hero-sub">粘贴作品或主播主页链接，一次收好</span>
        </div>
      </div>
      <!-- 融合式命令条：GlowingInput 是整条栏的外壳，内层那口内凹井就是「命令槽」。
           输入框铺在井里、红主按钮内嵌在右端——三者同高同圆角，不再像三个控件并排。
           追光（focus-within 才亮）与扫光都保留，只是从「各亮各的」收进同一条栏。 -->
      <GlowingInput class="cmd-bar">
        <div class="bar">
          <AppIcon name="link" :size="16" class="bar-icon" />
          <n-input
            v-model:value="url"
            :bordered="false"
            size="large"
            clearable
            placeholder="粘贴作品或主播主页链接，也可以直接粘整段分享文案"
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

      <!-- 事前排队预告：与主页清单共用 QueueHint，点「开始下载」之前就能看见。
           单独占一行而不是挤进 .under-row —— 那一行左边要留给「已识别：X」，
           抢掉它用户就看不见自己粘的是什么了。 -->
      <QueueHint v-if="task.running" data-test="home-queue-hint" />
    </section>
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
  padding: var(--sp-xl);
  overflow-y: auto;
}
/* 上下都 auto = 垂直水平同时居中；内容比窗口高时它退化成"从顶部开始排"，
   不会像 justify-content:center 那样把第一行顶到滚动区上面。
   融合式命令条把层级反过来讲：发射台本身是「抬起面板」（bg-surface + 顶部内高光），
   命令栏才是「内凹井」——井嵌在面板里，比原来"井里再套一口浅井"读得清。 */
.launcher {
  position: relative;
  width: 100%;
  max-width: 700px;
  margin: auto;
  padding: 28px var(--sp-xl) var(--sp-xl);
  display: flex;
  flex-direction: column;
  gap: var(--sp-lg);
  background:
    linear-gradient(
      152deg,
      color-mix(in srgb, var(--bg-elevated) 92%, var(--brand) 8%) 0%,
      var(--bg-surface) 58%
    );
  border: 1px solid color-mix(in srgb, var(--line-strong) 76%, var(--brand) 24%);
  border-radius: calc(var(--r-lg) + 4px);
  box-shadow:
    inset 0 1px 0 var(--edge-top),
    var(--panel-shadow),
    0 0 90px color-mix(in srgb, var(--brand) 9%, transparent);
  overflow: hidden;
}
.launcher::before {
  content: "";
  position: absolute;
  inset: 0 34px auto;
  height: 1px;
  background: linear-gradient(
    90deg,
    transparent,
    color-mix(in srgb, var(--brand) 72%, transparent),
    transparent
  );
  pointer-events: none;
}
.hero {
  display: flex;
  align-items: center;
  gap: var(--sp-md);
  min-width: 0;
}
.hero-mark {
  width: 44px;
  height: 44px;
  flex: none;
  display: grid;
  place-items: center;
  border-radius: calc(var(--r-md) + 4px);
  color: var(--on-brand);
  background: linear-gradient(135deg, var(--brand-hover), var(--brand-active));
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--on-brand) 30%, transparent),
    0 10px 28px color-mix(in srgb, var(--brand) 36%, transparent);
}
.hero-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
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
</style>
