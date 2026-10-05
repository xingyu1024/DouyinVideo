# -*- coding: utf-8 -*-
"""自动更新判定测试：ui/electron/updater.js（打包设计稿 M5）。

规则很薄：**安装版能自我更新，portable / 只读目录那两种只提示**。
理由不是做不到，而是那两种形态都不该让程序在后台改写自己所在的目录
（portable 的整份目录就是数据根，见决策记录 D35）。

主进程代码不在 Python 进程里，所以按项目惯例用 node 跑被测模块：纯函数走
`node -e` 一次一个调用；带事件的 `attachUpdater()` 走一段临时 harness，
把假的 autoUpdater / dialog / app 注进去，再按脚本喂事件、收回调记录 ——
真机上那条链路（electron-updater 发事件 → 我们决定说不说、说什么）
因此不需要联网、也不需要真装一个旧版本就能验。

运行： .venv/Scripts/python.exe tools/test_updater.py
"""

from __future__ import annotations

import json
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

NODE = shutil.which("node") or ""

sys.path.insert(0, str(ROOT))

from tools.testkit import check, section, summary, unavailable  # noqa: E402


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

class FakeUpdater extends EventEmitter {
  constructor() { super(); this.calls = []; }
  setFeedURL(o) { this.calls.push(["setFeedURL", o]); }
  checkForUpdates() { this.calls.push(["checkForUpdates"]); return Promise.resolve(); }
  quitAndInstall(...a) { this.calls.push(["quitAndInstall", a]); }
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
  onEvent: (event) => events.push(event),
  prepareQuit,
});

for (const e of (s.events || [])) fake.emit(e.name, e.payload);
const originalQuitAndInstall = fake.quitAndInstall.bind(fake);
fake.quitAndInstall = (...args) => {
  order.push("quitAndInstall");
  return originalQuitAndInstall(...args);
};

// update-downloaded 走的是 dialog Promise + prepareQuit，等一拍才看得全
const settle = (s.events || []).some((e) => e.name === "update-downloaded")
  ? Math.max(450, (s.prepareDelay || 10) + 200)
  : 0;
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
    check("安装版有新版本 → 下载并安装", install["action"] == "install", str(install))
    check("安装版开自动下载", install["autoDownload"] is True, str(install))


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
        check("安装版 autoDownload 开", installed["autoDownload"] is True)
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
        check("安装版在 available 阶段不弹框（下载中弹框只会吵）",
              inst_avail["dialogs"] == [], str(inst_avail["dialogs"]))
        check("安装版 available 留且只留一行统一日志",
              len(inst_avail["notes"]) == 1, str(inst_avail["notes"]))

        noinfo = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                      "events": [{"name": "update-not-available",
                                   "payload": {"version": "1.0.0"}}]})
        check("已最新：不弹框", noinfo["dialogs"] == [], str(noinfo["dialogs"]))
        check("已最新仍留一行统一日志（不然'怎么不提示我'查不到）",
              len(noinfo["notes"]) == 1 and "已是最新" in noinfo["notes"][0][0],
              str(noinfo["notes"]))

        dl = run({"mode": "installed", "currentVersion": "1.0.0", "resourcesPath": res,
                  "events": [{"name": "update-downloaded", "payload": {"version": "1.0.1"}}]})
        check("下载完成弹'立即重启 / 稍后'",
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
    check("主进程暴露读取状态与手动检查两个 IPC",
          'ipcMain.handle("app:update-info"' in MAIN_JS
          and 'ipcMain.handle("app:update-check"' in MAIN_JS)
    check("源码态 / 无源态的手动检查保留原状态，不误报不可用",
          "if (!updaterInstance) return updateSnapshot();" in MAIN_JS)
    check("更新器模块加载失败才标 unavailable",
          'state: "unavailable"' in MAIN_JS and "if (!updater) {" in MAIN_JS)
    check("手动检查超时、重复点击复用同一个 Promise",
          "manualUpdatePromise" in MAIN_JS and "30000" in MAIN_JS
          and "if (manualUpdatePromise) return manualUpdatePromise;" in MAIN_JS)
    check("preload 只暴露两个更新方法",
          'updateInfo: () => ipcRenderer.invoke("app:update-info")' in PRELOAD_JS
          and 'checkUpdate: () => ipcRenderer.invoke("app:update-check")' in PRELOAD_JS)
    check("纯浏览器调试时更新接口安全降级",
          "NO_UPDATE_API" in DESKTOP_JS and "export async function updateInfo()" in DESKTOP_JS
          and "export async function checkUpdate()" in DESKTOP_JS)
    check("设置页有检查按钮、状态锚点与安装形态说明",
          'data-test="update-check"' in SETTINGS_VUE
          and 'data-test="update-status"' in SETTINGS_VUE
          and "安装版自动下载" in SETTINGS_VUE
          and "便携版下载整份新包替换" in SETTINGS_VUE)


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
    return summary()


if __name__ == "__main__":
    sys.exit(main())
