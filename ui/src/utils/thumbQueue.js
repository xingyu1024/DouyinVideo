/**
 * 缩略图生成管线 —— 队列 + 元素池 + 取消令牌 + 超时 + 重试。
 *
 * 这一层只管"怎么把一张封面做出来"，不碰 DOM、不认识格子。谁要图就往
 * `schedule()` 里塞一条任务，做好了通过 `onDone(bitmap)` 交回去；bitmap 的
 * 所有权随之转移给调用方（要么 `putBitmap` 进缓存，要么 `close()`）。
 *
 * 四件事各自封一个数，缺一个都会漏（V2 方案第五条的核心判断）：
 *   ① 队列限**任务数**（并发与首屏短时都封 3，见 `CONCURRENCY` 那段为什么是 3）；
 *   ② 元素池限**同时活着的解码器数**（池 = 并发，用完归还，不再"每格现造现毁"）；
 *   ③ 取消令牌限**已经没价值的任务还能占多久**（三个检查点）；
 *   ④ 超时限**一条不回来的任务占死一个池位**——这条文档没写，但必须有：
 *      文件坏了 / 被搬走时 `loadeddata` 永远不回，没有超时就是一次永久泄漏，
 *      池子空了之后整面墙停在占位符上。
 *
 * **取帧不 seek**，这一点与 V2 第三十七、三十八条不同，是实测改的：seek 是整条
 * 管线里最贵的一笔（下滚 1.68 → 4.27 个核），而且贵得与"往后解了多少帧"无关 ——
 * 封顶 5 秒与封顶 1 秒几乎等价（4.27 / 3.89），说明它是每次 seek 的固定开销。
 * 当初加 seek 是为了绕开"抓出来一墙黑"，那个黑其实不是片头黑帧，是**抓早了**：
 * `loadeddata` 只说"有数据"，那一帧还没交到元素的当前画面上。等一次
 * `requestVideoFrameCallback` 就拿到了与改前 `<video>` 一模一样的画面，一分钱不花。
 *
 * 取帧走 Chromium 原生解码，不引 FFmpeg；结果落成 ImageBitmap，不落盘。
 * 图片格子走同一条路（`<img>` 元素池 + `createImageBitmap(img)`），所以这里
 * 也**不引入 Blob / Object URL**：字节复用交给浏览器的 HTTP 缓存
 * （见 `app/api/handler.py` 的 `/api/media` 缓存头）。
 */

/**
 * 并发上限 3 —— 这一条是按「削峰值」定的，不是按首屏速度定的。
 *
 * 归因跑数（attr_e~g）把地板定在 ~313MB，并说明它跟着**解码这一活动的高水位**走
 * （逐阶段提交：进页 225 → 下滚 342 → 回滚 440 → 预览 447 → 离场 313）。JS 侧
 * 主动 close() 还不掉它，能动的只有"同时在解几路"。再往上就是拿解码器数量换首屏
 * 速度，收益递减、抖动线性涨。
 *
 * 与池容量的耦合（改这里必须记住）：两个池的容量取的是并发上限的较大值，而首屏之后
 * `boost` 归零、跑的是本条这个数。只把 `BOOST_CONCURRENCY` 调小碰不到下滚/回滚那两拍
 * 的峰值，还会把池降到比常规并发还小 —— 抢不到池位的任务会走 `requeue()` 的 250ms
 * 延迟再泵，墙反而更慢。
 */
const CONCURRENCY = 3;
/** 首屏短时并发：本轮与 `CONCURRENCY` 取同一个数，这一档因此是惰性的（留着是为了把
 *  「首屏要不要单独拔高」这件事留给实测回答，而不是顺手删掉一条被验证过的机制）。 */
const BOOST_CONCURRENCY = 3;
/** 池容量必须罩住并发上限，否则抢不到池位的那条要去等 `requeue()` 的 250ms。 */
const POOL_SIZE = Math.max(CONCURRENCY, BOOST_CONCURRENCY);
const T_METADATA = 6000;
/** 单条任务的总闸。分段超时都在它之内，这条兜的是"某个环节压根不回调"。 */
const T_TASK = 12000;

