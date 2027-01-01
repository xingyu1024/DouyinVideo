<script setup>
/**
 * 主页清单 —— 主播档案的表格视图（P3：播控台的密表）。
 *
 * 这张表就是「主页档案」：两者字段完全重合（昵称、链接、作品数、已下载数都在
 * author 表上），所以合并成一页，不再有第二个"看起来也是主页列表"的页面。
 *
 * 三处刻意的取舍：
 *  - **链接列窄、操作列宽**：链接靠 tooltip 补全，操作要放六个按钮；
 *  - **不放次级信息**：行高统一，作品数、采集数、已下载数各自一列，不再拆小字；
 *  - **状态不占列**：每行左侧一道 2px 状态脊（停用优先：灰=已停用，
 *    其余红=上次采集报错、绿=已下满），失败原因仍挂在编号前那颗小红点上，悬停看全文。
 *
 * 两个"脊"各管一件事，别混：左侧那道表**这一位现在怎么样**（异常/停用/完成），
 * 已下载那一格右侧那道横向进度条表**还差多少**（未满青色、满格绿色；一格没下
 * 就不画）。青色在这套皮里只表「正在运行」与"还差多少"的未完成水位，满格后
 * 回到功能绿。
 *
 * 行高不写死：naive 的小号表用 `density` 的 gap 当上下内距（紧凑 8+8、舒适 12+12），
 * 密度档一换整张表跟着变，这里不再声明高度。行里最高的一格不是字（行高 20）而是
 * 行尾那六枚 tiny 圆钮 —— 主题把 `heightTiny` 定在 26px，所以紧凑档的真实行高是
 * 26+8+8+1 ≈ 43，纯文字行的 36 只是没有按钮的表才能拿到。头像章因此收到 22px：
 * 它再撑高也撑不过那颗钮，不如比它小一档、不跟操作列抢注意力。
 * （上一版这里用 small 圆钮 = 28px 且头像 26px，行高 45，紧凑与舒适两档几乎没差别。）
 *
 * 几个入口都是「起任务」，不是「改数据」：内核的任务槽是串行的（同一个 Playwright
 * 页面不能并发），所以「采集全部」走 mode=authors 让内核自己跑完整批，界面绝不用
 * 连发 N 次请求。
 * 「加入主播」（mode=author）、「检测更新」（mode=refresh）与行内「采集这一位」
 * （mode=home）内核都允许**排队**：忙的时候不拒绝，排进待跑队列等当前任务收尾
 * （见 app/api_context.TaskRunner）。它们一样要开一次页面才能干活，所以是排队
 * 而不是并发。「采集全部」仍是忙则禁用：整批任务不参与排队。
 * 忙时这四个入口的「会排队」由页内那条 `QueueHint` 统一预告（与主页、加入弹窗同一份），
 * 行内按钮的 tooltip 只说这颗钮干什么；点完之后则由 `startTask()` 统一发通知。
 */
import { computed, defineAsyncComponent, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  NButton,
  NDataTable,
  NInput,
  NPagination,
  NSelect,
  NTooltip,
} from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import GlowingInput from "../components/inspira/GlowingInput.vue";
import QueueHint from "../components/QueueHint.vue";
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
import { avatarChar } from "../utils/format";

// 弹窗与详情抽屉都按需加载：打开「加入主播 / 修改 / 详情」时才拉对应 chunk。
const AuthorAddDialog = defineAsyncComponent(() => import("../components/AuthorAddDialog.vue"));
const AuthorDetailDrawer = defineAsyncComponent(() => import("../components/AuthorDetailDrawer.vue"));
const AuthorEditDialog = defineAsyncComponent(() => import("../components/AuthorEditDialog.vue"));

const editing = ref(null);
const showEdit = ref(false);
const showAdd = ref(false);
const showDetail = ref(false);
const detailId = ref(null);
/** 首次打开才挂载（之后常驻以保留关闭动画与状态）。 */
const editMounted = ref(false);
const addMounted = ref(false);
const detailMounted = ref(false);
watch(showEdit, (open) => { if (open) editMounted.value = true; });
watch(showAdd, (open) => { if (open) addMounted.value = true; });
watch(showDetail, (open) => { if (open) detailMounted.value = true; });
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

