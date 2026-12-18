<script setup>
/**
 * 下载记录 —— 两个标签：任务历史（流水 + 右侧详情）/ 作品记录（表格 · 封面两种视图）。
 *
 * 数据在 P2 阶段就落库了，但界面一直没有入口：用户看不到"下过什么、每次跑了多久"。
 * 从任务历史可以跳到该次任务的作品明细 —— 排查"这一批到底下了几个"靠它。
 *
 * 取数是**服务端分页 + 前端无限滚动**：两张表只会越来越长，一次拉全量迟早会卡；
 * 界面每次追加一批（store 的 page/page_size 口径），滚到接近底部自动取下一页，
 * 不再有页码与分页条。筛选/排序一变仍由 store 回到第 1 页重来。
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
import { computed, defineAsyncComponent, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { NButton, NSelect, NTabPane, NTabs, NTooltip } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import GlowBorder from "../components/inspira/GlowBorder.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import Timeline from "../components/inspira/Timeline.vue";
import { canPreview, mediaLabel } from "../utils/media";
import {
  clearRecords,
  clearRuns,
  confirmAction,
  data,
  deleteRecord,
  deleteRun,
  fmt,
  loadMoreRecords,
  loadMoreRuns,
  MEDIA_KINDS,
  notify,
  openPath,
  RECORD_SORTS,
  refreshRecordFilters,
  refreshRecords,
  refreshRuns,
  resumeTask,
  taskTypeLabel,
} from "../api";

// 默认停在「任务历史」：作品表格、封面网格与预览弹窗都按需加载，切到对应视图才拉 chunk。
const DataTableHost = defineAsyncComponent(() => import("../components/DataTableHost.vue"));
const MediaGrid = defineAsyncComponent(() => import("../components/MediaGrid.vue"));
const MediaPreview = defineAsyncComponent(() => import("../components/MediaPreview.vue"));

const tab = ref("runs");

/* —— 作品预览弹窗：与主页「最近下载」共用同一个组件 —— */
const previewShow = ref(false);
const previewRow = ref(null);
const previewMounted = ref(false);
watch(previewShow, (open) => { if (open) previewMounted.value = true; });

function openPreview(row) {
  previewRow.value = row;
  previewShow.value = true;
}

async function openDetail(row) {
  await refreshRecordsView({ page: 1, run_id: row.id });
  tab.value = "records";
}

const TRIGGER_LABELS = { manual: "界面", cli: "命令行" };

const STATUS_META = {
  running: { label: "进行中" },
  completed: { label: "已完成" },
  cancelled: { label: "已取消" },
  failed: { label: "失败" },
  success: { label: "成功" },
  skipped: { label: "已跳过" },
  partial: { label: "部分成功" },
};

/**
 * 状态 → 语义档。与任务流水那颗点是同一套（`runTone` 也走这四个 + idle）：
 * 全站只有一种"状态靠颜色说"的语言，界面才不会一处一色。
 */
const STATUS_TONE = {
  running: "live", completed: "ok", success: "ok",
  failed: "err", partial: "warn", cancelled: "warn", skipped: "idle",
};

/**
 * 状态格：一颗点 + 一个词。
 *
 * 原来是 Naive 的圆角 Tag —— 一列十行看下来是十个彩色胶囊，整张表的重量
 * 全压在这一列上；而这台机器上"点"才是通用的状态语言（顶栏流水线的节点、
 * 任务流水、走带条都是点）。点承担颜色、词承担说清，两件事各归各位。
 * 样式在文件末尾的无分层块里（单元格由 n-data-table 渲染，scoped 选不中）。
 */
