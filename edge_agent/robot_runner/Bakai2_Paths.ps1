function Resolve-BakaiPaths {
    param(
        [string]$ConfigPath = "",
        [string]$ExportDir = ""
    )

    $candidates = @()
    if ($ConfigPath) { $candidates += $ConfigPath }
    if ($env:BAKAI_CONFIG) { $candidates += $env:BAKAI_CONFIG }
    $candidates += "C:\BakAI2_Data\config\farm_identity.json"

    $found = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    $cfg = $null
    if ($found) {
        $cfg = Get-Content -LiteralPath $found -Raw -Encoding UTF8 | ConvertFrom-Json
    }

    $noaExport = $ExportDir
    if ([string]::IsNullOrWhiteSpace($noaExport) -and $cfg) { $noaExport = [string]$cfg.noa_export_dir }
    if ([string]::IsNullOrWhiteSpace($noaExport)) { $noaExport = "C:\BakAI2_Data\exports\noa" }

    $noaExe = ""
    $guard = ""
    $share = ""
    $afimilk = ""
    $icba = ""
    if ($cfg) {
        $noaExe = [string]$cfg.noa_exe
        $guard = [string]$cfg.farm_guard
        $share = [string]$cfg.noa_share_dir
        $afimilk = [string]$cfg.afimilk_export_dir
        $icba = [string]$cfg.icba_source_path
    }
    if ([string]::IsNullOrWhiteSpace($noaExe)) { $noaExe = "C:\Program Files\NOA\hlv\application\noa.exe" }
    if ([string]::IsNullOrWhiteSpace($guard)) { $guard = "C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1" }
    if ([string]::IsNullOrWhiteSpace($share)) { $share = "C:\AIShare\NOAShare" }
    if ([string]::IsNullOrWhiteSpace($afimilk)) { $afimilk = "C:\BakAI2_Data\exports\afimilk" }

    $script:BakaiConfigPath = $found
    $script:BakaiNoaExe = $noaExe
    $script:BakaiFarmGuard = $guard
    $script:BakaiNoaShare = $share
    $script:BakaiAfimilkExport = $afimilk
    $script:BakaiIcbaSource = $icba
    return $noaExport
}