/** 回车立即搜（不用等 320ms 防抖）。 */
function searchNow() {
  clearTimeout(searchTimer);
  refreshAuthors({ q: keyword.value, page: 1 });
}

function onSort(value) {
  refreshAuthors({ sort: value, page: 1 });
}

/* 整张清单有多少位：只看 counts.all。响应里的 `total` 是**筛过之后**的条数
   （后端它跟着 WHERE 走），在「失败 0」那一档它就是 0 —— 拿 total 判"清单空不空"，
   筛一下就会对着 30 位主播说"清单是空的"。页头那个数、空态文案、检测更新的守卫
   问的都是"清单"，所以统一走这里。 */
const listSize = computed(() => data.authors.counts.all ?? data.authors.total);

/* 已停用的档案以后不进「检测更新 / 采集全部」：按钮与确认框只按启用数算，
   停用行仍留在清单里可查看、可修改或重新启用。 */
const disabledSize = computed(() => Number(data.authors.counts.disabled || 0));
const enabledSize = computed(() => Math.max(0, Number(listSize.value || 0) - disabledSize.value));

/* 「采集全部」看的是整张清单里的启用主播，所以用 counts.all 减 counts.disabled，
   不是当前页的 total。整批任务不参与排队，运行中或没有启用主播时禁用。 */
const collectAllDisabled = computed(() => task.running || !enabledSize.value);

/* 空态分三种，之前只有一句「还没有主页档案」：在「失败 0」那一档看到它，等于
   告诉用户清单是空的，而清单里有 30 位。所以先问清单本身空不空，再问是不是
   搜索词筛空的，最后才是这一档没东西。 */
const EMPTY_STATE = computed(() => {
  const { status, keyword: q } = data.authors;
  if (!listSize.value) {
    return {
      icon: "folder",
      title: "还没有主页档案",
      desc: "去主页粘贴主播链接，采集或「只加入清单」后会出现在这里",
    };
  }
  if (q) {
    return {
      icon: "search",
      title: `没有昵称或链接含「${q}」的主播`,
      desc: "清空搜索框，或换个关键词",
    };
  }
  const label = (AUTHOR_STATUS.find((s) => s.value === status) || {}).label || "全部";
  return {
    icon: "filter",
    title: `「${label}」这一档没有主播`,
    desc: `清单里共 ${listSize.value} 位，都不在这一档 · 点「全部」看完整清单`,
  };
});

async function copy(url) {
  const ok = await copyText(url);
  notify(ok, ok ? "已复制链接" : "复制失败", ok ? "" : "系统拒绝了剪贴板访问");
}

function openEdit(row) {
  editing.value = row;
  showEdit.value = true;
}

/**
 * 档案详情：行内一枚「详情」钮 → 右侧抽屉。
 *
 * 为什么不做成常驻列：用户明确「不要次级信息」—— 目录、时间、改名履历、备注
 * 是"盯着某一位时才问"的事实，清单行保持单行，要看才拉开抽屉（T8）。
 * 抽屉里自己拉 `/api/authors/{id}`，这里只负责把行递过去。
 */
