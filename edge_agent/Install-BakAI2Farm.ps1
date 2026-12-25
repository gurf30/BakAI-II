param(
    [string]$RepoRoot = "",
    [string]$ConfigPath = "C:\BakAI2_Data\config\farm_identity.json",
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = Split-Path -Parent $PSScriptRoot
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
$EnvPath = Join-Path $RepoRoot ".env.local"
$TaskSetupScript = Join-Path $RepoRoot "edge_agent\setup_scheduled_tasks.ps1"
$CattleEyeSetupScript = Join-Path $RepoRoot "edge_agent\Setup-CattleEye.ps1"
$OnboardingScript = Join-Path $RepoRoot "edge_agent\robot_runner\Run-FarmOnboarding.ps1"

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) { throw "Python executable not found in PATH. Install Python 3.11+ or pass -PythonExe." }
    $PythonExe = $pyCmd.Source
}

function Format-EnvValue([string]$Val) {
    if ($Val -notmatch "'") { return "'$Val'" }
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
        foreach ($l in (Get-Content -LiteralPath $Path -Encoding UTF8)) { $lines.Add($l) }
    }
    $newLine = "$Key=$(Format-EnvValue $Val)"
    $pattern = "^" + [regex]::Escape($Key) + "="
    $replaced = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) { $lines[$i] = $newLine; $replaced = $true }
    }
    if (-not $replaced) { $lines.Add($newLine) }
    [System.IO.File]::WriteAllLines($Path, $lines, [System.Text.UTF8Encoding]::new($false))
}

function Prompt-WithDefault([string]$Label, [string]$DefaultVal) {
    if (-not [string]::IsNullOrWhiteSpace($DefaultVal)) {
        $raw = Read-Host "$Label [$DefaultVal]"
        if ([string]::IsNullOrWhiteSpace($raw)) { return $DefaultVal }
        return $raw.Trim()
    }
    do {
        $raw = (Read-Host $Label).Trim()
    } while ([string]::IsNullOrWhiteSpace($raw))
    return $raw
}

function Read-SecretValue([string]$Label, [string]$ExistingVal, [switch]$AllowEmpty) {
    $suffix = if ($ExistingVal) { " [Enter to keep existing]" } elseif ($AllowEmpty) { " [Enter to skip]" } else { "" }
    while ($true) {
        $sec = Read-Host -Prompt "$Label$suffix" -AsSecureString
        $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
        $plain = ""
        try { $plain = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr) }
        finally { if ($bstr -ne [IntPtr]::Zero) { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) } }
        if (-not [string]::IsNullOrWhiteSpace($plain)) { return $plain.Trim() }
        if (-not [string]::IsNullOrWhiteSpace($ExistingVal)) { return $ExistingVal }
        if ($AllowEmpty) { return "" }
    }
}

# Verify Python httpx dependency needed by bakai_edge_agent.py
& $PythonExe -c "import httpx" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[WARN] Python package 'httpx' is missing. Install via: $PythonExe -m pip install httpx" -ForegroundColor Yellow
}

Write-Host "====================================================" -ForegroundColor Cyan
Write-Host "  BakAI-II - New Farm Interactive Installer" -ForegroundColor Cyan
Write-Host "====================================================" -ForegroundColor Cyan

