/**
 * 任务 store：SSE 事件流 + 当前任务状态 + 内嵌浏览器可见性。
 *
 * 三条约束：
 *  1. SSE 只推不改 —— 收到的都是内核的事实，这里只做累积与派生；
 *  2. 任务结束后要刷新聚合数据（记录、历史、档案统计都变了）；
 *  3. **内嵌浏览器不再常驻**：只在"登录/验证需要人介入"或"用户点了主页链接"时展开，
 *     用完可收起（见 docs/界面.md §2 与 §5）。
 */

import { computed, reactive } from "vue";
import { conn, get, post } from "./http";
import { notify } from "./ui";
import {
  data, refreshAuthors, refreshRecent, refreshRecords, refreshRuns,
} from "./data";

// health：内核的登录态/账号变了会主动推一条（外壳同步 cookie 后触发），
// 界面靠它自动翻转登录状态，不必等用户去点什么。
const KINDS = ["log", "state", "progress", "step", "stats", "download", "task", "ask",
               "health", "bye", "notice"];

/** 任务与运行态。 */
export const task = reactive({
  running: false,
  label: "",
  mode: "",
  elapsed: 0,
  state: "idle",
  detail: "",
  // progress = 整批（第几位/共几位），step = 当前这一步（这一位的第几个文件）。
  // 内核分成两条通道发，就是为了两根条子能同时挂在一处，不再互相覆盖。
  progress: { completed: 0, total: 0, message: "" },
  step: { completed: 0, total: 0, message: "" },
  speed: 0,
  slots: {},
  stats: {},
  ask: null,
  logs: [],
  /**
   * 排队等着的任务（内核接受了、但当前任务还没跑完）。
   * 只有"加入主页清单 / 检测更新"这类不下文件的短任务会走这条路：
   * 忙的时候不拒绝，排进内核的待跑队列（见 app/api_context.TaskRunner）。
   * 界面必须把它显示出来 —— 排队最难受的就是"点完半天没反应"。
   */
  queued: [],
});

/**
 * 内嵌浏览器停靠面板。
 * open 由"需要人介入"驱动，reason 决定提示条文案。
 */
export const browser = reactive({ open: false, reason: "", attached: false, busy: false });

let source = null;
let startedAt = 0;
let bytesWindow = 0;
let ticker = null;

// ---------------------------------------------------------------- 事件流

export function bindEvents() {
  if (source) source.close();
  const token = conn.value.token ? `?token=${conn.value.token}` : "";
  source = new EventSource(`${conn.value.base}/api/events${token}`);

  source.onopen = () => {
    session_.connected = true;
    session_.connecting = false;
  };
  source.onerror = () => {
    // EventSource 自己会重连，这里只改状态，避免刷屏
    session_.connected = false;
  };

  for (const kind of KINDS) {
    source.addEventListener(kind, (event) => {
      try {
        handleEvent(kind, JSON.parse(event.data || "{}"));
      } catch {
        /* 单条事件格式异常不该打断整条流 */
      }
    });
  }
}

/** 由 session.js 注入，避免两个 store 互相 import。 */
let session_ = { connected: false, connecting: true };
export function bindSession(target) {
  session_ = target;
}

