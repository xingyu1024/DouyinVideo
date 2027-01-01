# -*- coding: utf-8 -*-
"""
主页档案（author 表）测试。

用法：python tests/test_author.py

全部写操作都在临时数据库 + 临时目录上进行，不会动真实的 config/config.db 与 video/。
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.domain import AuthorInfo  # noqa: E402
from core.services.author_service import (  # noqa: E402
    AuthorRegistry,
    find_record_by_url,
    records_as_rows,
)
from core.storage import ConfigDB  # noqa: E402

from tests.testkit import check, finish, section  # noqa: E402


def seed_dir(root: str, mode: str, folder: str, files=("v1.mp4", "v2.mp4")):
    path = os.path.join(root, mode, folder)
    os.makedirs(path, exist_ok=True)
    for name in files:
        Path(path, name).write_text("x", encoding="utf-8")
    return path


def make_author(sec_uid="MS4wLjABAAAA_uid1", nickname="旧昵称", count=0):
    return AuthorInfo(
        sec_uid=sec_uid,
        user_id="123456",
        short_id="8888",
        nickname=nickname,
        avatar_url="https://p/a.jpeg",
        aweme_count=count,
    )


def scenario_create_and_identify():
    section("[1] 首次访问：建档并识别身份")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        reg = AuthorRegistry(db, save_dir=os.path.join(td, "video"))

        record = reg.sync(make_author(nickname="一只懒羊羊", count=42),
                          homepage_url="https://v.douyin.com/IeEF0PksEe4/")
        check("建档成功", record is not None)
        check("以 sec_uid 为主键", record["sec_uid"] == "MS4wLjABAAAA_uid1")
        check("昵称入库", record["nickname"] == "一只懒羊羊")
        check("作品总数入库", record["total_works"] == 42, record)
        check("短链不落地，存的是展开后的长链",
              record["homepage_url"].endswith("MS4wLjABAAAA_uid1"), record)
        check("规范化链接已生成", record["canonical_url"].endswith("MS4wLjABAAAA_uid1"))
        check("两个日期都有值", bool(record["created_at"]) and bool(record["updated_at"]))
        check("档案总数 1", db.author_count() == 1)

        again = reg.sync(make_author(nickname="一只懒羊羊", count=42),
                         homepage_url="https://v.douyin.com/IeEF0PksEe4/")
        check("重复访问不新增", db.author_count() == 1, db.author_count())
        check("仍是同一条", again["id"] == record["id"])

        section("[2] 作者信息不完整时不建档")
        check("缺 sec_uid", reg.sync(AuthorInfo(nickname="匿名")) is None)
        check("传 None", reg.sync(None) is None)
        check("没有产生脏数据", db.author_count() == 1, db.author_count())

        section("[2b] 老库里存的短链：再同步一次就换成长链")
        legacy = db.upsert_author(sec_uid="MS4wLjABAAAA_old", nickname="老库主播",
                                  homepage_url="https://v.douyin.com/oldlink/")
        check("种子里确实是短链",
              legacy["homepage_url"].startswith("https://v.douyin.com/"), str(legacy))
        healed = reg.sync(make_author(sec_uid="MS4wLjABAAAA_old", nickname="老库主播"),
                          homepage_url="https://v.douyin.com/oldlink/")
        check("短链被展开后的长链替掉",
              healed["homepage_url"].endswith("MS4wLjABAAAA_old"), str(healed))

        section("[3] 按 URL 反查档案（供失败标记使用）")
        found = find_record_by_url(db, "https://www.douyin.com/user/MS4wLjABAAAA_uid1")
        check("规范化长链能查到", found is not None and found["id"] == record["id"], str(found))
        found2 = find_record_by_url(db, "https://www.douyin.com/user/MS4wLjABAAAA_uid1?tt=1")
        check("带参数的长链也能查到（靠 sec_uid 兜住）",
              found2 is not None and found2["id"] == record["id"], str(found2))
        check("短链不再能反查：清单里不存短链，反查得用展开后的地址",
              find_record_by_url(db, "https://v.douyin.com/IeEF0PksEe4/") is None)
        db.close()


def scenario_nickname_change():
    section("[4] 昵称改名：磁盘目录同步改名")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        save_dir = os.path.join(td, "video")
        reg = AuthorRegistry(db, save_dir=save_dir)

        old = seed_dir(save_dir, "主页", "旧昵称")
        seed_dir(save_dir, "喜欢", "旧昵称", files=("like1.mp4",))

        reg.sync(make_author(nickname="旧昵称"))
        check("旧目录存在", os.path.isdir(old))
        db.add_download_record(aweme_id="rename-1", media_type="video", file_path="x.mp4",
                               author_sec_uid="MS4wLjABAAAA_uid1", author_name="旧昵称")
        record = reg.sync(make_author(nickname="新昵称"))

        check("数据库昵称已更新", record["nickname"] == "新昵称", record)
        check("旧昵称留档", record["nickname_prev"] == "旧昵称", record)
        check("folder_name 同步", record["folder_name"] == "新昵称", record)
        check("主页目录已改名", os.path.isdir(os.path.join(save_dir, "主页", "新昵称")))
        check("旧主页目录已消失", not os.path.exists(old))
        check("喜欢目录同步改名",
              os.path.isdir(os.path.join(save_dir, "喜欢", "新昵称")))
        check("文件跟着搬走",
              os.path.exists(os.path.join(save_dir, "主页", "新昵称", "v1.mp4")))
        check("喜欢里的文件保留",
              os.path.exists(os.path.join(save_dir, "喜欢", "新昵称", "like1.mp4")))

        history = db.get_author_nickname_history(record["id"])
        check("改名履历落库", len(history) == 1, history)
        check("履历记录新旧名", history[0]["old_name"] == "旧昵称"
              and history[0]["new_name"] == "新昵称", history[0])
        check("履历标记已改名", history[0]["renamed"] == 1)
        stored_name = db.conn.execute(
            "SELECT author_name FROM download_record WHERE aweme_id = 'rename-1'"
        ).fetchone()["author_name"]
        check("下载记录里的主播名跟着同步（记录页/筛选不再停在旧名）",
              stored_name == "新昵称", stored_name)

        before = record["updated_at"]
        same = reg.sync(make_author(nickname="新昵称"))
        check("同名再次访问不改 history", len(db.get_author_nickname_history(same["id"])) == 1)
        check("同名不再碰磁盘", same["updated_at"] == before, (before, same["updated_at"]))
        db.close()


def scenario_merge_and_missing_dir():
    section("[5] 改名时目标目录已存在：合并而非覆盖")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        save_dir = os.path.join(td, "video")
        reg = AuthorRegistry(db, save_dir=save_dir)

        seed_dir(save_dir, "主页", "旧名", files=("a.mp4", "b.mp4"))
        existing = seed_dir(save_dir, "主页", "新名", files=("b.mp4", "c.mp4"))
        Path(existing, "b.mp4").write_text("old-content", encoding="utf-8")

        reg.sync(make_author(nickname="旧名"))
        record = reg.sync(make_author(nickname="新名"))
        merged = os.path.join(save_dir, "主页", "新名")
        check("a.mp4 并入", os.path.exists(os.path.join(merged, "a.mp4")))
        check("同名文件保留目标侧原内容",
              Path(merged, "b.mp4").read_text(encoding="utf-8") == "old-content")
        check("c.mp4 未被删", os.path.exists(os.path.join(merged, "c.mp4")))
        check("数据库仍完成改名", record["nickname"] == "新名")

        section("[6] 磁盘上没有目录时改名只动数据库")
        reg2 = AuthorRegistry(db, save_dir=os.path.join(td, "empty"))
        record2 = reg2.sync(make_author(nickname="新名2"))
        check("昵称仍更新", record2["nickname"] == "新名2")
        check("履历标记未改名",
              db.get_author_nickname_history(record2["id"])[0]["renamed"] == 0)
        db.close()


def scenario_stats_and_link():
    section("[7] 统计回填")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        reg = AuthorRegistry(db, save_dir=os.path.join(td, "video"))

        record = reg.sync(make_author(nickname="统计君", count=100))
        updated = reg.update_stats(record, video_count=80, image_count=20, downloaded_delta=5)
        check("视频数", updated["video_count"] == 80, updated)
        check("图文数", updated["image_count"] == 20, updated)
        check("已下载数", updated["downloaded_count"] == 5, updated)
        check("采集时间有值", bool(updated["last_collect_at"]), updated)
        check("作品总数未被统计覆盖", updated["total_works"] == 100, updated)

        updated = reg.update_stats(record, video_count=3, image_count=1, downloaded_delta=2)
        check("采集数是覆盖不是累加", updated["video_count"] == 3, updated)
        check("已下载数累加", updated["downloaded_count"] == 7, updated)

        reg.update_stats(record, video_count=0, image_count=0, downloaded_delta=0)
        reg.mark_error(record, "数据加载异常")
        row = db.get_author(record["id"])
        check("错误标记写入", row["last_error"] == "数据加载异常", row)
        reg.clear_error(record)
        check("错误标记清除", db.get_author(record["id"])["last_error"] is None)

        section("[8] 清单条目关联档案")
        db.add_download_item("home", "https://v.douyin.com/zzz/", "备注")
        item = db.get_download_list(only_enabled=False)[0]
        db.link_list_author(item["id"], record["id"])
        item = db.get_download_list(only_enabled=False)[0]
        check("author_id 已写入", item["author_id"] == record["id"], item)

        db.remove_author(record["id"])
        item = db.get_download_list(only_enabled=False)[0]
        check("删档案后清单仍存在", item is not None)
        check("author_id 自动置空", item["author_id"] is None, item)
        db.close()


def scenario_rows_for_ui():
    section("[9] UI 表格数据（不含两个内部日期）")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        reg = AuthorRegistry(db, save_dir=os.path.join(td, "video"))
        reg.sync(make_author(nickname="界面君", count=7))
        rows = records_as_rows(db.get_authors())
        check("只有一条", len(rows) == 1, rows)
        row = rows[0]
        check("不含 created_at", "created_at" not in row, row)
        check("不含 updated_at", "updated_at" not in row, row)
        check("UI 需要的字段齐全",
              {"nickname", "sec_uid", "homepage_url", "total_works", "video_count",
               "image_count", "downloaded_count"}.issubset(row), row)

        db.set_author_enabled(row["id"], False)
        check("停用后默认列表为空", db.get_authors() == [])
        check("全部列表仍有一条", len(db.get_authors(only_enabled=False)) == 1)
        db.close()


def scenario_front_page_fields():
    """SSR 字段命名不统一：蛇形 / 驼峰都要认，主键取不到时用地址兜底。

    真机踩过：页面给的是 `secUid`（驼峰），老解析只认 `sec_uid`，
    结果昵称拿到了、主键丢了 —— `sync()` 拒绝建档，主页清单一直是空的。
    """
    section("[10] 主页 SSR 解析：驼峰字段与 sec_uid 兜底")
    from core.url_parser import extract_sec_uid  # noqa: E402

    camel = {"user": {"user": {
        "secUid": "MS4wLjABAAAAcamel", "uid": 7001, "nickname": "一只懒羊羊",
        "awemeCount": 101,
    }}}
    author = AuthorInfo.from_front_page(camel, fallback_sec_uid="不该被用到")
    check("驼峰 secUid 能取到", author and author.sec_uid == "MS4wLjABAAAAcamel", author)
    check("驼峰 awemeCount 能取到", author and author.aweme_count == 101, author)
    check("驼峰 uid 转成字符串", author and author.user_id == "7001", author)

    snake = {"user": {"user": {"sec_uid": "MS4wLjABAAAA_snake", "nickname": "黑色闪光"}}}
    author = AuthorInfo.from_front_page(snake)
    check("蛇形 sec_uid 仍然认", author and author.sec_uid == "MS4wLjABAAAA_snake", author)

    # 本人页（/user/self）是第三种长相：根只有一个 `app`，人在 app.user.info 里。
    # 2026-10-07 拿真页面量出来的（整页 82 万字符、顶层只有 app 一个键）。
    # 这条以前一条路径都不命中 → 返回 None → 侧栏头像永远是空的，画出来是昵称首字符。
    self_page = {"app": {"user": {
        "isLogin": True, "statusCode": 0,
        "info": {
            "secUid": "MS4wLjABAAAAself", "uid": "7500068716793824314",
            "nickname": "🍡",
            "avatar300Url": "https://p3-pc-sign.douyinpic.com/aweme-avatar/x"
                            "~tplv-8yspqt5zfm-300x300.webp?x-expires=1700000000",
            "avatarUrl": "https://p3-pc-sign.douyinpic.com/aweme/100x100/y.jpeg",
        },
    }}}
    author = AuthorInfo.from_front_page(self_page)
    check("本人页那种 app.user.info 的层能认出来（以前整页解析成 None，头像一直空）",
          author is not None and author.nickname == "🍡", author)
    check("头像取 300 那张（不是 100x100，也不是空）",
          author is not None
          and author.avatar_url.startswith("https://p3-pc-sign.douyinpic.com/aweme-avatar/"),
          author.avatar_url if author else None)
    check("本人页的 secUid 也拿得到（界面上「打开我的主页」要用）",
          author is not None and author.sec_uid == "MS4wLjABAAAAself", author)
    check("别人的主页不受影响（app.user.info 缺席时照旧走 user.user）",
          AuthorInfo.from_front_page(camel).nickname == "一只懒羊羊")

    # 只有昵称、没有主键：靠地址里的那一段兜底
    lossy = {"aweme": {"detail": {"authorInfo": {"nickname": "无名氏"}}}}
    page = "https://www.douyin.com/user/MS4wLjABAAAAfromurl"
    author = AuthorInfo.from_front_page(lossy, fallback_sec_uid=extract_sec_uid(page))
    check("字段缺失时用地址里的 sec_uid 兜底",
          author and author.sec_uid == "MS4wLjABAAAAfromurl", author)
    check("昵称仍然取得到", author and author.nickname == "无名氏", author)

    # 两层候选都像用户对象时，优先挑带主键的那个（命中错的层会丢 sec_uid）
    both = {
        "user": {"user": {"nickname": "空壳用户"}},
        "aweme": {"detail": {"authorInfo": {
            "secUid": "MS4wLjABAAAAreal", "nickname": "真作者",
        }}},
    }
    author = AuthorInfo.from_front_page(both)
    check("候选里优先选带主键的节点",
          author and author.sec_uid == "MS4wLjABAAAAreal", author)

    check("地址里抠 sec_uid：带查询串",
          extract_sec_uid("https://www.douyin.com/user/ABC?showTab=like") == "ABC")
    check("地址里抠 sec_uid：老分享域",
          extract_sec_uid("https://www.iesdouyin.com/share/user/XYZ?u_code=1") == "XYZ")
    check("作品地址抠不出 sec_uid（返回空而不是乱猜）",
          extract_sec_uid("https://www.douyin.com/video/123") == "")

    # 兜底真的能让档案建起来（这才是这个 bug 的终点）
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        reg = AuthorRegistry(db, save_dir=os.path.join(td, "video"))
        only_nickname = {"user": {"user": {"nickname": "只有昵称"}}}
        author = AuthorInfo.from_front_page(
            only_nickname, fallback_sec_uid=extract_sec_uid(page)
        )
        record = reg.sync(author, homepage_url=page)
        check("靠兜底能建成档（以前这里返回 None）", record is not None, record)
        check("库里真的有这条档案", len(db.get_authors()) == 1, db.get_authors())

        # 主键和地址都拿不到时，仍然拒绝建档（没有主键没法去重）
        check("主键与地址都没有时不建档",
              reg.sync(AuthorInfo(nickname="没主键"), homepage_url="") is None)
        db.close()


def scenario_front_page_identity_guard():
    """页面里有多个用户节点时，**地址栏里那位**说了算（217/228 事故的守卫）。

    真机事故（2026-11-13）：SSR 主解析失败、走 RENDER_DATA 兜底，那份数据里有
    两个用户节点。`scored()` 挑了另一个用户（🍁），而 `sec_uid = 页面字段 or 地址`
    让页面字段赢过了地址 —— 「煜煜丝贝的主页」建出了一份叫 🍁 的档案，
    82 条作品全挂在错的主键下。当时地址里（MTEz）其实是对的。

    这里钉住三件事：
      * 给 `expected_sec_uid` 时，昵称与主键必须都来自与地址一致的那个节点；
      * 页面只给了别人的主键 → 返回 None（安全失败），不猜；
      * 地址取不到 / 页面压根没给主键 → 老行为不变（`fallback_sec_uid` 兜底）。
    """
    section("[10b] 主页身份闸：地址里的 sec_uid 压过页面里的其它用户节点")
    from core.url_parser import extract_sec_uid  # noqa: E402

    MT = "MS4wLjABAAAAMTEzbhQ4EpNzto8e8D7EEee6aZUE-JJqRP2VIq3sxfw"
    GR = "MS4wLjABAAAAGrq1WFRekmO-CfzU6SryOSdkFCCd0KGsy5-eIlpWcQmV4VfPFC9CPdl5u6W43b0m"
    # 事故现场的形状：RENDER_DATA 顶层同时有这两位，第二段（aweme.detail）比第一段
    # 分数高 —— 老逻辑会挑中 🍁。
    mixed = {
        "user": {"user": {"sec_uid": GR, "nickname": "🍁"}},
        "aweme": {"detail": {"authorInfo": {"secUid": GR, "nickname": "🍁"}}},
    }
    author = AuthorInfo.from_front_page(mixed, expected_sec_uid=GR)
    check("页面身份就是地址那一位：照常解析",
          author is not None and author.sec_uid == GR and author.nickname == "🍁",
          author)
    check("页面只有别人的主键时不猜（安全失败）",
          AuthorInfo.from_front_page(mixed, expected_sec_uid=MT) is None,
          AuthorInfo.from_front_page(mixed, expected_sec_uid=MT))
    check("只给 fallback、不给 expected 时老行为不变（页面优先）",
          (lambda a: a is not None and a.nickname == "🍁")(
              AuthorInfo.from_front_page(mixed, fallback_sec_uid=MT)))

    # 同一个 DOM 里两个用户节点、其中一个是地址那一位：挑中的必须是它，
    # 连昵称也一起对 —— 只过滤主键而昵称仍取错节点，等于留下"对的主键、错的昵称"。
    two = {
        "user": {"user": {"sec_uid": GR, "nickname": "🍁", "aweme_count": 999}},
        "userInfo": {"user": {"sec_uid": MT, "nickname": "煜煜丝贝", "aweme_count": 70}},
    }
    author = AuthorInfo.from_front_page(two, expected_sec_uid=MT)
    check("多节点：主键与昵称一起取自地址那一位",
          author is not None and author.sec_uid == MT
          and author.nickname == "煜煜丝贝" and author.aweme_count == 70,
          author)

    # 页面**没给**任何主键（只是结构不认识）：不能把正常的降级打死，
    # 仍然按地址兜底 —— 这条与上面"页面给了别人的主键"是两回事。
    no_key = {"user": {"user": {"nickname": "只有昵称"}}}
    author = AuthorInfo.from_front_page(
        no_key, fallback_sec_uid=MT, expected_sec_uid=MT)
    check("页面没给主键时照旧用地址兜底（别把正常降级打死）",
          author is not None and author.sec_uid == MT
          and author.nickname == "只有昵称", author)
    check("页面给了主键但地址取不到：老行为（不设身份闸）",
          AuthorInfo.from_front_page(mixed).sec_uid == GR)

    # 事故里地址是长链，`extract_sec_uid` 能取到；短链取不到 —— 这个区别是
    # 调用方改用 `current_url()` 的理由（见 test_service【…】）。
    check("短链地址抠不出主键（所以调用方要用跳转后的长链）",
          extract_sec_uid("https://v.douyin.com/AbCdEf/") == "")
    check("本人页 /user/self 不是主键（调用方要按空串处理）",
          extract_sec_uid("https://www.douyin.com/user/self") == "self")


def scenario_backfill_downloaded():
    """新建档案时按已往下载记录回填「已下载数」。

    真机现象：删掉档案再重加（或用新界面第一次建档），磁盘上 101 个文件、
    下载记录也一条条都在，界面却显示「已下载 0」—— 因为重跑采集时作品全被
    skip_existing 跳过，增量是 0，而 downloaded_count 只做增量累加。
    """
    section("[11] 新建档案时按下载记录回填已下载数")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "db" / "t.db")
        db.init_schema()
        reg = AuthorRegistry(db, save_dir=os.path.join(td, "video"))

        # 历史数据：只有昵称，没有 sec_uid（建档失败的那批记录就是这个样子）
        for i in range(5):
            db.add_download_record(aweme_id=f"old{i}", author_name="一只懒羊羊")
        # 同名但别人的记录不该被算进来
        db.add_download_record(aweme_id="other", author_name="黑色闪光")
        # 失败记录不算「已下载」
        db.add_download_record(aweme_id="bad", author_name="一只懒羊羊", status="failed")

        check("按昵称统计排除同名他人",
              db.count_records_for_author("一只懒羊羊") == 5,
              db.count_records_for_author("一只懒羊羊"))
        check("失败记录不计入",
              db.count_records_for_author("一只懒羊羊") == 5)
        check("没下载过的作者是 0", db.count_records_for_author("路人甲") == 0)
        check("空参数返回 0 而不是全表",
              db.count_records_for_author("", "") == 0)

        author = make_author(sec_uid="MS4wLjABAAAA_bf", nickname="一只懒羊羊")
        record = reg.sync(author)
        check("建档成功", record is not None, record)
        check("已下载数按历史记录回填为 5",
              record and record["downloaded_count"] == 5, record)

        # 再 sync 一次（同一个作者）：不能重复累加
        again = reg.sync(author)
        check("重复同步不会重复累加",
              again and again["downloaded_count"] == 5, again)

        # 记录里带 sec_uid 之后就不会再按昵称串了：
        # 新记录（有 sec_uid）只认 sec_uid；那 5 条老记录（没 sec_uid）仍按昵称认。
        for i in range(3):
            db.add_download_record(aweme_id=f"new{i}", author_name="一只懒羊羊",
                                   author_sec_uid="MS4wLjABAAAA_bf")
        bed = make_author(sec_uid="MS4wLjABAAAA_bed", nickname="一只懒羊羊")
        rec2 = reg.sync(bed)
        check("新记录只认 sec_uid，不按昵称混算",
              rec2 and rec2["downloaded_count"] == 5, rec2)
        # 8 = 3 条新记录（按 sec_uid 认）+ 5 条老记录（没 sec_uid，只能按昵称认）
        check("新老记录合并统计正确",
              db.count_records_for_author("一只懒羊羊", "MS4wLjABAAAA_bf") == 8,
              db.count_records_for_author("一只懒羊羊", "MS4wLjABAAAA_bf"))
        check("带 sec_uid 的记录只认 uid（换个昵称也认得到）",
              db.count_records_for_author("别的昵称", "MS4wLjABAAAA_bf") == 3,
              db.count_records_for_author("别的昵称", "MS4wLjABAAAA_bf"))
        db.close()


def scenario_end_to_end():
    section("[12] 端到端：跑一次主页下载，看看档案自动记了什么")
    from tests.test_service import (  # noqa: E402 - 复用服务层测试里的假适配器
        FakeBrowser,
        FakeFetcher,
        make_service,
        payload,
        video_aweme,
        image_aweme,
    )

    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        browser = FakeBrowser(payloads=[payload([video_aweme(), image_aweme()])])
        service = make_service(tmp, browser, FakeFetcher())
        service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")

        rows = service.db.get_authors()
        check("自动建档 1 条", len(rows) == 1, str(len(rows)))
        row = rows[0] if rows else {}
        check("昵称入库", row.get("nickname") == "测试作者", row)
        check("视频数 = 1", row.get("video_count") == 1, row)
        check("图文数 = 1", row.get("image_count") == 1, row)
        check("已下载 = 2（按作品去重，不是按文件）",
              row.get("downloaded_count") == 2, row)
        check("记录了采集时间", bool(row.get("last_collect_at")), row)
        check("档案总数仍是 1", service.db.author_count() == 1)
        service.close()
        service.db.close()

        section("[13] 作者改了昵称后再跑一次：目录跟着改")
        renamed_front = {
            "user": {"user": {"nickname": "改名后的作者", "sec_uid": "MS4wLjABAAAA",
                              "aweme_count": 9}}
        }
        browser2 = FakeBrowser(
            front_data=renamed_front,
            # 昵称改了之后，接口里作品自带的 nickname 也是新名字，
            # 所以新作品的文件名用新昵称，而已经躺在磁盘上的老文件保持原名不动。
            payloads=[payload([video_aweme("1002", "第二个作品", "改名后的作者")])],
        )
        service2 = make_service(tmp, browser2, FakeFetcher())
        service2.download_home("https://www.douyin.com/user/MS4wLjABAAAA")

        row = service2.db.get_authors()[0]
        check("昵称已更新", row["nickname"] == "改名后的作者", row)
        check("旧昵称留档", row["nickname_prev"] == "测试作者", row)
        check("作品总数已同步", row["total_works"] == 9, row)
        check("旧目录不存在", not os.path.exists(tmp / "video" / "主页" / "测试作者"))
        check("新目录已建立", os.path.isdir(tmp / "video" / "主页" / "改名后的作者"))
        moved = tmp / "video" / "主页" / "改名后的作者" / "测试作者_测试作品_1001.mp4"
        check("历史文件搬到了新目录", moved.exists(), str(moved))
        new_file = tmp / "video" / "主页" / "改名后的作者" / "改名后的作者_第二个作品_1002.mp4"
        check("新作品用新昵称命名", new_file.exists(), str(new_file))
        check("已下载数累加为 3", row["downloaded_count"] == 3, row)
        check("档案没有重复建", service2.db.author_count() == 1,
              service2.db.author_count())
        service2.close()
        service2.db.close()


if __name__ == "__main__":
    print("=" * 60)
    print("主页档案测试（写操作均在临时库与临时目录）")
    print("=" * 60)
    scenario_create_and_identify()
    scenario_nickname_change()
    scenario_merge_and_missing_dir()
    scenario_stats_and_link()
    scenario_rows_for_ui()
    scenario_front_page_fields()
    scenario_front_page_identity_guard()
    scenario_backfill_downloaded()
    scenario_end_to_end()
    finish()
