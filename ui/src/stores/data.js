/**
 * 数据 store：设置、文件名模板、主页清单、下载记录、任务历史、日志文件。
 *
 * 这些都是「拉一次放着看」的数据，改动的入口都在这里，
 * 视图只读 state、调这里的动作，不再各自发请求。
 */

import { reactive } from "vue";
import { get, post, del } from "./http";
import { notify } from "./ui";
import { clearBrowserCookies } from "../utils/desktop";

export const data = reactive({
  settings: { groups: [] },
  nameRule: { items: [], placeholders: [], samples: {} },
  /** 主页清单：分页 + 筛选 + 搜索的服务端结果 */
  authors: {
    rows: [], total: 0, page: 1, pages: 1, page_size: 20,
    status: "all", keyword: "", sort: "default", counts: {},
  },
  /** 下载记录 / 任务历史：都是服务端分页（page 从 1 起），默认每页 10 条 */
  records: {
    rows: [], count: 0, page: 1, pages: 1, page_size: 10, run_id: 0,
    // 筛选与排序档位。后端会原样回显，翻页后选中态不会丢
    author_uid: "", author_name: "", order: "published", dir: "desc",
  },
  /** 「按主播筛选」下拉的选项（含每人条数）。单独取数，不跟着翻页重算 */
  recordAuthors: [],
  /** 主页「最近下载」预览：独立取数，不许污染 records 的分页状态
   *（曾经共用一个 store，主页拿 3 条把下载记录页的每页条数也改成了 3）。 */
  recent: { rows: [], count: 0 },
  runs: { rows: [], count: 0, page: 1, pages: 1, page_size: 10 },
  logs: { rows: [], dir: "", current: "" },
  /** 待办清单（download_list）。它不再单独成页，"清单批量"任务仍读它。 */
  list: { rows: [], types: [], count: 0 },
  modes: [],
});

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
const requestSeq = { authors: 0, records: 0, runs: 0, recent: 0, recordFilters: 0 };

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
  if (result.rows) data.authors = result;
  return result;
}

/**
 * 下载记录：服务端分页。
 * patch 里传 page/page_size/run_id/author_uid/author_name，不传就沿用当前值
 * （翻页时不用每次都带全参数）。
 *
 * 排序走 patch.sort 这个**复合值**（`字段:方向`，取自 RECORD_SORTS）：
 * 拆开是 store 的事，视图只管把下拉框的 value 原样递进来，不必知道
 * 后端是 order + dir 两个参数。
 */
export async function refreshRecords(patch = {}) {
  const { sort, ...rest } = patch;
  const query = Object.assign(
    {
      page: data.records.page,
      page_size: data.records.page_size,
      run_id: data.records.run_id,
      author_uid: data.records.author_uid,
      author_name: data.records.author_name,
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
  const params = new URLSearchParams({
    page: String(query.page),
    page_size: String(query.page_size),
    run_id: String(query.run_id || 0),
    author_uid: query.author_uid || "",
    author_name: query.author_name || "",
    // 作品记录页默认按发布时间倒序；脏值由后端白名单回落
    order: query.order || "published",
    dir: query.dir || "desc",
  });
  const seq = nextSeq("records");
  const result = await get(`/api/records?${params.toString()}`);
  if (isStale("records", seq)) return result;
  if (result.rows) data.records = result;
  return result;
}

/**
 * 「按主播筛选」下拉的选项（每位主播 + 条数）。
 *
 * 独立于 refreshRecords：选项只在进页面、以及删/清空记录之后才需要重算，
 * 跟着每次翻页拉一遍等于白跑一次 GROUP BY。
 */
export async function refreshRecordFilters() {
  const seq = nextSeq("recordFilters");
  const result = await get("/api/records/filters");
  if (isStale("recordFilters", seq)) return result;
  if (Array.isArray(result.authors)) data.recordAuthors = result.authors;
  return result;
}

/**
 * 主页「最近下载」一次拉多少条（展开「查看全部」后显示这么多）。
 *
 * 放在 store 里当**默认值**，而不是让调用方各传各的：任务结束时 task.js 会
 * 不带参数地刷新一次「最近下载」，过去那个默认值是 3，于是主页展开的列表
 * 被悄悄截回 3 条 —— 而标签还写着「查看全部 N 条」。
 */
export const RECENT_LIMIT = 20;

/**
 * 主页「最近下载」预览：独立取数，不写进 records store。
 * 早年共用一个 store，主页拿 3 条把下载记录页的每页条数一起改成了 3 ——
 * 用户一进记录页只看得到 3 条，就是这个原因。
 */
export async function refreshRecent(limit = RECENT_LIMIT) {
  const size = Math.max(1, Number(limit) || RECENT_LIMIT);
  const params = new URLSearchParams({
    page: "1", page_size: String(size), run_id: "0",
    // 「最近下载」说的就是刚下下来的东西，别跟着作品记录页改成按发布时间排
    order: "downloaded",
  });
  const seq = nextSeq("recent");
  const result = await get(`/api/records?${params.toString()}`);
  if (isStale("recent", seq)) return result;
  if (result.rows) {
    data.recent = { rows: result.rows, count: result.count || result.rows.length };
  }
  return result;
}

/** 任务历史：分页约定与下载记录一致。 */
export async function refreshRuns(patch = {}) {
  const query = Object.assign(
    { page: data.runs.page, page_size: data.runs.page_size },
    patch
  );
  const params = new URLSearchParams({
    page: String(query.page),
    page_size: String(query.page_size),
  });
  const seq = nextSeq("runs");
  const result = await get(`/api/runs?${params.toString()}`);
  if (isStale("runs", seq)) return result;
  if (result.rows) data.runs = result;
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

/**
 * 删一条下载记录。只删记录，磁盘文件不动 —— 这是既定约定，
 * 提示文案必须说清楚，否则用户会以为文件也没了。
 */
export async function deleteRecord(id) {
  const result = await del(`/api/records/${id}`);
  if (result.ok) {
    await Promise.all([refreshRecords(), refreshRecordFilters()]);
  } else {
    notify(false, "删除失败", result.error || "");
  }
  return result;
}

/** 删一条任务历史。该任务下的作品记录会解除关联，但不会被删。 */
export async function deleteRun(id) {
  const result = await del(`/api/runs/${id}`);
  if (result.ok) await refreshRuns();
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
