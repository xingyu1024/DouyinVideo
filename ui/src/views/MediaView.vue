<script setup>
/**
 * 媒体库 —— 库里所有媒体文件的一面墙。
 *
 * 它从主页那面「刚刚下好」的封面带上独立出来（2026-10-07）。那面横带只显示
 * 最近 20 条，而"翻翻我都下过什么"是个真实的浏览动作：它要能一直往下看、
 * 要能按类型与主播收窄、要在全屏下真的铺开 —— 一条横带撑不起这三件事。
 *
 * 浏览方式是**循环的虚拟窗口**（P10 从"服务端分页 + 分页条"改过来，P12 改成窗口化 +
 * 到底回到开头）：这一页的动作是"扫一眼墙上有什么"，翻页条会把一个连续的浏览动作
 * 切成一段一段，还要用户自己数"我看到第几页了"。无限滚动只有一个动作 —— 往下滚。
 * 取数仍是服务端分页（每页 60）。
 *
 * P12 两处收口（用户口径：「无论窗口多大都只加载一屏幕，出屏幕的要释放掉，防止内存
 * 溢出」+「滚动到底后从头开始加载，中间不能断」）：
 *   · **只留一屏**：墙上真正生成的格子 = 看得见的那几行 ± 两行，上下用撑杆把剩下的
 *     高度撑住（滚动条与手感不变）。第一版是"触底就往后接"，接了几百格就有几百个
 *     `<video>` 活着，每个还攥着一份解码后的首帧 —— 那是内存敞口，不是功能。
 *   · **到底回到开头**：全库取完之后，触底不再停在"到这儿就是全部了"，而是给槽位
 *     加一轮，接着从第一件往下列，中间没有断点。行数据仍是**一份**（槽位按
 *     `% rows.length` 取），所以循环不会让内存跟着翻倍。
 *
 * P14 修掉缩放窗口的两个连锁反应（用户口径：「缩放窗口会导致疯狂滚动进而导致疯狂
 * 加载」+「格子还可以大一些，这样可以少加载一些媒体资源」）：
 *   · **缩放按事务办**：拖窗口时每帧一次 ResizeObserver 回调，每次都要重排整面墙；
 *     而墙高 = 槽位 × 行距。中间那几帧里放任浏览器把 `scrollTop` 夹到新边界，用户就
 *     看到"页面自己往上滚"，夹完又正好落在哨兵附近 → 连发好几个请求。现在拖拽期间
 *     只测量、不取数、也不动滚动位置（位置留给停手后复位一次），停手 160ms 再 settle。
 *   · **取数前还要确认真的到底了**（`nearBottom`）：哨兵进视野只说明"几何把它送到
 *     那儿了"，不等于用户滚下去了。
 *   · 格子由 `min: 164` 提到 `220`：1440 视口下从 6 列降到 5 列、全屏下从 10 列降到 7 列，
 *     加上行高变大（封面是 `3:4`，格宽涨了高就跟着涨），一屏的格子少了一截 ——
 *     挂着的媒体随之同比减少。挂载预算是"看得见的全部 + 屏外最近 12 格"，
 *     所以这两项都直接落在媒体的数量上。
 *
 * 与「下载记录」页刻意分工，不要合并：
 *   · 下载记录问的是"**哪一次**任务下了什么"，所以它按任务维度组织、按下载时间排；
 *   · 媒体库问的是"**库里**有什么东西"，所以它按作品自己的时间线排、可按类型筛。
 * 两个页面都能点开预览，预览弹窗也是同一个组件。
 *
 * 数据源是 `download_record`（应用知道的作品全集），不是扫磁盘：记录里有标题、
 * 作者、体积、时长，"文件还在不在"也已经由内核按 /api/media 的同一套根目录算好
 * 随行下发。手动拷进来的文件不在库里，这是知道的取舍 —— 扫盘那条路要另开接口，
 * 而且拿不到任何元数据，只能靠文件名。
 */
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { NButton, NSelect } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaGrid from "../components/MediaGrid.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import Sparkles from "../components/inspira/Sparkles.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import {
  RECORD_SORTS, MEDIA_KINDS, data, loadMoreMedia, notify, openPath,
  refreshMedia, refreshRecordFilters,
} from "../api";
// 预览按钮的置灰条件走共用模块：自己写 `row.file_exists === false` 是同一件事的
// 第二份判断（少了"类型认得 + 有路径"两条），而这份判断只允许有一处（见 utils/media.js）。
import { canPreview } from "../utils/media";

// 预览弹窗只在点开作品时才需要（Naive Modal + 播放器逻辑不进首屏）
const MediaPreview = defineAsyncComponent(() => import("../components/MediaPreview.vue"));

/* —— 数据 ——
   store 里的 `data.media` 是**独立 slice**：不复用 `data.records`，
   否则两个页面的每页条数与筛选项会互相改（主页「最近下载」当年就是这么把
   记录页每页条数改成 3 的，见 N25）。 */
