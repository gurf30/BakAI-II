param(
    [string]$RepoRoot = "",
    [string]$ConfigPath = "C:\BakAI2_Data\config\farm_identity.json",
    [string]$PythonExe = "",
    [switch]$SkipSync
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
$EnvPath = Join-Path $RepoRoot ".env.local"
$FetcherScript = Join-Path $RepoRoot "edge_agent\cattleeye_fetcher.py"
$EdgeScript = Join-Path $RepoRoot "edge_agent\bakai_edge_agent.py"
$TaskSetupScript = Join-Path $RepoRoot "edge_agent\setup_scheduled_tasks.ps1"

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) { throw "Python executable not found in PATH. Pass -PythonExe explicitly." }
    $PythonExe = $pyCmd.Source
}

function Format-EnvValue([string]$Val) {
    if ($Val -notmatch "'") {
        return "'$Val'"
    }
    $escaped = $Val.Replace('\', '\\').Replace('"', '\"')
    return "`"$escaped`""
}

function Get-EnvValue([string]$Path, [string]$Key) {
    if (-not (Test-Path -LiteralPath $Path)) { return "" }
    foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
        if ($line -match ("^" + [regex]::Escape($Key) + "=(.*)$")) {
            $raw = $Matches[1].Trim()
            if (($raw.StartsWith("'") -and $raw.EndsWith("'")) -or ($raw.StartsWith('"') -and $raw.EndsWith('"'))) {
                if ($raw.Length -ge 2) { return $raw.Substring(1, $raw.Length - 2) }
            }
            return $raw
        }
    }
    return ""
}

function Set-EnvKey([string]$Path, [string]$Key, [string]$Val) {
    $lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $Path) {
        foreach ($l in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
            $lines.Add($l)
        }
    }
    $newLine = "$Key=$(Format-EnvValue $Val)"
    $pattern = "^" + [regex]::Escape($Key) + "="
    $replaced = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) {
            $lines[$i] = $newLine
            $replaced = $true
        }
    }
    if (-not $replaced) {
        $lines.Add($newLine)
    }
    [System.IO.File]::WriteAllLines($Path, $lines, [System.Text.UTF8Encoding]::new($false))
}

function Remove-EnvKey([string]$Path, [string]$Key) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $pattern = "^" + [regex]::Escape($Key) + "="
    $kept = @(Get-Content -LiteralPath $Path -Encoding UTF8 | Where-Object { $_ -notmatch $pattern })
    [System.IO.File]::WriteAllLines($Path, $kept, [System.Text.UTF8Encoding]::new($false))
}

function Read-PlainSecret([string]$PromptText) {
    $sec = Read-Host -Prompt $PromptText -AsSecureString
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try {
        return [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    } finally {
        if ($bstr -ne [IntPtr]::Zero) {
            [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
    }
}

Write-Host "===============================================" -ForegroundColor Cyan
Write-Host "  BakAI-II - CattleEye Interactive Setup" -ForegroundColor Cyan
Write-Host "===============================================" -ForegroundColor Cyan
Write-Host "Env file   : $EnvPath"
Write-Host "ConfigPath : $ConfigPath"
Write-Host ""

$existingUser = Get-EnvValue $EnvPath "CATTLEEYE_USER"
$existingPass = Get-EnvValue $EnvPath "CATTLEEYE_PASSWORD"
$existingTotp = Get-EnvValue $EnvPath "CATTLEEYE_TOTP_SECRET"

if ($existingUser) {
    $inUser = Read-Host "CattleEye Username / Email [Enter to keep '$existingUser']"
    $ceUser = if ([string]::IsNullOrWhiteSpace($inUser)) { $existingUser } else { $inUser.Trim() }
} else {
    do {
        $ceUser = (Read-Host "CattleEye Username / Email").Trim()
    } while ([string]::IsNullOrWhiteSpace($ceUser))
}

if ($existingPass) {
    $inPass = Read-PlainSecret "CattleEye Password [Enter to keep existing password]"
    $cePass = if ([string]::IsNullOrEmpty($inPass)) { $existingPass } else { $inPass }
} else {
    do {
        $cePass = Read-PlainSecret "CattleEye Password"
    } while ([string]::IsNullOrEmpty($cePass))
}

Set-EnvKey $EnvPath "CATTLEEYE_USER" $ceUser
Set-EnvKey $EnvPath "CATTLEEYE_PASSWORD" $cePass
if ($existingTotp) {
    $inTotp = Read-PlainSecret "CattleEye TOTP Secret / otpauth URI (auto MFA) [Enter to keep existing, '-' to clear]"
    if ($inTotp -eq "-") {
        Remove-EnvKey $EnvPath "CATTLEEYE_TOTP_SECRET"
    } elseif (-not [string]::IsNullOrWhiteSpace($inTotp)) {
        Set-EnvKey $EnvPath "CATTLEEYE_TOTP_SECRET" $inTotp.Trim()
    }
} else {
    $inTotp = Read-PlainSecret "CattleEye TOTP Secret / otpauth URI (optional, for auto MFA) [Enter to skip]"
    if (-not [string]::IsNullOrWhiteSpace($inTotp)) {
        Set-EnvKey $EnvPath "CATTLEEYE_TOTP_SECRET" $inTotp.Trim()
    }
}
Remove-EnvKey $EnvPath "CATTLEEYE_REFRESH_TOKEN"
Write-Host "[SAVED] CattleEye credentials saved to .env.local" -ForegroundColor Green

Write-Host ""
Write-Host "Verifying login and discovering active CattleEye farms..." -ForegroundColor Yellow
$listOut = & $PythonExe $FetcherScript --list-farms --config $ConfigPath 2>&1
if ($LASTEXITCODE -ne 0) {
    $errText = ($listOut | Out-String)
    if ($errText -match "MFA OTP|mfa-otp-challenge|--otp") {
        Write-Host "CattleEye requires a one-time 6-digit MFA code (Authenticator app)." -ForegroundColor Yellow
        $otpCode = (Read-Host "Enter 6-digit CattleEye OTP code").Trim()
        if ($otpCode) {
            $listOut = & $PythonExe $FetcherScript --list-farms --config $ConfigPath --otp $otpCode 2>&1
        }
    }
}
if ($LASTEXITCODE -ne 0) {
    $listOut | ForEach-Object { Write-Host $_ -ForegroundColor Red }
    throw "CattleEye authentication failed. Verify your username/password/OTP and run Setup-CattleEye.ps1 again."
}

$farms = @()
foreach ($line in $listOut) {
    Write-Host "  $line"
    if ($line -match "FARM id=(\S+)\s+name=(.+?)\s+orgId=") {
        $farms += [PSCustomObject]@{
            Id = $Matches[1].Trim()
            Name = $Matches[2].Trim()
        }
    }
}
if ($farms.Count -eq 0) {
    throw "No active CattleEye farms found on this account."
}

$selectedFarm = $null
if ($farms.Count -eq 1) {
    $selectedFarm = $farms[0]
    Write-Host "[AUTO] Single active farm detected: $($selectedFarm.Id) ($($selectedFarm.Name))" -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host "Multiple CattleEye farms found on this account:" -ForegroundColor Cyan
    for ($i = 0; $i -lt $farms.Count; $i++) {
        Write-Host ("  [{0}] {1} ({2})" -f ($i + 1), $farms[$i].Id, $farms[$i].Name)
    }
    $choiceIdx = -1
    while ($choiceIdx -lt 0 -or $choiceIdx -ge $farms.Count) {
        $rawPick = Read-Host "Select farm number [1-$($farms.Count)]"
        $num = 0
        if ([int]::TryParse($rawPick, [ref]$num) -and $num -ge 1 -and $num -le $farms.Count) {
            $choiceIdx = $num - 1
        }
    }
    $selectedFarm = $farms[$choiceIdx]
}

Set-EnvKey $EnvPath "CATTLEEYE_FARM" $selectedFarm.Id
if (Test-Path -LiteralPath $ConfigPath) {
    try {
        $ident = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $ident | Add-Member -NotePropertyName "cattleeye_farm_id" -NotePropertyValue $selectedFarm.Id -Force
        ($ident | ConvertTo-Json -Depth 4) | ForEach-Object { [System.IO.File]::WriteAllText($ConfigPath, $_ + "`n", [System.Text.UTF8Encoding]::new($false)) }
        Write-Host "[SAVED] cattleeye_farm_id='$($selectedFarm.Id)' updated in $ConfigPath" -ForegroundColor Green
    } catch {
        Write-Host "[WARN] Could not update $ConfigPath ($($_.Exception.Message))" -ForegroundColor Yellow
    }
}

