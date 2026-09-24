<script setup>
/**
 * 下载记录 —— 两个标签：任务历史（主）/ 作品记录（次）。
 *
 * 数据在 P2 阶段就落库了，但界面一直没有入口：用户看不到"下过什么、每次跑了多久"。
 * 从任务历史可以跳到该次任务的作品明细 —— 排查"这一批到底下了几个"靠它。
 *
 * 分页是**服务端**的：这两张表只会越来越长，一次拉全量迟早会卡。
 * 每页条数与总页数都由服务端算好，界面只负责翻页和删除。
 *
 * 删除一律只删记录，磁盘文件不动 —— 项目既定约定，提示文案必须讲清楚。
 */
import { computed, h, onMounted, ref, watch } from "vue";
import { NButton, NDataTable, NModal, NSelect, NTabPane, NTabs, NTag, NTooltip } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import Pager from "../components/Pager.vue";
import {
  clearRecords,
  clearRuns,
  confirmAction,
  conn,
  data,
  deleteRecord,
  deleteRun,
  fmt,
  notify,
  openPath,
  popOverlay,
  pushOverlay,
  refreshRecords,
  refreshRuns,
} from "../api";

const tab = ref("runs");

/* —— 作品预览弹窗 —— */
const previewShow = ref(false);
const previewRow = ref(null);
const previewFailed = ref(false);
const previewUndecodable = ref(false);

/**
 * 预览地址。必须走内核的 /api/media，不能直接 file:// ——
 * 界面是 http 页面（webSecurity 开着），Chromium 会拒绝加载本地文件。
 * token 只能放查询串：<img>/<video> 的 src 带不了自定义 header。
 */
function mediaUrl(row) {
  const p = row?.file_path;
  if (!p) return "";
  const query = new URLSearchParams({ path: String(p), token: conn.value.token || "" });
  return `${conn.value.base}/api/media?${query}`;
}

function openPreview(row) {
  previewRow.value = row;
  previewFailed.value = false;
  previewUndecodable.value = false;
  previewShow.value = true;
}

function closePreview() {
  previewShow.value = false;
}

/**
 * 视频元数据到手后看一眼画面尺寸。
 *
 * 抖音有相当一部分视频是 HEVC 编码，Chromium 解不了 —— 容器能读完、
 * readyState 也能到 4，但拿不到画面，表现为一块黑框且不报错。
 * 不拦这一下，用户只会以为"预览又坏了"。
 */
function onVideoMeta(event) {
  if (!event.target.videoWidth) previewUndecodable.value = true;
}

const previewType = computed(() => previewRow.value?.media_type || "");
const previewUrl = computed(() => mediaUrl(previewRow.value));
const isPreviewable = computed(() => {
  const t = previewType.value;
  return ["video", "image", "cover", "avatar", "music"].includes(t);
});
// 文件可能早就被移走或删掉了（记录不跟着磁盘走），加载失败时换成提示文案
const canRenderMedia = computed(
  () => isPreviewable.value && Boolean(previewUrl.value)
    && !previewFailed.value && !previewUndecodable.value
);
const previewHint = computed(() => {
  if (previewFailed.value) return "文件读不出来，可能已被移动或删除";
  if (previewUndecodable.value) {
    return "这个视频的编码（常见于 HEVC）内置播放器解不了，请打开所在文件夹用本地播放器看";
  }
  if (previewType.value === "image_album") return "图集是一个文件夹，请打开所在目录查看";
  return "暂不支持预览此类型";
});

// 预览弹窗打开时把原生浏览器视图挪走（原生层不吃 z-index），关掉再摆回来
watch(previewShow, (open) => {
  if (open) pushOverlay();
  else popOverlay();
});

async function openDetail(row) {
  await refreshRecords({ page: 1, run_id: row.id });
  tab.value = "records";
}

const PAGE_SIZES = [
  { label: "10 条 / 页", value: 10 },
  { label: "20 条 / 页", value: 20 },
  { label: "50 条 / 页", value: 50 },
  { label: "100 条 / 页", value: 100 },
];

const TYPE_LABELS = {
  home: "主页作品", like: "喜欢作品", my_like: "我的喜欢", favorite: "我的收藏",
  collection: "作品合集", single: "单条作品", batch: "清单批量",
};

const STATUS_META = {
  running: { label: "进行中", tone: "info" },
  completed: { label: "已完成", tone: "success" },
  cancelled: { label: "已取消", tone: "warning" },
  failed: { label: "失败", tone: "error" },
  success: { label: "成功", tone: "success" },
  skipped: { label: "已跳过", tone: "default" },
  partial: { label: "部分成功", tone: "warning" },
};

const MEDIA_LABELS = {
  video: "视频", image_album: "图集", image: "图片",
  music: "音乐", cover: "封面", avatar: "头像",
};

