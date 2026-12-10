Set-Location "C:\Users\SagiGurfinkel\BakAI-II"
Write-Output "=== בודק ומושך עדכונים מ-GitHub... ==="
git pull origin main --quiet
powershell -ExecutionPolicy Bypass -File ".\edge_agent\robot_runner\Bakai2_HerdData.ps1"