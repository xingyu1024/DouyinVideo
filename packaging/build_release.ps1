# 一键出包（打包设计稿 §5 M4/M5）
#
# 顺序是这里唯一要紧的事：**先对齐版本、再 PyInstaller、最后 electron-builder**。
# 内核晚于 builder 会打进上一次的内核存货 —— M3 主体验收时被一份旧 dist 坑过：
# 那个 exe 早于 M2b 的提交，仍按 CWD 解析 save_dir，于是 8 个下载任务
# 全被"文件已存在"误跳过，看起来像功能坏了，其实是包里装着旧代码。
#
# 用法（仓库根）：powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1
# 跳过内核重打（只改前端时用，快）：加 -SkipKernel

param(
    [switch]$SkipKernel
)

$ErrorActionPreference = "Stop"
# GitHub Windows runner 的 Python 默认按 cp1252 编码 stdout，sync_version.py
# 的中文输出会在出包第一步直接抛 UnicodeEncodeError。统一让子进程走 UTF-8，
# 本机与 CI 的输出行为也保持一致。
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "找不到 $Python，先建虚拟环境并装依赖" }

$Stage = Join-Path $Root "ui\resources-stage"
$Out = Join-Path $Root "dist\app"
$KernelDir = Join-Path $Root "dist\kernel\douyin-kernel"

function Step($msg) { Write-Host "`n==== $msg ====" -ForegroundColor Cyan }

function Restore-PortableData {
    if (-not $Kept) { return }
    if (-not (Test-Path $DataKeep)) {
        Write-Warning "data\ 暂存目录不存在，没能放回 $PortableDir，请手工确认"
        return
    }
    if (Test-Path $ExistingData) {
        Write-Warning "目标 data\ 已存在，暂存目录保留在 $DataKeep，请手工确认"
        return
    }
    try {
        Move-Item $DataKeep $ExistingData
        Write-Host "  data\ 已放回 $PortableDir"
    } catch {
        Write-Warning "data\ 暂存在 $DataKeep，没能放回 $PortableDir，请手工确认"
    }
}

# ---------------------------------------------------------------- 1 版本
Step "1/6 对齐版本号（pyproject.toml 是唯一真源）"
& $Python packaging\sync_version.py
if ($LASTEXITCODE -ne 0) { throw "版本同步失败" }
$Version = (& $Python -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])").Trim()
if (-not $Version) { throw "读不到版本号" }
Write-Host "  本次产物版本：$Version"

# ---------------------------------------------------------------- 1b 挪走便携数据
# 带上 PORTABLE 标记之后，这份目录自己就是数据根，用户的配置库（含登录 cookie）、
# 下载记录、日志都长在它下面的 data\ 里，而 data\ **不在** win-unpacked 里。第 6 步
# 要把它整个删掉重建，所以先挪到 build\ 下暂存，压完 zip（zip 里不许带 config.db）
# 再挪回来。刻意在**这里**就挪，而不是等到第 6 步：便携版开着的时候这一步会失败，
# 当场就能报出"先关掉它"，不必白跑 PyInstaller + electron-builder 五分钟才轮到报错。
$PortableDir = Join-Path $Out "DouyinVideo-$Version-portable"
$DataKeep = Join-Path $Root "build\_portable-data-keep"
$ExistingData = Join-Path $PortableDir "data"
$Kept = $false
if (Test-Path $ExistingData) {
    if (Test-Path $DataKeep) { Remove-Item $DataKeep -Recurse -Force }
    try {
        Move-Item $ExistingData $DataKeep
    } catch {
        throw ("便携版还开着：$PortableDir\data 挪不动（多半是程序还在跑）。`n" +
               "     先把它关掉（任务栏/托盘里那个 DouyinVideo）再出包。")
    }
    $Kept = $true
    Write-Host "  先把上一次的 data\ 挪到 $DataKeep 暂存，压完包放回"
}

try {
# ---------------------------------------------------------------- 2 前端
Step "2/6 构建前端（vite）"
Push-Location ui
try {
    yarn build
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  yarn 没找到 vite，回退 node 直调（Windows 沙箱偶发 PATH 解析问题）"
        node node_modules/vite/bin/vite.js build
        if ($LASTEXITCODE -ne 0) { throw "vite build 失败" }
    }
} finally { Pop-Location }