function openDetail(row) {
  detailId.value = row.id;
  showDetail.value = true;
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
  const total = enabledSize.value;
  if (!total || task.running) return;
  const skipped = disabledSize.value
    ? `已停用的 ${disabledSize.value} 位会直接跳过；` : "";
  const ok = await confirmAction(
    `采集清单里启用的 ${total} 位主播的主页作品？`,
    skipped + "按顺序一位一位来，中途可以随时停止。已经下过的作品会自动跳过。",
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
  if (!listSize.value) {
    notify(false, "清单是空的", "先加入一位主播再来检查");
    return;
  }
  if (!enabledSize.value) {
    notify(false, "没有启用的主播", `已停用的 ${disabledSize.value} 位会直接跳过，先启用至少一位再检测`);
    return;
  }
  await startTask("refresh");
}

/**
 * 检查这一位：同一条 `mode=refresh`，只是把地址递给内核，内核就只开他一个人的主页。
 *
 * 整批要挨个开页面，清单几十位就是几十分钟；而"这一位到底涨没涨"是看着某一行时
 * 冒出来的问题，不该逼用户等那一趟。带地址的 refresh 与「采集这一位」共用同一条
 * 主播去重键，所以同一位不会被排两次检查。
 */
async function checkOne(row) {
  const url = row.homepage_url || row.canonical_url || "";
  if (!url) {
    notify(false, "这条档案没有主页链接", "去主页重新采集一次这位主播即可补上");
    return;
  }
  await startTask("refresh", url, `检查 ${row.nickname || `#${row.id}`} 的更新`);
}

/** 行左侧的状态脊。优先级：停用 > 报错 > 下满 > 无事（透明）。 */
function rowSpine(row) {
  if (!Number(row.enabled ?? 1)) return "var(--line-strong)";
  if (row.last_error) return "var(--err)";
  const done = Number(row.downloaded_count || 0);
  const total = Number(row.total_works || 0);
  if (total > 0 && done >= total) return "var(--ok)";
  return "transparent";
}

/**
 * 行属性。`--spine` 写在 tr 上、由 td 继承，样式表只需要一条
 * `td:first-child { box-shadow: inset 2px 0 0 var(--spine) }` ——
 * 比在每格里塞一个绝对定位的小条便宜，也不会跟着横向滚动跑出可视区。
 */
function rowProps(row) {
  return { class: "author-row", style: { "--spine": rowSpine(row) } };
}

/**
 * 行内图标按钮 + tooltip。尺寸跟作品记录页那张表一致（tiny + 14 字图标）：
 * 两张表在同一套皮里必须落在同一个行高档上 —— small 圆钮是 28px，会把这一行的
 * 内容撑到 28 + 上下内距，比纯文字行高一截，紧凑档就白设了。
 * danger 时文字和 hover 背景都走错误色，强化"删除"感知。
 */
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
            size: "tiny",
            disabled,
            onClick,
            "data-test": test,
            "data-action": name,
            "aria-label": label,
            class: ["row-act", danger ? "row-act-danger" : ""],
          },
          { icon: () => h(AppIcon, { name, size: 14 }) }
        ),
      default: () => label,
    }
  );
}

/**
 * 头像位。本地头像走 `user_avatar_download`（内核会落一条 media_type='avatar'
 * 的记录），但 `/api/records` 现在不支持按 media_type 过滤，为一列缩略图把整张
 * 记录表拉回来不划算，而且只拉到最近 200 条会出现"有人有图、有人只有字"的半截态
 * —— 那比全都没图更难看。所以这一格恒为昵称首字，等后端给出过滤口径再补。
 */
function renderAvatar(row) {
  const ch = avatarChar(row.nickname, "?");
  const tone = Math.abs(Number(row.id) || row.nickname?.length || 0) % 5;
  return h(
    "div",
    {
      class: ["avatar", `tone-${tone}`],
      "data-test": "row-avatar",
    },
    ch
  );
}

/**
 * 昵称格：头像章与昵称同一格（原型口径）。旧版头像单占一列、表头留一个空格子，
 * 白吃 46px 还把「编号」推到第二列；并进来之后七列对齐，链接与昵称都松了一档。
 * 溢出省略用原生 title 兜底，不另包 tooltip。
 */