function statusTag(row) {
  const meta = STATUS_META[row.status] || { label: row.status || "—", tone: "default" };
  return h(NTag, { size: "small", bordered: true, type: meta.tone },
           { default: () => meta.label });
}

/** 结果列：成功/失败/跳过合并为一列，彩色符号一眼看懂。 */
function renderResult(row) {
  const ok = Number(row.success_count || 0);
  const fail = Number(row.failed_count || 0);
  const skip = Number(row.skipped_count || 0);
  const parts = [];
  if (ok) parts.push(h("span", { class: "res res-ok" }, `✓${ok}`));
  if (fail) parts.push(h("span", { class: "res res-err" }, `✗${fail}`));
  if (skip) parts.push(h("span", { class: "res res-skip" }, `⊘${skip}`));
  if (!parts.length) parts.push(h("span", { class: "res res-none" }, "—"));
  return h(
    NTooltip,
    { trigger: "hover", delay: 300 },
    {
      trigger: () => h("div", { class: "result-cell" }, parts),
      default: () => `成功 ${ok} · 失败 ${fail} · 跳过 ${skip}`,
    }
  );
}

/** 行内图标按钮 + tooltip。testId 给端到端测试定位（不许按文案找元素）。 */
function iconButton(icon, tip, onClick, testId, disabled = false) {
  return h(
    NTooltip,
    { trigger: "hover", delay: 300 },
    {
      trigger: () =>
        h(
          NButton,
          {
            quaternary: true, circle: true, size: "tiny",
            disabled, onClick, "data-test": testId,
          },
          { icon: () => h(AppIcon, { name: icon, size: 14 }) }
        ),
      default: () => tip,
    }
  );
}

/**
 * 操作列容器。样式必须**内联**：单元格是被 n-data-table 渲染的，
 * scoped 样式的 `[data-v-x]` 选不中它（写进 <style> 会静默失效）。
 */
function rowOps(...buttons) {
  return h(
    "div",
    { style: "display:inline-flex; align-items:center; gap:2px; justify-content:flex-end" },
    buttons
  );
}

function clearRunFilter() {
  refreshRecords({ page: 1, run_id: 0 });
}

const filtered = computed(() => Boolean(data.records.run_id));

async function onRecordsPage(page) {
  await refreshRecords({ page });
}

async function onRunsPage(page) {
  await refreshRuns({ page });
}

async function onPageSize(value) {
  await Promise.all([
    refreshRecords({ page: 1, page_size: value }),
    refreshRuns({ page: 1, page_size: value }),
  ]);
}

async function reloadAll() {
  await Promise.all([
    refreshRuns({ page: data.runs.page }),
    refreshRecords({ page: data.records.page }),
  ]);
}

async function onDeleteRecord(row) {
  const result = await deleteRecord(row.id);
  if (result.ok) notify(true, "已删除这条记录", "磁盘上的文件没有动");
}

async function onDeleteRun(row) {
  const result = await deleteRun(row.id);
  if (result.ok) notify(true, `已删除任务 #${row.id}`, "该任务下的作品记录保留");
}

async function askClearRecords() {
  const ok = await confirmAction(
    "清空全部下载记录？",
    "清空后下次任务会重新下载这些作品（磁盘上的文件不会被删，可能出现重复文件）。",
    "清空",
    true
  );
  if (!ok) return;
  await clearRecords();
  await refreshRuns({ page: data.runs.page });
}

async function askClearRuns() {
  const ok = await confirmAction(
    "清空全部任务历史？",
    "只清任务历史，作品记录保留（会解除与该任务的关联）。",
    "清空",
    true
  );
  if (!ok) return;
  await clearRuns();
  await refreshRecords({ page: data.records.page });
}

const runColumns = [
  {
    title: "编号", key: "id", width: 64,
    render: (row) => h("span", { class: "mono t-aux t-mute" }, `#${row.id}`),
  },
  {
    title: "类型", key: "task_type", width: 96,
    render: (row) => TYPE_LABELS[row.task_type] || row.task_type || "—",
  },
  { title: "目标", key: "target_label", minWidth: 160, ellipsis: { tooltip: true } },
  { title: "状态", key: "status", width: 88, render: statusTag },
  { title: "结果", key: "result", width: 130, render: renderResult },
  {
    title: "体积", key: "total_bytes", width: 96, align: "right",
    render: (row) => h("span", { class: "mono t-aux" }, fmt.fmtBytes(row.total_bytes)),
  },
  {
    title: "开始时间", key: "started_at", width: 172,
    render: (row) => h("span", { class: "mono t-aux t-mute" }, row.started_at || "—"),
  },
  {
    title: "操作", key: "actions", width: 104, align: "right", fixed: "right",
    render: (row) =>
      rowOps(
        iconButton("docs", "看这次任务下的作品", () => openDetail(row), "run-detail"),
        iconButton("delete", "删除这条任务历史", () => onDeleteRun(row), "run-delete")
      ),
  },
];

