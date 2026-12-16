<script setup>
/**
 * 封面网格 —— 记录页的「封面」视图与媒体库共用这一份。
 *
 * 抽出来的理由和弹层那套版式一样：抄第二份必然漂。这里要漂的东西还特别多 ——
 * 懒加载的观察器、缺文件的三态（实线 / 虚线 / 占位图标）、角标文案、
 * GlareCard 的圆角、以及"没挂载时给什么占位符"。
 *
 * 其中一条是真会出事的：**什么时候给这一格要画面、什么时候把它交还**
 * （P15 之前那一条写的是"什么时候挂 `<video>` / `<img>`"，判据没变，变的是格子里
 * 放的东西）。一格就是一个 mp4 封面，几十个 `<video preload="metadata">` 同时起来 =
 * 几十次 Range 请求一起砸向本机内核（每张封面都要读文件头、解一帧），滚动当场卡住手。
 * 所以只要滚到附近的，其余留一枚占位符 —— 类型和"不在"照样写在上面。
 *
 * P12 把这里从"**见过就不再卸**"（只增不减的 `seenIds`）改成"进出都跟"，靠
 * 240px 进 / 720px 出两条线做滞回 —— 方向对，但 P13 实测发现**那套判据一次都没
 * 生效**，而且判据的单位本身也不对：
 *
 *   ① **root 给错了**。观察器的 root 之前是 `.media-grid` —— 那是**内容层**
 *      （高度 = 全部格子），不是滚动容器。浏览器按 root 自己的盒子算交叠，而格子
 *      全在盒子里，于是**每一格都算"相交"**，整面墙的媒体都挂上了。实测 2200×1300：
 *      窗口里 110 格 → 挂了 110 份媒体，连视口外 400px 的 22 格也在各自解首帧
 *      （`.tile-fallback` 计数为 0，占位符从没露过面）。现在 root 走 `watchRoot()`，
 *      向上找最近的滚动祖先。
 *   ② **判据不该以"像素"为单位**。rootMargin 是像素：窗口越大，划进来的格子越多，
 *      4K 全屏下屏外那一圈能排好几行 —— 这正是用户说的"全屏下 CPU 明显"。现在改成
 *      **按格子数**算预算：看得见的全挂，屏外最多再挂 `LIVE_EXTRA` 格（离可见区
 *      最近的那些）。屏外预加载的量于是与窗口大小**无关**。
 *
 * 排序不量坐标：网格是行优先排的，DOM 顺序就等于"离视口由近及远"，从可见块的
 * 两头交替往外取即可 —— 给每格都 `getBoundingClientRect()` 一次反而是把强制重排
 * 引进滚动路径。
 *
 * P15 换掉的是**挂进预算的那一样东西**：预算只管"几格"，这一版管"格子里是什么"。
 * 以前一进预算就造一个 `<video preload="metadata">`（图片是 `<img>`），出预算连元素
 * 一起扔 —— 于是每一路过都是完整一整套：发请求 + 起解码器 + 留一层合成，
 * 扔掉时这三样全丢。基线实测"滚 20 行再滚回来"：挂载 +181/−181、`/api/media`
 * 94 次、**重复读盘 20.7MB**、渲染主线程 2143ms，而其中只有 35ms 是我们自己的脚本
 * —— CPU 全花在解码上，并且"往回看"比"头一次看"还贵，因为零缓存。
 * 现在格子里是一块 canvas：图由 `thumbQueue` 按并发上限生成（元素池复用、可取消、
 * 带超时），落成 ImageBitmap 进 `thumbCache`（按字节封顶），回到屏上只剩一次
 * `drawImage`。**格子本身不再攥着活的解码器** —— 全页只有并发上限那么几个。
 * 这些加上缓存里的位图在离场时也不再留下：卸载走 `disposePools()` +
 * `purge(KEEP_ON_LEAVE)`，它们都在堆外，不清等于把这页的内存永久挂在树上。
 *
 * 点击分流留在这里（与主页当年的横带同一条口径）：能预览就交给宿主弹窗，
 * 文件已不在时既不弹空预览也不去开外部程序，只有"类型不认识但文件在"
 * 才退回资源管理器。宿主只管把 `open` 事件接到自己的预览弹窗上。
 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import AnimatedTooltip from "./inspira/AnimatedTooltip.vue";
import GlareCard from "./inspira/GlareCard.vue";
import { canPreview, mediaLabel, previewTag } from "../utils/media";
import { getBitmap, KEEP_ON_LEAVE, putBitmap, purge, thumbKey, thumbSize } from "../utils/thumbCache";
import { cancel, cancelAll, disposePools, forgetFailures, schedule } from "../utils/thumbQueue";
import { fmt, mediaSrc, openPath } from "../api";

/** 屏外最多**再**预挂几格（离可见区最近的那些）。
 *  这个数是**性能预算**，不是视觉参数：它不随窗口变大而变大，所以 4K 全屏下
 *  屏外也不会成排地起来几十个 `<video>`（见文件头第 ② 条）。 */