/** 排队中的任务，按 priority 升序（越小越先做）。 */
const queue = [];
/** key → 任务（含已在手上、尚未出结果的）。一条 key 只允许存在一份。 */
const pending = new Map();
let active = 0;
/** 还在等结果的首屏任务数 —— 它决定并发档，归零就退回 CONCURRENCY。 */
let boost = 0;
/**
 * 池已拆掉（媒体库离场收口）—— 这条闸只管「还要不要造新的池位元素」。
 *
 * 为什么必须有：`disposePools()` 收的是 idle 里那些闲着攥内存的，正在解的那几条由自己的
 * `finally` 归还。但「还在跑、却还没走到 acquire」的也算还在手上：它继续往下跑，
 * 看见 `made` 刚被归零，就再造一台，顺带让 `host()` 把宿主重新挂回 body ——
 * 离场那一笔又活了（2026-10-16 e2e 实测：离场仍剩 `<video>` 恰好 3 台 = 池容量）。
 * 并发 4·池 6 时这扇门撞不上：池比并发大，一条任务一开工就拿到元素，
 * 「在跑但没池位」这个状态压根不存在（`requeue` 那句「只可能在任务全部超时不回来时
 * 发生」说的就是它）。把两个数钉成 3 之后池与并发相等，它才第一次露出来。
 */
let poolsDisposed = true;
/** 永久失败的作品 id：第二次失败之后不再自动入队（坏文件不许反复占队列）。 */
const failedIds = new Set();

class ElementPool {
  constructor(size, create, reset) {
    this.idle = [];
    this.made = 0;
    this.size = size;
    this.create = create;
    this.reset = reset;
  }

  /** 池子空着且不满员时才造新的；满了返回 null，由调用方把任务塞回队列。 */
  acquire() {
    // 离场之后（见 `poolsDisposed`）一律不给：返回 null 走的正是"抢不到池位"那条
    // —— 任务 BUSY、由 `requeue` 作废掉，不会再造一台把宿主挂回 body。
    if (poolsDisposed) return null;
    if (this.idle.length) return this.idle.pop();
    if (this.made >= this.size) return null;
    this.made += 1;
    return this.create();
  }

  release(el) {
    // 宿主被摘掉过（离场收口、或探针把池整份端走）时，这台元素已经抽不出帧了：
    // 塞回 idle 等于把一块"画出来全黑"的元素交给下一条任务（见 host() 那段实测）。
    // 直接丢掉并让 made 退一格，下一条 acquire 会造一块在文档里的新元素。
    if (!el.isConnected) {
      this.made = Math.max(0, this.made - 1);
      this.dropScratch(el);
      return;
    }
    this.reset(el);
    this.idle.push(el);
  }

  /** scratch canvas 的位图也在堆外：宽高归零才当场还，不等 GC。 */
  dropScratch(el) {
    const scratch = el.__scratch;
    if (!scratch) return;
    scratch.width = 0;
    scratch.height = 0;
    el.__scratch = null;
  }

  /**
   * 池整份拆掉（媒体库离场时调用）：停解码、断源、**连宿主一起**摘出文档，`made` 归零。
   *
   * 为什么要把宿主一起摘：只清 `idle` 是不够的——离场那一刻还在跑的那几条（沙箱与坏
   * 文件要等 6s 元数据超时才松手）会在拆池**之后**才 `release`。元素还连着文档，
   * `release` 的丢弃分支就不认，于是原样回到 idle：池位一台没少。
   * 摘掉宿主之后它们归还时 `isConnected` 为假，走的才是那条丢弃；`host()` 下次
   * `acquire` 自己重建（二次进入只多等一次造元素）。2026-10-16 实测：不摘宿主时
   * 离场仍剩 `<video>` 3 台、`readyState` 全 0（正是那三条没解出帧的）。
   *
   * **还没走到 acquire 的**不归这儿管 —— 那部分靠 `poolsDisposed` 那道闸（见它的注释）。
   */
  dispose() {
    const idle = [...this.idle];
    this.idle = [];
    this.made = 0;
    for (const el of idle) {
      this.reset(el);
      this.dropScratch(el);
      el.remove();
    }
    if (poolHost) {
      poolHost.remove();
      poolHost = null;
    }
  }
}