const recordColumns = [
  { title: "标题", key: "title", minWidth: 200, ellipsis: { tooltip: true } },
  { title: "主播", key: "author_name", width: 140, ellipsis: { tooltip: true } },
  {
    title: "类型", key: "media_type", width: 88,
    render: (row) => MEDIA_LABELS[row.media_type] || row.media_type || "—",
  },
  { title: "状态", key: "status", width: 92, render: statusTag },
  {
    title: "大小", key: "file_size", width: 96, align: "right",
    render: (row) => h("span", { class: "mono t-aux" }, fmt.fmtBytes(row.file_size)),
  },
  {
    title: "时间", key: "downloaded_at", width: 172,
    render: (row) => h("span", { class: "mono t-aux t-mute" }, row.downloaded_at || "—"),
  },
  {
    title: "操作", key: "actions", width: 140, align: "right", fixed: "right",
    render: (row) => {
      const canPreview = row.file_path &&
        ["video", "image", "cover", "avatar", "music"].includes(row.media_type);
      return rowOps(
        iconButton("image", "预览", () => openPreview(row), "record-preview", !canPreview),
        iconButton("openFolder", "打开文件所在位置", () => openPath(row.file_path),
                   "record-open", !row.file_path),
        iconButton("delete", "删除这条记录（不动磁盘文件）",
                   () => onDeleteRecord(row), "record-delete")
      );
    },
  },
];

/**
 * 表格的最小宽度 = 各列宽度之和。scroll-x 必须不小于它 ——
 * 给小了 naive 会把表格按 scroll-x 压扁，列内容被迫换行，固定在右侧的
 * 操作列还会盖住旁边那列的尾巴。这里算出来，免得手写数字再次跑偏。
 */
function minTableWidth(columns) {
  return columns.reduce((sum, col) => sum + (col.width || col.minWidth || 0), 0);
}

onMounted(() => {
  refreshRuns({ page: 1 });
  refreshRecords({ page: 1 });
});
</script>

<template>
  <div class="page" data-page="records">
    <div class="head">
      <div class="flex items-baseline gap-3">
        <h1 class="t-h2">下载记录</h1>
        <span class="t-aux t-dim">
          {{ data.runs.count }} 次任务 · {{ data.records.count }} 条作品记录
        </span>
      </div>

      <div class="head-ops">
        <n-select
          :value="data.records.page_size" size="small" style="width: 120px"
          :options="PAGE_SIZES" data-test="page-size" @update:value="onPageSize"
        />
        <n-button quaternary size="small" circle @click="reloadAll">
          <template #icon><AppIcon name="refresh" :size="15" /></template>
        </n-button>
      </div>
    </div>

    <n-tabs v-model:value="tab" type="line" animated class="tabs" data-test="record-tabs">
      <n-tab-pane name="runs" :tab="`任务历史（${data.runs.count}）`">
        <n-data-table
          :columns="runColumns" :data="data.runs.rows" :bordered="false"
          :single-line="false" :row-key="(row) => row.id" size="small"
          :scroll-x="minTableWidth(runColumns)"
          data-test="runs-table"
        >
          <template #empty>
            <div class="empty-state">
              <div class="empty-icon"><AppIcon name="history" :size="32" /></div>
              <div class="empty-title">还没有任务记录</div>
              <div class="empty-desc">去主页粘贴链接开始第一次下载</div>
            </div>
          </template>
        </n-data-table>
        <div class="table-foot">
          <n-button
            v-if="data.runs.count" quaternary size="small" @click="askClearRuns"
            data-test="runs-clear"
          >
            <template #icon><AppIcon name="delete" :size="14" /></template>
            清空任务历史
          </n-button>
          <span v-else class="t-aux t-dim">还没有任务记录</span>
          <Pager
            v-if="data.runs.pages > 1"
            :page="data.runs.page" :pages="data.runs.pages" :count="data.runs.count"
            @change="onRunsPage"
          />
        </div>
      </n-tab-pane>

      <n-tab-pane name="records" :tab="`作品记录（${data.records.count}）`">
        <div v-if="filtered" class="filter-bar" data-test="run-filter">
          <AppIcon name="filter" :size="14" />
          <span class="clip">只看任务 #{{ data.records.run_id }} 下的作品</span>
          <n-button quaternary size="tiny" @click="clearRunFilter">显示全部</n-button>
        </div>

        <n-data-table
          :columns="recordColumns" :data="data.records.rows" :bordered="false"
          :single-line="false" :row-key="(row) => row.id" size="small"
          :scroll-x="minTableWidth(recordColumns)"
          data-test="records-table"
        >
          <template #empty>
            <div class="empty-state">
              <div class="empty-icon"><AppIcon name="download" :size="32" /></div>
              <div class="empty-title">还没有作品记录</div>
              <div class="empty-desc">下载完成的作品会出现在这里</div>
            </div>
          </template>
        </n-data-table>
        <div class="table-foot">
          <n-button
            v-if="data.records.count" quaternary size="small" @click="askClearRecords"
            data-test="records-clear"
          >
            <template #icon><AppIcon name="delete" :size="14" /></template>
            清空下载记录
          </n-button>
          <span v-else class="t-aux t-dim">还没有作品记录</span>
          <Pager
            v-if="data.records.pages > 1"
            :page="data.records.page" :pages="data.records.pages"
            :count="data.records.count" @change="onRecordsPage"
          />
        </div>
      </n-tab-pane>
    </n-tabs>

    <!-- 作品预览弹窗：图片/视频/音乐直接在弹窗里播放 -->
    <n-modal
      v-model:show="previewShow" preset="card" :bordered="false"
      :style="{ maxWidth: '90vw', width: 'min(960px, 90vw)' }"
      data-test="preview-modal"
    >
      <template #header>
        <div class="flex items-center gap-2">
          <AppIcon name="image" :size="16" />
          <span class="clip">{{ previewRow?.title || "预览" }}</span>
        </div>
      </template>
      <div class="preview-body">
        <template v-if="canRenderMedia">
          <video
            v-if="previewType === 'video'"
            :src="previewUrl" controls autoplay
            class="preview-media" @loadedmetadata="onVideoMeta"
            @error="previewFailed = true"
          />
          <img
            v-else-if="['image', 'cover', 'avatar'].includes(previewType)"
            :src="previewUrl" class="preview-media" alt=""
            @error="previewFailed = true"
          />
          <audio
            v-else-if="previewType === 'music'"
            :src="previewUrl" controls
            class="preview-audio" @error="previewFailed = true"
          />
        </template>
        <div v-else class="preview-empty">
          <AppIcon :name="previewFailed ? 'warning' : 'folder'" :size="28" />
          <p>{{ previewHint }}</p>
          <n-button v-if="previewRow?.file_path" size="small" @click="openPath(previewRow.file_path)">
            打开所在文件夹
          </n-button>
        </div>
      </div>
    </n-modal>
  </div>
