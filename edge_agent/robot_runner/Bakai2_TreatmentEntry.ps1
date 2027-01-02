# Bakai2_TreatmentEntry.ps1
# Claims treatment rows from /robot/treatments/claim, validates NOA catalogs,
# opens NOA 10012 (herd list) -> selects cow -> 10252 (diagnosis/treatment entry),
# enters date/diag/treat/drug/remark with read-back verification, and saves (unless -TestOne/-DumpForm).
param(
  [switch]$DryRun,
  [switch]$DumpForm,
  [switch]$TestOne,
  [string]$TreatmentDate = "",
  [string]$OutboxIds = "",
  [string]$ApiPrefix = "/robot/treatments",
  [string]$ConfigPath = "",
  [int]$Limit = 30,
  [int]$OpenCmdId = 10252
)

if (-not $ApiPrefix -or -not $ApiPrefix.StartsWith("/robot/")) {
  throw "Invalid ApiPrefix: $ApiPrefix"
}

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
. (Join-Path $here "Bakai2_Paths.ps1")
$null = Resolve-BakaiPaths -ConfigPath $ConfigPath
. (Join-Path $here "Bakai_FarmGuard.ps1")
$null = Assert-BakaiFarm -TargetFarm $script:BakaiFarmId -Quiet

function Join-BkChars([int[]]$codes) { return (-join ($codes | ForEach-Object { [char]$_ })) }

# "הזנת טיפולים"
$T_SUBJECT = Join-BkChars @(0x05D4,0x05D6,0x05E0,0x05EA,0x0020,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x05D9,0x05DD)
# "לא" / "כן" / "אבחנות"
$T_LO = Join-BkChars @(0x05DC,0x05D0)
$T_KEN = Join-BkChars @(0x05DB,0x05DF)
$T_ISHUR = Join-BkChars @(0x05D0,0x05D9,0x05E9,0x05D5,0x05E8)
$T_DIAG_TITLE = Join-BkChars @(0x05D0,0x05D1,0x05D7,0x05E0,0x05D5,0x05EA)
$script:TreatFormCalibrated = $true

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
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetParent(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool ScreenToClient(IntPtr h, ref POINT p);
  [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h, ref POINT p);
  [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, UIntPtr dwExtraInfo);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  public static RECT RectOf(IntPtr h){ RECT r; GetWindowRect(h, out r); return r; }
  public static POINT ToClient(IntPtr h, int sx, int sy){ POINT p = new POINT{ X=sx, Y=sy }; ScreenToClient(h, ref p); return p; }
  public static POINT ToScreen(IntPtr h, int cx, int cy){ POINT p = new POINT{ X=cx, Y=cy }; ClientToScreen(h, ref p); return p; }
  public static void PostClickClient(IntPtr h, int cx, int cy){
    IntPtr lp = (IntPtr)(((cy & 0xFFFF) << 16) | (cx & 0xFFFF));
    SendMessage(h, 0x0201, (IntPtr)1, lp);
    SendMessage(h, 0x0202, IntPtr.Zero, lp);
  }
  public static void InjectedClick(int sx, int sy, int vsX, int vsY, int vsW, int vsH){
    int nx = (int)Math.Round((double)(sx - vsX) * 65535.0 / Math.Max(1, vsW - 1));
    int ny = (int)Math.Round((double)(sy - vsY) * 65535.0 / Math.Max(1, vsH - 1));
    mouse_event(0x8000u | 0x4000u | 0x0001u, nx, ny, 0, UIntPtr.Zero);
    System.Threading.Thread.Sleep(35);
    mouse_event(0x0002u, 0, 0, 0, UIntPtr.Zero);
    mouse_event(0x0004u, 0, 0, 0, UIntPtr.Zero);
  }
  public static IntPtr FindChildById(IntPtr root, int targetId){
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(GetDlgCtrlID(h) == targetId){ found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static int ChildCount(IntPtr root){
    int n = 0;
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){ if(IsWindowVisible(h)) n++; return true; }, IntPtr.Zero);
    return n;
  }
  public static string TextOf(IntPtr h){ var sb = new StringBuilder(512); GetWindowText(h, sb, 512); return sb.ToString(); }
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

function Send-TreatReport($row, [string]$outcome, [string]$message) {
  if (-not $row -or -not $row.claim_token) { return }
  try {
    $null = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + $ApiPrefix + "/report") @{
      outbox_id = $row.outbox_id
      claim_token = $row.claim_token
      outcome = $outcome
      message = $message
    }
  } catch {
    Write-BkLog ("report failed for " + $row.outbox_id + ": " + $_.Exception.Message)
  }
}

