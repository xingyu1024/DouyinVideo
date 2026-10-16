# -*- coding: utf-8 -*-
"""应用版本号：**由 `packaging/sync_version.py` 从 `pyproject.toml` 同步，别手改**。

为什么不让内核自己去读 `pyproject.toml`：冻结态根本没有那个文件（PyInstaller
不收集仓库根的构建清单）；`importlib.metadata` 也走不通 —— 项目是
`package-mode = false`，虚拟环境里没有 douyinvideo 的 dist-info 可查。
所以这里放一份**派生**常量：真源只有一个（pyproject.toml），派生文件由脚本刷，
三处一致由 `tools/test_packaging.py` 断言，漂了就红。
"""

APP_VERSION = "1.0.12"
