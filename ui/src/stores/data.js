/**
 * 数据 store：设置、文件名模板、主页清单、下载记录、任务历史、日志文件。
 *
 * 这些都是「拉一次放着看」的数据，改动的入口都在这里，
 * 视图只读 state、调这里的动作，不再各自发请求。
 */

import { markRaw, reactive } from "vue";
import { get, post, del } from "./http";
import { notify } from "./ui";
import { clearBrowserCookies } from "../utils/desktop";

/** 记录页每次追加多少条（任务历史 / 作品记录共用）。固定值而不是下拉：
 * 与媒体库的 `MEDIA_PAGE_SIZE` 同一条口径，翻页概念退场后不再需要每页条数旋钮。 */
const RECORD_PAGE_SIZE = 20;
const RUN_PAGE_SIZE = 20;

/* 已加载记录的 id 集合：无限滚动每追加一批只查/加新来的那 20 条，
   不必每次都从已加载的全部行重新建一个 Set（滚到几千条时是 O(n²) 的账）。
   不放进 reactive：只是去重簿记，界面不读它。 */
const seenRecordIds = new Set();
const seenRunIds = new Set();

function rememberIds(set, rows) {
  set.clear();
  for (const row of rows || []) set.add(row.id);
}

function appendFreshRows(curRows, incoming, seen) {
  if (!Array.isArray(incoming) || !incoming.length) return curRows;
  const fresh = [];
  for (const row of incoming) {
    if (seen.has(row.id)) continue;
    seen.add(row.id);
    fresh.push(row);
  }
  return fresh.length ? curRows.concat(fresh) : curRows;
}

export const data = reactive({
  settings: { groups: [] },
  nameRule: { items: [], placeholders: [], samples: {} },
  /** 主页清单：分页 + 筛选 + 搜索的服务端结果 */
  authors: {
    rows: [], total: 0, page: 1, pages: 1, page_size: 20,
    status: "all", keyword: "", sort: "default", counts: {},
  },
  /** 下载记录 / 任务历史：服务端分页取数 + 前端无限滚动累积。
   * `rows` 是已加载各页的累积，`page` 是已加载到第几页（下一页取 page + 1），
   * `pages` 是总页数；筛选/排序一变由 refreshRecords / refreshRuns 回到第 1 页。 */
  records: {
    rows: [], count: 0, page: 1, pages: 1, page_size: RECORD_PAGE_SIZE, run_id: 0,
    // 筛选与排序档位。后端会原样回显，加载更多后选中态不会丢
    author_uid: "", author_name: "", media_type: "", order: "published", dir: "desc",
  },
  /**
   * 「按主播筛选」下拉的选项（含每人条数）+ 每种媒体类型的全库条数。
   * 单独取数，不跟着翻页重算。
   */
  recordAuthors: [],
  /** 下拉**该有**多少项（T13）：`recordAuthors` 有 200 上限，两者一比就知道
   * 有没有被截断。老内核不带这个键 → 停在 0 → 两个页面都不补提示。 */
  recordAuthorTotal: 0,
  /** 每种媒体类型各有多少条（媒体库页头那句「共 409 个 · 视频 336…」）。
   * 键是后端的六种 media_type，界面再并成四档显示。 */
  recordTypes: {},
  /** 媒体库（P8 新增页）：**独立 slice**。
   *
   * 不复用 `records`：两个页面的每页条数、筛选项、排序档互相独立，
   * 共用一份 state 就是当年那次事故的重演 —— 主页「最近下载」拿 3 条
   * 把下载记录页的每页条数也改成了 3，用户进记录页只看得到 3 条（见 N25）。
   *
   * P10 起改**无限滚动**：`rows` 是"已经加载到的那几页"的累积，`page` 是
   * **已加载到第几页**（下一次追加取 page + 1），`pages` 是总页数。
   * 所以 `rows.length > page * page_size` 是正常状态，别再按"一页就是全部"读它。 */
  media: {
    rows: [], count: 0, page: 1, pages: 1, page_size: 60,
    media_type: "all", sort: "published:desc",
    // 按主播筛：与记录页同一套 value（有 sec_uid 的用 uid，老数据只有昵称）
    author_uid: "", author_name: "",
  },
  runs: { rows: [], count: 0, page: 1, pages: 1, page_size: RUN_PAGE_SIZE },
  logs: { rows: [], dir: "", current: "" },
  /** 待办清单（download_list）。它不再单独成页，"清单批量"任务仍读它。 */
  list: { rows: [], types: [], count: 0 },
  /**
   * 任务模式词表，由 `/api/bootstrap` 下发（形状 `[{key, label}]`，来自内核的
   * `MODE_LABELS`）。记录页的「类型」列只读它，**界面不另抄词表**：
   * 抄一份就会像 2026-11-21 之前那样 —— 同一趟任务在任务条叫「喜欢作品」、
   * 在记录页叫「喜欢」，而 `refresh`（检测更新）两边都没覆盖。
   * 老内核不带这个键时它是空数组，`taskTypeLabel()` 退回显示原始 key。
   */
  modes: [],
  /** 日志级别词表，由 `/api/bootstrap` 的 `log_levels` 下发。 */
  logLevels: [],
});

