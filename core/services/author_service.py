# -*- coding: utf-8 -*-
"""
主页档案服务：把「作者」当成资产来管理。

抖音昵称可以随时改，sec_uid 不会变，所以档案以 sec_uid 为主键。
昵称一改，磁盘上的目录名如果不跟着改，同一作者会被当成两个人：
文件重复下载、统计一分为二。这里把落库与改名放在同一个事务语义里处理
（先看 → 先改目录 → 再落库），避免目录没改成而数据库先改了的状态。

为什么在 core 而不是 adapters：这里只用到 os/shutil，属于业务规则，
不需要 Playwright / requests，放 adapters 反而会让 UI 层取不到。
"""

from __future__ import annotations

import os
import shutil
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.domain import AuthorInfo
from core.mode_dirs import MODE_DIR_NAMES
from core.naming import sanitize
from core.paths import data_path
from core.url_parser import LinkKind, classify_url

# 作者目录可能出现在这些模式目录下（保存根目录的下一级）；由 core/mode_dirs.py 单源派生。
MODE_DIRS: Sequence[str] = MODE_DIR_NAMES


def _long_homepage(candidates: Sequence[str], canonical: str) -> str:
    """从候选地址里挑第一个不是短链的；全是短链就用 sec_uid 拼出来的长链。

    短链不落地：它是「用户当时粘的那一份」，可同一个主播在清单里一会儿是
    `v.douyin.com/xxx`、一会儿是 `douyin.com/user/<sec_uid>` 就没法比了，
    而且每次采集都得让浏览器再跳一次。canonical 由 sec_uid 直接拼出，不联网。
    """
    for url in candidates:
        if url and classify_url(url) != LinkKind.SHORT:
            return url
    return canonical


