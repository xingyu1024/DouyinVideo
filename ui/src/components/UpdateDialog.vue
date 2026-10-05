<script setup>
/**
 * 更新弹框 —— 确认、进度、重启都在这一个框里走完。
 *
 * 以前安装版是 `autoDownload = true`：发现新版就直接下，下完弹一个原生
 * 「立即重启 / 稍后」。用户从头到尾没有说"不"的机会，也看不见下到哪了。
 * 现在主进程一律不自动下载，检查出新版只推一个 `available` 事件过来，
 * 由这个框问一句；点了「立即更新」才开始下，进度实时刷，随时能取消。
 *
 * 状态全部来自 stores/update.js（主进程推送），这里不自己存一份 ——
 * 否则设置页那块面板和这个框会各说各话。
 */
import { computed, onBeforeUnmount, watch } from "vue";
import { NButton, NModal, NProgress } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import {
  acting,
  canCheck,
  canDownload,
  checking,
  closeUpdateDialog,
  dialogOpen,
  downloading,
  installUpdateNow,
  popOverlay,
  progressText,
  pushOverlay,
  ready,
  runUpdateCheck,
  startUpdate,
  cancelUpdateDownload,
  update,
} from "../api";

/** 卡片宽度内联给：teleport 到 body 后 scoped 样式选不中（见 AuthorAddDialog）。 */
const cardStyle = { width: "var(--dialog-w)", maxWidth: "var(--dialog-max-vw)" };

watch(dialogOpen, (open) => {
  if (open) pushOverlay();
  else popOverlay();
});

// 弹框还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => { if (dialogOpen.value) popOverlay(); });

/** 每个状态一个图标 + 一种语义色，让人扫一眼就知道现在在哪个阶段。 */
const head = computed(() => {
  const state = update.state;
  if (checking.value || state === "checking") return { icon: "refresh", tone: "info", text: "检查更新" };
  if (state === "downloading") return { icon: "download", tone: "info", text: "正在下载更新" };
  if (state === "downloaded") return { icon: "check", tone: "ok", text: "更新已就绪" };
  if (state === "available") return { icon: "download", tone: "brand", text: update.title || "发现新版本" };
  if (state === "latest") return { icon: "check", tone: "ok", text: "已是最新版本" };
  if (state === "error") return { icon: "warning", tone: "err", text: "更新没跑成" };
  return { icon: "info", tone: "mute", text: "软件更新" };
});

/** 状态说明。主进程给的 message 优先，没有就用一句兜底的话。 */
const detail = computed(() => {
  if (update.message) return update.message;
  if (update.state === "available") return `发现新版本 ${update.latestVersion}。`;
  return update.hint || "暂无更新状态。";
});

const versionLine = computed(() => {
  if (!update.latestVersion || update.latestVersion === update.version) return "";
  return `${update.version || "—"} → ${update.latestVersion}`;
});

const sizeLine = computed(() => {
  if (!downloading.value || !update.total) return "";
  const mb = (n) => (n / 1048576).toFixed(1);
  return `${mb(update.transferred)} / ${mb(update.total)} MB`;
});

/**
 * 下载中允许收起弹框 —— 关掉只是不看，主进程照样在下，侧栏那颗灯是回路。
 * 真要把下载掐掉得点「取消下载」，两件事不能混成一个按钮。
 */
const laterLabel = computed(() => {
  if (downloading.value) return "收起";
  if (ready.value || update.state === "available") return "稍后";
  return "关闭";
});

function close() {
  closeUpdateDialog();
}

async function onPrimary() {
  if (ready.value) {
    await installUpdateNow();
    return;
  }
  if (canDownload.value) await startUpdate();
}
</script>

<template>
  <n-modal
    :show="dialogOpen" preset="card" :style="cardStyle" :bordered="false"
    :mask-closable="false" data-test="update-modal"
    @update:show="(value) => { if (!value) close(); }"
  >
    <template #header>
      <div class="flex items-center gap-2">
        <AppIcon :name="head.icon" :size="16" :class="`tone-${head.tone}`" />
        <span data-test="update-title">{{ head.text }}</span>
      </div>
    </template>

    <div class="body" data-test="update-body">
      <p class="t-body detail" data-test="update-detail">{{ detail }}</p>

      <div v-if="versionLine" class="t-aux t-dim versions" data-test="update-versions">
        当前 {{ versionLine }}
      </div>

      <template v-if="downloading">
        <div class="track">
          <n-progress
            type="line" :percentage="update.percent" :show-indicator="false"
            :height="6" :border-radius="3" processing
          />
        </div>
        <div class="flex items-center justify-between gap-2">
          <span class="mono t-aux" data-test="update-percent">{{ update.percent }}%</span>
          <span class="mono t-aux t-dim" data-test="update-speed">{{ progressText }}</span>
        </div>
        <div v-if="sizeLine" class="t-note t-dim mono" data-test="update-size">{{ sizeLine }}</div>
      </template>

      <n-progress
        v-else-if="checking || update.state === 'checking'"
        type="line" :percentage="0" :show-indicator="false" :height="6"
        :border-radius="3" processing
      />
    </div>

    <template #footer>
      <div class="flex items-center justify-end gap-2">
        <n-button
          v-if="downloading" size="small" :disabled="acting"
          data-test="update-cancel" @click="cancelUpdateDownload"
        >
          取消下载
        </n-button>
        <n-button
          v-else-if="update.state === 'error' && canCheck" size="small"
          :disabled="acting" data-test="update-retry" @click="runUpdateCheck"
        >
          重试
        </n-button>
        <n-button size="small" :disabled="acting" data-test="update-later" @click="close">
          {{ laterLabel }}
        </n-button>

        <n-button
          v-if="ready || canDownload" type="primary" size="small" :loading="acting"
          :disabled="acting" data-test="update-primary" @click="onPrimary"
        >
          {{ ready ? "立即重启" : "立即更新" }}
        </n-button>
      </div>
    </template>
  </n-modal>
</template>

<style scoped>
.body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
}

.detail {
  margin: 0;
  /* 主进程给的 message 可能带上"下载完成后重启即装新版"这类提示，允许换行 */
  white-space: pre-line;
}

.versions {
  letter-spacing: 0.02em;
}

.track {
  padding-top: var(--sp-xs);
}

/* 图标语义色。只走令牌里的变量，业务代码不出现色值字面量。 */
.tone-brand { color: var(--brand-text); }
.tone-ok { color: var(--ok); }
.tone-err { color: var(--err); }
.tone-info { color: var(--info); }
.tone-mute { color: var(--text-3); }
</style>