function statusCell(row) {
  const meta = STATUS_META[row.status] || { label: row.status || "—" };
  return h("span", { class: "st", "data-tone": STATUS_TONE[row.status] || "idle" }, [
    h("i", { class: "st-dot" }),
    h("span", { class: "st-text" }, meta.label),
  ]);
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
            disabled, onClick, "data-test": testId, "aria-label": tip,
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
  refreshRecordsView({ page: 1, run_id: 0 });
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

/** 截断提示那一项的哨兵值：不是真主播，disabled 选不中，
 * 也不会被 `u:` / `n:` 前缀的选中态回显误认。 */
const AUTHOR_MORE = "__more__";

const authorOptions = computed(() => {
  const list = data.recordAuthors.map((item) => ({
    label: `${item.name}（${item.count}）`,
    value: encodeAuthor(item),
  }));
  /* 下拉有上限（内核 RECORD_AUTHOR_LIMIT = 200，T13）：截断时补一行说明，
     否则看着像"库里就这些人"。 */
  const rest = data.recordAuthorTotal - data.recordAuthors.length;
  if (rest > 0) {
    list.push({ label: `还有 ${rest} 位未列出`, value: AUTHOR_MORE, disabled: true });
  }
  return [{ label: "全部主播", value: "" }, ...list];
});

/* 选中态从 store 里回显的那两个字段推回来 —— refreshRecords 是整份替换
   data.records 的，本地另存一份选中值会在翻页后被冲掉。 */
const authorValue = computed(() => {
  if (data.records.author_uid) return `u:${data.records.author_uid}`;
  if (data.records.author_name) return `n:${data.records.author_name}`;
  return "";
});

const authorFiltered = computed(() => Boolean(authorValue.value));

/* —— 按作品类型筛选 ——
   档位与翻译复用媒体库那套 `MEDIA_KINDS`（界面词汇与数据词汇之间唯一的一层
   翻译，「图片」一档同样摊成 image_album,image 发给后端），选项上的计数来自
   本页已经会拉的 `/api/records/filters`（`data.recordTypes`），不另发请求。
   选中态**不读回显**：后端把 `media_type` 归并成规范形（「image_album,image」）
   整份替换进 slice，直接当 value 用会让下拉在取数回来那一刻失去匹配 ——
   所以本地留一份档位值（与 N25 那条同源，但方向相反：那边是别让临时参数
   固化成全局，这边是回显形状与控件形状对不上）。翻页与任务跳转都沿用
   当前档位，撤销只在那枚芯片的叉上。 */
const typeKind = ref("all");

const typeOptions = computed(() =>
  MEDIA_KINDS.map((kind) => {
    const n = kind.types.length
      ? kind.types.reduce((sum, t) => sum + (Number(data.recordTypes[t]) || 0), 0)
      : Object.values(data.recordTypes).reduce((sum, v) => sum + (Number(v) || 0), 0);
    return { label: `${kind.label}（${n}）`, value: kind.value };
  })
);

const typeFiltered = computed(() => typeKind.value !== "all");
const typeLabel = computed(
  () => MEDIA_KINDS.find((k) => k.value === typeKind.value)?.label || "类型"
);

async function onTypeFilter(value) {
  typeKind.value = value || "all";
  const kind = MEDIA_KINDS.find((k) => k.value === typeKind.value) || MEDIA_KINDS[0];
  await refreshRecordsView({ page: 1, media_type: kind.types.join(",") });
}

function clearTypeFilter() {
  onTypeFilter("all");
}

const anyFilter = computed(
  () => filtered.value || authorFiltered.value || typeFiltered.value
);

const sortValue = computed(
  () => `${data.records.order || "published"}:${data.records.dir || "desc"}`
);

async function onAuthorFilter(value) {
  await refreshRecordsView({ page: 1, ...decodeAuthor(value) });
}

async function onSortChange(value) {
  await refreshRecordsView({ page: 1, sort: value });
}

function clearAuthorFilter() {
  refreshRecordsView({ page: 1, author_uid: "", author_name: "" });
}

const refreshing = ref(false);

/** 刷新 = 两张表都回第 1 页重来（无限滚动后 slice.page 是已加载页，不能沿用）。 */
async function reloadAll() {
  if (refreshing.value) return;
  refreshing.value = true;
  try {
    resetListScroll();
    await Promise.all([
      refreshRuns({ page: 1 }),
      refreshRecords({ page: 1 }),
      refreshRecordFilters(),
    ]);
  } finally {
    refreshing.value = false;
  }
}

async function onDeleteRecord(row) {
  const result = await deleteRecord(row.id);
  if (result.ok) notify(true, "已删除这条记录", "磁盘上的文件没有动");
}

async function onDeleteRun(row) {
  const result = await deleteRun(row.id);
  if (result.ok) notify(true, `已删除任务 #${row.id}`, "该任务下的作品记录保留");
}

/**
 * 记录页「继续下载」：把一条被停止的任务交给内核重跑（断点续传）。
 *
 * 只在 `resumable` 的行上渲染这个入口（布尔由 `/api/runs` 每行回显，
 * 判据——哪些状态、哪些类型可续——只在内核那一处，界面不自带词表）。
 * 按钮**不置灰**：置灰的 Naive 按钮在 Chrome 下不触发 hover，tooltip 是死的；
 * 忙或校验不过时内核回准话，由 resumeTask 翻成通知（与 home-start 同风格）。
 */
async function onResumeRun(row) {
  await resumeTask(row.id);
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
  await refreshRecordsView({ page: 1 });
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

/** 数据集身份：换筛选/换排序才变。无限滚动追加行不改身份，MediaGrid 的
 *  失败档案与在飞缩略图因此不会被每一批新行清空。 */
const recordsDatasetKey = computed(() => [
  data.records.run_id, data.records.author_uid, data.records.author_name,
  data.records.media_type, data.records.order, data.records.dir,
].join("|"));

/**
 * 表体的高度上限 —— 照清单页同一个法子量，不是 `flex-height` 撑满，
 * 也不是 `100vh` 减一串猜出来的常数（理由见 `docs/ui.md` §4 与清单页那段注释：
 * naive 的 max-height 只管表体、表头另算，而卡片上面每一段的高度都会变）。
 *
 * 这里的差值比清单页多一段：卡片在 `n-tab-pane` 里，卡片与表尾之间那道 gap
 * 是pane 的（8px），不是 `.page` 的（12px），所以取**卡片父级**的 row-gap。
 */
const pageEl = ref(null);
const headEl = ref(null);
const opsEl = ref(null);
const cardEl = ref(null);
const gridCardEl = ref(null);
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
  /* 卡片这一版是**铺满**的（`flex: 1 1 auto`），高度就是页面剩下的空间 ——
     直接读卡片自己的盒子，比"页面高减去上面那一串"稳：串算里任何一项变了
     （页头换行、控制带折行、说明长了一行）都要等一次 ResizeObserver 才追上，
     而卡片盒子永远是当下的真值。取两者较小值，串算留着当上限。 */
  const cardOuter = Math.min(
    cardRect.height,
    pageRect.height - (parseFloat(pageStyle.paddingBottom) || 0) - gap - footH -
      (cardRect.top - pageRect.top)
  );
  const cardStyle = getComputedStyle(card);
  const inner =
    cardOuter -
    (parseFloat(cardStyle.paddingTop) || 0) -
    (parseFloat(cardStyle.paddingBottom) || 0) -
    (parseFloat(cardStyle.borderTopWidth) || 0) -
    (parseFloat(cardStyle.borderBottomWidth) || 0);
  const head = card.querySelector("thead");
  const headerH = head ? head.getBoundingClientRect().height : 0;
  let next = Math.max(160, Math.floor(inner - headerH));
  /* 对齐到整行：不对齐时表格体的下边界会从某一行中间切过去，屏幕上留一条
     "半行"（2026-10-07 铺满之后才暴露 —— 按内容收的时候卡片高恒等于内容高，
     量出来必然正好够，一旦改成铺满就会差几十像素）。 */
  const rowEl = card.querySelector("tbody tr");
  const rowH = rowEl ? rowEl.getBoundingClientRect().height : 0;
  if (rowH > 1) next = Math.round(Math.floor(next / rowH) * rowH);
  if (Math.abs(next - tableMax.value) > 2) tableMax.value = next;
}

function watchLayout() {
  if (resizeWatch) resizeWatch.disconnect();
  resizeWatch = new ResizeObserver(() => {
    measureTableMax();
    measureGridWindow();
  });
  for (const el of [pageEl, headEl, opsEl, cardEl, gridCardEl, footEl]) {
    if (el.value) resizeWatch.observe(el.value);
  }
  nextTick(() => {
    measureTableMax();
    measureGridWindow();
  });
}

/* ---------------------------------------------------------- 封面虚拟窗口
   无限滚动把 rows 越攒越多，但墙上只挂"可视区 ±2 行"：上下各一根撑杆撑住
   整面墙的高度，滚动条长度与手感跟全量铺开时一致，DOM 与 MediaGrid 的缩略图
   对账却只面对一屏 —— 与媒体库（MediaView）同一条做法。三个数全靠量：
   `gridCols` 读 grid-template-columns，`gridRowStride` 量第一格高 + 行距，
   `gridViewH` 读卡片可视高；格子高只由列宽决定，所以量一次就稳。 */
const gridScrollTop = ref(0);
const gridViewH = ref(0);
const gridCols = ref(1);
const gridRowStride = ref(0);
const gridRowGap = ref(0);
const GRID_OVERSCAN = 2;
let lastGridRow = -1;

const gridTotalRows = computed(() =>
  Math.ceil(data.records.rows.length / Math.max(1, gridCols.value))
);
const gridStartRow = computed(() => {
  if (!gridRowStride.value) return 0;
  const raw = Math.max(0, Math.floor(gridScrollTop.value / gridRowStride.value) - GRID_OVERSCAN);
  // 行数变少（清空/筛选收窄）时把起点夹回内容范围，否则窗口会切到空气里
  return Math.min(raw, Math.max(0, gridTotalRows.value - 1));
});
const gridEndRow = computed(() => {
  if (!gridRowStride.value) return gridTotalRows.value;
  const span = Math.ceil(gridViewH.value / gridRowStride.value) + GRID_OVERSCAN * 2 + 1;
  return Math.min(gridTotalRows.value, gridStartRow.value + span);
});
/** 交给 MediaGrid 的那一小段：整行切，否则窗口一挪首行会从第二列开始排。 */
const gridWindowRows = computed(() => {
  const list = data.records.rows;
  if (!list.length || !gridRowStride.value) return list;
  const cols = Math.max(1, gridCols.value);
  return list.slice(gridStartRow.value * cols, gridEndRow.value * cols);
});
const gridTopStrut = computed(() => gridStartRow.value * gridRowStride.value);
const gridBottomStrut = computed(() =>
  Math.max(0, (gridTotalRows.value - gridEndRow.value) * gridRowStride.value + gridRowGap.value)
);

function measureGridWindow() {
  const card = gridCardEl.value;
  if (!card || !card.clientHeight) return;
  gridViewH.value = card.clientHeight;
  const grid = card.querySelector(".media-grid");
  if (!grid) return;
  const template = getComputedStyle(grid).gridTemplateColumns;
  const n = template.split(" ").filter(Boolean).length;
  if (n > 0 && n !== gridCols.value) gridCols.value = n;
  const tile = grid.querySelector("[data-tile]");
  if (tile) {
    const gap = parseFloat(getComputedStyle(grid).rowGap) || 0;
    gridRowGap.value = gap;
    const stride = tile.getBoundingClientRect().height + gap;
    if (Math.abs(stride - gridRowStride.value) > 0.5) gridRowStride.value = stride;
  }
  if (gridRowStride.value > 0) {
    const row = Math.floor(card.scrollTop / gridRowStride.value);
    lastGridRow = row;
    const snapped = row * gridRowStride.value;
    if (snapped !== gridScrollTop.value) gridScrollTop.value = snapped;
  }
}

function syncGridScroll() {
  const card = gridCardEl.value;
  if (!card) return;
  const stride = gridRowStride.value;
  if (stride > 0) {
    const row = Math.floor(card.scrollTop / stride);
    if (row !== lastGridRow) {
      lastGridRow = row;
      gridScrollTop.value = row * stride;
    }
  } else if (gridScrollTop.value !== card.scrollTop) {
    gridScrollTop.value = card.scrollTop;
  }
}

function resetGridWindowTop() {
  gridScrollTop.value = 0;
  lastGridRow = 0;
}

/* ---------------------------------------------------------- 无限滚动
   任务历史在 `.tl-card` 里滚，作品记录在表格体（虚拟列表的 `.v-vl`，非虚拟时
   退回 `.n-scrollbar-container`）或封面网格的 `.grid-card` 里滚。三者都是本页
   后代，所以只在 `.page` 上挂一个捕获阶段的 scroll 监听，并在 rAF 里合并处理
   （滚动事件一帧能来好几次，没必要每次都量一遍 DOM）。
   判据两条：离底 <=160px 触发下一页；容器还没撑出滚动条时也触发（否则用户没处滚）。 */
const MORE_MARGIN = 160;
const RETRY_COOLDOWN_MS = 1200;
const loadingRuns = ref(false);
const loadingRecords = ref(false);
let loadRetryAfter = 0;

function nearBottom(el) {
  return Boolean(el) && el.scrollHeight - el.scrollTop - el.clientHeight <= MORE_MARGIN;
}

function runsBox() {
  return pageEl.value ? pageEl.value.querySelector(".tl-card") : null;
}

/** 表格体滚动容器：开启虚拟滚动后是 `.v-vl`，没有虚拟滚动时是 Naive 的
 *  `.n-scrollbar-container`；两种都认，免得依赖某一种内部结构。 */
function tableBox() {
  const root = pageEl.value;
  if (!root) return null;
  const table = root.querySelector('[data-test="records-table"]');
  if (!table) return null;
  return table.querySelector(".v-vl") || table.querySelector(".n-scrollbar-container");
}

function recordsBox() {
  if (!pageEl.value) return null;
  if (view.value === "table") return tableBox();
  return pageEl.value.querySelector(".grid-card");
}

/** 换筛选/排序/从任务跳进来：先把记录列表滚回顶部再重取第 1 页。
 *  否则用户原本停在底部，新结果一回来就"贴底"触发无限滚动，一口气把新条件
 *  下面的所有页全拉下来。 */
async function refreshRecordsView(patch = {}) {
  const box = recordsBox();
  if (box) box.scrollTop = 0;
  resetGridWindowTop();
  return refreshRecords(patch);
}

async function fillRuns() {
  if (loadingRuns.value || tab.value !== "runs") return;
  if (performance.now() < loadRetryAfter) return;
  if (!nearBottom(runsBox())) return;
  loadingRuns.value = true;
  try {
    while (data.runs.page < data.runs.pages) {
      const el = runsBox();
      if (!el || !nearBottom(el)) break;
      const before = data.runs.page;
      await loadMoreRuns();
      await nextTick();
      if (data.runs.page <= before) {
        // 失败 / 被更新的刷新顶掉：别在触底处每帧重试
        loadRetryAfter = performance.now() + RETRY_COOLDOWN_MS;
        break;
      }
    }
  } finally {
    loadingRuns.value = false;
  }
}

/** 封面网格是异步组件：切到封面视图的头一两帧 `.grid-card` 里还没格子，
 *  此时量 scrollHeight 会误判成"没撑满"，一进封面就自动多拉一页。等格子真的
 *  落进 DOM 再量（最多等 30 帧，超时就当没准备好）。 */
async function waitForGridItems() {
  for (let i = 0; i < 30; i += 1) {
    const card = pageEl.value ? pageEl.value.querySelector(".grid-card") : null;
    if (!card) return false;
    if (!data.records.rows.length || card.querySelector('[data-test="grid-item"]')) {
      return true;
    }
    await new Promise((resolve) => requestAnimationFrame(resolve));
  }
  return false;
}

async function fillRecords() {
  if (loadingRecords.value || tab.value !== "records") return;
  if (performance.now() < loadRetryAfter) return;
  loadingRecords.value = true;
  try {
    if (view.value === "grid") {
      if (!(await waitForGridItems())) return;
      if (!gridRowStride.value) measureGridWindow();
      if (tab.value !== "records" || view.value !== "grid") return;
    }
    if (!nearBottom(recordsBox())) return;
    while (data.records.page < data.records.pages) {
      const el = recordsBox();
      if (!el || !nearBottom(el)) break;
      const before = data.records.page;
      await loadMoreRecords();
      await nextTick();
      if (data.records.page <= before) {
        loadRetryAfter = performance.now() + RETRY_COOLDOWN_MS;
        break;
      }
    }
  } finally {
    loadingRecords.value = false;
  }
}

let scrollRaf = 0;
let scrollTarget = "";

function onPageScroll(event) {
  const el = event.target;
  if (!(el instanceof HTMLElement)) return;
  if (el.classList.contains("grid-card")) scrollTarget = "grid";
  else if (el.classList.contains("tl-card")) scrollTarget = "runs";
  else if (el.closest('[data-test="records-table"]')
           && (el.classList.contains("v-vl") || el.classList.contains("n-scrollbar-container"))) {
    scrollTarget = "table";
  } else return;
  if (scrollRaf) return;
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0;
    const kind = scrollTarget;
    scrollTarget = "";
    if (kind === "grid") {
      syncGridScroll();
      fillRecords();
    } else if (kind === "runs") {
      fillRuns();
    } else if (kind === "table") {
      fillRecords();
    }
  });
}