const LIVE_EXTRA = 12;
/** 首屏这几格走最高优先级（队列那边同时短时把并发提到 6）：第一次进这页的
 *  观感全在这一批上，晚一步做的图都会让首屏缺一块。 */
const FIRST_SCREEN = 16;

const props = defineProps({
  /** 要画的记录行（后端 /api/records 的原样输出）。 */
  rows: { type: Array, default: () => [] },
  /** 每格的 data-test 名。探针与 e2e 靠它找格子，两个调用点各用各的。 */
  testId: { type: String, default: "grid-item" },
  /** 每列的最小宽度。媒体库更密一些 —— 它是一面"看东西"的墙。 */
  min: { type: Number, default: 188 },
  /** 紧凑档：封面用 3:4 竖幅、下面不写字。媒体库用它，一屏能多读好几张。 */
  dense: { type: Boolean, default: false },
  /** 类型标签的兜底词（类型认不出来时用它）。 */
  label: { type: String, default: "作品" },
  /** 行 → key。默认用记录 id；媒体库的**循环**里同一件作品会出现第二次，
   *  那时 id 会撞，得由宿主给一个带轮次的 key（`(row) => row.key`）。 */
  rowKey: { type: Function, default: null },
  /** 数据集身份：值一变就清空失败档案 / 取消在飞任务（换筛选、翻页、换排序）。
   *  媒体库的虚拟窗口每次跨行都会换掉 `rows[0]`，不能再拿"首行 id 变没变"
   *  当数据集判据 —— 那会把每次滚动跨行都误判成换数据集，取消整条缩略图队列。 */
  datasetKey: { type: [String, Number, Boolean], default: null },
});

const emit = defineEmits(["open"]);

const rootEl = ref(null);
/** 当前**挂着 `<video>` / `<img>`** 的那些格子（按 key）。这个集合既要增也要减。 */
const liveIds = ref(new Set());
/** 这一拍**看得见**的格子（按 key）。不进响应式：它只在重建预算时被读一次。 */
let visIds = new Set();
let visWatch = null;
/** 已经交给观察器的格子（按 key）。 */
let observed = new Set();

function keyOf(row) {
  const raw = props.rowKey ? props.rowKey(row) : row.id;
  // 兜底回记录 id：宿主给的 key 拿不到时（还没量出行距那一瞬间）不许全撞成
  // 同一个 "undefined"，那会让整面墙的 DOM 复用错位。
  return String(raw === undefined || raw === null ? row.id : raw);
}

/**
 * 交叠判据的基准 —— **滚动容器**，不是这层网格（见文件头第 ① 条：给成
 * `.media-grid` 时判据整条失效，因为格子全在它盒子里）。
 *
 * 向上找最近的可滚动祖先：媒体库与记录页各有一张 `.grid-card`（都是
 * `overflow-y: auto`）。实在找不到（将来谁把网格塞进一个不滚的容器）就退回
 * 视口 —— 宁可多挂一点，也不能整面墙停在占位符上。
 */
function watchRoot() {
  let el = rootEl.value?.parentElement || null;
  while (el && el !== document.body) {
    const style = getComputedStyle(el);
    if (/(auto|scroll)/.test(style.overflowY) && el.clientHeight > 0) return el;
    el = el.parentElement;
  }
  return null;
}

