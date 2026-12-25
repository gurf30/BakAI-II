<#
.SYNOPSIS
    Unattended bootstrap for a BakAI-II farm PC (e.g. AVIDAN-AFI / farm 155100):
    - Installs real Git for Windows (if missing)
    - Installs real Python 3.12 64-bit for all users (ignoring WindowsApps store stub) + httpx, python-dotenv, openpyxl
    - Clones or updates C:\BakAI-II from GitHub
    - Creates C:\BakAI2_Data folders & writes farm_identity.json + .env.local
    - Creates Desktop shortcut for Install-BakAI2Farm-GUI.ps1
    - Optionally verifies cloud auth & registers Cloud-only scheduled tasks when -AgentApiKey is supplied
    - NEVER touches Excel/Office or BakAI-1 tasks.
#>
param(
    [string]$FarmId = "155100",
    [string]$FarmName = "Avidan Dairy Farm",
    [string]$BackendUrl = "https://bakai-ii-cloud.onrender.com",
    [string]$AgentApiKey = "",
    [string]$RepoDir = "C:\BakAI-II",
    [string]$DataRoot = "C:\BakAI2_Data",
    [string]$NoaExe = "C:\Program Files\NOA\hlv\application\noa.exe",
    [string]$IcbaPath = "C:\Afimilk\ICBA\ICBA.DAT",
    [string]$SavefileDir = "C:\AFIFARM\SAVEFILE",
    [string]$AfishareDir = "C:\AIShare\AFIShare",
    [switch]$RegisterTasks,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Refresh-SessionPath {
    $mPath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $uPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = ($mPath, $uPath | Where-Object { $_ }) -join ";"
}

function Find-RealGit {
    Refresh-SessionPath
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd -and (Test-Path -LiteralPath $cmd.Source)) { return $cmd.Source }
    foreach ($p in @("$env:ProgramFiles\Git\cmd\git.exe", "$env:ProgramFiles\Git\bin\git.exe", "${env:ProgramFiles(x86)}\Git\cmd\git.exe")) {
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return $null
}

function Find-RealPython {
    Refresh-SessionPath
    foreach ($cand in @("python", "py")) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*\WindowsApps\*") -and (Test-Path -LiteralPath $cmd.Source)) {
            $ver = (& $cmd.Source --version 2>&1 | Out-String).Trim()
            if ($ver -match "Python 3\.1[1-9]|Python 3\.[2-9]") {
                if ($cand -eq "py") {
                    $realExe = (& $cmd.Source -3 -c "import sys; print(sys.executable)" 2>$null | Out-String).Trim()
                    if ($realExe -and (Test-Path -LiteralPath $realExe)) { return $realExe }
                }
                return $cmd.Source
            }
        }
    }
    foreach ($p in @(
        "$env:ProgramFiles\Python312\python.exe",
        "$env:ProgramFiles\Python313\python.exe",
        "$env:ProgramFiles\Python311\python.exe",
        "C:\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
    )) {
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return $null
}

$log = [ordered]@{
    dry_run = [bool]$DryRun
    started_at = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    computer = $env:COMPUTERNAME
    farm_id = $FarmId
    git_action = "unchanged"
    git_exe = $null
    git_version = $null
    python_action = "unchanged"
    python_exe = $null
    python_version = $null
    pip_packages = @{}
    repo_action = "none"
    repo_commit = $null
    config_saved = $false
    shortcut_created = $false
    tasks_registered = $false
    cloud_probe = $null
    errors = @()
}

# 1. Install Git via winget only (never run fallback installer that could close/restart open apps)
$gitExe = Find-RealGit
if (-not $gitExe -and $DryRun) {
    $log.git_action = "dry_run_would_install_via_winget"
}
if (-not $gitExe -and -not $DryRun) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        $log.git_action = "winget_not_found"
        $log.errors += "Git missing and winget not found; skipped fallback installer to protect open farm apps."
    } else {
        $prevEap = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $wgOut = (& $winget.Source install --id Git.Git -e --silent --accept-package-agreements --accept-source-agreements --scope machine 2>&1 | Out-String).Trim()
            $wgExit = $LASTEXITCODE
            $gitExe = Find-RealGit
            if ($gitExe) {
                $log.git_action = "installed_via_winget"
            } else {
                $log.git_action = "winget_failed (exit=$wgExit)"
                $log.errors += "Git winget install failed (exit=$wgExit): $wgOut"
            }
        } catch {
            $log.git_action = "winget_exception"
            $log.errors += "Git winget exception: $($_.Exception.Message)"
        } finally {
            $ErrorActionPreference = $prevEap
        }
    }
}
if ($gitExe) {
    $log.git_exe = $gitExe
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $log.git_version = (& $gitExe --version 2>&1 | Out-String).Trim()
    $ErrorActionPreference = $prevEap
}

