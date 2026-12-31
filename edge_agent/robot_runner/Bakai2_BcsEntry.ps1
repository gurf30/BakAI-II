# Bakai2_BcsEntry.ps1
# Enters Body Condition Score (BCS) rows into NOA 10031:
#   10031 (הערכות מצב גופני) -> match/create session (date, mode מקצועי/עצמאי, evaluator)
#   -> 1016 (&בני בקר למצב גופני) -> בחירת פרות להערכת מצב גופני -> add cows + score (דרוג) -> Ctrl+S.
param(
  [switch]$DryRun,
  [switch]$DumpForm,
  [switch]$TestOne,
  [switch]$AutoSync,
  [string]$EvalDate = "",
  [string]$SourceKind = "",
  [string]$OutboxIds = "",
  [string]$ConfigPath = "",
  [int]$Limit = 150,
  [int]$WaitIdleSeconds = 0
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath
. (Join-Path $here "Bakai_FarmGuard.ps1")
$null = Assert-BakaiFarm -TargetFarm $script:BakaiFarmId -Quiet

function Join-BkChars([int[]]$codes) { return (-join ($codes | ForEach-Object { [char]$_ })) }

# "מצב גופני" / "בחר" / "אישור" / "לא" / "כן"
$T_SUBJECT = Join-BkChars @(0x05DE,0x05E6,0x05D1,0x0020,0x05D2,0x05D5,0x05E4,0x05E0,0x05D9)
$T_BAHAR   = Join-BkChars @(0x05D1,0x05D7,0x05E8)
$T_ISHUR   = Join-BkChars @(0x05D0,0x05D9,0x05E9,0x05D5,0x05E8)
$T_LO      = Join-BkChars @(0x05DC,0x05D0)
$T_KEN     = Join-BkChars @(0x05DB,0x05DF)
$T_ATZMAI  = Join-BkChars @(0x05E2,0x05E6,0x05DE,0x05D0,0x05D9)
$T_MIKTZOI = Join-BkChars @(0x05DE,0x05E7,0x05E6,0x05D5,0x05E2,0x05D9)
$T_W1_NEEDLE = Join-BkChars @(0x05DE,0x05E6,0x05D1,0x0020,0x05D2,0x05D5,0x05E4,0x05E0,0x05D9)
$T_W2_NEEDLE = Join-BkChars @(0x05DC,0x05D4,0x05E2,0x05E8,0x05DB,0x05EA,0x0020,0x05DE,0x05E6,0x05D1)

if (-not ('BkBcsUi' -as [type])) {
  Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class BkBcsUi {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern IntPtr PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetParent(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  public static RECT RectOf(IntPtr h){ RECT r; GetWindowRect(h, out r); return r; }
  public static string TextOf(IntPtr h){ var sb = new StringBuilder(512); GetWindowText(h, sb, 512); return sb.ToString(); }
  public static string ClsOf(IntPtr h){ var sb = new StringBuilder(128); GetClassName(h, sb, 128); return sb.ToString(); }
  public static IntPtr FindChildById(IntPtr root, int targetId){
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(GetDlgCtrlID(h) == targetId){ found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static IntPtr FindButton(IntPtr root, string needle){
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(ClsOf(h) != "Button") return true;
      if(TextOf(h).IndexOf(needle) >= 0){ found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static void Click(IntPtr h){ SendMessage(h, 0x00F5, IntPtr.Zero, IntPtr.Zero); }
  public static void PostClickClient(IntPtr h, int cx, int cy){
    IntPtr lp = (IntPtr)(((cy & 0xFFFF) << 16) | (cx & 0xFFFF));
    SendMessage(h, 0x0201, (IntPtr)1, lp);
    SendMessage(h, 0x0202, IntPtr.Zero, lp);
  }
}
"@
}

function Invoke-BakaiApi([string]$Path, $Body) {
  $wc = New-Object System.Net.WebClient
  $wc.Encoding = [System.Text.Encoding]::UTF8
  $wc.Headers.Add("Content-Type", "application/json; charset=utf-8")
  if ($script:BakaiApiKey) { $wc.Headers.Add("X-API-Key", [string]$script:BakaiApiKey) }
  $json = $Body | ConvertTo-Json -Depth 6 -Compress
  $uri = $script:BakaiApiUrl + $Path
  $raw = $wc.UploadString($uri, "POST", $json)
  if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
  return ($raw | ConvertFrom-Json)
}

function Send-BcsReport($row, [string]$outcome, [string]$message) {
  if (-not $row -or -not $row.claim_token) { return }
  try {
    $null = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/bcs/report") @{
      outbox_id = $row.outbox_id
      claim_token = $row.claim_token
      outcome = $outcome
      message = $message
    }
  } catch {
    Log ("bcs report failed for " + $row.outbox_id + ": " + $_.Exception.Message)
  }
}

function Get-FocusInfo {
  $h = [NOACore]::FocusedHandle()
  if (-not (Test-Handle $h)) { return $null }
  $id = 0; $cls = ""; $txt = ""; $pId = 0
  try { $id = [BkBcsUi]::GetDlgCtrlID($h) } catch {}
  try { $cls = [BkBcsUi]::ClsOf($h) } catch {}
  try { $txt = [NOACore]::Text($h) } catch {}
  try { $pId = [BkBcsUi]::GetDlgCtrlID([BkBcsUi]::GetParent($h)) } catch {}
  return [pscustomobject]@{ Handle = $h; Id = $id; ParentId = $pId; Class = $cls; Text = $txt; Digits = ($txt -replace '[^0-9]', '') }
}

function Write-BkLog([string]$Message) {
  if (Get-Command Log -ErrorAction SilentlyContinue) { Log $Message } else { Write-Host $Message }
}

function Step-ToCtrlId([int]$TargetId, [int]$MaxTabs = 8) {
  for ($i = 0; $i -lt $MaxTabs; $i++) {
    $info = Get-FocusInfo
    if ($info -and $info.Id -eq $TargetId) { return $info }
    Send "{TAB}" 180
  }
  return $null
}

function Get-TopDlg($procObj) {
  $dlgs = @(Get-NoaTopWindows $procObj)
  if ($dlgs.Count -gt 0) { return $dlgs[0] }
  return [IntPtr]::Zero
}

if ($AutoSync) {
  $skSync = if ($SourceKind) { $SourceKind } else { "cattleeye" }
  if ($skSync -eq "cattleeye") {
    $syncBody = @{ min_interval_days = 6 }
    if ($EvalDate) { $syncBody.eval_date = $EvalDate }
    $sres = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/bcs/sync-cattleeye") $syncBody
    Write-BkLog ("sync-cattleeye date=" + $sres.eval_date + " candidates=" + $sres.candidates + " added=" + $sres.added)
  } elseif ($EvalDate) {
    $sres = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/bcs/sync-vet") @{ visit_date = $EvalDate }
    Write-BkLog ("sync-vet date=" + $EvalDate + " added=" + $sres.added)
  }
}

$claimBody = @{
  limit = [Math]::Max(1, [Math]::Min(300, $Limit))
  dry_run = [bool]$DryRun
  lease_seconds = 1200
}
if ($EvalDate) { $claimBody.eval_date = $EvalDate }
if ($SourceKind) { $claimBody.source_kind = $SourceKind }
if ($OutboxIds) { $claimBody.outbox_ids = @($OutboxIds.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
if ($TestOne -or $DumpForm) { $claimBody.limit = 1 }

$claim = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/bcs/claim") $claimBody
$rows = @($claim.rows)
Write-BkLog ("claim farm=" + $script:BakaiFarmId + " rows=" + $rows.Count)
if ($DryRun) {
  $rows | ForEach-Object {
    Write-Host ("DRY cow=" + $_.cow_number + " date=" + $_.eval_date + " bcs=" + $_.bcs_score + " mode=" + $_.eval_mode + " eval=" + $_.evaluator_name + " src=" + $_.source_kind)
  }
  exit 0
}
if ($rows.Count -eq 0) { Write-BkLog "no claimed BCS rows"; exit 0 }

. (Join-Path $here "NOA_RobotCore.ps1")

if ($WaitIdleSeconds -gt 0) {
  $idleNow = Get-IdleSeconds
  if ($idleNow -ge 0 -and $idleNow -lt $WaitIdleSeconds) {
    Log ("Desktop active (idle=${idleNow}s < required ${WaitIdleSeconds}s) - exiting cleanly without disturbing user")
    exit 9
  }
}

if (-not (Enter-BakaiRobotLock $script:BakaiFarmId)) {
  foreach ($row in $rows) { Send-BcsReport $row "prepared_no_save" "another robot holds the NOA lock" }
  exit 10
}

$exitCode = 0
$processed = New-Object 'System.Collections.Generic.HashSet[string]'
$saveSentRows = @()
try {
  $p = Start-NoaSession $T_SUBJECT $script:BakaiFarmId @("identity", "herd", "entry")
  if (-not (Assert-NoaHebrewLayout $p)) { throw "Hebrew keyboard layout 0x040D is not active" }
  $null = Close-NoaWindows $p
  if (-not (Assert-NoaZeroWindows $p)) {
    $exitCode = 14
    throw "NOA still has an inner window open"
  }

  $mainH = Get-NoaMainHandle $p

  # Group rows by evaluation session (eval_date + eval_mode + evaluator_name)
  $sessionGroups = @($rows | Group-Object { "$($_.eval_date)|$($_.eval_mode)|$($_.evaluator_name)" })
  $grpIdx = 0
  foreach ($grp in $sessionGroups) {
    $grpIdx++
    $grpRows = @($grp.Group)
    $first = $grpRows[0]
    $targetSlash = [string]$first.noa_date_slash
    $targetCompact = [string]$first.noa_date
    $targetMode = [string]$first.eval_mode
    $targetEval = [string]$first.evaluator_name

    $null = Close-NoaWindows $p
    if (-not (Assert-NoaZeroWindows $p)) { throw "inner window left open before BCS session $targetSlash" }
    if (-not (Assert-NoaForeground "10031 BCS sessions")) { throw "NOA lost foreground" }

    Set-Stage $grpIdx $sessionGroups.Count ("10031 " + $targetSlash + " " + $targetEval + " (" + $grpRows.Count + ")")
    Front-Win $mainH
    Mark-OwnInput 2000
    [void][BkBcsUi]::PostMessage($mainH, 0x0111, [IntPtr]10031, [IntPtr]::Zero)
    $w1Open = Wait-Until -TimeoutMs 10000 -Why "10031 BCS sessions list" -Condition { (Get-NoaInnerList $p).Count -ge 1 }
    if (-not $w1Open) { throw "NOA 10031 window did not open" }
    $w1 = @(Get-NoaInnerList $p)[0]
    Start-Sleep -Milliseconds 350

    if ($DumpForm) {
      Dump-FormControls $w1 "bcs_10031_w1"
      Save-Diag "bcs_dump_w1"
      $btn1016 = [BkBcsUi]::FindChildById($w1, 1016)
      if (Test-Handle $btn1016) {
        Mark-OwnInput 1500
        [BkBcsUi]::Click($btn1016)
        $w2Open = Wait-Until -TimeoutMs 8000 -Why "W2 BCS cows" -Condition { (Get-NoaInnerList $p).Count -ge 2 }
        if ($w2Open) {
          $w2 = @(Get-NoaInnerList $p | Where-Object { $_ -ne $w1 })[0]
          Start-Sleep -Milliseconds 400
          Dump-FormControls $w2 "bcs_10031_w2"
          Save-Diag "bcs_dump_w2"
        }
      }
      $null = Close-NoaWindows $p
      foreach ($r in $grpRows) { Send-BcsReport $r "prepared_no_save" "DumpForm completed cleanly" ; [void]$processed.Add($r.outbox_id) }
      break
    }

    # Check top rows in W1 (10031) for existing (date, evaluator) session; create if absent
    $sessionFound = $false
    for ($scanRow = 0; $scanRow -lt 6; $scanRow++) {
      if ($scanRow -gt 0) {
        Send "{DOWN}" 200
      }
      $fDate = Step-ToCtrlId 13 5
      $gotDate = if ($fDate) { ([NOACore]::Text($fDate.Handle)) -replace '[^0-9]', '' } else { "" }
      $fEval = Step-ToCtrlId 10 5
      $gotEval = if ($fEval) { ([NOACore]::Text($fEval.Handle)).Trim() } else { "" }
      Log ("W1 scan row=$scanRow date=$gotDate eval='$gotEval' wantDate=$targetCompact wantEval='$targetEval'")
      if ($gotDate -eq $targetCompact -and $gotEval -eq $targetEval) {
        $sessionFound = $true
        break
      }
      if (-not $gotDate) { break }
    }

    if (-not $sessionFound) {
      Log ("Creating new 10031 BCS session: date=$targetCompact mode='$targetMode' eval='$targetEval'")
      Front-Win $mainH
      Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($mainH, 0x0111, [IntPtr]10231, [IntPtr]::Zero)
      Start-Sleep -Milliseconds 400
      $dBox = Step-ToCtrlId 13 5
      if (-not $dBox) { throw "10031 date field (id=13) not focused on new session" }
      Send $targetCompact 320
      Send "{TAB}" 240
      # Select judgment type (id=12): ע = עצמאי | מ = מקצועי
      if ($targetMode -eq $T_MIKTZOI) { Phys-Key 0x4E } # Hebrew מ key = VK_N (0x4E) on IL layout
      else { Phys-Key 0x47 }                           # Hebrew ע key = VK_G (0x47) on IL layout
      Start-Sleep -Milliseconds 200
      Send "{TAB}" 200
      # Focus evaluator name (id=10)
      $eBox = Step-ToCtrlId 10 5
      if (-not $eBox) { throw "10031 evaluator field (id=10) not reached" }
      [void][NOACore]::SetText($eBox.Handle, $targetEval)
      Start-Sleep -Milliseconds 100
      Phys-Key 0x20
      Start-Sleep -Milliseconds 50
      Phys-Key 0x08
      Start-Sleep -Milliseconds 100
      $gotE = ([NOACore]::Text($eBox.Handle)).Trim()
      if ($gotE -ne $targetEval) { throw "10031 evaluator read-back mismatch: '$gotE' != '$targetEval'" }
      Send "{TAB}" 200
      if ($TestOne) {
        Save-Diag "bcs_testone_new_session"
      } else {
        Ctrl-Phys-Key 0x53
        Start-Sleep -Milliseconds 500
        $dlgErr = Get-TopDlg $p
        if ($dlgErr -ne [IntPtr]::Zero) {
          Save-Diag "bcs_session_savedlg"
          throw ("Dialog after saving 10031 session: " + (Get-NoaTitle $dlgErr))
        }
      }
    }

    # Open W2 (בחירת פרות להערכת מצב גופני) via id=1016
    $btn1016 = [BkBcsUi]::FindChildById($w1, 1016)
    if (-not (Test-Handle $btn1016)) { throw "Button 1016 (&בני בקר למצב גופני) not found in 10031" }
    Mark-OwnInput 1500
    [BkBcsUi]::Click($btn1016)
    $w2Open = Wait-Until -TimeoutMs 8000 -Why "W2 BCS cows screen" -Condition { (Get-NoaInnerList $p).Count -ge 2 }
    if (-not $w2Open) { throw "W2 (בחירת פרות להערכת מצב גופני) did not open" }
    $w2 = @(Get-NoaInnerList $p | Where-Object { $_ -ne $w1 })[0]
    Start-Sleep -Milliseconds 400

    $btn1019 = [BkBcsUi]::FindChildById($w2, 1019)
    $pbdw1006 = [BkBcsUi]::FindChildById($w2, 1006)
    if (-not (Test-Handle $btn1019) -or -not (Test-Handle $pbdw1006)) {
      throw "Missing W2 controls (1019 or 1006)"
    }
    $gridRect = [BkBcsUi]::RectOf($pbdw1006)
    $scoreColX = [Math]::Max(20, [int][Math]::Round(($gridRect.R - $gridRect.L) * 0.17))

    $rowPos = 0
    foreach ($r in $grpRows) {
      $rowPos++
      $cow = [string]$r.cow_number
      $scoreStr = [string]$r.bcs_score
      Set-Stage $rowPos $grpRows.Count ("BCS " + $cow + " -> " + $scoreStr)

      # Open single-cow picker (1019 הוסף -> "בחירת בן בקר")
      Mark-OwnInput 1500
      [BkBcsUi]::PostMessage($btn1019, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
      $cowDlgOpen = Wait-Until -TimeoutMs 5000 -Why "single cow dialog" -Condition { (Get-TopDlg $p) -ne [IntPtr]::Zero }
      if (-not $cowDlgOpen) { throw "Single-cow dialog (1019) did not open for cow $cow" }
      $cDlg = Get-TopDlg $p
      Start-Sleep -Milliseconds 180
      Send $cow 280
      Send "{TAB}" 200
      $btnPick = [BkBcsUi]::FindButton($cDlg, $T_BAHAR)
      if (-not (Test-Handle $btnPick)) { throw "Pick button (בחר) not found in cow dialog" }
      Front-Win $cDlg
      Mark-OwnInput 1500
      [BkBcsUi]::Click($btnPick)
      Start-Sleep -Milliseconds 350

      $errDlg = Get-TopDlg $p
      if ($errDlg -ne [IntPtr]::Zero) {
        $etitle = Get-NoaTitle $errDlg
        Save-Diag ("bcs_cow_err_" + $cow)
        Log ("Cow $cow picker dialog: $etitle")
        $btnOk = [BkBcsUi]::FindButton($errDlg, $T_ISHUR)
        if (-not (Test-Handle $btnOk)) { $btnOk = [BkBcsUi]::FindButton($errDlg, $T_LO) }
        if (Test-Handle $btnOk) { [BkBcsUi]::Click($btnOk); Start-Sleep -Milliseconds 250 }
        Send-BcsReport $r "failed" ("cow picker dialog: " + $etitle)
        [void]$processed.Add($r.outbox_id)
        continue
      }

      # Focus דרוג column on the grid (pbdw 1006): click active/last row's דרוג cell
      # When TestOne or first few rows, row Y is near top + 28 + 20*(row-1)
      $rowY = [Math]::Min([Math]::Max(24, 28 + ($rowPos - 1) * 20), ($gridRect.B - $gridRect.T) - 18)
      [BkBcsUi]::PostClickClient($pbdw1006, $scoreColX, $rowY)
      Start-Sleep -Milliseconds 150
      Send $scoreStr 280
      Send "{TAB}" 200

      if ($TestOne) {
        Save-Diag ("bcs_testone_" + $cow)
        Log "TestOne: entered cow=$cow score=$scoreStr cleanly, stopping before Ctrl+S"
        $null = Close-NoaWindows $p
        Send-BcsReport $r "prepared_no_save" "TestOne verified without save"
        [void]$processed.Add($r.outbox_id)
        break
      }
      $saveSentRows += $r
    }

    if ($TestOne) { break }

    if ($saveSentRows.Count -gt 0) {
      Front-Win $mainH
      Ctrl-Phys-Key 0x53
      Start-Sleep -Milliseconds 800
      $saveDlg = Get-TopDlg $p
      if ($saveDlg -ne [IntPtr]::Zero) {
        Save-Diag "bcs_w2_savedlg"
        $dt = Get-NoaTitle $saveDlg
        foreach ($sr in $saveSentRows) {
          Send-BcsReport $sr "save_attempted" ("dialog after Ctrl+S: " + $dt)
          [void]$processed.Add($sr.outbox_id)
        }
        $exitCode = 40
        break
      }
      foreach ($sr in $saveSentRows) {
        Send-BcsReport $sr "saved_form_closed" "saved via NOA 10031"
        [void]$processed.Add($sr.outbox_id)
      }
      $saveSentRows = @()
    }
    $null = Close-NoaWindows $p
  }
} catch {
  Log ("STOPPED: " + $_.Exception.Message)
  if ($exitCode -eq 0) { $exitCode = 1 }
  foreach ($sr in $saveSentRows) {
    if (-not $processed.Contains($sr.outbox_id)) {
      Send-BcsReport $sr "save_attempted" $_.Exception.Message
      [void]$processed.Add($sr.outbox_id)
    }
  }
} finally {
  foreach ($r in $rows) {
    if (-not $processed.Contains($r.outbox_id)) {
      Send-BcsReport $r "prepared_no_save" "run ended before completing row"
    }
  }
  try { Release-StuckKeys } catch {}
  try { Hide-Banner } catch {}
  Exit-BakaiRobotLock
}
exit $exitCode