function sameSet(a, b) {
  if (a.size !== b.size) return false;
  for (const value of a) if (!b.has(value)) return false;
  return true;
}

function tileObservers() {
  if (visWatch) return true;
  if (!rootEl.value) return false;
  const root = watchRoot();
  visWatch = new IntersectionObserver((entries) => {
    let changed = false;
    for (const entry of entries) {
      const id = entry.target.dataset.tile;
      if (entry.isIntersecting) {
        if (!visIds.has(id)) { visIds.add(id); changed = true; }
      } else if (visIds.delete(id)) {
        changed = true;
      }
    }
    if (changed) syncLive();
  }, root ? { root } : {});
  return true;
}

/**
 * 谁该挂媒体：**看得见的全部** + 屏外最近的 `LIVE_EXTRA` 格。
 *
 * 可见那块永远整块保留 —— 预算只在**屏外**生效，所以收得再紧也不会出现
 * "眼前这一格停在占位符上"。屏外那几格按 DOM 顺序从可见块两头交替往外取
 * （行优先顺序 = 离视口由近及远），不量坐标、不进滚动路径。
 */
function syncLive() {
  const wall = [...(rootEl.value?.querySelectorAll("[data-tile]") || [])];
  const next = new Set();
  if (!wall.length) {
    if (liveIds.value.size) liveIds.value = next;
    return;
  }
  let first = -1;
  let last = -1;
  wall.forEach((el, index) => {
    if (!visIds.has(el.dataset.tile)) return;
    next.add(el.dataset.tile);
    if (first < 0) first = index;
    last = index;
  });
  if (first < 0) {
    // 可见集合还没到位（换档 / 切页后的第一拍，观察器还没回报）：先把窗口最前面
    // 那几格挂上，首屏不至于是空的；下一拍真正的可见块就会替换掉它们。
    for (let i = 0; i < Math.min(wall.length, LIVE_EXTRA); i += 1) {
      next.add(wall[i].dataset.tile);
    }
  } else {
    const budget = next.size + LIVE_EXTRA;
    let before = first - 1;
    let after = last + 1;
    while (next.size < budget && (before >= 0 || after < wall.length)) {
      if (after < wall.length) {
        next.add(wall[after].dataset.tile);
        after += 1;
      }
      if (next.size >= budget) break;
      if (before >= 0) {
        next.add(wall[before].dataset.tile);
        before -= 1;
      }
    }
  }
  // 优先级的原点也在这一次算出来：队列按"离视口中心多远"排序，别再量一遍坐标
  centerIndex = first < 0 ? 0 : Math.round((first + last) / 2);
  // 换整份新对象才惊动模板；等价就不赋值（跨一行就会被叫一次，别白渲染）
  if (!sameSet(liveIds.value, next)) liveIds.value = next;
}

/** 把观察器对齐到当前墙上的格子：多退少补，然后按预算重算该挂谁。 */
function syncTiles() {
  const root = rootEl.value;
  if (!root || !tileObservers()) return;
  const tiles = [...root.querySelectorAll("[data-tile]")];
  const present = new Set(tiles.map((el) => el.dataset.tile));
  for (const id of [...observed]) {
    if (present.has(id)) continue;
    observed.delete(id);
    // 格子已经不在墙上了（换了筛选、或虚拟窗口把它推了出去）：可见集合里也别
    // 留着 —— 它那份媒体随元素一起没了，留着会让后来拿到同一个 key 的那次白挂。
    visIds.delete(id);
  }
  for (const el of tiles) {
    const id = el.dataset.tile;
    if (observed.has(id)) continue;
    observed.add(id);
    visWatch.observe(el);
  }
  syncLive();
}

/* —— 缩略图：预算定了"哪几格要图"，这一节决定"图从哪来" ——
   命中缓存就是 `drawImage` 一次；没命中才向队列要一条任务，做好了由回调画上去。
   格子出预算时只 `cancel`：那张位图如果在缓存里就留着（下次回来不用重解），
   如果还在队列里就直接摘掉。 */

