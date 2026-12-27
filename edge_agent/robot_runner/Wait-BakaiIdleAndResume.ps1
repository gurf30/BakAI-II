param(
    [Parameter(Mandatory = $true)][string]$TaskName,
    [Parameter(Mandatory = $true)][string]$ScriptPath,
    [string]$ScriptArgsBase64 = "",
    [int]$IdleMinutes = 5,
    [string]$CloudJobId = "",
    [string]$ConfigPath = "",
    [switch]$UseSTA,
    [int]$PollSeconds = 15
)

$ErrorActionPreference = "Continue"
$here = $PSScriptRoot
$logDir = "C:\BakAI2_Data\logs"
if ($env:BAKAI_DATA_ROOT) { $logDir = Join-Path $env:BAKAI_DATA_ROOT "logs" }
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$ResumeLog = Join-Path $logDir "robot_resume.log"

function Write-ResumeLog([string]$Msg) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] [$TaskName] $Msg"
    Write-Host $line
    try { Add-Content -LiteralPath $ResumeLog -Value $line -Encoding UTF8 } catch {}
}

$safeTask = ($TaskName -replace '[^A-Za-z0-9_\-]', '_')
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Global\BakAI2_IdleResume_$safeTask", [ref]$createdNew)
if (-not $createdNew) {
    Write-ResumeLog "Watcher already active; exiting duplicate instance."
    exit 0
}

try {
    if (-not ('BkIdleApi' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class BkIdleApi {
    [StructLayout(LayoutKind.Sequential)]
    public struct LASTINPUTINFO {
        public uint cbSize;
        public uint dwTime;
    }
    [DllImport("user32.dll")]
    public static extern uint GetLastInputInfo(ref LASTINPUTINFO plii);
    public static long LastInputMs() {
        LASTINPUTINFO lii = new LASTINPUTINFO();
        lii.cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO));
        if (GetLastInputInfo(ref lii) == 0) return -1L;
        return (long)lii.dwTime;
    }
}
"@
    }

    function Get-BakaiIdleSecondsSafe {
        try {
            $lastMs = [BkIdleApi]::LastInputMs()
            if ($lastMs -lt 0 -or $lastMs -gt 4294967295L) { return -1 }
            $uTick = ([long][Environment]::TickCount) -band 4294967295L
            $d = $uTick - $lastMs
            if ($d -lt 0) { $d += 4294967296L }
            if ($d -lt 0 -or $d -gt 2147483647L) { return -1 }
            return [int][Math]::Floor($d / 1000)
        } catch {
            return -1
        }
    }

    $targetSec = [Math]::Max(60, $IdleMinutes * 60)
    $sleepSec = [Math]::Max(5, $PollSeconds)
    Write-ResumeLog "Waiting until computer is idle for ${IdleMinutes}m (${targetSec}s) before resuming $ScriptPath"

    $lastLogAt = Get-Date '2000-01-01'
    while ($true) {
        $idleSec = Get-BakaiIdleSecondsSafe
        if ($idleSec -ge $targetSec) {
            Write-ResumeLog "Idle threshold reached (${idleSec}s >= ${targetSec}s). Resuming now."
            break
        }
        $now = Get-Date
        if (($now - $lastLogAt).TotalMinutes -ge 5) {
            $idleStr = if ($idleSec -ge 0) { "${idleSec}s" } else { "unknown(-1)" }
            Write-ResumeLog "User active/recently active (idle=${idleStr} < ${targetSec}s); waiting..."
            $lastLogAt = $now
        }
        Start-Sleep -Seconds $sleepSec
    }

    if (-not (Test-Path -LiteralPath $ScriptPath)) {
        Write-ResumeLog "ERROR: Target script not found: $ScriptPath"
        exit 1
    }

    $argList = @()
    if (-not [string]::IsNullOrWhiteSpace($ScriptArgsBase64)) {
        try {
            $jsonText = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($ScriptArgsBase64))
            $parsed = $jsonText | ConvertFrom-Json
            if ($parsed -is [System.Array]) {
                foreach ($a in $parsed) { $argList += [string]$a }
            } elseif ($null -ne $parsed -and [string]$parsed -ne "") {
                $argList += [string]$parsed
            }
        } catch {
            Write-ResumeLog "WARN: Failed parsing ScriptArgsBase64: $($_.Exception.Message)"
        }
    }

    $psArgs = @("-NoProfile")
    if ($UseSTA) { $psArgs += "-STA" }
    $psArgs += @("-ExecutionPolicy", "Bypass", "-File", $ScriptPath)
    if ($argList.Count -gt 0) { $psArgs += $argList }

    if (-not [string]::IsNullOrWhiteSpace($CloudJobId)) {
        $env:BAKAI_CLOUD_JOB_ID = $CloudJobId.Trim()
    }
    Write-ResumeLog ("Launching: powershell.exe " + ($psArgs -join " "))
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $runOut = (& powershell.exe @psArgs 2>&1 | Out-String)
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    $env:BAKAI_CLOUD_JOB_ID = $null
    Write-ResumeLog "Resumed run finished with exit=$code"

    if (-not [string]::IsNullOrWhiteSpace($CloudJobId) -and $code -ne 9) {
        try {
            $pathsScript = Join-Path $here "Bakai2_Paths.ps1"
            if (Test-Path -LiteralPath $pathsScript) {
                . $pathsScript
                $null = Resolve-BakaiPaths -ConfigPath $ConfigPath
                $apiUrl = [string]$script:BakaiApiUrl
                $apiKey = [string]$script:BakaiApiKey
                if (-not [string]::IsNullOrWhiteSpace($apiUrl)) {
                    $cStatus = switch ($code) {
                        0 { "completed" }
                        2 { "completed_partial" }
                        default { "failed" }
                    }
                    $cleanOut = ("[RESUMED_COMPLETION task=$TaskName exit=$code at=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')]`n" + ($runOut -replace "`0", ""))
                    if ($cleanOut.Length -gt 65000) {
                        $cleanOut = "...[TRUNCATED HEADER]...`n" + $cleanOut.Substring($cleanOut.Length - 64000)
                    }
                    $bodyObj = @{ status = $cStatus; log_output = $cleanOut }
                    $bodyJson = $bodyObj | ConvertTo-Json -Depth 3 -Compress
                    $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($bodyJson)
                    $hdrs = @{}
                    if (-not [string]::IsNullOrWhiteSpace($apiKey)) { $hdrs["X-API-Key"] = $apiKey }
                    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                    foreach ($waitSec in @(0, 2, 5)) {
                        if ($waitSec -gt 0) { Start-Sleep -Seconds $waitSec }
                        try {
                            Invoke-RestMethod -Uri "$apiUrl/api/robot/jobs/$($CloudJobId.Trim())/result" -Headers $hdrs -Method Post -Body $bodyBytes -ContentType "application/json; charset=utf-8" -TimeoutSec 30 | Out-Null
                            Write-ResumeLog "Reported resumed completion for cloud job $CloudJobId (status=$cStatus)"
                            break
                        } catch {
                            Write-ResumeLog "WARN reporting cloud job ${CloudJobId}: $($_.Exception.Message)"
                        }
                    }
                }
            }
        } catch {
            Write-ResumeLog "WARN cloud report sync failed: $($_.Exception.Message)"
        }
    }

    if ($code -eq 0) {
        try {
            $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
            if ($existing) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue }
        } catch {}
    }
    exit $code
} finally {
    try { $mutex.ReleaseMutex() } catch {}
    try { $mutex.Dispose() } catch {}
}
