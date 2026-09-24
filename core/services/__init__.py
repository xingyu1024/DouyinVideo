# -*- coding: utf-8 -*-
"""
服务层：用例编排。

只依赖 core/ports.py 里的抽象，不 import playwright / requests / rich。
"""

from .download_service import DownloadService, MODE_LABELS

__all__ = ["DownloadService", "MODE_LABELS"]