$existingIdent = $null
if (Test-Path -LiteralPath $ConfigPath) {
    try { $existingIdent = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
}

$defaultBackend = if ($existingIdent.backend_url) { $existingIdent.backend_url } else { "https://bakai-ii-cloud.onrender.com" }
$defaultNoaExe = if ($existingIdent.noa_exe) { $existingIdent.noa_exe } else { (Join-Path ${env:ProgramFiles} "NOA\hlv\application\noa.exe") }
$defaultSavefile = if ($existingIdent.afimilk_savefile_dir) { $existingIdent.afimilk_savefile_dir } else { "C:\AFIFARM\SAVEFILE" }
$defaultAfishare = if ($existingIdent.afimilk_onedrive_afishare_dir) { $existingIdent.afimilk_onedrive_afishare_dir } else { (Join-Path $env:USERPROFILE "OneDrive\AIShare\AFIShare") }

$farmId = Prompt-WithDefault "Farm ID (e.g. 0320013)" $(if ($existingIdent.farm_id) { $existingIdent.farm_id } else { "" })
$farmName = Prompt-WithDefault "Farm Name (English)" $(if ($existingIdent.farm_name) { $existingIdent.farm_name } else { "Dairy Farm $farmId" })
$dataRoot = Prompt-WithDefault "Data Root Directory" $(if ($existingIdent.noa_export_dir) { Split-Path -Parent (Split-Path -Parent $existingIdent.noa_export_dir) } else { "C:\BakAI2_Data" })
$backendUrl = Prompt-WithDefault "Backend URL (cloud or local)" $defaultBackend
$isCloudBackend = ($backendUrl -notmatch '^https?://(127\.0\.0\.1|localhost)(:\d+)?(/|$)')

$existingAgentKey = if ($existingIdent.agent_api_key) { [string]$existingIdent.agent_api_key } else { (Get-EnvValue $EnvPath "AGENT_API_KEY") }
$agentApiKey = Read-SecretValue "Farm Agent API Key (from /app/security/)" $existingAgentKey -AllowEmpty:(-not $isCloudBackend)

$noaExePath = Prompt-WithDefault "NOA Executable Path (noa.exe)" $defaultNoaExe
$icbaPath = Prompt-WithDefault "ICBA.DAT Source Path" $(if ($existingIdent.icba_source_path) { $existingIdent.icba_source_path } else { "C:\Afimilk\ICBA\ICBA.DAT" })
$afimilkSavefileDir = Prompt-WithDefault "AfiFarm SAVEFILE Directory" $defaultSavefile
$afimilkAfishareDir = Prompt-WithDefault "AfiFarm Live Alerts Directory (AFIShare)" $defaultAfishare

$runLocalBackend = $false
if (-not $isCloudBackend) {
    $runLocalBackend = $true
} else {
    $ansLocal = Read-Host "Run optional local FastAPI backend on this PC too? [y/N]"
    $runLocalBackend = ($ansLocal.Trim().ToLower() -in @("y", "yes"))
}

$existingDbUrl = Get-EnvValue $EnvPath "DATABASE_URL"
$existingGemKey = Get-EnvValue $EnvPath "GEMINI_API_KEY"
$dbUrl = Read-SecretValue "Neon DATABASE_URL (required only if running local backend)" $existingDbUrl -AllowEmpty:(-not $runLocalBackend)
$geminiKey = Read-SecretValue "Gemini API Key (required only if running local backend)" $existingGemKey -AllowEmpty:(-not $runLocalBackend)

if ($dbUrl) { Set-EnvKey $EnvPath "DATABASE_URL" $dbUrl }
if ($geminiKey) { Set-EnvKey $EnvPath "GEMINI_API_KEY" $geminiKey }
if ($agentApiKey) { Set-EnvKey $EnvPath "AGENT_API_KEY" $agentApiKey }
Set-EnvKey $EnvPath "CORE_API_URL" $backendUrl
Set-EnvKey $EnvPath "BAKAI_DATA_ROOT" $dataRoot

$authSecret = Get-EnvValue $EnvPath "BAKAI_AUTH_SECRET"
if ([string]::IsNullOrWhiteSpace($authSecret)) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $authSecret = ([System.BitConverter]::ToString($bytes)).Replace("-", "").ToLower()
    Set-EnvKey $EnvPath "BAKAI_AUTH_SECRET" $authSecret
}

foreach ($sub in @("config", "logs", "exports\noa", "exports\afimilk", "exports\icba", "exports\cattleeye", "queue\pending", "queue\verified", "queue\failed")) {
    New-Item -ItemType Directory -Path (Join-Path $dataRoot $sub) -Force | Out-Null
}

