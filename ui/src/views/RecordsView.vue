<script setup>
/**
 * 下载记录 —— 两个标签：任务历史（流水 + 右侧详情）/ 作品记录（表格 · 封面两种视图）。
 *
 * 数据在 P2 阶段就落库了，但界面一直没有入口：用户看不到"下过什么、每次跑了多久"。
 * 从任务历史可以跳到该次任务的作品明细 —— 排查"这一批到底下了几个"靠它。
 *
 * 分页是**服务端**的：这两张表只会越来越长，一次拉全量迟早会卡。
 * 每页条数与总页数都由服务端算好，界面只负责翻页和删除。
 *
 * 删除一律只删记录，磁盘文件不动 —— 项目既定约定，提示文案必须讲清楚。
 *
 * P4（2026-10-06）改了两件事，都冲着"4 行数据撑在一个空表里"这个老问题：
 *   · 任务历史从表格换成流水（Timeline）：一次任务是一个节点，右边常驻一条详情列。
 *     以前"看这批作品"要先把标签页跳过去、再靠一条筛选条提醒自己在筛什么，
 *     现在选中哪条，那条的完整数字就在旁边，动作也在旁边。
 *   · 作品记录加了封面视图：作品本来就是影像，表格只能告诉它多大，
 *     网格能直接看出它拍的是什么。默认仍是表格（老用户的手感不动）。
 */
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { NButton, NDataTable, NSelect, NTabPane, NTabs, NTag, NTooltip } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaPreview from "../components/MediaPreview.vue";
import Pager from "../components/Pager.vue";
import GlareCard from "../components/inspira/GlareCard.vue";
import GlowBorder from "../components/inspira/GlowBorder.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import Timeline from "../components/inspira/Timeline.vue";
import { canPreview, mediaLabel, previewTag } from "../utils/media";
import {
  clearRecords,
  clearRuns,
  confirmAction,
  data,
  deleteRecord,
  deleteRun,
  fmt,
  mediaSrc,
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

const TRIGGER_LABELS = { manual: "界面", cli: "命令行" };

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
const anyFilter = computed(() => filtered.value || authorFiltered.value);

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

/* ================================================================== 任务历史
   流水：一次任务一个节点，节点上只写"扫一眼要认的东西"——谁、什么时候、成了几个。
   完整数字与两个动作在右侧详情列，所以行内不需要再放按钮（见 Timeline 文件头第 3 条）。
   ========================================================================== */

/**
 * 节点那颗粒的颜色。**不照 status 直接查表**：`completed` 只说"这条任务跑完了"，
 * 跑完时一条没成也算跑完 —— 那要是绿的，界面就在替一次失败背书。
 * 所以完成档再按 failed_count 分一次：有失败就降成"部分成功"的黄。
 */
function runTone(row) {
  if (row.status === "running") return "live";
  if (row.status === "failed") return "err";
  if (row.status === "cancelled") return "idle";
  if (Number(row.failed_count || 0) > 0) return "warn";
  return Number(row.success_count || 0) > 0 ? "ok" : "idle";
}

const runNodes = computed(() =>
  data.runs.rows.map((row) => ({
    id: row.id,
    tone: runTone(row),
    label: `任务 #${row.id}`,
    row,
  }))
);

const selectedRunId = ref(null);
const selectedRun = computed(
  () => data.runs.rows.find((row) => row.id === selectedRunId.value) || null
);

/* 翻页、删除、清空之后选中位会落空。落空就回到最新那条（行序是 id 倒序），
   详情列因此**一直有内容** —— 空着一列比列里是上一条任务更让人怀疑界面坏了。 */
watch(
  () => data.runs.rows,
  (rows) => {
    if (!rows.some((row) => row.id === selectedRunId.value)) {
      selectedRunId.value = rows.length ? rows[0].id : null;
    }
  },
  { immediate: true }
);

/** `2026-10-04 22:21:31` → 只留时分秒那一段（流水里日期在详情列写全）。 */
function shortTime(value) {
  const text = String(value || "");
  return text.length >= 19 ? text.slice(11, 19) : text || "—";
}

/**
 * 一次任务耗时。后端只存两个时间串，没存秒数，所以在这儿相减。
 * 还在跑的任务 finished_at 是空的 —— 那时候耗时是活的，这一格宁可不写，
 * 也不要报一个"到上次刷新为止"的数（走带条上已经有活的进度了）。
 */
function runDuration(row) {
  if (!row.started_at || !row.finished_at) return "";
  const from = Date.parse(String(row.started_at).replace(" ", "T"));
  const to = Date.parse(String(row.finished_at).replace(" ", "T"));
  if (Number.isNaN(from) || Number.isNaN(to)) return "";
  return fmt.fmtDuration((to - from) / 1000);
}

function runResultText(row) {
  const parts = [];
  if (Number(row.success_count || 0)) parts.push(`✓${row.success_count}`);
  if (Number(row.failed_count || 0)) parts.push(`✗${row.failed_count}`);
  if (Number(row.skipped_count || 0)) parts.push(`⊘${row.skipped_count}`);
  return parts.length ? parts : ["—"];
}

/* ================================================================== 作品记录
   两种视图共用同一份 store：切的只是"怎么摆"，不是"取哪些"。
   ========================================================================== */

const VIEWS = [
  { value: "table", label: "表格", icon: "list" },
  { value: "grid", label: "封面", icon: "album" },
];
const view = ref("table");

/**
 * 表体的高度上限 —— 照清单页同一个法子量，不是 `flex-height` 撑满，
 * 也不是 `100vh` 减一串猜出来的常数（理由见 `docs/界面.md` §4 与清单页那段注释：
 * naive 的 max-height 只管表体、表头另算，而卡片上面每一段的高度都会变）。
 *
 * 这里的差值比清单页多一段：卡片在 `n-tab-pane` 里，卡片与表尾之间那道 gap
 * 是pane 的（8px），不是 `.page` 的（12px），所以取**卡片父级**的 row-gap。
 */
const pageEl = ref(null);
const headEl = ref(null);
const opsEl = ref(null);
const cardEl = ref(null);
const footEl = ref(null);
const tableMax = ref(320);
let resizeWatch = null;

function measureTableMax() {
  const page = pageEl.value;
  const card = cardEl.value;
  if (!page || !card) return;
  const pageRect = page.getBoundingClientRect();
  const cardRect = card.getBoundingClientRect();
  // 另一个标签页/封面视图时卡片不在 DOM 里，量出来是 0，别拿它写值
  if (!pageRect.height || !cardRect.height) return;
  const pageStyle = getComputedStyle(page);
  const paneStyle = getComputedStyle(card.parentElement || page);
  const gap = parseFloat(paneStyle.rowGap) || 0;
  const footH = footEl.value ? footEl.value.getBoundingClientRect().height : 0;
  const cardOuter =
    pageRect.height - (parseFloat(pageStyle.paddingBottom) || 0) - gap - footH -
    (cardRect.top - pageRect.top);
  const cardStyle = getComputedStyle(card);
  const inner =
    cardOuter -
    (parseFloat(cardStyle.paddingTop) || 0) -
    (parseFloat(cardStyle.paddingBottom) || 0) -
    (parseFloat(cardStyle.borderTopWidth) || 0) -
    (parseFloat(cardStyle.borderBottomWidth) || 0);
  const head = card.querySelector("thead");
  const headerH = head ? head.getBoundingClientRect().height : 0;
  const next = Math.max(160, Math.floor(inner - headerH));
  if (Math.abs(next - tableMax.value) > 2) tableMax.value = next;
}

function watchLayout() {
  if (resizeWatch) resizeWatch.disconnect();
  resizeWatch = new ResizeObserver(measureTableMax);
  for (const el of [pageEl, headEl, opsEl, cardEl, footEl]) {
    if (el.value) resizeWatch.observe(el.value);
  }
  nextTick(measureTableMax);
}

/* —— 封面视图的懒挂载 ——
   一页最多 100 格，每格都可能是一个 mp4。100 个 `<video preload="metadata">`
   同时起来 = 100 次 Range 请求一起砸向本机内核（每张封面的首帧都要读文件头），
   界面会在这一屏上卡住手。所以只挂载滚到附近的：其余格子留一枚占位符，
   类型和"不在"照样写在上面，不至于读成空白。 */
const gridEl = ref(null);
const seenIds = ref(new Set());
let tileWatch = null;

function mountTiles() {
  if (view.value !== "grid" || tab.value !== "records") return;
  const root = gridEl.value;
  seenIds.value = new Set();
  if (!root) return;
  if (tileWatch) tileWatch.disconnect();
  tileWatch = new IntersectionObserver(
    (entries) => {
      const added = entries.filter((entry) => entry.isIntersecting);
      if (!added.length) return;
      for (const entry of added) tileWatch.unobserve(entry.target);
      // Set 换整份新对象再赋值：往响应式 Set 里 add 不会惊动模板
      const next = new Set(seenIds.value);
      for (const entry of added) next.add(entry.target.dataset.tile);
      seenIds.value = next;
    },
    { root, rootMargin: "240px" }
  );
  for (const el of root.querySelectorAll("[data-tile]")) tileWatch.observe(el);
}

watch([view, tab, () => data.records.rows], () => nextTick(mountTiles));

function tileReady(row) {
  return seenIds.value.has(String(row.id)) && canPreview(row);
}

/** 没挂载 or 文件不在：给一枚安静的类型符，而不是一片黑或一个红三角。 */
function tileFallbackIcon(row) {
  if (row.file_exists === false) return "folder";
  const tag = previewTag(row);
  if (tag === "video") return "play";
  if (tag === "audio") return "album";
  if (tag === "img") return "image";
  return "download";
}

function onTileOpen(row) {
  if (canPreview(row)) {
    openPreview(row);
    return;
  }
  // 与主页横带同一条分流：文件已不在时不去开资源管理器，也不弹空预览
  if (row.file_exists !== false && row.file_path) openPath(row.file_path);
}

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

const RECORD_TABLE_X = minTableWidth(recordColumns);

/* ---------------------------------------------------------------- 空态分句
   `data.records.count` 是**筛过之后**的条数（后端它跟着 WHERE 走），整张表到底
   有多少条，这个接口没有给。所以这里不假装知道"库里共 N 条"，只说当下这组条件：
   没有任何筛选时它才是真的空表，有筛选时那一档为空是筛选的结果，不是没下过东西。
   （清单页在同一个坑上摔过一次，见笔记 N37。） */
const RECORDS_EMPTY = computed(() => {
  if (!anyFilter.value) {
    return { icon: "download", title: "还没有作品记录", desc: "下载完成的作品会出现在这里" };
  }
  const bits = [];
  if (filtered.value) bits.push(`任务 #${data.records.run_id}`);
  if (authorFiltered.value) bits.push(`「${data.records.author_name || "这位主播"}」`);
  return {
    icon: "filter",
    title: `${bits.join(" · ")} 下没有作品`,
    desc: "把上面的筛选清掉，就能回到整张表",
  };
});

const recordsTabLabel = computed(() =>
  anyFilter.value ? `作品记录（筛出 ${data.records.count}）` : `作品记录（${data.records.count}）`
);

onMounted(() => {
  refreshRuns({ page: 1 });
  refreshRecords({ page: 1 });
  // 主播下拉的选项跟翻页无关，进页面取一次就够（删/清空后 store 会自己再取）
  refreshRecordFilters();
  watchLayout();
});

onBeforeUnmount(() => {
  if (resizeWatch) resizeWatch.disconnect();
  resizeWatch = null;
  if (tileWatch) tileWatch.disconnect();
  tileWatch = null;
});
</script>

<template>
  <div class="page" ref="pageEl" data-page="records">
    <div class="head" ref="headEl">
      <div class="flex items-baseline gap-3">
        <h1 class="t-h2"><TextShimmer>下载记录</TextShimmer></h1>
        <span class="t-aux t-dim">
          <NumberTicker :value="data.runs.count" /> 次任务 ·
          <template v-if="anyFilter">筛出</template>
          <NumberTicker :value="data.records.count" /> 条作品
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
      <!-- ============ 任务历史：流水 + 主从同屏 ============ -->
      <n-tab-pane name="runs" :tab="`任务历史（${data.runs.count}）`">
        <div class="split" :class="{ 'is-solo': !selectedRun }" data-test="runs-split">
          <div class="split-main">
            <div class="tl-card">
              <Timeline
                v-if="runNodes.length"
                :items="runNodes"
                :selected="selectedRunId"
                @select="selectedRunId = $event"
              >
                <template #node="{ item, active }">
                  <div class="run-card" :class="{ active }">
                    <div class="run-line">
                      <span class="num run-id">#{{ item.row.id }}</span>
                      <span class="run-target clip">
                        {{ item.row.target_label || item.row.target_url || "—" }}
                      </span>
                      <span class="num run-time">{{ shortTime(item.row.started_at) }}</span>
                    </div>
                    <div class="run-line sub">
                      <span class="run-type">
                        {{ TYPE_LABELS[item.row.task_type] || item.row.task_type || "—" }}
                      </span>
                      <span
                        v-for="part in runResultText(item.row)"
                        :key="part"
                        class="res"
                        :class="{
                          'res-ok': part.startsWith('✓'),
                          'res-err': part.startsWith('✗'),
                          'res-skip': part.startsWith('⊘'),
                          'res-none': part === '—',
                        }"
                      >{{ part }}</span>
                      <span class="num run-bytes">{{ fmt.fmtBytes(item.row.total_bytes) }}</span>
                    </div>
                  </div>
                </template>
              </Timeline>
              <div v-else class="empty-state" data-test="runs-empty">
                <div class="empty-icon"><AppIcon name="history" :size="32" /></div>
                <div class="empty-title">还没有任务记录</div>
                <div class="empty-desc">去主页粘贴链接开始第一次下载</div>
              </div>
            </div>

            <div class="foot">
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
          </div>

          <!-- 详情列：宽窗常驻在右边，窄窗收到流水下面（一次只操作选中的那条） -->
          <aside v-if="selectedRun" class="side mat-panel" data-test="run-detail">
            <div class="side-head">
              <span class="num side-id">#{{ selectedRun.id }}</span>
              <span class="side-title clip">
                {{ TYPE_LABELS[selectedRun.task_type] || selectedRun.task_type || "任务" }}
              </span>
              <span class="side-tone" :data-tone="runTone(selectedRun)">
                {{ (STATUS_META[selectedRun.status] || { label: selectedRun.status }).label }}
              </span>
            </div>

            <div class="side-target clip2" :title="selectedRun.target_url">
              {{ selectedRun.target_label || selectedRun.target_url || "—" }}
            </div>

            <dl class="side-rows">
              <div class="side-row">
                <dt>开始</dt><dd class="num">{{ selectedRun.started_at || "—" }}</dd>
              </div>
              <div class="side-row">
                <dt>结束</dt><dd class="num">{{ selectedRun.finished_at || "还在跑" }}</dd>
              </div>
              <div class="side-row">
                <dt>耗时</dt><dd class="num">{{ runDuration(selectedRun) || "—" }}</dd>
              </div>
              <div class="side-row">
                <dt>结果</dt>
                <dd class="num side-result">
                  <span class="res res-ok">✓{{ selectedRun.success_count || 0 }}</span>
                  <span class="res res-err">✗{{ selectedRun.failed_count || 0 }}</span>
                  <span class="res res-skip">⊘{{ selectedRun.skipped_count || 0 }}</span>
                  <span class="t-dim">/ {{ selectedRun.total_count || 0 }}</span>
                </dd>
              </div>
              <div class="side-row">
                <dt>体积</dt><dd class="num">{{ fmt.fmtBytes(selectedRun.total_bytes) }}</dd>
              </div>
              <div class="side-row">
                <dt>来源</dt>
                <dd>{{ TRIGGER_LABELS[selectedRun.trigger] || selectedRun.trigger || "—" }}</dd>
              </div>
            </dl>

            <div class="side-ops">
              <n-button
                size="small" type="primary" @click="openDetail(selectedRun)"
                data-test="run-view-records"
              >
                <template #icon><AppIcon name="docs" :size="14" /></template>
                看这批作品
              </n-button>
              <n-button
                size="small" quaternary @click="onDeleteRun(selectedRun)"
                data-test="run-delete"
              >
                <template #icon><AppIcon name="delete" :size="14" /></template>
                删除这条
              </n-button>
            </div>
          </aside>
        </div>
      </n-tab-pane>

      <!-- ============ 作品记录：表格 / 封面 ============ -->
      <n-tab-pane name="records" :tab="recordsTabLabel">
        <div class="record-ops" ref="opsEl">
          <div v-if="filtered" class="filter-bar" data-test="run-filter">
            <AppIcon name="filter" :size="14" />
            <span class="clip">只看任务 #{{ data.records.run_id }} 下的作品</span>
            <n-button quaternary size="tiny" @click="clearRunFilter">显示全部</n-button>
          </div>
          <div v-if="authorFiltered" class="filter-bar" data-test="author-filter">
            <AppIcon name="filter" :size="14" />
            <span class="clip">
              只看「{{ data.records.author_name || data.records.author_uid }}」
            </span>
            <n-button quaternary size="tiny" @click="clearAuthorFilter">清掉</n-button>
          </div>
          <span v-if="!anyFilter"></span>

          <div class="ops-right">
            <div class="seg" data-test="record-views">
              <button
                v-for="item in VIEWS" :key="item.value"
                type="button"
                class="seg-item"
                :class="{ active: view === item.value }"
                :data-view="item.value"
                :aria-pressed="view === item.value"
                @click="view = item.value"
              >
                <AppIcon :name="item.icon" :size="14" />
                {{ item.label }}
              </button>
            </div>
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

        <div v-if="view === 'table'" class="table-card" ref="cardEl">
          <GlowBorder :duration="16" :width="1" :opacity="0.2" />
          <n-data-table
            :columns="recordColumns" :data="data.records.rows" :bordered="false"
            :single-line="false" :row-key="(row) => row.id" size="small"
            :scroll-x="RECORD_TABLE_X" :max-height="tableMax"
            data-test="records-table"
          >
            <template #empty>
              <div class="empty-state" :style="{ minHeight: tableMax + 'px' }"
                   data-test="records-empty">
                <div class="empty-icon"><AppIcon :name="RECORDS_EMPTY.icon" :size="32" /></div>
                <div class="empty-title">{{ RECORDS_EMPTY.title }}</div>
                <div class="empty-desc">{{ RECORDS_EMPTY.desc }}</div>
              </div>
            </template>
          </n-data-table>
        </div>

        <div v-else class="grid-card" ref="gridEl" data-test="records-grid">
          <div v-if="data.records.rows.length" class="tile-grid">
            <GlareCard v-for="row in data.records.rows" :key="row.id" class="tile-shell">
              <div
                class="tile"
                :class="{ 'is-missing': row.file_exists === false }"
                :data-tile="row.id"
                :data-media="row.media_type || ''"
                :data-file-exists="row.file_exists === false ? 'false' : 'true'"
                :title="row.title || ''"
                data-test="grid-item"
                tabindex="0"
                @click="onTileOpen(row)"
                @keydown.enter.prevent="onTileOpen(row)"
              >
                <div class="tile-stage">
                  <video
                    v-if="tileReady(row) && previewTag(row) === 'video'"
                    :src="mediaSrc(row)" class="tile-media" preload="metadata" muted playsinline
                  />
                  <img
                    v-else-if="tileReady(row)"
                    :src="mediaSrc(row)" class="tile-media" alt="" loading="lazy"
                  />
                  <div v-else class="tile-fallback">
                    <AppIcon :name="tileFallbackIcon(row)" :size="20" />
                  </div>
                  <span class="tile-tag num">
                    {{ mediaLabel(row, "作品") }}
                    <template v-if="row.file_exists === false">· 不在</template>
                  </span>
                  <div class="tile-ops">
                    <n-button
                      quaternary circle size="tiny" :disabled="!canPreview(row)"
                      data-test="grid-preview" @click.stop="openPreview(row)"
                    >
                      <template #icon><AppIcon name="view" :size="14" /></template>
                    </n-button>
                    <n-button
                      quaternary circle size="tiny" :disabled="!row.file_path"
                      data-test="grid-open" @click.stop="openPath(row.file_path)"
                    >
                      <template #icon><AppIcon name="openFolder" :size="14" /></template>
                    </n-button>
                    <n-button
                      quaternary circle size="tiny"
                      data-test="grid-delete" @click.stop="onDeleteRecord(row)"
                    >
                      <template #icon><AppIcon name="delete" :size="14" /></template>
                    </n-button>
                  </div>
                </div>
                <div class="tile-info">
                  <div class="tile-title clip2">{{ row.title || "（无标题）" }}</div>
                  <div class="tile-meta">
                    <span class="t-aux t-mute clip">{{ row.author_name || "—" }}</span>
                    <span class="num t-aux t-dim">{{ fmt.fmtBytes(row.file_size) }}</span>
                  </div>
                </div>
              </div>
            </GlareCard>
          </div>
          <div v-else class="empty-state" data-test="records-empty">
            <div class="empty-icon"><AppIcon :name="RECORDS_EMPTY.icon" :size="32" /></div>
            <div class="empty-title">{{ RECORDS_EMPTY.title }}</div>
            <div class="empty-desc">{{ RECORDS_EMPTY.desc }}</div>
          </div>
        </div>

        <div class="foot" ref="footEl">
          <n-button
            v-if="data.records.count" quaternary size="small" @click="askClearRecords"
            data-test="records-clear"
          >
            <template #icon><AppIcon name="delete" :size="14" /></template>
            清空下载记录
          </n-button>
          <span v-else class="t-aux t-dim">{{ RECORDS_EMPTY.title }}</span>
          <Pager
            v-if="data.records.pages > 1"
            :page="data.records.page" :pages="data.records.pages"
            :count="data.records.count" @change="onRecordsPage"
          />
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
   内部的表格/网格才会自己滚 */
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
/* 作品记录页的控件行：左边是筛选条，右边是视图切换 + 两个下拉 */
.record-ops {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
}
.ops-right {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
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
  max-width: 320px;
}

