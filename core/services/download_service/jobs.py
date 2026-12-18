# -*- coding: utf-8 -*-
"""目录、文件名与下载任务生成。"""

from __future__ import annotations

import os
from typing import List, Optional

from core.domain import AuthorInfo, DownloadJob, MediaItem
from core.naming import ensure_dir, render, sanitize, truncate_desc
from core.paths import data_path

from ._constants import MODE_DIRS
from .pacing import format_ts


class JobsMixin:
    def _build_jobs(self, item: MediaItem, directory: Optional[str] = None,
                    overwrite: bool = False) -> List[DownloadJob]:
        """一个作品 → 若干下载任务（主文件 + 封面/音乐）。描述文本另外单独写。

        overwrite=True 只打在视频本体任务上：画质升级时重下这一条、就地覆盖同名旧
        文件；封面/音乐/描述仍是"存在即跳过"，不跟着重下。
        """
        jobs: List[DownloadJob] = []
        base_dir = directory or self._directory_for_item(item)
        ensure_dir(base_dir)
        # 文件名一律用作品数据自带的昵称（即下载当时看到的名字），不用档案里的
        # 当前昵称：昵称改了只同步目录名，磁盘上已下载的文件不做重命名。
        author_name = item.author.safe_name

        desc_short = truncate_desc(item.desc, int(self.name_rule.get("desc_length", 50) or 50))
        create_time = ""
        if item.create_time:
            try:
                create_time = format_ts(
                    item.create_time,
                    self.name_rule.get("datetime_format") or "%Y%m%d%H%M%S",
                )
            except Exception:
                create_time = ""
        variables = {
            "authorName": author_name,
            "desc": desc_short,
            "id": item.aweme_id,
            "createTime": create_time,
        }

        if item.is_video:
            variables.update(
                {
                    "resolutionWidth": item.width,
                    "resolutionHeight": item.height,
                    "ratio": item.ratio,
                }
            )
            title = render(self.name_rule.get("video_name") or "%authorName_%desc_%id",
                           variables)
            if item.video_url:
                jobs.append(
                    DownloadJob(
                        url=item.video_url,
                        urls=list(item.video_urls),
                        dest=os.path.join(base_dir, f"{title}.mp4"),
                        kind="video",
                        title=f"{title}.mp4",
                        aweme_id=item.aweme_id,
                        is_primary=True,     # 视频本体：下载记录以它为准
                        min_size=int(self.settings.get("min_file_size_kb", 1) or 0) * 1024,
                        width=item.width,
                        height=item.height,
                        create_time=item.create_time,
                        overwrite=overwrite,   # 画质升级时仅视频本体覆盖旧文件
                    )
                )
            if self.settings.get("video_cover_download") and item.cover_url:
                jobs.append(
                    DownloadJob(url=item.cover_url,
                                dest=os.path.join(base_dir, f"{title}.jpeg"),
                                kind="cover", title=f"{title}.jpeg",
                                aweme_id=item.aweme_id, min_size=0,
                                create_time=item.create_time)
                )
            if self.settings.get("video_music_download") and item.music_url:
                music_name = f"{title}_{sanitize(item.music_name)}.mp3"
                jobs.append(
                    DownloadJob(url=item.music_url,
                                dest=os.path.join(base_dir, music_name),
                                kind="music", title=music_name,
                                aweme_id=item.aweme_id, min_size=0,
                                create_time=item.create_time)
                )
            if self.settings.get("video_desc_download") and item.desc:
                self._write_text(os.path.join(base_dir, f"{title}.txt"), item.desc)
        else:
            album = render(
                self.name_rule.get("image_album_name") or "%authorName_%desc_%id", variables
            )
            album_dir = os.path.join(base_dir, album)
            ensure_dir(album_dir)
            for index, image in enumerate(item.images, start=1):
                image_vars = dict(variables)
                image_vars.update(
                    {
                        "basename": sanitize(image.basename) or f"{index:02d}",
                        "resolutionWidth": image.width,
                        "resolutionHeight": image.height,
                    }
                )
                name = render(self.name_rule.get("image_name") or "%basename", image_vars)
                jobs.append(
                    DownloadJob(url=image.url,
                                dest=os.path.join(album_dir, f"{name}.jpeg"),
                                kind="image", title=f"{name}.jpeg",
                                aweme_id=item.aweme_id,
                                is_primary=(index == 1),  # 首图代表整个图集
                                min_size=0,
                                width=image.width,
                                height=image.height,
                                create_time=item.create_time)
                )
            if self.settings.get("image_music_download") and item.music_url:
                music_name = f"{sanitize(item.music_name)}.mp3"
                jobs.append(
                    DownloadJob(url=item.music_url,
                                dest=os.path.join(album_dir, music_name),
                                kind="music", title=music_name,
                                aweme_id=item.aweme_id, min_size=0,
                                create_time=item.create_time)
                )
            if self.settings.get("image_desc_download") and item.desc:
                self._write_text(os.path.join(album_dir, f"{album}.txt"), item.desc)
        return jobs

    def _directory_for_item(self, item: MediaItem) -> str:
        """按当前任务模式推断保存目录（合集由调用方直接指定）。

        作品数据里的昵称可能是改名前的旧值，这里统一用本次任务认定的作者名，
        否则会出现「目录已经改成新昵称、但新下载的文件又被塞回旧目录」的裂缝。
        """
        mode = getattr(self, "_current_mode", "home")
        return self._directory(mode, self.author_display_name or item.author.safe_name)

    def _directory(self, mode: str, author: str, album: str = "") -> str:
        """拼出保存目录：根目录 / 模式目录 / 作者目录 [/ 合集名]。

        根目录优先取档案自己的覆写值（主页清单里「修改 → 保存位置」写进去的），
        没有覆写才回落到全局 save_dir。覆写只影响**后续**下载写到哪里，
        已经下好的文件不会被搬动（见 docs/ui.md §2「修改对话框」与 docs/data-layer.md §5）。

        最后一步补成绝对路径：save_dir 可以是相对串，直接交给 OS 就按 **CWD** 解析，
        而读取侧（/api/media、打开目录）按数据根还原。源码态两者重合看不出问题，
        冻结态 exe 的工作目录是用户点开的地方，产物会散到数据根以外（打包设计稿 M2b）。
        """
        record = self.last_author_record
        override = ""
        if isinstance(record, dict):
            override = str(record.get("save_dir") or "").strip()
        save_dir = override or (self.settings.get("save_dir") or "video").strip() or "video"
        parts = [save_dir, MODE_DIRS.get(mode, "主页")]
        if mode == "collection":
            parts.append(author)
            if album:
                parts.append(album)
        else:
            parts.append(author)
        return ensure_dir(data_path(os.path.join(*parts)))

    def _download_avatar(self, author: AuthorInfo, directory: str) -> None:
        if not self.settings.get("user_avatar_download") or not author.avatar_url:
            return
        ext = os.path.splitext(author.avatar_url.split("?")[0])[-1] or ".jpeg"
        # 头像文件名也走模板（默认 %authorName），与作品文件一样不随改名追溯修改
        name = render(
            self.name_rule.get("avatar_name") or "%authorName",
            {"authorName": author.safe_name},
        ) or author.safe_name
        job = DownloadJob(
            url=author.avatar_url,
            dest=os.path.join(directory, f"{name}{ext}"),
            kind="avatar",
            title=f"{name}{ext}",
            min_size=0,
        )
        if self.pool:
            self.pool.run([job], message="头像")

    @staticmethod
    def _write_text(path: str, content: str) -> None:
        try:
            if os.path.exists(path):
                return
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError:
            pass
