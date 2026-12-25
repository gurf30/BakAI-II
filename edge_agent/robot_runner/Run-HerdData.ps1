$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Write-Output "=== Pulling updates from GitHub ($RepoRoot)... ==="
cmd /c "git -C `"$RepoRoot`" pull --ff-only origin main 2>&1" | Write-Output
powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "Bakai2_HerdData.ps1")