/* ------------------------------------------------------------------ 任务历史
   主从同屏：左边流水（自己滚），右边详情（常驻）。窄窗收成一列，
   详情跟在流水下面 —— 宁肯多滚一段，也不把它藏进抽屉：抽屉一开，
   左边那条列表就看不见了，而对账时两边要来回看好几趟。 */
.split {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: var(--sp-md);
}
.split.is-solo {
  grid-template-columns: minmax(0, 1fr);
}
.split-main {
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
  min-width: 0;
  min-height: 0;
}
.tl-card {
  position: relative;
  flex: 0 1 auto;
  /* 四条任务不配拥有一个通高的空盒（清单页同一条口径：卡片按内容收）。
     窗口一矮时它收缩、自己在里面滚；极矮才由整页滚动兜底。 */
  min-height: 160px;
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
  box-shadow: inset 0 1px 0 var(--edge-top);
  overflow-y: auto;
  overflow-x: hidden;
}
.run-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 5px 8px;
  border-radius: var(--r-md);
  transition: background var(--mo-fast) var(--ease);
}
.tl-card :deep(.tl-row:hover .run-card) {
  background: var(--bg-hover);
}
.run-card.active {
  background: var(--brand-soft);
  box-shadow: inset 2px 0 0 var(--brand);
}
.run-line {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: var(--text-1);
}
.run-line.sub {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-3);
}
.run-id {
  color: var(--text-3);
  flex: none;
}
.run-target {
  flex: 1 1 auto;
  min-width: 0;
}
.run-time {
  flex: none;
  color: var(--text-3);
}
.run-type {
  flex: none;
}
.run-bytes {
  flex: none;
  margin-left: auto;
  color: var(--text-3);
}