$identObj = [ordered]@{
    farm_id = $farmId
    farm_name = $farmName
    machine_name = $env:COMPUTERNAME
    noa_exe = $noaExePath
    icba_source_path = $icbaPath
    afimilk_savefile_dir = $afimilkSavefileDir
    afimilk_onedrive_afishare_dir = $afimilkAfishareDir
    noa_export_dir = (Join-Path $dataRoot "exports\noa")
    afimilk_export_dir = (Join-Path $dataRoot "exports\afimilk")
    icba_export_dir = (Join-Path $dataRoot "exports\icba")
    cattleeye_export_dir = (Join-Path $dataRoot "exports\cattleeye")
    backend_url = $backendUrl
    farm_guard = (Join-Path $RepoRoot "edge_agent\robot_runner\Bakai_FarmGuard.ps1")
}
if ($agentApiKey) { $identObj["agent_api_key"] = $agentApiKey }
if ($existingIdent.cattleeye_farm_id) { $identObj["cattleeye_farm_id"] = $existingIdent.cattleeye_farm_id }

$cfgDir = Split-Path -Parent $ConfigPath
if ($cfgDir) { New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null }
[System.IO.File]::WriteAllText($ConfigPath, ($identObj | ConvertTo-Json -Depth 4) + "`n", [System.Text.UTF8Encoding]::new($false))
Write-Host "[SAVED] Farm configuration written to $ConfigPath" -ForegroundColor Green

# Connectivity + API key verification against Backend
Write-Host "Testing connection to $backendUrl for farm $farmId..." -ForegroundColor Yellow
try {
    $testHeaders = @{}
    if ($agentApiKey) { $testHeaders["X-API-Key"] = $agentApiKey }
    $probe = Invoke-RestMethod -Uri "$($backendUrl.TrimEnd('/'))/api/farms/$farmId/onboarding-status" -Headers $testHeaders -Method Get -TimeoutSec 15
    Write-Host "[OK] Backend reachable & authenticated (herd_all_bootstrap_done=$($probe.herd_all_bootstrap_done))." -ForegroundColor Green
} catch {
    Write-Host "[WARN] Backend probe failed: $($_.Exception.Message). Verify farm registration, DB env var, and agent_api_key." -ForegroundColor Yellow
}

Write-Host ""
$hasCattleEye = Read-Host "Does this farm use CattleEye? [y/N]"
if ($hasCattleEye.Trim().ToLower() -in @("y", "yes")) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $CattleEyeSetupScript -RepoRoot $RepoRoot -ConfigPath $ConfigPath -PythonExe $PythonExe
}

Write-Host ""
Write-Host "Registering BakAI-II Windows Scheduled Tasks..." -ForegroundColor Yellow
$taskArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $TaskSetupScript, "-RepoRoot", $RepoRoot, "-ConfigPath", $ConfigPath, "-LogDir", (Join-Path $dataRoot "logs"), "-PythonExe", $PythonExe)
if (-not $runLocalBackend) { $taskArgs += "-SkipBackend" }
& powershell.exe @taskArgs

Write-Host ""
$runOnboard = Read-Host "Run initial NOA full-herd + reference tables onboarding now? [y/N]"
if ($runOnboard.Trim().ToLower() -in @("y", "yes")) {
    $runAfiHist = Read-Host "Also run AfiFarm full-herd milk/components/rumination history export right after? [y/N]"
    $obArgs = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $OnboardingScript, "-FarmId", $farmId, "-BackendUrl", $backendUrl, "-ConfigPath", $ConfigPath, "-PythonExe", $PythonExe, "-IncludeReferenceTables")
    if ($runAfiHist.Trim().ToLower() -in @("y", "yes")) { $obArgs += "-IncludeAfimilkHistory" }
    & powershell.exe @obArgs
} else {
    $runAfiOnly = Read-Host "Run AfiFarm full-herd milk/components/rumination history export (Run-AfimilkLactation.ps1 -AllHerd) now? [y/N]"
    if ($runAfiOnly.Trim().ToLower() -in @("y", "yes")) {
        $afiLauncher = Join-Path $RepoRoot "edge_agent\robot_runner\Run-AfimilkLactation.ps1"
        & powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $afiLauncher -AllHerd -SkipExisting -ConfigPath $ConfigPath
    }
}

Write-Host "[COMPLETE] BakAI-II farm setup finished for farm $farmId ($farmName)." -ForegroundColor Green
