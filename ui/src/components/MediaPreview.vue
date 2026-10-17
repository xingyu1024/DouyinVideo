<script setup>
/**
 * 作品预览弹窗 —— 下载记录页与主页「最近下载」共用。
 *
 * 抽出来的原因：预览有相当多的边界处理（HEVC 解不了、文件被移走、
 * 类型表认不出的记录），复制一份到主页必然有一处会漏改。
 *
 * 三个坑，改这里时必须记住：
 *  ① 地址只能由 `stores/http.js` 的 `mediaSrc()` 给（走内核 /api/media、token
 *     进查询串这两条都在那里），不能在这里拼 ——首页封面横带拼过第二次，
 *     于是有了两份会各自腐烂的取址逻辑；
 *  ② 弹窗打开时要 pushOverlay()：内嵌浏览器是原生层（WebContentsView），
 *     永远盖在 DOM 上、z-index 无效，只能靠计数把原生视图挪走；
 *  ③ 能渲染哪些类型由 `utils/media.js` 单源决定，别在这里再抄一份。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { NButton, NModal } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { canPreview, previewTag } from "../utils/media";
import { mediaSrc, openPath, popOverlay, pushOverlay } from "../api";

const props = defineProps({
  /** 是否显示（v-model:show） */
  show: { type: Boolean, default: false },
  /** 下载记录行：{ file_path, media_type, title, ... }，空则不显示 */
  row: { type: Object, default: null },
});

const emit = defineEmits(["update:show"]);

const failed = ref(false);
const undecodable = ref(false);

/** 「一帧都没解出来」的判定窗口（毫秒）。见 onVideoPlaying。 */
const FRAME_PROBE_MS = 1500;
let frameTimer = null;

function clearFrameProbe() {
  if (frameTimer) {
    clearTimeout(frameTimer);
    frameTimer = null;
  }
}

const tag = computed(() => previewTag(props.row));
const url = computed(() => mediaSrc(props.row));
const canRender = computed(
  () => canPreview(props.row) && !failed.value && !undecodable.value
);

const hint = computed(() => {
  if (failed.value) return "文件读不出来，可能已被移动或删除";
  if (undecodable.value) {
    return "这个视频的编码（HEVC / ByteVC2 这类）内置播放器解不了 —— "
      + "点「用系统播放器打开」直接播放，或到所在文件夹用本地播放器看";
  }
  return "暂不支持预览此类型";
});

/** 换一条记录就要重置状态，否则上一条的失败提示会留在弹窗里。 */
watch(
  () => props.row?.id,
  () => {
    failed.value = false;
    undecodable.value = false;
    clearFrameProbe();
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
 * 有音无画：容器读得完、`videoWidth` 也有，但一帧画面都解不出来。
 *
 * 这是 ByteVC2（`bvc2`）那一类"容器认识、解码器没有"的编码在 Chromium 上的表现 ——
 * 抖音现在会给部分作品只发这种流。它**不报错**：`error` 不触发、`loadedmetadata`
 * 正常、尺寸也对，用户听到声音、看到黑屏，只能以为"预览又坏了"。
 *
 * 判据用 `requestVideoFrameCallback`：真解出画面就会回调；1.5 秒一帧都没有，
 * 就按"解不了"处理（这个时长要盖住首帧解码，又不能让人对着黑屏干等）。
 */
function onVideoPlaying(event) {
  const el = event.target;
  if (!el || typeof el.requestVideoFrameCallback !== "function" || frameTimer) return;
  el.requestVideoFrameCallback(() => {
    if (frameTimer) {
      clearTimeout(frameTimer);
      frameTimer = null;
    }
  });
  frameTimer = setTimeout(() => {
    frameTimer = null;
    if (el && !el.paused) undecodable.value = true;
  }, FRAME_PROBE_MS);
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

/**
 * 关掉弹窗时主动把媒体资源松手 —— 断源 + `load()`，不等 GC。
 *
 * 为什么不能只靠卸载：`n-modal` 的 `display-directive` 默认是 `"if"`，关掉确实把
 * `<video>` 摘出了文档，但 Chromium 的解码管线跟着 **JS 对象**走，元素没被回收之前
 * demuxer 与解出来的帧照样攥着。主动断源是把松手的时间钉在「关窗这一刻」，而不是
 * 交给 GC 什么时候有空。
 *
 * 实测口径说清楚：这是一处**确定性收口**，不是已证伪的内存大户。G 轮预览开合这一拍
 * 的提交从 318.9MB 降到 304.6MB（裁页后仍提交 313.2 / 318.9 / 304.6 三轮摊开约 5%），
 * 降幅落在轮间波动里 —— 留它的理由是「关掉即松手」这个行为本身，不是那个数。
 *
 * 元素在摘出文档之后 Vue 就把 ref 清了，所以这里自己留着最后一个：
 * 关窗的 watch 是 pre-flush，跑在这里时元素还挂在文档上，停得下来。
 */
let liveMedia = null;

function trackMedia(el) {
  if (el) liveMedia = el;
}

function releaseMedia() {
  clearFrameProbe();
  const el = liveMedia;
  liveMedia = null;
  if (!el) return;
  try {
    el.pause();
  } catch (error) {
    // 已经不在文档里了，没什么可停的
  }
  el.removeAttribute("src");
  try {
    el.load();
  } catch (error) {
    // 断源本身已经做到了，load() 只是催它立刻生效
  }
}

// 弹窗打开时把原生浏览器视图挪走，关掉再摆回来
watch(
  () => props.show,
  (open) => {
    if (open) pushOverlay();
    else {
      popOverlay();
      releaseMedia();
    }
  }
);

// 弹窗还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => {
  if (props.show) popOverlay();
  releaseMedia();
});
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
    <div class="preview-body mat-well">
      <template v-if="canRender">
        <video
          v-if="tag === 'video'"
          :ref="trackMedia"
          :src="url" controls autoplay
          class="preview-media" @loadedmetadata="onVideoMeta" @error="onVideoError"
          @playing="onVideoPlaying"
        />
        <img
          v-else-if="tag === 'img'"
          :src="url" class="preview-media" alt="" @error="failed = true"
        />
        <audio
          v-else-if="tag === 'audio'" :ref="trackMedia" :src="url" controls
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
/* 井身（底色/描边/内投影）交给全局 .mat-well：预览是这块弹层里唯一的"屏幕"，
   浮起卡片内再凹一格，视频的黑边才不会和弹层的灰边糊在一起。 */
.preview-body {
  /* 「这块屏幕有多高」只有一个预算。媒体必须装进它减去内距之后的内容框：
     全局 box-sizing 是 border-box（见 styles/index.css），.mat-well 还带 1px 描边，
     所以井的 max-height 含内距与边框，而媒体的 max-height 含它自己全部 —— 两处
     都写同一个 70vh 时，竖屏封面必然比格子高 18px，`overflow: auto` 就每次都出
     滚动条（用户报的那条就是这个，不是内容真的放不下）。 */
  --well-h: 70vh;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 200px;
  max-height: var(--well-h);
  overflow: auto;
  padding: var(--sp-sm);
}
.preview-media {
  max-width: 100%;
  /* 18px = 内距 8×2 + 描边 1×2，正是井的内容框比它的 max-height 少掉的那一截 */
  max-height: calc(var(--well-h) - var(--sp-sm) * 2 - 2px);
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
