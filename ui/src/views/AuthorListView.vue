<script setup>
/**
 * 主页清单 —— 主播档案的表格视图。
 *
 * 这张表就是「主页档案」：两者字段完全重合（昵称、链接、作品数、已下载数都在
 * author 表上），所以合并成一页，不再有第二个"看起来也是主页列表"的页面。
 *
 * 三处刻意的取舍：
 *  - **链接列窄、操作列宽**：链接靠 tooltip 补全，操作要放四个按钮；
 *  - **不放次级信息**：行高统一，作品数、采集数、已下载数各自一列，不再拆小字；
 *  - **失败原因不占列**：有问题的行在编号前点一个小红点，悬停看原因。
 *
 * 几个入口都是「起任务」，不是「改数据」：内核的任务槽是串行的（同一个 Playwright
 * 页面不能并发），所以「采集全部」走 mode=authors 让内核自己跑完整批，界面绝不用
 * 连发 N 次请求。
 * 「加入主播」（mode=author）、「检测更新」（mode=refresh）与行内「采集这一位」
 * （mode=home）内核都允许**排队**：忙的时候不拒绝，排进待跑队列等当前任务收尾
 * （见 app/api_context.TaskRunner）。它们一样要开一次页面才能干活，所以是排队
 * 而不是并发。「采集全部」仍是忙则禁用：整批任务不参与排队。
 */
import { computed, h, onBeforeUnmount, onMounted, ref } from "vue";
import {
  NButton,
  NDataTable,
  NInput,
  NPagination,
  NSelect,
  NTooltip,
} from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import AuthorAddDialog from "../components/AuthorAddDialog.vue";
import AuthorEditDialog from "../components/AuthorEditDialog.vue";
import GlowBorder from "../components/inspira/GlowBorder.vue";
import NumberTicker from "../components/inspira/NumberTicker.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import {
  AUTHOR_SORTS,
  AUTHOR_STATUS,
  confirmAction,
  copyText,
  data,
  notify,
  openInBrowser,
  openPath,
  refreshAuthors,
  removeAuthor,
  startTask,
  task,
} from "../api";
import { avatarChar, isEmojiChar } from "../utils/format";

const editing = ref(null);
const showEdit = ref(false);
const showAdd = ref(false);
const keyword = ref(data.authors.keyword);
let searchTimer = null;

const page = computed({
  get: () => data.authors.page,
  set: (value) => { refreshAuthors({ page: value }); },
});

function setStatus(value) {
  if (data.authors.status === value) return;
  refreshAuthors({ status: value, page: 1 });
}

function onSearch() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => refreshAuthors({ q: keyword.value, page: 1 }), 320);
}

function onSort(value) {
  refreshAuthors({ sort: value, page: 1 });
}

/* 「采集全部」看的是整张清单，所以用未筛选的 counts.all，不是当前页的 total。
   整批任务不参与排队，任务运行中就禁用，避免点了被内核拒绝只剩一条通知。 */
const collectAllDisabled = computed(() => task.running || !(data.authors.counts.all ?? 0));

async function copy(url) {
  const ok = await copyText(url);
  notify(ok, ok ? "已复制链接" : "复制失败", ok ? "" : "系统拒绝了剪贴板访问");
}

function openEdit(row) {
  editing.value = row;
  showEdit.value = true;
}

async function askDelete(row) {
  const ok = await confirmAction(
    `把「${row.nickname}」从主页清单里移除？`,
    "只删除这条记录，磁盘上已经下载的文件不会被删掉。",
    "移除",
    true
  );
  if (!ok) return;
  const result = await removeAuthor(row.id);
  if (result.ok === false) return;
  notify(true, "已从清单移除", "磁盘文件保持原样");
  await refreshAuthors();
}

/**
 * 单个主播的采集：走界面同一套 startTask("home")，与在主页粘贴链接完全等价。
 * 没链接的老档案（当初只拿到昵称、地址没落库）就地说明，不给内核送空链接。
 */
