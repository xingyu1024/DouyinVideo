# -*- coding: utf-8 -*-
"""前端 store 源码守卫：把「重连放弃后用户有路回来」这类关键行为钉住。

为什么需要它：stores/task.js 的重连、stores/session.js 的聚焦复位都在
Electron 主进程之外，纯 Python 套件只能读源码断言。真跑行为的部分归
test_ui_e2e（需要图形环境），这里守的是**结构性前提**——重建 UI 或重构
store 时，如果断线放弃这条路被写丢，CI 能立刻指出来，而不是等真机时才发现
界面永久停在「内核未连接」。

运行：.venv/Scripts/python.exe tests/test_stores.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.testkit import check, finish, section  # noqa: E402

TASK_JS = (ROOT / "ui" / "src" / "stores" / "task.js").read_text(encoding="utf-8")
SESSION_JS = (ROOT / "ui" / "src" / "stores" / "session.js").read_text(encoding="utf-8")
API_JS = (ROOT / "ui" / "src" / "api.js").read_text(encoding="utf-8")
TASK_BAR_VUE = (ROOT / "ui" / "src" / "components" / "TaskBar.vue").read_text(
    encoding="utf-8"
)
AUTHOR_LIST_VUE = (ROOT / "ui" / "src" / "views" / "AuthorListView.vue").read_text(
    encoding="utf-8"
)
LOG_STREAM_VUE = (ROOT / "ui" / "src" / "components" / "LogStream.vue").read_text(
    encoding="utf-8"
)
MAIN_JS = (ROOT / "ui" / "electron" / "main.js").read_text(encoding="utf-8")
COOKIE_BRIDGE_JS = (ROOT / "ui" / "electron" / "cookie-bridge.js").read_text(
    encoding="utf-8"
)
PREVIEW_VUE = (ROOT / "ui" / "src" / "components" / "MediaPreview.vue").read_text(
    encoding="utf-8"
)
HOME_VUE = (ROOT / "ui" / "src" / "views" / "HomeView.vue").read_text(encoding="utf-8")
AUTHOR_ADD_VUE = (ROOT / "ui" / "src" / "components" / "AuthorAddDialog.vue").read_text(
    encoding="utf-8"
)
QUEUE_HINT_VUE = (ROOT / "ui" / "src" / "components" / "QueueHint.vue").read_text(
    encoding="utf-8"
)
ICONS_JS = (ROOT / "ui" / "src" / "icons.js").read_text(encoding="utf-8")
UI_SRC = ROOT / "ui" / "src"


def scenario_reconnect_guard() -> None:
    """断线重连必须有「到顶放弃」与「聚焦复位再试」两条路。"""
    section("[1] SSE 重连：放弃上限与聚焦复位")
    check("task.js 定义了重连上限（RECONNECT_MAX_ATTEMPTS）",
          "RECONNECT_MAX_ATTEMPTS" in TASK_JS)
    check("scheduleReconnect 检查上限后退出",
          bool(re.search(r"function scheduleReconnect\(\)[\s\S]{0,200}"
                         r"RECONNECT_MAX_ATTEMPTS", TASK_JS)))
    check("task.js 导出 resetReconnect", "export function resetReconnect" in TASK_JS)
    check("session.js 引入 resetReconnect", "resetReconnect" in SESSION_JS)
    check("session.js 在窗口 focus 时触发复位重试",
          bool(re.search(r"addEventListener\(\s*[\"']focus[\"']", SESSION_JS)))
    check("resetReconnect 在连接健康时不触发重连",
          bool(re.search(r"export function resetReconnect\(\)\s*\{[^}]*"
                         r"if \(session_\.connected\) return;", TASK_JS)))


def scenario_log_buffer() -> None:
    """日志批量入队 + markRaw 的两条既有约定也不能丢。"""
    section("[2] 日志批量入队与 markRaw")
    check("日志缓冲有批量间隔（LOG_FLUSH_MS）", "LOG_FLUSH_MS" in TASK_JS)
    check("日志行用 markRaw 包裹（避免深层响应式代理）",
          bool(re.search(r"logBuffer\.push\(markRaw\(entry\)\)", TASK_JS)))
    check("清空日志时连缓冲一起清", bool(re.search(
        r"export function clearLogs\(\)\s*\{[\s\S]*?logBuffer = \[\]", TASK_JS)))


def scenario_author_collect_queue() -> None:
    """行内「采集这一位」必须能在有任务运行时排进队列，而不是被前端挡住。"""
    section("[3] 主页清单：单个主播采集可排队")
    check("collect 不再因 task.running 提前返回",
          not re.search(
              r"async function collect\(row\)[\s\S]{0,180}?if \(task\.running\) return;",
              AUTHOR_LIST_VUE,
          ))
    check("行内采集按钮不再随任务运行禁用",
          not re.search(r'"row-collect"\s*,\s*task\.running', AUTHOR_LIST_VUE))
    check("排队任务带主播昵称标签",
          "采集 ${row.nickname" in AUTHOR_LIST_VUE)


def scenario_home_queue_reuses_batch_progress() -> None:
    """排队主播复用任务条已有的整批进度，不再维护第二套右侧计数。"""
    section("[4] 主页清单：排队主播复用整批进度")
    check("task.js 不再维护独立的 authorQueue",
          "authorQueue" not in TASK_JS)
    check("api.js 不再导出 authorQueueProgress",
          "authorQueueProgress" not in API_JS)
    check("TaskBar 不再渲染待采集专用块",
          "taskbar-author-queue" not in TASK_BAR_VUE
          and "待采集" not in TASK_BAR_VUE)
    check("TaskBar 继续复用标准整批进度锚点",
          'data-test="taskbar-batch"' in TASK_BAR_VUE
          and "batchRow" in TASK_BAR_VUE)
    check("queued 事件保存任务 name",
          "name: payload.name" in TASK_JS)
    check("queued 事件按 task_id 去重，避免 SSE 重放重复计数",
          bool(re.search(
              r"!task\.queued\.some\(\(queued\) => queued\.task_id === item\.task_id\)",
              TASK_JS,
          )))
    check("startTask 遇到 duplicate 只提示、不启动也不排队",
          bool(re.search(
              r"if \(result\.duplicate\) \{[\s\S]{0,220}?"
              r"return result;[\s\S]{0,80}?\}\s*"
              r"if \(result\.queued\)",
              TASK_JS,
          )))
    check("当前跑 home 时通用角标不重复列 home",
          bool(re.search(
              r'item\.name === "home" && task\.mode === "home"',
              TASK_BAR_VUE,
          ))
          and "visibleQueued.length" in TASK_BAR_VUE)


def scenario_slot_cleanup_identity() -> None:
    """下载槽位的延时清理必须认条目身份，不能照下标删。

    `slot` 是下载池的固定编号，一列下载完 2.5 秒内就会被下一条复用。原来的写法是
    `setTimeout(() => delete task.slots[slot], 2500)`：上一轮的定时器会把正在下载的
    新一轮整行抹掉，界面表现是"下载中"里这一条忽然不见了、进度还在跑，等它自己收尾
    才回来。这类错在真实下载里几乎必现，但看不见日志，只能靠源码钉住。

    **判据必须穿过 Vue 代理**（2026-10-17 真机发现）：`task.slots` 是 `reactive`，
    写进去的原对象读回来是 Proxy，`Proxy !== 原对象`。当初这里写的是
    `task.slots[slot] === entry`，看着像"认对象"，实际恒假 —— 收尾那一行永远删不掉
    （任务跑完六分钟，"下载中"还挂着四条绿条）。**这条守卫当时是绿的，说明源码级
    字符串断言拦不住语义错的判据**：真行为由 ui_e2e 的"滞留 2.5 秒后退场"那条盯。
    """
    section("[5] 下载槽位：延时清理按条目身份删")
    check("收尾时把这一轮的条目存下来", re.search(
        r"const entry = \{[\s\S]{0,200}?\};\s*task\.slots\[slot\] = entry;", TASK_JS))
    check("比较前先脱掉 Vue 代理（裸 === 恒假，收尾的行永远删不掉）",
          "toRaw(current) === toRaw(entry)" in TASK_JS)
    check("不再直接拿读回来的槽位与原对象比（Proxy !== raw）",
          "task.slots[slot] === entry" not in TASK_JS)
    check("删除前先确认还是同一个条目（照下标删会抹掉正在下载的新一轮）",
          bool(re.search(r"if \(sameSlotEntry\(slot, entry\)\) delete task\.slots\[slot\];",
                         TASK_JS)))
    check("不再有照下标直接删的裸定时器",
          "setTimeout(() => { delete task.slots[slot]; }" not in TASK_JS)
    check("同一槽位开新一轮时撤掉上一轮的定时器",
          bool(re.search(r'if \(payload\.phase === "start"\) \{\s*clearSlotTimer\(slot\);',
                         TASK_JS)))
    check("新定时器登记在册，撤得掉",
          "slotTimers.set(slot, setTimeout(" in TASK_JS
          and "slotTimers.delete(slot);" in TASK_JS)
    check("任务 begin 清场时一并撤掉所有槽位定时器（否则留着悬空的定时器）",
          bool(re.search(r"clearAllSlotTimers\(\);\s*task\.slots = \{\};", TASK_JS)))
    check("滞留时长有命名常量，不散落 2500",
          "const SLOT_LINGER_MS = 2500;" in TASK_JS
          and "}, SLOT_LINGER_MS));" in TASK_JS)


def scenario_log_follow_last_row() -> None:
    """日志贴底跟随要盯末行身份：行数在窗口填满后不再变化。

    shown 只保留末尾 RENDER_LIMIT（400）行。一旦填满，每来一条新行就挤掉最老的一条，
    `shown.length` 从此恒定；原来的 `watch(() => shown.value.length)` 于是再也不触发 ——
    跑长批次时日志面板停在半屏不动，正是最需要看着它动的场景。
    """
    section("[6] 日志面板：贴底跟随盯末行，不盯长度")
    check("定义了末行派生值",
          "const lastRow = computed(() => shown.value[shown.value.length - 1] || null);"
          in LOG_STREAM_VUE)
    check("watch 的对象是 lastRow",
          bool(re.search(r"watch\(\s*lastRow,", LOG_STREAM_VUE)))
    check("不再 watch shown.value.length（填满窗口后它恒等，跟随会失效）",
          "() => shown.value.length" not in LOG_STREAM_VUE)


def scenario_cookie_push_lands_after_success() -> None:
    """外壳推 cookie：内核确认收到之后才落地指纹。

    kernelApi 在内核还没就绪时返回 null（注释指着"下次触发再来"），而原来的顺序是
    先写 cookieSignature 再 POST —— 那句话当场作废：下一次 pushCookies 看见指纹相同
    直接 return，这一份登录态要等浏览器里的 cookie 自己再变一次才有机会补上。表现是
    "刚登录完界面还显示未登录"，且 null 这条路一行日志都没有，查也无从查起。
    """
    section("[7] Cookie 桥：推成功之后才落地指纹")
    match = re.search(r"async function pushCookies\(reason\) \{([\s\S]*?)\n  \}\n",
                      COOKIE_BRIDGE_JS)
    check("找得到 pushCookies", match is not None)
    if not match:
        return
    body = match.group(1)
    order = [
        body.find("const signature = signatureOf(cookies);"),
        body.find('if (signature === cookieSignature) return;'),
        body.find('const result = await kernelApi("/api/cookies/import"'),
        body.find("if (!result) {"),
        body.find("if (!result.ok)"),
        body.find("cookieSignature = signature;"),
    ]
    check("读指纹 → 比对 → 发请求 → 判失败 → 才落地，顺序不能乱",
          all(i >= 0 for i in order) and order == sorted(order), str(order))
    check("内核没就绪（null）这条有日志，不再是静默失败",
          bool(re.search(r"if \(!result\) \{\s*log\(", body)))
    check("清空浏览器那一路仍然手动作废指纹（作废才有机会重推）",
          "function resetSignature()" in COOKIE_BRIDGE_JS
          and bool(re.search(r'cookieBridge\.resetSignature\(\);\s*'
                             r'await cookieBridge\.pushCookies\("cleared"\);', MAIN_JS)))


def scenario_preview_undecodable() -> None:
    """预览必须能识别「有音无画」：容器读得完、尺寸也有，但一帧都解不出来。

    ByteVC2（`bvc2`）就是这样：不报错、`error` 不触发、`videoWidth` 正常，
    用户听到声音看到黑屏。老判据只看 `videoWidth == 0` 与 `error.code == 4`，
    对这类流一枪不放 —— 必须靠"播放后一帧都没来"来兜。
    """
    section("[8] 预览兜底：有音无画也要说清")
    check("用 requestVideoFrameCallback 判真实出帧",
          "requestVideoFrameCallback" in PREVIEW_VUE)
    check("判定窗口是命名常量（不散落 1500）",
          "const FRAME_PROBE_MS = 1500;" in PREVIEW_VUE)
    check("playing 时才开始探（挂载即探会把还没解码的正常视频误判）",
          '@playing="onVideoPlaying"' in PREVIEW_VUE)
    check("换条记录与关窗都要撤探针（不留悬空定时器）",
          PREVIEW_VUE.count("clearFrameProbe()") >= 3
          and "clearFrameProbe();" in PREVIEW_VUE)
    check("提示文案说清是编码问题、且不只提 HEVC",
          "内置播放器解不了" in PREVIEW_VUE and "ByteVC2" in PREVIEW_VUE)


def scenario_shared_queue_hint() -> None:
    """两页的「事前排队预告」必须是同一份，事后通知与任务条角标不许被顺手改掉。

    排队反馈有三层：点之前的预告、点之后的绿色 toast、任务条「排队 N」角标。
    原先第二、三层已经统一，第一层却分了三处写：主页没有、清单弹窗一条常驻灰字、
    行内按钮把同一件事藏进 hover tooltip。这条守卫只钉第一层，同时确认另两层没被
    「统一」到一起去 —— 尤其 D81 那个「当前跑 home 时角标不重复列 home」的特例。
    """
    section("[9] 排队：事前预告单源，事后回执与角标不动")

    hint_text = "已有任务在跑，这一趟会排进队列，当前任务结束后自动开始"
    check("共享组件里定义了唯一一份事前文案",
          "QUEUE_HINT_TEXT" in QUEUE_HINT_VUE and hint_text in QUEUE_HINT_VUE)
    # 全文搜：三处宿主里但凡有人再抄一句，这里立刻不只是 1。
    copies = [
        p.relative_to(UI_SRC).as_posix()
        for p in list(UI_SRC.rglob("*.vue")) + list(UI_SRC.rglob("*.js"))
        if "已有任务在跑" in p.read_text(encoding="utf-8")
    ]
    check("全站只有一份「已有任务在跑」（不在宿主里各抄一句）",
          copies == ["components/QueueHint.vue"], str(copies))

    for label, text, anchor in (
        ("主页发射台", HOME_VUE, "home-queue-hint"),
        ("加入主播弹窗", AUTHOR_ADD_VUE, "author-add-queued"),
        ("主页清单", AUTHOR_LIST_VUE, "authors-queue-hint"),
    ):
        check(f"{label}挂的是共享组件、且按 task.running 收放",
              '<QueueHint v-if="task.running"' in text
              and f'data-test="{anchor}"' in text)

    check("共享提示复用全局 .field-hint，没有第二份字段版式",
          'class="field-hint"' in QUEUE_HINT_VUE
          and ".field-hint {" not in QUEUE_HINT_VUE)
    check("行内采集/检查的 tooltip 不再兼职报排队（第二套皮已撤）",
          "已有任务在跑" not in AUTHOR_LIST_VUE
          and "排入采集队列" not in AUTHOR_LIST_VUE
          and "排进检查队列" not in AUTHOR_LIST_VUE)
    check("图标表里登记了 time（否则队列时钟会静默回退成 info）",
          "time: TimeOutline" in ICONS_JS)

    # 锚点不许删：探针/e2e 全靠它们定位，文案改了也不能动。
    check("既有锚点一个没少",
          'data-test="home-start"' in HOME_VUE
          and 'data-test="home-recognized"' in HOME_VUE
          and 'data-test="author-add-queued"' in AUTHOR_ADD_VUE
          and '"row-collect"' in AUTHOR_LIST_VUE
          and '"row-check"' in AUTHOR_LIST_VUE)
    check("事后绿色回执仍在 startTask / resumeTask 两处",
          TASK_JS.count('notify(true, "已排入队列"') == 2)
    check("任务条角标与 D81 特例原样保留",
          'data-test="taskbar-queued"' in TASK_BAR_VUE
          and 'item.name === "home" && task.mode === "home"' in TASK_BAR_VUE)


def scenario_mode_labels_single_source() -> None:
    """任务模式的中文名只许有一份来源：内核经 bootstrap 下发，界面只读（D142）。

    历史形态是三份表（core 一份、`app/api` 一份、`RecordsView` 手抄一份），
    同一趟任务在任务条、接口回执、记录页可以叫三个名字，而 `refresh` 谁都没登记。
    这条守卫只看界面这一侧：词表必须来自 `data.modes`，不允许在 `.vue` / `.js`
    里再出现一份 key→中文名的映射。
    """
    section("[10] 记录页的「类型」列读内核词表，不另抄一份")
    data_js = (UI_SRC / "stores" / "data.js").read_text(encoding="utf-8")
    records_vue = (UI_SRC / "views" / "RecordsView.vue").read_text(encoding="utf-8")
    check("data.js 提供 taskTypeLabel() 且以 data.modes 为准",
          "export function taskTypeLabel" in data_js and "data.modes" in data_js)
    check("bootstrap 把 modes 收进 data",
          "data.modes = result.modes" in SESSION_JS)
    check("记录页用 taskTypeLabel() 渲染类型列",
          records_vue.count("taskTypeLabel(") >= 2)
    check("记录页不再自带 TYPE_LABELS 词表",
          "TYPE_LABELS" not in records_vue)
    # 反向：任何**跟任务历史有关**的 .vue / .js 里出现「mode key → 中文名」的
    # 形状都算又抄了一份。判据挂在这两个词上，因为它们才是"任务模式"这件事的
    # 入口：读 `task_type` 或读 `data.modes`。
    # `utils/recognize.js` 刻意不算：那里的 `KIND_LABEL` 是**链接类型**的名字
    # （「整页主页」/「作品合集」——回答"你粘的是什么链接"），与"这一趟跑的
    # 是什么任务"是两张表，键名撞了但语义不同。
    mode_keys = ("home", "like", "collection", "favorite", "my_like",
                 "authors", "batch", "author", "refresh")
    pattern = re.compile(
        r"\b(?:" + "|".join(mode_keys) + r")\s*:\s*\"[一-鿿]"
    )
    task_sources = [
        p for p in list(UI_SRC.rglob("*.js")) + list(UI_SRC.rglob("*.vue"))
        if "task_type" in p.read_text(encoding="utf-8")
        or "data.modes" in p.read_text(encoding="utf-8")
    ]
    offenders = [
        p.relative_to(UI_SRC).as_posix()
        for p in task_sources
        if pattern.search(p.read_text(encoding="utf-8"))
    ]
    check("跟任务历史有关的界面代码里没有第二份 key→中文名 词表",
          offenders == [], str(offenders))


if __name__ == "__main__":
    print("=" * 60)
    print("前端 store 源码守卫（不依赖 node 与 Electron）")
    print("=" * 60)
    scenario_reconnect_guard()
    scenario_log_buffer()
    scenario_slot_cleanup_identity()
    scenario_log_follow_last_row()
    scenario_cookie_push_lands_after_success()
    scenario_author_collect_queue()
    scenario_home_queue_reuses_batch_progress()
    scenario_preview_undecodable()
    scenario_shared_queue_hint()
    scenario_mode_labels_single_source()
    finish()