function renderName(row) {
  const name = row.nickname || "—";
  return h("div", { class: "name-cell" }, [
    renderAvatar(row),
    h("span", { class: "name-text clip", title: name }, name),
  ]);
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
  children.push(h("span", { class: "num t-aux t-dim", "data-test": "row-id" }, String(row.id)));
  // gap-1 + 不换行：编号前那颗小红点会吃掉 6px，用 gap-2 时三位数就被挤成两行
  // （开发库编号都是一两位，只有桩出失败行才暴露 —— 见 tools/ui_probe.py 的
  // 「失败原因」那一步）。
  return h("div", { class: "flex items-center gap-1 whitespace-nowrap" }, children);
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
    { class: "num", style: n ? undefined : { color: "var(--text-3)" } },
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

/**
 * 已下载：数字 + 一道横向进度条（未满青、满格绿）。
 *
 * 进度条只在有作品数时出现：满格转绿（与行首绿脊同一口径），一格没下则停在
 * 轨道空位。`--pct` 是完成比例，数字与条同排不换行。
 */
function renderDownloaded(row) {
  const done = Number(row.downloaded_count || 0);
  const total = Number(row.total_works || 0);
  const pct = total > 0 ? Math.min(done / total, 1) : done > 0 ? 1 : 0;
  const full = total > 0 && done >= total;
  const children = [
    h(
      "span",
      {
        class: "num",
        style: done ? undefined : { color: "var(--text-3)" },
      },
      done ? String(done) : "—"
    ),
  ];
  if (total > 0) {
    children.push(
      h(
        "span",
        {
          class: ["dl-bar", full ? "is-full" : ""],
          "aria-hidden": "true",
          style: { "--pct": `${Math.round(pct * 100)}%` },
        },
        [h("i")]
      )
    );
  }
  return h("div", { class: "dl", "data-test": "downloaded-cell" }, children);
}

const columns = [
  { title: "编号", key: "id", width: 64, render: renderIndex },
  { title: "昵称", key: "nickname", minWidth: 210, render: renderName },
  { title: "链接", key: "homepage_url", width: 168, render: renderLink },
  { title: "作品数", key: "total_works", width: 72, align: "right", render: renderWorks },
  { title: "采集数", key: "collected", width: 72, align: "right", render: renderCollected },
  {
    title: "已下载", key: "downloaded_count", width: 112, align: "right",
    render: renderDownloaded,
  },
  {
    title: "操作", key: "actions", width: 186, align: "right",
    render: (row) =>
      h("div", { class: "flex items-center justify-end gap-1" }, [
        iconAction(
          "download",
          "采集这位主播的主页作品",
          () => collect(row), false, "row-collect"
        ),
        iconAction(
          "refresh",
          "只看这一位有没有新作品（读作品数，不下载）",
          () => checkOne(row), false, "row-check"
        ),
        iconAction("openFolder", "打开存储位置", () => openPath(row.dir), false, "row-dir"),
        // 详情是枚"看一眼"的只读钮，排在改数据的修改/删除之前：
        // 看目录、看履历常发生在改它之前， destructive 的删除仍收尾。
        iconAction("info", "详情", () => openDetail(row), false, "author-detail"),
        iconAction("edit", "修改", () => openEdit(row), false, "row-edit"),
        iconAction("delete", "删除（只删记录）", () => askDelete(row), true, "row-delete"),
      ]),
  },
];

/**
 * 表体的高度上限 —— 量出来的，不是 `100vh` 减一堆猜出来的常数。
 *
 * 为什么不能用常数：naive 的 `max-height` 只管**表体**，表头是它的兄弟节点、另算
 * （实测给 606 就得到 606 的滚动区 + 37 的表头），而这一页除表体之外的每一段都会变——
 * 页头在窄窗口里换成两行（实测 40 → 55），底注的说明跟着换行，密度档一换表头也涨。
 * 上一版写死 `calc(100vh - … - 194px)` 就是没算这些：表体比卡片能给的多出 28px，
 * 而卡片 `flex: 0 1 auto` 会**收缩**去就表格，于是溢出被 `overflow: hidden` 裁掉、
 * 整页滚动也归零 —— e2e 那三条"不出卡片/不出页面"全绿，其实是被裁出来的假绿。
 * （补判据的事记在 `tests/suites/ui_e2e/interface.py` 的 TABLE_CARD_FIT 与 docs/ui.md §4。）
 *
 * 卡片自 P10 起是**铺满**的（`flex: 1 1 auto`，与记录页同一档口径），所以高度直接
 * 读卡片自己的盒子 —— 它永远是当下的真值，而"页面高减上面那一串"的串算里任何一项
 * 变了（页头换行、密度档、底注折行）都要等一次 ResizeObserver 才追上。两者取小值，
 * 串算留着当上限。观察四段（页 / 页头 / 卡片 / 底注）里任何一段的尺寸变化，再加一道
 * >2px 的写入闸门兜底。
 *
 * 两个铺满特有的坑（都在记录页先踩过，见笔记 N43）：
 *  ① 量出来的值必须**对齐到整行**，否则表格体的下边界从某一行中间切过去，屏幕上留
 *     一条"半行"——按内容收的时候卡片高恒等于内容高，不会露；一改成铺满就会差几十像素；
 *  ② 行数变了但卡片盒子没变（翻页、搜索），ResizeObserver 不会响，得另挂一条
 *     `watch(rows)`。
 *
 * 兜到 160：窗口矮到放不下时不再压表体，交给 `.page` 自己的 `overflow: auto` 整页滚。
 */
const pageEl = ref(null);
const headEl = ref(null);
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
  // 页面在后台（路由切走）时盒子是 0，别拿它写值
  if (!pageRect.height || !cardRect.height) return;
  const pageStyle = getComputedStyle(page);
  const gap = parseFloat(pageStyle.rowGap) || 0;
  const footH = footEl.value ? footEl.value.getBoundingClientRect().height : 0;
  // 卡片铺满之后高度就是页面剩下的空间，直接读它自己的盒子最稳；
  // 串算留着当上限（页头/底注折行时它先变，卡片盒子要等一帧）。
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
  // 对齐到整行：不对齐时表体下边界会从某一行中间切过去，屏幕上留一条"半行"。
  const rowEl = card.querySelector("tbody tr");
  const rowH = rowEl ? rowEl.getBoundingClientRect().height : 0;
  if (rowH > 1) next = Math.round(Math.floor(next / rowH) * rowH);
  if (Math.abs(next - tableMax.value) > 2) tableMax.value = next;
}