class AuthorRegistry:
    """主页档案的读写与磁盘目录同步。"""

    def __init__(
        self,
        db: Any,
        save_dir: str = "video",
        mode_dirs: Sequence[str] = MODE_DIRS,
        log: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.db = db
        self.save_dir = (save_dir or "video").strip() or "video"
        # 传进来可能是 dict（比如 mode → 目录名的映射），这里只认值。
        if isinstance(mode_dirs, dict):
            mode_dirs = list(mode_dirs.values())
        self.mode_dirs = tuple(mode_dirs)
        self.log_fn = log or (lambda message, level="info": None)

    # ---------- 对外入口 ----------

    def sync(self, author: Optional[AuthorInfo], homepage_url: str = "",
             referer_page: str = "") -> Optional[Dict[str, Any]]:
        """建档或更新档案。返回档案行 dict；无法建档返回 None。

        存进 `homepage_url` 的必须是展开后的长链：界面两个入口过去一个存长链
        （主页，前端会先把短链展开再提交）、一个存短链（「加入主播」弹窗只做本地
        识别），清单里于是两种形状并存。短链只是用户输入的那一份，识别不出这位
        主播是谁，采集时还得让浏览器多跳一次。
        """
        if author is None or not author.sec_uid or not author.nickname:
            # 把缺哪个字段、以及当时用的地址一并记下来：真机上曾因为只写
            # 「信息不完整」而定位了很久（实际是页面给了驼峰字段，主键取空了）。
            missing = []
            if author is None:
                missing.append("作者对象")
            else:
                if not author.sec_uid:
                    missing.append("sec_uid")
                if not author.nickname:
                    missing.append("昵称")
            self._log(
                f"作者信息不完整（缺少 {'、'.join(missing)}），未建档；"
                f"地址：{homepage_url or referer_page or '（空）'}",
                "warn",
            )
            return None

        folder_name = author.safe_name
        page_url = _long_homepage((homepage_url, referer_page), author.canonical_url)
        record = self.db.get_author_by_sec_uid(author.sec_uid)

        if record is None:
            created = self.db.upsert_author(
                sec_uid=author.sec_uid,
                nickname=author.nickname,
                folder_name=folder_name,
                homepage_url=page_url,
                canonical_url=author.canonical_url,
                avatar_url=author.avatar_url,
                user_id=author.user_id,
                short_id=author.short_id,
                total_works=author.aweme_count,
            )
            if created:
                self._log(f"新建主页档案：{author.nickname}（id={created['id']}）", "info")
                return self._backfill_downloaded(created, author) or created
            return created

        # 昵称变了：先在磁盘上改名，成功后再落库
        if record["nickname"] != author.nickname:
            return self._handle_nickname_change(record, author, folder_name, page_url)

        updates = self._diff_fields(record, author, folder_name, page_url)
        return self.db.update_author(record["id"], **updates) if updates else record

    def _backfill_downloaded(self, record: Dict[str, Any],
                             author: AuthorInfo) -> Optional[Dict[str, Any]]:
        """新建档案时按已往的下载记录回填「已下载数」。

        只认 `download_record` 里已经写下的事实，不猜。**只在建档那一刻做一次**，
        之后仍由 `update_stats` 增量维护 —— 否则每次采集都会重复累加。

        为什么需要：`downloaded_count` 只在"本次真的下了文件"时增长，而重跑采集时
        作品全被 `skip_existing` 跳过，增量为 0。删了档案再重加（或第一次用新界面
        建档）就会看到"磁盘上 101 个文件、界面显示已下载 0"这种自相矛盾的数字。
        """
        try:
            count = self.db.count_records_for_author(author.nickname, author.sec_uid)
            if count <= 0 and author.safe_name != author.nickname:
                # 下载记录里存的是当初的显示名（可能已被 sanitize 清洗过），
                # 昵称对不上时再用清洗后的名字找一次。
                count = self.db.count_records_for_author(author.safe_name, author.sec_uid)
            if count <= 0:
                return record
            self.db.bump_author_downloaded(record["id"], count)
            self._log(f"按已往下载记录回填已下载数：{author.nickname} = {count}", "info")
            return self.db.get_author(record["id"]) or record
        except Exception as exc:  # noqa: BLE001 - 回填失败不该挡住建档
            self._log(f"回填已下载数失败：{exc}", "warn")
            return record

    @staticmethod
    def _diff_fields(record: Dict[str, Any], author: AuthorInfo, folder_name: str,
                     page_url: str) -> Dict[str, Any]:
        """算出需要更新的字段。

        `homepage_url` 空着就填，存的还是短链时也换成长链（老库跑一次采集就自愈）；
        已经是长链的不动——那是当初展开过、也认得出来的那一份。
        """
        changes: Dict[str, Any] = {}
        if not record["folder_name"]:
            changes["folder_name"] = folder_name
        if author.aweme_count and record["total_works"] != author.aweme_count:
            changes["total_works"] = author.aweme_count
        stored = record["homepage_url"] or ""
        if page_url and (not stored or classify_url(stored) == LinkKind.SHORT):
            # 空着就填；存的是短链也换成长链 —— 老库跑一次采集就自愈
            changes["homepage_url"] = page_url
        if author.canonical_url and record["canonical_url"] != author.canonical_url:
            changes["canonical_url"] = author.canonical_url
        if author.user_id and record["user_id"] != author.user_id:
            changes["user_id"] = author.user_id
        if author.short_id and record["short_id"] != author.short_id:
            changes["short_id"] = author.short_id
        if author.avatar_url and record["avatar_url"] != author.avatar_url:
            changes["avatar_url"] = author.avatar_url
        return changes

    def update_stats(self, record: Optional[Dict[str, Any]], video_count: int = 0,
                     image_count: int = 0, downloaded_delta: int = 0,
                     total_works: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """任务结束后回填统计。

        video_count / image_count 是「本次采集」的统计值（滚动到底才能拿到全部，
        所以每次覆盖而不是累加）；downloaded_count 是累计值，只做增量累加。
        """
        if not record:
            return None
        fields: Dict[str, Any] = {
            "video_count": max(0, int(video_count)),
            "image_count": max(0, int(image_count)),
            "last_collect_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if total_works is not None:
            fields["total_works"] = int(total_works)
        self.db.update_author(record["id"], **fields)
        if downloaded_delta:
            self.db.bump_author_downloaded(record["id"], int(downloaded_delta))
        return self.db.get_author(record["id"])

    def mark_error(self, record: Optional[Dict[str, Any]], message: str) -> None:
        if record:
            self.db.mark_author_error(record["id"], message)

    def clear_error(self, record: Optional[Dict[str, Any]]) -> None:
        if record:
            self.db.clear_author_error(record["id"])

    def set_enabled(self, record: Optional[Dict[str, Any]], enabled: bool) -> None:
        if record:
            self.db.set_author_enabled(record["id"], enabled)

    def add_downloaded(self, record: Optional[Dict[str, Any]],
                       delta: int) -> Optional[Dict[str, Any]]:
        """只累加 `downloaded_count`，不覆盖 video/image 与 last_collect_at。

        异常中止的任务里 video/image 计数不完整，但已经落盘并写进
        `download_record` 的成功作品仍要计入累计下载数；任务收尾失败分支走这里。
        """
        if not record or delta <= 0:
            return record
        self.db.bump_author_downloaded(record["id"], int(delta))
        return self.db.get_author(record["id"]) or record

    # ---------- 改名 ----------

    def _handle_nickname_change(self, record: Dict[str, Any], author: AuthorInfo,
                                folder_name: str, page_url: str) -> Dict[str, Any]:
        old_folder = record["folder_name"] or sanitize(record["nickname"])
        renamed = self.rename_author_dirs(old_folder, folder_name, roots=[
            record.get("save_dir") or "", self.save_dir,
        ])
        self.db.apply_nickname_change(
            record["id"], author.nickname, folder_name, renamed=renamed
        )
        # 改名以外的字段（作品总数、抖音号等）也要跟上，否则档案会停在旧状态
        changes = self._diff_fields(record, author, folder_name, page_url)
        updated = self.db.update_author(record["id"], **changes) if changes else None
        updated = updated or self.db.get_author(record["id"])
        level = "info" if renamed else "warn"
        self._log(
            f"昵称变更：{record['nickname']} → {author.nickname}"
            f"（目录{'已同步改名' if renamed else '无需改动或不存在'}）",
            level,
        )
        return updated

    def rename_author(self, record: Dict[str, Any], nickname: str) -> Dict[str, Any]:
        """手动给档案改名：先改磁盘目录，再落库，最后写履历。

        顺序不能反。目录改名可能失败（被占用、无权限），此时数据库仍停在旧名，
        下次采集会自动重试，不会留下「库说叫新名、盘上还是旧名」的分裂状态。

        与 `_handle_nickname_change` 的区别：那个是**抖音上昵称变了**被动跟随，
        这个是用户在界面上**主动改名**，所以允许改成与抖音不一致的名字，
        但目录同步规则完全一样（只动目录，不动已下载的文件名）。
        """
        new_nickname = (nickname or "").strip()
        if not new_nickname:
            return {"ok": False, "error": "昵称不能为空"}
        if new_nickname == record["nickname"]:
            return {"ok": True, "changed": False, "moved": False,
                    "record": self.db.get_author(record["id"])}

        old_folder = record["folder_name"] or sanitize(record["nickname"])
        # 昵称可能整串都是非法字符，sanitize 后为空会让目录塌回上一级，这里兜一下
        new_folder = sanitize(new_nickname) or sanitize(record["nickname"]) or "author"
        # 档案可能单独指定过保存位置，旧目录也可能在那里
        moved = self.rename_author_dirs(old_folder, new_folder, roots=[
            record.get("save_dir") or "", self.save_dir,
        ])
        updated = self.db.apply_nickname_change(
            record["id"], new_nickname, new_folder, renamed=moved
        )
        self._log(
            f"手动改名：{record['nickname']} → {new_nickname}"
            f"（目录{'已同步改名' if moved else '无需改动'}）",
            "info" if moved else "warn",
        )
        return {"ok": True, "changed": True, "moved": moved,
                "folder_name": new_folder, "record": updated}

    def rename_author_dirs(self, old_folder: str, new_folder: str,
                           roots: Optional[Sequence[str]] = None) -> bool:
        """把各模式目录下 old_folder 改成 new_folder，返回是否发生过改名。

        只有确实存在旧目录且名字不同才算改名；目标目录已存在时逐个文件并入，
        不做目录整体覆盖（避免把已有文件压掉）。

        roots 是"保存根目录"的候选列表：档案可能被单独指定过保存位置（author.save_dir），
        旧文件因此可能躺在覆写目录下。默认只看全局 save_dir，行为与之前一致。
        """
        if not old_folder or not new_folder or old_folder == new_folder:
            return False

        search_roots: List[str] = []
        for root in (list(roots) if roots else [self.save_dir]):
            root = (root or "").strip() or self.save_dir
            if root and root not in search_roots:
                search_roots.append(root)

        changed = False
        for root in search_roots:
            # 同 download_service._directory：相对根必须按数据还原，否则
            # CWD 不等于数据根时（冻结态）改名会去搬一个不存在的目录，
            # 结果数据库里的 folder_name 换了、磁盘上还是旧名字。
            abs_root = data_path(root)
            for mode_dir in self.mode_dirs:
                base = os.path.join(abs_root, mode_dir)
                old_path = os.path.join(base, old_folder)
                new_path = os.path.join(base, new_folder)
                if not os.path.isdir(old_path) or old_path == new_path:
                    continue
                os.makedirs(new_path, exist_ok=True)
                moved = self._move_contents(old_path, new_path)
                if moved:
                    changed = True
                    self._log(f"目录同步：{old_path} → {new_path}", "info")
                self._prune_empty_dirs(old_path)
                if os.path.isdir(old_path) and not os.listdir(old_path):
                    os.rmdir(old_path)
        return changed

    @staticmethod
    def _prune_empty_dirs(root: str) -> None:
        """自底向上清理搬空的子目录（图集目录搬走后会剩一个空壳）。"""
        for current, _dirs, _files in os.walk(root, topdown=False):
            try:
                if os.listdir(current):
                    continue
                os.rmdir(current)
            except OSError:
                continue

    @staticmethod
    def _move_contents(src: str, dst: str) -> bool:
        """把 src 里的内容搬到 dst，同名文件保留 dst 中的（磁盘上已有的优先）。"""
        moved = False
        for root, _dirs, files in os.walk(src):
            relative = os.path.relpath(root, src)
            target_dir = dst if relative == "." else os.path.join(dst, relative)
            os.makedirs(target_dir, exist_ok=True)
            for name in files:
                source_file = os.path.join(root, name)
                target_file = os.path.join(target_dir, name)
                if os.path.exists(target_file):
                    continue
                try:
                    shutil.move(source_file, target_file)
                    moved = True
                except OSError:
                    continue
        return moved

    # ---------- 辅助 ----------

    def _log(self, message: str, level: str = "info") -> None:
        try:
            self.log_fn(message, level)
        except Exception:  # noqa: BLE001 - 日志失败不能影响主流程
            pass


def find_record_by_url(db: Any, url: str) -> Optional[Dict[str, Any]]:
    """按链接找档案（先看 canonical_url，退化为模糊匹配 homepage_url 里的 sec_uid）。"""
    for row in db.get_authors(only_enabled=False):
        if row["canonical_url"] and row["canonical_url"] == url:
            return row
        if row["homepage_url"] and row["homepage_url"] == url:
            return row
        if row["sec_uid"] and row["sec_uid"] in url:
            return row
    return None


def author_display(record: Optional[Dict[str, Any]], fallback: str = "") -> str:
    """UI/日志展示用的名字：优先档案里的昵称。"""
    if record and record.get("nickname"):
        return record["nickname"]
    return fallback


def effective_dir(record: Dict[str, Any], root: str = "video") -> str:
    """算出档案当前实际使用的保存目录（只用于展示与"打开目录"）。

    规则与 download_service._directory 一致：档案单独指定过保存位置就用它，
    否则回落到全局 save_dir；后面再接「模式目录 / 作者目录」。
    这里只拼主页那一条，因为主页清单展示的就是主页作品的落点。
    """
    override = str(record.get("save_dir") or "").strip()
    base = override or (root or "video").strip() or "video"
    folder = str(record.get("folder_name") or "").strip() \
        or sanitize(str(record.get("nickname") or "")) or "author"
    return os.path.join(base, "主页", folder)


def records_as_rows(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把档案行整理成 UI 表格要的字段。

    刻意剔除 created_at / updated_at（用户明确要求这两个日期不进 UI），
    但保留 last_collect_at——"上次什么时候采集的"是用户真正关心的信息。
    """
    rows = []
    for r in records:
        rows.append(
            {
                "id": r["id"],
                "nickname": r["nickname"],
                "sec_uid": r["sec_uid"],
                "user_id": r.get("user_id", ""),
                "homepage_url": r["homepage_url"] or r["canonical_url"],
                "total_works": r["total_works"],
                "video_count": r["video_count"],
                "image_count": r["image_count"],
                "downloaded_count": r["downloaded_count"],
                "last_collect_at": r.get("last_collect_at", ""),
                "enabled": r["enabled"],
                "last_error": r["last_error"],
                "remark": r["remark"],
                "save_dir": str(r.get("save_dir") or ""),
                "folder_name": str(r.get("folder_name") or ""),
            }
        )
    return rows
