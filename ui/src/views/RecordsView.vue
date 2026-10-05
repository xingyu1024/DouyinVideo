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
import { computed, h, onMounted, ref } from "vue";
import { NButton, NDataTable, NSelect, NTabPane, NTabs, NTag, NTooltip } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaPreview from "../components/MediaPreview.vue";
import Pager from "../components/Pager.vue";
import GlowBorder from "../components/inspira/GlowBorder.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import { canPreview, mediaLabel } from "../utils/media";
import {
  clearRecords,
  clearRuns,
  confirmAction,
  data,
  deleteRecord,
  deleteRun,
  fmt,
  notify,
  openPath,
  RECORD_SORTS,
  refreshRecordFilters,
  refreshRecords,
  refreshRuns,
} from "../api";

const tab = ref("runs");

/* —— 作品预览弹窗：与主页「最近下载」共用同一个组件 —— */
const previewShow = ref(false);
const previewRow = ref(null);

function openPreview(row) {
  previewRow.value = row;
  previewShow.value = true;
}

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
  authors: "主页批量", author: "加入主页清单",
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

/* —— 按主播筛选 ——
   下拉的 value 要同时扛住两种主播：有 sec_uid 的（稳定键，改过名也认得出）
   和早期建档失败那批只有昵称的。两者用前缀区分，免得一个真 sec_uid 恰好
   等于某个昵称时选错人。解析结果直接对上后端 _record_filters 的两条分支。 */
function encodeAuthor(item) {
  return item.sec_uid ? `u:${item.sec_uid}` : `n:${item.name}`;
}

function decodeAuthor(value) {
  if (!value) return { author_uid: "", author_name: "" };
  const body = String(value).slice(2);
  return String(value).startsWith("u:")
    ? { author_uid: body, author_name: "" }
    : { author_uid: "", author_name: body };
}

const authorOptions = computed(() => [
  { label: "全部主播", value: "" },
  ...data.recordAuthors.map((item) => ({
    label: `${item.name}（${item.count}）`,
    value: encodeAuthor(item),
  })),
]);

/* 选中态从 store 里回显的那两个字段推回来 —— refreshRecords 是整份替换
   data.records 的，本地另存一份选中值会在翻页后被冲掉。 */
const authorValue = computed(() => {
  if (data.records.author_uid) return `u:${data.records.author_uid}`;
  if (data.records.author_name) return `n:${data.records.author_name}`;
  return "";
});

const authorFiltered = computed(() => Boolean(authorValue.value));

const sortValue = computed(
  () => `${data.records.order || "published"}:${data.records.dir || "desc"}`
);

async function onAuthorFilter(value) {
  await refreshRecords({ page: 1, ...decodeAuthor(value) });
}

async function onSortChange(value) {
  await refreshRecords({ page: 1, sort: value });
}

function clearAuthorFilter() {
  refreshRecords({ page: 1, author_uid: "", author_name: "" });
}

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

/* 列宽合计要容得下默认窗口（1320×880 的可视区约 1060）：一超，右侧固定列就会
   盖住「下载时间」的尾巴，鼠标悬浮时那列文字还会从半透明的固定列底下透出来。
   宽度按实测内容定：时间列 134、分辨率 64、大小 43、主播 70，余量给标题换行。 */

/**
 * 「有就写、没有就是一条破折号」的格子（分辨率 / 发布时间 / 下载时间）。
 * 占位统一压到最暗一档：以前它跟真值同一档灰，一整列「—」比旁边真有的内容还亮，
 * 十行看下来满屏都是破折号（2026-10-04 记录页截图）。
 */
function renderFaint(value) {
  const text = String(value ?? "").trim();
  return h(
    "span",
    { class: text ? "mono t-aux t-mute" : "mono t-aux t-dim" },
    text || "—"
  );
}