/**
 * 任务模式 key -> 中文名。词表以持久化进程下发的为准，界面不自带。
 * 未知 key 原样显示，**不吞成空串**：显示一个陌生 key 比显示一片空白好查。
 */
export function taskTypeLabel(key) {
  if (!key) return "";
  const hit = (data.modes || []).find((item) => item.key === key);
  return hit ? hit.label : String(key);
}

export const AUTHOR_STATUS = [
  { value: "all", label: "全部" },
  { value: "incomplete", label: "未完整" },
  { value: "complete", label: "已完整" },
  { value: "failed", label: "失败" },
  { value: "disabled", label: "已停用" },
];

export const AUTHOR_SORTS = [
  { value: "default", label: "默认顺序" },
  { value: "works", label: "作品数" },
  { value: "downloaded", label: "已下载数" },
  { value: "nickname", label: "昵称" },
];

/**
 * 作品记录页的排序档位：字段 × 方向摊平成一个下拉（四项），
 * 比「字段下拉 + 方向切换」两个控件省地方，表头本来就挤。
 *
 * value 用 `字段:方向` 复合串，与后端 RECORD_SORT_FIELDS / RECORD_SORT_DIRS
 * 两份白名单一一对应；拆开在 refreshRecords 里做，脏值后端会回落。
 */
export const RECORD_SORTS = [
  { value: "published:desc", label: "发布时间 · 新到旧" },
  { value: "published:asc", label: "发布时间 · 旧到新" },
  { value: "downloaded:desc", label: "下载时间 · 新到旧" },
  { value: "downloaded:asc", label: "下载时间 · 旧到新" },
];

// ---------------------------------------------------------------- 读取

/**
 * 请求序号守卫：同一份数据只认**最后发出**的那次响应。
 *
 * 搜索框里 "abc" 改成 "abcdef"，两个请求并发在飞，慢的那个后到就会把结果
 * 覆盖回旧关键词的；快速翻页同理（页码连点时尤其明显）。每个资源一个自增号，
 * 响应回来时对不上就丢弃 —— 只丢状态写入，返回值照旧给调用方。
 */
const requestSeq = { authors: 0, records: 0, runs: 0, media: 0, recordFilters: 0 };

function nextSeq(name) {
  requestSeq[name] += 1;
  return requestSeq[name];
}

function isStale(name, seq) {
  return seq !== requestSeq[name];
}

export async function refreshSettings() {
  const result = await get("/api/settings");
  if (result.groups) data.settings = result;
  return result;
}

