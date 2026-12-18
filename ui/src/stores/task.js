/**
 * 任务 store：SSE 事件流 + 当前任务状态 + 内嵌浏览器可见性。
 *
 * 三条约束：
 *  1. SSE 只推不改 —— 收到的都是内核的事实，这里只做累积与派生；
 *  2. 任务结束后要刷新聚合数据（记录、历史、档案统计都变了）；
 *  3. **内嵌浏览器不再常驻**：只在"登录/验证需要人介入"或"用户点了主页链接"时展开，
 *     用完可收起（见 docs/ui.md §2 与 §5）。
 */

import { computed, markRaw, reactive, toRaw } from "vue";
import { conn, get, post } from "./http";
import { notify } from "./ui";
import {
  data, refreshAuthors, refreshMedia, refreshRecordFilters, refreshRecords, refreshRuns,
} from "./data";

// health：内核的登录态/账号变了会主动推一条（外壳同步 cookie 后触发），
// 界面靠它自动翻转登录状态，不必等用户去点什么。
const KINDS = ["log", "state", "progress", "step", "stats", "download", "task", "ask",
               "health", "bye", "notice"];

/**
 * 日志批量刷新间隔（毫秒）与内存上限（条）。
 *
 * 采集高峰时内核每秒能推几十条 log：逐条 push 进响应式数组，会让每一份挂着的
 * LogStream（任务抽屉与停靠面板可能同时两份）都重算一遍过滤、并重渲染末尾
 * 400 行。攒一小会儿整批推，渲染次数降一个数量级，界面感知不到差别。
 * 上限只影响内存里留多少条，与 LogStream 的渲染上限是两件事。
 */
const LOG_FLUSH_MS = 120;
const LOG_LIMIT = 2000;

// 一条下载收尾后在"下载中"面板上多留多久。见 scheduleSlotCleanup。
const SLOT_LINGER_MS = 2500;

/**
 * 断线重连的退避节奏（毫秒）。
 *
 * EventSource 自带的重连只认**同一个 URL**；内核重启后端口会变（源码态每次
 * 随机），旧 URL 永远连不上，界面就永久停在「内核未连接」，只能重启窗口。
 * 所以这里自己退避重试：重问一次地址（由 session.js 注入的探测函数负责）
 * 再重建 EventSource。
 */
const RECONNECT_DELAYS = [1000, 2000, 4000, 8000, 15000];
const RECONNECT_MAX_ATTEMPTS = 20;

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
   * 「加入主页清单 / 检测更新 / 单个主播采集」会走这条路：忙的时候不拒绝，
   * 排进内核的待跑队列（见 app/api_context.TaskRunner）。
   * 界面必须把它显示出来 —— 排队最难受的就是"点完半天没反应"。
   */
  queued: [],
  /**
   * 被用户停止的那次任务（断点续传，见 docs/data-layer.md §3.3）。
   *
   * `task` end 事件带 `status: "cancelled"` 时置上 `{run_id, label}` ——
   * 它是"这条停了、可以继续"在界面上的唯一凭据：走带条转 stopped 态
   * （TaskBar.vue）、记录页出「继续下载」都读它。自然跑完 / 失败 /
   * 老内核（end 事件不带 status）一律是 null。
   * 「知道了」只清这个本地字段，不清库（R10）：SSE 重放或刷新后会再现。
   */
  stoppedRun: null,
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
let logBuffer = [];
let logTimer = null;
let slotTimers = new Map();
let reconnectTimer = null;
let reconnectAttempt = 0;
/** 下载进度事件合并：内核每写一块（64KB）就推一条 download progress，
 *  高速下载时一秒上百条；TaskDetailPanels 的进度条按 10Hz 刷新已经足够顺滑，
 *  先按槽位累加、每 100ms 统一写一次响应式 `task.slots`，主线程不再被
 *  每块一次的组件重渲染打断。 */
const SLOT_FLUSH_MS = 100;
const slotPending = new Map();
let slotFlushTimer = 0;

function flushSlotProgress() {
  slotFlushTimer = 0;
  if (!slotPending.size) return;
  for (const [slot, delta] of slotPending) {
    const current = task.slots[slot];
    if (current) current.done += delta;
  }
  slotPending.clear();
}

