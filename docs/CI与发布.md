# CI 与发布

> 从根 README 拆出，是 GitHub Actions、出包流程与签名闸门的唯一权威来源。

## 工作流概览

推上 GitHub 后，`.github/workflows/tests.yml` 的 Windows job 会一次装齐 Node、uv 与
Python 依赖：

- **普通 push / PR**：先跑 `--skip-electron` 的回归。那两个真起 `electron.exe` 的套件
  （协议守卫、界面 e2e）要图形环境与干净的 `DY_DATA_ROOT`，runner 上跑不稳，所以不进 CI，
  其余全部进来 —— **现役 22 套**。**套件数与项数只在
  [测试指南.md](测试指南.md) 的「概览」表里维护一份**，本文件不抄具体数字。
- **tag 构建**（推一个与 `pyproject.toml` 版本一致的 `v<版本>` tag，如 `v1.0.0`）或手动触发：测试通过后继续跑 PyInstaller + electron-builder

## 出包流程

出包第一步就生成 `build-info.json`（commit / 分支 / 工作树干净与否 / 构建时间 / 谁打的），
一份随包走、一份放在 `dist/app`。

**应用图标只有一个文件**：`ui/electron/resources/icon.ico`（5 档 16/24/32/48/256，由
`packaging/make_icon.py` 生成；配色取自设计令牌，改图形就改那脚本再跑一次）。三处接线都指它：
`ui/electron-builder.yml` 的 `icon:`（exe + 安装程序）、`main.js` 里 `BrowserWindow` 的
`icon:`（开发态跑的是 `node_modules/electron/dist/electron.exe`，不给这行任务栏就是原子图标）、
以及 `build_release.ps1` 传给 PyInstaller 的 `--icon`（内核 exe）。**别把它放进 `ui/build/`**：
仓库 `.gitignore` 曾有一条裸 `build/`（匹配任意深度），放那儿等于"本机打得出来、CI 打出来是
默认图标"；现在规则已收窄成 `/build/`，`tools/test_packaging.py`【4b】也钉住了这七件事
（文件在、三处接线、没被 ignore、ICO 头合法、含 256 档）。

**本机出包（国内网络）必须带镜像两个变量 + 关删除守卫**，否则第 5 步 electron-builder
会去 GitHub 拿 electron / winCodeSign（10 分钟超时），或者被删除守卫拦在"清空
win-unpacked"那一步（787 个文件触发 bulk confirm）。四个变量要在**同一条命令**里设：

```powershell
$env:ELECTRON_MIRROR = 'https://npmmirror.com/mirrors/electron/'
$env:ELECTRON_BUILDER_BINARIES_MIRROR = 'https://registry.npmmirror.com/-/binary/electron-builder-binaries/'
$env:HTTP_PROXY=''; $env:HTTPS_PROXY=''; $env:http_proxy=''; $env:https_proxy=''
$env:CODEBUDDY_SAFE_DELETE_ENABLED = '0'
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\build_release.ps1
```

`-SkipKernel` 只在**没改内核代码**时加（内核代码变了必须重打，否则包里装着上一次的内核）。
D 盘要留够约 1.5 GB 余量（一套产物净增 800 MB + 内核 200 MB + 打包临时）；删旧版本时记得
删掉的东西先进回收站，空间要清空回收站才回来。全过程与三个错误各自的成因见
[notes/踩坑笔记.md](notes/踩坑笔记.md) N83。

tag 构建完再由一个不装依赖的发布 job 把以下文件传进对应的 GitHub Release：
- `DouyinVideo-Setup-<版本>.exe`
- 对应 `.blockmap`
- `DouyinVideo-<版本>-portable.zip`
- `latest.yml`
- `build-info.json`

手动触发只出包传 artifact，不动 Release。

## Artifact 中转与存储额度

发布 job 是**靠 artifact 中转**的（它按 `DouyinVideo-windows-<run_number>` 去
`download-artifact`），所以上传那步不能省。

**存储额度顶穿就等于"没发版"**：`v1.0.13` 那次出包成功、上传报
`Artifact storage quota has been hit.`、`release` 整个跳过。原因是攒了
11 个 artifact × ~309 MB ≈ 3.3 GB（`gh api` 报的合计 3,565,286,506 字节），
而私有库额度是 500 MB。

收口是两段：
1. `retention-days: 1` 只当兜底
2. 正常路径由发布 job 在**发布成功之后**自己 `DELETE` 掉那个中转产物

**撞上额度只能等**——它按 6–12 小时重算，而删除只改清单不改计费（实测删净 11 个、
`total_count` 归 0 后紧接着重跑，不到 6 分钟又死在同一步）。细节见
[运行与排查.md](运行与排查.md) §10。

## 签名

`forceCodeSigning` 仍是 false（没证书时改它 = 本机与 CI 出包全红，原因写在
`ui/electron-builder.yml`）。

真正的闸在 `packaging/build_release.ps1` 最后一步：给了签名输入
（`WIN_CSC_LINK` / `CSC_LINK`，或 `-RequireSignature` /
`DY_REQUIRE_SIGNATURE=1`）而安装器、外壳 exe、冻结内核三处 Authenticode
不是 Valid 就中止出包；没给就照常出包，但把"未签名"打在日志与警告里。

证书挂到仓库 secrets 上就自动接上，workflow 不用再改。
