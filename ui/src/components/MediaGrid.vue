<script setup>
/**
 * 封面网格 —— 记录页的「封面」视图与媒体库共用这一份。
 *
 * 抽出来的理由和弹层那套版式一样：抄第二份必然漂。这里要漂的东西还特别多 ——
 * 懒加载的观察器、缺文件的三态（实线 / 虚线 / 占位图标）、角标文案、
 * GlareCard 的圆角、以及"没挂载时给什么占位符"。
 *
 * 其中一条是真会出事的：**什么时候挂 `<video>` / `<img>`、什么时候把它卸掉**。
 * 一页最多 100 格，每格都可能是一个 mp4，100 个 `<video preload="metadata">`
 * 同时起来 = 100 次 Range 请求一起砸向本机内核（每张封面的首帧都要读文件头），
 * 界面会在这一屏上卡住手。所以只挂滚到附近的，其余留一枚占位符 ——
 * 类型和"不在"照样写在上面，不至于读成空白。
 *
 * P12 之前这里是"**见过就不再卸**"（一个只增不减的 `seenIds`）。那在分页时代
 * 看不出问题（一页就那么多），接上无限滚动之后就成了内存敞口：一路滚下去，
 * 几百个 `<video>` 全活着，每个都攥着一份解码后的首帧（用户原话「出屏幕的要
 * 释放掉，防止内存溢出」）。现在改成**进出都跟**：进来看见区（提前 240px）就挂，
 * 掉出更远那条线（720px）才卸。两条线之间那 480px 是**滞回**，
 * 没有它的话，在边界上滚一两个像素就会把刚画的封面卸掉、再装回来。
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

/** 进这个范围就挂媒体。 */
const ENTER_MARGIN = "240px";
/** 掉出这个范围才卸 —— 与上一条之间那段就是滞回，别把两个数写成一个。 */
const KEEP_MARGIN = "720px";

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
let enterWatch = null;
let exitWatch = null;
/** 已经交给观察器的格子（按 key）。 */
let observed = new Set();

function keyOf(row) {
  const raw = props.rowKey ? props.rowKey(row) : row.id;
  // 兜底回记录 id：宿主给的 key 拿不到时（还没量出行距那一瞬间）不许全撞成
  // 同一个 "undefined"，那会让整面墙的 DOM 复用错位。
  return String(raw === undefined || raw === null ? row.id : raw);
}

function tileObservers() {
  const root = rootEl.value;
  if (!root) return false;
  if (!enterWatch) {
    enterWatch = new IntersectionObserver(
      (entries) => {
        let next = null;
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          next = next || new Set(liveIds.value);
          next.add(entry.target.dataset.tile);
        }
        if (next) liveIds.value = next;
      },
      { root, rootMargin: ENTER_MARGIN }
    );
  }
  if (!exitWatch) {
    exitWatch = new IntersectionObserver(
      (entries) => {
        let next = null;
        for (const entry of entries) {
          if (entry.isIntersecting) continue;
          next = next || new Set(liveIds.value);
          next.delete(entry.target.dataset.tile);
        }
        // Set 换整份新对象再赋值：往响应式 Set 里 add / delete 不会惊动模板
        if (next) liveIds.value = next;
      },
      { root, rootMargin: KEEP_MARGIN }
    );
  }
  return true;
}

/** 把观察器对齐到当前墙上的格子：多退少补。 */
function syncTiles() {
  const root = rootEl.value;
  if (!root || !tileObservers()) return;
  const tiles = [...root.querySelectorAll("[data-tile]")];
  const present = new Set(tiles.map((el) => el.dataset.tile));
  for (const id of [...observed]) {
    if (present.has(id)) continue;
    observed.delete(id);
    // 格子已经不在墙上了（换了筛选、或虚拟窗口把它推了出去）：它那份媒体
    // 随元素一起没了，这里把记录也摘掉，别留一个"其实还活着"的假条目。
    if (liveIds.value.has(id)) {
      const next = new Set(liveIds.value);
      next.delete(id);
      liveIds.value = next;
    }
  }
  for (const el of tiles) {
    const id = el.dataset.tile;
    if (observed.has(id)) continue;
    observed.add(id);
    enterWatch.observe(el);
    exitWatch.observe(el);
  }
}

watch(() => props.rows, () => nextTick(syncTiles));
onMounted(() => nextTick(syncTiles));
onBeforeUnmount(() => {
  enterWatch?.disconnect();
  exitWatch?.disconnect();
  enterWatch = null;
  exitWatch = null;
  observed = new Set();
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
