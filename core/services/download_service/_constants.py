# -*- coding: utf-8 -*-
"""下载服务的模式、接口与等待常量。"""

# 任务模式 -> 中文名。**全仓唯一一份**：core 自己打日志与收尾播报用它，
# `app/api` 把它经 `/api/bootstrap` 的 `modes` 下发，界面记录页的「类型」列也读
# 那份（历史上有过三份表：core 一份、app 一份、RecordsView 手抄一份，同一次任务
# 在任务条和记录页叫两个名字，且 `refresh` 那条谁都没覆盖）。
#
# 键是 `task_run.task_type` 的全集，不只 core 直接跑的那五个：batch / authors /
# author / refresh 由 app 层按 mode 分派，但它们的**名字**属于同一张表。
MODE_LABELS = {
    "home": "主页作品",
    "like": "喜欢作品",
    "my_like": "我的喜欢",
    "favorite": "我的收藏",
    "collection": "作品合集",
    "single": "单条作品",
    "batch": "清单批量",
    # 两个"批量"是两张表：batch 读 download_list（命令行手加的待办地址），
    # authors 读 author（界面「主页清单」里已建档的主播）。
    "authors": "主页批量",
    # author 不下载任何东西：开一次页面认出身份就收工，作品留到以后采
    "author": "加入主页清单",
    # refresh 只读计数：逐个开主页看作品数涨没涨，同样不下一个文件
    "refresh": "检测更新",
}

# 磁盘目录名。**别跟上面那张表合并**：目录是落盘约定（用户磁盘上已经躺着
# 「主页/」「喜欢/」「收藏/」「合集/」），改一个显示名不该连带把老目录变成孤儿；
# 反过来 `save_dir` 的越界校验与权威目录集合（core.services.author_service.MODE_DIRS）
# 也按这四个名字判。
MODE_DIRS = {
    "home": "主页",
    "like": "喜欢",
    "collection": "合集",
    "favorite": "收藏",
    # 单条作品落在主页目录下：它本来就属于某个作者的主页
    "single": "主页",
}

# 各模式要监听的接口路径
LISTEN_PATHS = {
    "home": "/aweme/v1/web/aweme/post/",
    "like": "/aweme/v1/web/aweme/favorite/",
    "favorite": "/aweme/v1/web/aweme/listcollection/",
    # 单条作品：详情页自己的数据接口（见 service.py 的 `_await_single_detail`）
    "single": "/aweme/v1/web/aweme/detail/",
}

MAX_EMPTY_ROUNDS = 6

# 合集接口翻页的硬上限（每页 count=10，1000 页 = 1 万条）。正常情况下 has_more
# 会自己变 false，这道闸兜的是接口行为不对的那一种：游标不推进、或来回给同一个
# 值 —— 那种循环不会报错，只会一直翻下去重下同一批作品（见 collect.py 的
# `_download_from_api`）。
MAX_COLLECTION_PAGES = 1000

# 撞见人机验证时等人处理多久。人工过滑块本来就要十几秒到几十秒，180 秒给的是
# "人去倒杯水回来还能接上"的余量；超时之后按老路继续重试，最终仍会报
# 「连续 N 次未获取到数据」——不把一次任务永远挂在等待上。
CAPTCHA_WAIT = 180.0
CAPTCHA_POLL = 3.0              # 探测间隔：一次 evaluate 很轻，但 3 秒足够反应
SELF_URL = "https://www.douyin.com/user/self"
FAVORITE_URL = "https://www.douyin.com/user/self?showTab=favorite_collection"

# 导航后的等待时长。BrowserPort.goto() 只等 DOMContentLoaded，而抖音的作品
# 数据是页面加载后再由 XHR 填进来的；立刻取 front_page_data() 会拿到空壳。
# 这里刻意用固定等待而不是 wait_for_function：接口路径与渲染时机随版本变化，
# 绑死选择器/接口反而更脆。数值是实测够用的下限，抽成常量便于统一调整。
SETTLE_AFTER_GOTO = 2.0       # 主页/作品页：等 SSR 数据就位
SETTLE_AFTER_TAB_SWITCH = 5.0  # 切到「喜欢/收藏」标签：等新一页 XHR 回来

# 等首屏 SSR 的轮询间隔（只用在 `_await_front_page`）：数据随 HTML 一起下来的
# 时候第一下就在，死等 SETTLE_AFTER_GOTO 整两秒纯属浪费。**上限没放松** ——
# 轮询到 SETTLE_AFTER_GOTO 就放弃，最坏情况与以前一致。
SSR_POLL_INTERVAL = 0.2

# 单条作品详情 XHR 的**额外**等待上限（在 SETTLE_AFTER_GOTO 之后）。
# 作品页那条 /aweme/v1/web/aweme/detail/ 未必在 settle 窗口内回来，多给几秒；
# 这只是补充轮询，正常情况第一下就命中（响应是导航过程中缓存下来的）。
SINGLE_DETAIL_WAIT = 3.0

__all__ = [
    "MODE_LABELS",
    "MODE_DIRS",
    "LISTEN_PATHS",
    "MAX_EMPTY_ROUNDS",
    "MAX_COLLECTION_PAGES",
    "CAPTCHA_WAIT",
    "CAPTCHA_POLL",
    "SELF_URL",
    "FAVORITE_URL",
    "SETTLE_AFTER_GOTO",
    "SETTLE_AFTER_TAB_SWITCH",
    "SSR_POLL_INTERVAL",
    "SINGLE_DETAIL_WAIT",
]