async function collect(row) {
  const url = row.homepage_url || "";
  if (!url) {
    notify(false, "这条档案没有主页链接", "去主页重新采集一次这位主播即可补上");
    return;
  }
  await startTask("home", url, `采集 ${row.nickname || `#${row.id}`}`);
}

/**
 * 采集全部：一次请求，内核自己按顺序跑完整批。
 * 范围刻意是「所有主播」而不是「当前筛选/这一页」——"采集全部"说的就是整张清单，
 * 已下完的作品会靠跳过已存在自动变成增量刷新。
 */
async function collectAll() {
  const total = data.authors.counts.all ?? 0;
  if (!total || task.running) return;
  const ok = await confirmAction(
    `采集清单里全部 ${total} 位主播的主页作品？`,
    "按顺序一位一位来，中途可以随时停止。已经下过的作品会自动跳过。",
    "开始采集",
    false
  );
  if (!ok) return;
  await startTask("authors");
}

/**
 * 检测更新：让内核逐个打开清单里主播的主页，只读作品数，不采集、不下载。
 *
 * 为什么需要它：清单里的「作品数」是上一次采集/建档时记下的 `aweme_count`，
 * 之后涨没涨界面无从得知 —— 这一趟就是把每个数刷新到当下。
 * 结论（谁有新作品、共多少条待下载）由内核发一条通知回来说，见
 * `core/services/download_service/authors.py::_report_check`。
 */
async function checkUpdates() {
  if (!data.authors.total) {
    notify(false, "清单是空的", "先加入一位主播再来检查");
    return;
  }
  await startTask("refresh");
}

/** 行内图标按钮 + tooltip。danger 时文字和 hover 背景都走错误色，强化"删除"感知。 */
function iconAction(name, label, onClick, danger = false, test = "", disabled = false) {
  return h(
    NTooltip,
    { trigger: "hover", delay: 350 },
    {
      trigger: () =>
        h(
          NButton,
          {
            quaternary: true,
            circle: true,
            size: "small",
            disabled,
            onClick,
            "data-test": test,
            "data-action": name,
            class: ["row-act", danger ? "row-act-danger" : ""],
          },
          { icon: () => h(AppIcon, { name, size: 16 }) }
        ),
      default: () => label,
    }
  );
}

/** 头像占位：取昵称第一个非空白字符（emoji 原样保留），纯色圆点底。 */
function renderAvatar(row) {
  const ch = avatarChar(row.nickname, "?");
  const isEmoji = isEmojiChar(ch);
  return h(
    "div",
    {
      class: "avatar",
      "data-test": "row-avatar",
      style: isEmoji ? undefined : { background: "var(--brand-soft)", color: "var(--brand-text)" },
    },
    ch
  );
}

function renderIndex(row) {
  const children = [];
  if (row.last_error) {
    children.push(
      h(
        NTooltip,
        { trigger: "hover", delay: 200 },
        {
          trigger: () => h("span", { class: "err-dot", "data-test": "err-dot" }),
          default: () => row.last_error,
        }
      )
    );
  }
  children.push(
    h("span", { class: "mono t-aux t-mute", "data-test": "row-id" }, String(row.id))
  );
  return h("div", { class: "flex items-center gap-2" }, children);
}

/** 链接列：去掉 https://www. 前缀，一眼看出是抖音链接。 */
function shortLink(url) {
  return url.replace(/^https?:\/\/(www\.)?/, "");
}

function renderLink(row) {
  const url = row.homepage_url || "";
  if (!url) return h("span", { class: "t-aux t-dim" }, "—");
  return h(
    NTooltip,
    { trigger: "hover", placement: "top-start", delay: 400, style: { maxWidth: "420px" } },
    {
      trigger: () =>
        h(
          "span",
          {
            class: "link-cell clip",
            "data-test": "link-cell",
            onClick: () => openInBrowser(url),
            onContextmenu: (event) => {
              event.preventDefault();
              copy(url);
            },
          },
          shortLink(url)
        ),
      default: () =>
        h("div", { class: "tip" }, [
          h("div", { class: "tip-url" }, url),
          h("div", { class: "tip-hint" }, "左键打开主页 · 右键复制链接"),
        ]),
    }
  );
}

/** 纯数字列：0 或缺值统一画成灰色的「—」，别让人以为下过东西。 */
function renderCount(value) {
  const n = Number(value || 0);
  return h(
    "span",
    { class: "mono", style: n ? undefined : { color: "var(--text-3)" } },
    n ? String(n) : "—"
  );
}

function renderWorks(row) {
  return renderCount(row.total_works);
}

/** 采集数：最近一次翻接口数到的作品条数（视频、图文各算一条，不按文件数）。
 *  它和左边的「作品数」是两个口径：作品数取自抖音主页 SSR 的 aweme_count，那个计数
 *  会把审核中、仅自己可见、刚删还没回收的作品也算进来。2026-10-03 用户报 Ke08
 *  「266 条只采到 265」，而两趟都翻到 has_more=0、每批条数一模一样——差值摆在这列
 *  就一眼看得出是上游计数对不上，不是漏采。这列跟着「最近一次」覆盖写，所以开了
 *  快速下载或中途停定时只数到已滚过的部分，可能比右边的已下载小。 */
function renderCollected(row) {
  return renderCount(Number(row.video_count || 0) + Number(row.image_count || 0));
}

/** 已下载数：进度条 + 数字。满=青、部分=黄，一眼看出是否下完。 */
function renderDownloaded(row) {
  const done = Number(row.downloaded_count || 0);
  const total = Number(row.total_works || 0);
  const pct = total > 0 ? Math.min(done / total, 1) : done > 0 ? 1 : 0;
  const full = total > 0 && done >= total;
  const barColor = full ? "var(--alt)" : "var(--warning)";
  const textColor = full ? "var(--alt)" : "var(--text-1)";
  return h(
    "div",
    { class: "downloaded-cell", "data-test": "downloaded-cell" },
    [
      h("div", { class: "prog" }, [
        h("div", { class: "prog-bar", style: { width: `${pct * 100}%`, background: barColor } }),
      ]),
      h("span", { class: "mono prog-num", style: { color: textColor } }, String(done)),
    ]
  );
}

const columns = [
  { title: "", key: "avatar", width: 52, render: renderAvatar },
  { title: "编号", key: "id", width: 56, render: renderIndex },
  { title: "昵称", key: "nickname", minWidth: 180, ellipsis: { tooltip: true } },
  { title: "链接", key: "homepage_url", width: 176, render: renderLink },
  { title: "作品数", key: "total_works", width: 80, align: "right", render: renderWorks },
  { title: "采集数", key: "collected", width: 80, align: "right", render: renderCollected },
  {
    title: "已下载", key: "downloaded_count", width: 132, align: "right",
    render: renderDownloaded,
  },
  {
    title: "操作", key: "actions", width: 176, align: "right",
    render: (row) =>
      h("div", { class: "flex items-center justify-end gap-1" }, [
        iconAction(
          "download",
          task.running ? "已有任务在跑，点击排入采集队列" : "采集这位主播的主页作品",
          () => collect(row), false, "row-collect"
        ),
        iconAction("openFolder", "打开存储位置", () => openPath(row.dir), false, "row-dir"),
        iconAction("edit", "修改", () => openEdit(row), false, "row-edit"),
        iconAction("delete", "删除（只删记录）", () => askDelete(row), true, "row-delete"),
      ]),
  },
];

onMounted(() => {
  refreshAuthors();
});

// 搜索防抖的定时器要跟着组件一起走：输完字 320ms 内切走页面，
// 那个定时器仍会发一次请求（请求本身无害，但没必要在卸载后再动 store）。
onBeforeUnmount(() => clearTimeout(searchTimer));

/* scroll-x 必须 ≥ 列宽合计，否则 naive 按 scroll-x 把表格压扁、昵称列被迫换行
   （同 RecordsView 里那个 minTableWidth 的道理）。多给的 60 是加这列之前就有的富余。
   合计也别顶破默认可视区 1060，一超窗口就开始横向滚动。 */
const tableScrollX = columns.reduce(
  (sum, col) => sum + (col.width || col.minWidth || 0), 0
) + 60;
</script>

<template>
  <div class="page" data-page="authors">
    <div class="head">
      <div class="flex items-baseline gap-3">
        <h1 class="t-h2"><TextShimmer>主页清单</TextShimmer></h1>
        <span class="t-aux t-dim">共 <NumberTicker :value="data.authors.total" /> 个主播</span>
      </div>

      <div class="flex items-center gap-2">
        <n-button
          size="small" data-test="authors-add" @click="showAdd = true"
        >
          <template #icon><AppIcon name="list" :size="14" /></template>
          加入主播
        </n-button>
        <n-button
          size="small" data-test="authors-refresh" @click="checkUpdates"
        >
          <template #icon><AppIcon name="refresh" :size="14" /></template>
          检测更新
        </n-button>
        <n-button
          size="small" type="primary" ghost :disabled="collectAllDisabled"
          data-test="authors-collect-all" @click="collectAll"
        >
          <template #icon><AppIcon name="download" :size="14" /></template>
          采集全部
        </n-button>
        <n-input
          v-model:value="keyword" size="small" clearable placeholder="搜索昵称或链接"
          style="width: 220px" data-test="authors-search" @input="onSearch"
        >
          <template #prefix><AppIcon name="search" :size="14" /></template>
        </n-input>
        <n-select
          :value="data.authors.sort" size="small" style="width: 132px"
          :options="AUTHOR_SORTS" @update:value="onSort"
        />
        <n-tooltip trigger="hover">
          <template #trigger>
            <n-button quaternary size="small" circle @click="refreshAuthors()">
              <template #icon><AppIcon name="refresh" :size="15" /></template>
            </n-button>
          </template>
          刷新
        </n-tooltip>
      </div>
    </div>

    <div class="filters">
      <button
        v-for="item in AUTHOR_STATUS" :key="item.value"
        class="filter" :class="{
          active: data.authors.status === item.value,
          empty: (data.authors.counts[item.value] ?? 0) === 0,
        }"
        :data-filter="item.value"
        @click="setStatus(item.value)"
      >
        {{ item.label }}
        <span class="filter-count">{{ data.authors.counts[item.value] ?? 0 }}</span>
      </button>
    </div>

    <div class="table-card">
      <GlowBorder :duration="16" :width="1" :opacity="0.2" />
      <n-data-table
        class="table"
        :columns="columns"
        :data="data.authors.rows"
        :bordered="false"
        :single-line="false"
        :row-key="(row) => row.id"
        :scroll-x="tableScrollX"
        :row-props="() => ({ class: 'author-row' })"
        size="small"
        flex-height
        data-test="authors-table"
      >
        <template #empty>
          <div class="empty-state" data-test="authors-empty">
            <div class="empty-icon"><AppIcon name="folder" :size="32" /></div>
            <div class="empty-title">还没有主页档案</div>
            <div class="empty-desc">去主页粘贴主播链接，采集或「只加入清单」后会出现在这里</div>
          </div>
        </template>
      </n-data-table>
    </div>

    <div class="foot">
      <span class="t-aux t-dim">共 {{ data.authors.total }} 条</span>
      <n-pagination
        v-model:page="page"
        :page-count="data.authors.pages"
        :page-slot="7"
        size="small"
        data-test="authors-pagination"
      />
    </div>

    <AuthorEditDialog v-model:show="showEdit" :record="editing" />
    <AuthorAddDialog v-model:show="showAdd" />
  </div>
