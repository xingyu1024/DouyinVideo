# -*- coding: utf-8 -*-
"""主页批量、加入清单与作者档案同步。"""

from __future__ import annotations

from typing import Any, Dict, Optional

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
)
from .pacing import sleep


class AuthorTasksMixin:
    def download_authors(self) -> TaskStats:
        """主页批量：逐个采集「主页清单」里已建档的主播。

        和 `download_batch` 的差别只在数据源：那边读 `download_list`（命令行手加的
        待办地址），这里读 `author`（界面上看得见的主播档案）。

        为什么必须是一个任务而不让界面连发 N 次 `home`：`TaskRunner` 是「忙则拒绝」
        的串行单槽（同一个 Playwright 页面不能并发），连发只会从第二条开始全被拒。
        """
        self.apply_settings()
        rows = self.db.get_authors()
        if not rows:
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
                self.ctx.log(f"采集「{row['nickname']}」出错：{exc}", "error")
            finally:
                self.apply_settings()

        self._finish(True, "主页批量")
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
        self.browser.ensure_ready()
        self.browser.goto(target)
        sleep(SETTLE_AFTER_GOTO)
        self.browser.refresh_cookies()

        data = self.browser.front_page_data() or {}
        author = None if data.get("_error") else AuthorInfo.from_front_page(
            data, fallback_sec_uid=extract_sec_uid(target))
        if author is None:
            self.last_error = data.get("_error") or "首页数据解析失败"
            self._mark_author_error(target, self.last_error)
            self.ctx.log(f"没能认出这位主播：{self.last_error}", "error")
            self._finish(False, "加入主页清单")
            return self.stats

        known = bool(self.db.get_author_by_sec_uid(author.sec_uid))
        record = self._sync_author(author, target)
        self.last_author_record = record
        if not record:
            self.last_error = "主播信息不完整，未建档"
            self.ctx.log(f"{self.last_error}（缺昵称或 sec_uid）", "error")
            self._finish(False, "加入主页清单")
            return self.stats

        display = record.get("nickname") or author.safe_name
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
        self._finish(True, "加入主页清单")
        return self.stats

    # ---------- 通用作者任务 ----------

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
        if data.get("_error"):
            self.last_error = data["_error"]
            self._mark_error(url, self.last_error)
            self._mark_author_error(url, self.last_error)
            self._finish(summarize, MODE_LABELS[mode])
            return self.stats
        author = AuthorInfo.from_front_page(data, fallback_sec_uid=extract_sec_uid(url))
        if author is None:
            self.last_error = "首页数据解析失败"
            self.ctx.log(f"{self.last_error}，跳过", "error")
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

    def _mark_author_error(self, url: str, message: str) -> None:
        """失败时给已建档的作者打标记（没建过档就跳过，不做补录）。"""
        if self.author_registry is None:
            return
        try:
            from core.services.author_service import find_record_by_url

            # 清单里只存展开后的长链，粘进来的短链查不到，
            # 就用浏览器跳完之后的地址再找一次（走到这里页面早就打开了）。
            record = find_record_by_url(self.db, url) or \
                find_record_by_url(self.db, self.browser.current_url() or "")
            self.author_registry.mark_error(record, message)
        except Exception as exc:  # noqa: BLE001
            self.ctx.log(f"记录作者错误失败：{exc}", "warn")
