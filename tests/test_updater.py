# -*- coding: utf-8 -*-
"""自动更新判定测试：ui/electron/updater.js（打包设计稿 M5）。

规则很薄：**安装版能自我更新，portable / 只读目录那两种只提示**。
理由不是做不到，而是那两种形态都不该让程序在后台改写自己所在的目录
（portable 的整份目录就是数据根，见决策记录 D35）。

自我更新也不是"发现新版就闷头下"：`autoDownload` 一律 false，安装版走 confirm ——
界面弹出确认框，用户点「立即更新」才调 `startUpdateDownload()`，下载途中有进度、
可以取消，下完再问要不要重启。这一段（进度归一化与去重、取消退回确认屏、
CancellationToken 接线）在【8】里逐条验，界面那头的接线在【9】。

主进程代码不在 Python 进程里，所以按项目惯例用 node 跑被测模块：纯函数走
`node -e` 一次一个调用；带事件的 `attachUpdater()` 走一段临时 harness，
把假的 autoUpdater / dialog / app / CancellationToken 注进去，再按脚本喂事件、
收回调记录 —— 真机上那条链路（electron-updater 发事件 → 我们决定说不说、说什么）
因此不需要联网、也不需要真装一个旧版本就能验。

运行： .venv/Scripts/python.exe tests/test_updater.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "ui" / "electron" / "updater.js"
MAIN_JS = (ROOT / "ui" / "electron" / "main.js").read_text(encoding="utf-8")
PRELOAD_JS = (ROOT / "ui" / "electron" / "preload.js").read_text(encoding="utf-8")
DESKTOP_JS = (ROOT / "ui" / "src" / "utils" / "desktop.js").read_text(encoding="utf-8")
SETTINGS_VUE = (ROOT / "ui" / "src" / "views" / "SettingsView.vue").read_text(encoding="utf-8")
MEMORY_JS = (ROOT / "ui" / "src" / "composables" / "useMemoryMetrics.js").read_text(
    encoding="utf-8"
)
UPDATE_STORE_JS = (ROOT / "ui" / "src" / "stores" / "update.js").read_text(encoding="utf-8")
UPDATE_DIALOG_VUE = (ROOT / "ui" / "src" / "components" / "UpdateDialog.vue").read_text(encoding="utf-8")
APP_SHELL_VUE = (ROOT / "ui" / "src" / "layouts" / "AppShell.vue").read_text(encoding="utf-8")
APP_VUE = (ROOT / "ui" / "src" / "App.vue").read_text(encoding="utf-8")
UPDATER_JS = MODULE.read_text(encoding="utf-8")

sys.path.insert(0, str(ROOT))

from tests.testkit import check, section, summary, unavailable, unwrap_volta  # noqa: E402

# PATH 上的 node 可能是 Volta 的转发器，某些 `-e` 脚本会被静默吞掉（见 testkit.unwrap_volta）。
NODE = unwrap_volta(shutil.which("node") or "")


def call(fn: str, arg):
    """调 updater.js 的纯函数；arg 传 JSON 可序列化的值（数组按多参数展开）。"""
    script = (
        "const m=require(process.argv[1]);"
        "const a=JSON.parse(process.argv[3]);"
        "const r=m[process.argv[2]](...(Array.isArray(a)?a:[a]));"
        "process.stdout.write(JSON.stringify(r)===undefined?'null':JSON.stringify(r));"
    )
    proc = subprocess.run(
        [NODE, "-e", script, str(MODULE), fn, json.dumps(arg)],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout or "null")


HARNESS = r"""
// `node -e <code> A B` 里 A 落在 argv[1]（-e 没有脚本名占位），
// 被 require 进来的 harness 沿用同一个 argv，所以这里是 [1] 模块、[2] 场景。
const { EventEmitter } = require("node:events");
const up = require(process.argv[1]);
const s = JSON.parse(process.argv[2]);

let tokenInstance = null;

class FakeToken {
  constructor() {
    this.cancelled = false;
    tokenInstance = this;
  }
  cancel() {
    this.cancelled = true;
    order.push("token-cancel");
    // 真 electron-updater 取消时是把 downloadUpdate 的 promise reject 掉，
    // 这里照抄，才能验到"取消不算下载失败"那条分支。
    if (fake._rejectDownload) {
      const reject = fake._rejectDownload;
      fake._rejectDownload = null;
      reject(new Error("cancelled"));
    }
  }
}

class FakeUpdater extends EventEmitter {
  constructor() { super(); this.calls = []; }
  setFeedURL(o) { this.calls.push(["setFeedURL", o]); }
  checkForUpdates() { this.calls.push(["checkForUpdates"]); return Promise.resolve(); }
  quitAndInstall(...a) { this.calls.push(["quitAndInstall", a]); }
  downloadUpdate(token) {
    this.calls.push(["downloadUpdate", token instanceof FakeToken ? "token" : String(token)]);
    return new Promise((resolve, reject) => {
      // 真 CancellationToken 也是这样：进来就先看一眼有没有已经被取消，
      // 否则"点了更新又立刻反悔"会让下载白跑一趟。
      if (token && token.cancelled) { reject(new Error("cancelled")); return; }
      this._resolveDownload = resolve;
      this._rejectDownload = reject;
      if (s.downloadFails) {
        this._rejectDownload = null;
        reject(new Error(s.downloadFails));
      } else if (s.downloadResolves) {
        this._rejectDownload = null;
        resolve(["C:\\fake\\DouyinVideo.exe"]);
      }
    });
  }
}

const fake = new FakeUpdater();
const logs = [];
const notes = [];
const dialogs = [];
const quits = [];
const events = [];
const order = [];

const dialog = s.noDialog ? null : {
  showMessageBox: (opts) => {
    dialogs.push(opts);
    return Promise.resolve({ response: s.dialogResponse === undefined ? 0 : s.dialogResponse });
  },
};
const app = s.noApp ? null : { quit: () => quits.push("quit") };
const prepareQuit = async () => {
  order.push("prepare-start");
  await new Promise((resolve) => setTimeout(resolve, s.prepareDelay || 10));
  order.push("prepare-done");
  if (s.prepareThrows) throw new Error(s.prepareThrows);
};

