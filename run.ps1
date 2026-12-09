param([string]$ScriptPath = "ingestion\ingest_noa.py")
$logFile = "C:\BakAI_Test\last_run.log"
python $ScriptPath *>&1 | Tee-Object -FilePath $logFile
Get-Content $logFile -Raw | Set-Clipboard
Write-Host "`n[DONE] Log copied to clipboard! Just press Ctrl+V in chat." -ForegroundColor Green