onMounted(() => {
  refreshAuthors();
  nextTick(measureTableMax);
  // 窗口变化、页头/底注换行、密度档切换都会改到这几段的尺寸；
  // 卡片自己也观察（它的尺寸由 tableMax 决定，量出来恒等，闸门拦得住，不会来回抖）。
  resizeWatch = new ResizeObserver(measureTableMax);
  for (const el of [pageEl, headEl, cardEl, footEl]) {
    if (el.value) resizeWatch.observe(el.value);
  }
});

/* 行数变了但卡片盒子没变（翻页、搜索、增删主播）时 ResizeObserver 不会响，
   得单独补一条 —— 否则表体上限还按上一页的行数算（N43）。 */
watch(() => data.authors.rows, () => nextTick(measureTableMax));

// 搜索防抖的定时器与观察器要跟着组件一起走：输完字 320ms 内切走页面，
// 那个定时器仍会发一次请求（请求本身无害，但没必要在卸载后再动 store）。
onBeforeUnmount(() => {
  clearTimeout(searchTimer);
  if (resizeWatch) resizeWatch.disconnect();
  resizeWatch = null;
});

/* scroll-x 必须 ≥ 列宽合计，否则 naive 按 scroll-x 把表格压扁、昵称列被迫换行
   （同 RecordsView 里那个 minTableWidth 的道理）。多给的 60 是加这列之前就有的富余。
   合计也别顶破默认可视区 1060，一超窗口就开始横向滚动。 */
const tableScrollX = columns.reduce(
  (sum, col) => sum + (col.width || col.minWidth || 0), 0
) + 60;
</script>

