#requires -Version 5.1
<#
.SYNOPSIS
  角色复核工作台一键启动（Windows PowerShell 5.1 / 7 兼容）。

.DESCRIPTION
  按需构建前端（Vue 3 + Vite）后启动 FastAPI（scripts/run_api.py）。
  默认监听 0.0.0.0:<Port>，同局域网的其他设备可通过本机 IP 访问；
  Ctrl+C 或关闭窗口即停止。不修改防火墙、不注册系统服务。

.PARAMETER Port
  后端端口，默认 8000。

.PARAMETER LocalOnly
  只监听 127.0.0.1（默认监听 0.0.0.0 供局域网访问）。

.PARAMETER SkipBuild
  跳过前端检查/构建（需已有 web\dist；没装 Node 时也可用）。

.PARAMETER ForceBuild
  无条件重新构建前端。

.PARAMETER NoBrowser
  启动后不自动打开浏览器。

.PARAMETER Restart
  端口被本项目的 run_api.py 占用时停掉旧进程并重启。
  非本项目的进程不会被结束。
#>
param(
    [int]$Port = 8000,
    [switch]$LocalOnly,
    [switch]$SkipBuild,
    [switch]$ForceBuild,
    [switch]$NoBrowser,
    [switch]$Restart
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$runApi = Join-Path $root 'scripts\run_api.py'
$webDir = Join-Path $root 'web'
$distIndex = Join-Path $webDir 'dist\index.html'
$nodeModules = Join-Path $webDir 'node_modules'

function Write-Err([string]$msg) {
    Write-Host "[错误] $msg" -ForegroundColor Red
}

function Test-Health([int]$p) {
    try {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:$p/api/health" -TimeoutSec 20
        if ($null -ne $h -and $null -ne $h.PSObject.Properties["status"] -and $null -ne $h.PSObject.Properties["db_ok"]) { return $h }
    } catch { }
    return $null
}

function Test-TcpOpen([int]$p) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect('127.0.0.1', $p, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(500)) {
            $client.EndConnect($async)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-ListenerPids([int]$p) {
    $result = @()
    try {
        $result = @(Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction Stop |
            Select-Object -ExpandProperty OwningProcess -Unique)
    } catch { }
    if ($result.Count -eq 0) {
        # 回退：解析 netstat（避免 Get-NetTCPConnection 因权限/服务不可用而误判）
        try {
            $lines = @(netstat -ano -p TCP 2>$null)
            foreach ($line in $lines) {
                if ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$' -and [int]$Matches[1] -eq $p) {
                    $result += [int]$Matches[2]
                }
            }
        } catch { }
    }
    return @($result | Where-Object { $_ -gt 0 } | Select-Object -Unique)
}

function Test-IsOurs([int]$procId) {
    try {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction Stop
        if ($null -eq $proc -or $null -eq $proc.CommandLine) { return $false }
        return ($proc.Name -match '^python' -and $proc.CommandLine -match 'run_api\.py')
    } catch { return $false }
}

# ---------------------------------------------------------------- 0. 基础检查
if ($Port -lt 1 -or $Port -gt 65535) { Write-Err "端口不合法: $Port"; exit 1 }
if (-not (Test-Path -LiteralPath $python)) {
    Write-Err "找不到 Python 环境: $python`n请先按 README 建好 .venv（Python 3.12）。"; exit 1
}
if (-not (Test-Path -LiteralPath $runApi)) {
    Write-Err "找不到 scripts\run_api.py，请在项目目录内运行本脚本。"; exit 1
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'web\index.html'))) {
    Write-Err "找不到 web\index.html，项目不完整。"; exit 1
}

Push-Location -LiteralPath $root
$exitCode = 0
$browserJob = $null