/** 已经画上的格子（按 key）。canvas 在但没画时，上面盖着 `.tile-fallback`。 */
const painted = ref(new Set());
/** 这一轮向队列要过的 key —— 用来把"已经不在预算里"的那些撤掉。 */
let requested = new Set();
/** 优先级的原点：可见块的中心在第几格（离它越远越晚做）。 */
let centerIndex = 0;
/** 这一拍墙上的格子 key → 当前 canvas。reconcile 重建一次，异步回调直接查表，
 *  不再对整面墙做线性 querySelectorAll（一屏几十格 × 每次缩略图落地一次）。 */
let canvasIndex = new Map();
/** 同一帧内落地的缩略图合并成一次 painted 更新：原来每画一格就换一份新 Set，
 *  一屏几十格落地 = 整面墙重渲染几十次。 */
let paintQueue = [];
let paintRaf = 0;

function flushPainted() {
  paintRaf = 0;
  if (!paintQueue.length) return;
  const next = new Set(painted.value);
  for (const key of paintQueue) next.add(key);
  paintQueue = [];
  if (next.size !== painted.value.size) painted.value = next;
}

function markPainted(key) {
  if (painted.value.has(key) || paintQueue.includes(key)) return;
  paintQueue.push(key);
  if (!paintRaf) paintRaf = requestAnimationFrame(flushPainted);
}

function measureCanvas(canvas) {
  if (!canvas.clientWidth || !canvas.clientHeight) return null;
  return thumbSize(canvas.clientWidth, canvas.clientHeight);
}

function paint(canvas, bitmap, key) {
  // 已经画过且尺寸没变就别重来：`canvas.width = …` 会把整块擦掉，
  // 而 reconcile 每滚一行就跑一遍，重复擦画等于白要一次合成。
  if (canvas.dataset.painted === "1"
    && canvas.width === bitmap.width && canvas.height === bitmap.height) return;
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  canvas.dataset.painted = "1";
  markPainted(key);
}

/** 回调可能在一两秒之后才到，那时这一格可能已经被窗口换掉了 —— 按 key 现查。
 *  不用 `[data-tile="…"]` 选择器：key 里有 `#`（轮次后缀），塞进选择器要么转义
 *  要么截断，而 `dataset.tile` 是原样比较，压根没有这一类问题。 */
function canvasOf(key) {
  const hit = canvasIndex.get(key);
  if (hit && hit.isConnected) return hit;
  const wall = rootEl.value?.querySelectorAll("[data-tile]") || [];
  for (const el of wall) {
    if (el.dataset.tile === key) {
      const canvas = el.querySelector(".tile-media");
      if (canvas) canvasIndex.set(key, canvas);
      return canvas;
    }
  }
  return null;
}

function tileKind(row) {
  const tag = previewTag(row);
  return tag === "video" || tag === "img" ? tag : "";
}

function reconcileThumbs() {
  const wall = [...(rootEl.value?.querySelectorAll("[data-tile]") || [])];
  const byKey = new Map(props.rows.map((row) => [keyOf(row), row]));
  const wanted = new Set();
  const onWall = new Set();
  const nextCanvasIndex = new Map();
  wall.forEach((el, index) => {
    const key = el.dataset.tile;
    onWall.add(key);
    const canvas = el.querySelector(".tile-media");
    if (canvas) nextCanvasIndex.set(key, canvas);
    if (!liveIds.value.has(key)) return;
    const row = byKey.get(key);
    if (!canvas || !row) return;
    const kind = tileKind(row);
    if (!kind) return;
    const size = measureCanvas(canvas);
    // 还没布局出尺寸（换档那一拍、或格子刚挂上）：下一拍再要，别拿 0×0 去解码
    if (!size) return;
    const thumb = thumbKey(row, size.w, size.h);
    wanted.add(thumb);
    const hit = getBitmap(thumb);
    if (hit) {
      paint(canvas, hit, key);
      return;
    }
    const first = index < FIRST_SCREEN;
    schedule({
      key: thumb,
      // 缓存与失败档案都跟**作品**走，不跟轮次走：同一件作品在第二轮不该重解一遍
      id: row.id,
      src: mediaSrc(row),
      kind,
      w: size.w,
      h: size.h,
      priority: first ? index - FIRST_SCREEN : Math.abs(index - centerIndex),
      first,
      onDone: (bitmap) => {
        if (!bitmap) return;
        putBitmap(thumb, bitmap);
        const live = canvasOf(key);
        if (live) paint(live, bitmap, key);
      },
    });
  });
  canvasIndex = nextCanvasIndex;
  for (const key of requested) if (!wanted.has(key)) cancel(key);
  requested = wanted;
  if (painted.value.size) {
    // 不在墙上的画过标记要跟着收掉：格子会被回收重建，留着会让复用的新 canvas 空白着
    const next = new Set([...painted.value].filter((k) => onWall.has(k)));
    if (next.size !== painted.value.size) painted.value = next;
  }
}