<template>
  <div class="page" ref="pageEl" data-page="authors">
    <div class="head" ref="headEl">
      <div class="head-id">
        <h1 class="t-h1"><TextShimmer>主页清单</TextShimmer></h1>
        <span class="lbl head-count">共 <NumberTicker :value="listSize" /> 位</span>
      </div>

      <!-- 动作按语义分三组，中间一道发丝线：建档 / 检测 / 采集。
           采集是这批里唯一会改磁盘的，所以它单独一组、单独是主操作。 -->
      <div class="head-tools">
        <div class="tool-group">
          <n-button
            size="small" data-test="authors-add" @click="showAdd = true"
          >
            <template #icon><AppIcon name="list" :size="14" /></template>
            加入主播
          </n-button>
        </div>

        <span class="tool-sep" aria-hidden="true" />

        <div class="tool-group">
          <n-button
            size="small" data-test="authors-check-updates" @click="checkUpdates"
          >
            <template #icon><AppIcon name="refresh" :size="14" /></template>
            检测更新
          </n-button>
        </div>

        <span class="tool-sep" aria-hidden="true" />

        <div class="tool-group">
          <n-button
            size="small" type="primary" :disabled="collectAllDisabled"
            data-test="authors-collect-all" @click="collectAll"
          >
            <template #icon><AppIcon name="download" :size="14" /></template>
            采集全部
          </n-button>
        </div>

        <GlowingInput class="head-search" :radius="90">
          <n-input
            v-model:value="keyword" :bordered="false" size="small" clearable
            placeholder="搜索昵称或链接"
            data-test="authors-search" @input="onSearch" @keyup.enter="searchNow"
          >
            <template #prefix><AppIcon name="search" :size="14" /></template>
          </n-input>
        </GlowingInput>
        <n-select
          :value="data.authors.sort" size="small" class="head-sort"
          :options="AUTHOR_SORTS" @update:value="onSort"
        />
      </div>
    </div>

    <!-- 筛选是五枚带计数的筛选片（原型同款）：描边 + 选中项品牌描边/浅底/品牌字，
         一眼看出当前档位；空档不隐藏，只是计数为 0。 -->
    <div class="chiprow" data-test="authors-filters">
      <button
        v-for="item in AUTHOR_STATUS" :key="item.value"
        type="button"
        class="chip" :class="{
          on: data.authors.status === item.value,
          empty: (data.authors.counts[item.value] ?? 0) === 0,
        }"
        :data-filter="item.value"
        :aria-pressed="data.authors.status === item.value"
        @click="setStatus(item.value)"
      >
        {{ item.label }}
        <span class="num chip-count">{{ data.authors.counts[item.value] ?? 0 }}</span>
      </button>
    </div>

    <!-- 事前排队预告：与主页、加入弹窗共用 QueueHint。这一条覆盖本页四个会排队的
         入口（加入主播 / 检测更新 / 行内采集 / 行内检查），所以行内按钮的 tooltip
         只说这颗钮干什么，不再兼职报「会排队」——那曾是本页的第二套皮。 -->
    <QueueHint v-if="task.running" data-test="authors-queue-hint" />

    <div class="table-card" ref="cardEl">
      <GlowBorder :duration="16" :width="1" :opacity="0.2" />
      <n-data-table
        class="table"
        :columns="columns"
        :data="data.authors.rows"
        :bordered="false"
        :single-line="false"
        :row-key="(row) => row.id"
        :row-props="rowProps"
        :scroll-x="tableScrollX"
        :max-height="tableMax"
        size="small"
        data-test="authors-table"
      >
        <template #empty>
          <!-- min-height 直接用量出来的 tableMax：卡片按内容收，空态本来只有一小截，
               下面会剩一整片窗口底色的空洞；让空态占住这条量好的带，卡片就正好铺满。 -->
          <div class="empty-state" :style="{ minHeight: tableMax + 'px' }" data-test="authors-empty">
            <div class="empty-icon"><AppIcon :name="EMPTY_STATE.icon" :size="32" /></div>
            <div class="empty-title">{{ EMPTY_STATE.title }}</div>
            <div class="empty-desc">{{ EMPTY_STATE.desc }}</div>
          </div>
        </template>
      </n-data-table>
    </div>

    <div class="foot" ref="footEl">
      <div class="legend" aria-label="行首色边图例">
        <span><i class="lg-dot ok" />已完成：采集数 = 作品数</span>
        <span><i class="lg-dot warn" />未完整：还有作品未采集</span>
        <span><i class="lg-dot bad" />失败：上次采集报错</span>
        <span><i class="lg-dot off" />已停用</span>
      </div>
      <n-pagination
        v-model:page="page"
        :page-count="data.authors.pages"
        :page-slot="7"
        size="small"
        data-test="authors-pagination"
      />
    </div>

    <AuthorEditDialog v-if="editMounted" v-model:show="showEdit" :record="editing" />
    <AuthorAddDialog v-if="addMounted" v-model:show="showAdd" />
    <AuthorDetailDrawer v-if="detailMounted" v-model:show="showDetail" :author-id="detailId" />
  </div>