function resetListScroll() {
  const root = pageEl.value;
  if (!root) return;
  const boxes = [root.querySelector(".tl-card"), root.querySelector(".grid-card"), tableBox()];
  for (const el of boxes) if (el) el.scrollTop = 0;
  resetGridWindowTop();
}

function onTableReady() {
  nextTick(() => {
    measureTableMax();
    fillRecords();
  });
}

/* 数据这一路也要盯一次：ResizeObserver 管的是"盒子变了"，管不到"内容变了但盒子
   没变"那一档；追加/筛选重置后顺手补一次"容器还没撑满就继续取"的判据。
   表格体上限只由卡片盒子决定，行数变多不会改它 —— 不必每批重算（那会在滚动
   加载的路径上反复量 rect 逼重排）。 */
watch(
  () => data.records.rows,
  async () => {
    await nextTick();
    if (!data.records.rows.length) resetGridWindowTop();
    if (tab.value === "records") fillRecords();
  }
);
watch(
  () => data.runs.rows,
  async () => {
    await nextTick();
    if (tab.value === "runs") fillRuns();
  }
);
watch(gridCols, () => {
  if (view.value === "grid") nextTick(measureGridWindow);
});

/* 卡片是 `v-if` 挂的：进页面时默认停在「任务历史」，这块卡片那一帧还没进 DOM，
   `watchLayout` 那次接线就落空了（`el.value` 是 null，直接跳过）。所以 ref 一有值
   就重新接一遍；标签一变也接一遍（naive 的 pane 用显示/隐藏切换，元素还在、
   盒子从 0 变正，而观察器不一定会报这一下）。
   不补这一步的症状很具体：表格体上限永远停在初值 320，屏幕上留一条切一半的行
   （2026-10-07 用户截图之外自查发现的）。 */