</template>

<style scoped>
/*
  .page 的父级是 AppShell 里的**块级滚动容器**（main > div.h-full.overflow-auto），
  不是 flex 容器 —— 所以这里的 flex: 1 是无效的，高度只能靠 height: 100% 取到。
  有了确定高度，下面的表格卡片 flex:1 才撑得开，滚动才只发生在卡片内。
  （同理于设置页，见 docs/界面.md §4 与笔记 N22；踩这个坑的表现是卡片只剩表头、行全没了。）
*/
.page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  flex: 1;
  height: 100%;
  min-height: 0;
  padding: var(--sp-lg) var(--sp-xl) var(--sp-xl);
  /* 常规窗口下内容放得下，不会走到整页滚动；窗口极矮时留这条兜底，
     免得表尾和分页被裁掉 */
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
.filters {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
}
.filter {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: all var(--mo-fast) var(--ease);
}
.filter:hover {
  color: var(--text-1);
  border-color: var(--line-strong);
}
.filter.active {
  color: var(--brand-text);
  background: var(--brand-soft);
  border-color: var(--brand);
}
.filter-count {
  color: var(--text-3);
  font-variant-numeric: tabular-nums;
}
.filter.active .filter-count {
  color: var(--brand-text);
}
/* 计数为 0 的筛选标签弱化：灰字、无描边，减少视觉噪音 */
.filter.empty {
  color: var(--text-3);
  border-color: transparent;
  opacity: 0.6;
}
.filter.empty:hover {
  color: var(--text-2);
  border-color: var(--line);
  opacity: 1;
}
.filter.empty .filter-count {
  color: var(--text-3);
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
.table {
  flex: 1;
  min-height: 0;
}
.foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: var(--sp-xs);
  flex: none;
  gap: var(--sp-sm);
}