</template>

<style scoped>
/*
  .page 的父级是 AppShell 里的**块级滚动容器**（main > div.h-full.overflow-auto），
  不是 flex 容器 —— 所以这里的 flex: 1 是无效的，高度只能靠 height: 100% 取到。
  有了确定高度，下面的 max-height 才算得准，滚动也只发生在表格内部。
  （同理于设置页，见 docs/ui.md §4 与笔记 N22；踩这个坑的表现是卡片只剩表头、行全没了。）
*/
.page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  flex: 1;
  height: 100%;
  min-height: 0;
  padding: 24px 30px 26px;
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
.head-id {
  display: flex;
  align-items: baseline;
  gap: var(--sp-md);
}
/* 计数用 display 字：它是会变的数，不是句子 */
.head-count {
  font-size: var(--fs-aux);
  color: var(--text-2);
}
.head-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
}
.tool-group {
  display: flex;
  align-items: center;
  gap: var(--sp-xs);
}
/* 分组之间那道发丝线：语义是"这是另一件事"，不是装饰性分隔 */
.tool-sep {
  width: 1px;
  height: 18px;
  background: var(--line);
  flex: none;
}
.head-search {
  width: 200px;
}
.head-sort {
  width: 132px;
}

/* —— 筛选片（原型口径）——
   五枚各自带描边的筛选片 + 计数；选中项品牌描边 + 品牌浅底 + 品牌字。
   与媒体库的段控件不是同一种形状：那边是"切一档视图"，这边是"收窄清单"，
   所以不做成同一枚控件。 */
.chiprow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
  align-self: flex-start;
}
.chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: calc(var(--ctl-h) - 2px);
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-glass);
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  white-space: nowrap;
  cursor: pointer;
  transition: border-color var(--mo-fast) var(--ease), background var(--mo-fast) var(--ease),
    color var(--mo-fast) var(--ease), box-shadow var(--mo-fast) var(--ease);
}
.chip:hover {
  border-color: var(--line-strong);
  color: var(--text-1);
}
.chip.on {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--brand-text);
  font-weight: var(--fw-semibold);
  box-shadow: 0 4px 14px -6px var(--glow-brand);
}
.chip-count {
  color: var(--text-3);
  font-size: var(--fs-note);
  font-variant-numeric: tabular-nums;
}
.chip.on .chip-count {
  color: var(--brand-text);
}
.chip.empty .chip-count {
  opacity: 0.55;
}
/* —— 底注图例：四种行首色边各一枚小圆点 + 一句人话 —— */
.legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm) 14px;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-3);
}
.legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}
.lg-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
}
.lg-dot.ok {
  background: var(--ok);
}
.lg-dot.warn {
  background: var(--warn);
}
.lg-dot.bad {
  background: var(--err);
}
.lg-dot.off {
  background: var(--text-3);
}
/*
  表格用卡片包起来，卡片**铺满**（`flex: 1 1 auto`），表格自己在 max-height 内滚 ——
  否则窗口一收窄，横向滚动条和长长的行会一起顶破页面边界（2026-09-25）。
  P10 之前这一条是 `flex: 0 1 auto`（按内容收），理由是"行少时别剩一个通高的空盒"；
  但收着收着就收出了另一个毛病：右边一整片空、底注贴着半空往上浮，与大屏上"右边
  一大片空"是同一个病根。改成铺满之后行少时也只是"表格区留白"，卡片本身站满 ——
  与记录页、媒体库同一档口径（见 docs/design-system.md §6 密度纪律）。
*/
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
.table {
  min-height: 0;
}
.foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--sp-sm);
  padding-top: var(--sp-xs);
  flex: none;
  /* 卡片铺满之后底注本来就在下沿；这一条是兜底 —— 卡片被 min-height 顶住
     （窗口极矮）时，别让底注跟着往上浮。 */
  margin-top: auto;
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
  .head-tools {
    width: 100%;
  }
}
</style>