/**
 * 池位元素的宿主：**离屏但仍在文档里**。
 *
 * 为什么不能游离：`drawImage(游离的 <video>)` 在 `loadeddata` 那一刻拿不到帧，
 * 画出来是一整块黑（实测：一墙 27 格全黑，而改前挂在 DOM 里的 `<video>` 显示的是
 * 正常画面）。补一次 seek 能"解出来"，但那是每次 1.2 个核的固定开销（实测下滚
 * 1.63 → 4.27 核），拿它来绕开一个挂载问题不值。
 *
 * 不能用 `display:none` / `visibility:hidden`：那样合成器同样不出帧。离屏定位 +
 * 1px 裁剪是这条路唯一被验证过的写法。
 */
let poolHost = null;
function host() {
  if (poolHost && poolHost.isConnected) return poolHost;
  poolHost = document.createElement("div");
  poolHost.setAttribute("aria-hidden", "true");
  poolHost.style.cssText =
    "position:fixed;left:-9999px;top:0;width:1px;height:1px;overflow:hidden;pointer-events:none";
  document.body.appendChild(poolHost);
  return poolHost;
}

/** 归还时把 src 摘掉并 `load()`：否则那台解码器还攥着上一部片子。 */
const videoPool = new ElementPool(POOL_SIZE,
  () => {
    const v = document.createElement("video");
    v.muted = true;
    v.preload = "metadata";
    v.playsInline = true;
    host().appendChild(v);
    return v;
  },
  (v) => {
    v.pause();
    v.removeAttribute("src");
    v.load();
  });

const imgPool = new ElementPool(POOL_SIZE,
  () => {
    const img = new Image();
    host().appendChild(img);
    return img;
  },
  (img) => { img.removeAttribute("src"); });

/** 取消令牌打断等待时用的哨兵：与"真的加载失败"分开，不记失败、不重试。 */
const ABORTED = Symbol("aborted");

/**
 * 等一个事件；同时监听 error，并带超时。先挂监听再动手，否则会漏掉即刻到来的那一次。
 *
 * 传入 token 时把这次等待挂到 `token.abort` 上：`cancel()` 能当场把它叫醒。
 * 以前取消只立个标记，正在等 `loadeddata` 的池位要等满 6 秒超时才松手 ——
 * 快速滚动时三个池位全被已经滚出屏幕的视频占着，眼前那几格反而排队；
 * 离场后马上回来还会因为 active 没减下去而继续等。
 */
function waitFor(el, event, ms, token) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      el.removeEventListener(event, onEvent);
      el.removeEventListener("error", onError);
      clearTimeout(timer);
      if (token && token.abort === abort) token.abort = null;
    };
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(value);
    };
    const onEvent = () => finish(resolve);
    const onError = () => finish(reject, new Error(`${event} 之前先报了 error`));
    const timer = setTimeout(() => {
      finish(reject, new Error(`${event} 超时 ${ms}ms`));
    }, ms);
    const abort = () => finish(reject, ABORTED);
    if (token) {
      if (token.cancelled) {
        abort();
        return;
      }
      token.abort = abort;
    }
    el.addEventListener(event, onEvent);
    el.addEventListener("error", onError);
  });
}

/** cover 裁剪框：等比放大到铺满 w×h，取中间那块源区域（竖幅不许被拉成 16:10）。 */
function coverCrop(sw, sh, tw, th) {
  if (!sw || !sh) return { sx: 0, sy: 0, sw: tw, sh: th };
  const scale = Math.max(tw / sw, th / sh);
  const cw = Math.max(1, Math.min(sw, Math.round(tw / scale)));
  const ch = Math.max(1, Math.min(sh, Math.round(th / scale)));
  return { sx: Math.round((sw - cw) / 2), sy: Math.round((sh - ch) / 2), sw: cw, sh: ch };
}

