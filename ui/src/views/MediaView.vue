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
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { NButton, NSelect } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaGrid from "../components/MediaGrid.vue";
import MediaPreview from "../components/MediaPreview.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import Sparkles from "../components/inspira/Sparkles.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import {
  RECORD_SORTS, MEDIA_KINDS, data, loadMoreMedia, openPath,
  refreshMedia, refreshRecordFilters,
} from "../api";
// 预览按钮的置灰条件走共用模块：自己写 `row.file_exists === false` 是同一件事的
// 第二份判断（少了"类型认得 + 有路径"两条），而这份判断只允许有一处（见 utils/media.js）。
import { canPreview } from "../utils/media";

/* —— 数据 ——
   store 里的 `data.media` 是**独立 slice**：不复用 `data.records`，
   否则两个页面的每页条数与筛选项会互相改（主页「最近下载」当年就是这么把
   记录页每页条数改成 3 的，见 N25）。 */
const rows = computed(() => data.media.rows || []);
const total = computed(() => data.media.count || 0);
const sort = computed(() => data.media.sort || "published:desc");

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

/* 换档统一走这一条：取完数要 nextTick + rearm()。少了这一步，如果哨兵在换档前后
   **都**处于"已相交"（比如从一处滚到底，切到另一档也只有一屏多点），观察器收不到
   交叠变化，就一直不会续下一页 —— 用户看到"还有更多"却怎么滚都不动。
   P12 起还要顺手把**窗口状态**清干净：轮数回 1、滚回顶部、重量一次列数与行距。
   不清的话，从别处滚下来时那个 `scrollTop` 会直接落到新列表的几百行之后 ——
   屏幕上一片空，看起来像"筛完之后什么都没有"。 */
async function switchFilter(patch) {
  await refreshMedia({ page: 1, ...patch });
  laps.value = 1;
  scrollTop.value = 0;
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

const authorOptions = computed(() => [
  { label: "全部主播", value: "" },
  ...data.recordAuthors.map((item) => ({
    label: `${item.name}（${item.count}）`,
    value: encodeAuthor(item),
  })),
]);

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

/** 全库都取回来了没有 —— "到底"这件事只有取完才成立，没取完的底部只是这一批的底部。 */
const allLoaded = computed(() => rows.value.length > 0 && rows.value.length >= total.value);
/** 已取到的内容占多少行。 */
const contentRows = computed(() => Math.ceil(rows.value.length / cols.value));
/** 循环轮数：滚到全库末尾再加一轮，槽位就继续往下长。 */
const laps = ref(1);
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
  const n = rows.value.length;
  if (!n || !cols.value) return 1;
  const slot = Math.max(0, (endRow.value - OVERSCAN) * cols.value - 1);
  return Math.floor(slot / n) + 1;
});

/* 交给网格的那一小段。**整行**切（`startRow * cols` 起），否则窗口一挪，
   第一行的格子就会从第二列开始排，整面墙错位。
   key 必须带轮次：同一件作品在第二轮会再出现一次，光用记录 id 会撞。 */
const windowRows = computed(() => {
  const list = rows.value;
  const n = list.length;
  if (!n) return list;
  if (!rowStride.value) return list;
  const from = startRow.value * cols.value;
  const to = Math.min(endRow.value * cols.value, totalRows.value * cols.value);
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

/** 网格的 `:key`。写成具名函数而不是内联箭头：内联的话每渲染一次都是一个
    新函数，子组件的 props 就每次都"变了"。兜底回记录 id —— 还没量出行距时窗口
    整份收下，那一批是没有 `key` 的，缺了兜底会全撞成 "undefined"。 */
function rowKeyOf(row) {
  return row.key || row.id;
}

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
}

let layoutWatch = null;
let scrollRaf = 0;

/* 滚动只抄一个数：`startRow` 是按步距取整的，所以一屏内滚来滚去它并不变，
   下游的窗口（与整面墙的重排）自然也不会跟着抖。 */
function onScroll() {
  if (scrollRaf) return;
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0;
    const card = gridCardEl.value;
    if (card) scrollTop.value = card.scrollTop;
  });
}

