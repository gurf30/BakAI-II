# Bakai2_HerdDataAll.ps1 - full herd export (in-herd + exited/pension).
# Thin wrapper around Bakai2_HerdData.ps1 -Scope All.
# Output: exports\noa\noa_herd_all_yyyyMMdd_HHmmss.xlsx
param(
    [string]$ExportDir = "",
    [string]$ConfigPath = ""
)
$scriptPath = Join-Path $PSScriptRoot "Bakai2_HerdData.ps1"
& $scriptPath -Scope All -ExportDir $ExportDir -ConfigPath $ConfigPath
exit $LASTEXITCODE