<style>
/* —— 头像章 ——
   28px 圆角方章（原型同款），五种低饱和渐变按编号轮换；字用白，和品牌按钮同一套对比。 */
.avatar {
  width: 28px;
  height: 28px;
  border-radius: 9px;
  background: linear-gradient(135deg, var(--brand), var(--brand-active));
  box-shadow:
    inset 0 0 0 1px color-mix(in srgb, var(--on-brand) 18%, transparent),
    0 4px 10px -4px var(--glow-brand);
  display: grid;
  place-items: center;
  font-size: var(--fs-note);
  font-weight: var(--fw-semibold);
  line-height: 1;
  color: var(--on-brand);
  flex: none;
  user-select: none;
}
.avatar.tone-1 {
  background: linear-gradient(135deg, color-mix(in srgb, var(--brand) 62%, var(--info)), var(--brand-active));
}
.avatar.tone-2 {
  background: linear-gradient(135deg, color-mix(in srgb, var(--brand) 58%, var(--alt)), color-mix(in srgb, var(--brand) 80%, var(--bg-well)));
}
.avatar.tone-3 {
  background: linear-gradient(135deg, color-mix(in srgb, var(--brand) 62%, var(--warn)), var(--brand-active));
}
.avatar.tone-4 {
  background: linear-gradient(135deg, color-mix(in srgb, var(--brand) 58%, var(--ok)), color-mix(in srgb, var(--brand) 82%, var(--bg-well)));
}

/* —— 昵称格：头像章 + 昵称同一格 ——
   h() 渲染出来的节点拿不到 scoped 的 data-v 属性，所以这条必须放在下面这个
   非 scoped 的 <style> 块里（与 .avatar / .dl 同一档），放进 scoped 块会静默失效。 */
.name-cell {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  font-weight: var(--fw-semibold);
  color: var(--text-1);
}
.name-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* —— 状态脊：行左侧 2px，颜色由 rowProps 写在 tr 上的 --spine 继承下来 ——
   走 box-shadow 的 inset 而不是 border，是为了不改变格子的可用宽度
   （同 styles/index.css 的 .spine 那条理由）。 */
[data-test="authors-table"] .n-data-table-td:first-child {
  box-shadow: inset 2px 0 0 var(--spine, transparent);
}

/* —— 已下载：数字 + 横向进度条（未满青、满格绿） —— */
.dl {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
.dl .num {
  flex: none;
  white-space: nowrap;
}
.dl-bar {
  width: 46px;
  height: 4px;
  border-radius: var(--r-pill);
  background: var(--track);
  overflow: hidden;
  flex: none;
}
.dl-bar i {
  display: block;
  width: var(--pct, 0%);
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--alt), color-mix(in srgb, var(--alt) 55%, var(--brand)));
  box-shadow: 0 0 8px var(--glow-alt);
}
.dl-bar.is-full i {
  background: var(--ok);
  box-shadow: none;
}

/* —— 操作图标：加大 hover 可点击区，hover 出背景 —— */
.row-act {
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.row-act:hover {
  background: var(--bg-hover) !important;
}
.row-act-danger:hover {
  background: var(--err-soft) !important;
  color: var(--err) !important;
}

/* —— 斑马纹 ——
   只设 --row-tint，底色交给 styles/index.css 那层 background-image 画；
   悬浮交给 naive 自己的 tdColorHover，不再手写 `background: !important`
   （那两句是旧版残留，一旦这张表加固定列就会露底，同 RecordsView 的教训）。
   :not(:hover) 让偶数行悬浮时只叠一层色，两种行的反馈才长得一样。 */
[data-test="authors-table"] .n-data-table-tr:nth-child(even):not(:hover) td {
  --row-tint: var(--bg-hover);
}

/* —— 空状态 ——
   规则本身在 styles/index.css 的 @layer components 里（三页共用一份），
   这里只留页面自己的上下文。 */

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