/** 换档 / 切筛选：数据集整份换了，失败档案得跟着清 —— 不然老 id 的失败一路跟着走。 */
function resetForNewData() {
  cancelAll();
  forgetFailures();
  requested = new Set();
  canvasIndex = new Map();
  if (paintRaf) {
    cancelAnimationFrame(paintRaf);
    paintRaf = 0;
  }
  paintQueue = [];
}

/* 数据集身份优先用宿主给的 `datasetKey`（媒体库换档/换排序/换主播、记录页翻页与
   筛选）；没给才退回旧的"首行 id"判据。 */
let lastHeadId = null;
let lastDatasetKey = null;
let hasDatasetKey = false;

function maybeResetForDataset() {
  if (props.datasetKey !== null && props.datasetKey !== undefined) {
    hasDatasetKey = true;
    if (props.datasetKey !== lastDatasetKey) {
      lastDatasetKey = props.datasetKey;
      resetForNewData();
    }
    return;
  }
  if (hasDatasetKey) return;
  const head = props.rows[0]?.id;
  if (head !== lastHeadId) resetForNewData();
  lastHeadId = head;
}

/** 合并同一拍里的多次对账：滚过一行时 rows 变化与 IntersectionObserver 往往前后脚
 *  到达，以前各跑一次整墙查询 + 预算重建；现在一帧内最多跑一次。 */
let reconcileQueued = false;
let tilesDirty = false;

function queueReconcile(needTiles = false) {
  if (needTiles) tilesDirty = true;
  if (reconcileQueued) return;
  reconcileQueued = true;
  nextTick(() => {
    reconcileQueued = false;
    const tiles = tilesDirty;
    tilesDirty = false;
    if (tiles) syncTiles();
    reconcileThumbs();
  });
}

watch(liveIds, () => queueReconcile(false));
watch([() => props.datasetKey, () => props.rows], () => {
  maybeResetForDataset();
  queueReconcile(true);
});

/* 格子尺寸变了要重新对账：缓存键里带着尺寸，所以旧尺寸那批会被 LRU 自然淘汰，
   不必像 V2 第二十三条那样整份清空 —— 键已经分开了，清掉反而是把"拖回去还得
   重新解码一遍"这笔账算给用户。 */
let sizeWatch = null;
let sizeTimer = 0;

onMounted(() => {
  nextTick(() => {
    syncTiles();
    reconcileThumbs();
  });
  if (typeof ResizeObserver === "undefined") return;
  sizeWatch = new ResizeObserver(() => {
    clearTimeout(sizeTimer);
    sizeTimer = setTimeout(() => nextTick(reconcileThumbs), 200);
  });
  if (rootEl.value) sizeWatch.observe(rootEl.value);
});

onBeforeUnmount(() => {
  visWatch?.disconnect();
  visWatch = null;
  observed = new Set();
  visIds = new Set();
  clearTimeout(sizeTimer);
  sizeWatch?.disconnect();
  sizeWatch = null;
  if (paintRaf) {
    cancelAnimationFrame(paintRaf);
    paintRaf = 0;
  }
  paintQueue = [];
  canvasIndex = new Map();
  // 离场收口：这页的内存几乎都在堆外 —— 位图与解码器缓冲都不归 GC 管，
  // 光把引用扔掉等于没还。留 KEEP_ON_LEAVE 张给二次进入的首屏，池位整份拆掉。
  // 挂在格子上而不是 MediaView 上：Vue 是先跑父的 beforeUnmount 再跑子的，
  // 放父组件里会早于这里的一次 `cancelAll`，队列还能从残留的队首再捞一条起来。
  disposePools();
  purge(KEEP_ON_LEAVE);
  requested = new Set();
});

