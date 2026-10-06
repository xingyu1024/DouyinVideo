<script setup>
/**
 * 媒体库 —— 库里所有媒体文件的一面墙。
 *
 * 它从主页那面「刚刚下好」的封面带上独立出来（2026-10-07）。那面横带只显示
 * 最近 20 条，而"翻翻我都下过什么"是个真实的浏览动作：它要分页、要能按类型
 * 收窄、要在全屏下真的铺开 —— 一条横带撑不起这三件事。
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
import { computed, onMounted, ref } from "vue";
import { NButton, NSelect } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import MediaGrid from "../components/MediaGrid.vue";
import MediaPreview from "../components/MediaPreview.vue";
import Pager from "../components/Pager.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import Sparkles from "../components/inspira/Sparkles.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import { RECORD_SORTS, MEDIA_KINDS, data, openPath, refreshMedia, refreshRecordFilters } from "../api";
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

function onKind(value) {
  if (value === data.media.media_type) return;
  refreshMedia({ media_type: value, page: 1 });
}

function onSort(value) {
  refreshMedia({ sort: value, page: 1 });
}

function onPage(page) {
  refreshMedia({ page });
}

/* —— 预览：与记录页共用同一个组件 —— */
const previewShow = ref(false);
const previewRow = ref(null);

function openPreview(row) {
  previewRow.value = row;
  previewShow.value = true;
}

onMounted(async () => {
  // 页头的类型总览与「按主播筛选」同一次请求（/api/records/filters）
  try {
    await Promise.all([refreshMedia({ page: 1 }), refreshRecordFilters()]);
  } finally {
    // 取数失败也要放行：卡在"正在读取"比空态更难看，而错误由 store 那边统一提示
    ready.value = true;
  }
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
          :value="sort" size="small" class="head-sort"
          :options="RECORD_SORTS" data-test="media-sort"
          @update:value="onSort"
        />
      </div>
    </div>

    <div class="grid-card" data-test="media-grid">
      <MediaGrid
        v-if="rows.length"
        :rows="rows"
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
    </div>

    <div class="foot">
      <span class="t-aux t-dim" data-test="media-hint">
        <template v-if="!ready">正在读取…</template>
        <template v-else-if="total">共 {{ total }} 个 · 每页 60</template>
        <template v-else>还没有文件</template>
      </span>
      <Pager
        v-if="data.media.pages > 1"
        :page="data.media.page" :pages="data.media.pages"
        :count="total" @change="onPage"
      />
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