.side {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  /* 与左边那条流水一样按内容收：两栏都是"这台机器现在的读数"，
     谁也不该为了对齐底边把自己撑成一个空盒。 */
  align-self: start;
  min-height: 0;
  padding: var(--pad-panel);
  overflow-y: auto;
}
.side-head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
}
.side-id {
  color: var(--text-3);
  font-size: var(--fs-aux);
  flex: none;
}
.side-title {
  flex: 1 1 auto;
  min-width: 0;
  font-size: var(--fs-h3);
  line-height: var(--lh-h3);
  font-weight: var(--fw-medium);
  color: var(--text-1);
}
/* 状态写在详情列，所以它得是文字而不只是一颗点（点上没有 aria 读不出来） */
.side-tone {
  flex: none;
  padding: 1px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
}
.side-tone[data-tone="ok"] { color: var(--ok); border-color: var(--ok); background: var(--ok-soft); }
.side-tone[data-tone="err"] { color: var(--err); border-color: var(--err); background: var(--err-soft); }
.side-tone[data-tone="warn"] { color: var(--warn); border-color: var(--warn); background: var(--warn-soft); }
.side-tone[data-tone="live"] { color: var(--alt); border-color: var(--alt); background: var(--alt-soft); }
.side-target {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
  word-break: break-all;
}
.side-rows {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
}
.side-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-sm);
  padding: 3px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.side-row:last-child {
  border-bottom: none;
}
.side-row dt {
  color: var(--text-3);
  flex: none;
}
.side-row dd {
  margin: 0;
  color: var(--text-1);
  text-align: right;
}
.side-result {
  display: inline-flex;
  gap: var(--sp-sm);
  align-items: baseline;
}
.side-ops {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-sm);
  /* 不 pin 到面板底边：这一列只有六行事实，按钮浮在 500px 之外就成了
     整个面板的页脚，而不是这条任务的出口。 */
  margin-top: var(--sp-sm);
  flex: none;
}