watch(cardEl, (el) => {
  if (el) nextTick(watchLayout);
});
watch(gridCardEl, (el) => {
  if (!el) return;
  nextTick(() => {
    watchLayout();
    measureGridWindow();
  });
});
watch(tab, async () => {
  await nextTick();
  watchLayout();
  if (tab.value === "runs") fillRuns();
  else fillRecords();
});
watch(view, async () => {
  await nextTick();
  if (view.value === "table") {
    measureTableMax();
  } else {
    // 封面是新建的 DOM 节点（scrollTop 从 0 开始），窗口几何重新量一遍
    resetGridWindowTop();
    gridRowStride.value = 0;
    gridCols.value = 1;
    measureGridWindow();
  }
  fillRecords();
});

/* 封面视图的懒挂载、缺文件三态、点击分流都不在这儿了 ——
   整块搬进 components/MediaGrid.vue，与「媒体库」页共用一份。
   那边自己管观察器与占位符，这边只把 rows 递进去、接住 open 事件。 */

/* 列宽合计要容得下默认窗口（1320×880 的可视区约 1060）：一超，右侧固定列就会
   盖住邻居的尾巴，鼠标悬浮时那列文字还会从半透明的固定列底下透出来。
   这一版把「大小 + 分辨率」并成一列规格、两列时间各收窄 42px —— 合计 962，
   比上一版还少 70，多出来的全给标题列（`minWidth` 那格会自己吃掉剩余宽度）。 */

