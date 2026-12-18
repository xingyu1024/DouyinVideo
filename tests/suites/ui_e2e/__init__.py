# -*- coding: utf-8 -*-
"""真实 Electron 外壳的端到端场景。"""

from .api_surface import check_api_surface
from .harness import Desktop, clean_env
from .interface import check_interface
from .seed import seed

__all__ = [
    "Desktop",
    "check_api_surface",
    "check_interface",
    "clean_env",
    "seed",
]