export async function refreshNameRule() {
  const result = await get("/api/name-rule");
  if (result.items) data.nameRule = result;
  return result;
}

/**
 * 主页清单。参数省略时沿用当前条件（分页翻页、筛选切换都靠这一条）。
 * 服务端会把越界页码回落到最后一页，所以这里不必自己算边界。
 */
export async function refreshAuthors(patch = {}) {
  const query = Object.assign(
    {
      page: data.authors.page,
      page_size: data.authors.page_size,
      status: data.authors.status,
      q: data.authors.keyword,
      sort: data.authors.sort,
    },
    patch
  );
  const params = new URLSearchParams({
    page: String(query.page),
    page_size: String(query.page_size),
    status: String(query.status),
    q: String(query.q || ""),
    sort: String(query.sort || "default"),
  });
  const seq = nextSeq("authors");
  const result = await get(`/api/authors?${params.toString()}`);
  if (isStale("authors", seq)) return result;
  // 行对象只读不写：整份数组 markRaw，避免 Vue 给每行建深层响应式代理
  // （媒体库一轮几千行时这份代理表本身就是可观的常驻开销）。
  if (result.rows) data.authors = { ...result, rows: markRaw(result.rows) };
  return result;
}

/**
 * 一位主播的档案详情：`{ record, history }`。
 *
 * 不进 `data` 这个共享 reactive：详情抽屉一次只看一位、关掉就不要再持有，
 * 而 `data.authors` 是清单页那张表的服务端分页结果 —— 把单条档案塞进去，
 * 翻页或搜索会把它冲掉，抽屉开着的时候表也可能被它污染。
 * 连点两行的竞态由抽屉自己按请求序号挡（它才知道"现在看的是哪一行"）。
 */
export async function getAuthorDetail(id) {
  const result = await get(`/api/authors/${id}`);
  return result;
}

/** 记录页的请求参数：筛选/排序/页大小都从 slice 原样带上，只有页码由调用方给。 */
function recordParams(slice, page) {
  return new URLSearchParams({
    page: String(page),
    page_size: String(slice.page_size),
    run_id: String(slice.run_id || 0),
    author_uid: slice.author_uid || "",
    author_name: slice.author_name || "",
    media_type: slice.media_type || "",
    // 作品记录页默认按发布时间倒序；脏值由后端白名单回落
    order: slice.order || "published",
    dir: slice.dir || "desc",
  });
}

/**
 * 下载记录：**重来一遍**（回到第 1 页、整份替换）。
 * patch 里传 page_size/run_id/author_uid/author_name/media_type，不传就沿用当前值。
 * 不传 page 就默认第 1 页 —— 无限滚动之后 slice 里的 page 是"已经滚到第几页"，
 * 沿用它会变成"把第 3 页当成第一页"（媒体库 P10 踩过同一条，见 refreshMedia）。
 *
 * `media_type` 是逗号分隔的一组后端类型（与媒体库同一口径，翻译在视图侧做，
 * store 只负责带上带下）；后端回显时归并成「image_album,image」这种规范形，
 * 所以选中态**不从这里读**，见 RecordsView 的 typeValue。
 *
 * 排序走 patch.sort 这个**复合值**（`字段:方向`，取自 RECORD_SORTS）：
 * 拆开是 store 的事，视图只管把下拉框的 value 原样递进来，不必知道
 * 后端是 order + dir 两个参数。
 */
export async function refreshRecords(patch = {}) {
  const { sort, ...rest } = patch;
  const query = Object.assign(
    {
      page: 1,
      page_size: data.records.page_size,
      run_id: data.records.run_id,
      author_uid: data.records.author_uid,
      author_name: data.records.author_name,
      media_type: data.records.media_type,
      order: data.records.order,
      dir: data.records.dir,
    },
    rest
  );
  if (sort) {
    const [field, way] = String(sort).split(":");
    query.order = field;
    query.dir = way;
  }
  const seq = nextSeq("records");
  const result = await get(`/api/records?${recordParams(query, query.page).toString()}`);
  if (isStale("records", seq)) return result;
  if (result.rows) {
    rememberIds(seenRecordIds, result.rows);
    data.records = { ...result, rows: markRaw(result.rows) };
  }
  return result;
}