function tileReady(row) {
  // 有画面 = 在挂载预算里 + 类型真能解出画面（音频没有封面，硬挂只会得一片空白）
  return liveIds.value.has(keyOf(row)) && canPreview(row) && tileKind(row) !== "";
}

/** 画上了没有。没画上的那一格上面盖着类型符，而不是一片黑 —— 解码是异步的。 */
function tilePainted(row) {
  return painted.value.has(keyOf(row));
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

function onOpen(row) {
  if (canPreview(row)) {
    emit("open", row);
    return;
  }
  // 文件已不在时不去开资源管理器，也不弹空预览；只有"类型不认识但文件在"
  // 才退回资源管理器。
  if (row.file_exists !== false && row.file_path) openPath(row.file_path);
}

/**
 * 紧凑档的悬停浮卡副行：作者 · 体积 · 类型。
 *
 * 紧凑档的封面下面不写字（一屏要多读好几张），那些字就靠这一行补回来 ——
 * 浮卡本来就是为"格子底下写不下的那行字"做的。文件不在磁盘上时也在这儿说清，
 * 免得点下去才发现打不开。
 */
function captionOf(row) {
  const parts = [row.author_name || "未知作者", fmt.fmtBytes(row.file_size),
                 mediaLabel(row, props.label)];
  if (row.file_exists === false) parts.push("文件已不在磁盘上");
  return parts.filter(Boolean).join(" · ");
}

/** 紧凑档浮卡的标题：有标题用标题，没有就用类型名（空浮卡比没有浮卡更怪）。 */
function headOf(row) {
  return row.title || mediaLabel(row, props.label);
}
</script>

<template>
  <div
    ref="rootEl"
    class="media-grid"
    :style="{ '--tile-min': `${min}px` }"
    :class="{ 'is-dense': dense }"
    data-test="tile-wall"
  >
    <component
      :is="dense ? AnimatedTooltip : GlareCard"
      v-for="row in rows" :key="keyOf(row)"
      :class="['tile-shell', dense ? 'tile-host' : '']"
      v-bind="dense ? { label: headOf(row), caption: captionOf(row) } : {}"
    >
      <div
        class="tile"
        :class="{ 'is-missing': row.file_exists === false }"
        :data-tile="keyOf(row)"
        :data-media="row.media_type || ''"
        :data-file-exists="row.file_exists === false ? 'false' : 'true'"
        :title="row.title || ''"
        role="button"
        :aria-label="row.title || mediaLabel(row, label)"
        :data-test="testId"
        tabindex="0"
        @click="onOpen(row)"
        @keydown.enter.prevent="onOpen(row)"
      >
        <div class="tile-stage">
          <!-- 画面是一块 canvas：它只负责"把命中的位图画出来"，不当缓存对象。
               `data-src` 是探针的锚点（画面只许来自本地 /api/media，见 e2e 里
               那条 `bad`）—— canvas 没有 `.src`，这条契约得换个地方说。 -->
          <canvas
            v-if="tileReady(row)"
            class="tile-media"
            :data-src="mediaSrc(row)"
            :data-kind="previewTag(row)"
          />
          <div v-if="!tilePainted(row)" class="tile-fallback">
            <AppIcon :name="tileFallbackIcon(row)" :size="22" />
          </div>
          <span class="tile-tag num">
            {{ mediaLabel(row, label) }}
            <template v-if="row.file_exists === false">· 不在</template>
          </span>
          <!-- 操作浮在封面上：默认不占视线，指针或键盘落到这一格才出现。
               给不给、给几个由宿主决定（记录页多一个删除）。 -->
          <div v-if="$slots.ops" class="tile-ops">
            <slot name="ops" :row="row" />
          </div>
        </div>
        <div v-if="!dense" class="tile-info">
          <div class="tile-title clip2">{{ row.title || "（无标题）" }}</div>
          <div class="tile-meta">
            <span class="t-aux t-mute clip">{{ row.author_name || "—" }}</span>
            <span class="num t-aux t-dim">{{ fmt.fmtBytes(row.file_size) }}</span>
          </div>
        </div>
      </div>
    </component>
  </div>
</template>

<style scoped>
.media-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(var(--tile-min, 188px), 1fr));
  gap: 14px;
  align-content: start;
}
.tile-shell {
  border-radius: 15px;
}
/* 紧凑档外面套的是悬停浮卡，它的宿主也得自己长满格子 —— 不写 height: 100%
   时网格行高只按封面算，浮卡那层会比邻居矮一截。 */