function handleEvent(kind, payload) {
  if (kind === "log") {
    task.logs.push({
      id: payload.id,
      ts: new Date((payload.ts || 0) * 1000).toTimeString().slice(0, 8),
      level: payload.level || "info",
      text: payload.message || "",
    });
    // 只留最近 2000 条：长时间运行时日志是主要的显存/内存占用来源
    if (task.logs.length > 2000) task.logs.splice(0, task.logs.length - 2000);
    return;
  }

  if (kind === "state") {
    task.state = payload.state || "idle";
    task.detail = payload.detail || "";
    // 需要人介入的两个状态：把浏览器面板推出来，否则用户只能干等
    if (payload.state === "waiting_login" || payload.state === "waiting_captcha") {
      openBrowser(payload.state === "waiting_captcha" ? "captcha" : "login");
    }
    return;
  }

  if (kind === "progress" || kind === "step") {
    // 两条通道同一种负载：progress 是整批第几位，step 是当前这一步的第几个文件
    const next = {
      completed: payload.completed || 0,
      total: payload.total || 0,
      message: payload.message || "",
    };
    if (kind === "progress") {
      task.progress = next;
    } else {
      task.step = next;
    }
    return;
  }

  if (kind === "stats") {
    const next = { ...payload };
    delete next.kind;
    delete next.id;
    delete next.ts;
    task.stats = next;
    return;
  }

  if (kind === "download") {
    const slot = payload.slot;
    if (payload.phase === "start") {
      task.slots[slot] = {
        title: payload.title, size: payload.size || 0, done: 0, ok: null, error: "",
      };
    } else if (payload.phase === "progress") {
      const current = task.slots[slot];
      if (current) current.done += payload.delta || 0;
      bytesWindow += payload.delta || 0;
    } else if (payload.phase === "finish") {
      task.slots[slot] = {
        title: payload.title, size: payload.size || 0, done: payload.size || 0,
        ok: payload.ok, skipped: payload.skipped, error: payload.error || "",
      };
      setTimeout(() => { delete task.slots[slot]; }, 2500);
    }
    return;
  }

  if (kind === "task") {
    if (payload.phase === "queued") {
      // 排队：内核收下了，但要等当前任务收尾才轮到它
      task.queued.push({ task_id: payload.task_id, label: payload.label || "任务" });
      return;
    }
    if (payload.phase === "begin") {
      startedAt = Date.now();
      task.running = true;
      task.label = payload.label || task.label;
      // name 就是 mode：界面靠它认出「这趟不会有文件可数」，见 taskbarHidden
      task.mode = payload.name || task.mode;
      task.elapsed = 0;
      task.stats = {};
      task.slots = {};
      task.progress = { completed: 0, total: 0, message: "" };
      task.step = { completed: 0, total: 0, message: "" };
      // 轮到它了，从排队表里摘掉（按 task_id 摘，可能同时排着好几项）
      task.queued = task.queued.filter((item) => item.task_id !== payload.task_id);
      return;
    }
    if (payload.phase === "end") {
      task.running = false;
      task.state = payload.ok ? "finished" : "failed";
      task.detail = payload.error || "";
      notify(payload.ok, `${payload.label || "任务"}${payload.ok ? "已完成" : "失败"}`,
             payload.error || "");
      // 任务结束后聚合数据都变了，一次性刷新
      refreshRecords();
      refreshRuns();
      refreshAuthors();
      refreshSystemInfo();
      // 主页「最近下载」也要跟着变：它只在 onMounted 里拉过一次，任务结束时
      // 不刷的话，用户停在主页时新下的作品不会出现，得切走再切回来。
      refreshRecent();
    }
    return;
  }

  if (kind === "notice") {
    // 内核认定的"结论"（不是日志）：例如「检测更新」跑完报出哪几位有新作品
    notify(true, payload.title || "提示", payload.body || "");
    return;
  }

  if (kind === "ask") {
    task.ask = { key: payload.key, prompt: payload.prompt };
    return;
  }

  if (kind === "health") {
    // 登录态、昵称、cookie 条数都由内核说了算，直接整体替换
    if (payload.health) session_.health = payload.health;
    return;
  }

  if (kind === "bye") {
    session_.connected = false;
  }
}

/** 每秒结算下载速度与任务用时。 */
export function startTicker() {
  if (ticker) return;
  ticker = setInterval(() => {
    task.speed = bytesWindow;
    bytesWindow = 0;
    if (task.running && startedAt) {
      task.elapsed = Math.round((Date.now() - startedAt) / 1000);
    }
  }, 1000);
}

// ---------------------------------------------------------------- 动作