/**
 * 无限滚动：取下一页并**追加**到已加载的 `rows` 后面（不替换）。
 * 返回 null 表示这轮没加上（已到底 / 有更新的请求在飞 / 失败），调用方据此停手。
 * 与媒体库同一条：按 id 去重，offset 分页在列表变动时同一行可能落在相邻两页。
 */
export async function loadMoreRecords() {
  const cur = data.records;
  if (cur.page >= cur.pages) return null;
  const seq = nextSeq("records");
  const result = await get(`/api/records?${recordParams(cur, cur.page + 1).toString()}`);
  if (isStale("records", seq)) return null;
  if (!result.rows) return null;
  const merged = appendFreshRows(cur.rows, result.rows, seenRecordIds);
  data.records = {
    ...result,
    rows: markRaw(merged),
    // 老内核的回显可能少字段；筛选态以界面这一份为准，别在追加时被冲掉
    run_id: cur.run_id,
    author_uid: cur.author_uid,
    author_name: cur.author_name,
    media_type: cur.media_type,
    order: cur.order,
    dir: cur.dir,
    page_size: cur.page_size,
  };
  return result;
}

/**
 * 「按主播筛选」下拉的选项 + 每种媒体类型的全库条数。
 *
 * 独立于 refreshRecords / refreshMedia：选项与总览只在进页面、以及删/清空记录
 * 之后才需要重算，跟着每次翻页拉一遍等于白跑两次 GROUP BY。
 *
 * 两个页面共这一条请求：它本来就返回同一份东西（`/api/records/filters`），
 * 拆成两条只是让内核多算一遍。
 */
export async function refreshRecordFilters() {
  const seq = nextSeq("recordFilters");
  const result = await get("/api/records/filters");
  if (isStale("recordFilters", seq)) return result;
  if (Array.isArray(result.authors)) data.recordAuthors = result.authors;
  if (Number.isFinite(Number(result.author_total))) {
    data.recordAuthorTotal = Number(result.author_total);
  }
  if (result.types && typeof result.types === "object") data.recordTypes = result.types;
  return result;
}

/**
 * 媒体库的四档类型。
 *
 * `value` 是界面上的档名，`types` 是发给后端的**一组** media_type。
 * 「图片」一档必须同时盖 `image_album` 与 `image`：前者是图集的代表行
 * （落库的是图集目录内第一张图），后者是同一图集里第 2 张起 —— 界面上它们
 * 都是"图片"，拆成两档没人分得清该点哪个。
 *
 * 后端不认识档名，只认 `types` 里那几个白名单字面量（见 core/storage.RECORD_MEDIA_TYPES），
 * 所以这张表是**界面词汇与数据词汇之间唯一的一层翻译**。
 */
export const MEDIA_KINDS = [
  { value: "all", label: "全部", types: [] },
  { value: "video", label: "视频", types: ["video"] },
  { value: "image", label: "图片", types: ["image_album", "image"] },
  { value: "audio", label: "音频", types: ["music"] },
  { value: "other", label: "其他", types: ["cover", "avatar"] },
];

/** 媒体库每页多少张。固定值而不是下拉：409 个文件翻 7 页就到底，
 * 多一个旋钮只是多一处要验的交互。 */
export const MEDIA_PAGE_SIZE = 60;

/**
 * 媒体库只留这一屏墙真正会读的字段（MediaGrid / MediaPreview 的全部输入）。
 * `/api/records` 每行还带 aweme_id / 状态 / 任务关联等十几列，全量累积进循环墙
 * 只会白占内存（T14）；这里裁成 7 列，原始对象在响应返回后即可回收。
 */