/**
 * 取帧 → 小位图，走"一块临时 canvas"而不是 `createImageBitmap(el, …, {resizeWidth})`。
 *
 * 这不是口味问题，是实测出来的：库里的作品是 2160×3840，`createImageBitmap` 的
 * resize 档会在**主线程**上把整帧按过滤核缩小九倍，`TaskDuration` 反而比改造前
 * 还高（下滚 2512 → 3781ms）。换成 `drawImage(source, 裁剪框 → 小 canvas)`，
 * 缩放交给合成路径去做，再从这块小 canvas 拷一张 1:1 的位图 —— 拷贝不缩放，
 * 才是这条路上唯一必须发生在主线程上的活。
 *
 * 每个池位配一块自己的 scratch：几条任务同时在跑，共用一块会互相覆盖。
 */
function drawToScratch(source, sw, sh, w, h) {
  const scratch = source.__scratch || (source.__scratch = document.createElement("canvas"));
  const box = coverCrop(sw, sh, w, h);
  scratch.width = w;
  scratch.height = h;
  const ctx = scratch.getContext("2d");
  ctx.clearRect(0, 0, w, h);
  ctx.drawImage(source, box.sx, box.sy, box.sw, box.sh, 0, 0, w, h);
  return scratch;
}

async function blit(source, sw, sh, w, h) {
  return createImageBitmap(drawToScratch(source, sw, sh, w, h));
}

/** 首帧是不是几乎全黑（片头淡入 / 硬件解码还没把画面交出来）。 */
function looksBlank(canvas) {
  try {
    const probe = document.createElement("canvas");
    probe.width = 8;
    probe.height = 8;
    const ctx = probe.getContext("2d");
    ctx.drawImage(canvas, 0, 0, 8, 8);
    const data = ctx.getImageData(0, 0, 8, 8).data;
    let sum = 0;
    for (let i = 0; i < data.length; i += 4) sum += data[i] + data[i + 1] + data[i + 2];
    return sum / (8 * 8 * 3) < 3;
  } catch {
    return false;
  }
}

/** 池子被占满时的回退信号：这条任务要重新排队，但不算失败。 */
const BUSY = { busy: true };

/**
 * 等**真正呈现出来的**那一帧。
 *
 * `loadeddata` 只说"有数据了"，此刻 `drawImage(video)` 抓到的是黑块（实测一整墙
 * 27 格全黑）。`requestVideoFrameCallback` 才是"这一帧已经交到当前画面上了"。
 * 兜一个 250ms 的超时：暂停中的元素只呈现一帧，回调可能永远不来，那时宁可抓
 * 一张可能黑的图，也不要把这条任务白占一个池位。
 */
function nextFrame(v, token, ms = 250) {
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      if (token && token.abort === abort) token.abort = null;
      resolve();
    };
    const abort = () => finish();
    const timer = setTimeout(finish, ms);
    if (token) {
      if (token.cancelled) {
        finish();
        return;
      }
      token.abort = abort;
    }
    if (typeof v.requestVideoFrameCallback === "function") {
      v.requestVideoFrameCallback(finish);
    } else {
      finish();
    }
  });
}

/** 三个取消检查点之外的共同收尾：把元素干净地还回池子。 */
async function fromVideo(src, w, h, token) {
  const v = videoPool.acquire();
  if (!v) return BUSY;
  try {
    v.src = src;
    await waitFor(v, "loadeddata", T_METADATA, token);
    if (token.cancelled) return null;
    // 解码器解不了（例如无硬件 HEVC 解码）：videoWidth 为 0 时别画一张黑图当成功，
    // 抛出去让失败档案记下来，格子上保留类型占位符而不是一块黑板。
    if (!v.videoWidth || !v.videoHeight) {
      throw new Error("视频尺寸为 0，当前环境解不了这个编码");
    }
    await nextFrame(v, token);
    if (token.cancelled) return null;

    let scratch = drawToScratch(v, v.videoWidth, v.videoHeight, w, h);
    // 4K HEVC 硬解初始化比 250ms 慢时，首帧可能还没交到画面（抓出整块黑）。
    // 只有抓到近乎全黑的帧才往后 seek 一小步重取，正常视频不付这笔 seek 开销。
    if (looksBlank(scratch) && Number.isFinite(v.duration) && v.duration > 0.05) {
      try {
        v.currentTime = Math.min(0.1, v.duration / 4);
        await waitFor(v, "seeked", 1200, token);
        if (token.cancelled) return null;
        await nextFrame(v, token);
        if (token.cancelled) return null;
        scratch = drawToScratch(v, v.videoWidth, v.videoHeight, w, h);
      } catch {
        if (token.cancelled) return null;
      }
    }
    return await createImageBitmap(scratch);
  } finally {
    videoPool.release(v);
  }
}