/* 行数一变就重量一次：第一次取数回来时网格才刚出现（之前 `measure` 量到的是空），
   列数与行距都得等它在了才有意义。 */
watch(() => rows.value.length, () => nextTick(measure));
watch(() => cols.value, () => nextTick(measure));

/* —— 触底 ——
   还有页就取下一页；全库取完了就**再加一轮**：槽位继续往下长，接回开头，
   中间没有"到这儿就是全部了"那种断点（用户口径：「滚动到底后从头开始加载，
   中间不能断」）。滚动空间因此会一直长 —— 这就是"能一直往下看"的代价，
   而 DOM 与媒体始终只有一屏。 */
async function reachBottom() {
  if (loadingMore.value) return;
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
  /* 加一轮，而且要**一次接够**：库比一屏还小时（比如总共 12 件），加一轮之后
     墙仍然比视口矮，哨兵还停在视野里 —— 观察器收不到新的交叠变化，内容也就不再
     往前长了，人看到的是"说好从头再来，却什么都没多"。所以这里直接算够到
     一屏 + 两行为止。 */
  const perRow = contentRows.value * rowStride.value;
  const need = perRow > 0
    ? Math.ceil((viewH.value + rowStride.value * 2) / perRow)
    : 1;
  laps.value = Math.max(laps.value + 1, need);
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

function openPreview(row) {
  previewRow.value = row;
  previewShow.value = true;
}

onMounted(async () => {
  // 页头的类型总览与「按主播筛选」的选项来自同一次请求（/api/records/filters）
  try {
    await Promise.all([refreshMedia({ page: 1 }), refreshRecordFilters()]);
  } finally {
    // 取数失败也要放行：卡在"正在读取"比空态更难看，而错误由 store 那边统一提示
    ready.value = true;
  }
  await nextTick();
  // 先量再挂哨兵：行距量不出来时窗口整份收下，量出来之后才会收敛到一屏
  measure();
  layoutWatch = new ResizeObserver(() => {
    measure();
  });
  if (gridCardEl.value) layoutWatch.observe(gridCardEl.value);
  bindMore();
  rearm();
});

onBeforeUnmount(() => {
  if (moreWatch) moreWatch.disconnect();
  moreWatch = null;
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
        <h1 class="t-h2"><TextShimmer>媒体库</TextShimmer></h1>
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
          test-id="media-item"
          label="作品"
          :min="164"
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

      <div v-else-if="ready" class="empty-state media-empty" data-test="media-empty">
        <!-- 撒完自己就停的一把星尘，不是常驻粒子：它要说的是"这里还空着"，
             说一次就够（常驻动画预算见 docs/DESIGN.md §5）。 -->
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
           全库取完之后每一次触底都再加一轮，于是可以一直往下看。
           用 v-show 而不是 v-if —— 挂载条件会让 ref 晚一拍，观察器就挂到 null 上
           （N43 那条）。空库时它 display:none，IntersectionObserver 自然不触发。 -->
      <div
        v-show="rows.length" ref="sentinelEl"
        class="grid-foot" data-test="media-sentinel"
      >
        <span v-if="loadingMore" class="t-aux t-dim">正在加载更多…</span>
        <span v-else-if="hasMore" class="t-aux t-dim">继续往下滚，还有更多</span>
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
    </div>

    <MediaPreview v-model:show="previewShow" :row="previewRow" />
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
.head-id {
  display: flex;
  align-items: baseline;
  gap: var(--sp-md);
  min-width: 0;
}
/* 总览那串数字用 display 字：它们是会变的数，不是句子 */
.head-count {
  font-size: var(--fs-aux);
  color: var(--text-3);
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

/* 网格卡：与记录页的封面视图同一档材质（内凹井）—— 封面是嵌进去的，
   卡片本身不该再浮一层。滚的是它，整页不滚。 */
.grid-card {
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
/* 空态那一格要接住 Sparkles 那层绝对定位的星尘（层级靠 isolate 收在自己这儿，
   免得它钻到下面那层背景上）。 */
.media-empty {
  position: relative;
  isolation: isolate;
  min-height: 100%;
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
    padding: var(--sp-md) var(--sp-md) var(--sp-lg);
  }
  .head,
  .foot {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
