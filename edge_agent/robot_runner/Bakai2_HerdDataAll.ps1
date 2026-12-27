# Bakai2_HerdDataAll.ps1 - full herd export (in-herd + exited/pension).
# Thin wrapper around Bakai2_HerdData.ps1 -Scope All.
# Output: exports\noa\noa_herd_all_yyyyMMdd_HHmmss.xlsx
param(
    [string]$ExportDir = "",
    [string]$ConfigPath = ""
)
$runner = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $runner "Bakai2_Paths.ps1")
$scriptPath = Join-Path $runner "Bakai2_HerdData.ps1"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Scope All -ExportDir $ExportDir -ConfigPath $ConfigPath
$code = $LASTEXITCODE
if ($code -eq 9) {
    $resArgs = @()
    if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
    if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
    [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-HerdDataAll" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 10)
    exit 9
}
if ($code -eq 0) { Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-HerdDataAll" }
exit $code