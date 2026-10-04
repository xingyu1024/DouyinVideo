# -*- coding: utf-8 -*-
"""旧 config.json / config.ini 一次性导入 mixin。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.paths import APP_ROOT

from .constants import DEFAULT_NAME_RULE, LIST_TYPES, _to_int

# 旧配置只可能躺在源码树里，是迁移期的读取目标，不该跟着数据根跑。
# 刻意不从 core.storage 门面重导出：测试必须补丁本模块自己的全局，
# 否则“补门面、这里读自己的变量”会静默失效。
LEGACY_JSON = APP_ROOT / "config" / "config.json"
LEGACY_INI = APP_ROOT / "config.ini"


class LegacyImportMixin:
    """ConfigDB 的旧配置迁移能力。"""

    def import_legacy(self) -> Optional[str]:
        """从 config/config.json 或 config.ini 导入一次，返回来源描述；无可导入返回 None。"""
        if LEGACY_JSON.exists():
            if self._import_json(LEGACY_JSON):
                return str(LEGACY_JSON)
        if LEGACY_INI.exists():
            if self._import_ini(LEGACY_INI):
                return str(LEGACY_INI)
        return None

    def _import_json(self, path: Path) -> bool:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return False

        cfg = data.get("config", {}) or {}
        nr = cfg.get("NameRule", {}) or {}
        ds = cfg.get("DownloadSettings", {}) or {}

        self.save_name_rule(
            datetime_format=nr.get("datetimeformat", DEFAULT_NAME_RULE["datetime_format"]),
            desc_length=_to_int(nr.get("desclength"), 50),
            video_name=nr.get("videoname", DEFAULT_NAME_RULE["video_name"]),
            image_name=nr.get("imagename", DEFAULT_NAME_RULE["image_name"]),
            image_album_name=nr.get("imagealbumname", DEFAULT_NAME_RULE["image_album_name"]),
        )
        self.save_download_settings(
            user_avatar_download=_to_int(ds.get("useravatardownload", 0)),
            video_cover_download=_to_int(ds.get("videocoverdownload", 0)),
            video_music_download=_to_int(ds.get("videomusicdownload", 0)),
            video_desc_download=_to_int(ds.get("videodescdownload", 0)),
            image_music_download=_to_int(ds.get("imagemusicdownload", 0)),
            image_desc_download=_to_int(ds.get("imagedescdownload", 0)),
            quick_download=_to_int(ds.get("quickdownload", 0)),
            frontpage_only=_to_int(ds.get("frontpageonly", 0)),
            force_best_quality=_to_int(ds.get("forcebestquality", 0)),
            init_url=ds.get("initurl", ""),
        )

        cookies = self.parse_cookie_text(ds.get("cookie", "") or "")
        if cookies:
            self.save_cookies(cookies)

        # 兼容两种历史结构：download_lists 字典，或 download_list 扁平数组
        lists = data.get("download_lists")
        if isinstance(lists, dict):
            for list_type in LIST_TYPES:
                for item in lists.get(list_type, []) or []:
                    url = (item or {}).get("url")
                    if url:
                        self.add_download_item(list_type, url, (item or {}).get("remark", ""))
        elif isinstance(lists, list):
            self._import_flat_list(lists)
        flat = data.get("download_list")
        if isinstance(flat, list):
            self._import_flat_list(flat)
        return True

    def _import_flat_list(self, items: List[Dict[str, Any]]) -> None:
        """把 [{type:'主页', url:...}] 这种扁平数组导入，type 里可能带 [ERROR:...] 前缀。"""
        mapping = {"主页": "home", "home": "home", "喜欢": "like", "like": "like",
                   "合集": "collection", "collection": "collection"}
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_type = str(item.get("type", "") or "")
            error = ""
            if raw_type.startswith("[ERROR:"):
                end = raw_type.find("]")
                if end != -1:
                    error = raw_type[6:end]
                    raw_type = raw_type[end + 1:]
            list_type = mapping.get(raw_type.strip(), "home")
            url = item.get("url")
            if not url:
                continue
            self.add_download_item(list_type, url, raw_type.strip())
            if error:
                self.mark_download_error(url, error)

    def _import_ini(self, path: Path) -> bool:
        try:
            import configparser

            raw = path.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                # 老 config.ini 多数是中文 Windows 的 GBK/GB18030。先按 GB18030
                # 硬试（它是 GBK 的超集，能可靠覆盖这些文件），比 chardet 更准：
                # chardet 对短文本经常给出高置信度的错误猜测（实测把 GBK 认成
                # MacRoman），照它解码会静默产出乱码。GB18030 失败再退回 chardet
                # 兜底，最后才用 replace 保证不因编码问题整份导入失败。
                try:
                    text = raw.decode("gb18030")
                except UnicodeDecodeError:
                    import chardet

                    enc = chardet.detect(raw)["encoding"] or "utf-8"
                    text = raw.decode(enc, errors="replace")

            cf = configparser.RawConfigParser()
            cf.read_string(text)

            def get(section, option, default=""):
                try:
                    return cf.get(section, option)
                except Exception:
                    return default

            self.save_name_rule(
                datetime_format=get("NameRule", "dateTimeFormat",
                                    DEFAULT_NAME_RULE["datetime_format"])
                or get("NameRule", "datetimeformat", DEFAULT_NAME_RULE["datetime_format"]),
                desc_length=_to_int(get("NameRule", "descLength", "50")
                                    or get("NameRule", "desclength", "50"), 50),
                video_name=get("NameRule", "videoName") or get("NameRule", "videoname")
                or DEFAULT_NAME_RULE["video_name"],
                image_name=get("NameRule", "imageName") or get("NameRule", "imagename")
                or DEFAULT_NAME_RULE["image_name"],
                image_album_name=get("NameRule", "imageAlbumName")
                or get("NameRule", "imagealbumname")
                or DEFAULT_NAME_RULE["image_album_name"],
            )
            self.save_download_settings(
                user_avatar_download=_to_int(get("DownloadSettings", "userAvatarDownload", "0")),
                video_cover_download=_to_int(get("DownloadSettings", "videoCoverDownload", "0")),
                video_music_download=_to_int(get("DownloadSettings", "videoMusicDownload", "0")),
                video_desc_download=_to_int(get("DownloadSettings", "videoDescDownload", "0")),
                image_music_download=_to_int(get("DownloadSettings", "imageMusicDownload", "0")),
                image_desc_download=_to_int(get("DownloadSettings", "imageDescDownload", "0")),
                quick_download=_to_int(get("DownloadSettings", "quickDownload", "0")),
                frontpage_only=_to_int(get("DownloadSettings", "frontpageOnly", "0")),
                force_best_quality=_to_int(get("DownloadSettings", "forceBestQuality", "0")),
                init_url=get("DownloadSettings", "initURL")
                or get("DownloadSettings", "initurl", ""),
            )
            cookies = self.parse_cookie_text(get("DownloadSettings", "cookie", ""))
            if cookies:
                self.save_cookies(cookies)
            return True
        except Exception:
            return False