const rows = computed(() => data.media.rows || []);
const total = computed(() => data.media.count || 0);
const sort = computed(() => data.media.sort || "published:desc");
/** 数据集身份（换档 / 换排序 / 换主播才变）。交给 MediaGrid 做"清失败档案 +
 *  取消在飞缩略图"的判据 —— 虚拟窗口每次跨行都会换掉 rows[0]，不能拿首行 id 当判据。 */
const datasetKey = computed(() => [
  data.media.media_type || "all",
  data.media.sort || "published:desc",
  data.media.author_uid || "",
  data.media.author_name || "",
].join("|"));

/* —— 类型档 ——
   MEDIA_KINDS 是界面词汇与数据词汇之间唯一的一层翻译（「图片」一档要同时盖
   image_album 与 image）。这里不算数、不判断类型，只负责画和派发。 */

/** 每档的条数：全库计数里把该档的几个类型加起来。算不出来就不显示（后端老版本）。 */
function countOf(kind) {
  const counts = data.recordTypes || {};
  if (!kind.types.length) {
    return Object.values(counts).reduce((n, v) => n + (Number(v) || 0), 0);
  }
  return kind.types.reduce((n, t) => n + (Number(counts[t]) || 0), 0);
}

/** 页头那句总览：只列**有东西**的档，一个都没有时整句不出现。 */
const breakdown = computed(() =>
  MEDIA_KINDS.filter((k) => k.types.length && countOf(k) > 0)
    .map((k) => ({ value: k.value, label: k.label, n: countOf(k) }))
);

const hasAny = computed(() => total.value > 0 || Object.keys(data.recordTypes || {}).length > 0);

/**
 * 首屏数据到位了没有。
 *
 * 不加这一档的话，每次进这一页都会先闪一句「媒体库还是空的 / 共 0 个文件」——
 * store 的初值就是 0 条，而这一页一次要取 60 行、每行还要算 `file_exists`，
 * 是本项目里最慢的一条请求（实测 300~500ms），那一下的空态是**假的**：
 * 页头的类型计数来自另一条请求，往往已经到了，于是读起来像"后端返回了 0 个"。
 * 所以空态与页脚那句计数都等这一位；顺带给探针一个稳定的"拍得动了"信号
 * （`data-ready`），不用靠 sleep 去赌。
 */
const ready = ref(false);
/** 首次取数失败时的原因；有它时显示可重试的错误态，而不是一句"媒体库还是空的"。 */
const loadError = ref("");

/* 换档统一走这一条：取完数要 nextTick + rearm()。少了这一步，如果哨兵在换档前后
   **都**处于"已相交"（比如从一处滚到底，切到另一档也只有一屏多点），观察器收不到
   交叠变化，就一直不会续下一页 —— 用户看到"还有更多"却怎么滚都不动。
   P12 起还要顺手把**窗口状态**清干净：轮数回 1、滚回顶部、重量一次列数与行距。
   不清的话，从别处滚下来时那个 `scrollTop` 会直接落到新列表的几百行之后 ——
   屏幕上一片空，看起来像"筛完之后什么都没有"。 */
async function switchFilter(patch) {
  const result = await refreshMedia({ page: 1, ...patch });
  if (!Array.isArray(result?.rows) && result?.error) {
    loadError.value = result.error;
    notify(false, "读取失败", result.error);
  } else {
    loadError.value = "";
  }
  laps.value = 1;
  scrollTop.value = 0;
  lastScrollRow = -1;
  // 锚点也要清：留着上一档的位置，下面的 measure 会把人拉回原来的高度
  anchorSlot = -1;
  appliedTop = -1;
  const card = gridCardEl.value;
  if (card) card.scrollTop = 0;
  await nextTick();
  measure();
  rearm();
}

function onKind(value) {
  if (value === data.media.media_type) return;
  switchFilter({ media_type: value });
}

function onSort(value) {
  switchFilter({ sort: value });
}

/* —— 按主播筛选 ——
   与记录页同一套编码：`u:` 前缀带 sec_uid（改名也认得出），`n:` 前缀只有昵称
   （早期建档失败那批老数据）。下拉选项来自 `data.recordAuthors`，与记录页共用
   一次 `/api/records/filters`，不另开请求。 */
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

/* 选中态从 slice 回显的那两个字段推回来 —— refreshMedia 是整份替换 slice 的，
   本地另存一份选中值会在下一次取数后被冲掉。 */
const authorValue = computed(() => {
  if (data.media.author_uid) return `u:${data.media.author_uid}`;
  if (data.media.author_name) return `n:${data.media.author_name}`;
  return "";
});

function onAuthor(value) {
  switchFilter(decodeAuthor(value));
}