.tile-host {
  height: 100%;
}
.tile {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  border: 1px solid var(--card-outline);
  border-radius: 15px;
  background: var(--bg-surface);
  box-shadow: var(--card-shadow);
  cursor: pointer;
  overflow: hidden;
  transition:
    border-color var(--mo-normal) var(--ease),
    box-shadow var(--mo-normal) var(--ease),
    transform 0.3s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.tile:hover {
  border-color: var(--line-strong);
  box-shadow: var(--panel-shadow);
  transform: translateY(-4px);
}
.tile:active {
  transform: translateY(-2px) scale(0.992);
}
.tile:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.tile-stage {
  position: relative;
  aspect-ratio: 16 / 10;
  background: var(--bg-well);
  overflow: hidden;
}
.tile-stage::after {
  content: "";
  position: absolute;
  inset: auto 0 0 0;
  height: 46%;
  background: linear-gradient(
    180deg,
    transparent,
    color-mix(in srgb, var(--scrim) 84%, transparent)
  );
  opacity: 0;
  transition: opacity 0.28s var(--ease);
  pointer-events: none;
}
.tile:hover .tile-stage::after,
.tile:focus-within .tile-stage::after {
  opacity: 1;
}
/* 紧凑档的封面用竖幅：抖音的作品大多 9:16，16:10 会把上下裁掉一多半，
   一屏看下来每张都只剩"腰"。3:4 是竖幅与横窗之间的折中，也不至于把
   图集那张横图裁得只剩中间一条。 */
.is-dense .tile-stage {
  aspect-ratio: 3 / 4;
}
.tile-media {
  /* canvas 的宽高由绘制时按格子尺寸设定（见 paint），这里只管铺满。
     位图本身就是按这一格的长宽比裁出来的，所以拉伸不会变形。 */
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  transition: transform 0.65s cubic-bezier(0.2, 0.8, 0.2, 1);
}
.tile:hover .tile-media {
  transform: scale(1.045);
}
.tile-fallback {
  /* 压在 canvas 之上：解码回来之前它盖着，之后由 `tilePainted` 收掉。
     留在这儿而不是 v-else，是因为画是异步的 —— 中间那一段必须给点东西看。
     用材质渐变而不是纯黑：浅色主题下黑块太刺眼，也像"坏了"。 */
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: var(--text-2);
  background:
    radial-gradient(circle at 50% 42%, var(--fill-soft), transparent 62%),
    linear-gradient(145deg, var(--bg-elevated), var(--bg-well));
}
.tile-tag {
  position: absolute;
  z-index: 1;
  right: 10px;
  bottom: 10px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border: 1px solid color-mix(in srgb, var(--on-brand) 14%, transparent);
  border-radius: var(--r-sm);
  background: color-mix(in srgb, var(--scrim) 72%, transparent);
  color: var(--on-brand);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  font-weight: var(--fw-medium);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}
/* 操作浮在封面上：默认不占视线，指针或键盘落到这一格才出现 */
.tile-ops {
  position: absolute;
  z-index: 2;
  top: 7px;
  right: 7px;
  display: flex;
  gap: 3px;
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
  gap: 4px;
  padding: 8px 10px 10px;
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
/* 文件不在：虚线边 + 角标那句"不在"，跟别处同一套说法（不是一片黄） */
.is-missing {
  border-style: dashed;
}
.is-missing .tile-tag {
  color: var(--text-3);
}
</style>
