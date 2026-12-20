# Bakai2_InsemEntry.ps1
# Writes claimed insemination rows into NOA. Paths, farm id and API key come from
# Bakai2_Paths.ps1. Hebrew text is built from character codes only.
param(
  [switch]$DryRun,
  [switch]$DumpForm,
  [switch]$TestOne,
  [string]$WorkDate = "",
  [string]$OutboxIds = "",
  [string]$ConfigPath = "",
  [int]$ShiftTabs = 5
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath
. (Join-Path $here "Bakai_FarmGuard.ps1")
$null = Assert-BakaiFarm -TargetFarm $script:BakaiFarmId -Quiet

function Join-BkChars([int[]]$codes) { return (-join ($codes | ForEach-Object { [char]$_ })) }

$T_LO = Join-BkChars @(0x05DC,0x05D0)
$T_KAYAM = Join-BkChars @(0x05E7,0x05D9,0x05D9,0x05DD)
$T_LEHACHNIS = Join-BkChars @(0x05DC,0x05D4,0x05DB,0x05E0,0x05D9,0x05E1)
$T_SUBJECT = Join-BkChars @(0x05D4,0x05D6,0x05E0,0x05EA,0x0020,0x05D4,0x05D6,0x05E8,0x05E2,0x05D5,0x05EA)

function Write-BkLog([string]$Message) {
  if (Get-Command Log -ErrorAction SilentlyContinue) { Log $Message } else { Write-Host $Message }
}

if (-not ('BkInsemUi' -as [type])) {
  Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class BkInsemUi {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static int ChildCount(IntPtr root){
    int n = 0;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){ if(IsWindowVisible(h)) n++; return true; }, IntPtr.Zero);
    return n;
  }
  public static string TextOf(IntPtr h){ var sb = new StringBuilder(256); GetWindowText(h, sb, 256); return sb.ToString(); }
  public static List<string> ChildTexts(IntPtr root){
    var o = new List<string>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(!IsWindowVisible(h)) return true;
      var t = TextOf(h);
      if(t.Length > 0) o.Add(t);
      return true;
    }, IntPtr.Zero);
    return o;
  }
  public static IntPtr FindButton(IntPtr root, string needle){
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      var cn = new StringBuilder(64); GetClassName(h, cn, 64);
      if(cn.ToString() != "Button") return true;
      var t = TextOf(h);
      if(t.IndexOf(needle) >= 0){ found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static void Click(IntPtr h){ SendMessage(h, 0x00F5, IntPtr.Zero, IntPtr.Zero); }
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

function Send-InsemReport($row, [string]$outcome, [string]$message) {
  if (-not $row -or -not $row.claim_token) { return }
  try {
    $null = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/insem/report") @{
      outbox_id = $row.outbox_id
      claim_token = $row.claim_token
      outcome = $outcome
      message = $message
    }
  } catch {
    Log ("report failed for " + $row.outbox_id + ": " + $_.Exception.Message)
  }
}

function Open-HerdWindow($procObj) {
  for ($try = 1; $try -le 2; $try++) {
    if (-not (Assert-NoaForeground "herd window")) { return $false }
    Release-StuckKeys
    Front-Win (Get-NoaMainHandle $procObj)
    Phys-Key 0x1B
    Ctrl-Phys-Key 0x52
    $opened = Wait-Until -TimeoutMs 12000 -Why "herd window" -Condition { (Get-NoaInnerList $procObj).Count -ge 1 }
    if ($opened) { return $true }
    Log ("herd window retry " + $try)
  }
  return $false
}

function Get-FocusDigits {
  $h = [NOACore]::FocusedHandle()
  if (-not (Test-Handle $h)) { return "" }
  $t = ""
  try { $t = [NOACore]::Text($h) } catch {}
  return ($t -replace '[^0-9]', '')
}

function Clear-FocusedField([int]$n = 12) {
  for ($i = 0; $i -lt $n; $i++) { Phys-Key 0x08 }
}

function Get-NoaDialogNow($procObj) {
  $dlgs = @(Get-NoaTopWindows $procObj)
  if ($dlgs.Count -gt 0) { return $dlgs[0] }
  return [IntPtr]::Zero
}

function Get-DialogSignature($h) {
  $title = Get-NoaTitle $h
  $bits = @($title)
  try { $bits += [BkInsemUi]::ChildTexts($h) } catch {}
  return ($bits -join " | ")
}

function Test-DialogHas([string]$sig, [string]$needle) {
  return ($sig -and $needle -and $sig.Contains($needle))
}

# Returns: closed | duplicate | unknown
function Resolve-InsemDialog($procObj, [string]$tag) {
  $h = Get-NoaDialogNow $procObj
  if ($h -eq [IntPtr]::Zero) { return "none" }
  $sig = Get-DialogSignature $h
  Log ("dialog " + $tag + ": " + $sig)
  try { Save-Diag ("dialog_" + $tag) } catch {}
  if ($sig -match 'BKR1648' -or $sig -match 'BKR1669' -or (Test-DialogHas $sig $T_KAYAM)) {
    $btn = [BkInsemUi]::FindButton($h, $T_LO)
    if ($btn -eq [IntPtr]::Zero) {
      Log "already-entered dialog has no No button - not pressing Enter"
      return "unknown"
    }
    Mark-OwnInput 1500
    [BkInsemUi]::Click($btn)
    $gone = Wait-Until -TimeoutMs 5000 -Why "cancel dialog closed" -Condition { (Get-NoaDialogNow $procObj) -eq [IntPtr]::Zero }
    if ($gone) { return "duplicate" }
    return "unknown"
  }
  if ($sig -match 'BKR0308' -or $sig -match 'GBL0508' -or (Test-DialogHas $sig $T_LEHACHNIS)) {
    Front-Win $h
    Phys-Key 0x0D
    $null = Wait-Until -TimeoutMs 5000 -Why "advisory dialog closed" -Condition { (Get-NoaDialogNow $procObj) -eq [IntPtr]::Zero }
    return "closed"
  }
  return "unknown"
}

$claimBody = @{ limit = 30; dry_run = [bool]$DryRun }
if ($WorkDate) { $claimBody.work_date = $WorkDate }
if ($OutboxIds) { $claimBody.outbox_ids = @($OutboxIds.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
if ($TestOne -or $DumpForm) { $claimBody.limit = 1 }

$claim = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/insem/claim") $claimBody
$rows = @($claim.rows)
Write-BkLog ("claim farm=" + $script:BakaiFarmId + " rows=" + $rows.Count + " review=" + @($claim.needs_review).Count)
if ($DryRun) {
  $rows | ForEach-Object { Write-Host ("DRY " + $_.cow_number + " bull=" + $_.bull_id + " insem=" + $_.inseminator_noa_code + " reason=" + $_.submission_reason_code + " time=" + $_.insem_time) }
  @($claim.needs_review) | ForEach-Object { Write-Host ("REVIEW " + $_.outbox_id + " " + $_.reason) }
  exit 0
}
if ($rows.Count -eq 0) { Write-BkLog "no claimed rows"; exit 0 }

. (Join-Path $here "NOA_RobotCore.ps1")

if (-not (Enter-BakaiRobotLock $script:BakaiFarmId)) {
  foreach ($row in $rows) { Send-InsemReport $row "prepared_no_save" "another robot holds the NOA lock" }
  exit 10
}

$exitCode = 0
$current = $null
$saveSent = $false
try {
  $p = Start-NoaSession $T_SUBJECT $script:BakaiFarmId @("identity", "herd", "entry")
  if (-not (Assert-NoaHebrewLayout $p)) { throw "Hebrew keyboard layout 0x040D is not active" }
  $null = Close-NoaWindows $p
  if (-not (Assert-NoaZeroWindows $p)) {
    Log "NOA still has an inner window. Stopping without overwriting it."
    $exitCode = 14
    throw "inner window left open"
  }

  if (-not (Open-HerdWindow $p)) { throw "herd window did not open" }
  $baseKids = [BkInsemUi]::ChildCount((Get-NoaMainHandle $p))

  $index = 0
  foreach ($row in $rows) {
    $index++
    $current = $row
    $saveSent = $false
    $cow = [string]$row.cow_number
    Set-Stage $index $rows.Count ($cow + " " + $row.bull_id)
    Log ("cow " + $cow + " bull " + $row.bull_id)

    $null = Close-NoaWindows $p
    if (-not (Assert-NoaZeroWindows $p)) { throw "inner window left open before cow $cow" }
    if (-not (Open-HerdWindow $p)) {
      Send-InsemReport $row "failed" "herd window did not open"
      $current = $null
      $exitCode = 5
      break
    }
    $baseKids = [BkInsemUi]::ChildCount((Get-NoaMainHandle $p))

    if (-not (Assert-NoaForeground "cow $cow")) { throw "NOA lost foreground" }
    Send $cow 500
    Phys-Key 0x1B
    $null = Assert-NoaHebrewLayout $p
    Alt-Phys-Key 0x50
    Phys-Key 0x5A
    Phys-Key 0x0D

    $dlg = Resolve-InsemDialog $p ("open_" + $cow)
    if ($dlg -eq "duplicate") {
      Send-InsemReport $row "duplicate_skipped" "BKR1648 answered No"
      $current = $null
      continue
    }
    if ($dlg -eq "unknown") {
      $null = Wait-HandsOff
      Send-InsemReport $row "prepared_no_save" "unknown dialog before the form opened"
      $exitCode = 39
      break
    }

    $formOpen = Wait-Until -TimeoutMs 8000 -Why "entry form" -Condition {
      ([BkInsemUi]::ChildCount((Get-NoaMainHandle $p))) -ge ($baseKids + 3)
    }
    if (-not $formOpen) {
      Send-InsemReport $row "failed" "entry form did not open"
      $exitCode = 5
      break
    }

    if ($DumpForm) {
      Dump-FormControls (Get-NoaMainHandle $p) ("insem_" + $cow)
      Save-Diag ("dump_" + $cow)
      $null = Close-NoaWindows $p
      Send-InsemReport $row "prepared_no_save" "DumpForm"
      $current = $null
      break
    }

    1..$ShiftTabs | ForEach-Object { Send "+{TAB}" 180 }
    Send ([string]$row.insem_date) 350
    Send "{TAB}" 250
    Send ([string]$row.insem_time) 350
    Send "{TAB}" 250
    Send ([string]$row.inseminator_noa_code) 400
    $gotCode = Get-FocusDigits
    if ($gotCode -ne [string]$row.inseminator_noa_code) {
      Log ("inseminator read-back " + $gotCode + " wanted " + $row.inseminator_noa_code)
      $null = Close-NoaWindows $p
      Send-InsemReport $row "failed" "inseminator read-back mismatch"
      $exitCode = 15
      break
    }
    Send "{TAB}" 250
    Send ([string]$row.submission_reason_code) 350
    Send "{TAB}" 250
    Send "{TAB}" 300

    $bull = [string]$row.bull_id
    $okBull = $false
    $gotBull = ""
    for ($try = 1; $try -le 3; $try++) {
      Clear-FocusedField 10
      if ($try -lt 3) { Send $bull 500 }
      else { foreach ($ch in $bull.ToCharArray()) { Send ([string]$ch) 180 } }
      $null = Wait-Until -TimeoutMs 1500 -Why "bull digits" -Condition { (Get-FocusDigits) -eq $bull }
      $gotBull = Get-FocusDigits
      Log ("bull try " + $try + " digits=" + $gotBull)
      if ($gotBull -eq $bull) { $okBull = $true; break }
    }
    if (-not $okBull) {
      $null = Close-NoaWindows $p
      Send-InsemReport $row "failed" ("bull read-back " + $gotBull)
      $exitCode = 15
      break
    }

    if ($row.insem_code) {
      Send "{TAB}" 250
      Send ([string]$row.insem_code) 300
    }

    if ($TestOne) {
      Save-Diag ("testone_" + $cow)
      Log "TestOne: fields filled, Ctrl+S was not sent"
      $null = Close-NoaWindows $p
      Send-InsemReport $row "prepared_no_save" "TestOne stopped before save"
      $current = $null
      break
    }

    Ctrl-Phys-Key 0x53
    $saveSent = $true
    $closed = Wait-Until -TimeoutMs 8000 -Why "form closed after save" -Condition {
      ((Get-NoaDialogNow $p) -eq [IntPtr]::Zero) -and (([BkInsemUi]::ChildCount((Get-NoaMainHandle $p))) -le ($baseKids + 2))
    }
    if (-not $closed) {
      $after = Resolve-InsemDialog $p ("save_" + $cow)
      if ($after -eq "duplicate") {
        $null = Close-NoaWindows $p
        Send-InsemReport $row "duplicate_skipped" "already entered, new entry cancelled with No"
        $current = $null
        continue
      }
      if ($after -eq "closed") {
        $closed = Wait-Until -TimeoutMs 6000 -Why "form closed after advisory" -Condition {
          ([BkInsemUi]::ChildCount((Get-NoaMainHandle $p))) -le ($baseKids + 2)
        }
      }
      if (-not $closed) {
        Save-Diag ("save_uncertain_" + $cow)
        Send-InsemReport $row "save_attempted" "Ctrl+S sent and the form did not close cleanly"
        $current = $null
        $exitCode = 40
        break
      }
    }
    Send-InsemReport $row "saved_form_closed" "form closed"
    $current = $null
  }
} catch {
  Log ("STOPPED: " + $_.Exception.Message)
  if ($exitCode -eq 0) { $exitCode = 1 }
  if ($current) {
    if ($saveSent) { Send-InsemReport $current "save_attempted" $_.Exception.Message }
    else { Send-InsemReport $current "prepared_no_save" $_.Exception.Message }
  }
} finally {
  try { Release-StuckKeys } catch {}
  try { Hide-Banner } catch {}
  Exit-BakaiRobotLock
}
exit $exitCode