/* —— 窗口化 ——
   墙上**只留一屏**（P12）。

   无限滚动第一版是"触底就往后接"，接了几百格之后 DOM 里就真有几百个格子，
   而每格都可能是一个 `<video preload="metadata">` —— 一路滚下去内存只增不减
   （用户原话：「无论窗口多大都只加载一屏幕，出屏幕的要释放掉，防止内存溢出」）。
   所以现在滚的不是内容，是**窗口**：网格里只放"当前看得见的那几行 ± 两行"，
   上下各用一根撑杆把剩下的高度撑住，滚动条与位置感因此完全不变。

   三个数全靠量、不靠猜：
     `cols`   列数 —— 读网格的 `grid-template-columns`（`auto-fill` 自己算的）
     `stride` 一行的步距 —— 量第一格的高 + 网格行距
     `viewH`  卡片的可视高
   没有反馈回路：格子高只由**列宽**决定（`3:4` 封面 + 边框），而列宽只由卡片宽
   决定，跟"这会儿铺了几行"无关。所以量一次就稳，不会像表体上限那样来回抖。

   窗口比可视区上下各多两行：一是滚动时不必每跨一行就重排，二是新冒出来的那两行
   还能让 MediaGrid 有机会在它们真正露脸之前把媒体挂上 —— 它那边（P13 起）按
   **格子数**算预算：看得见的全挂 + 屏外最近的 12 格，与窗口多大无关。
*/
const gridCardEl = ref(null);
const scrollTop = ref(0);
const viewH = ref(0);
const cols = ref(1);
const rowStride = ref(0);
/** 网格行距。撑杆要把它补上：网格的最后一行没有尾随间距。 */
const rowGap = ref(0);
/** 上下各多铺几行。少了会在快滚时露出没渲染的空白。 */
const OVERSCAN = 2;

/**
 * 缩放时的锚点：**视口顶部那一件**在槽位上的位置。
 *
 * 存成状态、不是每帧从 `scrollTop` 反推 —— 反推是递归的：步距是量出来的（带
 * 亚像素噪声），`scrollTop / stride × cols` 每帧都会把噪声放大一点，几十帧就
 * 累积成一屏的漂移（实测拖一轮 76 步，位置自己跑了 596px，几何明明回到了原样）。
 * 锚点定住之后，每帧都是"从同一个槽位算回像素"，误差不累积。
 *
 * `-1` 表示作废，下次拖拽的第一帧重新取（`captureAnchor`）。用户自己滚过就作废
 * （见 `onScroll`）—— 不然缩放会把用户拉回他"上次缩放前"看的位置。
 */
let anchorSlot = -1;
/** 我们最后一次替用户设的 `scrollTop`：用来分辨这一次滚动是谁造成的。 */
let appliedTop = -1;

/** 全库都取回来了没有 —— "到底"这件事只有取完才成立，没取完的底部只是这一批的底部。 */
const allLoaded = computed(() => rows.value.length > 0 && rows.value.length >= total.value);
/** 已取到的内容占多少行。 */
const contentRows = computed(() => Math.ceil(rows.value.length / cols.value));
/** 循环轮数：滚到全库末尾再加一轮，槽位就继续往下长。 */
const laps = ref(1);
/**
 * 整库是不是**一屏就装得下**（装不下才谈得上"循环往下接"）。
 *
 * 每次现算、不记死：窗口一高一矮，结论就该跟着翻。`reachBottom` 靠它决定要不要
 * 加轮 —— 一屏装得下的库没有"下面"，触底不需要滚、哨兵常驻视野，放任加轮就是
 * 无限复制（1 件的库实测长到"第 15 轮"，即用户报的那个）。
 */
const singleScreen = computed(() => {
  const wall = contentRows.value * rowStride.value;
  return wall > 0 && wall <= viewH.value;
});
const totalRows = computed(() =>
  Math.max(contentRows.value, allLoaded.value ? contentRows.value * laps.value : 0));

const startRow = computed(() => {
  if (!rowStride.value) return 0;
  return Math.max(0, Math.floor(scrollTop.value / rowStride.value) - OVERSCAN);
});
const endRow = computed(() => {
  if (!rowStride.value) return totalRows.value;
  const span = Math.ceil(viewH.value / rowStride.value) + OVERSCAN * 2 + 1;
  return Math.min(totalRows.value, startRow.value + span);
});

/**
 * 当前在看的这一轮（页脚报给用户看）：按**窗口下沿**落在第几个槽位算。
 *
 * 两个更"顺"的写法都是错的，e2e 各抓到过一次：
 *   · 按 `scrollTop / 一轮的高度`：滚到底的那一刻，`scrollTop` 可能还停在**加轮之前**
 *     那个最大位置（触底是异步接上一轮的，滚动位置不会自己跟上去），于是页脚说第 1 轮，
 *     而墙上已经有第二轮的行了。实测 27282 / 27913 —— 差一点点，读起来就是"没动"。
 *   · 按窗口**上沿**算：库比一屏还小时更糟，上沿永远停在第一轮的内容里，永远报 1。
 * 按窗口下沿算两种情形都对，语义也最直白：**屏幕最下面那一格是第几遍，就报第几遍**。
 * `endRow` 里那两行 overscan 要减掉 —— 它们还在屏幕外，不该算进"看到了第几遍"。
 */
const currentLap = computed(() => {
  const perLap = contentRows.value * cols.value;
  if (!perLap) return 1;
  const slot = Math.max(0, (endRow.value - OVERSCAN) * cols.value - 1);
  return Math.floor(slot / perLap) + 1;
});

