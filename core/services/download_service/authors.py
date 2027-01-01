# -*- coding: utf-8 -*-
"""主页批量、加入清单与作者档案同步。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from core.domain import AuthorInfo, TaskStats
from core.errors import NoneDataError
from core.url_parser import extract_sec_uid, with_query_param

from ._constants import (
    FAVORITE_URL,
    LISTEN_PATHS,
    MODE_LABELS,
    SELF_URL,
    SETTLE_AFTER_GOTO,
    SETTLE_AFTER_TAB_SWITCH,
    SSR_POLL_INTERVAL,
)
from .pacing import monotonic, sleep


class AuthorTasksMixin:
    # 断连不是一位主播的失败：整批共用这一条连接，后面每一位都会以同样一句
    # `Connection closed while reading from the driver` 秒败（2026-10-08 实测
    # 0.2 秒刷完 96 位）。断连时只报这一句，且**不往这些主播档案上写 last_error**
    # —— 红点是「这一位有问题」的记号，连接死了不是他们的错。
    _BROWSER_LOST = "与内嵌浏览器的连接已断开"

    def _recover_browser(self) -> bool:
        """批量任务撞上断连时的唯一一次自救：探活 → 重接 → 再探活。"""
        try:
            if self.browser.is_alive():
                return True
            return self.browser.reconnect()
        except Exception:  # noqa: BLE001 - 桩与老适配器没这两个方法，按接不回来处理
            return False

    def download_authors(self) -> TaskStats:
        """主页批量：逐个采集「主页清单」里已建档的主播。

        和 `download_batch` 的差别只在数据源：那边读 `download_list`（命令行手加的
        待办地址），这里读 `author`（界面上看得见的主播档案）。

        为什么必须是一个任务而不让界面连发 N 次 `home`：`TaskRunner` 是串行单槽
        （同一个 Playwright 页面不能并发），N 个 `home` 只会把下载任务逐个塞进
        队列，既没有整批进度，也难以一次停止后统一统计。
        """
        self.apply_settings()
        # 只采启用的档案：停用（用户不存在/手动停用）以后不再进整批任务。
        rows = self.db.get_authors(only_enabled=True)
        if not rows:
            if self.db.get_authors(only_enabled=False):
                self.ctx.log("主页清单里的主播都已停用，采集全部直接跳过", "warn")
            else:
                self.ctx.log("主页清单为空，先去主页采集一个主播", "warn")
            return self.stats

        # 档案里没有地址的行直接跳过：采集主页必须靠地址重新打开页面，
        # 这种时候去问用户要链接会把整批卡在第一位主播上。
        targets = []
        for row in rows:
            url = row["canonical_url"] or row["homepage_url"]
            if not url:
                self.ctx.log(f"跳过「{row['nickname']}」：档案里没有主页链接", "warn")
                continue
            targets.append((row, url))
        if not targets:
            self.ctx.log("主页清单里没有可采集的地址", "warn")
            return self.stats

        total = len(targets)
        self.ctx.log(f"读取主页清单，共 {total} 位主播", "info")
        for index, (row, url) in enumerate(targets, start=1):
            if self.token.is_cancelled():
                self.ctx.log("已停止，剩余主播未继续", "warn")
                break
            if not self._recover_browser():
                self.ctx.log(
                    f"{self._BROWSER_LOST}，剩余 {total - index + 1} 位未采集", "warn")
                break
            self.last_author_record = None
            self.ctx.progress(index, total, "主播")
            self.ctx.log(f"[{index}/{total}] {row['nickname']} 的主页作品", "info")
            try:
                self.download_home(url, summarize=False)
            except NoneDataError:
                self.ctx.log("连续未获取到数据，重试一次", "warn")
                try:
                    self.download_home(url, summarize=False)
                except NoneDataError:
                    self.ctx.log("重试仍失败，跳过该主播", "error")
            except Exception as exc:  # noqa: BLE001 - 单个主播失败不影响整批
                if not self._recover_browser():
                    self.ctx.log(
                        f"采集「{row['nickname']}」时{self._BROWSER_LOST}"
                        f"，剩余 {total - index} 位未采集", "warn")
                    break
                self.ctx.log(f"采集「{row['nickname']}」出错：{exc}", "error")
            finally:
                self.apply_settings()

        self._finish(True, MODE_LABELS["authors"])
        return self.stats

    # ---------- 只建档、不采集 ----------

    def register_author(self, url: Optional[str] = None) -> TaskStats:
        """把主播加进主页清单：认出身份就收工，不滚作品、不下一个文件。

        识别路径与 `download_home` 同源（打开页面 → 读 SSR → 建档），省掉的是建档
        之后的采集循环与下载。为什么浏览器省不掉：昵称与 sec_uid 只活在页面的
        RENDER_DATA 里，`/user/<sec_uid>` 地址本身不含昵称，而没有昵称就推不出
        目录名（`upsert_author` 也会直接拒建）。

        不留任务历史：任务历史是「一次采集一行」的流水账，这一趟一个文件都不下，
        记下来只有满屏的 0；「什么时候加进清单的」看 `author.created_at`。
        """
        self.apply_settings()
        target = self._resolve_url(url, "请输入主页链接（可直接粘贴整段分享文案）：")
        self.ctx.state("starting", f"加入主页清单：{target}")
        self.last_error = None
        # 与「检测更新」同一笔账：认身份只读页面 SSR，不取接口响应，
        # 但订阅一开着，这一趟主页的几百条子资源就全得搬进内核（整趟只开关一次）
        self.browser.suspend_response_capture()
        try:
            record, known = self._read_author_page(target)
        finally:
            self.browser.resume_response_capture()
        if not record:
            self._finish(False, MODE_LABELS["author"])
            return self.stats

        self.last_author_record = record
        display = record.get("nickname") or record.get("folder_name") or "这位主播"
        works = int(record.get("total_works") or 0)
        if known:
            self.ctx.log(f"「{display}」已经在清单里，档案已更新；本次没有采集作品", "info")
        else:
            self.ctx.log(
                f"已加入主页清单：{display}"
                + (f"（共 {works} 条作品）" if works else "")
                + "——还没采集，要下载请点「采集这一位」或「采集全部」",
                "info",
            )
        # 上一趟若半路崩了会留下没收尾的 run，别让这次建档去补写它的计数
        self._current_run_id = None
        self._finish(True, MODE_LABELS["author"])
        return self.stats

    # ---------- 检测更新：只看计数，不采集 ----------

    def check_authors(self, url: Optional[str] = None) -> TaskStats:
        """检测主页清单里的主播有没有新作品：逐个开页面读计数，不采集、不下载。

        它真正刷新的只有 `author.total_works`（抖音主页 SSR 给的 aweme_count）。
        清单里存的那个数是上一次采集/建档时记下的，可能早就过期了 —— 这正是
        要单独刷它一次的原因；「有没有更新」就是把这次的数与存着的数比出来。

        **给了 `url` 就只查这一位**（清单行里那枚「检查这一位」）：整批要挨个开
        主页，一百位主播是几十分钟，而"这位到底涨没涨"不该等那一趟。认不出档案
        时直接说明并结束 —— 不能退回整批，那是把用户点的一次点击放大成他没要的
        一次全库扫描。

        与「加入主页清单」同一条道理，**不留任务历史**：一个文件都没下，
        记进流水账只有满屏的 0（见 D44）。结束时发一条正式通知，因为
        "哪几位有新作品"是用户点这个按钮唯一想要的结果，埋进日志等于没说。
        """
        self.apply_settings()
        only = None
        if (url or "").strip():
            from core.services.author_service import find_record_by_url
            only = find_record_by_url(self.db, url.strip())
            if not only:
                self.ctx.log(f"清单里没找到这位主播：{url}", "warn")
                self.ctx.notice("检测更新", "清单里没找到这位主播，先确认他还在清单里")
                return self.stats
            if not int(only.get("enabled", 1)):
                name = only.get("nickname") or only.get("sec_uid") or "这位主播"
                self.ctx.log(f"「{name}」已停用，检测更新直接跳过", "warn")
                self.ctx.notice("检测更新", f"「{name}」已停用，检测更新跳过；需要检查请先启用")
                return self.stats
            rows = [only]
        else:
            # 整批检测只查启用档案：已停用的主播（例如上次判了用户不存在）
            # 直接跳过，不再每次检测都去开一个已知不存在的主页。
            rows = self.db.get_authors(only_enabled=True)
        one = ""
        if only:
            one = only["nickname"] or only["canonical_url"] or only["homepage_url"] or "这位主播"
        if not rows:
            if not only and self.db.get_authors(only_enabled=False):
                self.ctx.log("主页清单里的主播都已停用，检测更新直接跳过", "warn")
                self.ctx.notice("检测更新", "清单里没有启用的主播，检测更新跳过")
            else:
                self.ctx.log("主页清单为空，先去主页采集一个主播", "warn")
                self.ctx.notice("检测更新", "主页清单是空的，先加一位主播再来检查")
            return self.stats

        targets = []
        for row in rows:
            addr = row["canonical_url"] or row["homepage_url"]
            if not addr:
                self.ctx.log(f"跳过「{row['nickname']}」：档案里没有主页链接", "warn")
                continue
            targets.append((row, addr))
        if not targets:
            if one:
                self.ctx.log(f"「{one}」的档案里没有主页链接，没法检查", "warn")
                self.ctx.notice("检测更新", f"「{one}」的档案里没有主页链接，去主页重新采集一次补上")
            else:
                self.ctx.log("主页清单里没有可检查的地址", "warn")
                self.ctx.notice("检测更新", "清单里没有可检查的主页链接")
            return self.stats

        total = len(targets)
        # 状态用 checking 而不是 collecting：这一趟一个文件都不下，
        # 标题栏那颗胶囊写"采集中"会让人以为在下东西（界面的 STATUS 表里有这一档）
        self.ctx.state("checking", f"检查 {one} 的更新" if one else f"检测更新：共 {total} 位主播")
        self.ctx.log(
            f"检查「{one}」的作品数（只看计数，不下载）" if one
            else f"检查主页清单，共 {total} 位主播（只看作品数，不下载）", "info")

        grown: List[Tuple[str, int, int]] = []   # 昵称 / 之前 / 现在
        behind: List[Tuple[str, int]] = []       # 昵称 / 还没下的条数
        missed = 0
        lost = False                # 整批是不是断在半路上
        reconnected = False         # 重接成功只说一次，别每位主播都复读一遍
        # 这一趟一次 `take_responses` 都不调用，却要付订阅的钱：页面上挂着
        # response 监听器，驱动才**逐条**把网络请求建成对象搬进内核，且页面活着
        # 就一直登记着（实测 14 位主播一批约 4,962 条，内核活对象 +131MB；
        # 摘掉订阅同一批只 +3.5MB）。整批只开关一次——每位来回切反而会在下一位
        # goto 之前又把订阅挂回去。
        self.browser.suspend_response_capture()
        try:
            for index, (row, url) in enumerate(targets, start=1):
                if self.token.is_cancelled():
                    self.ctx.log("已停止，剩余主播未继续检查", "warn")
                    break
                if not self._recover_browser():
                    self.ctx.log(
                        f"{self._BROWSER_LOST}，从这一位起共 {total - index + 1} 位没检查成",
                        "warn")
                    missed += total - index + 1
                    lost = True
                    break
                # 任务条上那一根读的是这里：message 显示成"检查 3 / 6"
                self.ctx.progress(index, total, "检查")
                name = row["nickname"] or url
                self.ctx.log(f"[{index}/{total}] 检查 {name}", "info")
                try:
                    record, _ = self._read_author_page(url)
                except Exception as exc:  # noqa: BLE001 - 单个主播失败不影响整批
                    if not self._recover_browser():
                        # 断连不是这一位的错：整句只报一次，剩余几位一起记数，
                        # 也不往这些主播的档案上写 last_error（红点留给真出了问题的）
                        self.ctx.log(
                            f"检查「{name}」时{self._BROWSER_LOST}"
                            f"，含这一位共 {total - index + 1} 位没检查成", "warn")
                        missed += total - index + 1
                        lost = True
                        break
                    missed += 1
                    if not reconnected:
                        # 只在这一句里说清"接回来了"，后面每位不必复读
                        self.ctx.log("浏览器连接已重接，继续检查后面的主播", "warn")
                        reconnected = True
                    self.ctx.log(f"检查「{name}」出错：{exc}", "error")
                    continue
                if not record:
                    missed += 1
                    continue
                before = int(row["total_works"] or 0)
                after = int(record.get("total_works") or 0)
                display = record.get("nickname") or name
                if after > before:
                    grown.append((display, before, after))
                    self.ctx.log(
                        f"  作品数 {before} → {after}，新增 {after - before} 条", "info")
                else:
                    self.ctx.log(f"  作品数仍是 {after} 条，没有新增", "info")
                gap = max(0, after - int(record.get("downloaded_count") or 0))
                if gap:
                    behind.append((display, gap))
        finally:
            # 必须挂回来：采集与单条作品靠 `take_responses` 取数，订阅没恢复就是
            # 静默什么都下不到。异常、取消、断连提前收手都走这一条。
            self.browser.resume_response_capture()

        self._finish(True, MODE_LABELS["refresh"])
        self._report_check(grown, behind, missed, total, one, lost)
        return self.stats

    def _read_author_page(self, url: str) -> Tuple[Optional[Dict[str, Any]], bool]:
        """开一次主页、读 SSR、同步档案。返回 (档案行, **建档前**是否已在清单里)。

        认不出身份时返回 (None, False)，错误写进 `self.last_error`，不往外抛 ——
        「检测更新」要对着清单里的每一位各走一遍，一位失败不能掀掉整批。

        第二个返回值是给「加入主页清单」用的：它得知道这次是"新加入"还是
        "档案已更新"，而这件事只能在 `_sync_author` 落库**之前**问。
        两处共用这一段，是因为认身份的规则一旦分叉，同一个链接经两个入口
        进清单会长出两种结果（D44 就是被这个坑过一次）。
        """
        self.browser.ensure_ready()
        self.browser.goto(url)
        data, author = self._await_front_page(url)
        self.browser.refresh_cookies()
        if author is None and self._handle_page_captcha():
            # 与 `_author_task` 同一道道理：认不出人最可能因为验证压在第一屏上。
            # 「检测更新」要挨个开整张清单，一位撞上验证往往每位都撞上——不等人
            # 解一次，这批检查就会整批报"没能认出主播"。解过重开一次，仍不行才认。
            self.browser.goto(url)
            data, author = self._await_front_page(url)
        if author is None:
            self.last_error = data.get("_error") or "首页数据解析失败"
            self._mark_author_error(url, self.last_error)
            self.ctx.log(f"没能认出这位主播：{self.last_error}", "error")
            self._log_page_context()
            return None, False
        known = bool(self.db.get_author_by_sec_uid(author.sec_uid))
        record = self._sync_author(author, url)
        if not record:
            self.last_error = "主播信息不完整，未建档"
            self.ctx.log(f"{self.last_error}（缺昵称或 sec_uid）", "error")
            return None, False
        return record, known

    def _await_front_page(self, url: str) -> Tuple[Dict[str, Any], Optional[AuthorInfo]]:
        """等首屏 SSR 就位，返回 (原始数据, 作者或 None)。**最坏仍等满一个 SETTLE。**

        取代原先那句 `sleep(SETTLE_AFTER_GOTO)`：首屏数据通常随 HTML 一起下来，
        多数页面第一下就读得到，死等两秒纯属浪费——「检测更新」要挨个开几十个
        页面，省下来的就是实打实的一分钟。上限没放松，所以不比以前更脆。

        `expected` 那道校验是防**读错人**：短链跳转会被 Playwright 判成"导航被打断"，
        那时 `goto()` 提前返回、DOM 可能还是上一份文档。不校验就会把上一位的作品数
        记到这一位头上——比慢两秒严重得多，而且界面上看不出任何异常。
        """
        deadline = monotonic() + SETTLE_AFTER_GOTO
        data: Dict[str, Any] = {}
        author: Optional[AuthorInfo] = None
        expected = self._page_sec_uid()
        while True:
            data = self.browser.front_page_data() or {}
            if data.get("_error"):
                # 封禁/不存在这类错误页本身就是确定结论，不必再等
                return data, None
            author, mismatch = self._resolve_author(data, url)
            if author is not None and (not expected or author.sec_uid == expected):
                return data, author
            if monotonic() >= deadline:
                if author is not None and expected and author.sec_uid != expected:
                    self.ctx.log("  页面还没切到这一位，本次跳过", "warn")
                    return data, None
                return data, author
            sleep(SSR_POLL_INTERVAL)

    def _report_check(
        self,
        grown: List[Tuple[str, int, int]],
        behind: List[Tuple[str, int]],
        missed: int,
        total: int,
        one: str = "",
        lost: bool = False,
    ) -> None:
        """把结论说成一句人话：用户要的是"谁有更新"，不是一串数字。

        `one` 是行内「检查这一位」点的那一位：单人的结论必须带着名字 ——「全部
        对得上」是整批的口吻，一个人听一句"全部"只会反问"全部是谁"。
        `lost` 是整批断在半路上：这时"谁有更新"根本没有答案，硬报 grown 会报出
        半截清单，更糟的是报"全部对得上" —— 明明什么都没查完。
        """
        if lost:
            self.ctx.notice(
                "检测更新",
                f"与内嵌浏览器的连接断开了，{one or f'剩余 {missed} 位'}没检查完；"
                "界面重载好后再来一次即可")
            return
        if one:
            if grown:
                name, before, after = grown[0]
                body = f"「{name}」有新作品：{before} → {after}"
            elif behind:
                body = f"「{one}」作品数没变，还有 {sum(gap for _, gap in behind)} 条没下"
            elif missed:
                body = f"「{one}」这次没检查成功，原因见日志"
            else:
                body = f"「{one}」作品数没变，没有新增"
            self.ctx.notice("检测更新", body)
            return
        if grown:
            head = "、".join(name for name, _, _ in grown[:3])
            if len(grown) > 3:
                head += f" 等 {len(grown)} 位"
            body = f"{head} 有新作品"
        elif behind:
            body = "作品数没有变化，但清单里还有没下完的作品"
        else:
            body = "全部对得上，没有新作品"
        if behind:
            body += f"；共 {sum(gap for _, gap in behind)} 条待下载"
        if missed:
            body += f"；{missed}/{total} 位没检查成功（原因见日志）"
        self.ctx.notice("检测更新", body)

    # ---------- 通用作者任务 ----------

    def _page_sec_uid(self) -> str:
        """浏览器**当前停在**的那一页的主人 sec_uid；取不到就是空串。

        为什么不用调用方传进来的 `url`：短链（`v.douyin.com/xxx`）里没有主键，
        `extract_sec_uid` 对它返回空 —— 而"地址栏"那一份才是跳转之后确定的身份。
        本人页/喜欢页停在 `/user/self`，那一段是占位不是主键，按空串处理，
        免得把正常流程误判成"身份对不上"。
        """
        try:
            page = self.browser.current_url() or ""
        except Exception:  # noqa: BLE001 - 取不到地址就退回"没有权威身份"
            return ""
        sec = extract_sec_uid(page)
        return "" if sec in ("self", "unknown") else sec

    def _resolve_author(self, data: Dict[str, Any], url: str,
                        ) -> Tuple[Optional[AuthorInfo], str]:
        """从一次取到的 SSR 数据里认出作者，返回 (作者或 None, 失败原因)。

        地址里能取到主键时，它既做候选过滤（`expected_sec_uid`）也做兜底
        （`fallback_sec_uid`）—— 两者故意给同一个值：这一趟要开的是谁，地址说了算，
        页面只提供描述。地址取不到（短链跳转前、本人页）才退回老行为。

        返回的第二个值只在"页面明明给了别人的主键"时非空，调用方照实写进日志与
        `last_error` ——「解析失败」没法让人看出是风控、是改版，还是认错了人。
        """
        authority = self._page_sec_uid()
        if not authority:
            # 跳转前 / 本人页：没有"这一趟要开谁"的答案，照旧解析。
            # 兜底**只能用输入链接**里的主键 —— 本人页那一段是占位，不能当主子。
            return AuthorInfo.from_front_page(
                data, fallback_sec_uid=extract_sec_uid(url)), ""
        author = AuthorInfo.from_front_page(
            data, fallback_sec_uid=authority, expected_sec_uid=authority)
        if author is not None:
            return author, ""
        # 身份闸把结果挡掉了：再用老逻辑看一眼页面本来会是谁，好把话说清楚。
        other = AuthorInfo.from_front_page(data)
        if other is not None and other.sec_uid and other.sec_uid != authority:
            return None, (f"页面身份与地址不一致（地址 {authority}，"
                          f"页面给的是 {other.nickname} / {other.sec_uid}）")
        return None, ""

    def _author_task(self, mode: str, url: Optional[str], summarize: bool) -> TaskStats:
        self.apply_settings()
        if url is None:
            prompt = {
                "home": "请输入主页链接（可直接粘贴整段分享文案）：",
                "like": "请输入用户主页链接（可直接粘贴整段分享文案）：",
            }.get(mode, "请输入链接：")
            url = self._ask_url(prompt)
        else:
            # 命令行 / 清单里传进来的可能是整段分享文案，统一识别
            url = self._resolve_url(url)
        if mode == "favorite":
            url = SELF_URL

        self.ctx.state("starting", f"{MODE_LABELS[mode]}：{url}")
        self.last_error = None
        self._current_mode = mode
        self.browser.ensure_ready()
        self.browser.goto(url)
        sleep(SETTLE_AFTER_GOTO)
        self.browser.refresh_cookies()

        data = self.browser.front_page_data() or {}
        mismatch = ""
        author: Optional[AuthorInfo] = None
        if not data.get("_error"):
            author, mismatch = self._resolve_author(data, url)
        if data.get("_error") or author is None:
            # 解析失败的第一种真实可能就是"页面上压着人机验证"：D111 的探测原先
            # 只挂在采集循环的空轮上，而验证大多出现在**刚打开那一刻**——那时还
            # 没进循环，任务直接判失败，浏览器永远不弹（用户报的正是这个）。
            # 解了就把同一个链接重开一次，只试这一次，不来回耗。
            # **身份对不上的那一种不重试**：人机验证解了也与"页面给了别人的
            # 主键"无关，再开一次只会把同一个错认重演一遍。
            if not mismatch and self._handle_page_captcha():
                self.browser.goto(url)
                sleep(SETTLE_AFTER_GOTO)
                self.browser.refresh_cookies()
                data = self.browser.front_page_data() or {}
                mismatch = ""
                author = None
                if not data.get("_error"):
                    author, mismatch = self._resolve_author(data, url)
        if data.get("_error"):
            self.last_error = data["_error"]
            self._mark_error(url, self.last_error)
            self._mark_author_error(url, self.last_error)
            self._finish(summarize, MODE_LABELS[mode])
            return self.stats
        if author is None:
            self.last_error = mismatch or "首页数据解析失败"
            self.ctx.log(f"{self.last_error}，跳过", "error")
            self._log_page_context()
            self._mark_error(url, self.last_error)
            self._mark_author_error(url, self.last_error)
            self._finish(summarize, MODE_LABELS[mode])
            return self.stats

        # 第二道身份闸：`_resolve_author` 在地址里取不到主键时（短链还没跳完、
        # 页面还在上一份文档）会退化成"页面给谁就是谁"。只要地址栏后来能读出
        # 一位**具体的**人，而解析结果对不上，就不许建档 —— 宁可报失败让人重跑，
        # 也不能把别人的昵称和 sec_uid 写进档案（档案主键就是 sec_uid，写错之后
        # 后面几十条记录都会挂到错的人名下，217/228 那次就是这样）。
        current = self._page_sec_uid()
        if current and author.sec_uid and current != author.sec_uid:
            self.last_error = "页面身份与地址不一致，未建档（稍后重试一次）"
            self.ctx.log(
                f"{self.last_error}：地址里是 {current}，页面给的是 "
                f"{author.nickname}（{author.sec_uid}）", "warn")
            self._log_page_context()
            self._mark_error(url, self.last_error)
            self._mark_author_error(url, self.last_error)
            self._finish(summarize, MODE_LABELS[mode])
            return self.stats

        self._reset_run_stats()
        record = self._sync_author(author, url)
        self.last_author_record = record
        display = (record or {}).get("folder_name") or author.safe_name
        self.author_display_name = display
        self.ctx.log(f"作者：{display}", "info")
        self._begin_task_run(mode, url, display)
        try:
            directory = self._directory(mode, display)
            self._download_avatar(author, directory)

            if mode == "like":
                target = with_query_param(self.browser.current_url() or url, showTab="like")
                self.ctx.log("跳转到喜欢页", "info")
                self.browser.goto(target)
                sleep(SETTLE_AFTER_TAB_SWITCH)
            elif mode == "favorite":
                self.browser.goto(FAVORITE_URL)
                sleep(SETTLE_AFTER_TAB_SWITCH)

            self._collect_loop(LISTEN_PATHS[mode])
        except Exception as exc:  # noqa: BLE001 - 建目录/采集都可能抛（权限、无数据）
            # 采集半途出错时把这条 task_run 落成 failed，别让它在历史里永远显示
            # "运行中"。原样抛出，批量入口仍按「单个主播失败」继续下一位。
            self._abort_task_run(f"{MODE_LABELS[mode]}失败：{exc}")
            raise
        self._commit_author_stats()
        self._finish(summarize, MODE_LABELS[mode])
        return self.stats

    # ---------- 主页档案同步 ----------

    def _sync_author(self, author: AuthorInfo, url: str) -> Optional[Dict[str, Any]]:
        """解析出作者后立刻建档：昵称改了会顺带同步旧目录名。"""
        if self.author_registry is None:
            return None
        page = ""
        try:
            page = self.browser.current_url() or ""
        except Exception:  # noqa: BLE001 - 取不到页面地址就用输入链接
            page = url
        return self.author_registry.sync(author, homepage_url=url, referer_page=page)

    def _link_author(self, item: Dict[str, Any]) -> None:
        """把清单条目挂到主页档案上，UI 就能显示「这条链接属于哪位作者」。"""
        record = self.last_author_record
        if not record or not item.get("id"):
            return
        try:
            self.db.link_list_author(item["id"], record["id"])
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"关联清单与作者失败：{exc}", "warn")

    # 错误页明确说人没了：这类失败是确定性结论，检测更新/采集撞上后把档案停用，
    # 否则「采集全部 / 检测更新」会每次都去开一个已经不存在的主页。
    _AUTHOR_MISSING_HINTS = ("用户不存在",)

    def _mark_author_error(self, url: str, message: str) -> None:
        """失败时给已建档的作者打标记（没建过档就跳过，不做补录）。

        页面明确提示「用户不存在」时顺手把档案设为停用（保留 last_error 说明原因）。
        普通解析失败、断连等不确定错误不碰 enabled，避免一次风控把整张清单停掉。
        """
        if self.author_registry is None:
            return
        try:
            from core.services.author_service import find_record_by_url

            # 清单里只存展开后的长链，粘进来的短链查不到，
            # 就用浏览器跳完之后的地址再找一次（走到这里页面早就打开了）。
            record = find_record_by_url(self.db, url) or \
                find_record_by_url(self.db, self.browser.current_url() or "")
            self.author_registry.mark_error(record, message)
            if record and any(hint in (message or "")
                              for hint in self._AUTHOR_MISSING_HINTS):
                if int(record.get("enabled", 1)):
                    self.author_registry.set_enabled(record, False)
                    self.ctx.log(
                        f"「{record.get('nickname') or url}」{message}，已标记为停用",
                        "warn",
                    )
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"记录作者错误失败：{exc}", "warn")