/**
 * 时间列：`2026-10-04 22:21:31` → `10-04 22:21`。
 *
 * 年份与秒在这张表里没有用：同一屏里年份一定相同、秒永远读不到，而它们
 * 把两列各撑到 160px —— 那是从标题手里抢来的宽度（用户 2026-10-07 的原话：
 * 「标题可以不用显示全，放在上面有 tooltip 就行」，反过来也成立：
 * 时间不该占掉标题的地方）。完整值留在原生 title 里，问的时候它一定在。
 */
function stampCell(value) {
  const text = String(value || "").trim();
  if (!text) return h("span", { class: "num t-aux t-dim" }, "—");
  return h(
    "span",
    { class: "num t-aux t-mute stamp", title: text },
    text.length >= 16 ? text.slice(5, 16) : text
  );
}

/**
 * 规格格：`2160×3840 · 1.4 MB`。
 *
 * 分辨率与体积回答的是同一个问题（这个文件多大多清楚），拆成两列等于问两遍，
 * 还各占 80~96px。合成一格之后只剩一个右对齐的读数，扫起来是一列数字。
 * 缺分辨率的照样把体积写出来 —— 不整格消失（那会让整行看起来断了一截）。
 */
function specCell(row) {
  const size = fmt.fmtBytes(row.file_size);
  const res = row.width && row.height ? `${row.width}×${row.height}` : "";
  if (!res) return h("span", { class: "num t-aux t-dim", title: size }, size);
  return h("span", { class: "spec" }, [
    h("span", { class: "num t-aux t-mute", title: "分辨率" }, res),
    h("span", { class: "spec-sep" }, "·"),
    h("span", { class: "num t-aux t-mute", title: "文件体积" }, size),
  ]);
}

/**
 * 行状态：给整行挂一个 `tone-*`，由它给首个单元格画一道 2px 的脊。
 *
 * 状态列在右起第六格，十行扫下来眼睛要横着走一遍；脊把同一件事写在行的入口，
 * 竖着扫一眼就知道这一批里有几条红的。与顶栏流水线、任务流水是同一套颜色。
 */
function rowProps(row) {
  return { class: `rec-row tone-${STATUS_TONE[row.status] || "idle"}` };
}

const recordColumns = [
  {
    title: "标题", key: "title", minWidth: 200,
    ellipsis: { tooltip: true },
    render: (row) => h("span", { class: "cell-title" }, row.title || "（无标题）"),
  },
  {
    title: "主播", key: "author_name", width: 108,
    ellipsis: { tooltip: true },
    // 按一次任务筛完常常只剩一位主播，十行同名是常态；它再跟标题一样亮，
    // 整张表就成了同一句话重复十遍。降到次级字号与色（理由见 2026-10-04 那版）。
    render: (row) => h("span", { class: "t-aux t-mute" }, row.author_name || "—"),
  },
  {
    title: "类型", key: "media_type", width: 58,
    render: (row) => h("span", { class: "t-aux t-mute" }, mediaLabel(row, "—")),
  },
  { title: "状态", key: "status", width: 92, render: statusCell },
  { title: "规格", key: "spec", width: 172, align: "right", render: specCell },
  {
    title: "发布", key: "published_at", width: 118, align: "right",
    render: (row) => stampCell(row.published_at),
  },
  {
    title: "下载", key: "downloaded_at", width: 118, align: "right",
    render: (row) => stampCell(row.downloaded_at),
  },
  {
    title: "操作", key: "actions", width: 96, align: "right", fixed: "right",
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
  if (typeFiltered.value) bits.push(`${typeLabel.value}类型`);
  return {
    icon: "filter",
    title: `${bits.join(" · ")} 下没有作品`,
    desc: "把上面的筛选清掉，就能回到整张表",
  };
});

const recordsTabLabel = computed(() =>
  anyFilter.value ? `作品记录（筛出 ${data.records.count}）` : `作品记录（${data.records.count}）`
);

/**
 * 已加载作品的总字节数。页头读数要回答的是"眼下已经搬进列表的东西有多大"，
 * 不是"库里一共多少" —— 后者得再开一个聚合查询，而记录页每加载一批就要重取一次。
 * 已加载行相加是这个页面已经拿到的数据，不额外发请求。
 */
const loadedBytes = computed(() =>
  data.records.rows.reduce((sum, row) => sum + (Number(row.file_size) || 0), 0)
);

onMounted(async () => {
  // 主播下拉的选项与已加载多少条无关，进页面取一次就够（删/清空后 store 会自己再取）
  refreshRecordFilters();
  watchLayout();
  await Promise.all([refreshRuns({ page: 1 }), refreshRecords({ page: 1 })]);
  await nextTick();
  measureTableMax();
  fillRuns();
});

onBeforeUnmount(() => {
  if (resizeWatch) resizeWatch.disconnect();
  resizeWatch = null;
});
</script>