/* 交给网格的那一小段。**整行**切（`startRow * cols` 起），否则窗口一挪，
   第一行的格子就会从第二列开始排，整面墙错位。
   但"整行"不能变成"凑满一行"：尾部不足一行时，剩下的槽位会 `% rows.length`
   绕回头部，于是 1 件的库也会铺出 5 个复制品（用户截图那个样子）—— 只有
   **真的在循环**（`laps > 1`）时槽位才允许越过条数。
   key 必须带轮次：同一件作品在第二轮会再出现一次，光用记录 id 会撞。 */
const windowRows = computed(() => {
  const list = rows.value;
  const n = list.length;
  if (!n) return list;
  if (!rowStride.value) return list;
  const from = startRow.value * cols.value;
  const limit = laps.value > 1 ? totalRows.value * cols.value : Math.min(n, totalRows.value * cols.value);
  const to = Math.min(endRow.value * cols.value, limit);
  const out = [];
  for (let slot = from; slot < to; slot += 1) {
    const row = list[slot % n];
    if (!row) continue;
    out.push({ ...row, key: `${row.id}#${Math.floor(slot / n)}` });
  }
  return out;
});

const topStrut = computed(() => startRow.value * rowStride.value);
/* 下面那根要**多加一个行距**：网格的最后一行没有尾随间距，不加的话整面墙比
   真实高度少 12px —— 每次跨窗口都会在接缝处漏出一条细缝，滚起来像在抖。
   上面那根则正好是一整行，不用补。 */
const bottomStrut = computed(() =>
  Math.max(0, (totalRows.value - endRow.value) * rowStride.value + rowGap.value));

/** 滚下去两行以上才露「回到顶部」：循环墙往下看很远时，一条回程比猛拉滚动条省事。 */
const showBackTop = computed(() => rowStride.value > 0 && scrollTop.value > rowStride.value * 2);

function backToTop() {
  const card = gridCardEl.value;
  if (!card) return;
  card.scrollTop = 0;
  appliedTop = 0;
  anchorSlot = -1;
  lastScrollRow = 0;
  scrollTop.value = 0;
  rearm();
}

/** 网格的 `:key`。写成具名函数而不是内联箭头：内联的话每渲染一次都是一个
    新函数，子组件的 props 就每次都"变了"。兜底回记录 id —— 还没量出行距时窗口
    整份收下，那一批是没有 `key` 的，缺了兜底会全撞成 "undefined"。 */
function rowKeyOf(row) {
  return row.key || row.id;
}

/**
 * 重新量窗口几何（列数 / 行距 / 可视高）。**只测量，不碰滚动位置。**
 *
 * 曾经想过在这里顺手把位置按锚点复位（"缩放时让用户看的那一件不动"），结论是
 * 不能放在这一层：`measure` 是每帧都跑的，每帧都改一次 `scrollTop` 等于在缩放
 * 过程中把内容"飞速滚动"给用户看（实测 110 次 scroll 里 76 次跳变超过 400px）。
 * 拖拽过程中跟浏览器的默认行为一致就好（内容随缩放自己重排），复位放在
 * `reanchor`，由停手后的 `settleLayout` 调一次。
 */
function measure() {
  const card = gridCardEl.value;
  if (!card) return;
  viewH.value = card.clientHeight;
  const grid = card.querySelector(".media-grid");
  if (!grid) return;
  const template = getComputedStyle(grid).gridTemplateColumns;
  const n = template.split(" ").filter(Boolean).length;
  if (n > 0) cols.value = n;
  const tile = grid.querySelector("[data-tile]");
  if (tile) {
    const gap = parseFloat(getComputedStyle(grid).rowGap) || 0;
    rowGap.value = gap;
    rowStride.value = tile.getBoundingClientRect().height + gap;
  }
  // 几何变了（缩放、首次量到行距）时把量化后的滚动位置重新对齐：窗口只认行号，
  // 这里同步一次，startRow/endRow 才不会停在旧几何上。
  if (rowStride.value > 0) {
    const row = Math.floor(card.scrollTop / rowStride.value);
    lastScrollRow = row;
    const snapped = row * rowStride.value;
    if (snapped !== scrollTop.value) scrollTop.value = snapped;
  }
}

/**
 * 把**拖拽前记下的那一件**放回视口顶部（`settleLayout` 在停手后调一次）。
 *
 * 为什么需要：整面墙的高度 = 槽位 × 行距，列数一变行距就跟着变（`auto-fill`
 * 自己算的列宽）。`scrollTop` 是像素，几何一变它对应的"第几件作品"就变了 ——
 * 拖出去再拖回来，位置会永久地少掉一块（实测一轮 8px 步长的来回，丢了约 600px）。
 * 复位之后，用户拖窗口只看得到"封面重新排版"，不会发现自己被挪了地方。
 *
 * 锚点是**槽位**（第几件）不是**行号**：6 列的第 12 行与 5 列的第 12 行装的是
 * 完全不同的两批作品，按行号复位等于把用户看的那一件换掉（试过，比不复位还乱）。
 * 槽位还有个附带好处 —— 它天然落在内容范围内，复位落点不会越界、也就不会被
 * 浏览器再夹一次。
 */