try {
    # ---------------------------------------------------------------- 1. 前端
    $haveDist = Test-Path -LiteralPath $distIndex
    if ($SkipBuild) {
        if (-not $haveDist) {
            throw "指定了 -SkipBuild 但 web\dist\index.html 不存在，请先构建前端（npm run build）或去掉 -SkipBuild。"
        }
        Write-Host '跳过前端构建（-SkipBuild）。' -ForegroundColor DarkGray
    } else {
        $needBuild = $ForceBuild -or (-not $haveDist)
        if (-not $needBuild -and $haveDist) {
            $distTime = (Get-Item -LiteralPath $distIndex).LastWriteTimeUtc
            $newest = $distTime
            $watch = @(
                (Join-Path $webDir 'index.html'),
                (Join-Path $webDir 'package.json'),
                (Join-Path $webDir 'vite.config.ts'),
                (Join-Path $webDir 'tsconfig.json'),
                (Join-Path $webDir 'package-lock.json')
            )
            foreach ($f in $watch) {
                if (Test-Path -LiteralPath $f) {
                    $t = (Get-Item -LiteralPath $f).LastWriteTimeUtc
                    if ($t -gt $newest) { $newest = $t }
                }
            }
            $srcDir = Join-Path $webDir 'src'
            if (Test-Path -LiteralPath $srcDir) {
                $srcNewest = Get-ChildItem -LiteralPath $srcDir -Recurse -File |
                    Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
                if ($null -ne $srcNewest -and $srcNewest.LastWriteTimeUtc -gt $newest) {
                    $newest = $srcNewest.LastWriteTimeUtc
                }
            }
            if ($newest -gt $distTime) { $needBuild = $true }
        }

        if ($needBuild) {
            $npmCmd = $null
            $found = Get-Command 'npm.cmd' -ErrorAction SilentlyContinue
            if ($found) { $npmCmd = $found.Source }
            if (-not $npmCmd) {
                $found = Get-Command 'npm' -ErrorAction SilentlyContinue
                if ($found) { $npmCmd = $found.Source }
            }
            if (-not $npmCmd) {
                if ($haveDist) {
                    Write-Host '[提示] 未找到 npm，沿用现有 web\dist 启动（无法自动更新前端）。' -ForegroundColor Yellow
                } else {
                    throw "前端未构建且找不到 npm。请安装 Node.js，或在有 npm 的环境执行 cd web; npm install; npm run build 后重试。"
                }
            } else {
                Push-Location -LiteralPath $webDir
                try {
                    if (-not (Test-Path -LiteralPath (Join-Path $nodeModules 'vue'))) {
                        Write-Host '安装前端依赖（npm install）…' -ForegroundColor Cyan
                        & $npmCmd install --no-audit --no-fund
                        if ($LASTEXITCODE -ne 0) { throw "npm install 失败（退出码 $LASTEXITCODE）。" }
                    }
                    Write-Host '前端源码有更新 / 缺少产物，正在构建（npm run build）…' -ForegroundColor Cyan
                    & $npmCmd run build
                    if ($LASTEXITCODE -ne 0) { throw "前端构建失败（退出码 $LASTEXITCODE），未启动服务。" }
                    Write-Host '前端构建完成。' -ForegroundColor Green
                } finally {
                    Pop-Location
                }
            }
        } else {
            Write-Host '前端产物已是最新，跳过构建。' -ForegroundColor DarkGray
        }
    }

    # ---------------------------------------------------------------- 2. 端口
    # 是否为本项目的服务：以 /api/health 的响应内容为准（不依赖 CIM/管理员权限），
    # 避免在无权限查询命令行进程时把本项目的服务误判成未知进程。
    $health = Test-Health $Port
    $portBusy = Test-TcpOpen $Port
    if ($portBusy -and $null -eq $health) {
        # 可能是刚启动、模型还在加载：给几次重试机会
        for ($i = 0; $i -lt 4 -and $null -eq $health; $i++) {
            Start-Sleep -Seconds 5
            $health = Test-Health $Port
        }
    }

    function Show-LanUrls {
        if ($LocalOnly) { return }
        $seen = @{}
        [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
            Where-Object { $_.OperationalStatus -eq 'Up' -and $_.NetworkInterfaceType -ne 'Loopback' } |
            ForEach-Object {
                $ni = $_
                foreach ($ua in $ni.GetIPProperties().UnicastAddresses) {
                    if ($ua.Address.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { continue }
                    $ip = $ua.Address.ToString()
                    if ($ip.StartsWith('169.254.')) { continue }
                    if ($seen.ContainsKey($ip)) { continue }
                    $seen[$ip] = $true
                    Write-Host ("   {0}: http://{1}:{2}/" -f $ni.Name, $ip, $Port)
                }
            }
    }

    if ($null -ne $health) {
        if (-not $Restart) {
            Write-Host "服务已在运行：http://127.0.0.1:$Port/" -ForegroundColor Green
            if (-not $LocalOnly) {
                Write-Host '局域网地址：'
                Show-LanUrls
            }
            if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port/" }
            exit 0
        }
        $pids = @(Get-ListenerPids $Port)
        if ($pids.Count -eq 0) {
            throw "检测到服务健康但无法定位占用端口 $Port 的进程（权限不足）。请手动停止旧服务后重试，或关闭 -Restart。"
        }
        Write-Host "停止旧的复核服务（PID: $($pids -join ', ')）…" -ForegroundColor Yellow
        foreach ($procId in $pids) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
        $deadline = (Get-Date).AddSeconds(12)
        while ((Get-Date) -lt $deadline -and (Test-TcpOpen $Port)) { Start-Sleep -Milliseconds 300 }
        if (Test-TcpOpen $Port) { throw "旧服务未能停止，端口 $Port 仍被占用。" }
    } elseif ($portBusy) {
        $pids = @(Get-ListenerPids $Port)
        Write-Err "端口 $Port 已被其它程序占用（PID: $($pids -join ', ')；未通过 /api/health 校验）。`n脚本不会结束未知进程，请手动关闭它或换端口（-Port）。"
        exit 1
    }
    # ---------------------------------------------------------------- 3. 启动
    $listenHost = if ($LocalOnly) { '127.0.0.1' } else { '0.0.0.0' }
    $url = "http://127.0.0.1:$Port/"
    Write-Host ''
    Write-Host '==========================================================' -ForegroundColor DarkGray
    Write-Host ' 角色识别与复核服务' -ForegroundColor Cyan
    Write-Host '==========================================================' -ForegroundColor DarkGray
    Write-Host " 本机:   $url"
    if ($LocalOnly) {
        Write-Host ' 局域网: 仅本机（-LocalOnly）' -ForegroundColor DarkGray
    } else {
        Write-Host ' 局域网:'
        $seen = @{}
        [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
            Where-Object { $_.OperationalStatus -eq 'Up' -and $_.NetworkInterfaceType -ne 'Loopback' } |
            ForEach-Object {
                $ni = $_
                foreach ($ua in $ni.GetIPProperties().UnicastAddresses) {
                    if ($ua.Address.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { continue }
                    $ip = $ua.Address.ToString()
                    if ($ip.StartsWith('169.254.')) { continue }
                    if ($seen.ContainsKey($ip)) { continue }
                    $seen[$ip] = $true
                    Write-Host ("   {0}: http://{1}:{2}/" -f $ni.Name, $ip, $Port)
                }
            }
        Write-Host '   （另一台电脑访问还需在 Windows 防火墙放行该端口，见 README「局域网访问」）' -ForegroundColor DarkGray
    }
    Write-Host ' Ctrl+C 或关闭本窗口停止服务' -ForegroundColor DarkGray
    Write-Host ''

    if (-not $NoBrowser) {
        $browserJob = Start-Job -ScriptBlock {
            param([int]$p, [string]$u)
            for ($i = 0; $i -lt 90; $i++) {
                try {
                    $r = Invoke-RestMethod -Uri "http://127.0.0.1:$p/api/health" -TimeoutSec 2
                    if ($null -ne $r -and $null -ne $r.PSObject.Properties["status"]) { Start-Process $u; return }
                } catch { }
                Start-Sleep -Milliseconds 700
            }
        } -ArgumentList $Port, $url
    }

    & $python $runApi --host $listenHost --port $Port
    $exitCode = $LASTEXITCODE
} catch {
    Write-Err $_.Exception.Message
    $exitCode = 1
} finally {
    if ($null -ne $browserJob) {
        Stop-Job -Job $browserJob -ErrorAction SilentlyContinue
        Remove-Job -Job $browserJob -Force -ErrorAction SilentlyContinue
    }
    Pop-Location
}

exit $exitCode