<template>
  <div class="page" ref="pageEl" data-page="records" @scroll.capture.passive="onPageScroll">
    <div class="head" ref="headEl">
      <div class="head-id">
        <h1 class="t-h1"><TextShimmer>下载记录</TextShimmer></h1>
        <p class="head-sub">每次任务的去向，每个作品的落点。</p>
      </div>

      <!-- 读数条：这台机器的三个数。原来是"4 次任务 · 68 条作品"一句灰字，
           跟标题挤在一行、谁都没把话说清；现在是三个"数字在上、标签在下"的
           仪表位，走 display 字体（数字有专门的字，见 docs/design-system.md §4）。 -->
      <div class="head-meta">
        <div class="readout" data-test="records-readout">
          <span class="rv">
            <b class="rv-num num"><NumberTicker :value="data.runs.count" /></b>
            <i>任务</i>
          </span>
          <span class="rv">
            <b class="rv-num num"><NumberTicker :value="data.records.count" /></b>
            <i>{{ anyFilter ? "筛出" : "作品" }}</i>
          </span>
          <span class="rv">
            <b class="rv-num num">{{ fmt.fmtBytes(loadedBytes) }}</b>
            <i>已加载</i>
          </span>
        </div>

        <n-button
          size="small" circle data-test="records-reload"
          :loading="refreshing" title="刷新" aria-label="刷新记录"
          @click="reloadAll"
        >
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
                        {{ taskTypeLabel(item.row.task_type) || "—" }}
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

            <div class="foot" data-test="runs-foot">
              <div class="foot-left">
                <n-button
                  v-if="data.runs.count" quaternary size="small" @click="askClearRuns"
                  data-test="runs-clear"
                >
                  <template #icon><AppIcon name="delete" :size="14" /></template>
                  清空任务历史
                </n-button>
                <span v-else class="t-aux t-dim">还没有任务记录</span>
              </div>
              <div v-if="data.runs.rows.length" class="foot-right">
                <span class="foot-note num" data-test="runs-foot-note">
                  已加载 {{ data.runs.rows.length }} / {{ data.runs.count }} 条
                </span>
                <span v-if="loadingRuns" class="t-aux t-dim" data-test="runs-more">正在加载更多…</span>
                <span
                  v-else-if="data.runs.page < data.runs.pages"
                  class="t-aux t-dim" data-test="runs-more"
                >往下滚加载更多</span>
                <span v-else class="t-aux t-dim" data-test="runs-more">已全部加载</span>
              </div>
            </div>
          </div>

          <!-- 详情列：宽窗常驻在右边，窄窗收到流水下面（一次只操作选中的那条） -->
          <aside v-if="selectedRun" class="side mat-panel" data-test="run-detail">
            <div class="side-head">
              <span class="num side-id">#{{ selectedRun.id }}</span>
              <span class="side-title clip">
                {{ taskTypeLabel(selectedRun.task_type) || "任务" }}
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
              <!-- 断点续传：续跑产生的新行记着"续自谁"（task_run.resumed_from，
                   见 docs/data-layer.md §3.3）。原生任务没有这个值，整行不渲染。 -->
              <div v-if="selectedRun.resumed_from" class="side-row">
                <dt>续自</dt><dd class="num">#{{ selectedRun.resumed_from }}</dd>
              </div>
            </dl>

            <div class="side-ops">
              <n-button
                v-if="selectedRun.resumable" size="small" type="primary"
                @click="onResumeRun(selectedRun)" data-test="run-resume"
              >
                <template #icon><AppIcon name="play" :size="14" /></template>
                继续下载
              </n-button>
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
        <!-- 控制带：左边"看什么"（视图 + 生效中的筛选），右边"怎么排"（主播、排序）。
             上一条版式把两件控件都堆在右边、左边空着一大片（用户截图上最刺眼的一处），
             于是这一行看上去像"工具栏忘了做完"。 -->
        <div class="control" ref="opsEl">
          <div class="control-left">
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

            <!-- 筛选芯片：生效中的条件就贴在视图切换旁边，点一下那个叉就撤销。
                 原来是一块带边框的提示条，读起来像"出错了"。 -->
            <div v-if="filtered" class="chip" data-test="run-filter">
              <AppIcon name="filter" :size="12" />
              <span class="clip">任务 #{{ data.records.run_id }}</span>
              <button
                type="button" class="chip-x" title="显示全部作品"
                aria-label="清除任务筛选" @click="clearRunFilter"
              >✕</button>
            </div>
            <div v-if="authorFiltered" class="chip" data-test="author-filter">
              <AppIcon name="filter" :size="12" />
              <span class="clip">
                {{ data.records.author_name || data.records.author_uid }}
              </span>
              <button
                type="button" class="chip-x" title="清除主播筛选"
                aria-label="清除主播筛选" @click="clearAuthorFilter"
              >✕</button>
            </div>
            <div v-if="typeFiltered" class="chip" data-test="type-filter">
              <AppIcon name="filter" :size="12" />
              <span class="clip">{{ typeLabel }}</span>
              <button
                type="button" class="chip-x" title="清除类型筛选"
                aria-label="清除类型筛选" @click="clearTypeFilter"
              >✕</button>
            </div>

            <span v-if="!anyFilter" class="control-note">全部作品</span>
          </div>

          <div class="control-right">
            <n-select
              :value="typeKind" size="small" style="width: 132px"
              :options="typeOptions" data-test="record-type"
              @update:value="onTypeFilter"
            />
            <n-select
              :value="authorValue" size="small" filterable clearable
              style="width: 168px" :options="authorOptions"
              placeholder="按主播筛选" data-test="record-author"
              @update:value="onAuthorFilter"
            />
            <n-select
              :value="sortValue" size="small" style="width: 148px"
              :options="RECORD_SORTS" data-test="record-sort"
              @update:value="onSortChange"
            />
          </div>
        </div>

        <div v-if="view === 'table'" class="table-card" ref="cardEl">
          <GlowBorder :duration="16" :width="1" :opacity="0.2" />
          <DataTableHost
            :columns="recordColumns" :data="data.records.rows" :bordered="false"
            :single-line="false" :row-key="(row) => row.id" size="small"
            :row-props="rowProps"
            :scroll-x="RECORD_TABLE_X" :max-height="tableMax"
            virtual-scroll :min-row-height="40"
            data-test="records-table" @ready="onTableReady"
          >
            <template #empty>
              <div class="empty-state" :style="{ minHeight: tableMax + 'px' }"
                   data-test="records-empty">
                <div class="empty-icon"><AppIcon :name="RECORDS_EMPTY.icon" :size="32" /></div>
                <div class="empty-title">{{ RECORDS_EMPTY.title }}</div>
                <div class="empty-desc">{{ RECORDS_EMPTY.desc }}</div>
              </div>
            </template>
          </DataTableHost>
        </div>

        <div v-else class="grid-card" ref="gridCardEl" data-test="records-grid">
          <!-- 网格本体与「媒体库」页共用一份（components/MediaGrid.vue）：
               懒加载、缺文件三态、角标文案、点击分流都在那儿，这边只负责
               多挂三个操作钮。无限滚动时只把可视区 ±2 行交给它（上下撑杆
               撑住整面墙高度），DOM 与缩略图对账都不随已加载条数线性涨。 -->
          <template v-if="data.records.rows.length">
            <div
              v-if="gridRowStride" class="v-strut"
              :style="{ height: gridTopStrut + 'px' }" aria-hidden="true"
            />
            <MediaGrid
              :rows="gridWindowRows"
              :dataset-key="recordsDatasetKey"
              test-id="grid-item"
              label="作品"
              @open="openPreview"
            >
            <template #ops="{ row }">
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
            </template>
            </MediaGrid>
            <div
              v-if="gridRowStride" class="v-strut"
              :style="{ height: gridBottomStrut + 'px' }" aria-hidden="true"
            />
          </template>
          <div v-else class="empty-state" data-test="records-empty">
            <div class="empty-icon"><AppIcon :name="RECORDS_EMPTY.icon" :size="32" /></div>
            <div class="empty-title">{{ RECORDS_EMPTY.title }}</div>
            <div class="empty-desc">{{ RECORDS_EMPTY.desc }}</div>
          </div>
        </div>

        <div class="foot" ref="footEl" data-test="records-foot">
          <div class="foot-left">
            <n-button
              v-if="data.records.count" quaternary size="small" @click="askClearRecords"
              data-test="records-clear"
            >
              <template #icon><AppIcon name="delete" :size="14" /></template>
              清空下载记录
            </n-button>
            <span v-else class="t-aux t-dim">{{ RECORDS_EMPTY.title }}</span>
          </div>
          <div class="foot-right">
            <span v-if="data.records.rows.length" class="foot-note num" data-test="records-foot-note">
              已加载 {{ data.records.rows.length }} / {{ data.records.count }} 条 ·
              {{ fmt.fmtBytes(loadedBytes) }}
            </span>
            <span v-if="loadingRecords" class="t-aux t-dim" data-test="records-more">正在加载更多…</span>
            <span
              v-else-if="data.records.rows.length && data.records.page < data.records.pages"
              class="t-aux t-dim" data-test="records-more"
            >往下滚加载更多</span>
            <span
              v-else-if="data.records.rows.length"
              class="t-aux t-dim" data-test="records-more"
            >已全部加载</span>
          </div>
        </div>
      </n-tab-pane>
    </n-tabs>

    <!-- 作品预览弹窗：图片/视频/音乐直接在弹窗里播放（与主页共用组件） -->
    <MediaPreview
      v-if="previewMounted"
      v-model:show="previewShow" :row="previewRow" :rows="data.records.rows"
      @update:row="previewRow = $event"
    />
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
  padding: 24px 30px 26px;
  overflow: auto;
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-md);
  flex: none;
}
.head-id {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.head-sub {
  margin: 0;
  color: var(--text-3);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.head-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-md);
  flex: none;
}
/* 读数条：三个"数字在上、标签在下"的仪表位。
   底色用井（比面板暗一档 + 井口内阴影）—— 它是"读"的东西，不是可点的控件，
   井的读法正好说这件事；三个位之间一道发丝线，读起来是仪表盘上的一排窗口。 */