function reanchor() {
  const card = gridCardEl.value;
  if (!card || anchorSlot <= 0 || rowStride.value <= 0 || cols.value <= 0) return;
  const want = Math.round((anchorSlot / cols.value) * rowStride.value);
  if (Math.abs(card.scrollTop - want) > 1) {
    card.scrollTop = want;
    appliedTop = card.scrollTop;
  }
  const row = Math.floor(card.scrollTop / rowStride.value);
  lastScrollRow = row;
  scrollTop.value = row * rowStride.value;
}

/** 拖拽的第一帧就把锚点定下来 —— 之后每帧的行距/列数都在变，那时再取就成了
 *  "按已经变过的几何取"，取到的不是用户真正在看的位置。 */
function captureAnchor() {
  const card = gridCardEl.value;
  if (!card || anchorSlot >= 0 || rowStride.value <= 0 || cols.value <= 0) return;
  anchorSlot = (card.scrollTop / rowStride.value) * cols.value;
}

let layoutWatch = null;
let scrollRaf = 0;
/** 上一次同步进 `scrollTop` 的行号。滚动量化用：同一行内滚来滚去不惊动响应式层。 */
let lastScrollRow = -1;

/* 滚动只抄一个数，而且**按行量化**：`startRow` 是按步距取整的，所以一屏内滚来滚去
   它并不变；以前每帧都把原始像素写进响应式 `scrollTop`，下游虽然值没变，但依赖图
   每帧都要重算一遍。现在只有跨过一整行才写一次，写进去的也是行首像素。 */
function onScroll() {
  if (scrollRaf) return;
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0;
    const card = gridCardEl.value;
    if (!card) return;
    const stride = rowStride.value;
    if (stride > 0) {
      const row = Math.floor(card.scrollTop / stride);
      if (row !== lastScrollRow) {
        lastScrollRow = row;
        scrollTop.value = row * stride;
      }
    } else if (scrollTop.value !== card.scrollTop) {
      scrollTop.value = card.scrollTop;
    }
    /* 位置不是我们刚设的那个 —— 通常是人滚的（或惯性），锚点作废，下次拖拽
       时重新取。但**拖拽期间不算**：那段时间里位置的变化是布局引起的（内容变矮
       时浏览器会把 scrollTop 夹回来），不是用户的意图。把它当成"用户滚了"就等于
       把拖拽前记下的锚点扔掉，"拖出去再拖回来"的复位也就无从谈起了。 */
    if (!frozen && Math.abs(card.scrollTop - appliedTop) > 1) anchorSlot = -1;
  });
}

/* 行数一变就重量一次：第一次取数回来时网格才刚出现（之前 `measure` 量到的是空），
   列数与行距都得等它在了才有意义。 */
watch(() => rows.value.length, () => nextTick(measure));
watch(() => cols.value, () => nextTick(measure));

/* —— 窗口缩放 ——
   拖窗口边缘是一次**高频**事件：每帧一次 ResizeObserver 回调，每次回调都要重排
   整面墙，而重排又会改"墙有多高"。中间那几帧若放任浏览器把 `scrollTop` 夹到新
   边界上，就会连着触发触底加载 —— 用户看到的就是"缩放窗口导致疯狂滚动 + 疯狂
   加载"。所以这一整段按**事务**办：

     · 拖拽期间只重排（`measure` 带锚点，位置不跳）但**不取数**（`frozen`）；
     · 停手 160ms 之后再统一重排一次，重排完让哨兵按新几何重新判一次。

   下限 160ms 是"人已经松手"的尺度：比它短，拖拽中的抖动仍会漏进来；比它长，
   松手之后要等太久才恢复取数。 */
let resizeTimer = 0;
/** 尺寸还没稳 —— 这段时间内不响应触底（见上面那段）。 */
let frozen = false;

/* 重排之后的一小段**降噪窗口**。
   只靠 `frozen` 不够：拖窗口常是"拖一下、停一下"（松手间隔超过去抖的 160ms），
   于是每次停手都会 settle 一次、每次都判定一次触底 —— 实测拖一轮窗口连发了
   6 个请求。而用户在那段时间里**根本没有往下滚**，是几何把他送到了底部附近。
   所以重排之后再过一小会儿才接受触底判定，并且到点补判一次（否则"库比一屏还小"
   那种本该取数的情形会因为没再滚一下而卡住）。 */
const QUIET_MS = 320;
let quietUntil = 0;
let quietTimer = 0;

function onCardResize() {
  // 第一帧先记下"用户在看第几件"（用拖拽前的几何），然后全程只测量
  if (!frozen) captureAnchor();
  frozen = true;
  measure();
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(settleLayout, 160);
}

function settleLayout() {
  resizeTimer = 0;
  measure();
  // 停手了：把用户看的那一件放回原处（拖拽过程中刻意没动过位置，见 reanchor）
  reanchor();
  anchorSlot = -1;
  frozen = false;
  quietUntil = Date.now() + QUIET_MS;
  clearTimeout(quietTimer);
  quietTimer = setTimeout(() => {
    quietTimer = 0;
    rearm();
  }, QUIET_MS);
}