async function fromImage(src, w, h, token) {
  const img = imgPool.acquire();
  if (!img) return BUSY;
  try {
    img.src = src;
    await waitFor(img, "load", T_METADATA, token);
    if (token.cancelled) return null;
    return await blit(img, img.naturalWidth, img.naturalHeight, w, h);
  } finally {
    imgPool.release(img);
  }
}

/** 整条任务的总闸：分段超时都兜不住"某个环节根本不回调"。 */
function withDeadline(task) {
  const work = task.kind === "video"
    ? fromVideo(task.src, task.w, task.h, task.token)
    : fromImage(task.src, task.w, task.h, task.token);
  let fired = false;
  // 超时之后那条活还是会跑完（元素在它的 finally 里归还，池子因此能自愈）。
  // 它要是真做出了一张图，这里当场关掉 —— 已经没人等它了，留着就是白占。
  const guarded = work.then((out) => {
    if (fired && out && typeof out.close === "function") out.close();
    return out;
  });
  return Promise.race([
    guarded,
    new Promise((resolve, reject) => {
      setTimeout(() => {
        fired = true;
        reject(new Error(`单任务超过 ${T_TASK}ms`));
      }, T_TASK);
    }),
  ]);
}

function insertSorted(task) {
  let i = queue.length;
  while (i > 0 && queue[i - 1].priority > task.priority) i -= 1;
  queue.splice(i, 0, task);
}

function limit() {
  return boost > 0 ? BOOST_CONCURRENCY : CONCURRENCY;
}

async function execute(task) {
  // 最多一次重试（V2 第三十四、三十五条）：坏文件试两遍就定性，不再自动入队
  for (let attempt = 0; attempt < 2; attempt += 1) {
    if (task.token.cancelled) {
      task.onDone(null);
      return;
    }
    try {
      const bitmap = await withDeadline(task);
      if (bitmap === BUSY) {
        // 没做出图、也没失败：等元素归还再排一次，别记它的账
        task.busy = true;
        return;
      }
      if (!bitmap) {
        // 走到这儿只有两种可能：被取消、或这个文件此前已定性失败。都不算新的一次失败
        task.onDone(null);
        return;
      }
      if (task.token.cancelled) {
        bitmap.close();
        task.onDone(null);
        return;
      }
      task.onDone(bitmap);
      return;
    } catch (error) {
      // 被取消（或池位被打断）不是失败：立刻收工，别重试、别记失败档案
      if (task.token.cancelled) {
        task.onDone(null);
        return;
      }
      if (attempt === 1) {
        failedIds.add(task.id);
        task.onDone(null);
        return;
      }
    }
  }
}

function settle(task) {
  active -= 1;
  task.running = false;
  if (task.first) boost -= 1;
  pump();
}

/**
 * 池子满了（只可能在一批任务全部超时不回来的时候发生）：塞回队列，
 * 但**延迟再泵**。就地重试会变成热循环 —— 队列里全是抢不到池位的任务，
 * 每轮 pump 都空转一次。等一个"应该有元素归还了"的时间再试。
 */
function requeue(task) {
  active -= 1;
  task.running = false;
  if (poolsDisposed) {
    // 池已经拆掉，再等也不会有元素回来：当场作废。留它在队列里等二次进入，
    // 等于把上一轮的旧地址解给下一面墙（`pending` 里那条也得摘，不然同 key 的
    // 新任务会被 `schedule` 认成"已在队里"而不再排一次）。
    if (pending.get(task.key) === task) pending.delete(task.key);
    if (task.first) boost -= 1;
    task.onDone(null);
    return;
  }
  insertSorted(task);
  setTimeout(pump, 250);
}

