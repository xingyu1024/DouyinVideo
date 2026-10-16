/**
 * 缩略图缓存 —— 缓存的是 ImageBitmap，不是 Canvas。
 *
 * 为什么必须分清这两样：Canvas 是 DOM 节点，缓存它等于让缓存层攥住一屏元素
 * （虚拟窗口的格子会被反复回收重建，攥着它们就是内存敞口）。ImageBitmap 是
 * 解码器出来的**一张离屏位图**，生命周期完全归我们：淘汰时 `close()` 直接把
 * 那块显存/共享内存交回去，`delete()` 是不够的（V2 方案第十九条）。
 *
 * 而 Canvas 在这一版里只剩一个身份：**当前在屏上的那一格怎么把位图显示出来**。
 * 于是重新滚回来时是 `drawImage(命中的 bitmap)`，一次解码都不发 —— 基线实测
 * 「回滚 20 行」比首刷还贵（181 次挂载、94 次请求、20.7MB 重复读盘），
 * 塌掉的就是这一段。
 *
 * 上限为什么按**字节**而不是按张数：本项目一格多大不固定（`min` 188/220，
 * `auto-fill` 还会把它拉到更宽），一张 3:4 的位图从 28 万到 65 万像素都可能，
 * 只数张数会在 4K 全屏下把内存翻两三倍。所以两条闸门一起管：字节先到算字节，
 * 张数封顶防"一屏小格子"把缓存换成一堆碎片。
 */

/** 缓存总量上限（字节）。按 RGBA 估：一张 300×400 ≈ 480KB，40MB 大约八十张。 */
const MAX_BYTES = 40 * 1024 * 1024;
/** 张数封顶：字节没到但张数太多说明都是小图，也照样收。 */
const MAX_ITEMS = 200;
/** 位图长边封顶（CSS px × dpr 之后的物理像素）。超过它只是在给肉眼看不见的分辨率付解码成本。 */
const MAX_EDGE = 480;
/**
 * 离场留下几张。按 LRU 末尾（最近用过的那批）留，成本封顶：
 * 25 × 480×480 RGBA ≈ 23MB，正好盖住首屏那一屏半。
 * 为什么不全清：清光了二次进入这一页要整墙重解码，首屏会空着等一批解码器；
 * 为什么要清：模块级 Map 跨页存活，改前离场快照里 103 张位图一张没还。
 */
export const KEEP_ON_LEAVE = 25;

/** key → ImageBitmap。Map 的插入顺序就是 LRU 顺序：读一次要先删再塞回去。 */
const bitmaps = new Map();
let bytes = 0;

/**
 * 缓存键 —— 必须用 `row.id`，不能用格子 key。
 *
 * 媒体库那面墙是**循环**的（P12：看完一轮接着从头来），同一件作品在第二轮会拿到
 * `id#1` 这样的格子 key。缓存要是跟着轮次走，第二轮就会把整库重新解码一遍 ——
 * 那不是缓存，是"记得我看过你"。尺寸要进键：换档/缩放之后旧尺寸已经没用了。
 */
export function thumbKey(row, w, h) {
  return `${row.id}:${w}x${h}`;
}

/** 这一格该生成多大的位图（物理像素）。dpr 封顶 2：再高这尺寸的格子看不出来。 */
export function thumbSize(cssW, cssH) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const scale = Math.min(1, MAX_EDGE / (Math.max(cssW, cssH) * dpr || 1));
  return {
    w: Math.max(1, Math.round(cssW * dpr * scale)),
    h: Math.max(1, Math.round(cssH * dpr * scale)),
  };
}

function closeOne(key) {
  const bitmap = bitmaps.get(key);
  if (!bitmap) return;
  bitmaps.delete(key);
  bytes -= bitmap.width * bitmap.height * 4;
  try {
    bitmap.close();
  } catch (error) {
    // 已经 close 过（同一张图在两个格子里被淘汰）不算事
  }
}

function evict() {
  while (bytes > MAX_BYTES || bitmaps.size > MAX_ITEMS) {
    const oldest = bitmaps.keys().next().value;
    if (oldest === undefined) break;
    closeOne(oldest);
  }
}

/** 取命中的一张；命中就把它挪到 LRU 末尾。 */
export function getBitmap(key) {
  const bitmap = bitmaps.get(key);
  if (!bitmap) return null;
  bitmaps.delete(key);
  bitmaps.set(key, bitmap);
  return bitmap;
}

/**
 * 存一张。注意调用方**只在真的还需要它的时候**才存 ——
 * 任务被取消时那张 bitmap 要直接 close，别先塞进缓存再等淘汰。
 */
export function putBitmap(key, bitmap) {
  if (!bitmap) return;
  if (bitmaps.has(key)) closeOne(key);
  bitmaps.set(key, bitmap);
  bytes += bitmap.width * bitmap.height * 4;
  evict();
}

/**
 * 离场收口：从 LRU 最旧的一端往后关掉，只留最近用过的 `keep` 张。
 *
 * 必须走 `closeOne`（也就是 `bitmap.close()`），不能 `bitmaps.clear()`：位图数据
 * 在 JS 堆之外，放下引用只是等 GC 哪天来还 —— 这一页离场工作集里那几百 MB
 * 就是这么攒下的（见本文件开头）。淘汰路径已经在管字节了，这一条管的是
 * "整页不再需要它"：没人再来 `getBitmap`，LRU 自己永远等不到淘汰。
 */
export function purge(keep = 0) {
  const keys = [...bitmaps.keys()];
  const drop = Math.max(0, keys.length - Math.max(0, keep));
  for (let i = 0; i < drop; i += 1) closeOne(keys[i]);
}