# 2. Install real Python 3.12 if missing (never touch WindowsApps stub)
$pyExe = Find-RealPython
if (-not $pyExe -and $DryRun) {
    $log.python_action = "dry_run_would_install"
}
if (-not $pyExe -and -not $DryRun) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        $prevEap = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            & $winget.Source install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements --scope machine 2>&1 | Out-Null
            $pyExe = Find-RealPython
            if ($pyExe) { $log.python_action = "installed_via_winget" }
        } catch {} finally {
            $ErrorActionPreference = $prevEap
        }
    }
}
if (-not $pyExe -and -not $DryRun) {
    try {
        $pyUrl = "https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe"
        $tmpPy = Join-Path $env:TEMP "python-3.12.9-amd64.exe"
        Invoke-WebRequest -Uri $pyUrl -OutFile $tmpPy -UseBasicParsing -TimeoutSec 180
        $p = Start-Process -FilePath $tmpPy -ArgumentList "/quiet /norestart InstallAllUsers=1 PrependPath=1 Include_test=0 Shortcuts=0" -Wait -PassThru
        Remove-Item -LiteralPath $tmpPy -Force -ErrorAction SilentlyContinue
        $pyExe = Find-RealPython
        if ($pyExe) { $log.python_action = "installed_via_python_org_3.12.9 (exit=$($p.ExitCode))" }
    } catch {
        $log.errors += "Python install error: $($_.Exception.Message)"
    }
}
if ($pyExe) {
    $log.python_exe = $pyExe
    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $log.python_version = (& $pyExe --version 2>&1 | Out-String).Trim()
        if (-not $DryRun) {
            & $pyExe -m pip install --upgrade pip --quiet 2>&1 | Out-Null
            & $pyExe -m pip install httpx python-dotenv openpyxl --quiet 2>&1 | Out-Null
        }
        foreach ($mod in @("httpx", "dotenv", "openpyxl")) {
            & $pyExe -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('$mod') else 1)"
            $log.pip_packages[$mod] = ($LASTEXITCODE -eq 0)
        }
    } catch {
        $log.errors += "pip check/install error: $($_.Exception.Message)"
    } finally {
        $ErrorActionPreference = $prevEap
    }
} else {
    $log.errors += "Real Python 3.11+ still not found after install attempt."
}

