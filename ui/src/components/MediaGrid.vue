<script setup>
/**
 * 封面网格 —— 记录页的「封面」视图与媒体库共用这一份。
 *
 * 抽出来的理由和弹层那套版式一样：抄第二份必然漂。这里要漂的东西还特别多 ——
 * 懒加载的观察器、缺文件的三态（实线 / 虚线 / 占位图标）、角标文案、
 * GlareCard 的圆角、以及"没挂载时给什么占位符"。
 *
 * 其中一条是真会出事的：**什么时候挂 `<video>` / `<img>`、什么时候把它卸掉**。
 * 一格就是一个 mp4 封面，几十个 `<video preload="metadata">` 同时起来 = 几十次
 * Range 请求一起砸向本机内核（每张封面都要读文件头、解一帧），滚动当场卡住手。
 * 所以只挂滚到附近的，其余留一枚占位符 —— 类型和"不在"照样写在上面。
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
 * 点击分流留在这里（与主页当年的横带同一条口径）：能预览就交给宿主弹窗，
 * 文件已不在时既不弹空预览也不去开外部程序，只有"类型不认识但文件在"
 * 才退回资源管理器。宿主只管把 `open` 事件接到自己的预览弹窗上。
 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import AnimatedTooltip from "./inspira/AnimatedTooltip.vue";
import GlareCard from "./inspira/GlareCard.vue";
import { canPreview, mediaLabel, previewTag } from "../utils/media";
import { fmt, mediaSrc, openPath } from "../api";

/** 屏外最多**再**预挂几格（离可见区最近的那些）。
 *  这个数是**性能预算**，不是视觉参数：它不随窗口变大而变大，所以 4K 全屏下
 *  屏外也不会成排地起来几十个 `<video>`（见文件头第 ② 条）。 */
const LIVE_EXTRA = 12;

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

watch(() => props.rows, () => nextTick(syncTiles));
onMounted(() => nextTick(syncTiles));
onBeforeUnmount(() => {
  visWatch?.disconnect();
  visWatch = null;
  observed = new Set();
  visIds = new Set();
});

function tileReady(row) {
  return liveIds.value.has(keyOf(row)) && canPreview(row);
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
        :data-test="testId"
        tabindex="0"
        @click="onOpen(row)"
        @keydown.enter.prevent="onOpen(row)"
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
  gap: var(--sp-md);
  align-content: start;
}
.tile-shell {
  border-radius: var(--r-md);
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
/* 紧凑档的封面用竖幅：抖音的作品大多 9:16，16:10 会把上下裁掉一多半，
   一屏看下来每张都只剩"腰"。3:4 是竖幅与横窗之间的折中，也不至于把
   图集那张横图裁得只剩中间一条。 */
.is-dense .tile-stage {
  aspect-ratio: 3 / 4;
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
/* 文件不在：虚线边 + 角标那句"不在"，跟别处同一套说法（不是一片黄） */
.is-missing {
  border-style: dashed;
}
.is-missing .tile-tag {
  color: var(--text-3);
}
</style>
