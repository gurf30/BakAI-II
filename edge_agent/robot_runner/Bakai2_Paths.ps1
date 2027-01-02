function Get-BakaiRepoRoot {
    $here = $PSScriptRoot
    if (-not $here) { $here = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $edge = Split-Path -Parent $here
    return (Split-Path -Parent $edge)
}

function Read-BakaiEnvFile([string]$Path) {
    $map = @{}
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return $map }
    foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        if ($line -match '^\s*([^#][^=]+?)\s*=\s*(.+?)\s*$') {
            $map[$matches[1].Trim()] = $matches[2].Trim().Trim('"').Trim("'")
        }
    }
    return $map
}

function Resolve-BakaiPaths {
    param(
        [string]$ConfigPath = "",
        [string]$ExportDir = ""
    )

    $dataRoot = "C:\BakAI2_Data"
    if ($env:BAKAI_DATA_ROOT) { $dataRoot = $env:BAKAI_DATA_ROOT }

    $candidates = @()
    if ($ConfigPath) { $candidates += $ConfigPath }
    if ($env:BAKAI_CONFIG) { $candidates += $env:BAKAI_CONFIG }
    $candidates += (Join-Path $dataRoot "config\farm_identity.json")

    $found = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    $cfg = $null
    if ($found) {
        $cfg = Get-Content -LiteralPath $found -Raw -Encoding UTF8 | ConvertFrom-Json
    }

    $repo = Get-BakaiRepoRoot
    $envMap = Read-BakaiEnvFile (Join-Path $repo ".env.local")

    $noaExport = $ExportDir
    if ([string]::IsNullOrWhiteSpace($noaExport) -and $cfg) { $noaExport = [string]$cfg.noa_export_dir }
    if ([string]::IsNullOrWhiteSpace($noaExport)) { $noaExport = Join-Path $dataRoot "exports\noa" }

    $noaExe = ""
    $guard = ""
    $share = ""
    $afimilk = ""
    $icba = ""
    $farmId = ""
    $apiUrl = ""
    if ($cfg) {
        $noaExe = [string]$cfg.noa_exe
        $guard = [string]$cfg.farm_guard
        $share = [string]$cfg.noa_share_dir
        $afimilk = [string]$cfg.afimilk_export_dir
        $icba = [string]$cfg.icba_source_path
        $farmId = [string]$cfg.farm_id
        $apiUrl = [string]$cfg.backend_url
    }
    if ([string]::IsNullOrWhiteSpace($noaExe)) {
        $noaExe = Join-Path ${env:ProgramFiles} "NOA\hlv\application\noa.exe"
    }
    $localGuard = Join-Path $PSScriptRoot "Bakai_FarmGuard.ps1"
    if ([string]::IsNullOrWhiteSpace($guard) -or -not (Test-Path -LiteralPath $guard)) {
        if (Test-Path -LiteralPath $localGuard) { $guard = $localGuard }
    }
    if ([string]::IsNullOrWhiteSpace($share)) { $share = Join-Path $dataRoot "logs" }
    if ([string]::IsNullOrWhiteSpace($afimilk)) { $afimilk = Join-Path $dataRoot "exports\afimilk" }
    if ([string]::IsNullOrWhiteSpace($apiUrl)) { $apiUrl = [string]$envMap["CORE_API_URL"] }
    if ([string]::IsNullOrWhiteSpace($apiUrl)) { $apiUrl = [string]$envMap["BAKAI_API_URL"] }
    if ([string]::IsNullOrWhiteSpace($apiUrl)) { $apiUrl = [string]$envMap["NEXT_PUBLIC_API_URL"] }
    if ([string]::IsNullOrWhiteSpace($apiUrl)) { $apiUrl = "http://127.0.0.1:8000" }

    $apiKey = [string]$envMap["API_KEY"]
    if ([string]::IsNullOrWhiteSpace($apiKey)) { $apiKey = [string]$envMap["AGENT_API_KEY"] }
    if ([string]::IsNullOrWhiteSpace($apiKey)) { $apiKey = [string]$envMap["BAKAI_API_KEY"] }
    if ([string]::IsNullOrWhiteSpace($apiKey) -and $cfg) { $apiKey = [string]$cfg.agent_api_key }

    $script:BakaiConfigPath = $found
    $script:BakaiDataRoot = $dataRoot
    $script:BakaiLogDir = Join-Path $dataRoot "logs"
    $script:BakaiRepoRoot = $repo
    $script:BakaiFarmId = $farmId
    $script:BakaiApiUrl = $apiUrl.TrimEnd("/")
    $script:BakaiApiKey = $apiKey
    $script:BakaiNoaExe = $noaExe
    $script:BakaiFarmGuard = $guard
    $script:BakaiNoaShare = $share
    $script:BakaiAfimilkExport = $afimilk
    $script:BakaiIcbaSource = $icba
    return $noaExport
}

