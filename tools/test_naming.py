# -*- coding: utf-8 -*-
"""
下载文件名配置（name_rule）测试。

用法：python tools/test_naming.py

写操作都在临时库 + 临时目录上进行，不碰真实的 config/config.db 与 video/。
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.naming import (  # noqa: E402
    PLACEHOLDERS,
    SAMPLE_VARIABLES,
    TEMPLATE_SPECS,
    UNIQUE_PLACEHOLDERS,
    check_datetime_format,
    check_template,
    preview_template,
    render,
)
from core.storage import (  # noqa: E402
    DEFAULT_NAME_RULE,
    NAME_RULE_LABELS,
    NAME_RULE_ORDER,
    ConfigDB,
)

passed, failed = 0, 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def scenario_placeholders():
    print("\n[1] 占位符与渲染")
    missing = [p for p in PLACEHOLDERS if p.lstrip("%") not in SAMPLE_VARIABLES]
    check("每个占位符都有样例值", not missing, missing)
    # render 必须真的替换掉占位符，否则用户会看到 %desc 出现在文件名里
    out = render("".join(PLACEHOLDERS), SAMPLE_VARIABLES)
    check("全部占位符都会被替换", not any(p in out for p in PLACEHOLDERS), out)
    check("渲染结果非空", bool(out))
    # 长占位符在前：%resolutionWidth 不能被 %resolution 误伤
    one = render("%resolutionWidth", SAMPLE_VARIABLES)
    check("分辨率宽单独渲染正确", one == "1080", one)


def scenario_validate():
    print("\n[2] 模板校验分级")
    cases = [
        ("video_name", "   ", True, False),
        ("video_name", "固定名字", True, False),
        ("video_name", "%authorName_%desc_%id", False, False),
        ("video_name", "%desc_%createTime", False, False),
        ("video_name", "%authorName_%desc", False, True),
        ("image_name", "%basename", False, False),
        ("image_album_name", "%authorName_%desc_%id", False, False),
        # 头像在每个作者目录里天然只有一份，允许写成固定名
        ("avatar_name", "avatar", False, False),
        ("avatar_name", "%authorName", False, False),
    ]
    for key, template, want_error, want_warn in cases:
        error, warning = check_template(key, template)
        check(
            f"{key}={template!r} 错误={bool(error)} 警告={bool(warning)}",
            bool(error) is want_error and bool(warning) is want_warn,
            f"→ {error or warning or ''}",
        )
    err, _ = check_template("unknown_key", "%id")
    check("未知模板项被拒绝", bool(err))
    # 渲染后被 sanitize 清空的模板不能放行，否则文件名会退化成 ".mp4"
    err, _ = check_template("video_name", "%resolutionWidthx%resolutionHeight")
    check("渲染后不为空的模板放行", not err, err)
    err, _ = check_template("video_name", "%%%")
    check("无意义模板被提示或拒绝", bool(err))


def scenario_preview():
    print("\n[3] 预览")
    preview = preview_template("video_name", "%authorName_%desc_%id", ".mp4")
    check("视频预览带扩展名", preview.endswith(".mp4"), preview)
    check("视频预览含作者与描述", "抖音用户" in preview and "天空" in preview, preview)
    album = preview_template("image_album_name", "%authorName_%desc_%id")
    check("目录预览不带扩展名", "." not in Path(album).name, album)
    fallback = preview_template("video_name", "")
    check("空模板回退到默认", "抖音用户" in fallback, fallback)
    check("预览不抛异常", isinstance(preview_template("image_name", "%basename"), str))


def scenario_datetime():
    print("\n[4] 时间格式校验")
    for fmt in ("%Y%m%d%H%M%S", "%Y-%m-%d", "%Y%m%d_%H%M"):
        err, _ = check_datetime_format(fmt)
        check(f"{fmt} 可用", not err, err)
    for bad in ("", "   ", "%Q", "%%%"):
        err, _ = check_datetime_format(bad)
        check(f"{bad!r} 被拒绝", bool(err), "")
    # 含斜杠的格式会破坏路径，必须拦下
    err, _ = check_datetime_format("%Y/%m/%d")
    check("含路径分隔符的格式被拒绝", bool(err), "")


def scenario_storage():
    print("\n[5] 落库与读取")
    with tempfile.TemporaryDirectory() as td:
        db = ConfigDB(Path(td) / "t.db")
        db.init_schema(auto_migrate=False)
        rule = db.get_name_rule()
        check("默认返回全部规则项", set(rule) == set(DEFAULT_NAME_RULE), set(rule))
        check("含头像文件名项", "avatar_name" in rule)

        saved = db.save_name_rule(video_name="%desc_%id", avatar_name="avatar")
        check("保存返回新值", saved["video_name"] == "%desc_%id", saved)
        check("读回一致", db.get_name_rule()["video_name"] == "%desc_%id")

        # 非法值必须抛错，而不是悄悄写进库里
        bad_cases = [
            ("video_name", ""), ("video_name", "固定名字"),
            ("desc_length", 0), ("desc_length", 999), ("desc_length", "abc"),
            ("datetime_format", "%Q"),
        ]
        for key, value in bad_cases:
            try:
                db.save_name_rule(**{key: value})
                check(f"{key}={value!r} 被拒绝", False, "没有抛错")
            except ValueError:
                check(f"{key}={value!r} 被拒绝", True)
        after = db.get_name_rule()
        check("拒绝后原值未被污染", after["video_name"] == "%desc_%id", after)

        check("未知键被忽略", db.save_name_rule(not_exist="x") == {})
        db.save_name_rule(desc_length=20)
        check("描述长度写入", db.get_name_rule()["desc_length"] == 20)

        # init_schema 幂等：重复初始化不应该改动用户已经改过的模板
        db.init_schema()
        check("重复初始化保持用户设置", db.get_name_rule()["video_name"] == "%desc_%id")
        db.close()


def scenario_metadata():
    print("\n[6] UI 元数据完整性")
    template_keys = set(TEMPLATE_SPECS)
    missing = template_keys - set(NAME_RULE_ORDER)
    check("模板项都在展示顺序里", not missing, missing)
    missing_label = [k for k in NAME_RULE_ORDER if k not in NAME_RULE_LABELS]
    check("每项都有中文名", not missing_label, missing_label)
    check("顺序覆盖全部规则", set(NAME_RULE_ORDER) == set(DEFAULT_NAME_RULE))
    check("唯一占位符是占位符的子集", set(UNIQUE_PLACEHOLDERS) <= set(PLACEHOLDERS))


def scenario_end_to_end():
    print("\n[7] 端到端：昵称改名后文件名不动")
    import tools.test_service as ts

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        browser = ts.FakeBrowser(
            front_data={"user": {"user": {"nickname": "测试作者", "sec_uid": "MS4wLjABAAAA"}}},
            payloads=[ts.payload([ts.video_aweme()])],
        )
        service = ts.make_service(tmp, browser, ts.FakeFetcher())
        service.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
        old_files = sorted(p.name for p in (tmp / "video" / "主页" / "测试作者").iterdir())
        check("首次下载产出文件", bool(old_files), old_files)
        service.close()
        service.db.close()

        # 第二次：作者改了昵称（接口里作品自带的昵称也跟着变了，与真实抖音一致）
        browser2 = ts.FakeBrowser(
            front_data={"user": {"user": {"nickname": "改名后的作者",
                                          "sec_uid": "MS4wLjABAAAA"}}},
            payloads=[ts.payload([ts.video_aweme("1002", "第二个作品", "改名后的作者")])],
        )
        service2 = ts.make_service(tmp, browser2, ts.FakeFetcher())
        service2.download_home("https://www.douyin.com/user/MS4wLjABAAAA")
        new_dir = tmp / "video" / "主页" / "改名后的作者"
        names = sorted(p.name for p in new_dir.iterdir())
        check("目录已改成新昵称", new_dir.is_dir(), names)
        check("旧目录不再存在", not (tmp / "video" / "主页" / "测试作者").exists())
        check("历史文件保持原名",
              "测试作者_测试作品_1001.mp4" in names, names)
        check("新文件用下载当时的昵称",
              "改名后的作者_第二个作品_1002.mp4" in names, names)
        service2.close()
        service2.db.close()


if __name__ == "__main__":
    print("=" * 60)
    print("下载文件名配置测试（写操作均在临时库与临时目录）")
    print("=" * 60)
    scenario_placeholders()
    scenario_validate()
    scenario_preview()
    scenario_datetime()
    scenario_storage()
    scenario_metadata()
    scenario_end_to_end()
    print("\n" + "=" * 60)
    print(f"结果：通过 {passed}，失败 {failed}")
    print("=" * 60)
    sys.exit(1 if failed else 0)