/* —— 触底 ——
   还有页就取下一页；全库取完了就**再加一轮**：槽位继续往下长，接回开头，
   中间没有"到这儿就是全部了"那种断点（用户口径：「滚动到底后从头开始加载，
   中间不能断」）。滚动空间因此会一直长 —— 这就是"能一直往下看"的代价，
   而 DOM 与媒体始终只有一屏。 */

/**
 * 滚动条确实快到底了没有。
 *
 * 哨兵进视野只是**充分**条件之一：几何一变（缩放、换档、加轮），它就可能被
 * "送到"视野里，而用户根本还没往下滚。少了这道确认，拖一次窗口就能连发好几个
 * 请求。阈值比哨兵那条 320px 的 rootMargin 宽一点（480），所以"提前取"仍然成立，
 * 拦掉的只有"不是滚过来的"那种触发。
 */
function nearBottom() {
  const card = gridCardEl.value;
  if (!card) return false;
  return card.scrollHeight - card.scrollTop - card.clientHeight <= 480;
}

async function reachBottom() {
  if (frozen || loadingMore.value) return;
  if (Date.now() < quietUntil) return;
  if (!nearBottom()) return;
  if (hasMore.value) {
    loadingMore.value = true;
    try {
      await loadMoreMedia();
    } finally {
      loadingMore.value = false;
    }
    await nextTick();
    measure();
    rearm();
    return;
  }
  if (!allLoaded.value) return;
  /* 加一轮，但要先看**这一轮值不值得加**：整库矮于一屏时（`singleScreen`），
     "到底"根本不用滚 —— 哨兵常驻视野，每次 rearm 都会再触发一次 `reachBottom`，
     于是轮次自己往上涨、满墙都是同一件作品的复制品。这种库到底就是到底。
     反过来，走到这里的库一定**高于一屏**，加一轮就是把哨兵往下推一整轮的高度
     （> 视口），它必然离开视野、等下一次真滚到底再触发 —— 不需要"一次接够几轮"
     （加轮守卫之前那套 `need` 换算就是为它写的，守卫一立，那个场景不再存在）。 */
  if (singleScreen.value) return;
  laps.value += 1;
  await nextTick();
  rearm();
}

/* 哨兵仍是网格卡片里的最后一行，用 IntersectionObserver 而不是自己拿
   `scrollTop` 与 `clientHeight` 现推（滚动条宽度、缩放、滚动惯性都会让那个
   算式差几个像素）。`root` 必须显式给滚动容器：不给就按视口算，而这一页整页
   不滚，哨兵永远在视口里 —— 一进页就会把整库拉下来。 */
const sentinelEl = ref(null);
const loadingMore = ref(false);
let moreWatch = null;

const hasMore = computed(() => data.media.page < data.media.pages);

/** 重挂哨兵：内容长出来之后哨兵往下挪了，让观察器重新判一次"还在不在视野里"。 */
function rearm() {
  if (!moreWatch || !sentinelEl.value) return;
  moreWatch.unobserve(sentinelEl.value);
  moreWatch.observe(sentinelEl.value);
}

function bindMore() {
  if (moreWatch) moreWatch.disconnect();
  const root = gridCardEl.value;
  const target = sentinelEl.value;
  if (!root || !target) return;
  moreWatch = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) reachBottom();
    },
    // 提前 320px 就开始取：等真滚到底再发请求，用户会看到一段白
    { root, rootMargin: "0px 0px 320px 0px" }
  );
  moreWatch.observe(target);
}

/* —— 预览：与记录页共用同一个组件 —— */
const previewShow = ref(false);
const previewRow = ref(null);
/** 首次打开后才挂载弹窗组件（之后常驻以保留关闭动画）。 */
const previewMounted = ref(false);
watch(previewShow, (open) => { if (open) previewMounted.value = true; });

function openPreview(row) {
  previewRow.value = row;
  previewShow.value = true;
}

/** 首屏 / 重试：拉第一页与筛选项，记录失败原因；无论成败都放行 ready（否则卡在加载态）。 */
async function reloadMedia() {
  ready.value = false;
  loadError.value = "";
  try {
    // 页头的类型总览与「按主播筛选」的选项来自同一次请求（/api/records/filters）
    const [mediaRes] = await Promise.all([
      refreshMedia({ page: 1 }),
      refreshRecordFilters(),
    ]);
    if (!Array.isArray(mediaRes?.rows) && mediaRes?.error) loadError.value = mediaRes.error;
  } catch (error) {
    loadError.value = String(error?.message || error);
  } finally {
    // 取数失败也要放行：卡在"正在读取"比空态更难看
    ready.value = true;
  }
  await nextTick();
  // 先量再挂哨兵：行距量不出来时窗口整份收下，量出来之后才会收敛到一屏
  measure();
  rearm();
}

onMounted(async () => {
  await reloadMedia();
  // 尺寸变化走 onCardResize 那段事务：拖拽期间只重排、不取数（见那里的说明）
  layoutWatch = new ResizeObserver(onCardResize);
  if (gridCardEl.value) layoutWatch.observe(gridCardEl.value);
  bindMore();
  rearm();
});

