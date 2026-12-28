# Bakai2_TreatmentEntry.ps1
# Claims treatment rows from /robot/treatments/claim, validates NOA catalogs,
# supports -DryRun, -DumpForm (control tree discovery without saving), and -TestOne.
# Safety gate: live Ctrl+S remains blocked until NOA form controls are calibrated via -DumpForm.
param(
  [switch]$DryRun,
  [switch]$DumpForm,
  [switch]$TestOne,
  [string]$TreatmentDate = "",
  [string]$OutboxIds = "",
  [string]$ConfigPath = "",
  [int]$OpenCmdId = 10034
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath
. (Join-Path $here "Bakai_FarmGuard.ps1")
$null = Assert-BakaiFarm -TargetFarm $script:BakaiFarmId -Quiet

function Join-BkChars([int[]]$codes) { return (-join ($codes | ForEach-Object { [char]$_ })) }

# "הזנת טיפולים"
$T_SUBJECT = Join-BkChars @(0x05D4,0x05D6,0x05E0,0x05EA,0x0020,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x05D9,0x05DD)
$script:TreatFormCalibrated = $false

function Write-BkLog([string]$Message) {
  if (Get-Command Log -ErrorAction SilentlyContinue) { Log $Message } else { Write-Host $Message }
}

if (-not ('BkTreatUi' -as [type])) {
  Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class BkTreatUi {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern IntPtr PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static int ChildCount(IntPtr root){
    int n = 0;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){ if(IsWindowVisible(h)) n++; return true; }, IntPtr.Zero);
    return n;
  }
}
"@
}

function Invoke-BakaiApi([string]$Path, $Body) {
  $headers = @{ "Content-Type" = "application/json; charset=utf-8" }
  if ($script:BakaiApiKey) { $headers["X-API-Key"] = $script:BakaiApiKey }
  $json = $Body | ConvertTo-Json -Depth 6 -Compress
  $bytes = [Text.Encoding]::UTF8.GetBytes($json)
  $uri = $script:BakaiApiUrl + $Path
  return Invoke-RestMethod -Uri $uri -Method Post -Headers $headers -Body $bytes -TimeoutSec 40
}

function Send-TreatReport($row, [string]$outcome, [string]$message) {
  if (-not $row -or -not $row.claim_token) { return }
  try {
    $null = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/treatments/report") @{
      outbox_id = $row.outbox_id
      claim_token = $row.claim_token
      outcome = $outcome
      message = $message
    }
  } catch {
    Write-BkLog ("report failed for " + $row.outbox_id + ": " + $_.Exception.Message)
  }
}

$claimBody = @{ limit = 30; dry_run = [bool]$DryRun }
if ($TreatmentDate) { $claimBody.treatment_date = $TreatmentDate }
if ($OutboxIds) { $claimBody.outbox_ids = @($OutboxIds.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
if ($TestOne -or $DumpForm) { $claimBody.limit = 1 }

$claim = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/treatments/claim") $claimBody
$rows = @($claim.rows)
Write-BkLog ("claim farm=" + $script:BakaiFarmId + " rows=" + $rows.Count + " review=" + @($claim.needs_review).Count)
if ($DryRun) {
  $rows | ForEach-Object {
    Write-Host ("DRY cow=" + $_.cow_number + " date=" + $_.noa_date + " diag=" + $_.noa_diag_code + " treat=" + $_.noa_treat_code + " drug=" + $_.noa_drug_code + " remark=" + $_.remark)
  }
  @($claim.needs_review) | ForEach-Object { Write-Host ("REVIEW " + $_.outbox_id + " " + $_.reason) }
  exit 0
}
if ($rows.Count -eq 0) { Write-BkLog "no claimed treatment rows"; exit 0 }

. (Join-Path $here "NOA_RobotCore.ps1")

if (-not (Enter-BakaiRobotLock $script:BakaiFarmId)) {
  foreach ($row in $rows) { Send-TreatReport $row "prepared_no_save" "another robot holds the NOA lock" }
  exit 10
}

$exitCode = 0
$current = $null
try {
  $p = Start-NoaSession $T_SUBJECT $script:BakaiFarmId @("identity", "herd", "entry")
  if (-not (Assert-NoaHebrewLayout $p)) { throw "Hebrew keyboard layout 0x040D is not active" }
  $null = Close-NoaWindows $p
  if (-not (Assert-NoaZeroWindows $p)) {
    Log "NOA still has an inner window. Stopping without overwriting it."
    $exitCode = 14
    throw "inner window left open"
  }

  $mainH = Get-NoaMainHandle $p
  $baseKids = [BkTreatUi]::ChildCount($mainH)

  if ($DumpForm -or (-not $script:TreatFormCalibrated)) {
    $current = $rows[0]
    Front-Win $mainH
    Mark-OwnInput 2000
    [void][BkTreatUi]::PostMessage($mainH, 0x0111, [IntPtr]$OpenCmdId, [IntPtr]::Zero)
    $formOpen = Wait-Until -TimeoutMs 8000 -Why ("NOA treatment form cmd=" + $OpenCmdId) -Condition {
      ([BkTreatUi]::ChildCount($mainH)) -ge ($baseKids + 2)
    }
    if ($formOpen) {
      Dump-FormControls $mainH ("treat_cmd_" + $OpenCmdId)
      try { Save-Diag ("treat_dump_" + $OpenCmdId) } catch {}
    } else {
      Log ("NOA cmd=" + $OpenCmdId + " did not open inner children; trying Ctrl+R herd list")
      Phys-Key 0x1B
      Ctrl-Phys-Key 0x52
      $null = Wait-Until -TimeoutMs 8000 -Why "herd list" -Condition { (Get-NoaInnerList $p).Count -ge 1 }
      Send ([string]$current.cow_number) 500
      Dump-FormControls $mainH ("treat_herd_" + $current.cow_number)
      try { Save-Diag ("treat_herd_dump_" + $current.cow_number) } catch {}
    }
    $null = Close-NoaWindows $p
    $msg = if ($DumpForm) { "DumpForm completed safely without save" } else { "Treatment form awaits UI calibration from DumpForm before live Ctrl+S" }
    foreach ($r in $rows) { Send-TreatReport $r "prepared_no_save" $msg }
    $current = $null
    if (-not $DumpForm -and -not $TestOne) { $exitCode = 16 }
  }
} catch {
  Log ("STOPPED: " + $_.Exception.Message)
  if ($exitCode -eq 0) { $exitCode = 1 }
  if ($current) { Send-TreatReport $current "prepared_no_save" $_.Exception.Message }
} finally {
  try { Release-StuckKeys } catch {}
  try { Hide-Banner } catch {}
  Exit-BakaiRobotLock
}
exit $exitCode