function Get-TreatFocusInfo {
  $h = [NOACore]::FocusedHandle()
  if (-not (Test-Handle $h)) { return $null }
  $id = 0; $cls = ""; $txt = ""
  try { $id = [BkTreatUi]::GetDlgCtrlID($h) } catch {}
  try { $cls = [BkNoaWin]::Cls($h) } catch {}
  try { $txt = [NOACore]::Text($h) } catch {}
  return [pscustomobject]@{ Handle = $h; Id = $id; Class = $cls; Text = $txt; Digits = ($txt -replace '[^0-9]', '') }
}

function Step-ToTreatCtrlId([int]$TargetId, [int]$MaxTabs = 16) {
  $seen = New-Object System.Collections.Generic.List[string]
  for ($i = 0; $i -lt $MaxTabs; $i++) {
    $info = Get-TreatFocusInfo
    if ($info) {
      if ($info.Id -eq $TargetId) { return $info }
      $seen.Add(($info.Class + ":" + $info.Id))
    }
    Send "{TAB}" 180
  }
  # Fallback: walk backwards with Shift+TAB in case PowerBuilder opened focus further down the form
  for ($j = 0; $j -lt $MaxTabs; $j++) {
    Send "+{TAB}" 180
    $info = Get-TreatFocusInfo
    if ($info) {
      if ($info.Id -eq $TargetId) { return $info }
      $seen.Add(("S:" + $info.Class + ":" + $info.Id))
    }
  }
  # Final fallback: focus target control ID directly inside the active inner window if present
  try {
    foreach ($iw in @(Get-NoaInnerList $p)) {
      $cand = [BkTreatUi]::FindChildById([IntPtr]$iw, $TargetId)
      if (Test-Handle $cand) {
        [void][NOACore]::FocusIt($cand)
        Wait-Pump 120
        $info = Get-TreatFocusInfo
        if ($info -and $info.Id -eq $TargetId) { return $info }
      }
    }
  } catch {}
  if ($seen.Count -gt 0) {
    Log ("Step-ToTreatCtrlId($TargetId) not reached; seen=" + (($seen | Select-Object -Unique) -join ','))
  }
  return $null
}

function Get-TreatTopDialog($procObj) {
  $dlgs = @(Get-NoaTopWindows $procObj)
  if ($dlgs.Count -gt 0) { return $dlgs[0] }
  return [IntPtr]::Zero
}