onBeforeUnmount(() => {
  if (moreWatch) moreWatch.disconnect();
  moreWatch = null;
  clearTimeout(resizeTimer);
  resizeTimer = 0;
  clearTimeout(quietTimer);
  quietTimer = 0;
  quietUntil = 0;
  layoutWatch?.disconnect();
  layoutWatch = null;
  if (scrollRaf) cancelAnimationFrame(scrollRaf);
  scrollRaf = 0;
});
</script>

<template>
  <div class="page" data-page="media" :data-ready="ready ? 'true' : 'false'">
    <div class="head">
      <div class="head-id">
        <h1 class="t-h1"><TextShimmer>媒体库</TextShimmer></h1>
        <span class="head-count lbl" data-test="media-total">
          <!-- 取数没回来之前不报数字：store 的初值是 0，先说一句"共 0 个文件"
               再跳到 602，读起来像后端返回了空库（见 ready 的说明）。 -->
          <template v-if="ready">
            共 <NumberTicker :value="total" /> 个文件
            <template v-for="item in breakdown" :key="item.value">
              <span class="sum-sep">·</span>
              <span class="num">{{ item.n }}</span> {{ item.label }}
            </template>
          </template>
        </span>
      </div>

      <div class="head-tools">
        <!-- 类型档用段控件：五档互斥，控件形状本身就在说"只能选一个"。
             .seg / .seg-item / .seg-count 的形状在全局，清单页与记录页共用同一套。 -->
        <div class="seg" data-test="media-kinds">
          <button
            v-for="kind in MEDIA_KINDS" :key="kind.value"
            type="button"
            class="seg-item"
            :class="{ active: data.media.media_type === kind.value, empty: !countOf(kind) }"
            :data-kind="kind.value"
            :aria-pressed="data.media.media_type === kind.value"
            @click="onKind(kind.value)"
          >
            {{ kind.label }}
            <span v-if="countOf(kind)" class="seg-count num">{{ countOf(kind) }}</span>
          </button>
        </div>

        <n-select
          :value="authorValue" size="small" class="head-author"
          filterable clearable :options="authorOptions"
          placeholder="按主播筛选" data-test="media-author"
          @update:value="onAuthor"
        />

        <n-select
          :value="sort" size="small" class="head-sort"
          :options="RECORD_SORTS" data-test="media-sort"
          @update:value="onSort"
        />
      </div>
    </div>

    <div
      class="grid-card" ref="gridCardEl" data-test="media-grid"
      @scroll.passive="onScroll"
    >
      <template v-if="windowRows.length">
        <!-- 上下两根撑杆：把"没渲染的那几百行"的高度撑住。有了它们，
             滚动条长度、滚动位置、以及往下滚的手感都与整份铺开时一模一样，
             而 DOM 里只有一屏。 -->
        <div class="v-strut" :style="{ height: topStrut + 'px' }" aria-hidden="true" />
        <MediaGrid
          :rows="windowRows"
          :row-key="rowKeyOf"
          :dataset-key="datasetKey"
          test-id="media-item"
          label="作品"
          :min="220"
          dense
          @open="openPreview"
        >
          <template #ops="{ row }">
            <n-button
              quaternary circle size="tiny" :disabled="!canPreview(row)"
              data-test="media-preview" @click.stop="openPreview(row)"
            >
              <template #icon><AppIcon name="view" :size="14" /></template>
            </n-button>
            <n-button
              quaternary circle size="tiny" :disabled="!row.file_path"
              data-test="media-open" @click.stop="openPath(row.file_path)"
            >
              <template #icon><AppIcon name="openFolder" :size="14" /></template>
            </n-button>
          </template>
        </MediaGrid>
        <div class="v-strut" :style="{ height: bottomStrut + 'px' }" aria-hidden="true" />
      </template>

      <div v-else-if="!ready" class="sk-grid" aria-hidden="true" data-test="media-loading">
        <div v-for="n in 12" :key="n" class="sk-tile" />
      </div>

      <div v-else-if="loadError" class="empty-state media-empty" data-test="media-error">
        <div class="empty-icon"><AppIcon name="warning" :size="32" /></div>
        <div class="empty-title">媒体库没读出来</div>
        <div class="empty-desc">{{ loadError }}</div>
        <n-button size="small" @click="reloadMedia">重试</n-button>
      </div>

      <div v-else-if="ready" class="empty-state media-empty" data-test="media-empty">
        <!-- 撒完自己就停的一把星尘，不是常驻粒子：它要说的是"这里还空着"，
             说一次就够（常驻动画预算见 docs/design-system.md §5）。 -->
        <Sparkles />
        <div class="empty-icon"><AppIcon name="gallery" :size="32" /></div>
        <template v-if="hasAny">
          <div class="empty-title">这一档里没有东西</div>
          <div class="empty-desc">换一个类型看看，或者切回「全部」。</div>
        </template>
        <template v-else>
          <div class="empty-title">媒体库还是空的</div>
          <div class="empty-desc">
            去主页粘贴一个抖音链接，下好的东西会出现在这里。
          </div>
        </template>
      </div>

      <!-- 触底的哨兵：墙上最后一行。它一进视野（提前 320px）就取下一页；
           全库取完之后继续触底就再加一轮，于是可以一直往下看 —— 但只限
           **一屏装不下**的库：整库矮于一屏时触底不用滚、哨兵常驻，加轮等于
           无限复制（见 `reachBottom` 里那道守卫）。
           用 v-show 而不是 v-if —— 挂载条件会让 ref 晚一拍，观察器就挂到 null 上
           （N43 那条）。空库时它 display:none，IntersectionObserver 自然不触发。 -->
      <div
        v-show="rows.length" ref="sentinelEl"
        class="grid-foot" data-test="media-sentinel"
      >
        <span v-if="loadingMore" class="t-aux t-dim">正在加载更多…</span>
        <span v-else-if="hasMore" class="t-aux t-dim">继续往下滚，还有更多</span>
        <span v-else-if="singleScreen" class="t-aux t-dim">一共就这些，一屏就看完了</span>
        <span v-else class="t-aux t-dim">一轮看完了 · 接着从头再来</span>
      </div>
    </div>

    <div class="foot">
      <span class="t-aux t-dim" data-test="media-hint">
        <template v-if="!ready">正在读取…</template>
        <template v-else-if="total">
          已加载 {{ rows.length }} / 共 {{ total }} 个<template
            v-if="currentLap > 1"
          > · 第 {{ currentLap }} 轮</template>
        </template>
        <template v-else>还没有文件</template>
      </span>
      <n-button
        v-if="showBackTop" quaternary size="small" data-test="media-backtop"
        @click="backToTop"
      >
        <template #icon><AppIcon name="back" :size="14" /></template>
        回到顶部
      </n-button>
    </div>

    <MediaPreview
      v-if="previewMounted"
      v-model:show="previewShow" :row="previewRow" :rows="rows"
      @update:row="previewRow = $event"
    />
  </div>