const MEDIA_ROW_FIELDS = [
  "id", "media_type", "file_path", "file_size", "title", "author_name", "file_exists",
];

function slimMediaRow(row) {
  const out = {};
  for (const key of MEDIA_ROW_FIELDS) out[key] = row[key];
  return out;
}

function slimMediaRows(rows) {
  return markRaw((rows || []).map(slimMediaRow));
}

/**
 * 媒体库的请求参数：档位 → `media_type` 白名单、排序 → order/dir、主播两条。
 *
 * 「图片」一档要摊成 `image_album,image` 两个值，所以档位翻译只此一处；
 * 记录页与媒体库共用同一份后端口径（`/api/records`），主播筛选的两种键
 * （sec_uid / 昵称）也照它原样传。
 */
function mediaParams(slice, page) {
  const kind = MEDIA_KINDS.find((k) => k.value === slice.media_type) || MEDIA_KINDS[0];
  const [field, way] = String(slice.sort || "published:desc").split(":");
  return new URLSearchParams({
    page: String(page),
    page_size: String(MEDIA_PAGE_SIZE),
    media_type: kind.types.join(","),
    author_uid: slice.author_uid || "",
    author_name: slice.author_name || "",
    order: field || "published",
    dir: way || "desc",
  });
}

/**
 * 媒体库取数：**重来一遍**（回到第 1 页、整份替换）。
 *
 * 筛选、排序、主播一变就走它；要往下看更多走 `loadMoreMedia()`。
 * 不传 `page` 就默认第 1 页 —— 无限滚动之后 slice 里的 `page` 是"已经滚到第几页"，
 * 沿用它会变成"把第 3 页当成第一页"（任务结束时 `task.js` 的那次空调用正是这么踩的）。
 */
export async function refreshMedia(patch = {}) {
  const query = Object.assign(
    {
      page: 1,
      media_type: data.media.media_type,
      sort: data.media.sort,
      author_uid: data.media.author_uid,
      author_name: data.media.author_name,
    },
    patch
  );
  const seq = nextSeq("media");
  const result = await get(`/api/records?${mediaParams(query, query.page).toString()}`);
  if (isStale("media", seq)) return result;
  if (result.rows) {
    // 排序档与主播筛选也要留在 slice 里：任务结束时 task.js 会空调用一次
    // refreshMedia()，档位只活在组件局部 ref 的话，那一次会静默把列表重排、
    // 把筛选清掉。
    data.media = {
      ...result,
      rows: slimMediaRows(result.rows),
      media_type: query.media_type,
      sort: query.sort || "published:desc",
      author_uid: query.author_uid || "",
      author_name: query.author_name || "",
    };
  }
  return result;
}

/**
 * 无限滚动：取下一页并**追加**到已有 `rows` 后面（不替换）。
 *
 * 返回 null 表示"这一轮没加上东西"：已经到底、期间有更新的请求在飞、或者取数失败。
 * 调用方据此决定要不要继续监听 —— 别把"没数据"当"还有"。
 *
 * 按 `id` 去重：offset 分页在"边下边滚"时行会整体后移，同一行可能同时出现在
 * 两页里，重复的 `:key` 会让 Vue 只渲染一份并刷一屏警告。
 */
export async function loadMoreMedia() {
  const cur = data.media;
  if (cur.page >= cur.pages) return null;
  const seq = nextSeq("media");
  const result = await get(`/api/records?${mediaParams(cur, cur.page + 1).toString()}`);
  // 期间筛选/排序被改过（refreshMedia 又发了一次）→ 这份响应是旧条件算的，丢掉
  if (isStale("media", seq)) return null;
  if (!result.rows) return null;
  const seen = new Set(data.media.rows.map((row) => row.id));
  const merged = data.media.rows.concat(
    result.rows.filter((row) => !seen.has(row.id)).map(slimMediaRow)
  );
  data.media = {
    ...result,
    // 累积数组只读：markRaw 避免给整库每一行套响应式代理（T14 的内存大头）
    rows: markRaw(merged),
    // 后端的回显里没有这几个界面概念，沿用当前值
    media_type: cur.media_type,
    sort: cur.sort,
    author_uid: cur.author_uid,
    author_name: cur.author_name,
  };
  return result;
}