$existingTask = Get-ScheduledTask -TaskName "BakAI2-CattleEyeSync" -ErrorAction SilentlyContinue
if (-not $existingTask -and (Test-Path -LiteralPath $TaskSetupScript)) {
    Write-Host ""
    Write-Host "Registering BakAI2-CattleEyeSync scheduled task..." -ForegroundColor Yellow
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $TaskSetupScript -RepoRoot $RepoRoot -ConfigPath $ConfigPath -PythonExe $PythonExe
}

if (-not $SkipSync) {
    Write-Host ""
    $restoreDays = 0
    $restoreMode = ""
    while (-not $restoreMode) {
        $rawHist = Read-Host "How much CattleEye history to restore now? ('max' for full history, number of days e.g. 90/365, or 'skip') [max]"
        $trimmed = $rawHist.Trim().ToLower()
        if ([string]::IsNullOrWhiteSpace($trimmed) -or $trimmed -in @("max", "all")) {
            $restoreMode = "max"
        } elseif ($trimmed -in @("0", "skip", "n", "no")) {
            $restoreMode = "skip"
        } else {
            $parsedDays = 0
            if ([int]::TryParse($trimmed, [ref]$parsedDays) -and $parsedDays -ge 1) {
                $restoreMode = "days"
                $restoreDays = $parsedDays
            } else {
                Write-Host "  Please enter 'max' (or press Enter), a positive number of days, or 'skip'." -ForegroundColor Yellow
            }
        }
    }

    if ($restoreMode -eq "max") {
        Write-Host "Downloading MAX available CattleEye history (from 2020-01-01 to today)..." -ForegroundColor Yellow
        & $PythonExe $FetcherScript --max-history --mark-synced --config $ConfigPath
        if ($LASTEXITCODE -ne 0) { throw "CattleEye download failed." }
    } elseif ($restoreMode -eq "days") {
        Write-Host "Downloading last $restoreDays days from CattleEye..." -ForegroundColor Yellow
        & $PythonExe $FetcherScript --days $restoreDays --mark-synced --config $ConfigPath
        if ($LASTEXITCODE -ne 0) { throw "CattleEye download failed." }
    }

    if ($restoreMode -ne "skip") {
        Write-Host "Uploading CSV(s) via BakAI-II Edge Agent..." -ForegroundColor Yellow
        & $PythonExe $EdgeScript
        if ($LASTEXITCODE -ne 0) { throw "Edge agent upload failed." }
        Write-Host "[DONE] CattleEye is connected, synced ($restoreMode), and scheduled (08:15 & 19:15 daily)!" -ForegroundColor Green
    } else {
        Write-Host "[SAVED] CattleEye credentials saved & scheduled (08:15 & 19:15 daily); initial download skipped." -ForegroundColor Yellow
    }
}