</template>

<style scoped>
/* flex 链上每一层都必须 min-height: 0 才能让表格正确滚动 */
.page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  flex: 1;
  min-height: 0;
  padding: var(--sp-lg) var(--sp-xl) var(--sp-xl);
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
  flex: none;
}
.head-ops {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
}
/* tabs 必须能收缩：flex-1 + min-h-0 让它填满剩余空间，
   内部的 n-data-table 会自动获得可滚动的高度 */
.tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
/* n-tab-pane 默认没有 flex 布局，手动加上让内容能填满 tabs 高度 */
.tabs :deep(.n-tabs-pane-wrapper) {
  flex: 1;
  min-height: 0;
}
.tabs :deep(.n-tab-pane) {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
  gap: var(--sp-sm);
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
  padding: 6px 10px;
  border: 1px solid var(--brand);
  border-radius: var(--r-sm);
  background: var(--brand-soft);
  color: var(--text-1);
  font-size: var(--fs-aux);
  flex: none;
}
/* 表格本身不写 flex，让 n-data-table 自动吃满父容器的剩余高度 */
.tabs :deep(.n-data-table-wrapper) {
  flex: 1;
  min-height: 0;
}
.table-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  padding-top: var(--sp-sm);
  flex: none;
}

/* —— 作品预览弹窗 —— */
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
}

/* 窄窗：头部与表尾改成上下堆叠，按钮不会被挤出屏幕 */
@media (max-width: 720px) {
  .page {
    padding: var(--sp-md) var(--sp-md) var(--sp-lg);
  }
  .head,
  .table-foot {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>

<style>
/* —— 结果列：成功/失败/跳过彩色符号 —— */
.result-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  font-variant-numeric: tabular-nums;
}
.res { font-weight: 600; }
.res-ok { color: var(--success); }
.res-err { color: var(--err); }
.res-skip { color: var(--text-3); }
.res-none { color: var(--text-3); }

/* —— 空状态 —— */
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 40px 0;
}
.empty-icon {
  color: var(--text-3);
  opacity: 0.5;
}
.empty-title {
  color: var(--text-2);
  font-size: var(--fs-body);
  font-weight: 500;
}
.empty-desc {
  color: var(--text-3);
  font-size: var(--fs-aux);
}

/* —— 任务历史表行 hover + 斑马纹 —— */
[data-test="runs-table"] .n-data-table-tr:hover td {
  background: var(--bg-hover) !important;
}
[data-test="runs-table"] .n-data-table-tr:nth-child(even) td {
  background: var(--bg-hover);
}
</style>
