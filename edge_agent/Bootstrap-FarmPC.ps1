<#
.SYNOPSIS
    Secret-free bootstrap & setup for a BakAI-II farm PC (e.g. AVIDAN-AFI / farm 155100):
    - Verifies real Git and real Python 3.11+ (ignores WindowsApps store stubs).
      If missing (or if optional -AllowWinget fails), stops cleanly with JSON output without running any fallback EXE installer.
    - Installs missing pip packages (httpx, python-dotenv, openpyxl) if needed.
    - Clones or updates C:\BakAI-II cleanly (handles PowerShell 5.1 stderr safely).
    - Reads any agent_api_key ONLY from local machine sources ($env:BAKAI_AGENT_API_KEY,
      <DataRoot>\config\agent_key.secret, existing farm_identity.json, or .env.local) -- NEVER from CLI args.
    - Writes farm_identity.json, creates Desktop GUI shortcut, and optionally registers Cloud-only scheduled tasks (-RegisterTasks).
    - Never touches Excel/Office or BakAI-1 tasks.
#>
param(
    [string]$FarmId = "155100",
    [string]$FarmName = "Avidan Dairy Farm",
    [string]$BackendUrl = "https://bakai-ii-cloud.onrender.com",
    [string]$RepoDir = "C:\BakAI-II",
    [string]$DataRoot = "C:\BakAI2_Data",
    [string]$NoaExe = "C:\Program Files\NOA\hlv\application\noa.exe",
    [string]$IcbaPath = "C:\Afimilk\ICBA\ICBA.DAT",
    [string]$SavefileDir = "C:\AFIFARM\SAVEFILE",
    [string]$AfishareDir = "C:\AIShare\AFIShare",
    [switch]$AllowWinget,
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
            $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
            $ver = (& $cmd.Source --version 2>&1 | Out-String).Trim()
            $ErrorActionPreference = $prev
            if ($ver -match "Python 3\.1[1-9]|Python 3\.[2-9]") {
                if ($cand -eq "py") {
                    $prev2 = $ErrorActionPreference; $ErrorActionPreference = "Continue"
                    $realExe = (& $cmd.Source -3 -c "import sys; print(sys.executable)" 2>$null | Out-String).Trim()
                    $ErrorActionPreference = $prev2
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
    agent_key_source = "none"
    shortcut_created = $false
    tasks_registered = $false
    cloud_probe = $null
    errors = @()
}

# 1. Check Git (optional winget only if -AllowWinget; never run any fallback EXE installer)
$gitExe = Find-RealGit
if (-not $gitExe) {
    if ($DryRun) {
        $log.git_action = "dry_run_missing"
    } elseif ($AllowWinget) {
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if ($winget) {
            $prevEap = $ErrorActionPreference
            try {
                $ErrorActionPreference = "Continue"
                $wgOut = (& $winget.Source install --id Git.Git -e --silent --accept-package-agreements --accept-source-agreements --scope machine 2>&1 | Out-String).Trim()
                $wgExit = $LASTEXITCODE
                $gitExe = Find-RealGit
                if ($gitExe) { $log.git_action = "installed_via_winget" }
                else {
                    $log.git_action = "winget_failed (exit=$wgExit)"
                    $log.errors += "Git missing and winget failed (exit=$wgExit): $wgOut"
                }
            } finally { $ErrorActionPreference = $prevEap }
        } else {
            $log.git_action = "missing_no_winget"
            $log.errors += "Git is not installed and winget is unavailable."
        }
    } else {
        $log.git_action = "missing"
        $log.errors += "Git is not installed on this station."
    }
}
if ($gitExe) {
    $log.git_exe = $gitExe
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $log.git_version = (& $gitExe --version 2>&1 | Out-String).Trim()
    $ErrorActionPreference = $prevEap
}

# 2. Check real Python 3.11+ (never run any fallback EXE installer)
$pyExe = Find-RealPython
if (-not $pyExe) {
    if ($DryRun) {
        $log.python_action = "dry_run_missing"
    } elseif ($AllowWinget) {
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if ($winget) {
            $prevEap = $ErrorActionPreference
            try {
                $ErrorActionPreference = "Continue"
                $wgPyOut = (& $winget.Source install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements --scope machine 2>&1 | Out-String).Trim()
                $wgPyExit = $LASTEXITCODE
                $pyExe = Find-RealPython
                if ($pyExe) { $log.python_action = "installed_via_winget" }
                else {
                    $log.python_action = "winget_failed (exit=$wgPyExit)"
                    $log.errors += "Python missing and winget failed (exit=$wgPyExit): $wgPyOut"
                }
            } finally { $ErrorActionPreference = $prevEap }
        } else {
            $log.python_action = "missing_no_winget"
            $log.errors += "Python 3.11+ is not installed and winget is unavailable."
        }
    } else {
        $log.python_action = "missing"
        $log.errors += "Real Python 3.11+ is not installed on this station."
    }
}
if ($pyExe) {
    $log.python_exe = $pyExe
    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $log.python_version = (& $pyExe --version 2>&1 | Out-String).Trim()
        foreach ($mod in @("httpx", "dotenv", "openpyxl")) {
            & $pyExe -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('$mod') else 1)"
            $log.pip_packages[$mod] = ($LASTEXITCODE -eq 0)
        }
        $missingMods = @($log.pip_packages.Keys | Where-Object { -not $log.pip_packages[$_] })
        if ($missingMods.Count -gt 0 -and -not $DryRun) {
            & $pyExe -m pip install httpx python-dotenv openpyxl --quiet 2>&1 | Out-Null
            foreach ($mod in @("httpx", "dotenv", "openpyxl")) {
                & $pyExe -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('$mod') else 1)"
                $log.pip_packages[$mod] = ($LASTEXITCODE -eq 0)
            }
        }
    } catch {
        $log.errors += "pip check/install error: $($_.Exception.Message)"
    } finally { $ErrorActionPreference = $prevEap }
}