export async function startTask(mode, url = "") {
  const result = await post("/api/tasks", { mode, url });
  if (!result.ok) {
    notify(false, "无法启动", result.error || "");
    return result;
  }
  if (result.queued) {
    // 排队：当前任务还在跑。这里**绝不能**把界面推进"运行中"——
    // task.mode 一改就把正在跑的那个任务顶掉了（mode=author 更是会把整条
    // 任务条收起来，看着像任务被取消了）。排队状态单独记，见 task.queued。
    notify(true, "已排入队列", `「${result.label || "任务"}」会在当前任务结束后自动开始`);
    return result;
  }
  // 这里只把界面推进"运行中"，不清 stats/slots/progress：
  // 内核是在独立线程上一提交就跑起来的，第一个 progress（比如批量的「主播 1/1」）
  // 常常比这次 POST 的响应先到，清一下就把刚收到的进度抹没了。
  // 归零交给 task begin 事件（见 applyEvent），它跟进度事件同一条流，顺序有保证。
  task.running = true;
  task.label = result.label || "";
  task.mode = mode;
  task.elapsed = 0;
  startedAt = Date.now();
  return result;
}

export async function cancelTask() {
  const result = await post("/api/tasks/cancel");
  if (result.ok) {
    const dropped = Number(result.dropped || 0);
    // 排队的一并清掉（内核侧已经清了），界面这边也得跟着清，
    // 否则那枚"排队 1 项"的角标会一直挂到下次刷新
    task.queued = [];
    notify(true, "正在停止",
           "等当前这一步走完就会退出"
           + (dropped ? `；排队中的 ${dropped} 项也一并取消` : ""));
  }
  return result;
}

export function answerAsk(text) {
  const key = task.ask?.key;
  task.ask = null;
  if (key) post("/api/tasks/answer", { key, text });
}

export function clearLogs() {
  task.logs.splice(0, task.logs.length);
}

/** 识别一段链接属于哪种任务（短链会联网展开）。 */
export async function resolveUrl(url) {
  const text = (url || "").trim();
  if (!text) return { ok: false, error: "链接为空" };
  return post("/api/resolve", { url: text });
}

export async function refreshSystemInfo() {
  const result = await get("/api/system/info");
  if (result.save_dir !== undefined) session_.system = result;
  return result;
}

// ---------------------------------------------------------------- 内嵌浏览器

/** 展开浏览器面板。reason：login / captcha / link / manual。 */
export function openBrowser(reason = "manual") {
  browser.open = true;
  browser.reason = reason;
  attachBrowser();
  startCookieSync();
}

export function closeBrowser() {
  browser.open = false;
  browser.reason = "";
  stopCookieSync();
}

/** 接管 Electron 内嵌浏览器视图。任务自己也会顺带接管，这里主要给"去登录"用。 */
export async function attachBrowser() {
  if (browser.attached || browser.busy) return;
  browser.busy = true;
  try {
    const result = await post("/api/browser/attach", {
      port: Number(conn.value.cdpPort || 0),
    });
    if (result.ok) {
      browser.attached = true;
      // 内核顺手回了最新 health（含 cookie 条数），别丢 —— 丢了侧栏就一直显示旧的
      if (result.health) session_.health = result.health;
      else if (session_.health) session_.health.attached = true;
    } else {
      notify(false, "接管浏览器失败", result.error || "");
    }
  } finally {
    browser.busy = false;
  }
}

// ---------------------------------------------------------------- cookie 同步

let cookieTimer = null;
let cookieWasLoggedIn = false;
let cookieTicks = 0;

/**
 * 面板打开期间的低频兜底：刷新一次登录态。
 *
 * 真正的同步已经不靠它了 —— 外壳监听内嵌浏览器 session 的 cookie 变化，
 * 一变就推给内核，内核再广播 health 事件（见 handleEvent 的 health 分支）。
 * 这里只是防止事件流偶发断开时界面停在旧状态，间隔放到 5 秒。
 */
function startCookieSync() {
  if (cookieTimer) return;
  cookieWasLoggedIn = loggedIn.value;
  cookieTicks = 0;
  cookieTimer = setInterval(syncCookies, 5000);
  syncCookies();
}

