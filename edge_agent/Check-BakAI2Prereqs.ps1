<#
.SYNOPSIS
    Read-only environment, software version, license, path, and connectivity check
    before installing BakAI-II on an existing farm PC (e.g., Avidan Farm).
    Safe to run standalone via BakAI-1 PowerShell Runner; makes zero changes.
#>
$ErrorActionPreference = "SilentlyContinue"

function Test-CommandInfo([string]$Cmd) {
    $c = Get-Command $Cmd -ErrorAction SilentlyContinue
    if (-not $c) { return @{ installed = $false; path = $null; version = $null } }
    $ver = ""
    try { $ver = (& $c.Source --version 2>&1 | Select-Object -First 1) } catch {}
    return @{ installed = $true; path = $c.Source; version = "$ver".Trim() }
}

$out = [ordered]@{
    collected_at = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz")
    computer_name = $env:COMPUTERNAME
    user_name = "$env:USERDOMAIN\$env:USERNAME"
    os = @{}
    powershell = @{
        version = $PSVersionTable.PSVersion.ToString()
        edition = $PSVersionTable.PSEdition
        execution_policy_user = (Get-ExecutionPolicy -Scope CurrentUser).ToString()
        execution_policy_machine = (Get-ExecutionPolicy -Scope LocalMachine).ToString()
        is_64bit = [Environment]::Is64BitOperatingSystem
    }
    disk_c_free_gb = $null
    git = Test-CommandInfo "git"
    python = @{}
    excel_office = @{}
    noa = @{}
    afifarm = @{}
    bakai1_existing = @{}
    network = @{}
}

# OS + Free Space
$osInfo = Get-CimInstance Win32_OperatingSystem
if ($osInfo) {
    $out.os = @{
        caption = $osInfo.Caption
        version = $osInfo.Version
        build = $osInfo.BuildNumber
        last_boot = $osInfo.LastBootUpTime.ToString("yyyy-MM-dd HH:mm:ss")
    }
}
$drv = Get-PSDrive -Name C -ErrorAction SilentlyContinue
if ($drv) { $out.disk_c_free_gb = [Math]::Round($drv.Free / 1GB, 2) }

# Python + required packages
$pyList = @()
foreach ($cmdName in @("python", "python3", "py")) {
    $c = Get-Command $cmdName -ErrorAction SilentlyContinue
    if ($c) {
        $ver = (& $c.Source --version 2>&1 | Select-Object -First 1)
        $pyDir = Split-Path -Parent $c.Source
        $hasPyW = Test-Path (Join-Path $pyDir "pythonw.exe")
        $pkgs = @{}
        foreach ($mod in @("httpx", "psycopg2", "openpyxl", "dotenv", "fastapi", "uvicorn")) {
            & $c.Source -c "import $mod" 2>$null
            $pkgs[$mod] = ($LASTEXITCODE -eq 0)
        }
        $pyList += @{ cmd = $cmdName; path = $c.Source; version = "$ver".Trim(); has_pythonw = $hasPyW; modules = $pkgs }
    }
}
$out.python = @{ candidates = $pyList }

# Excel + Office License Status (read-only)
$excelPath = $null
foreach ($p in @(
    "$env:ProgramFiles\Microsoft Office\root\Office16\EXCEL.EXE",
    "${env:ProgramFiles(x86)}\Microsoft Office\root\Office16\EXCEL.EXE",
    "$env:ProgramFiles\Microsoft Office\Office16\EXCEL.EXE",
    "${env:ProgramFiles(x86)}\Microsoft Office\Office16\EXCEL.EXE",
    "$env:ProgramFiles\Microsoft Office\Office15\EXCEL.EXE"
)) {
    if ($p -and (Test-Path -LiteralPath $p)) { $excelPath = $p; break }
}
$excelVer = $null
if ($excelPath) { $excelVer = (Get-Item -LiteralPath $excelPath).VersionInfo.ProductVersion }
$officeLicenses = @()
try {
    # 0ff1ce15-a989-479d-af46-f275c6370663 is Microsoft Office Licensing ApplicationId
    $prods = Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationId='0ff1ce15-a989-479d-af46-f275c6370663' AND PartialProductKey IS NOT NULL"
    foreach ($pr in $prods) {
        $statusTxt = switch ([int]$pr.LicenseStatus) {
            0 { "Unlicensed" }
            1 { "Licensed" }
            2 { "OOBGrace" }
            3 { "OOTGrace" }
            4 { "NonGenuineGrace" }
            5 { "Notification" }
            6 { "ExtendedGrace" }
            default { "Status_$($pr.LicenseStatus)" }
        }
        $officeLicenses += @{ name = $pr.Name; status = $statusTxt; partial_key = $pr.PartialProductKey }
    }
} catch {}
$winLicense = $null
try {
    $wp = Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationId='55c92734-d682-4d71-983e-d6ec3f16059f' AND PartialProductKey IS NOT NULL" | Select-Object -First 1
    if ($wp) { $winLicense = @{ name = $wp.Name; status_code = $wp.LicenseStatus } }
} catch {}
$out.excel_office = @{
    excel_installed = [bool]$excelPath
    excel_path = $excelPath
    excel_version = $excelVer
    office_licenses = $officeLicenses
    windows_license = $winLicense
}