function queueSlotProgress(slot, delta) {
  if (!delta) return;
  slotPending.set(slot, (slotPending.get(slot) || 0) + delta);
  if (!slotFlushTimer) slotFlushTimer = setTimeout(flushSlotProgress, SLOT_FLUSH_MS);
}

function resetSlotProgress() {
  slotPending.clear();
  if (slotFlushTimer) {
    clearTimeout(slotFlushTimer);
    slotFlushTimer = 0;
  }
}
/** 由 session.js 注入的"重新问一次内核地址"探针（避免两个 store 互相 import）。 */
let reconnectProbe = null;

// ---------------------------------------------------------------- 事件流

export function bindEvents() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (source) source.close();
  const token = conn.value.token ? `?token=${conn.value.token}` : "";
  source = new EventSource(`${conn.value.base}/api/events${token}`);

  source.onopen = () => {
    session_.connected = true;
    session_.connecting = false;
    reconnectAttempt = 0;
  };
  source.onerror = () => {
    // EventSource 自己会重连，但只重连同一个 URL；换过端口就永远连不上，
    // 所以这里补一层"重问地址 + 重建流"的退避重试。
    session_.connected = false;
    scheduleReconnect();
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

/** 由 session.js 注入"重问一次内核地址并探活"的实现。 */
export function bindReconnect(probe) {
  reconnectProbe = probe;
}

/** 重连放弃后由 session.js 在窗口重新聚焦时调：复位计数并立刻再试。 */
export function resetReconnect() {
  if (session_.connected) return;
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  reconnectAttempt = 0;
  scheduleReconnect();
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  if (reconnectAttempt >= RECONNECT_MAX_ATTEMPTS) {
    // 到顶放弃：内核彻底没了之后继续每 15 秒戳一次没有意义，还把后台定时器
    // 永远挂着。窗口重新聚焦时由 session.js 调 resetReconnect() 复位再试。
    return;
  }
  const delay = RECONNECT_DELAYS[Math.min(reconnectAttempt, RECONNECT_DELAYS.length - 1)];
  reconnectAttempt += 1;
  reconnectTimer = setTimeout(async () => {
    reconnectTimer = null;
    if (reconnectProbe) {
      try {
        await reconnectProbe();
      } catch {
        /* 内核还没回来，按下一档退避继续试 */
      }
    }
    bindEvents();
  }, delay);
}

/**
 * 日志先入缓冲、按间隔整批推进响应式数组（见 LOG_FLUSH_MS）。
 * 行本身用 markRaw 包一层：日志只读不写，没必要让 Vue 给每条都建深层代理。
 */
function queueLog(entry) {
  logBuffer.push(markRaw(entry));
  if (logTimer) return;
  logTimer = setTimeout(flushLogs, LOG_FLUSH_MS);
}

function flushLogs() {
  logTimer = null;
  if (!logBuffer.length) return;
  const batch = logBuffer;
  logBuffer = [];
  for (let i = 0; i < batch.length; i += 1) task.logs.push(batch[i]);
  const overflow = task.logs.length - LOG_LIMIT;
  if (overflow > 0) task.logs.splice(0, overflow);
}

/** 由 session.js 注入，避免两个 store 互相 import。 */
let session_ = { connected: false, connecting: true };
export function bindSession(target) {
  session_ = target;
}

/**
 * 槽位收尾后在界面上多留一会儿，再自己消失。
 *
 * `slot` 是下载池的固定编号，两秒半之内一定被下一条复用，所以删除必须认对象
 * 不认下标：定时器照着下标删，就会把刚接上活的那一行整个抹掉（表现是"下载中"
 * 面板里这一条忽然不见了，进度还在跑，等它自己收尾才又冒出来）。同理，同一槽位
 * 开新下载时要把上一轮的定时器撤掉，不然它会悬在那里等一个已经不存在的行。
 *
 * **认对象必须穿过代理**：`task.slots` 是 `reactive`，写进去的原对象读回来是
 * Vue 的 Proxy，而 `Proxy !== 原对象`。之前是直接拿读回来的那一格跟 entry 比，
 * 判据恒假 → 收尾的那一行永远删不掉（真机表现：任务早跑完了，"下载中"里四条
 * 绿条一直挂着，日志与库都是 completed）。所以比的是 `toRaw` 脱过代理的那一层。
 */
function sameSlotEntry(slot, entry) {
  const current = task.slots[slot];
  return current !== undefined && toRaw(current) === toRaw(entry);
}

function scheduleSlotCleanup(slot, entry) {
  clearSlotTimer(slot);
  slotTimers.set(slot, setTimeout(() => {
    slotTimers.delete(slot);
    if (sameSlotEntry(slot, entry)) delete task.slots[slot];
  }, SLOT_LINGER_MS));
}

function clearSlotTimer(slot) {
  const timer = slotTimers.get(slot);
  if (timer) {
    clearTimeout(timer);
    slotTimers.delete(slot);
  }
}

function clearAllSlotTimers() {
  for (const timer of slotTimers.values()) clearTimeout(timer);
  slotTimers.clear();
}

function handleEvent(kind, payload) {
  if (kind === "log") {
    // 入缓冲整批推（见 queueLog）：采集高峰时逐条推会让日志面板反复重渲染
    queueLog({
      id: payload.id,
      ts: new Date((payload.ts || 0) * 1000).toTimeString().slice(0, 8),
      level: payload.level || "info",
      text: payload.message || "",
    });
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
      clearSlotTimer(slot);
      slotPending.delete(slot);
      task.slots[slot] = {
        title: payload.title, size: payload.size || 0, done: 0, ok: null, error: "",
      };
    } else if (payload.phase === "progress") {
      bytesWindow += payload.delta || 0;
      queueSlotProgress(slot, payload.delta || 0);
    } else if (payload.phase === "finish") {
      slotPending.delete(slot);
      const entry = {
        title: payload.title, size: payload.size || 0, done: payload.size || 0,
        ok: payload.ok, skipped: payload.skipped, error: payload.error || "",
      };
      task.slots[slot] = entry;
      scheduleSlotCleanup(slot, entry);
    }
    return;
  }

  if (kind === "task") {
    if (payload.phase === "queued") {
      // 排队：内核收下了，但要等当前任务收尾才轮到它
      const item = {
        task_id: payload.task_id,
        name: payload.name || "",
        label: payload.label || "任务",
      };
      if (!task.queued.some((queued) => queued.task_id === item.task_id)) {
        task.queued.push(item);
      }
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
      resetSlotProgress();
      clearAllSlotTimers();
      task.slots = {};
      task.progress = { completed: 0, total: 0, message: "" };
      task.step = { completed: 0, total: 0, message: "" };
      // 新任务开跑，上一次的"已停止"身份就此过期：续跑正是靠这条 begin
      // 把走带条从 stopped 态接回运行态（resumeTask 之后走的也是这条路）
      task.stoppedRun = null;
      // 轮到它了，从排队表里摘掉（按 task_id 摘，可能同时排着好几项）
      task.queued = task.queued.filter((item) => item.task_id !== payload.task_id);
      return;
    }
    if (payload.phase === "end") {
      task.running = false;
      // 断点续传：end 事件带 status 时（内核 _outcome_extra，老内核不带这个键）
      // 要分清"用户停止"与"自然跑完"——前者进度还在，该给一个继续的入口。
      // state=stopped 事件随后把 detail 写成"进度已保留，可以继续"（见 state 分支）。
      if (payload.status === "cancelled") {
        task.stoppedRun = {
          run_id: payload.resume?.run_id ?? null,
          label: payload.label || task.label,
        };
        task.state = "stopped";
        notify(true, `${payload.label || "任务"}已停止`, "进度已保留，可以继续");
      } else {
        task.stoppedRun = null;
        task.state = payload.ok ? "finished" : "failed";
        task.detail = payload.error || "";
        notify(payload.ok, `${payload.label || "任务"}${payload.ok ? "已完成" : "失败"}`,
               payload.error || "");
      }
      // 任务结束后聚合数据都变了，一次性刷新
      refreshRecords();
      refreshRuns();
      refreshAuthors();
      refreshSystemInfo();
      // 媒体库也要跟着变：它只在进页面时拉过一次，任务结束时不刷的话，
      // 用户停在媒体库时新下的作品不会出现，得切走再切回来。
      // 带 patch 的话会覆盖用户当前选的类型档，所以这里空调用（沿用现状）。
      refreshMedia();
      refreshRecordFilters();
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

export async function startTask(mode, url = "", label = "") {
  const result = await post("/api/tasks", { mode, url, label });
  if (!result.ok) {
    notify(false, "无法启动", result.error || "");
    return result;
  }
  if (result.duplicate) {
    // 内核按"同一个目标"去重（主播按 sec_uid、作品按 id，见 app/api/app.queue_key），
    // 文案不能写"同一位主播"：单条作品、合集、收藏都会走到这里。
    notify(true, "已在队列中",
           `「${result.label || "这个目标"}」正在执行或等待执行，不会重复加入`);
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

/**
 * 继续一条被停止的任务（断点续传，POST /api/tasks/resume）。
 *
 * 两个入口共用这一个动作：走带条 stopped 态的「继续」与记录页详情列的
 * 「继续下载」。四道校验（id 合法 / 行存在 / 已停止 / 类型可续）都在内核
 * （`ApiApp.resume_task`），界面不自带词表 —— 忙或校验不过时内核回准话，
 * 这里只负责翻译成一条通知（与 startTask 的"无法启动"同一套路）。
 *
 * 提交成功不等于开始跑：home 忙时可排队（`queued`），界面上一次都不该
 * 自行推进"运行中"——那会把正在跑的那个任务顶掉（同 startTask 的注释）。
 * 真正开跑后由 task begin 事件接管，它顺手把 stoppedRun 清掉。
 */
export async function resumeTask(runId) {
  const target = Number(runId);
  // run_id 由内核在 end 事件里带上（status=cancelled 才有）；缺失说明契约
  // 被破坏，别把一个缺 id 的请求发出去——给一句准话，由调用方原样返回
  if (!Number.isInteger(target) || target <= 0) {
    const error = "这条任务没有可继续的记录";
    notify(false, "无法继续", error);
    return { ok: false, error };
  }
  const result = await post("/api/tasks/resume", { run_id: target });
  if (!result.ok) {
    notify(false, "无法继续", result.error || "");
    return result;
  }
  if (result.duplicate) {
    notify(true, "已在队列中",
           `「${result.label || "这个目标"}」正在执行或等待执行，不会重复加入`);
    return result;
  }
  if (result.queued) {
    notify(true, "已排入队列", `「${result.label || "任务"}」会在当前任务结束后自动开始`);
    return result;
  }
  // 受理（非排队）：照 startTask 的样子把界面乐观推进"运行中"——第一个
  // progress 常常比这次 POST 的响应先到，不推进就会闪一下"没反应"。
  // stoppedRun 在这里就清掉：begin 事件要过几毫秒才到，那之前条子若还挂着
  // stopped 变体，会出现"已在跑却显示已停止"的窗口（begin 里也清，双保险）。
  task.running = true;
  task.stoppedRun = null;
  task.label = result.label || "";
  task.elapsed = 0;
  startedAt = Date.now();
  return result;
}

/**
 * 走带条 stopped 态的「知道了」：只清本地 stoppedRun，不清库（R10）。
 *
 * SSE 重放或刷新之后 stopped 态会再现 —— 这是已知且接受的：内核不记
 * "用户看过这条提示"，要记就得加一张已读表，不值当（见方案 §7-R10）。
 */
export function dismissStoppedRun() {
  task.stoppedRun = null;
}

export function answerAsk(text) {
  const key = task.ask?.key;
  task.ask = null;
  if (key) post("/api/tasks/answer", { key, text });
}

export function clearLogs() {
  task.logs.splice(0, task.logs.length);
  logBuffer = [];          // 还没推出去的也一并丢掉，否则清空后又会冒出来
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
 * 走带条的高度（单根 44 / 上下两根 56）跟着它变，停靠面板的底边也读它。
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
 * 走带条要不要上下两根（也就是要不要加高）。
 *
 * AppShell 的 dockBottom 和 TaskBar 的高度必须读**同一个**值：两处各判一次，
 * 停靠面板的底边就会和条子差一截，原生视图盖住条子是没法用 z-index 救的。
 */
export const taskbarTall = computed(() => batchRow.value && !progressOnly.value);

/**
 * 走带条整条要不要收起来（AppShell 读它，见 §6）。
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