</template>

<style scoped>
/*
  与其余页同一个坑：父级是块级滚动容器，flex: 1 无效，高度只能靠 height: 100%
  取到。有了确定高度，网格卡片才会自己滚（滚的是卡片，不是整页）。
*/
.page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  height: 100%;
  min-height: 0;
  padding: 24px 30px 26px;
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
  align-items: baseline;
  gap: 14px;
  min-width: 0;
  flex-wrap: wrap;
}
/* 总览那串数字用 display 字：它们是会变的数，不是句子 */
.head-count {
  font-size: var(--fs-aux);
  color: var(--text-3);
}
.head-count .num {
  color: var(--text-2);
  font-weight: var(--fw-medium);
}
.sum-sep {
  margin: 0 4px;
  color: var(--line-strong);
}
.head-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
}
.head-sort {
  width: 152px;
}
.head-author {
  width: 168px;
}

/* 网格直接落在页面底上：封面本身就是主角，外面不再包一层大卡片。
   滚动条仍归这一层管（虚拟窗口的滚动容器不能换）。 */
.grid-card {
  flex: 1 1 auto;
  min-height: 200px;
  padding: 2px 2px 12px;
  border: none;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  overflow-y: auto;
  overflow-x: hidden;
  /* 虚拟窗口换行时上下撑杆高度会变，浏览器滚动锚定会跟着改 scrollTop，
     和窗口自己的行号换算打架。关掉锚定，位置只由上面的 reanchor 管。 */
  overflow-anchor: none;
}
/* 首屏读取中的静态骨架：与真实网格同列宽、同 3:4 比例，数据回来时位置不跳。
   刻意不做扫光动画（常驻动画预算：运行前 0 个，见 docs/design-system.md §5）。 */
.sk-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: var(--sp-md);
  align-content: start;
}
.sk-tile {
  aspect-ratio: 3 / 4;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background:
    linear-gradient(135deg, var(--fill-soft), transparent 62%),
    var(--bg-surface);
}
/* 空态那一格要接住 Sparkles 那层绝对定位的星尘（层级靠 isolate 收在自己这儿，
   免得它钻到下面那层背景上）。 */
.media-empty {
  position: relative;
  isolation: isolate;
  min-height: 100%;
  border-radius: var(--r-md);
  background: radial-gradient(
    circle at 50% 38%,
    color-mix(in srgb, var(--brand) 6%, transparent),
    transparent 46%
  );
}
.media-empty .empty-title {
  font-size: var(--fs-h3);
  line-height: var(--lh-h3);
}
/* 虚拟窗口上下那两根撑杆。`flex: none` 与"不吃指针"都是防御性的：
   它是纯高度，将来卡片改成 flex 容器时不该被压缩，也不该挡住格子的点击。 */
.v-strut {
  flex: none;
  pointer-events: none;
}
/* 无限滚动的哨兵：它是网格的兄弟节点（不在网格里），所以自己拉通居中。
   padding 比别处厚一点：它是"墙上最后一行"，得跟封面之间留出喘气的地方，
   不然那句"继续往下滚"会读成某张封面的脚注。 */
.grid-foot {
  display: flex;
  justify-content: center;
  padding: var(--sp-lg) 0 var(--sp-sm);
}
.foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  flex: none;
}

@media (max-width: 720px) {
  .page {
    padding: 18px 16px 22px;
  }
  .head,
  .foot {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