function Close-TreatFormDiscard($procObj) {
  # Clear any blocking modal dialog (e.g., GBL0508 validation popup) BEFORE trying to close 10252
  for ($r = 0; $r -lt 4; $r++) {
    Test-Human
    $topDlg = Get-TreatTopDialog $procObj
    if ($topDlg -eq [IntPtr]::Zero) { break }
    $dt = Get-NoaTitle $topDlg
    if ($dt -match 'GBL0005') {
      $btnYes = [BkTreatUi]::FindButton($topDlg, $T_KEN)
      if ($btnYes -ne [IntPtr]::Zero) {
        Mark-OwnInput 1200
        [BkTreatUi]::Click($btnYes)
        Wait-Pump 400
        continue
      }
    }
    $btnOk = [BkTreatUi]::FindButton($topDlg, $T_ISHUR)
    if ($btnOk -ne [IntPtr]::Zero) {
      Mark-OwnInput 1200
      [BkTreatUi]::Click($btnOk)
      Wait-Pump 350
      continue
    }
    Front-Win $topDlg
    Send "{ENTER}" 350
  }
  $diagWin = $null
  foreach ($w in @(Get-NoaInnerList $procObj)) {
    $wt = ""
    try { $wt = [string](Get-NoaTitle $w) } catch {}
    if ($wt -like ("*" + $T_DIAG_TITLE + "*")) { $diagWin = $w; break }
  }
  if ($diagWin) {
    [void][BkTreatUi]::PostMessage([IntPtr]$diagWin, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
    Wait-Pump 700
    $dlg = Get-TreatTopDialog $procObj
    if ($dlg -ne [IntPtr]::Zero) {
      $dt = Get-NoaTitle $dlg
      if ($dt -match 'GBL0005') {
        $btnYes = [BkTreatUi]::FindButton($dlg, $T_KEN)
        if ($btnYes -ne [IntPtr]::Zero) {
          Mark-OwnInput 1500
          [BkTreatUi]::Click($btnYes)
          $null = Wait-Until -TimeoutMs 5000 -Why "GBL0005 closed" -Condition { (Get-TreatTopDialog $procObj) -eq [IntPtr]::Zero }
        }
      }
    }
  }
  $null = Close-NoaWindows $procObj
}

$claimBody = @{ limit = [Math]::Max(1, [Math]::Min(100, $Limit)); dry_run = [bool]$DryRun; lease_seconds = 240 }
if ($TreatmentDate) { $claimBody.treatment_date = $TreatmentDate }
if ($OutboxIds) { $claimBody.outbox_ids = @($OutboxIds.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
if ($TestOne -or $DumpForm) { $claimBody.limit = 1 }

$claim = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + $ApiPrefix + "/claim") $claimBody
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
$saveSent = $false
$processedCount = 0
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
  # Always maximize NOA main window so MDI form 10252 never opens clipped in a small corner
  [void][NOACore]::ShowWindow($mainH, 3)
  Start-Sleep -Milliseconds 180
  $herdWin = [IntPtr]::Zero
  $herdTitle = ""
  $cowSearchPbdw = [IntPtr]::Zero
  $cowSearchCx = 0
  $cowSearchCy = 0

  function Open-HerdAndFocus([string]$targetCow) {
    if ((Get-NoaInnerList $p).Count -gt 0 -or (Get-TreatTopDialog $p) -ne [IntPtr]::Zero) {
      $null = Close-NoaWindows $p
      if (-not (Assert-NoaZeroWindows $p)) { throw "inner window left open before cow $targetCow" }
    }
    if (-not (Assert-NoaForeground "herd list cow $targetCow")) { throw "NOA lost foreground" }

    Front-Win $mainH
    Mark-OwnInput 2000
    [void][BkTreatUi]::PostMessage($mainH, 0x0111, [IntPtr]10012, [IntPtr]::Zero)
    $herdOpen = Wait-Until -TimeoutMs 10000 -Why "10012 herd list" -Condition { (Get-NoaInnerList $p).Count -ge 1 }
    if (-not $herdOpen) { return $null }
    Start-Sleep -Milliseconds 120
    Send $targetCow 380
    $null = Wait-Until -TimeoutMs 1200 -Why ("cow digits " + $targetCow) -Condition {
      $f = Get-TreatFocusInfo
      ($f -and $f.Digits -eq $targetCow)
    }
    return (Get-TreatFocusInfo)
  }

  function Focus-ExistingHerdSearch([IntPtr]$hWin, [IntPtr]$pbdw, [int]$cx, [int]$cy, [string]$targetCow) {
    if (-not (Test-Handle $hWin)) { return $null }
    $targetPbdw = [BkTreatUi]::FindChildById($hWin, 1016)
    if (-not (Test-Handle $targetPbdw)) { $targetPbdw = $pbdw }
    if (-not (Test-Handle $targetPbdw)) { return $null }
    $pr = [BkTreatUi]::RectOf($targetPbdw)
    $useX = if ($cx -gt 0) { $cx } else { [int][Math]::Round(($pr.R - $pr.L) * 0.72) }
    $useY = if ($cy -gt 0) { $cy } else { [int][Math]::Round(($pr.B - $pr.T) * 0.5) }

    Front-Win $mainH
    [void][BkTreatUi]::PostClickClient($targetPbdw, $useX, $useY)
    Wait-Pump 150
    $foc = Get-TreatFocusInfo
    $inSearch = ($foc -and $foc.Class -match '^(PBEDIT|Edit)$' -and ([BkTreatUi]::GetParent($foc.Handle) -eq $targetPbdw))
    if (-not $inSearch) {
      $sp = [BkTreatUi]::ToScreen($targetPbdw, $useX, $useY)
      $vs = [System.Windows.Forms.SystemInformation]::VirtualScreen
      Mark-OwnInput 1200
      [BkTreatUi]::InjectedClick($sp.X, $sp.Y, $vs.X, $vs.Y, $vs.Width, $vs.Height)
      $script:__bk_LastMouse = [System.Windows.Forms.Cursor]::Position
      Wait-Pump 150
      $foc = Get-TreatFocusInfo
      $inSearch = ($foc -and $foc.Class -match '^(PBEDIT|Edit)$' -and ([BkTreatUi]::GetParent($foc.Handle) -eq $targetPbdw))
    }
    if (-not $inSearch) {
      Log ("fast search could not focus id=1016 (foc=" + $(if ($foc) { $foc.Class + ":" + $foc.Id } else { "null" }) + ")")
      return $null
    }

    for ($try = 1; $try -le 2; $try++) {
      $curTxt = [NOACore]::Text($foc.Handle)
      if ($curTxt) {
        [void][BkTreatUi]::SendMessage($foc.Handle, 0x00B1, [IntPtr]0, [IntPtr](-1))
        Wait-Pump 35
        Phys-Key 0x08
        Wait-Pump 45
        if ([NOACore]::Text($foc.Handle)) {
          Phys-Key 0x23
          for ($b = 0; $b -lt 10 -and [NOACore]::Text($foc.Handle); $b++) {
            Phys-Key 0x08
            Wait-Pump 20
          }
        }
      }
      if ($try -eq 1) {
        # Prime focus inside PowerBuilder Edit mask before typing so the first digit is never swallowed
        Phys-Key 0x23
        Wait-Pump 40
        foreach ($ch in $targetCow.ToCharArray()) { Send ([string]$ch) 55 }
        Wait-Pump 100
      } else {
        foreach ($ch in $targetCow.ToCharArray()) { Send ([string]$ch) 90 }
        Wait-Pump 120
      }
      $null = Wait-Until -TimeoutMs 750 -Why ("fast cow digits " + $targetCow + " try=" + $try) -Condition {
        $f = Get-TreatFocusInfo
        ($f -and $f.Digits -eq $targetCow)
      }
      $foc = Get-TreatFocusInfo
      if ($foc -and $foc.Digits -eq $targetCow) { return $foc }
      Log ("fast cow search try=" + $try + " wanted=" + $targetCow + " got=" + $(if ($foc) { $foc.Digits } else { "null" }))
    }
    return $foc
  }

  $index = 0
  foreach ($row in $rows) {
    $index++
    $processedCount = $index
    $current = $row
    $saveSent = $false
    $cow = [string]$row.cow_number
    Set-Stage $index $rows.Count ($cow + " " + $row.noa_date + " " + $row.noa_drug_code)
    Log ("row " + $index + "/" + $rows.Count + " cow=" + $cow + " date=" + $row.noa_date + " diag=" + $row.noa_diag_code + " treat=" + $row.noa_treat_code + " drug=" + $row.noa_drug_code)

    $cowFoc = $null
    $innersNow = @(Get-NoaInnerList $p)
    $topDlgNow = Get-TreatTopDialog $p
    $canReuseHerd = (
      $index -gt 1 -and
      $topDlgNow -eq [IntPtr]::Zero -and
      $innersNow.Count -eq 1 -and
      (Test-Handle $herdWin) -and
      ($innersNow[0] -eq $herdWin -or ($herdTitle -and (Get-NoaTitle $innersNow[0]) -eq $herdTitle))
    )
    if ($canReuseHerd) {
      if (-not (Assert-NoaForeground "herd list cow $cow")) { throw "NOA lost foreground" }
      $herdWin = $innersNow[0]
      $cowFoc = Focus-ExistingHerdSearch -hWin $herdWin -pbdw $cowSearchPbdw -cx $cowSearchCx -cy $cowSearchCy -targetCow $cow
      if (-not $cowFoc -or $cowFoc.Digits -ne $cow) {
        Log ("fast cow search fallback to 10012 reopen (got=" + $(if ($cowFoc) { $cowFoc.Digits } else { "null" }) + ")")
        $cowFoc = $null
      }
    }

    if (-not $cowFoc) {
      $cowFoc = Open-HerdAndFocus -targetCow $cow
      if (-not $cowFoc -and (Get-NoaInnerList $p).Count -eq 0) {
        Send-TreatReport $row "failed" "herd list (10012) did not open"
        $current = $null
        $exitCode = 5
        break
      }
    }

    if (-not $cowFoc -or $cowFoc.Digits -ne $cow) {
      $gotCow = if ($cowFoc) { $cowFoc.Digits } else { "" }
      Log ("cow search box mismatch wanted=$cow got=$gotCow")
      $null = Close-NoaWindows $p
      Send-TreatReport $row "failed" ("cow search read-back mismatch: " + $gotCow)
      $current = $null
      $exitCode = 15
      continue
    }

    # Capture herd window (10012) & cow-search control geometry whenever 10012 opens/changes
    $curInners = @(Get-NoaInnerList $p)
    if ($curInners.Count -eq 1) {
      $herdWin = $curInners[0]
      if (-not $herdTitle) { $herdTitle = Get-NoaTitle $herdWin }
      $parentPbdw = [BkTreatUi]::GetParent($cowFoc.Handle)
      if (Test-Handle $parentPbdw -and ($parentPbdw -ne $cowSearchPbdw -or $cowSearchCx -le 0)) {
        $er = [BkTreatUi]::RectOf($cowFoc.Handle)
        $pt = [BkTreatUi]::ToClient($parentPbdw, [int][Math]::Round(($er.L + $er.R) / 2.0), [int][Math]::Round(($er.T + $er.B) / 2.0))
        $cowSearchPbdw = $parentPbdw
        $cowSearchCx = $pt.X
        $cowSearchCy = $pt.Y
        Log ("captured herd search box pbdw_id=" + ([BkTreatUi]::GetDlgCtrlID($parentPbdw)) + " pt=(" + $cowSearchCx + "," + $cowSearchCy + ")")
      }
    }

    Phys-Key 0x1B
    Start-Sleep -Milliseconds 140

    $baseInners = (Get-NoaInnerList $p).Count
    Front-Win $mainH
    Mark-OwnInput 2000
    [void][BkTreatUi]::PostMessage($mainH, 0x0111, [IntPtr]$OpenCmdId, [IntPtr]::Zero)
    $formOpen = Wait-Until -TimeoutMs 8000 -Why ("NOA form cmd=" + $OpenCmdId) -Condition {
      ((Get-NoaInnerList $p).Count -gt $baseInners) -or ((Get-TreatTopDialog $p) -ne [IntPtr]::Zero)
    }
    $preDlg = Get-TreatTopDialog $p
    if ($preDlg -ne [IntPtr]::Zero) {
      $dsig = Get-NoaTitle $preDlg
      Save-Diag ("treat_predlg_" + $cow)
      Close-TreatFormDiscard $p
      Send-TreatReport $row "failed" ("dialog opened before treatment form: " + $dsig)
      $current = $null
      $exitCode = 39
      break
    }
    if (-not $formOpen -or (Get-NoaInnerList $p).Count -le $baseInners) {
      Save-Diag ("treat_noform_" + $cow)
      $null = Close-NoaWindows $p
      Send-TreatReport $row "failed" ("NOA form cmd=" + $OpenCmdId + " did not open")
      $current = $null
      $exitCode = 5
      break
    }
    Start-Sleep -Milliseconds 220

    if ($DumpForm) {
      Dump-FormControls $mainH ("treat_cmd_" + $OpenCmdId)
      try { Save-Diag ("treat_dump_" + $OpenCmdId) } catch {}
      Close-TreatFormDiscard $p
      Send-TreatReport $row "prepared_no_save" "DumpForm completed safely without save"
      $current = $null
      break
    }

    if (-not $script:TreatFormCalibrated) {
      Close-TreatFormDiscard $p
      Send-TreatReport $row "prepared_no_save" "Treatment form calibration flag disabled"
      $current = $null
      $exitCode = 16
      break
    }

    # Step 1: Date field (id=10, PBEDIT)
    $dateInfo = Step-ToTreatCtrlId 10 14
    if (-not $dateInfo) {
      Save-Diag ("treat_nodate_" + $cow)
      Close-TreatFormDiscard $p
      Send-TreatReport $row "failed" "date field (id=10) not reached"
      $current = $null
      $exitCode = 15
      break
    }
    $wantDate = [string]$row.noa_date
    $gotDate = ""
    for ($dtry = 1; $dtry -le 3; $dtry++) {
      Phys-Key 0x24
      Wait-Pump 45
      if ($dtry -eq 1) {
        Send $wantDate 280
      } else {
        Log ("date typing retry=" + $dtry + " cow=" + $cow + " prevGot=" + $gotDate)
        foreach ($dch in $wantDate.ToCharArray()) { Send ([string]$dch) 75 }
        Wait-Pump 160
      }
      $gotDate = ([NOACore]::Text($dateInfo.Handle)) -replace '[^0-9]', ''
      if ($gotDate -eq $wantDate) { break }
    }
    if ($gotDate -ne $wantDate) {
      Log ("date read-back mismatch wanted=" + $wantDate + " got=" + $gotDate)
      Save-Diag ("treat_baddate_" + $cow)
      Close-TreatFormDiscard $p
      Send-TreatReport $row "failed" ("date read-back mismatch: " + $gotDate)
      $current = $null
      $exitCode = 15
      break
    }

    # Step 2: Diagnosis code (id=13, Edit)
    $diagInfo = Step-ToTreatCtrlId 13 10
    if (-not $diagInfo) {
      Close-TreatFormDiscard $p
      Send-TreatReport $row "failed" "diagnosis field (id=13) not reached"
      $current = $null
      $exitCode = 15
      break
    }
    Send ([string]$row.noa_diag_code) 280
    Send "{TAB}" 220
    if ((Get-TreatTopDialog $p) -ne [IntPtr]::Zero) {
      Save-Diag ("treat_diagdlg_" + $cow)
      Close-TreatFormDiscard $p
      Send-TreatReport $row "failed" ("diagnosis rejected by NOA: " + $row.noa_diag_code)
      $current = $null
      $exitCode = 39
      break
    }

    # Step 3: Treatment code (id=15, Edit) -- leave blank if no treatment (empty / 999)
    $treatCodeStr = ([string]$row.noa_treat_code).Trim()
    if ($treatCodeStr -and $treatCodeStr -ne "999") {
      $treatInfo = Get-TreatFocusInfo
      if (-not $treatInfo -or $treatInfo.Id -ne 15) { $treatInfo = Step-ToTreatCtrlId 15 6 }
      if (-not $treatInfo) {
        Close-TreatFormDiscard $p
        Send-TreatReport $row "failed" "treatment field (id=15) not reached"
        $current = $null
        $exitCode = 15
        break
      }
      Send $treatCodeStr 280
      Send "{TAB}" 220
      if ((Get-TreatTopDialog $p) -ne [IntPtr]::Zero) {
        Save-Diag ("treat_treatdlg_" + $cow)
        Close-TreatFormDiscard $p
        Send-TreatReport $row "failed" ("treatment code rejected by NOA: " + $treatCodeStr)
        $current = $null
        $exitCode = 39
        break
      }
    } else {
      Log "skipping treatment field (empty / no treatment)"
      Wait-Pump 100
    }

    # Step 4: Drug code (id=14, Edit) -- skip typing 999 (NOA 10252 rejects 999 via GBL0508 when no drug is used)
    $drugCodeStr = ([string]$row.noa_drug_code).Trim()
    if ($drugCodeStr -and $drugCodeStr -ne "999") {
      $drugInfo = Get-TreatFocusInfo
      if (-not $drugInfo -or $drugInfo.Id -ne 14) { $drugInfo = Step-ToTreatCtrlId 14 6 }
      if (-not $drugInfo) {
        Close-TreatFormDiscard $p
        Send-TreatReport $row "failed" "drug field (id=14) not reached"
        $current = $null
        $exitCode = 15
        break
      }
      Send $drugCodeStr 280
      Send "{TAB}" 220
      if ((Get-TreatTopDialog $p) -ne [IntPtr]::Zero) {
        Save-Diag ("treat_drugdlg_" + $cow)
        Close-TreatFormDiscard $p
        Send-TreatReport $row "failed" ("drug code rejected by NOA: " + $drugCodeStr)
        $current = $null
        $exitCode = 39
        break
      }
    } else {
      Log ("skipping drug field (code=" + $drugCodeStr + " - general / no drug)")
      Wait-Pump 150
    }

    # Step 5: Remark (id=16, Edit) via Unicode WM_SETTEXT + Space/Backspace EN_CHANGE trigger + TAB commit
    $remInfo = Get-TreatFocusInfo
    if (-not $remInfo -or $remInfo.Id -ne 16) { $remInfo = Step-ToTreatCtrlId 16 6 }
    if (-not $remInfo) {
      Close-TreatFormDiscard $p
      Send-TreatReport $row "failed" "remark field (id=16) not reached"
      $current = $null
      $exitCode = 15
      break
    }
    $remarkTxt = [string]$row.remark
    if ($remarkTxt) {
      [void][NOACore]::SetText($remInfo.Handle, $remarkTxt)
      Start-Sleep -Milliseconds 120
      # Append+remove a harmless space via real keystrokes so PowerBuilder registers ItemChanged on Ctrl+S
      Phys-Key 0x20
      Start-Sleep -Milliseconds 60
      Phys-Key 0x08
      Start-Sleep -Milliseconds 120
      $gotRem = [NOACore]::Text($remInfo.Handle)
      if ($gotRem -ne $remarkTxt) {
        Log ("remark read-back mismatch wanted='" + $remarkTxt + "' got='" + $gotRem + "'")
        Save-Diag ("treat_badrem_" + $cow)
        Close-TreatFormDiscard $p
        Send-TreatReport $row "failed" "remark read-back mismatch"
        $current = $null
        $exitCode = 15
        break
      }
    }
    Send "{TAB}" 180

    if ($TestOne) {
      Save-Diag ("treat_testone_" + $cow)
      Log "TestOne: all fields verified cleanly, closing without Ctrl+S"
      Close-TreatFormDiscard $p
      Send-TreatReport $row "prepared_no_save" "TestOne verified without save"
      $current = $null
      break
    }

    Ctrl-Phys-Key 0x53
    $saveSent = $true
    $afterSave = Wait-Until -TimeoutMs 8000 -Why "10252 close or dialog after Ctrl+S" -Condition {
      ((Get-NoaInnerList $p).Count -le $baseInners) -or ((Get-TreatTopDialog $p) -ne [IntPtr]::Zero)
    }
    $saveDlg = Get-TreatTopDialog $p
    if ($saveDlg -ne [IntPtr]::Zero) {
      $dt = Get-NoaTitle $saveDlg
      if ($dt -match 'BKR0226') {
        $btnOk = [BkTreatUi]::FindButton($saveDlg, $T_ISHUR)
        if ($btnOk -ne [IntPtr]::Zero) {
          Log ("advisory dialog after Ctrl+S cow=" + $cow + ": " + $dt + " -> clicking Ishur")
          Front-Win $saveDlg
          Mark-OwnInput 1500
          [BkTreatUi]::Click($btnOk)
          $null = Wait-Until -TimeoutMs 6000 -Why "10252 close after BKR0226" -Condition {
            ((Get-TreatTopDialog $p) -eq [IntPtr]::Zero) -and ((Get-NoaInnerList $p).Count -le $baseInners)
          }
          $saveDlg = Get-TreatTopDialog $p
        }
      }
      if ($saveDlg -ne [IntPtr]::Zero) {
        Save-Diag ("treat_savedlg_" + $cow)
        $dt = Get-NoaTitle $saveDlg
        Log ("dialog after Ctrl+S cow=" + $cow + ": " + $dt)
        Send-TreatReport $row "save_attempted" ("dialog after Ctrl+S: " + $dt)
        $current = $null
        $exitCode = 40
        break
      }
    }
    if ((Get-NoaInnerList $p).Count -gt $baseInners) {
      # Check if NOA cleared the form/row and left the window open vs failed to save
      Save-Diag ("treat_aftersave_" + $cow)
      Send-TreatReport $row "save_attempted" "Ctrl+S sent and 10252 remained open - verify screenshot/DiagTreat"
      $current = $null
      $exitCode = 40
      break
    }
    Send-TreatReport $row "saved_form_closed" "saved via 10252 and form closed"
    $current = $null
  }
  if ($exitCode -eq 0) { $null = Close-NoaWindows $p }
} catch {
  Log ("STOPPED: " + $_.Exception.Message)
  if ($exitCode -eq 0) { $exitCode = 1 }
  if ($current) {
    if ($saveSent) { Send-TreatReport $current "save_attempted" $_.Exception.Message }
    else { Send-TreatReport $current "prepared_no_save" $_.Exception.Message }
  }
} finally {
  if ($rows.Count -gt $processedCount) {
    for ($j = $processedCount; $j -lt $rows.Count; $j++) {
      Send-TreatReport $rows[$j] "prepared_no_save" "run ended before reaching row"
    }
  }
  try { Release-StuckKeys } catch {}
  try { Hide-Banner } catch {}
  Exit-BakaiRobotLock
}
exit $exitCode