function New-BakaiHiddenPsAction {
    param(
        [Parameter(Mandatory = $true)][string]$PsArguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory
    )
    $hiddenVbs = Join-Path (Get-BakaiRepoRoot) "edge_agent\Run-HiddenPowerShell.vbs"
    if (Test-Path -LiteralPath $hiddenVbs) {
        return New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B //Nologo `"$hiddenVbs`" $PsArguments" -WorkingDirectory $WorkingDirectory
    }
    return New-ScheduledTaskAction -Execute "powershell.exe" -Argument $PsArguments -WorkingDirectory $WorkingDirectory
}

function Register-BakaiResumeTask {
    param(
        [Parameter(Mandatory = $true)][string]$TaskName,
        [Parameter(Mandatory = $true)][string]$ScriptPath,
        [string[]]$ScriptArgs = @(),
        [int]$IdleMinutes = 5,
        [int]$DelayMinutes = 0,
        [string]$CloudJobId = "",
        [switch]$UseSTA
    )
    if ([string]::IsNullOrWhiteSpace($TaskName) -or [string]::IsNullOrWhiteSpace($ScriptPath)) { return $false }
    try {
        if ([string]::IsNullOrWhiteSpace($CloudJobId) -and -not [string]::IsNullOrWhiteSpace($env:BAKAI_CLOUD_JOB_ID)) {
            $CloudJobId = $env:BAKAI_CLOUD_JOB_ID.Trim()
        }
        $waitIdleMins = if ($DelayMinutes -gt 0 -and -not $PSBoundParameters.ContainsKey("IdleMinutes")) { $DelayMinutes } else { $IdleMinutes }
        $waitIdleMins = [Math]::Max(1, $waitIdleMins)
        $runAt = (Get-Date).AddMinutes($waitIdleMins)
        $logDir = "C:\BakAI2_Data\logs"
        if ($script:BakaiLogDir) { $logDir = $script:BakaiLogDir }
        if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
        $resumeLog = Join-Path $logDir "robot_resume.log"

        $waiterScript = Join-Path $PSScriptRoot "Wait-BakaiIdleAndResume.ps1"
        $cleanArgs = @($ScriptArgs | ForEach-Object { [string]$_ })
        $argsJson = ConvertTo-Json -InputObject $cleanArgs -Compress
        $argsB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($argsJson))

        $staFlag = if ($UseSTA) { "-UseSTA " } else { "" }
        $jobFlag = if (-not [string]::IsNullOrWhiteSpace($CloudJobId)) { "-CloudJobId `"$CloudJobId`" " } else { "" }
        $cfgFlag = if (-not [string]::IsNullOrWhiteSpace($script:BakaiConfigPath)) { "-ConfigPath `"$($script:BakaiConfigPath)`" " } else { "" }
        $psArgs = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$waiterScript`" -TaskName `"$TaskName`" -ScriptPath `"$ScriptPath`" -ScriptArgsBase64 `"$argsB64`" -IdleMinutes $waitIdleMins ${jobFlag}${cfgFlag}${staFlag}".Trim()

        $action = New-BakaiHiddenPsAction -PsArguments $psArgs -WorkingDirectory (Split-Path -Parent $ScriptPath)
        $trigger = New-ScheduledTaskTrigger -Once -At $runAt
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 48)
        $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
        $stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
        Add-Content -LiteralPath $resumeLog -Value "[$stamp] SCHEDULED $TaskName idleWait=${waitIdleMins}m cloudJob=$CloudJobId earliestCheck=$($runAt.ToString('yyyy-MM-dd HH:mm:ss')) target=$ScriptPath" -Encoding UTF8
        Write-Host "[RESUME] Scheduled idle-watcher '$TaskName' (resumes after ${waitIdleMins}m without PC input, first check $($runAt.ToString('HH:mm:ss')))"
        return $true
    } catch {
        Write-Warning "[RESUME] Failed scheduling task '$TaskName': $($_.Exception.Message)"
        return $false
    }
}

function Unregister-BakaiResumeTask {
    param([Parameter(Mandatory = $true)][string]$TaskName)
    try {
        $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($existing) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue }
    } catch {}
}

function Enter-BakaiBatchApprovalScope {
    if (-not [string]::IsNullOrWhiteSpace($env:BAKAI_BATCH_APPROVED_FILE)) { return $null }
    $flag = Join-Path $env:TEMP ("bakai_batch_ok_" + $PID + "_" + (Get-Date -Format 'HHmmssfff') + ".flag")
    $env:BAKAI_BATCH_APPROVED_FILE = $flag
    return $flag
}

function Exit-BakaiBatchApprovalScope {
    param([string]$OwnedFlagPath = "")
    if ([string]::IsNullOrWhiteSpace($OwnedFlagPath)) { return }
    try { Remove-Item -LiteralPath $OwnedFlagPath -Force -ErrorAction SilentlyContinue } catch {}
    if ($env:BAKAI_BATCH_APPROVED_FILE -eq $OwnedFlagPath) { $env:BAKAI_BATCH_APPROVED_FILE = $null }
}