const recordColumns = [
  { title: "标题", key: "title", minWidth: 180, ellipsis: { tooltip: true } },
  {
    title: "主播", key: "author_name", width: 112,
    ellipsis: { tooltip: true },
    // 按一次任务筛完常常只剩一位主播，十行同名是常态；它再跟标题一样亮，
    // 整张表就成了同一句话重复十遍。降到编号/时间那档次级字号（12px + --text-2）：
    // 信息还在，只是不再跟标题抢。ellipsis 仍是对象形式，naive 会把这段渲染
    // 包进它自己的 Ellipsis 组件，截断与 tooltip 都不受影响。
    render: (row) => h("span", { class: "t-aux t-mute" }, row.author_name || "—"),
  },
  {
    title: "类型", key: "media_type", width: 64,
    render: (row) => mediaLabel(row, "—"),
  },
  { title: "状态", key: "status", width: 76, render: statusTag },
  {
    title: "大小", key: "file_size", width: 80, align: "right",
    render: (row) => h("span", { class: "mono t-aux" }, fmt.fmtBytes(row.file_size)),
  },
  {
    title: "分辨率", key: "width", width: 96, align: "right",
    render: (row) => renderFaint(row.width && row.height ? `${row.width}×${row.height}` : ""),
  },
  {
    title: "发布时间", key: "published_at", width: 160,
    render: (row) => renderFaint(row.published_at),
  },
  {
    title: "下载时间", key: "downloaded_at", width: 160,
    render: (row) => renderFaint(row.downloaded_at),
  },
  {
    title: "操作", key: "actions", width: 104, align: "right", fixed: "right",
    render: (row) => rowOps(
      iconButton("image", "预览", () => openPreview(row), "record-preview", !canPreview(row)),
      iconButton("openFolder", "打开文件所在位置", () => openPath(row.file_path),
                 "record-open", !row.file_path),
      iconButton("delete", "删除这条记录（不动磁盘文件）",
                 () => onDeleteRecord(row), "record-delete")
    ),
  },
];

/**
 * 表格的最小宽度 = 各列宽度之和。scroll-x 必须不小于它 ——
 * 给小了 naive 会把表格按 scroll-x 压扁，列内容被迫换行，固定在右侧的
 * 操作列还会盖住旁边那列的尾巴。这里算出来，免得手写数字再次跑偏。
 *
 * 在**模块级**算一次：列定义是静态的，写在模板里会让每次重渲染（翻页、
 * 悬浮、行状态变化）都白跑一遍 reduce。
 */
function minTableWidth(columns) {
  return columns.reduce((sum, col) => sum + (col.width || col.minWidth || 0), 0);
}

const RUN_TABLE_X = minTableWidth(runColumns);
const RECORD_TABLE_X = minTableWidth(recordColumns);

onMounted(() => {
  refreshRuns({ page: 1 });
  refreshRecords({ page: 1 });
  // 主播下拉的选项跟翻页无关，进页面取一次就够（删/清空后 store 会自己再取）
  refreshRecordFilters();
});
</script>

<template>
  <div class="page" data-page="records">
    <div class="head">
      <div class="flex items-baseline gap-3">
        <h1 class="t-h2"><TextShimmer>下载记录</TextShimmer></h1>
        <span class="t-aux t-dim">
          <NumberTicker :value="data.runs.count" /> 次任务 ·
          <NumberTicker :value="data.records.count" /> 条作品记录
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
        <div class="table-card">
          <GlowBorder :duration="16" :width="1" :opacity="0.2" />
          <n-data-table
            :columns="runColumns" :data="data.runs.rows" :bordered="false"
            :single-line="false" :row-key="(row) => row.id" size="small"
            :scroll-x="RUN_TABLE_X" flex-height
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
        </div>
        <div class="table-foot">
          <span v-if="!data.runs.count" class="t-aux t-dim">还没有任务记录</span>
          <div class="foot-ops">
            <n-button
              v-if="data.runs.count" quaternary size="small" @click="askClearRuns"
              data-test="runs-clear"
            >
              <template #icon><AppIcon name="delete" :size="14" /></template>
              清空任务历史
            </n-button>
            <Pager
              v-if="data.runs.pages > 1"
              :page="data.runs.page" :pages="data.runs.pages" :count="data.runs.count"
              @change="onRunsPage"
            />
          </div>
        </div>
      </n-tab-pane>

      <n-tab-pane name="records" :tab="`作品记录（${data.records.count}）`">
        <!-- 筛选条与两个下拉同一行：任务筛选是「从历史跳进来」留下的，
             主播/排序是常驻控件。竖着堆两行会把本就吃紧的表格高度再削掉一截。 -->
        <div class="record-ops">
          <div v-if="filtered" class="filter-bar" data-test="run-filter">
            <AppIcon name="filter" :size="14" />
            <span class="clip">只看任务 #{{ data.records.run_id }} 下的作品</span>
            <n-button quaternary size="tiny" @click="clearRunFilter">显示全部</n-button>
          </div>
          <span v-else></span>

          <div class="ops-selects">
            <n-select
              :value="authorValue" size="small" filterable clearable
              style="width: 176px" :options="authorOptions"
              placeholder="按主播筛选" data-test="record-author"
              @update:value="onAuthorFilter"
            />
            <n-select
              :value="sortValue" size="small" style="width: 152px"
              :options="RECORD_SORTS" data-test="record-sort"
              @update:value="onSortChange"
            />
          </div>
        </div>

        <div class="table-card">
          <GlowBorder :duration="16" :width="1" :opacity="0.2" />
          <n-data-table
            :columns="recordColumns" :data="data.records.rows" :bordered="false"
            :single-line="false" :row-key="(row) => row.id" size="small"
            :scroll-x="RECORD_TABLE_X" flex-height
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
        </div>
        <div class="table-foot">
          <span v-if="!data.records.count" class="t-aux t-dim">还没有作品记录</span>
          <div class="foot-ops">
            <n-button
              v-if="data.records.count" quaternary size="small" @click="askClearRecords"
              data-test="records-clear"
            >
              <template #icon><AppIcon name="delete" :size="14" /></template>
              清空下载记录
            </n-button>
            <Pager
              v-if="data.records.pages > 1"
              :page="data.records.page" :pages="data.records.pages"
              :count="data.records.count" @change="onRecordsPage"
            />
          </div>
        </div>
      </n-tab-pane>
    </n-tabs>

    <!-- 作品预览弹窗：图片/视频/音乐直接在弹窗里播放（与主页共用组件） -->
    <MediaPreview v-model:show="previewShow" :row="previewRow" />
  </div>