/** 任务历史：分页约定与下载记录一致；不传 page 同样默认回第 1 页。 */
export async function refreshRuns(patch = {}) {
  const query = Object.assign(
    { page: 1, page_size: data.runs.page_size },
    patch
  );
  const params = new URLSearchParams({
    page: String(query.page),
    page_size: String(query.page_size),
  });
  const seq = nextSeq("runs");
  const result = await get(`/api/runs?${params.toString()}`);
  if (isStale("runs", seq)) return result;
  if (result.rows) {
    rememberIds(seenRunIds, result.rows);
    data.runs = { ...result, rows: markRaw(result.rows) };
  }
  return result;
}

/** 无限滚动：任务历史取下一页并追加（与 loadMoreRecords 同一条去重/序号守卫）。 */
export async function loadMoreRuns() {
  const cur = data.runs;
  if (cur.page >= cur.pages) return null;
  const params = new URLSearchParams({
    page: String(cur.page + 1),
    page_size: String(cur.page_size),
  });
  const seq = nextSeq("runs");
  const result = await get(`/api/runs?${params.toString()}`);
  if (isStale("runs", seq)) return null;
  if (!result.rows) return null;
  const merged = appendFreshRows(cur.rows, result.rows, seenRunIds);
  data.runs = { ...result, rows: markRaw(merged), page_size: cur.page_size };
  return result;
}

export async function refreshLogs() {
  const result = await get("/api/logs");
  if (result.rows) data.logs = result;
  return result;
}

export async function readLog(name, tail = 400) {
  return get(`/api/logs/${encodeURIComponent(name)}?tail=${tail}`);
}

export async function refreshList() {
  const result = await get("/api/list");
  if (result.rows) data.list = result;
  return result;
}

// ---------------------------------------------------------------- 写入

export async function setSetting(key, value) {
  const result = await post("/api/settings", { key, value });
  if (result.settings) data.settings = result.settings;
  if (!result.ok) notify(false, "设置未保存", result.error || "");
  return result;
}

/** 批量保存设置：一次请求写整组，后端一个事务、任一非法整批拒绝。 */
export async function setSettings(items) {
  const result = await post("/api/settings/batch", { items });
  if (result.settings) data.settings = result.settings;
  return result;
}

export async function setNameRule(key, value) {
  const result = await post("/api/name-rule", { key, value });
  if (result.name_rule) data.nameRule = result.name_rule;
  if (!result.ok) notify(false, "模板无效", result.error || "");
  else if (result.warning) notify(true, "已保存（有提醒）", result.warning);
  return result;
}

/**
 * 批量保存文件名模板：一次请求写整批，后端一个事务、任一非法整批拒绝。
 *
 * 与设置页的批量保存同一套路。逐条 POST 的问题是：改三个模板要往返三次，
 * 而且中途失败会留下一半改了一半没改的状态，用户看不出到底存进去几个。
 * 调用方负责弹提示（这里不做，因为它要知道是哪几项）。
 */
export async function setNameRules(items) {
  const result = await post("/api/name-rule/batch", { items });
  if (result.name_rule) data.nameRule = result.name_rule;
  return result;
}

/**
 * 修改主页清单里的一条档案。
 * 只支持三个字段：昵称、链接、保存位置（另有内嵌的启用开关）。
 */
export async function updateAuthor(id, patch) {
  const result = await post(`/api/authors/${id}`, patch);
  if (!result.ok) {
    notify(false, "修改失败", result.error || "");
    return result;
  }
  await refreshAuthors();
  return result;
}