.readout {
  display: inline-flex;
  align-items: center;
  padding: 6px var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: linear-gradient(180deg, var(--bg-elevated), var(--bg-surface));
  box-shadow: inset 0 1px 0 var(--edge-top), var(--card-shadow);
}
.rv {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
}
.rv + .rv {
  margin-left: var(--sp-md);
  padding-left: var(--sp-md);
  border-left: 1px solid var(--line);
}
.rv-num {
  font-size: var(--fs-h3);
  line-height: var(--lh-h3);
  font-weight: var(--fw-semibold);
  color: var(--text-1);
}
.rv i {
  font-style: normal;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-3);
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
/* 控制带：左边"看什么"（视图切换 + 生效中的筛选），右边"怎么排"（主播、排序）。
   不包成卡片 —— 一行控件外面再套一个盒子，整页就成了"盒子套盒子"；一道
   下沿发丝线把它跟表格分开就够了。 */
.control {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
  padding-bottom: var(--sp-sm);
  border-bottom: 1px solid var(--line);
}
.control-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
}
.control-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
  margin-left: auto;
}
.control-note {
  color: var(--text-3);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
/* 筛选芯片：生效中的条件贴在视图切换旁边，点尾巴那个叉就撤销。
   高度与段控件对齐，读起来是同一排里的东西（原来是带边框的提示条，
   位置在整行最左边、样式像个警告）。 */
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 240px;
  height: calc(var(--ctl-h) - 2px);
  padding: 0 4px 0 9px;
  border: 1px solid var(--brand);
  border-radius: var(--r-sm);
  background: var(--brand-soft);
  color: var(--brand-text);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.chip-x {
  display: inline-grid;
  place-items: center;
  width: 18px;
  height: 18px;
  flex: none;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: inherit;
  font-family: var(--font-family);
  font-size: var(--fs-note);
  line-height: 1;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease);
}
.chip-x:hover {
  background: var(--bg-hover);
}
.chip-x:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}

/* ------------------------------------------------------------------ 任务历史
   主从同屏：左边流水（自己滚），右边详情（常驻）。窄窗收成一列，
   详情跟在流水下面 —— 宁肯多滚一段，也不把它藏进抽屉：抽屉一开，
   左边那条列表就看不见了，而对账时两边要来回看好几趟。 */
.split {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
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
  /* 铺满（与「作品记录」那张表同一条口径，2026-10-07 统一）：按内容收的时候，
     四条任务上面、下面各留一大片页底色，整页读起来像没画完。铺满之后这一栏的
     边界从标签行一直交代到表尾，多出来的是流水自己的滚动区（在里面滚，不动整页）。 */
  flex: 1 1 auto;
  min-height: 160px;
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--card-outline);
  border-radius: var(--r-lg);
  background: var(--glass);
  background-color: var(--surface-glass);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--panel-shadow);
  overflow-y: auto;
  overflow-x: hidden;
}
/* 任务流水行数多了之后，屏外的行跳过布局与绘制（DOM 留着、滚动高度按估值撑住），
   与媒体库/日志区的 content-visibility 同一条口径。 */