function stopCookieSync() {
  if (!cookieTimer) return;
  clearInterval(cookieTimer);
  cookieTimer = null;
}

async function syncCookies() {
  const result = await post("/api/cookies/sync");
  if (!result.ok || !result.health) return;
  session_.health = result.health;
  if (!result.logged_in) return;

  // 从"未登录"翻到"已登录"的那一刻给个明确反馈；本来就是登录态就别打扰
  if (!cookieWasLoggedIn && cookieTicks === 0) {
    notify(true, "已登录", "Cookie 已同步到配置库");
    refreshSystemInfo();
  }
  // 昵称要等个人页 SSR 就绪才读得到，多试几轮；一直读不到就不再打扰
  cookieTicks += 1;
  const named = Boolean(result.health.account && result.health.account.nickname);
  if (named || cookieTicks >= 10) stopCookieSync();
}

/** 在内嵌浏览器里打开一个地址（主页清单点链接用）。 */
export async function openInBrowser(url) {
  if (!url) return { ok: false };
  openBrowser("link");
  const result = await post("/api/browser/open", { url });
  if (!result.ok) notify(false, "打不开", result.error || "请稍后重试");
  return result;
}

// ---------------------------------------------------------------- 派生

export const activeSlots = computed(() =>
  Object.entries(task.slots)
    .map(([slot, item]) => ({ slot: Number(slot), ...item }))
    .sort((a, b) => a.slot - b.slot)
);

export const tasksRunning = computed(() => task.running);

/**
 * 任务条要不要画"整批"那一根。
 *
 * 整批只有一位时 1/1 恒等于 100%，看着像卡住了，不如不画；
 * TaskBar 的高度（单条 40 / 上下两条 48）和停靠面板的顶边都读这个值。
 */
export const batchRow = computed(
  () => task.running && (task.progress.total || 0) > 1
);

/**
 * 只报"整批到第几位"、不画下载进度条的那一类任务。
 *
 * 「检测更新」一个文件都不下：step 通道永远是 0/0、速度永远 0 B/s，再画一根下载条
 * 只会让人以为它卡住了。它自己是有分母的（第几位主播 / 共几位），那一根留着 ——
 * 所以是"少画一根"而不是像「加入清单」那样整条收起（那条连分母都没有，见 D46）。
 */
export const progressOnly = computed(() => task.mode === "refresh");

/**
 * 任务条要不要上下两根（也就是要不要加高）。
 *
 * AppShell 的 dockTop 和 TaskBar 的高度必须读**同一个**值：两处各判一次，
 * 停靠面板的顶边就会和条子差一截，原生视图盖住条子是没法用 z-index 救的。
 */
export const taskbarTall = computed(() => batchRow.value && !progressOnly.value);

/**
 * 任务条整条要不要收起来（AppShell 读它，见 §6）。
 *
 * 「加入主页清单」只开一次页面认身份，一个文件都不下：条子没有分母可算，
 * 百分比恒 0，速度恒 0 B/s，那一框里除了"程序是不是卡住了"什么也没说。
 * 这趟的反馈另有出处——提交时已经弹了通知，页面打不开时浏览器面板会自己弹出来。
 * 认的是 `task` begin 事件里的 name（就是 mode），不是本地记的按钮。
 */
export const taskbarHidden = computed(() => task.mode === "author");

/**
 * 是否已登录。
 *
 * 一律以内核的 `logged_in` 为准 —— cookie 条数不能代表登录态：抖音匿名访问
 * 也会发几十条，而真正的凭据只有 sessionid / sid_tt 那几个（内核
 * `ConfigDB.has_login` 判定）。老内核没这个字段时退回看条数。
 */
export const loggedIn = computed(() => {
  const health = session_.health;
  if (!health) return false;
  if (typeof health.logged_in === "boolean") return health.logged_in;
  return (health.cookies || 0) > 0;
});

export const needsLogin = computed(
  () => Boolean(session_.health) && !loggedIn.value
);
