/**
 * 下载记录的类型 → 预览方式。这条判断只允许有这一处。
 *
 * 为什么需要单源：曾经主页点击分流、弹窗渲染分支、记录页预览按钮的置灰条件
 * 各抄了一份白名单，而三份都写着同一个错误假设——"图集是一个目录"。
 * `image_album` 其实是图集的**代表行**（`core/services/download_service.py` 里
 * `is_primary=(index == 1)`），落库的是图集目录内第一张图片文件，不是目录本身。
 * 于是点首图直接开资源管理器，点同一图集第 2 张（类型是 `image`）反倒能预览
 * （2026-10-03 用户报）。
 *
 * 表里的键对应 `core/storage.py` 的 `RECORD_MEDIA_TYPES`，六个值都是磁盘上的文件。
 * 认不出的类型返回空串：调用方据此退回"打开所在文件夹"，而不是开一个空白弹窗。
 *
 * 这个文件**一条 import 都不许加**：`tests/test_preview.py` 用裸 node 把下面这张
 * 表跑一遍来验类型判断（Vite 的解析器不在场，`../stores/http` 这种无扩展名导入
 * 直接红）。媒体地址的拼接因此留在 `stores/http.js` 的 `mediaSrc()`。
 */
const TAG_BY_TYPE = {
  video: "video",
  image: "img",
  image_album: "img",
  cover: "img",
  avatar: "img",
  music: "audio",
};

/** 这条记录该用哪个标签渲染；类型认不出来时为空串。 */
export function previewTag(row) {
  return TAG_BY_TYPE[row?.media_type] || "";
}

/**
 * 能不能预览：类型认得、有文件路径、**并且文件还在磁盘上**。
 *
 * 第三个条件是 2026-10-05 补的：数据根挪过一次之后（出包把整份 data\ 搬进便携
 * 目录、开发库则留下上次数据根的产物），库里的相对路径会对不上，照旧发
 * `/api/media` 只会在控制台留一句 404，界面上那条就这么空着 —— 看不出是文件
 * 被搬走了还是预览坏了。`file_exists` 由内核按同一个基准算好随记录一起下发。
 *
 * 老内核（还没这个字段）下发的行里没有 `file_exists`，那时按"在"处理：
 * 预览失败仍会退回弹窗里那句「文件读不出来」，不会比现在更差。
 */
export function canPreview(row) {
  const exists = row?.file_exists;
  if (exists !== undefined && !exists) return false;
  return Boolean(previewTag(row)) && Boolean(row?.file_path);
}

/** 类型 → 界面上的中文名。键与 TAG_BY_TYPE / core/storage.RECORD_MEDIA_TYPES 同源。 */
const LABEL_BY_TYPE = {
  video: "视频",
  image_album: "图集",
  image: "图片",
  music: "音乐",
  cover: "封面",
  avatar: "头像",
};

/**
 * 这条记录该显示成什么类型名；认不出的类型退回 fallback。
 *
 * 与 previewTag 共用同一张键表。以前主页「最近下载」和下载记录页各抄了一份中文名，
 * 主页那份漏了 cover/avatar，于是同一条封面记录在主页显示「作品」、在记录页显示
 * 「封面」——正是 D48 记下的那类漂移（判断条件抽了单源、旁边那张表漏了），别再抄。
 *
 * 认不出的类型不该硬编一个中文名：落库侧 `add_download_record` 本来就把白名单
 * 以外的值改写成 video，所以走到这里说明是"界面比库旧"的过渡期，退回调用方给的
 * 占位符（主页给「作品」、记录页给「—」）比编一个名字诚实。
 */
export function mediaLabel(row, fallback = "作品") {
  return LABEL_BY_TYPE[row?.media_type] || fallback;
}