/* 窄窗：头部工具栏改成上下堆叠，避免搜索框和按钮溢出 */
@media (max-width: 720px) {
  .page {
    padding: var(--sp-md) var(--sp-md) var(--sp-lg);
  }
  .head {
    flex-direction: column;
    align-items: flex-start;
  }
  .head > :last-child {
    flex-wrap: wrap;
  }
}
</style>

<style>
/* —— 头像占位 —— */
.avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--fill-soft);
  display: grid;
  place-items: center;
  font-size: var(--fs-aux);
  font-weight: 600;
  line-height: 1;
  color: var(--text-2);
  flex: none;
  user-select: none;
}

/* —— 已下载进度条 —— */
.downloaded-cell {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
.prog {
  width: 56px;
  height: 4px;
  border-radius: 2px;
  background: var(--fill-soft);
  overflow: hidden;
  flex: none;
}
.prog-bar {
  height: 100%;
  border-radius: 2px;
  transition: width var(--mo-normal) var(--ease);
}
.prog-num {
  font-size: var(--fs-aux);
  min-width: 22px;
  text-align: right;
}

/* —— 操作图标：加大 hover 可点击区，hover 出背景 —— */
.row-act {
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.row-act:hover {
  background: var(--bg-hover) !important;
}
.row-act-danger:hover {
  background: var(--error-soft) !important;
  color: var(--err) !important;
}

/* —— 行 hover 高亮 —— */
.author-row:hover td {
  background: var(--bg-hover) !important;
}
/* 偶数行斑马纹（极淡，不抢视线） */
.author-row:nth-child(even) td {
  background: var(--bg-hover);
}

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

/* 表格单元格里的链接：悬停才亮成辅助青，不整列刷色 —— 辅助青的面积要有上限 */
.link-cell {
  display: block;
  color: var(--text-2);
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: color var(--mo-fast) var(--ease);
}
.link-cell:hover {
  color: var(--alt);
}
.err-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--err);
  flex: none;
}
.tip-url {
  word-break: break-all;
  font-family: var(--font-mono);
  font-size: var(--fs-note);
  line-height: 1.5;
}
.tip-hint {
  margin-top: 4px;
  color: var(--text-3);
  font-size: var(--fs-note);
}
</style>