# NOA executable & running status
$noaPaths = @()
foreach ($np in @(
    "$env:ProgramFiles\NOA\hlv\application\noa.exe",
    "${env:ProgramFiles(x86)}\NOA\hlv\application\noa.exe",
    "C:\NOA\hlv\application\noa.exe"
)) {
    if ($np -and (Test-Path -LiteralPath $np)) {
        $vi = (Get-Item -LiteralPath $np).VersionInfo
        $noaPaths += @{ path = $np; product_version = $vi.ProductVersion; file_version = $vi.FileVersion }
    }
}
$noaProcs = @(Get-Process -Name "*noa*" -ErrorAction SilentlyContinue | Select-Object -Property ProcessName, Id, MainWindowTitle, Path)
$out.noa = @{ executables = $noaPaths; running_processes = $noaProcs }

# AfiFarm directories, ICBA.DAT, SAVEFILE, AFIShare
$icbaFound = @()
foreach ($ip in @("C:\Afimilk\ICBA\ICBA.DAT", "C:\AIShare\AFIShare\ICBA.DAT", "C:\AFIFARM\ICBA\ICBA.DAT", "C:\ICBA\ICBA.DAT", "C:\AIShare\ICBA.DAT")) {
    if (Test-Path -LiteralPath $ip) {
        $fi = Get-Item -LiteralPath $ip
        $icbaFound += @{ path = $ip; size_kb = [Math]::Round($fi.Length / 1KB, 1); last_write = $fi.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss") }
    }
}
$savefileDir = @("C:\AFIFARM\SAVEFILE", "C:\Afimilk\SAVEFILE") | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
$savefileLatest = $null
if ($savefileDir) {
    $sf = Get-ChildItem -LiteralPath $savefileDir -Filter "*.csv" -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($sf) { $savefileLatest = @{ name = $sf.Name; last_write = $sf.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss") } }
}
$afishareDirs = @()
foreach ($ad in @(
    "C:\AIShare\AFIShare",
    "C:\AIShare",
    (Join-Path $env:USERPROFILE "OneDrive\AIShare\AFIShare")
)) {
    if (Test-Path -LiteralPath $ad) {
        $af = Get-ChildItem -LiteralPath $ad -Filter "*.csv" -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        $afishareDirs += @{ path = $ad; latest_csv = if ($af) { "$($af.Name) ($($af.LastWriteTime.ToString('yyyy-MM-dd HH:mm')))" } else { $null } }
    }
}
$afiProcs = @(Get-Process -Name "*Afi*","*afifarm*" -ErrorAction SilentlyContinue | Select-Object -Property ProcessName, Id, MainWindowTitle)
$out.afifarm = @{
    icba_candidates = $icbaFound
    savefile_dir = $savefileDir
    savefile_latest_csv = $savefileLatest
    afishare_candidates = $afishareDirs
    running_processes = $afiProcs
}

# Existing BakAI-1 folders & scheduled tasks
$bakaiDirs = @("C:\AIShare", "C:\BakAI", "C:\BakAI1", "C:\BakAI2_Data", "C:\BakAI-II") | Where-Object { Test-Path -LiteralPath $_ }
$tasks = @(Get-ScheduledTask | Where-Object { $_.TaskName -match 'bakai|noa|afimilk|afifarm|insem|herd|milkreview|vetvisit|cattleeye' } | ForEach-Object {
    $info = Get-ScheduledTaskInfo -TaskName $_.TaskName -ErrorAction SilentlyContinue
    @{ name = $_.TaskName; state = $_.State.ToString(); last_run = if ($info) { "$($info.LastRunTime)" } else { $null }; last_result = if ($info) { $info.LastTaskResult } else { $null } }
})
$out.bakai1_existing = @{ folders = $bakaiDirs; related_scheduled_tasks = $tasks }

# Cloud Reachability
foreach ($target in @(
    @{ name = "bakai2_cloud"; url = "https://bakai-ii-cloud.onrender.com/health" },
    @{ name = "github"; url = "https://github.com" }
)) {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $r = Invoke-WebRequest -Uri $target.url -Method Get -TimeoutSec 10 -UseBasicParsing
        $out.network[$target.name] = @{ ok = $true; status_code = [int]$r.StatusCode }
    } catch {
        $out.network[$target.name] = @{ ok = $false; error = $_.Exception.Message }
    }
}

$out | ConvertTo-Json -Depth 6