export async function removeAuthor(id) {
  const result = await del(`/api/authors/${id}`);
  if (result.ok === false) notify(false, "删除失败", result.error || "");
  return result;
}

export async function clearRecords() {
  const result = await post("/api/records/clear");
  if (result.ok) {
    notify(true, `已清空 ${result.removed} 条下载记录`, "下次任务会重新下载这些作品");
    // 主播筛选一并清掉：记录全没了，还留着选中项只会让下次进来对着一张空表
    await refreshRecords({ page: 1, run_id: 0, author_uid: "", author_name: "" });
    await refreshRecordFilters();
  } else {
    notify(false, "清空失败", result.error || "");
  }
  return result;
}

/** 删完一条后把用户已经滚出来的那几页重新拼回来：删一行会让 offset 整体前移，
 *  只刷新第 1 页会把滚了半天的列表打回一屏。 */
async function reloadRecordsUpTo(page) {
  await refreshRecords({ page: 1 });
  for (let p = 2; p <= page && data.records.page < data.records.pages; p += 1) {
    const result = await loadMoreRecords();
    if (!result) break;
  }
}

async function reloadRunsUpTo(page) {
  await refreshRuns({ page: 1 });
  for (let p = 2; p <= page && data.runs.page < data.runs.pages; p += 1) {
    const result = await loadMoreRuns();
    if (!result) break;
  }
}

/**
 * 删一条下载记录。只删记录，磁盘文件不动 —— 这是既定约定，
 * 提示文案必须说清楚，否则用户会以为文件也没了。
 */
export async function deleteRecord(id) {
  const loadedPage = data.records.page;
  const result = await del(`/api/records/${id}`);
  if (result.ok) {
    await Promise.all([reloadRecordsUpTo(loadedPage), refreshRecordFilters()]);
  } else {
    notify(false, "删除失败", result.error || "");
  }
  return result;
}

/** 删一条任务历史。该任务下的作品记录会解除关联，但不会被删。 */
export async function deleteRun(id) {
  const loadedPage = data.runs.page;
  const result = await del(`/api/runs/${id}`);
  if (result.ok) await reloadRunsUpTo(loadedPage);
  else notify(false, "删除失败", result.error || "");
  return result;
}

export async function clearRuns() {
  const result = await del("/api/runs");
  if (result.ok) {
    notify(true, `已清空 ${result.removed} 条任务历史`, "作品记录不受影响");
    await refreshRuns({ page: 1 });
  } else {
    notify(false, "清空失败", result.error || "");
  }
  return result;
}

/**
 * 清空 Cookie：清完需要重新登录，提示里必须讲明白。
 * 调用方负责刷新 system/info（Cookie 计数在侧栏和诊断区都显示）。
 */
export async function clearCookies() {
  const result = await del("/api/cookies");
  // 内嵌浏览器的登录态住在 Electron 的持久化 session 里，内核清不到它；
  // 少了这一步，重启后还是登录状态，用户看到的就是"清空没生效"。
  await clearBrowserCookies();
  if (result.ok) notify(true, "已清空 Cookie", "下次运行需要重新登录");
  else notify(false, "清空失败", result.error || "");
  return result;
}

/**
 * 在资源管理器里打开目录/文件。
 * `select` 只对文件有意义：true 定位并选中（默认），false 用系统默认程序打开
 * （内置播放器解不了 HEVC 时，让用户一键换本地播放器）。
 */
export async function openPath(path, select = true) {
  const result = await post("/api/system/open-dir", { path: path || "", select });
  if (!result.ok) notify(false, "打不开", result.error || "");
  return result;
}

export async function backupDb() {
  const result = await post("/api/system/backup");
  if (result.ok) notify(true, "已备份配置库", result.path);
  else notify(false, "备份失败", result.error || "");
  return result;
}
