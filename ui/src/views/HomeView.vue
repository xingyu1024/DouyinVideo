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
import ShimmerButton from "../components/inspira/ShimmerButton.vue";
import {
  KIND_ACTION, KIND_MODE, diagnose, openBrowser, recognize, resolveUrl, startTask,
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
   不会像 justify-content:center 那样把第一行顶到滚动区上面。 */
.launcher {
  width: 100%;
  max-width: 680px;
  margin: auto;
  padding: var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-well);
  /* 输入区是「井」那一档：井口内阴影让它读成嵌进面板，而不是浮在面板上
     （材质四档见 docs/DESIGN.md §2）*/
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
</style>