# ---------------------------------------------------------------- 3 内核
if ($SkipKernel) {
    Step "3/6 跳过 PyInstaller（-SkipKernel）——包内用的是现有 $KernelDir"
    if (-not (Test-Path (Join-Path $KernelDir "douyin-kernel.exe"))) {
        throw "dist\kernel\douyin-kernel 里没有 exe，-SkipKernel 用不了"
    }
} else {
    Step "3/6 冻结 Python 内核（PyInstaller onedir）"
    # 参数与设计稿 §5 M1 逐字一致；--noconsole 已实测不破坏 READY 行管道
    # --exclude-module PIL 是**这行不能删**：rich → pygments.formatters.img 里那句
    # `try: from PIL import Image` 是可选导入，.venv 一旦装了 Pillow（2026-10-07 起装了），
    # PyInstaller 就顺着它加 PIL 的钩子，把整套 *ImagePlugin 收进包 —— 实测 _internal\PIL
    # 13.4MB（冻结内核 131MB → 145MB）。内核这条链运行时不处理像素，排掉零影响。
    & $Python -m PyInstaller --noconfirm --clean --noconsole `
        --name douyin-kernel `
        --distpath (Join-Path $Root "dist\kernel") `
        --workpath (Join-Path $Root "build\kernel") `
        --specpath (Join-Path $Root "packaging") `
        --paths . `
        --collect-all playwright --collect-all greenlet --collect-all rich `
        --exclude-module PIL `
        app\server.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败" }
}

# ---------------------------------------------------------------- 4 摆 staging
Step "4/6 摆 extraResources 暂存目录（清掉旧的，绝不复用存货）"
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory -Path (Join-Path $Stage "kernel") -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $Stage "ui-dist") -Force | Out-Null
Copy-Item (Join-Path $KernelDir "*") (Join-Path $Stage "kernel") -Recurse
Copy-Item (Join-Path $Root "ui\dist\*") (Join-Path $Stage "ui-dist") -Recurse
# 凭据红线：config.db 含明文 cookie，绝不允许混进载荷
$leak = @(Get-ChildItem $Stage -Recurse -Include "config.db", "config.db.*", "*.db" -ErrorAction SilentlyContinue)
if ($leak) { throw "暂存目录里出现了数据库文件，绝不进包：$($leak -join ', ')" }

# ---------------------------------------------------------------- 4 builder
Step "5/6 electron-builder（NSIS 安装包 + dir 载荷）"
Push-Location ui
try {
    # 走 package.json 的 dist 脚本，不直接 npx：命令行只有一个来源，
    # 手工出包和这里出包才是同一件事。
    yarn dist
    if ($LASTEXITCODE -ne 0) { throw "electron-builder 失败" }
} finally { Pop-Location }

# ---------------------------------------------------------------- 5 portable
# portable 不走 builder 的 portable target（那玩意每次启动自解压到 %TEMP%，
# 与 §2 否决 onefile 的理由冲突），直接把 dir 产物压成 zip。
# PORTABLE 标记只放在这份里 —— 它是外壳判定数据根的唯一信号（决策记录 D35）。
#
# **data\ 必须原地保住**：带上 PORTABLE 标记之后，这份目录自己就是数据根，
# 用户的配置库（含登录 cookie）、下载记录、日志都长在 data\ 下面；而它**不在**
# win-unpacked 里（那是构建产物，谁也没跑过），所以下面这套"重建目录"的动作
# 会把它连根删掉。做法是：第 1b 步先挪到 build\ 下暂存 -> 这里重建目录、压 zip ->
# finally 里挪回来。放回刻意排在**压 zip 之后**：zip 里不许出现 config.db（见上面
# 那条凭据红线），而本地这份目录是拿来直接双击运行的，它该带着用户的数据。
Step "6/6 放 PORTABLE 标记并压 portable zip（data\ 压完再放回）"
$Unpacked = Join-Path $Out "win-unpacked"
if (-not (Test-Path $Unpacked)) { throw "找不到 dir 产物 $Unpacked" }
# data\ 在第 1b 步就已经挪走了（$DataKeep），这里只管重建目录、压包、放回。
# **不要**在这里再 Remove-Item $DataKeep —— 那正是要保住的那份用户数据。
if (Test-Path $PortableDir) { Remove-Item $PortableDir -Recurse -Force }
Copy-Item $Unpacked $PortableDir -Recurse
New-Item -ItemType File -Path (Join-Path $PortableDir "PORTABLE") -Force | Out-Null
$Zip = Join-Path $Out "DouyinVideo-$Version-portable.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path (Join-Path $PortableDir "*") -DestinationPath $Zip
}
finally {
    # 出错也要放回去：那里面是用户的数据，不是可以重算的中间产物。
    Restore-PortableData
}

# ---------------------------------------------------------------- 汇总
Step "产物"
Get-ChildItem $Out -File | Where-Object { $_.Name -match "Setup|portable.zip|latest.yml" } |
    ForEach-Object { "{0,-46} {1,8:N1} MB" -f $_.Name, ($_.Length / 1MB) }
Write-Host "`n装出去之前，先按设计稿 §8 的检查单在干净机器上过一遍。" -ForegroundColor Yellow