</template>

<style scoped>
/*
  与主页清单同一个坑：父级是块级滚动容器，flex: 1 无效，高度只能靠
  height: 100% 取到。有了确定高度，卡片里的表格才会自己滚。
*/
.page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  flex: 1;
  height: 100%;
  min-height: 0;
  padding: var(--sp-lg) var(--sp-xl) var(--sp-xl);
  overflow: auto;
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
/* 作品记录页的控件行：左边是「从任务历史跳进来」的筛选条，右边是常驻的两个下拉 */
.record-ops {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  flex: none;
}
.ops-selects {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  /* 没有筛选条时左边那个占位 span 是空的，靠这个把下拉顶到右侧 */
  margin-left: auto;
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
/*
  表格用卡片包起来：卡片吃掉剩余高度并自己裁剪，表格只在卡片内部滚动 ——
  否则窗口一收窄，横向滚动条和长长的行会一起顶破页面边界（2026-09-25）。
*/
.table-card {
  position: relative;
  flex: 1;
  /* 窗口极矮时卡到 140px 就不再让，改由整页滚动兜底（见 .page 的 overflow） */
  min-height: 140px;
  display: flex;
  flex-direction: column;
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
  overflow: hidden;
}
/* flex-height 让 n-data-table 撑满卡片，剩下的交给它内部的滚动容器 */
.table-card :deep(.n-data-table) {
  flex: 1;
  min-height: 0;
}
/* 表尾：左边只在空表时留一句说明，右边是「清空 + 分页」一组。
   以前清空按钮单占左下角、分页器在最右，中间隔着整个页宽，两件事看着不认识。 */
.table-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  padding-top: var(--sp-sm);
  flex: none;
}
.foot-ops {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  margin-left: auto;
}

/* 窄窗：头部与表尾改成上下堆叠，按钮不会被挤出屏幕 */
@media (max-width: 720px) {
  .page {
    padding: var(--sp-md) var(--sp-md) var(--sp-lg);
  }
  .head,
  .table-foot,
  .record-ops {
    align-items: flex-start;
    flex-direction: column;
  }
  /* 堆叠后不再往右顶，否则一组按钮会孤零零贴着右边缘 */
  .foot-ops,
  .ops-selects {
    margin-left: 0;
    flex-wrap: wrap;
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

/* —— 任务历史表斑马纹 ——
   只设 --row-tint，底色交给 styles/index.css 那层 background-image 画：
   直接写 background 会让右侧固定的操作列在半透明状态下露出底下那列的字。
   :not(:hover) 是为了让「悬浮」只叠一层色——偶数行悬浮时若还留着条纹，
   就比奇数行的悬浮态深一档，两种行的反馈会长得不一样。 */
[data-test="runs-table"] .n-data-table-tr:nth-child(even):not(:hover) td {
  --row-tint: var(--bg-hover);
}
</style>