/* ------------------------------------------------------------------ 作品记录
   卡片按内容收（表格）/ 吃满剩余高度（封面）：
   · 表格里 10 行放不满一屏时，让卡片收缩、把空处留给页底，比撑成一个通高空盒好读；
   · 封面网格反过来 —— 它就是那一排影像，band 空着是"这一批还没下"的意思，
     所以井底铺满，格子在里面对齐自己的轨道。 */
.table-card {
  position: relative;
  flex: 0 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
  box-shadow: inset 0 1px 0 var(--edge-top);
  overflow: hidden;
}
.grid-card {
  position: relative;
  flex: 1 1 auto;
  min-height: 200px;
  padding: var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-well);
  box-shadow: inset 0 2px 6px var(--well-depth);
  overflow-y: auto;
  overflow-x: hidden;
}
.tile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(188px, 1fr));
  gap: var(--sp-md);
  align-content: start;
}
.tile-shell {
  border-radius: var(--r-md);
}
.tile {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-surface);
  cursor: pointer;
  overflow: hidden;
}
.tile:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.tile-stage {
  position: relative;
  aspect-ratio: 16 / 10;
  background: var(--media-bg);
  overflow: hidden;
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
/* 操作浮在封面上：默认不占视线，指针或键盘落到这一格才出现 */
.tile-ops {
  position: absolute;
  top: 6px;
  right: 6px;
  display: flex;
  gap: 2px;
  opacity: 0;
  transition: opacity var(--mo-fast) var(--ease);
}
.tile:hover .tile-ops,
.tile:focus-within .tile-ops,
.tile:focus-visible .tile-ops {
  opacity: 1;
}
.tile-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px 8px;
  min-width: 0;
}
/* 两行的省略号：抖音作品标题常常是一整句话，一行截断会把关键词切掉；
   单行的 `.clip`（全局那条）管的是表格里那种必须一行的列。 */
