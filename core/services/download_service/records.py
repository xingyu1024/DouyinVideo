# -*- coding: utf-8 -*-
"""下载记录、发布时间回填与作者统计。"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from core.domain import DOWNLOAD_KINDS, DownloadJob
from core.paths import to_data_relative

from .pacing import format_ts


class RecordMixin:
    @staticmethod
    def _media_type_of(job: DownloadJob) -> str:
        """把下载任务的 kind 映射成记录里的 media_type。

        kind 与记录侧同名，只有 image 要分档：图集首图记 image_album（作品本体），
        其余几张记 image。认不出的 kind 直接报错而不是回落成某个值 ——
        `_record_row` 会把异常记成一条 warn，而原来那句 `or "other"` 造出来的
        "other" 并不在记录白名单里，只会被存储层静默改写成 video。
        """
        if job.kind == "video":
            return "video"
        if job.kind == "image":
            return "image_album" if job.is_primary else "image"
        if job.kind in DOWNLOAD_KINDS:
            return job.kind
        raise ValueError(f"未知的下载类型：{job.kind!r}")

    def _recorded_aweme_ids(self, aweme_ids: Sequence[str]) -> set:
        """这批作品里哪些已经在下载记录中（去重依据）。"""
        db = self.db
        if db is None or not hasattr(db, "downloaded_aweme_ids"):
            return set()
        try:
            return db.downloaded_aweme_ids(aweme_ids)
        except Exception as exc:  # noqa: BLE001 - 查记录失败就退回"都没下过"
            self.ctx.log(f"读取下载记录失败：{exc}", "warn")
            return set()

    def _recorded_video_heights(self, aweme_ids: Sequence[str]) -> dict:
        """这批视频作品已下到的最高高度（aweme_id -> height），读不到给空表。"""
        db = self.db
        if db is None or not hasattr(db, "downloaded_video_heights"):
            return {}
        try:
            return db.downloaded_video_heights(aweme_ids)
        except Exception as exc:  # noqa: BLE001 - 读不到就当没有可升级的基线
            self.ctx.log(f"读取已下画质高度失败：{exc}", "warn")
            return {}

    @staticmethod
    def _published_text(create_time: Any) -> str:
        """作品发布时间（unix 秒）→ 'YYYY-MM-DD HH:MM:SS'，未知给空串。

        刻意不借 name_rule 的 datetime_format：那是文件名模板，用户把它改成
        '%Y%m%d' 就会把发布时间写成没法排序的样子。
        """
        if not create_time:
            return ""
        try:
            return format_ts(create_time, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError, OSError):
            return ""

    def _backfill_published(self, pairs: Sequence[tuple]) -> None:
        """把这次认到的发布时间补进还没有它的老记录（只在跳过分支里攒出来）。"""
        db = self.db
        if db is None or not pairs or not hasattr(db, "fill_missing_published_at"):
            return
        try:
            filled = db.fill_missing_published_at(pairs)
            if filled:
                self.ctx.log(f"补上了 {filled} 条老记录的发布时间", "info")
        except Exception as exc:  # noqa: BLE001 - 补时间失败不该影响采集
            self.ctx.log(f"回填发布时间失败：{exc}", "warn")

    def _record_row(self, job: DownloadJob, result: Any) -> Optional[Dict[str, Any]]:
        """把一个文件的结果摊成一条下载记录的字段；**不写库**。

        失败也记：一来能回答"哪个作品没下来"，二来重试时能看出上次错在哪。

        file_path 存的是**相对数据根**的串（历史库里 250 条全是这个格式）：
        写入侧现在拿到的是绝对路径，这里转回去，否则整个数据根一搬走记录就全废，
        `UNIQUE (aweme_id, file_path)` 也会把同一条作品记成两行。

        `_media_type_of` 对未知 kind 会抛，由调用方接住记成一条 warn。
        """
        if not getattr(job, "aweme_id", ""):
            return None
        record = self.last_author_record or {}
        ok = bool(getattr(result, "ok", False))
        skipped = bool(getattr(result, "skipped", False))
        return {
            "aweme_id": job.aweme_id,
            "media_type": self._media_type_of(job),
            "file_path": to_data_relative(job.dest),
            "file_size": int(getattr(result, "size", 0) or 0),
            "title": getattr(job, "title", "") or "",
            "author_sec_uid": str(record.get("sec_uid", "") or ""),
            "author_name": self.author_display_name or "",
            "width": int(getattr(job, "width", 0) or 0),
            "height": int(getattr(job, "height", 0) or 0),
            "status": "success" if ok else ("skipped" if skipped else "failed"),
            "error_message": str(getattr(result, "error", "") or ""),
            "task_run_id": self._current_run_id,
            "published_at": self._published_text(getattr(job, "create_time", 0) or 0),
        }

    def _write_records(self, rows: Sequence[Dict[str, Any]]) -> None:
        """整批记录一个事务写下去（`ConfigDB.add_download_records`）。

        逐条写的话，一批几十个文件就是几十次 COMMIT —— WAL 模式下每一次都要
        落盘，而这些记录本来就是一整批一起产生的。写库失败一律吞成一条 warn：
        记录写不进去不能影响已经下下来的文件。
        """
        db = self.db
        if db is None or not rows:
            return
        if not hasattr(db, "add_download_records"):
            # 极简替身（测试桩）只有单条接口时退回逐条，语义不变
            for row in rows:
                try:
                    db.add_download_record(**row)
                except Exception as exc:  # noqa: BLE001
                    self.ctx.log(f"写下载记录失败：{exc}", "warn")
            return
        try:
            db.add_download_records(rows)
        except Exception as exc:  # noqa: BLE001 - 记录失败不能影响下载结果
            self.ctx.log(f"批量写下载记录失败（{exc}），改逐条重写", "warn")
            saved = 0
            for row in rows:
                try:
                    db.add_download_record(**row)
                except Exception as row_exc:  # noqa: BLE001
                    self.ctx.log(f"写下载记录失败：{row_exc}", "warn")
                else:
                    saved += 1
            if saved < len(rows):
                self.ctx.log(f"批量写记录降级后仍丢了 {len(rows) - saved} 条", "warn")

    def _commit_downloaded_only(self) -> None:
        """异常中止时只补记已经成功下载的作品数，不碰 video/image/last_collect_at。"""
        record = self.last_author_record
        delta = len(self._downloaded_ids)
        if record is None or self.author_registry is None or not delta:
            return
        try:
            self.last_author_record = self.author_registry.add_downloaded(record, delta)
        except Exception as exc:  # noqa: BLE001 - 统计失败不影响已下载的文件
            self.ctx.log(f"补记已下载数失败：{exc}", "warn")

    def _commit_author_stats(self) -> None:
        """任务收尾：回填本次采集的作品构成与新增下载数。"""
        record = self.last_author_record
        if record is None or self.author_registry is None:
            return
        try:
            self.last_author_record = self.author_registry.update_stats(
                record,
                video_count=self._media_counts.get("video", 0),
                image_count=self._media_counts.get("image", 0),
                downloaded_delta=len(self._downloaded_ids),
            )
            # 这次没出错就把上次的失败标记摘掉，否则清单上的小红点会一直挂着，
            # 明明已经跑成功了还显示"上次失败"。有错时保留，清理由 _clear_error 负责。
            latest = self.last_author_record or {}
            if not self.last_error and latest.get("last_error"):
                self.author_registry.clear_error(latest)
                self.last_author_record = self.db.get_author(latest["id"]) or latest
        except Exception as exc:  # noqa: BLE001 - 统计失败不影响已下载的文件
            self.ctx.log(f"回填作者统计失败：{exc}", "warn")
