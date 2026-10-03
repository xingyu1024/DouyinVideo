<script setup>
/**
 * 作品预览弹窗 —— 下载记录页与主页「最近下载」共用。
 *
 * 抽出来的原因：预览有相当多的边界处理（HEVC 解不了、文件被移走、
 * 类型表认不出的记录），复制一份到主页必然有一处会漏改。
 *
 * 三个坑，改这里时必须记住：
 *  ① 地址要走内核的 /api/media，不能直接 file:// —— 界面是 http 页面
 *     （webSecurity 开着），Chromium 会拒绝加载本地文件；
 *     token 只能放查询串，<img>/<video> 的 src 带不了自定义 header。
 *  ② 弹窗打开时要 pushOverlay()：内嵌浏览器是原生层（WebContentsView），
 *     永远盖在 DOM 上、z-index 无效，只能靠计数把原生视图挪走。
 *  ③ 能渲染哪些类型由 `utils/media.js` 单源决定，别在这里再抄一份。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { NButton, NModal } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { canPreview, previewTag } from "../utils/media";
import { conn, openPath, popOverlay, pushOverlay } from "../api";

const props = defineProps({
  /** 是否显示（v-model:show） */
  show: { type: Boolean, default: false },
  /** 下载记录行：{ file_path, media_type, title, ... }，空则不显示 */
  row: { type: Object, default: null },
});

const emit = defineEmits(["update:show"]);

const failed = ref(false);
const undecodable = ref(false);

const tag = computed(() => previewTag(props.row));
const url = computed(() => {
  const p = props.row?.file_path;
  if (!p) return "";
  const query = new URLSearchParams({ path: String(p), token: conn.value.token || "" });
  return `${conn.value.base}/api/media?${query}`;
});
const canRender = computed(
  () => canPreview(props.row) && !failed.value && !undecodable.value
);

const hint = computed(() => {
  if (failed.value) return "文件读不出来，可能已被移动或删除";
  if (undecodable.value) {
    return "这个视频是 HEVC 编码，内置播放器解不了 —— 点「用系统播放器打开」直接播放，或到所在文件夹用本地播放器看";
  }
  return "暂不支持预览此类型";
});

/** 换一条记录就要重置状态，否则上一条的失败提示会留在弹窗里。 */
watch(
  () => props.row?.id,
  () => {
    failed.value = false;
    undecodable.value = false;
  }
);

/**
 * 视频元数据到手后看一眼画面尺寸。
 *
 * 抖音有相当一部分视频是 HEVC 编码，Chromium 解不了 —— 容器能读完、
 * readyState 也能到 4，但拿不到画面，表现为一块黑框且不报错。
 * 不拦这一下，用户只会以为"预览又坏了"。
 */
function onVideoMeta(event) {
  if (!event.target.videoWidth) undecodable.value = true;
}

/**
 * <video> 的 error 事件有两种完全不同的原因，提示必须分开：
 *   code 4（SRC_NOT_SUPPORTED）= 编码解不了（HEVC 常见）→ 引导用本地播放器；
 *   其它（文件 404 / 断流）     = 文件读不出来 → 可能被移动或删除。
 * 不分开的话，编码问题会被误报成"文件被删了"。
 */
function onVideoError(event) {
  const code = event.target?.error?.code;
  if (code === 4) undecodable.value = true;
  else failed.value = true;
}

function close() {
  emit("update:show", false);
}

// 弹窗打开时把原生浏览器视图挪走，关掉再摆回来
watch(
  () => props.show,
  (open) => {
    if (open) pushOverlay();
    else popOverlay();
  }
);

// 弹窗还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => { if (props.show) popOverlay(); });
</script>

<template>
  <n-modal
    :show="show" preset="card" :bordered="false"
    :style="{ maxWidth: '90vw', width: 'min(960px, 90vw)' }"
    data-test="preview-modal" @update:show="close"
  >
    <template #header>
      <div class="flex items-center gap-2">
        <AppIcon name="image" :size="16" />
        <span class="clip">{{ row?.title || "预览" }}</span>
      </div>
    </template>
    <div class="preview-body">
      <template v-if="canRender">
        <video
          v-if="tag === 'video'"
          :src="url" controls autoplay
          class="preview-media" @loadedmetadata="onVideoMeta" @error="onVideoError"
        />
        <img
          v-else-if="tag === 'img'"
          :src="url" class="preview-media" alt="" @error="failed = true"
        />
        <audio
          v-else-if="tag === 'audio'" :src="url" controls
          class="preview-audio" @error="failed = true"
        />
      </template>
      <div v-else class="preview-empty">
        <AppIcon :name="failed ? 'warning' : 'folder'" :size="28" />
        <p>{{ hint }}</p>
        <div class="flex items-center justify-center gap-2">
          <n-button v-if="row?.file_path" size="small" @click="openPath(row.file_path)">
            打开所在文件夹
          </n-button>
          <n-button
            v-if="undecodable && row?.file_path" size="small" type="primary" secondary
            data-test="preview-open-file" @click="openPath(row.file_path, false)"
          >
            用系统播放器打开
          </n-button>
        </div>
      </div>
    </div>
  </n-modal>
</template>

<style scoped>
.preview-body {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 200px;
  max-height: 70vh;
  overflow: auto;
}
.preview-media {
  max-width: 100%;
  max-height: 70vh;
  border-radius: var(--r-md);
  background: var(--media-bg);
}
.preview-audio {
  width: 100%;
}
.preview-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-md);
  padding: var(--sp-xl) 0;
  color: var(--text-3);
  text-align: center;
}
.preview-empty p {
  margin: 0;
  max-width: 440px;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
</style>
