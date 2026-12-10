# edge_agent\Edge_JobRunner.ps1
# סוכן משיכת משימות ועדכון סקריפטים מרחוק עבור רפת 0320013

$RepoDir = "C:\Users\SagiGurfinkel\BakAI-II"
$EnvFile = Join-Path -Path $RepoDir -ChildPath ".env.local"
$RunnerDir = Join-Path -Path $RepoDir -ChildPath "edge_agent\robot_runner"
$FarmId = "0320013"

# טעינת כתובת השרת ומפתח האבטחה מתוך .env.local
$envVars = @{}
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match '^\s*([^#][^=]+?)\s*=\s*(.+?)\s*$') {
            $envVars[$matches[1]] = $matches[2].Trim('"').Trim("'")
        }
    }
}

$ApiBaseUrl = $envVars["CORE_API_URL"]
if (-not $ApiBaseUrl) { $ApiBaseUrl = $envVars["NEXT_PUBLIC_API_URL"] }
if (-not $ApiBaseUrl) { $ApiBaseUrl = $envVars["BAKAI_API_URL"] }
if (-not $ApiBaseUrl) { $ApiBaseUrl = "http://localhost:8000" }
$ApiBaseUrl = $ApiBaseUrl.TrimEnd('/')

$ApiKey = $envVars["API_KEY"]
if (-not $ApiKey) { $ApiKey = $envVars["AGENT_API_KEY"] }
if (-not $ApiKey) { $ApiKey = $envVars["BAKAI_API_KEY"] }

$Headers = @{}
if ($ApiKey) { $Headers["X-API-Key"] = $ApiKey }

Write-Output "=== BakAI-II Edge Job Runner פעיל ==="
Write-Output "שרת יעד: $ApiBaseUrl | רפת: $FarmId"
Write-Output "מאזין למשימות חדשות כל 10 שניות... (לחץ Ctrl+C לעצירה)"

while ($true) {
    try {
        $resp = Invoke-RestMethod -Uri "$ApiBaseUrl/api/robot/jobs/next?farm_id=$FarmId" -Headers $Headers -Method Get -ErrorAction Stop
        $job = $resp.job

        if ($null -ne $job -and $job.id) {
            $ts = Get-Date -Format "HH:mm:ss"
            Write-Output "[$ts] התקבלה משימה #$($job.id): מעדכן ומריץ את $($job.script_name)..."
            $targetPath = Join-Path -Path $RunnerDir -ChildPath $job.script_name

            # כתיבת הקובץ המעודכן לדיסק והרצתו
            [System.IO.File]::WriteAllText($targetPath, $job.script_content, [System.Text.UTF8Encoding]::new($true))
            $output = powershell -ExecutionPolicy Bypass -File $targetPath 2>&1 | Out-String
            $status = if ($LASTEXITCODE -eq 0) { "completed" } else { "failed" }

            # שליחת תוצאות הריצה והלוג חזרה לשרת
            $bodyObj = @{ status = $status; log_output = $output }
            $bodyJson = $bodyObj | ConvertTo-Json -Depth 3 -Compress
            $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($bodyJson)

            Invoke-RestMethod -Uri "$ApiBaseUrl/api/robot/jobs/$($job.id)/result" -Headers $Headers -Method Post -Body $bodyBytes -ContentType "application/json; charset=utf-8" | Out-Null
            Write-Output "[$ts] המשימה #$($job.id) הסתיימה בסטטוס '$status' והלוג דווח לשרת."
        }
    } catch {
        Write-Warning "המתנה לחיבור מול השרת ($ApiBaseUrl): $($_.Exception.Message)"
    }

    Start-Sleep -Seconds 10
}