# 3. Clone or update BakAI-II repo (avoid PowerShell 5.1 stderr NativeCommandError trap on git progress output)
if ($gitExe) {
    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        if ($DryRun) {
            if (Test-Path -LiteralPath (Join-Path $RepoDir ".git")) {
                $log.repo_action = "dry_run_exists_would_pull"
                $log.repo_commit = (& $gitExe -C $RepoDir rev-parse --short HEAD 2>&1 | Out-String).Trim()
            } else {
                $log.repo_action = "dry_run_would_clone"
            }
        } else {
            if ((Test-Path -LiteralPath $RepoDir) -and -not (Test-Path -LiteralPath (Join-Path $RepoDir ".git"))) {
                $hasMainPy = Test-Path -LiteralPath (Join-Path $RepoDir "backend\main.py")
                if (-not $hasMainPy) {
                    Remove-Item -LiteralPath $RepoDir -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
            if (Test-Path -LiteralPath (Join-Path $RepoDir ".git")) {
                $gOut = (& $gitExe -C $RepoDir pull --ff-only origin main 2>&1 | Out-String).Trim()
                if ($LASTEXITCODE -ne 0) {
                    $gOut2 = (& $gitExe -C $RepoDir fetch --quiet origin main 2>&1 | Out-String).Trim()
                    if ($LASTEXITCODE -eq 0) {
                        & $gitExe -C $RepoDir checkout -q main 2>&1 | Out-Null
                        & $gitExe -C $RepoDir reset --hard origin/main 2>&1 | Out-Null
                    }
                    if ($LASTEXITCODE -ne 0) {
                        $log.errors += "Git pull error: $gOut $gOut2"
                    } else {
                        $log.repo_action = "fetched_and_reset_origin_main"
                    }
                } else {
                    $log.repo_action = "pulled_origin_main"
                }
            } else {
                $parent = Split-Path -Parent $RepoDir
                if ($parent -and -not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
                $cOut = (& $gitExe clone --quiet https://github.com/gurf30/BakAI-II.git $RepoDir 2>&1 | Out-String).Trim()
                if ($LASTEXITCODE -ne 0) {
                    $log.errors += "Git clone error (exit=$LASTEXITCODE): $cOut"
                } else {
                    $log.repo_action = "cloned_fresh"
                }
            }
            if (Test-Path -LiteralPath (Join-Path $RepoDir ".git")) {
                $log.repo_commit = (& $gitExe -C $RepoDir rev-parse --short HEAD 2>&1 | Out-String).Trim()
            }
        }
    } catch {
        $log.errors += "Git clone/pull error: $($_.Exception.Message)"
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

# 4. Initialize DataRoot, farm_identity.json & .env.local (preserve existing agent_api_key if not passed)
if ($DryRun) {
    $log.config_saved = $false
    $log.shortcut_created = $false
    $log.tasks_registered = $false
    $log.dry_run_note = "DryRun enabled: no folders, config files, shortcuts, or scheduled tasks were created or modified."
} else {
try {
    foreach ($sub in @("config", "logs", "exports\noa", "exports\afimilk", "exports\icba", "exports\cattleeye", "queue\pending", "queue\verified", "queue\failed")) {
        New-Item -ItemType Directory -Path (Join-Path $DataRoot $sub) -Force | Out-Null
    }
    $cfgFile = Join-Path $DataRoot "config\farm_identity.json"
    $existingCfg = $null
    if (Test-Path -LiteralPath $cfgFile) {
        try { $existingCfg = Get-Content -LiteralPath $cfgFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
    }
    $effKey = if ($AgentApiKey) { $AgentApiKey.Trim() } elseif ($existingCfg.agent_api_key) { [string]$existingCfg.agent_api_key } else { "" }

    $identObj = [ordered]@{
        farm_id = $FarmId
        farm_name = $FarmName
        machine_name = $env:COMPUTERNAME
        noa_exe = $NoaExe
        icba_source_path = $IcbaPath
        afimilk_savefile_dir = $SavefileDir
        afimilk_onedrive_afishare_dir = $AfishareDir
        noa_export_dir = (Join-Path $DataRoot "exports\noa")
        afimilk_export_dir = (Join-Path $DataRoot "exports\afimilk")
        icba_export_dir = (Join-Path $DataRoot "exports\icba")
        cattleeye_export_dir = (Join-Path $DataRoot "exports\cattleeye")
        backend_url = $BackendUrl.TrimEnd("/")
        farm_guard = (Join-Path $RepoDir "edge_agent\robot_runner\Bakai_FarmGuard.ps1")
    }
    if ($effKey) { $identObj["agent_api_key"] = $effKey }
    [System.IO.File]::WriteAllText($cfgFile, ($identObj | ConvertTo-Json -Depth 4) + "`n", [System.Text.UTF8Encoding]::new($false))
    $log.config_saved = $true

    if (Test-Path -LiteralPath $RepoDir) {
        $envFile = Join-Path $RepoDir ".env.local"
        $envLines = New-Object System.Collections.Generic.List[string]
        if (Test-Path -LiteralPath $envFile) { foreach ($l in (Get-Content -LiteralPath $envFile -Encoding UTF8)) { $envLines.Add($l) } }
        $pairs = [ordered]@{ CORE_API_URL = $BackendUrl.TrimEnd("/"); BAKAI_DATA_ROOT = $DataRoot }
        if ($effKey) { $pairs["AGENT_API_KEY"] = $effKey }
        foreach ($kv in $pairs.GetEnumerator()) {
            $newLine = "$($kv.Key)='$($kv.Value)'"
            $pat = "^" + [regex]::Escape($kv.Key) + "="
            $rep = $false
            for ($i = 0; $i -lt $envLines.Count; $i++) { if ($envLines[$i] -match $pat) { $envLines[$i] = $newLine; $rep = $true } }
            if (-not $rep) { $envLines.Add($newLine) }
        }
        [System.IO.File]::WriteAllLines($envFile, $envLines, [System.Text.UTF8Encoding]::new($false))
    }

    # Desktop shortcut to GUI installer
    $guiPath = Join-Path $RepoDir "edge_agent\Install-BakAI2Farm-GUI.ps1"
    if (Test-Path -LiteralPath $guiPath) {
        $desk = [Environment]::GetFolderPath("Desktop")
        if ($desk) {
            $lnkPath = Join-Path $desk "BakAI-II Installer ($FarmId).lnk"
            $ws = New-Object -ComObject WScript.Shell
            $sc = $ws.CreateShortcut($lnkPath)
            $sc.TargetPath = "powershell.exe"
            $sc.Arguments = "-NoProfile -STA -ExecutionPolicy Bypass -File `"$guiPath`" -ConfigPath `"$cfgFile`""
            $sc.WorkingDirectory = $RepoDir
            $sc.Save()
            $log.shortcut_created = $true
        }
    }

    # Optional: probe cloud & register scheduled tasks if AgentApiKey was supplied
    if ($effKey) {
        try {
            $probe = Invoke-RestMethod -Uri "$($BackendUrl.TrimEnd('/'))/api/farms/$FarmId/onboarding-status" -Headers @{ "X-API-Key" = $effKey } -Method Get -TimeoutSec 15
            $log.cloud_probe = @{ ok = $true; herd_all_bootstrap_done = $probe.herd_all_bootstrap_done }
        } catch {
            $log.cloud_probe = @{ ok = $false; error = $_.Exception.Message }
        }
    }
    if ($RegisterTasks -and $pyExe) {
        $tsScript = Join-Path $RepoDir "edge_agent\setup_scheduled_tasks.ps1"
        if (Test-Path -LiteralPath $tsScript) {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $tsScript -RepoRoot $RepoDir -ConfigPath $cfgFile -LogDir (Join-Path $DataRoot "logs") -PythonExe $pyExe -SkipBackend | Out-Null
            if ($LASTEXITCODE -eq 0) { $log.tasks_registered = $true }
        }
    }
} catch {
    $log.errors += "Config/Init error: $($_.Exception.Message)"
}
}

$log.finished_at = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
$log | ConvertTo-Json -Depth 5