# Stop immediately with clean JSON if Git or Python is missing (unless DryRun)
if ((-not $gitExe -or -not $pyExe) -and -not $DryRun) {
    $log.finished_at = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $log | ConvertTo-Json -Depth 5
    exit 1
}

# 3. Clone or update BakAI-II repo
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
                if (-not (Test-Path -LiteralPath (Join-Path $RepoDir "backend\main.py"))) {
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

# 4. Initialize DataRoot, farm_identity.json & .env.local (reads key ONLY from local secure sources)
if ($DryRun) {
    $log.dry_run_note = "DryRun enabled: no folders, config files, shortcuts, or scheduled tasks were created or modified."
} else {
    try {
        foreach ($sub in @("config", "logs", "exports\noa", "exports\afimilk", "exports\icba", "exports\cattleeye", "queue\pending", "queue\verified", "queue\failed")) {
            New-Item -ItemType Directory -Path (Join-Path $DataRoot $sub) -Force | Out-Null
        }
        $cfgFile = Join-Path $DataRoot "config\farm_identity.json"
        $secretKeyFile = Join-Path $DataRoot "config\agent_key.secret"
        $envFile = Join-Path $RepoDir ".env.local"

        $existingCfg = $null
        if (Test-Path -LiteralPath $cfgFile) {
            try { $existingCfg = Get-Content -LiteralPath $cfgFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
        }

        $effKey = ""
        if ($env:BAKAI_AGENT_API_KEY) {
            $effKey = $env:BAKAI_AGENT_API_KEY.Trim()
            $log.agent_key_source = "env:BAKAI_AGENT_API_KEY"
        } elseif (Test-Path -LiteralPath $secretKeyFile) {
            $effKey = (Get-Content -LiteralPath $secretKeyFile -Raw -Encoding UTF8).Trim()
            if ($effKey) {
                Remove-Item -LiteralPath $secretKeyFile -Force -ErrorAction SilentlyContinue
                $log.agent_key_source = "local_secret_file_imported"
            }
        } elseif ($existingCfg -and $existingCfg.agent_api_key) {
            $effKey = [string]$existingCfg.agent_api_key
            $log.agent_key_source = "existing_farm_identity"
        } elseif (Test-Path -LiteralPath $envFile) {
            foreach ($l in (Get-Content -LiteralPath $envFile -Encoding UTF8)) {
                if ($l -match '^\s*(?:AGENT_API_KEY|BAKAI_API_KEY)\s*=\s*(.+?)\s*$') {
                    $effKey = $matches[1].Trim().Trim('"').Trim("'")
                    if ($effKey) { $log.agent_key_source = "existing_env_local"; break }
                }
            }
        }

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
if ($log.errors.Count -gt 0) { exit 1 }