const returned = up.attachUpdater({
  mode: s.mode,
  currentVersion: s.currentVersion,
  hint: s.hint,
  resourcesPath: s.resourcesPath === undefined ? "" : s.resourcesPath,
  env: s.env || {},
  log: (...a) => logs.push(a.join(" ")),
  note: (m, l) => notes.push([m, l]),
  dialog,
  app,
  autoUpdater: fake,
  shouldDialog: () => s.suppressDialog !== true,
  uiHandlesUpdate: s.uiHandlesUpdate === true,
  onEvent: (event) => events.push(event),
  prepareQuit,
});

for (const e of (s.events || [])) fake.emit(e.name, e.payload);
const originalQuitAndInstall = fake.quitAndInstall.bind(fake);
fake.quitAndInstall = (...args) => {
  order.push("quitAndInstall");
  return originalQuitAndInstall(...args);
};

// 下载与安装是"用户点一下才发生"的，所以按场景显式触发，不混进事件流。
let downloadResult = "none";
if (s.startDownload) {
  const handle = up.startUpdateDownload(
    s.bareUpdater ? {} : fake,
    { CancellationToken: FakeToken, log: (...a) => logs.push(a.join(" ")) }
  );
  order.push("startDownload");
  handle.promise.then(
    (value) => { downloadResult = value && value.cancelled ? "cancelled" : "done"; },
    (error) => { downloadResult = `rejected:${error.message}`; }
  );
  if (s.cancelDownload) handle.cancel();
  // 下载中途取消：等 downloadUpdate 真的挂上去之后再点，才是界面上那条路
  if (s.cancelAfter) setTimeout(() => handle.cancel(), s.cancelAfter);
}
if (s.installNow) {
  order.push("installNow");
  up.installUpdateAndQuit(fake, { prepareQuit, log: (...a) => logs.push(a.join(" ")) });
}