.clip2 {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  word-break: break-word;
}
.tile-title {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-1);
}
.tile-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  min-width: 0;
}
/* 文件不在：虚线边 + 角标那句"不在"，跟主页横带同一套说法（不是一片黄） */
.is-missing {
  border-style: dashed;
}
.is-missing .tile-tag {
  color: var(--text-3);
}

/* 表尾：左边是清空，右边是分页，两个动作挨在一起才认得出是一组 */
.foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  flex: none;
}

/* 窄窗：头部、控件行、表尾改成上下堆叠，主从列收成一列 */
@media (max-width: 1120px) {
  .split {
    grid-template-columns: minmax(0, 1fr);
  }
  .side {
    max-height: none;
  }
}
@media (max-width: 720px) {
  .page {
    padding: var(--sp-md) var(--sp-md) var(--sp-lg);
  }
  .head,
  .foot,
  .record-ops {
    align-items: flex-start;
    flex-direction: column;
  }
  .ops-right {
    margin-left: 0;
    flex-wrap: wrap;
  }
}
</style>

<style>
/* —— 结果行：成功/失败/跳过彩色符号（流水、详情、表格都用这一套）—— */
.res { font-weight: 600; }
.res-ok { color: var(--ok); }
.res-err { color: var(--err); }
.res-skip { color: var(--text-3); }
.res-none { color: var(--text-3); }

/* —— 空状态 —— */
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px var(--sp-md);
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
</style>