.tl-card :deep(.tl-row) {
  content-visibility: auto;
  contain-intrinsic-size: auto 50px;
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
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--brand) 22%, transparent) 0%,
    color-mix(in srgb, var(--brand) 6%, transparent) 70%,
    transparent 100%
  );
  box-shadow:
    inset 3px 0 0 var(--brand),
    inset 0 0 0 1px color-mix(in srgb, var(--brand) 22%, transparent);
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
  border: 1px solid var(--card-outline);
  border-radius: var(--r-lg);
  background: var(--glass);
  background-color: var(--surface-glass);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--panel-shadow);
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
   两种视图都吃满剩余高度（表格 / 封面）：
   · 表格这一版改成**铺满**（2026-10-07 重构）：卡片按内容收的时候，十行数据
     下面是一整片页底色，而分页被 `margin-top: auto` 推到窗口下沿 —— 中间那段
     空白既不是内容也不是边距，读起来像页面没加载完。铺满之后表格区域的边界
     从表头一直交代到分页条，多出来的部分是表格体自己的井底留白。
   · 封面网格本来就是井底铺满，格子在里面对齐自己的轨道。 */
.table-card {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--card-outline);
  border-radius: var(--r-lg);
  background: var(--glass);
  background-color: var(--surface-glass);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--panel-shadow);
  overflow: hidden;
}
.grid-card {
  position: relative;
  flex: 1 1 auto;
  min-height: 200px;
  padding: 2px 2px 12px;
  border: none;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  overflow-y: auto;
  overflow-x: hidden;
  /* 虚拟窗口换行时上下撑杆会改高度，浏览器滚动锚定会跟窗口的行号换算打架。 */
  overflow-anchor: none;
}
.v-strut {
  flex: none;
  pointer-events: none;
}
/* 封面网格自己的样式（.tile-grid / .tile* / .is-missing / .clip2）跟着组件
   一起搬到了 components/MediaGrid.vue —— 两个页面共用一份，谁都不许再抄。 */

/* 表尾：左边是清空，右边是已加载读数与加载状态（分页条已退场） */
.foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  padding-top: var(--sp-xs);
  flex: none;
  /* 卡片铺满之后这条多数时候用不上，留着是防"一条记录都没有"那一档：
     空态卡片收下去时，表尾仍要能贴住下沿（清单页一直是这么写的）。 */
  margin-top: auto;
}
.foot-left,
.foot-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-md);
}
.foot-note {
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
/* 窄窗：头部、控制带、表尾改成上下堆叠，主从列收成一列 */
@media (max-width: 1120px) {
  .split {
    flex: none;
    grid-template-columns: minmax(0, 1fr);
  }
  /* 窄窗收成一列后，流水列不能被右侧详情挤成 179px 的小窗；
     给它一个能看见多行的最小高度，整页滚动到详情。 */
  .tl-card {
    flex: none;
    min-height: 320px;
  }
  .side {
    max-height: none;
  }
}
@media (max-width: 720px) {
  .page {
    padding: 18px 16px 22px;
  }
  .head,
  .foot,
  .control {
    align-items: flex-start;
    flex-direction: column;
  }
  .control-right {
    margin-left: 0;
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

/* —— 记录表的"仪表化" ——
   这一批全部挂在 `.table-card` 前缀下：单元格是 n-data-table 渲染的，组件
   scoped 样式的 `[data-v-x]` 选不中（同 N23）；而无分层 <style> 是全局注入的，
   不限定作用域就会漂到清单页与媒体库那两张表上。 */

/* 表头：小字号 + 松开的字距，读起来是刻度标签，不再是又一行正文 */
.table-card .n-data-table-th {
  font-size: var(--fs-note);
  letter-spacing: var(--track-label);
  color: var(--text-3);
  font-weight: var(--fw-medium);
}

/* 行首状态脊：状态在行的入口就说清，竖着扫一眼就知道这一批里几条是红的。
   走 `box-shadow: inset` 而不是 `border-left` —— 后者会把这一格撑宽 2px，
   八列加起来正好让右侧固定列盖住邻居的尾巴（那条老毛病见 index.css 末尾）。 */
.table-card .rec-row > .n-data-table-td:first-child {
  box-shadow: inset 2px 0 0 transparent;
}
.table-card .rec-row.tone-ok > .n-data-table-td:first-child { box-shadow: inset 2px 0 0 var(--ok); }
.table-card .rec-row.tone-err > .n-data-table-td:first-child { box-shadow: inset 2px 0 0 var(--err); }
.table-card .rec-row.tone-warn > .n-data-table-td:first-child { box-shadow: inset 2px 0 0 var(--warn); }
.table-card .rec-row.tone-live > .n-data-table-td:first-child { box-shadow: inset 2px 0 0 var(--alt); }
.table-card .rec-row.tone-idle > .n-data-table-td:first-child { box-shadow: inset 2px 0 0 var(--fill-soft); }

/* 状态格：一颗点 + 一个词。点承担颜色（与顶栏流水线、任务流水同一套），
   词承担说清 —— 全站只有一种"状态靠颜色说"的语言。 */
.st {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.st-dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: var(--r-pill);
  background: var(--text-3);
}
.st[data-tone="ok"] .st-dot { background: var(--ok); }
.st[data-tone="err"] .st-dot { background: var(--err); }
.st[data-tone="warn"] .st-dot { background: var(--warn); }
.st[data-tone="live"] .st-dot { background: var(--alt); }
.st[data-tone="idle"] .st-dot { background: var(--fill-soft); }
.st-text {
  color: var(--text-2);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}

/* 规格格：一个右对齐的读数（分辨率 · 体积） */
.spec {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}
.spec-sep {
  color: var(--text-3);
}
.stamp {
  letter-spacing: 0;
}
.cell-title {
  color: var(--text-1);
}

/* —— 空状态 ——
   规则搬进了 styles/index.css 的 @layer components：清单页、记录页、媒体库
   三处同一个形状，而且无分层 <style> 只有在访问过本页之后才注入 ——
   先进媒体库的人会看到一段没样式的裸字。 */
</style>
