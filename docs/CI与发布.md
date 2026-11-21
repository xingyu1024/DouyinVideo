# CI 与发布

> 从根 README 拆出，是 GitHub Actions、出包流程与签名闸门的唯一权威来源。

## 工作流概览

推上 GitHub 后，`.github/workflows/tests.yml` 的 Windows job 会一次装齐 Node、uv 与
Python 依赖：

- **普通 push / PR**：先跑 `--skip-electron` 的 20 套回归（**runner 报的那次基线 = 20 套 / 1727 项**，
  `7c994b1`、run 38939653694；本机同一条命令在工作树上实测 **1864** 项，差的那 137 项怎么来的见
  [运行与排查.md](运行与排查.md) §9）。**2026-11-21 新增 `test_record_paths.py`（45 项，不要 node / Electron）后
  CI 覆盖的套数变 21**，上面 1727 / 1864 是加它之前的基线快照，下次 CI 跑上来会补上这 45 项，别当成回归。
- **tag 构建**（推一个与 `pyproject.toml` 版本一致的 `v<版本>` tag，如 `v1.0.0`）或手动触发：测试通过后继续跑 PyInstaller + electron-builder

## 出包流程

出包第一步就生成 `build-info.json`（commit / 分支 / 工作树干净与否 / 构建时间 / 谁打的），
一份随包走、一份放在 `dist/app`。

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