// update-downloaded 走的是 dialog Promise + prepareQuit，等一拍才看得全
const settle = Math.max(
  (s.events || []).some((e) => e.name === "update-downloaded")
    ? Math.max(450, (s.prepareDelay || 10) + 200) : 0,
  s.startDownload || s.installNow ? (s.prepareDelay || 10) + 200 : 0,
  10
);
setTimeout(() => {
  process.stdout.write(JSON.stringify({
    returned: returned === fake ? "updater" : (returned === null ? "null" : "other"),
    autoDownload: fake.autoDownload === true,
    autoInstallOnAppQuit: fake.autoInstallOnAppQuit === true,
    calls: fake.calls,
    logs,
    notes,
    dialogs,
    quits,
    events,
    order,
    downloadResult,
    tokenCancelled: tokenInstance ? tokenInstance.cancelled === true : null,
  }));
}, settle);
"""


def run(scenario: dict) -> dict:
    """在 node 里跑一次 attachUpdater 场景，拿回调记录。"""
    proc = subprocess.run(
        [NODE, "-e", f"require({json.dumps(str(HARNESS_PATH))})", str(MODULE),
         json.dumps(scenario)],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:400]}")
    return json.loads(proc.stdout)


def _export(name: str):
    """读模块导出的常量（对外契约：文件名、环境变量名都在这一类里）。"""
    script = ("const m=require(process.argv[1]);"
              "process.stdout.write(JSON.stringify(m[process.argv[2]]));")
    proc = subprocess.run([NODE, "-e", script, str(MODULE), name],
                          capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"node 报错：{proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout)


# ============================================================ 形态判定

# builder-util-runtime 对任何 404 都喷这一大段（实测 1.0.3 安装版检查更新的报错）：
# 硬编码一句"请检查你的 authentication token"，后面还拖整个响应头。本项目根本没发 token。
NOT_FOUND_SAMPLE = (
    '404 Not Found\nmethod: GET url: https://github.com/xingyu1024/DouyinVideo/releases.atom\n\n'
    'Please double check that your authentication token is correct. Due to security reasons, '
    'actual status maybe not reported, but 404.\n\n'
    'Headers: {"cache-control": "no-cache", "content-type": "text/plain; charset=utf-8", '
    '"server": "github.com", "x-frame-options": "deny"}'
)
ETIMEDOUT_SAMPLE = "connect ETIMEDOUT 20.205.243.166:443"


def test_describe_update_error():
    section("【7】describeUpdateError()：报错只给人话，原文留给日志")

    def clean(raw):
        """分类结果：不许带原文片段，且必须是中文短句。"""
        text = call("describeUpdateError", raw)
        for leak in ("Headers", "authentication", "releases.atom", "https://",
                     "cache-control", "url:", "method:"):
            check(f"结果不含原文片段 {leak}", leak not in text, text)
        check("结果是中文", any("\u4e00" <= c <= "\u9fff" for c in text), text)
        check("结果短到能塞进设置页一行", len(text) <= 60, f"{len(text)}：{text}")
        return text

    not_found = clean(NOT_FOUND_SAMPLE)
    check("404 说清是'找不到更新源'，并保留 404 这个数字",
          "404" in not_found and ("未找到" in not_found or "未公开" in not_found), not_found)
    check("404 归因指向'仓库未公开或没有 Release'，不是照抄那句 authentication token",
          "公开" in not_found or "Release" in not_found, not_found)

    no_ver = clean("No published versions on GitHub")
    check("仓库公开但没发过版本，说的是'还没有已发布的版本'",
          "发布" in no_ver and "404" not in no_ver, no_ver)

    for raw in (ETIMEDOUT_SAMPLE, "read ECONNRESET", "getaddrinfo ENOTFOUND github.com",
                "request timed out", "Client request aborted"):
        net = clean(raw)
        check(f"网络类（{raw[:20]}）归到'连不上更新源'", "网络" in net or "连不上" in net, net)

    cert = clean("unable to verify the first certificate")
    check("证书类单独归，别混进网络（话术完全不同）", "证书" in cert, cert)

    parse = clean("Cannot parse latest.yml: missing close tag")
    check("解析类归到'内容无法解析'", "无法解析" in parse, parse)

    other = clean("HTTP request failed, statusCode: 403, https://github.com/x/y/releases.atom")
    check("其它 HTTP 状态保留状态码但不带 URL", "403" in other and "https://" not in other, other)

    dl = clean("New version 1.0.4 has 'download_url' but no file")
    check("下载类归到'下载失败'", "下载" in dl, dl)

    empty = clean("")
    check("空消息也有兜底话术", "更新" in empty and "日志" in empty, empty)
    weird = clean("SOMETHING_WEIRD_XYZ 0x80070005 at foo.bar.js:1:1")
    check("认不出的一律兜底，绝不回显原文",
          "XYZ" not in weird and "0x80070005" not in weird and "foo.bar" not in weird, weird)
    check("兜底话术指路日志", "日志" in weird, weird)
    check("非字符串输入不炸", call("describeUpdateError", None) == empty)


def test_decide_mode():
    section("【1】decideMode()：三种形态")
    dev = call("decideMode", {"isPackaged": False, "dataRootSource": "installed"})
    check("源码态不查（哪怕数据根像安装版）", dev["mode"] == "off", str(dev))

    devflag = call("decideMode", {"isPackaged": True, "devMode": True,
                                  "dataRootSource": "installed"})
    check("DY_DEV=1 一律不查（electron-updater 在未打包的 Electron 上会直接抛）",
          devflag["mode"] == "off", str(devflag))

    installed = call("decideMode", {"isPackaged": True, "dataRootSource": "installed"})
    check("安装版自我更新", installed["mode"] == "installed", str(installed))

    portable = call("decideMode", {"isPackaged": True, "dataRootSource": "portable"})
    check("portable 只报信", portable["mode"] == "notify", str(portable))

    fallback = call("decideMode", {"isPackaged": True, "dataRootSource": "fallback"})
    check("目录不可写回落那档也只报信（装不回只读位置）", fallback["mode"] == "notify",
          str(fallback))

    check("portable 的提示指向'重新下载整份替换'",
          "zip" in portable["hint"], portable["hint"])
    check("fallback 的提示指向'挪到可写目录/用安装包'，不照抄 portable 的话",
          "可写" in fallback["hint"], fallback["hint"])
    check("两种报信形态的话术必须不同（说错比不说更糟）",
          portable["hint"] != fallback["hint"])
    check("安装版形态没有报信话术", installed["hint"] and "重启" in installed["hint"],
          installed["hint"])


def test_compare_versions():
    section("【2】compareVersions()：只服务提示，不当下载侧权威")
    cases = [
        (["1.0.0", "1.0.0"], 0),
        (["1.0.1", "1.0.0"], 1),
        (["1.0.0", "1.0.1"], -1),
        (["1.1.0", "1.0.9"], 1),
        (["2.0.0", "10.0.0"], -1),        # 按数值不是按字符串：字典序会反过来
        (["v1.0.1", "1.0.0"], 1),         # 带 v 前缀照样认
        (["1.0", "1.0.0"], 0),            # 缺省段补 0
        (["1.0.0-beta", "1.0.0"], 0),     # 非数字段读成 0：宁可不提示也不抛
        (["", "1.0.0"], -1),
        (["1.0.0", ""], 1),
    ]
    for arg, want in cases:
        got = call("compareVersions", arg)
        check(f"compareVersions({arg[0]!r}, {arg[1]!r}) == {want}", got == want, str(got))


def test_update_source(tmp: Path):
    section("【3】updateSourcePresent()：没配更新源就安静着")
    res = tmp / "resources"
    res.mkdir(parents=True)
    check("resources 里没有 app-update.yml → 视为无源",
          call("updateSourcePresent", str(res)) is False)
    (res / "app-update.yml").write_text("provider: generic\n", encoding="utf-8")
    check("builder 落了 app-update.yml → 认",
          call("updateSourcePresent", str(res)) is True)
    check("找的文件名就是 electron-builder 写死的那个（对不上永远判成无源）",
          _export("UPDATE_CONFIG_FILE") == "app-update.yml", _export("UPDATE_CONFIG_FILE"))
    check("resourcesPath 为空（源码态）不抛，直接 false",
          call("updateSourcePresent", "") is False)
    check("路径根本不存在也不抛", call("updateSourcePresent", str(tmp / "nope")) is False)
    check("离线自建源的环境变量名是对外契约（文档/探针都写它）",
          _export("FEED_ENV") == "DY_UPDATE_FEED", _export("FEED_ENV"))


def test_plan_for():
    section("【4】planFor()：说什么 / 动不动手")
    off = call("planFor", {"mode": "off", "currentVersion": "1.0.0",
                           "latestVersion": "9.9.9", "hasFeed": True})
    check("off 一律不吭声", off["action"] == "none", str(off))

    weird = call("planFor", {"mode": "wat", "currentVersion": "1.0.0",
                             "latestVersion": "1.0.1", "hasFeed": True})
    check("未知形态不吭声，也不炸", weird["action"] == "none", str(weird))

    nosrc = call("planFor", {"mode": "installed", "currentVersion": "1.0.0"})
    check("无源无版本 → 跳过检查", nosrc["action"] == "none" and "更新源" in nosrc["why"],
          str(nosrc))

    noversion = call("planFor", {"mode": "installed", "currentVersion": "1.0.0",
                                 "hasFeed": True})
    check("有源但远端没给版本 → 不吭声", noversion["action"] == "none", str(noversion))

    same = call("planFor", {"mode": "installed", "currentVersion": "1.0.0",
                            "latestVersion": "1.0.0", "hasFeed": True})
    check("版本相同不提示", same["action"] == "none", str(same))

    older = call("planFor", {"mode": "notify", "currentVersion": "1.0.2",
                             "latestVersion": "1.0.1", "hasFeed": True})
    check("远端比本地旧也不提示（回滚不由更新器管）", older["action"] == "none", str(older))

    notify = call("planFor", {"mode": "notify", "currentVersion": "1.0.0",
                              "latestVersion": "1.0.1", "hasFeed": True, "hint": "换整份目录。"})
    check("notify 形态有新版本就提示", notify["action"] == "notify", str(notify))
    check("notify 绝不自动下载", notify["autoDownload"] is False, str(notify))
    check("提示里带上远端与本地版本号", "1.0.1" in notify["message"] and "1.0.0" in notify["message"],
          notify["message"])
    check("提示里带上形态给出的做法（hint 原样进话术）", "换整份目录。" in notify["message"],
          notify["message"])

    install = call("planFor", {"mode": "installed", "currentVersion": "1.0.0",
                               "latestVersion": "1.0.1", "hasFeed": True, "hint": "重启即装。"})
    check("安装版有新版本 → 先问一句（confirm），不是直接下载",
          install["action"] == "confirm", str(install))
    check("安装版也不许自动下载（用户没说「要」之前一个字节都不下）",
          install["autoDownload"] is False, str(install))
    check("confirm 的标题与话术和 notify 一致（区别只在动手方式）",
          install["title"] == "发现新版本" and "1.0.1" in install["message"],
          str(install))
    check("形态给出的做法照旧进话术", "重启即装。" in install["message"], str(install))


# ============================================================ 事件链路


def test_attach():
    section("【5】attachUpdater()：假 updater 喂真事件，看它做什么")
    with tempfile.TemporaryDirectory() as raw:
        res = Path(raw) / "resources"
        res.mkdir()
        (res / "app-update.yml").write_text("provider: generic\n", encoding="utf-8")
        res = str(res)

        off = run({"mode": "off", "currentVersion": "1.0.0"})
        check("off 不返回 updater（源码态一个模块都不碰）", off["returned"] == "null", str(off))
        check("off 留一行原因在日志里，不是静默", any("跳过" in m for m in off["logs"]),
              str(off["logs"]))
        check("源码态不写内核笔记（那时内核根本还没起）", off["notes"] == [], str(off["notes"]))

        noinst = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": ""})
        check("没有更新源 → 拿到 updater 但绝不查（不喷网络错误）",
              noinst["returned"] == "updater" and noinst["calls"] == [], str(noinst["calls"]))

        feed = run({"mode": "notify", "currentVersion": "1.0.0",
                    "env": {"DY_UPDATE_FEED": "http://127.0.0.1:8123/"}})
        urls = [c for c in feed["calls"] if c[0] == "setFeedURL"]
        check("DY_UPDATE_FEED 会改指自建源（离线验证与内网发布都靠它）",
              len(urls) == 1 and urls[0][1]["url"] == "http://127.0.0.1:8123/", str(feed["calls"]))
        check("自建源走 generic provider，不是 github",
              urls and urls[0][1]["provider"] == "generic", str(urls))

        installed = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res})
        check("安装版 autoDownload 也是关的（下载由用户点「立即更新」触发）",
              installed["autoDownload"] is False)
        notify = run({"mode": "notify", "currentVersion": "1.0.0", "resourcesPath": res})
        check("报信形态 autoDownload 关", notify["autoDownload"] is False)
        check("两种形态都不许退出时偷偷装",
              installed["autoInstallOnAppQuit"] is False
              and notify["autoInstallOnAppQuit"] is False)

        got = run({"mode": "notify", "currentVersion": "1.0.0", "hint": "换整份目录。",
                   "resourcesPath": res,
                   "events": [{"name": "update-available", "payload": {"version": "1.0.1"}}]})
        check("notify 有新版本 → 弹一个'知道了'对话框",
              len(got["dialogs"]) == 1 and got["dialogs"][0]["buttons"] == ["知道了"],
              str(got["dialogs"]))
        check("同时写进内核日志（排查时只看一处）",
              len(got["notes"]) == 1 and got["notes"][0][1] == "info", str(got["notes"]))
        check("notify 事件上报 available 与新版版本号",
              any(e.get("state") == "available" and e.get("version") == "1.0.1"
                  for e in got["events"]),
              str(got["events"]))
        check("notify 就算弹了框也不会顺手装",
              all(c[0] != "quitAndInstall" for c in got["calls"]), str(got["calls"]))

        quiet = run({"mode": "notify", "currentVersion": "1.0.0", "hint": "换整份目录。",
                     "resourcesPath": res, "suppressDialog": True,
                     "events": [{"name": "update-available", "payload": {"version": "1.0.1"}}]})
        check("手动检查时抑制便携版原生弹框，但仍上报 available 事件",
              quiet["dialogs"] == []
              and any(e.get("state") == "available" for e in quiet["events"]),
              str(quiet))

        older = run({"mode": "notify", "currentVersion": "1.0.5", "resourcesPath": res,
                     "events": [{"name": "update-available", "payload": {"version": "1.0.1"}}]})
        check("远端更旧 → 一个框都不弹", older["dialogs"] == [], str(older["dialogs"]))
        check("远端更旧仍留一行统一日志（不然像根本没查过）",
              len(older["notes"]) == 1 and "已是最新" in older["notes"][0][0], str(older["notes"]))

        inst_avail = run({"mode": "installed", "currentVersion": "1.0.0",
                          "hint": "重启即装。", "resourcesPath": res,
                          "events": [{"name": "update-available",
                                       "payload": {"version": "1.0.1"}}]})
        check("安装版在 available 阶段不弹原生框（确认交给界面那个更新弹框）",
              inst_avail["dialogs"] == [], str(inst_avail["dialogs"]))
        check("安装版 available 留且只留一行统一日志",
              len(inst_avail["notes"]) == 1, str(inst_avail["notes"]))
        check("available 事件带上 confirm，界面据此决定显示「立即更新」而不是提示文字",
              any(e.get("state") == "available" and e.get("action") == "confirm"
                  for e in inst_avail["events"]),
              str(inst_avail["events"]))
        check("available 事件带上标题与话术，界面不必自己再拼一遍",
              any(e.get("title") == "发现新版本" and "1.0.1" in e.get("message", "")
                  for e in inst_avail["events"]),
              str(inst_avail["events"]))
        check("光发现新版一个字节都没下（autoDownload 关，也没人调 downloadUpdate）",
              all(c[0] != "downloadUpdate" for c in inst_avail["calls"]),
              str(inst_avail["calls"]))

        noinfo = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                      "events": [{"name": "update-not-available",
                                   "payload": {"version": "1.0.0"}}]})
        check("已最新：不弹框", noinfo["dialogs"] == [], str(noinfo["dialogs"]))
        check("已最新仍留一行统一日志（不然'怎么不提示我'查不到）",
              len(noinfo["notes"]) == 1 and "已是最新" in noinfo["notes"][0][0],
              str(noinfo["notes"]))

        # 下面这一组是**兜底**路径：界面没接管更新（uiHandlesUpdate=false）时，
        # 主进程仍然要能把"重启安装"这句话说到人面前。
        dl = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                  "events": [{"name": "update-downloaded", "payload": {"version": "1.0.1"}}]})
        check("界面没接管时，下载完成兜底弹'立即重启 / 稍后'",
              len(dl["dialogs"]) == 1 and dl["dialogs"][0]["buttons"][0] == "立即重启",
              str(dl["dialogs"]))
        check("选立即重启 → 不再先 app.quit 抢跑 electron-updater",
              dl["quits"] == [], str(dl["quits"]))
        check("先等内核清理完成，再调用 quitAndInstall",
              dl["order"] == ["prepare-start", "prepare-done", "quitAndInstall"],
              str(dl["order"]))
        check("内核清理完成后确实启动了安装器",
              any(c[0] == "quitAndInstall" for c in dl["calls"]), str(dl["calls"]))
        check("重启安装前把消息写进内核日志",
              len(dl["notes"]) == 1, str(dl["notes"]))

        ui_dl = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                     "uiHandlesUpdate": True,
                     "events": [{"name": "update-downloaded", "payload": {"version": "1.0.1"}}]})
        check("界面接管后不再弹原生重启框（两个'立即重启'会让人不知道点哪个）",
              ui_dl["dialogs"] == [], str(ui_dl["dialogs"]))
        check("界面接管后主进程也不自作主张装（等界面点）",
              all(c[0] != "quitAndInstall" for c in ui_dl["calls"]), str(ui_dl["calls"]))
        check("但 downloaded 事件照样推给界面，进度条能收尾到 100%",
              any(e.get("state") == "downloaded" and e.get("version") == "1.0.1"
                  for e in ui_dl["events"]),
              str(ui_dl["events"]))

        later = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                     "dialogResponse": 1,
                     "events": [{"name": "update-downloaded",
                                  "payload": {"version": "1.0.1"}}]})
        check("选'稍后'就不许动程序",
              later["quits"] == [] and not any(c[0] == "quitAndInstall" for c in later["calls"]),
              str(later))

        nodlg = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                     "noDialog": True,
                     "events": [{"name": "update-downloaded",
                                  "payload": {"version": "1.0.1"}}]})
        check("dialog 不可用时下载完成只是不吭声，不炸",
              nodlg["returned"] == "updater" and nodlg["quits"] == [], str(nodlg))

        nokv = run({"mode": "notify", "currentVersion": "1.0.0", "resourcesPath": res,
                    "noDialog": True, "noApp": True,
                    "events": [{"name": "update-available", "payload": {}}]})
        check("事件 payload 缺 version 也不炸（electron-updater 各版本字段不一）",
              nokv["returned"] == "updater", str(nokv))

        err = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                   "events": [{"name": "error", "payload": {"message": ETIMEDOUT_SAMPLE}}]})
        check("更新报错原文照旧写日志、标成忽略",
              any("忽略" in m and ETIMEDOUT_SAMPLE in m for m in err["logs"]), str(err["logs"]))
        check("更新报错不弹框", err["dialogs"] == [], str(err["dialogs"]))
        check("更新报错要进统一日志且是 warn（静默失败最难查）",
              len(err["notes"]) == 1 and err["notes"][0][1] == "warn", str(err["notes"]))
        check("统一日志里留的是原文，不是分类后的话（分类完就查不到现场了）",
              ETIMEDOUT_SAMPLE in err["notes"][0][0], str(err["notes"]))
        check("更新报错上报 error 状态",
              any(e.get("state") == "error" for e in err["events"]),
              str(err["events"]))
        check("上报给界面的只有分类后的中文，没有原文",
              any(e.get("state") == "error" and "网络" in e.get("message", "")
                  and ETIMEDOUT_SAMPLE not in e.get("message", "")
                  for e in err["events"]),
              str(err["events"]))
        check("报错不算程序故障：updater 还在、没抛出去",
              err["returned"] == "updater", str(err["returned"]))

        dump = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                    "events": [{"name": "error", "payload": {"message": NOT_FOUND_SAMPLE}}]})
        check("404 那一大段只变成一句人话（不带响应头与 URL）",
              any(e.get("state") == "error" and "Headers" not in e.get("message", "")
                  and "authentication" not in e.get("message", "")
                  and "releases.atom" not in e.get("message", "")
                  and "404" in e.get("message", "")
                  for e in dump["events"]),
              str(dump["events"]))

        checking = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                        "events": [{"name": "checking-for-update", "payload": None}]})
        check("开始检查有一行日志（不然像卡住了）",
              any("检查更新中" in m for m in checking["logs"]), str(checking["logs"]))
        check("中间态不占统一日志（每次启动只留结局那一行）",
              checking["notes"] == [], str(checking["notes"]))
        check("检查开始上报 checking 状态",
              any(e.get("state") == "checking" for e in checking["events"]),
              str(checking["events"]))

        nochange = run({"mode": "installed", "currentVersion": "1.0.0",
                        "resourcesPath": res,
                        "events": [{"name": "update-not-available",
                                     "payload": {"version": "1.0.0"}}]})
        check("已最新上报 latest 状态与版本",
              any(e.get("state") == "latest" and e.get("version") == "1.0.0"
                  for e in nochange["events"]),
              str(nochange["events"]))

        ready = run({"mode": "installed", "currentVersion": "1.0.0",
                     "resourcesPath": res, "noDialog": True,
                     "events": [{"name": "update-downloaded",
                                  "payload": {"version": "1.0.1"}}]})
        check("下载完成上报 downloaded 状态",
              any(e.get("state") == "downloaded" and e.get("version") == "1.0.1"
                  for e in ready["events"]),
              str(ready["events"]))


def test_download_flow():
    section("【8】下载链路：进度、取消、startUpdateDownload()、installUpdateAndQuit()")
    with tempfile.TemporaryDirectory() as raw:
        res = Path(raw) / "resources"
        res.mkdir()
        (res / "app-update.yml").write_text("provider: generic\n", encoding="utf-8")
        res = str(res)
        base = {"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res}

        # ---- 进度：字段要归一化，而且要按整数百分比去重
        prog = run({**base, "events": [
            {"name": "download-progress",
             "payload": {"percent": 12.4, "bytesPerSecond": 1048576.6,
                         "transferred": 1000, "total": 8000}},
        ]})
        got = [e for e in prog["events"] if e.get("state") == "downloading"]
        check("download-progress 会上报 downloading 状态（以前这个事件压根没人听）",
              len(got) == 1, str(prog["events"]))
        check("百分比取整、速度与字节数归一化，界面拿到就能直接画",
              got and got[0]["percent"] == 12 and got[0]["bytesPerSecond"] == 1048577
              and got[0]["transferred"] == 1000 and got[0]["total"] == 8000,
              str(got))
        check("进度不占统一日志（一次下载几百条，日志会被刷没）",
              prog["notes"] == [], str(prog["notes"]))
        check("进度不弹框", prog["dialogs"] == [], str(prog["dialogs"]))

        dedupe = run({**base, "events": [
            {"name": "download-progress", "payload": {"percent": 12.1, "total": 8000}},
            {"name": "download-progress", "payload": {"percent": 12.9, "total": 8000}},
            {"name": "download-progress", "payload": {"percent": 13.0, "total": 8000}},
        ]})
        percents = [e["percent"] for e in dedupe["events"] if e.get("state") == "downloading"]
        check("同一整数百分比只往外发一次（electron-updater 每个数据块都发，直接转发会刷爆渲染进程）",
              percents == [12, 13], str(percents))

        junk = run({**base, "events": [
            {"name": "download-progress", "payload": None},
        ]})
        check("进度 payload 缺失也不炸，按 0 处理",
              [e["percent"] for e in junk["events"] if e.get("state") == "downloading"] == [0],
              str(junk["events"]))

        # ---- 取消：退回"发现新版"那一屏，而不是报错
        cancelled = run({**base, "hint": "重启即装。", "events": [
            {"name": "update-available", "payload": {"version": "1.0.1"}},
            {"name": "download-progress", "payload": {"percent": 40, "total": 8000}},
            {"name": "update-cancelled", "payload": {"version": "1.0.1"}},
        ]})
        states = [e.get("state") for e in cancelled["events"]]
        check("取消后状态退回 available（弹框重新变回「立即更新」那一屏）",
              states[-1] == "available", str(states))
        back = cancelled["events"][-1]
        check("退回时版本、标题、话术都还在（update-cancelled 事件不带 info，得自己记住）",
              back.get("version") == "1.0.1" and back.get("action") == "confirm"
              and "1.0.1" in back.get("message", ""),
              str(back))
        check("取消不算故障：不上报 error，也不写 warn 级统一日志",
              "error" not in states
              and all(level != "warn" for _, level in cancelled["notes"]),
              str(cancelled["notes"]))

        orphan = run({**base, "events": [{"name": "update-cancelled", "payload": None}]})
        check("没头没尾的取消事件也不炸，退回 idle",
              [e.get("state") for e in orphan["events"]] == ["idle"], str(orphan["events"]))

        errcancel = run({**base, "events": [
            {"name": "update-available", "payload": {"version": "1.0.1"}},
            {"name": "error", "payload": {"message": "cancelled"}},
        ]})
        check("electron-updater 把取消当 error 抛回来时，也走取消那条路而不是报错",
              [e.get("state") for e in errcancel["events"]][-1] == "available",
              str(errcancel["events"]))

        # ---- startUpdateDownload()：用户点了「立即更新」才动
        started = run({**base, "startDownload": True, "downloadResolves": True})
        check("startUpdateDownload 真的调了 downloadUpdate",
              any(c[0] == "downloadUpdate" for c in started["calls"]), str(started["calls"]))
        check("调用时带着 CancellationToken（否则「取消下载」这个按钮是假的）",
              any(c[0] == "downloadUpdate" and c[1] == "token" for c in started["calls"]),
              str(started["calls"]))
        check("下载正常结束时 promise 兑现", started["downloadResult"] == "done",
              str(started["downloadResult"]))

        stop = run({**base, "startDownload": True, "cancelDownload": True})
        check("点了更新又立刻反悔：cancel() 把 token 标成已取消",
              stop["tokenCancelled"] is True, str(stop))
        check("反悔发生在下载真正开始之前，也不会白跑一趟",
              stop["downloadResult"] == "cancelled", str(stop["downloadResult"]))

        midway = run({**base, "startDownload": True, "cancelAfter": 30})
        check("下载中途取消：cancel() 走到 token 上", midway["tokenCancelled"] is True,
              str(midway))
        check("中途取消让 promise 以「已取消」收场，不是抛异常（否则界面会弹一个假报错）",
              midway["downloadResult"] == "cancelled", str(midway["downloadResult"]))

        failed = run({**base, "startDownload": True, "downloadFails": "sha512 checksum mismatch"})
        check("下载真失败时 promise 拒绝，让上层去报错",
              failed["downloadResult"].startswith("rejected:"), str(failed["downloadResult"]))

        bare = run({**base, "startDownload": True, "bareUpdater": True})
        check("updater 不具备下载能力时直接拒绝，不去摸 undefined",
              "当前形态不支持下载更新" in bare["downloadResult"], str(bare["downloadResult"]))

        # ---- installUpdateAndQuit()：清理失败也照样装
        boom = run({**base, "installNow": True, "prepareThrows": "内核没退干净",
                    "prepareDelay": 5})
        check("内核清理抛错也继续安装（更新卡死在这一步比多等一会儿更糟）",
              boom["order"] == ["installNow", "prepare-start", "prepare-done", "quitAndInstall"],
              str(boom["order"]))
        check("清理失败会留一行日志说明为什么仍然继续",
              any("仍继续安装" in m for m in boom["logs"]), str(boom["logs"]))


def test_main_wiring():
    section("【6】main.js 接线：什么时候查、拿什么去查")
    check("引了 updater 模块", 'require("./updater")' in MAIN_JS)
    check("形态判定吃的是数据根判定结果（两个模块共用一个真相）",
          "dataRootSource: dataRootInfo" in MAIN_JS)
    check("本地版本取 app.getVersion()，不写死", "currentVersion: app.getVersion()" in MAIN_JS)
    check("decideMode 的 hint 会传进 attachUpdater", "    hint," in MAIN_JS)
    check("没有更新源就整段跳过，不 require electron-updater",
          "if (!feed && !updateSourcePresent(process.resourcesPath))" in MAIN_JS)
    check("源码态先单独短路（否则话术会自相矛盾：'没有更新源（源码态不查更新）'）",
          MAIN_JS.index('if (mode === "off")') < MAIN_JS.index("if (!feed && !updateSourcePresent"))
    check("源码态那条不写内核笔记",
          MAIN_JS.count("kernelNote(message)") == 1, str(MAIN_JS.count("kernelNote(message)")))
    check("窗口建好之后才起更新检查",
          MAIN_JS.index("createBrowserView(win, cdpPort);")
          < MAIN_JS.index("startUpdater();"))
    start_body = MAIN_JS.index("function startUpdater() {")
    check("判定与注入都排在 startUpdater 的 checkForUpdates 之前",
          MAIN_JS.index("attachUpdater({", start_body)
          < MAIN_JS.index(".checkForUpdates()", start_body))
    check("检查是延迟跑的（不跟内核启动抢同一段时间）",
          "UPDATE_CHECK_DELAY" in MAIN_JS and "setTimeout(" in MAIN_JS)
    check("checkForUpdates 的 promise 失败被吞掉",
          ".catch((error) => log(" in MAIN_JS)
    check("手动检查的 catch 不再把原文发给界面（原文只进日志，界面收分类后的话）",
          "message: describeUpdateError(raw)" in MAIN_JS
          and "message: error?.message ? String(error.message) : String(error)," not in MAIN_JS)
    check("note 走的是内核统一日志", "note: kernelNote" in MAIN_JS)
    check("安装版更新前等待内核退出，避免定时器被 app.quit 截断",
          "prepareQuit: () => stopKernel({ wait: true })" in MAIN_JS
          and 'child.once("close", finish)' in MAIN_JS)
    check("主进程暴露更新相关的五个 IPC（读状态 / 检查 / 下载 / 取消 / 装）",
          'ipcMain.handle("app:update-info"' in MAIN_JS
          and 'ipcMain.handle("app:update-check"' in MAIN_JS
          and 'ipcMain.handle("app:update-download"' in MAIN_JS
          and 'ipcMain.handle("app:update-cancel"' in MAIN_JS
          and 'ipcMain.handle("app:update-install"' in MAIN_JS)
    check("源码态 / 无源态的手动检查保留原状态，不误报不可用",
          "if (!updaterInstance) return updateSnapshot();" in MAIN_JS)
    check("更新器模块加载失败才标 unavailable",
          'state: "unavailable"' in MAIN_JS and "if (!updater) {" in MAIN_JS)
    check("手动检查超时、重复点击复用同一个 Promise",
          "manualUpdatePromise" in MAIN_JS and "30000" in MAIN_JS
          and "if (manualUpdatePromise) return manualUpdatePromise;" in MAIN_JS)
    check("只有安装版能就地下载（另两种形态压根不给下载入口）",
          'if (!updaterInstance || updaterMode !== "installed") return updateSnapshot();' in MAIN_JS)
    check("重复点「立即更新」不会起第二次下载",
          "if (activeDownload) return updateSnapshot();" in MAIN_JS)
    check("安装版的更新交互整体交给界面，主进程不再弹原生框",
          'uiHandlesUpdate: mode === "installed"' in MAIN_JS)
    check("状态变化主动推给界面（进度靠轮询画出来是一格一格跳的）",
          'mainWindow.webContents.send("update:event"' in MAIN_JS
          and "function pushUpdaterEvent(" in MAIN_JS)
    check("窗口关掉后推送只是没人听，不把主进程带崩",
          "if (mainWindow && !mainWindow.isDestroyed())" in MAIN_JS)
    check("进度事件不会把「发现新版本 x.y.z」那行字冲掉",
          'if (state === "downloading") {' in MAIN_JS
          and "Object.assign({}, previous, {" in MAIN_JS)
    check("preload 把五个通道与一条订阅都暴露出去，且退订函数拿得回来",
          'updateInfo: () => ipcRenderer.invoke("app:update-info")' in PRELOAD_JS
          and 'checkUpdate: () => ipcRenderer.invoke("app:update-check")' in PRELOAD_JS
          and 'downloadUpdate: () => ipcRenderer.invoke("app:update-download")' in PRELOAD_JS
          and 'cancelUpdate: () => ipcRenderer.invoke("app:update-cancel")' in PRELOAD_JS
          and 'installUpdate: () => ipcRenderer.invoke("app:update-install")' in PRELOAD_JS
          and 'ipcRenderer.removeListener("update:event", listener)' in PRELOAD_JS)
    check("纯浏览器调试时更新接口安全降级",
          "NO_UPDATE_API" in DESKTOP_JS and "export async function updateInfo()" in DESKTOP_JS
          and "export function checkUpdate()" in DESKTOP_JS
          and "export function onUpdateEvent(" in DESKTOP_JS)
    check("浏览器里订阅推送不炸，返回一个能调的空退订函数",
          "if (typeof api?.onUpdateEvent !== \"function\") return () => {};" in DESKTOP_JS)
    check("设置页有检查按钮、状态锚点与安装形态说明",
          'data-test="update-check"' in SETTINGS_VUE
          and 'data-test="update-status"' in SETTINGS_VUE
          and "安装版可就地下载并重启安装" in SETTINGS_VUE
          and "便携版下载整份新包替换" in SETTINGS_VUE)
    check("设置页不再自己存一份更新状态（两个消费方各说各话就是这么来的）",
          "const updater = ref(" not in SETTINGS_VUE
          and "updatePollTimer" not in SETTINGS_VUE
          and "from \"../api\"" in SETTINGS_VUE)
    check("设置页不再写「发现新版，下载中」（下载现在要用户点头）",
          "发现新版，待确认" in SETTINGS_VUE and "发现新版，下载中" not in SETTINGS_VUE)


def test_ui_wiring():
    section("【9】界面接线：store / 弹框 / 侧栏灯")
    check("更新状态收在 stores/update.js 一处，设置页与弹框都读它",
          "export const update = reactive(" in UPDATE_STORE_JS
          and "export { diagnose }" in (ROOT / "ui" / "src" / "api.js").read_text(encoding="utf-8")
          and "from \"./stores/update\"" in (ROOT / "ui" / "src" / "api.js").read_text(encoding="utf-8"))
    check("订阅是幂等的（重复调用不叠监听，否则热更新会一次收到 N 份进度）",
          "if (unsubscribe) return unsubscribe;" in UPDATE_STORE_JS)
    check("手动检查才自动弹框，后台自动检查只点侧栏那颗灯",
          "if (manual && [" in UPDATE_STORE_JS
          and '["available", "downloaded", "downloading"].includes(update.state)' in UPDATE_STORE_JS)
    check("只有 confirm 形态给「立即更新」按钮（notify 形态点了也下不动）",
          'update.mode === "installed" && update.action === "confirm"' in UPDATE_STORE_JS)
    check("下载中不许再发起检查（checking 会把弹框上的版本号冲成空白）",
          '"off", "unavailable", "checking", "downloading"' in UPDATE_STORE_JS)
    check("百分比夹在 0~100 之间，脏值按 0 读（进度条不能画出界）",
          "Math.max(0, Math.min(100," in UPDATE_STORE_JS)
    check("收起弹框和取消下载是两个按钮（关掉只是不看，下载照旧在跑）",
          "export const downloading = computed(" in UPDATE_STORE_JS
          and 'data-test="update-cancel"' in UPDATE_DIALOG_VUE
          and 'data-test="update-later"' in UPDATE_DIALOG_VUE
          and "const closable" not in UPDATE_DIALOG_VUE)
    check("下载中收起之后侧栏那颗灯还在，并且报百分比（唯一的回路）",
          '"downloading"].includes(update.state)' in UPDATE_STORE_JS
          # 只钉"下载中这一支要说得出百分比"，不钉整句文案：图标轨上那颗灯的
          # tooltip 是 P1 才扩写成一句完整说明的，文案还会再改，判据不该跟着抖。
          and "if (downloading.value) return" in APP_SHELL_VUE
          and "${update.percent}%" in APP_SHELL_VUE)
    check("弹框有确认、进度、重启三种主按钮，且各自带 data-test",
          'data-test="update-primary"' in UPDATE_DIALOG_VUE
          and 'data-test="update-cancel"' in UPDATE_DIALOG_VUE
          and 'data-test="update-percent"' in UPDATE_DIALOG_VUE
          and 'data-test="update-modal"' in UPDATE_DIALOG_VUE)
    check("弹框挂在 AppShell 上（不属于任何一页，人在哪都点得到）",
          "<UpdateDialog" in APP_SHELL_VUE
          and 'import("../components/UpdateDialog.vue")' in APP_SHELL_VUE)
    check("侧栏那颗灯只在真有新版时出现，点击才开弹框",
          'v-if="hasNews"' in APP_SHELL_VUE
          and 'data-test="update-chip"' in APP_SHELL_VUE
          and "@click=\"openUpdate\"" in APP_SHELL_VUE)
    check("订阅在应用根上接一次，不随路由切换反复挂",
          "initUpdateChannel()" in APP_VUE)
    check("遮罩计数在弹框开着被卸载时也要还回去（见 stores/ui.js）",
          "pushOverlay()" in UPDATE_DIALOG_VUE and "popOverlay()" in UPDATE_DIALOG_VUE)
    check("CancellationToken 是懒加载的（源码态没装 electron-updater 也不该炸）",
          'TokenCtor = require("electron-updater").CancellationToken;' in UPDATER_JS)


def test_shell_metrics() -> None:
    """T12：进程内存读数只能走外壳桥，且必须"只在诊断页活着时采"。

    `app.getAppMetrics()` 只有主进程拿得到 —— 内核是另一个进程，它看不见渲染进程
    与 GPU 的账（探针那边按 pid 采，产品里此前一片空白）。这条链有四段，任何一段
    断了界面上就是一个空块或一条常驻定时器：

      main.js（读 + KB→字节 + 只认外壳 frame）→ preload（暴露通道）
      → desktop.js（浏览器调试下安全降级）→ SettingsView（3 秒一次、离开就停）
    """
    section("【10】进程内存读数（T12）：外壳桥 + 只在诊断页轮询")

    block = re.search(r'ipcMain\.handle\("app:metrics"[\s\S]{0,900}?\n  \}\);', MAIN_JS)
    check("主进程注册了 app:metrics 这条通道", bool(block))
    check("读的是 app.getAppMetrics()（不从内核绕）",
          bool(block) and "app.getAppMetrics()" in block.group(0))
    check("只认外壳 frame（与 app:info 同一条来源校验）",
          bool(block) and ("isShellFrame(event, win)" in block.group(0)
                           or "shellOnly(event)" in block.group(0)))
    check("KB 换成字节再交给界面（两端口径一致，界面只管格式化）",
          bool(block) and "(memory.workingSetSize || 0) * 1024" in block.group(0))
    check("工作集与峰值都带上（峰值是「跑完不回落」的唯一证据）",
          bool(block) and "peakWorkingSetSize" in block.group(0))

    check("preload 暴露 metrics 通道",
          'metrics: () => ipcRenderer.invoke("app:metrics")' in PRELOAD_JS)
    check("浏览器调试 / 老外壳下安全降级（不抛、给空读数）",
          "NO_METRICS" in DESKTOP_JS
          and "export async function appMetrics()" in DESKTOP_JS
          and 'if (typeof api?.metrics !== "function") return { ...NO_METRICS };' in DESKTOP_JS)

    check("界面 3 秒采一次（命名常量，不散落 3000）",
          "export const MEMORY_POLL_MS = 3000;" in MEMORY_JS
          and "setInterval(pullMemory, MEMORY_POLL_MS)" in MEMORY_JS)
    check("只在「数据与诊断」这一页采（切走就停）",
          'if (value === "diagnostics") startMemory();' in SETTINGS_VUE
          and "else stopMemory();" in SETTINGS_VUE)
    check("卸载时清掉定时器（常驻定时器一个都不留）",
          "onUnmounted(stopMemory)" in SETTINGS_VUE
          and "clearInterval(memoryTimer)" in MEMORY_JS)
    check("读数块有锚点，且没读数时给一句准话而不是空白",
          'data-test="mem-readout"' in SETTINGS_VUE
          and "读不到进程读数" in SETTINGS_VUE)


def main() -> int:
    print("=" * 60)
    print("自动更新判定测试（M5）")
    print("=" * 60)
    if not NODE:
        unavailable("PATH 上没有 node，外壳逻辑属可选验证")
    if not MODULE.is_file():
        unavailable(f"被测模块不存在：{MODULE}")
    # 临时 harness 必须留在仓库内：受限环境里 Node 解析系统临时路径时会
    # lstat 不到用户目录，EPERM 发生在加载测试代码之前，看起来像 updater
    # 自身崩溃。目录仍是 TemporaryDirectory，测试结束自动删除。
    with tempfile.TemporaryDirectory(prefix=".test-updater-", dir=ROOT) as raw:
        global HARNESS_PATH
        HARNESS_PATH = Path(raw) / "harness.js"
        HARNESS_PATH.write_text(HARNESS, encoding="utf-8")
        test_decide_mode()
        test_compare_versions()
        test_update_source(Path(raw) / "u")
        test_plan_for()
        test_attach()
        test_main_wiring()
        test_describe_update_error()
        test_download_flow()
        test_ui_wiring()
        test_shell_metrics()
    return summary()


if __name__ == "__main__":
    sys.exit(main())
