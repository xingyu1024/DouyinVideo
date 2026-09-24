# -*- coding: utf-8 -*-
"""
项目入口（薄启动器）。

真正的实现在 app/main.py：

    python main.py                 交互菜单
    python main.py home --url ...  直接下载主页作品
    python main.py set thread_count 8
    python main.py show

也可以直接运行：python app/main.py
"""

import sys

# 先于一切：修 Windows 控制台编码 + 清代理（见 app/bootstrap.py）
from app.bootstrap import fix_windows_encoding, strip_proxy_env  # noqa: E402

fix_windows_encoding()
strip_proxy_env()

from app.main import main

if __name__ == "__main__":
    sys.exit(main())