function pump() {
  while (active < limit() && queue.length) {
    const task = queue.shift();
    if (pending.get(task.key) !== task) continue;   // 排队期间被取消或换掉了
    task.running = true;
    active += 1;
    // 收尾只走这一条：`onDone` 里是画布操作，它抛了也不能把这一个池位算漏 ——
    // active 少减一次，队列就会在一次异常之后永久地缩掉一格。
    const finish = () => {
      if (task.busy) {
        requeue(task);   // 池位没拿到：`pending` 要留着，否则下面 pump 认不出它
        return;
      }
      if (pending.get(task.key) === task) pending.delete(task.key);
      settle(task);
    };
    execute(task).catch(() => {
      failedIds.add(task.id);
    }).then(finish, finish);
  }
}

/**
 * 要一张封面。`priority` 越小越先做（离视口中心的距离就是这个数）。
 *
 * 同一个 key 只留一条：滚动会反复路过同一批格子，不拦的话一次路过就排一次队。
 * 已经在队里但这次离视口更近了，就改它的优先级并重排 —— 已经在手上的不动，
 * 让它做完（半路掐掉一条 seek 中的任务省不下什么，反而多解一次）。
 */
export function schedule(task) {
  if (failedIds.has(task.id)) {
    task.onDone(null);
    return;
  }
  // 二次进入媒体库：上一次离场把池拆了，这里重新开工就得把闸放回来
  // （`host()` 会重建宿主、`create()` 再造元素，代价只是多等一次造元素）。
  poolsDisposed = false;
  const existing = pending.get(task.key);
  if (existing) {
    if (!existing.running && task.priority < existing.priority) {
      const at = queue.indexOf(existing);
      if (at >= 0) queue.splice(at, 1);
      existing.priority = task.priority;
      insertSorted(existing);
    }
    return;
  }
  const queued = {
    ...task,
    token: { cancelled: false },
    running: false,
    first: Boolean(task.first),
  };
  pending.set(task.key, queued);
  if (queued.first) boost += 1;
  insertSorted(queued);
  pump();
}

/**
 * 撤一条。排队中的直接摘掉；已经在手上的只立令牌，由它自己在
 * metadata / 呈现 / 出图 三个检查点上发现"这格早就不需要了"然后立刻归还。
 */
export function cancel(key) {
  const task = pending.get(key);
  if (!task) return;
  if (!task.running) {
    const at = queue.indexOf(task);
    if (at >= 0) queue.splice(at, 1);
    pending.delete(key);
    if (task.first) boost -= 1;
    return;
  }
  task.token.cancelled = true;
  // 正在等 loadeddata / 首帧的那条：当场叫醒，池位立刻归还（见 waitFor 的说明）
  if (typeof task.token.abort === "function") task.token.abort();
}

/** 队列整份作废（resize / 换档 / 切筛选）：先立令牌，再清空排队的那些。 */
export function cancelAll() {
  for (const task of [...pending.values()]) cancel(task.key);
  queue.length = 0;
}

/** 换数据集后清掉失败档案，否则老 id 的失败会跟着一路走过去。 */
export function forgetFailures() {
  failedIds.clear();
}

/**
 * 离场收口：队列整份作废 + 两个元素池真的拆掉。
 *
 * 为什么要有这一条：池位是常驻的 —— `made` 只增不减，元素挂在一个离屏宿主里
 * 从不离开文档（那是取帧唯一被验证过的写法），于是这一页卸载之后满池解码器
 * 还留在树上，各自攥着堆外缓冲。拆掉不省首屏：`host()` 在下次 acquire 时会
 * 自己重建宿主、`create()` 再造元素，代价只是二次进入时多等一次造元素。
 *
 * `active`/`boost` 在这里不动：还在跑的那几条会自己 `settle()` 把它们减回去，
 * 这里清零反而会让并发档算漏。
 */
export function disposePools() {
  cancelAll();
  poolsDisposed = true;
  videoPool.dispose();
  imgPool.dispose();
}

/** 给探针读的四个数：排队、在手、首屏档、已定性失败的条数。 */
export function queueStats() {
  return {
    queued: queue.length,
    active,
    boost,
    failed: failedIds.size,
    limit: limit(),
  };
}
