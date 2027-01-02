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
  [int]$Limit = 300,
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
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool IsChild(IntPtr hWndParent, IntPtr hWnd);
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
    string cleanNeedle = (needle ?? "").Replace("&", "");
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){
      if(ClsOf(h) != "Button") return true;
      if(TextOf(h).Replace("&", "").IndexOf(cleanNeedle) >= 0){ found = h; return false; }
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
  public static void PostClickAsync(IntPtr h, int cx, int cy){
    IntPtr lp = (IntPtr)(((cy & 0xFFFF) << 16) | (cx & 0xFFFF));
    PostMessage(h, 0x0201, (IntPtr)1, lp);
    PostMessage(h, 0x0202, IntPtr.Zero, lp);
  }
}
"@
}

function Invoke-BakaiApi([string]$Path, $Body) {
  if (-not $script:BakaiHttpClient) {
    Add-Type -AssemblyName System.Net.Http
    $script:BakaiHttpClient = New-Object System.Net.Http.HttpClient
    $script:BakaiHttpClient.Timeout = [TimeSpan]::FromSeconds(180)
  }
  $json = $Body | ConvertTo-Json -Depth 6 -Compress
  $uri = $script:BakaiApiUrl + $Path
  $req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $uri)
  if ($script:BakaiApiKey) { [void]$req.Headers.TryAddWithoutValidation("X-API-Key", [string]$script:BakaiApiKey) }
  $req.Content = New-Object System.Net.Http.StringContent($json, [System.Text.Encoding]::UTF8, "application/json")
  $resp = $script:BakaiHttpClient.SendAsync($req).GetAwaiter().GetResult()
  $raw = $resp.Content.ReadAsStringAsync().GetAwaiter().GetResult()
  if (-not $resp.IsSuccessStatusCode) {
    throw ("HTTP " + [int]$resp.StatusCode + " from " + $Path + ": " + $raw)
  }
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

function Send-BcsReportBatch($batchRows, [string]$outcome, [string]$message) {
  $items = @()
  foreach ($r in @($batchRows)) {
    if ($r -and $r.claim_token) {
      $items += @{ outbox_id = $r.outbox_id; claim_token = $r.claim_token; outcome = $outcome; message = $message }
    }
  }
  if ($items.Count -eq 0) { return }
  try {
    $null = Invoke-BakaiApi ("/api/farms/" + $script:BakaiFarmId + "/robot/bcs/report-batch") @{ items = $items }
  } catch {
    Log ("bcs report-batch failed ($($items.Count) rows, falling back): " + $_.Exception.Message)
    foreach ($r in @($batchRows)) { Send-BcsReport $r $outcome $message }
  }
}

function Invoke-StaAction([scriptblock]$Action) {
  Add-Type -AssemblyName System.Windows.Forms
  if ([System.Threading.Thread]::CurrentThread.GetApartmentState() -eq [System.Threading.ApartmentState]::STA) {
    return (& $Action)
  }
  $box = [hashtable]::Synchronized(@{ Result = $null; Err = $null })
  $t = New-Object System.Threading.Thread({
    try { $box.Result = (& $Action) } catch { $box.Err = $_ }
  })
  $t.SetApartmentState([System.Threading.ApartmentState]::STA)
  $t.Start()
  $t.Join()
  if ($box.Err) { throw $box.Err }
  return $box.Result
}

function Get-W1ClipboardSessions($procObj, [IntPtr]$mainH, [IntPtr]$w1Grid, [int]$evalX) {
  try {
    Invoke-StaAction { [System.Windows.Forms.Clipboard]::SetText("__BK_EMPTY__") } | Out-Null
  } catch {}
  [void][BkBcsUi]::PostClickAsync($w1Grid, $evalX, 28)
  $null = Wait-Pump 200
  $null = Mark-OwnInput 2000
  Ctrl-Phys-Key 0x45
  $expDlg = [IntPtr]::Zero
  for ($i = 0; $i -lt 12; $i++) {
    $null = Wait-Pump 180
    foreach ($d in @(Get-NoaTopWindows $procObj)) {
      $c7 = [BkBcsUi]::FindChildById($d, 7)
      $c1006 = [BkBcsUi]::FindChildById($d, 1006)
      if ((Test-Handle $c7) -and (Test-Handle $c1006)) { $expDlg = $d; break }
    }
    if ($expDlg -ne [IntPtr]::Zero) { break }
  }
  if ($expDlg -eq [IntPtr]::Zero) {
    Write-BkLog "W1 Ctrl+E export dialog did not open - using scan fallback"
    return @()
  }
  $rbClip = [BkBcsUi]::FindChildById($expDlg, 7)
  $btnOk  = [BkBcsUi]::FindChildById($expDlg, 1006)
  if (-not (Test-Handle $rbClip) -or -not (Test-Handle $btnOk)) {
    [void][BkBcsUi]::PostMessage($expDlg, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
    $null = Wait-Pump 200
    return @()
  }
  $null = Front-Win $expDlg
  $null = Mark-OwnInput 1500
  [void][BkBcsUi]::PostMessage($rbClip, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
  $null = Wait-Pump 120
  [void][BkBcsUi]::PostMessage($btnOk, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
  $null = Wait-Until -TimeoutMs 5000 -Why "close W1 export dialog" -Condition { (@(Get-NoaTopWindows $procObj) -notcontains $expDlg) }
  $null = Wait-Pump 550
  # NOA sometimes shows an async BKR9930 info popup right after Ctrl+E Clipboard export
  foreach ($dPost in @(Get-NoaTopWindows $procObj)) {
    $tPost = Get-NoaTitle $dPost
    Write-BkLog ("Post-Clipboard popup '$tPost' - dismissing cleanly")
    $bOkP = [BkBcsUi]::FindChildById($dPost, 1018)
    if (-not (Test-Handle $bOkP)) { $bOkP = [BkBcsUi]::FindButton($dPost, $T_ISHUR) }
    if (Test-Handle $bOkP) { [void][BkBcsUi]::PostMessage($bOkP, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
    else { [void][BkBcsUi]::PostMessage($dPost, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
    $null = Wait-Pump 220
  }

  $clip = ""
  for ($cw = 0; $cw -lt 6; $cw++) {
    try { $clip = [string](Invoke-StaAction { [System.Windows.Forms.Clipboard]::GetText() }) } catch { $clip = "" }
    if (-not [string]::IsNullOrWhiteSpace($clip) -and $clip -ne "__BK_EMPTY__") { break }
    $null = Wait-Pump 150
  }
  if ([string]::IsNullOrWhiteSpace($clip) -or $clip -eq "__BK_EMPTY__") { return @() }

  $lines = @($clip -split "`r?`n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
  if ($lines.Count -lt 2) { return @() }
  $out = @()
  for ($li = 1; $li -lt $lines.Count; $li++) {
    $cols = @($lines[$li] -split "`t")
    $dRaw = if ($cols.Count -ge 1) { $cols[0].Trim() } else { "" }
    $dCompact = ""
    $dtParsed = [datetime]::MinValue
    if ([datetime]::TryParseExact($dRaw, @("dd/MM/yyyy","d/M/yyyy","dd/MM/yy","d/M/yy"), [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::None, [ref]$dtParsed)) {
      $dCompact = $dtParsed.ToString("ddMMyy")
    } else {
      $dig = ($dRaw -replace '[^0-9]', '')
      if ($dig.Length -eq 8) { $dCompact = $dig.Substring(0,4) + $dig.Substring(6,2) }
      elseif ($dig.Length -eq 6) { $dCompact = $dig }
    }
    if (-not $dCompact) { continue }
    $modeStr = if ($cols.Count -ge 2) { $cols[1].Trim() } else { "" }
    $evalStr = if ($cols.Count -ge 4) { $cols[3].Trim() } else { "" }
    $out += [pscustomobject]@{
      Index = ($li - 1)
      DateCompact = $dCompact
      EvalMode = $modeStr
      EvalName = $evalStr
    }
  }
  return $out
}

function Get-FocusInfo {
  $h = [NOACore]::FocusedHandle()
  if (-not (Test-Handle $h)) { return $null }
  $id = 0; $cls = ""; $txt = ""; $parId = 0
  try { $id = [BkBcsUi]::GetDlgCtrlID($h) } catch {}
  try { $cls = [BkBcsUi]::ClsOf($h) } catch {}
  try { $txt = [NOACore]::Text($h) } catch {}
  try { $parId = [BkBcsUi]::GetDlgCtrlID([BkBcsUi]::GetParent($h)) } catch {}
  return [pscustomobject]@{ Handle = $h; Id = $id; ParentId = $parId; Class = $cls; Text = $txt; Digits = ($txt -replace '[^0-9]', '') }
}

function Send-BcsNumericKeys([string]$text) {
  # Send ASCII digits + numpad decimal (VK_DECIMAL 0x6E) via physical keystrokes so
  # Hebrew keyboard layout (where '.' sends 'ץ') never corrupts decimal BCS scores.
  foreach ($ch in $text.ToCharArray()) {
    if ($ch -eq '.') { Phys-Key 0x6E }
    elseif ($ch -ge '0' -and $ch -le '9') { Phys-Key ([byte]([int][char]$ch)) }
  }
}

function Set-BcsClipboardText([string]$text) {
  Add-Type -AssemblyName System.Windows.Forms
  for ($ci = 0; $ci -lt 4; $ci++) {
    try {
      if ([System.Threading.Thread]::CurrentThread.GetApartmentState() -eq [System.Threading.ApartmentState]::STA) {
        [System.Windows.Forms.Clipboard]::SetText($text)
        return
      }
      $box = [hashtable]::Synchronized(@{ Err = $null })
      $ts = [System.Threading.ParameterizedThreadStart]{
        param($st)
        try { [System.Windows.Forms.Clipboard]::SetText([string]$st.Val) } catch { $st.Box.Err = $_.Exception.Message }
      }
      $t = New-Object System.Threading.Thread($ts)
      $t.SetApartmentState([System.Threading.ApartmentState]::STA)
      $t.Start(@{ Val = $text; Box = $box })
      $t.Join()
      if ($box.Err) { throw $box.Err }
      return
    } catch {
      Wait-Pump 25
    }
  }
  throw "Failed to copy '$text' to clipboard"
}

function Set-BcsEditViaPaste([IntPtr]$hEdit, [string]$text, [bool]$digitsOnly = $false, [IntPtr]$ownerWin = [IntPtr]::Zero) {
  if (-not (Test-Handle $hEdit)) { throw "Invalid Edit handle before pasting '$text'" }
  if (($ownerWin -ne [IntPtr]::Zero) -and (-not ([BkBcsUi]::IsChild($ownerWin, $hEdit)))) {
    throw "Target Edit lost parent window ownership before paste ($text) - aborting without saving"
  }
  if (-not (Assert-NoaForeground "paste $text")) {
    throw "NOA lost foreground to another program before pasting '$text' - aborting without saving"
  }
  Set-BcsClipboardText $text
  for ($ptry = 0; $ptry -lt 2; $ptry++) {
    [void][BkBcsUi]::SendMessage($hEdit, 0x00B1, [IntPtr]0, [IntPtr]-1)
    [void][BkBcsUi]::SendMessage($hEdit, 0x0302, [IntPtr]::Zero, [IntPtr]::Zero)
    Wait-Pump 35
    $got = ([NOACore]::Text($hEdit)).Trim()
    if ($digitsOnly) {
      if (($got -replace '[^0-9]', '') -eq $text) { return $true }
    } else {
      if ($got -eq $text) { return $true }
    }
  }
  if (-not (Assert-NoaForeground "paste fallback $text")) {
    throw "NOA lost foreground during paste fallback '$text'"
  }
  [void][BkBcsUi]::SendMessage($hEdit, 0x00B1, [IntPtr]0, [IntPtr]-1)
  Wait-Pump 30
  Phys-Key 0x2E
  Wait-Pump 30
  Send-BcsNumericKeys $text
  Wait-Pump 60
  $got2 = ([NOACore]::Text($hEdit)).Trim()
  if ($digitsOnly) {
    if (($got2 -replace '[^0-9]', '') -eq $text) { return $true }
  } else {
    if ($got2 -eq $text) { return $true }
  }
  throw "Paste+readback mismatch for '$text' (got '$got2')"
}

function Set-W1SessionFields($w1Grid, $w1H12, $w1H10, [int]$rowY, [string]$targetMode, [string]$targetEval, [string]$tMiktzoi) {
  # Focus mode cell (id=12 pbdwst) and wait for focus confirmation before reading/changing
  for ($try = 0; $try -lt 3; $try++) {
    [BkBcsUi]::PostClickClient($w1Grid, 327, $rowY)
    Wait-Pump 180
    $f = Get-FocusInfo
    if ($f -and $f.Id -eq 12) { break }
  }
  $curMode = ([NOACore]::Text($w1H12)).Trim()
  if ($curMode -ne $targetMode) {
    $moveVk = if ($targetMode -eq $tMiktzoi) { [byte]0x28 } else { [byte]0x26 }
    Alt-Phys-Key 0x28
    Wait-Pump 220
    Phys-Key $moveVk
    Wait-Pump 150
    Phys-Key 0x0D
    Wait-Pump 180
    $curMode = ([NOACore]::Text($w1H12)).Trim()
    if ($curMode -ne $targetMode) {
      # Fallback: click the dropdown arrow inside id=12 directly at (6, 8)
      [BkBcsUi]::PostClickClient($w1H12, 6, 8)
      Wait-Pump 220
      Phys-Key $moveVk
      Wait-Pump 150
      Phys-Key 0x0D
      Wait-Pump 180
      $curMode = ([NOACore]::Text($w1H12)).Trim()
    }
    if ($curMode -ne $targetMode) { throw "10031 mode read-back mismatch: '$curMode' != '$targetMode'" }
  }
  Send "{TAB}" 160

  # Focus evaluator name (id=10 Edit)
  [BkBcsUi]::PostClickClient($w1Grid, 90, $rowY)
  Wait-Pump 180
  [void][NOACore]::SetText($w1H10, $targetEval)
  Wait-Pump 100
  Phys-Key 0x20
  Wait-Pump 50
  Phys-Key 0x08
  Wait-Pump 120
  $gotE = ([NOACore]::Text($w1H10)).Trim()
  if ($gotE -ne $targetEval) { throw "10031 evaluator read-back mismatch: '$gotE' != '$targetEval'" }
  Send "{TAB}" 180
}

function Find-W1SessionAndOpenW2($procObj, [IntPtr]$mainH, [IntPtr]$w1, [IntPtr]$w1Grid, [IntPtr]$w1H13, [IntPtr]$w1H10, [IntPtr]$btn1016, [string]$targetCompact, [string]$targetSlash, [int]$MaxPages = 5) {
  $gridRc = [BkBcsUi]::RectOf($w1Grid)
  $gridH = [Math]::Max(120, $gridRc.B - $gridRc.T)
  $gridW = [Math]::Max(200, $gridRc.R - $gridRc.L)
  $maxRowsPerPage = [Math]::Max(6, [int][Math]::Floor(($gridH - 36) / 18))

  $dateX = [Math]::Max(20, $gridW - 50)
  if (Test-Handle $w1H13) {
    $r13 = [BkBcsUi]::RectOf($w1H13)
    $cx13 = [int][Math]::Round((($r13.L + $r13.R) / 2.0) - $gridRc.L)
    if ($cx13 -gt ($gridW * 0.6) -and $cx13 -lt ($gridW - 10)) { $dateX = $cx13 }
  }
  $evalX = 90
  if (Test-Handle $w1H10) {
    $r10 = [BkBcsUi]::RectOf($w1H10)
    $cx10 = [int][Math]::Round((($r10.L + $r10.R) / 2.0) - $gridRc.L)
    if ($cx10 -gt 10 -and $cx10 -lt ($gridW - 10)) { $evalX = $cx10 }
  }

  # Reset scroll to top (WM_VSCROLL SB_TOP = 6)
  [void][BkBcsUi]::PostMessage($w1Grid, 0x0115, [IntPtr]6, [IntPtr]::Zero)
  $null = Wait-Pump 100

  $targetDt = [datetime]::MinValue
  $hasTargetDt = [datetime]::TryParseExact($targetCompact, "ddMMyy", [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::None, [ref]$targetDt)

  # Fast path: export W1 rows to Clipboard in <1s and jump directly (0 W2 opens if absent!)
  $exported = @(Get-W1ClipboardSessions $procObj $mainH $w1Grid $evalX)
  if ($exported.Count -gt 0) {
    Write-BkLog ("W1 Clipboard export read $($exported.Count) sessions cleanly")
    $hit = @($exported | Where-Object { $_.DateCompact -eq $targetCompact }) | Select-Object -First 1
    if (-not $hit) {
      Write-BkLog ("Target $targetSlash absent in exported W1 list - creating new session directly")
      return [pscustomobject]@{ Found = $false; W2 = [IntPtr]::Zero; Eval = ""; Cy = 28 }
    }
    $hitIdx = [int]$hit.Index
    Write-BkLog ("Target $targetSlash found at exported W1 row=$hitIdx (eval='$($hit.EvalName)') - jumping directly")
    [void][BkBcsUi]::PostMessage($w1Grid, 0x0115, [IntPtr]6, [IntPtr]::Zero)
    $null = Wait-Pump 80
    $scrollOff = 0
    if ($hitIdx -ge $maxRowsPerPage) {
      $scrollOff = [Math]::Max(0, $hitIdx - 2)
      for ($s = 0; $s -lt $scrollOff; $s++) {
        [void][BkBcsUi]::PostMessage($w1Grid, 0x0115, [IntPtr]1, [IntPtr]::Zero)
        $null = Wait-Pump 15
      }
      $null = Wait-Pump 120
    }
    $baseVisRow = $hitIdx - $scrollOff
    foreach ($delta in @(0, -1, 1, -2, 2)) {
      $tryVis = $baseVisRow + $delta
      if ($tryVis -lt 0 -or $tryVis -ge $maxRowsPerPage) { continue }
      $cy = 28 + ($tryVis * 18)
      if ($cy -gt ($gridH - 12)) { continue }
      [void][BkBcsUi]::PostClickClient($w1Grid, $dateX, $cy)
      $null = Wait-Pump 80
      $gotEval = [string]$hit.EvalName
      $null = Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($btn1016, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
      $w2Open = Wait-Until -TimeoutMs 8000 -Why "W2 BCS direct jump row $hitIdx" -Condition { (Get-NoaInnerList $procObj).Count -ge 2 }
      if (-not $w2Open) { throw "W2 (בחירת פרות להערכת מצב גופני) did not open" }
      $w2Cand = [IntPtr](@(Get-NoaInnerList $procObj | Where-Object { $_ -ne $w1 })[0])
      $null = Wait-Pump 240
      $w2DateDw = [BkBcsUi]::FindChildById($w2Cand, 1013)
      $w2DatePb = if (Test-Handle $w2DateDw) { [BkBcsUi]::FindChildById($w2DateDw, 10) } else { [IntPtr]::Zero }
      $w2DateTxt = if (Test-Handle $w2DatePb) { ([NOACore]::Text($w2DatePb)) -replace '[^0-9]', '' } else { "" }
      Write-BkLog ("W2 direct check idx=$hitIdx tryVis=$tryVis gotDate='$w2DateTxt' wantDate='$targetCompact'")
      if ($w2DateTxt -eq $targetCompact) {
        $mdiC = [BkBcsUi]::GetParent($w2Cand)
        if (Test-Handle $mdiC) { [void][BkBcsUi]::SendMessage($mdiC, 0x0222, $w2Cand, [IntPtr]::Zero); $null = Wait-Pump 120 }
        return [pscustomobject]@{ Found = $true; W2 = $w2Cand; Eval = $gotEval; Cy = $cy }
      }
      $null = Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($w2Cand, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
      $null = Wait-Until -TimeoutMs 4000 -Why "close direct W2 mismatch ($w2DateTxt != $targetCompact)" -Condition { (Get-NoaInnerList $procObj).Count -le 1 }
      $null = Wait-Pump 100
    }
    Write-BkLog "Direct jump missed expected row index - falling back to descending scan"
    [void][BkBcsUi]::PostMessage($w1Grid, 0x0115, [IntPtr]6, [IntPtr]::Zero)
    $null = Wait-Pump 100
  }

  $prevPageSig = ""
  $olderStreak = 0
  for ($page = 0; $page -lt $MaxPages; $page++) {
    $pageDates = @()
    $prevW2Date = ""
    $sameW2Streak = 0
    for ($scanRow = 0; $scanRow -lt $maxRowsPerPage; $scanRow++) {
      $cy = 28 + ($scanRow * 18)
      if ($cy -gt ($gridH - 12)) { break }
      [void][BkBcsUi]::PostClickClient($w1Grid, $dateX, $cy)
      $null = Wait-Pump 75
      [void][BkBcsUi]::PostClickClient($w1Grid, $evalX, $cy)
      $null = Wait-Pump 75
      $gotEval = ([NOACore]::Text($w1H10)).Trim()

      $null = Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($btn1016, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
      $w2Open = Wait-Until -TimeoutMs 8000 -Why "W2 BCS cows screen" -Condition { (Get-NoaInnerList $procObj).Count -ge 2 }
      if (-not $w2Open) { throw "W2 (בחירת פרות להערכת מצב גופני) did not open" }
      $w2Cand = [IntPtr](@(Get-NoaInnerList $procObj | Where-Object { $_ -ne $w1 })[0])
      $null = Wait-Pump 260
      $w2DateDw = [BkBcsUi]::FindChildById($w2Cand, 1013)
      $w2DatePb = if (Test-Handle $w2DateDw) { [BkBcsUi]::FindChildById($w2DateDw, 10) } else { [IntPtr]::Zero }
      $w2DateTxt = if (Test-Handle $w2DatePb) { ([NOACore]::Text($w2DatePb)) -replace '[^0-9]', '' } else { "" }
      Write-BkLog ("W2 date check page=$page row=$scanRow eval='$gotEval' gotDate='$w2DateTxt' wantDate='$targetCompact'")
      if ($w2DateTxt -eq $targetCompact) {
        return [pscustomobject]@{ Found = $true; W2 = $w2Cand; Eval = $gotEval; Cy = $cy }
      }
      $null = Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($w2Cand, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
      $null = Wait-Until -TimeoutMs 4000 -Why "close W2 mismatch ($w2DateTxt != $targetCompact)" -Condition { (Get-NoaInnerList $procObj).Count -le 1 }
      $null = Wait-Pump 100
      if ($hasTargetDt) {
        $rowDt = [datetime]::MinValue
        if ([datetime]::TryParseExact($w2DateTxt, "ddMMyy", [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::None, [ref]$rowDt) -and ($rowDt -lt $targetDt)) {
          $olderStreak++
          if ($olderStreak -ge 2) {
            Write-BkLog "W1 descending scan passed $targetSlash (saw $w2DateTxt) - stopping early"
            return [pscustomobject]@{ Found = $false; W2 = [IntPtr]::Zero; Eval = ""; Cy = 28 }
          }
        } else {
          $olderStreak = 0
        }
      }
      if ($w2DateTxt) { $pageDates += $w2DateTxt }
      if ($scanRow -gt 0 -and $w2DateTxt -eq $prevW2Date) {
        $sameW2Streak++
        if ($sameW2Streak -ge 2) { break }
      } else {
        $sameW2Streak = 0
      }
      $prevW2Date = $w2DateTxt
    }
    $pageSig = ($pageDates -join ",")
    if ($pageSig -eq $prevPageSig -or $pageDates.Count -eq 0) { break }
    $prevPageSig = $pageSig
    # Scroll down one page (WM_VSCROLL SB_PAGEDOWN = 3)
    [void][BkBcsUi]::PostMessage($w1Grid, 0x0115, [IntPtr]3, [IntPtr]::Zero)
    $null = Wait-Pump 180
  }
  return [pscustomobject]@{ Found = $false; W2 = [IntPtr]::Zero; Eval = ""; Cy = 28 }
}

function Open-W2ForDate($procObj, [IntPtr]$mainH, [IntPtr]$w1, [IntPtr]$w1Grid, [IntPtr]$w1H13, [IntPtr]$w1H10, [IntPtr]$btn1016, [string]$targetCompact, [string]$targetSlash) {
  $res = Find-W1SessionAndOpenW2 $procObj $mainH $w1 $w1Grid $w1H13 $w1H10 $btn1016 $targetCompact $targetSlash
  if (-not $res.Found -or -not (Test-Handle $res.W2)) { throw "Could not open W2 for date $targetSlash" }
  return [IntPtr]$res.W2
}

function Save-W2ChunkAndVerify($procObj, [IntPtr]$mainH, [IntPtr]$w2, $chunkRows, $processedSet) {
  $null = Save-Diag "bcs_w2_before_save"
  $btnSaveW2 = [BkBcsUi]::FindChildById($w2, 1004)
  if (-not (Test-Handle $btnSaveW2)) { throw "W2 Save button (id=1004) not found" }
  $null = Front-Win $mainH
  $null = Mark-OwnInput 1500
  [void][BkBcsUi]::PostMessage($btnSaveW2, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
  $null = Wait-Pump 800
  $saveDlg = Get-TopDlg $procObj
  if ($saveDlg -ne [IntPtr]::Zero) {
    $null = Save-Diag "bcs_w2_savedlg"
    $dt = Get-NoaTitle $saveDlg
    Send-BcsReportBatch $chunkRows "save_attempted" ("dialog after W2 save(1004): " + $dt)
    foreach ($sr in $chunkRows) { [void]$processedSet.Add($sr.outbox_id) }
    return 40
  }
  $null = Save-Diag "bcs_w2_after_save"
  $null = Mark-OwnInput 1500
  [void][BkBcsUi]::PostMessage($w2, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
  $null = Wait-Until -TimeoutMs 3500 -Why "verify W2 clean close after save" -Condition {
    ((Get-NoaTopWindows $procObj).Count -ge 1) -or ((Get-NoaInnerList $procObj).Count -le 1)
  }
  $null = Wait-Pump 250
  $dirtyDlg = Get-TopDlg $procObj
  if ($dirtyDlg -ne [IntPtr]::Zero) {
    $null = Save-Diag "bcs_w2_notsaved_dlg"
    $ddt = Get-NoaTitle $dirtyDlg
    Send-BcsReportBatch $chunkRows "save_attempted" ("W2 still dirty after save(1004): " + $ddt)
    foreach ($sr in $chunkRows) { [void]$processedSet.Add($sr.outbox_id) }
    return 40
  }
  Send-BcsReportBatch $chunkRows "saved_form_closed" "saved via NOA 10031 (1004 verified)"
  foreach ($sr in $chunkRows) { [void]$processedSet.Add($sr.outbox_id) }
  return 0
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
  $null = Close-NoaWindows $p -DiscardUnsaved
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

    $null = Close-NoaWindows $p -DiscardUnsaved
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
    $w1Grid = [BkBcsUi]::FindChildById($w1, 1006)
    $w1H10  = if (Test-Handle $w1Grid) { [BkBcsUi]::FindChildById($w1Grid, 10) } else { [IntPtr]::Zero }
    $w1H12  = if (Test-Handle $w1Grid) { [BkBcsUi]::FindChildById($w1Grid, 12) } else { [IntPtr]::Zero }
    $w1H13  = if (Test-Handle $w1Grid) { [BkBcsUi]::FindChildById($w1Grid, 13) } else { [IntPtr]::Zero }
    $btn1016 = [BkBcsUi]::FindChildById($w1, 1016)
    if (-not (Test-Handle $w1Grid) -or -not (Test-Handle $w1H10) -or -not (Test-Handle $w1H12) -or -not (Test-Handle $btn1016)) {
      throw "Missing W1 controls (1006/10/12/1016)"
    }

    # Scan W1 (10031) across pages for existing session matching date (NOA 10031 allows only 1 session per date).
    # Reuse existing date row (and update mode/evaluator if needed) instead of inserting duplicate PK (GBL0008).
    $foundSess = Find-W1SessionAndOpenW2 $p $mainH $w1 $w1Grid $w1H13 $w1H10 $btn1016 $targetCompact $targetSlash
    $sessionFound = [bool]$foundSess.Found
    $w2 = [IntPtr]$foundSess.W2
    if ($sessionFound -and ($foundSess.Eval -ne $targetEval)) {
      $gotEval = $foundSess.Eval
      $cy = [int]$foundSess.Cy
      Log ("Existing $targetSlash session has eval='$gotEval'; updating to mode='$targetMode' eval='$targetEval'")
      $null = Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($w2, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
      $null = Wait-Until -TimeoutMs 4000 -Why "close W2 before header update" -Condition { (Get-NoaInnerList $p).Count -le 1 }
      Wait-Pump 200
      $null = Front-Win $mainH
      Set-W1SessionFields $w1Grid $w1H12 $w1H10 $cy $targetMode $targetEval $T_MIKTZOI
      if (-not $TestOne) {
        $btnSaveW1 = [BkBcsUi]::FindChildById($w1, 1004)
        $null = Front-Win $mainH
        if (Test-Handle $btnSaveW1) { $null = Mark-OwnInput 1500; [void][BkBcsUi]::PostMessage($btnSaveW1, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
        else { Ctrl-Phys-Key 0x53 }
        Wait-Pump 600
        $dlgErrU = Get-TopDlg $p
        if ($dlgErrU -ne [IntPtr]::Zero) {
          $null = Save-Diag "bcs_session_updatedlg"
          throw ("Dialog after updating 10031 session: " + (Get-NoaTitle $dlgErrU))
        }
        [void][BkBcsUi]::PostClickClient($w1Grid, 90, $cy)
        Wait-Pump 150
      }
      $null = Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($btn1016, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
      $w2Re = Wait-Until -TimeoutMs 8000 -Why "reopen W2 after header update" -Condition { (Get-NoaInnerList $p).Count -ge 2 }
      if (-not $w2Re) { throw "W2 did not reopen after 10031 header update" }
      $w2 = [IntPtr](@(Get-NoaInnerList $p | Where-Object { $_ -ne $w1 })[0])
      Wait-Pump 350
    }

    if (-not $sessionFound) {
      Log ("Creating new 10031 BCS session: date=$targetCompact mode='$targetMode' eval='$targetEval'")
      $btnAdd = [BkBcsUi]::FindChildById($w1, 1012)
      if (-not (Test-Handle $btnAdd)) { throw "W1 Add button (id=1012) not found" }
      # Dismiss any delayed BKR9930 popup before creating a new row
      foreach ($dPreAdd in @(Get-NoaTopWindows $p)) {
        $tPreAdd = Get-NoaTitle $dPreAdd
        Log ("Pre-Add 10031 popup '$tPreAdd' - dismissing")
        $bOkPA = [BkBcsUi]::FindChildById($dPreAdd, 1018)
        if (-not (Test-Handle $bOkPA)) { $bOkPA = [BkBcsUi]::FindButton($dPreAdd, $T_ISHUR) }
        if (Test-Handle $bOkPA) { [void][BkBcsUi]::PostMessage($bOkPA, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
        else { [void][BkBcsUi]::PostMessage($dPreAdd, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
        Wait-Pump 160
      }
      # Scroll W1 to top & click row 0 first so Add inserts near the top, then wait for date cell focus
      [void][BkBcsUi]::PostMessage($w1Grid, 0x0115, [IntPtr]6, [IntPtr]::Zero)
      Wait-Pump 100
      [BkBcsUi]::PostClickClient($w1Grid, 90, 28)
      Wait-Pump 120
      Mark-OwnInput 1500
      [void][BkBcsUi]::PostMessage($btnAdd, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
      $null = Wait-Until -TimeoutMs 3500 -Why "new 10031 row focus (id=13)" -Condition {
        foreach ($dMidAdd in @(Get-NoaTopWindows $p)) {
          $bOkMA = [BkBcsUi]::FindChildById($dMidAdd, 1018)
          if (-not (Test-Handle $bOkMA)) { $bOkMA = [BkBcsUi]::FindButton($dMidAdd, $T_ISHUR) }
          if (Test-Handle $bOkMA) { [void][BkBcsUi]::PostMessage($bOkMA, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 100 }
        }
        $fchk = Get-FocusInfo
        ($fchk -and $fchk.Id -eq 13 -and [BkBcsUi]::IsChild($w1, $fchk.Handle))
      }
      Wait-Pump 150

      $w1GridRect = [BkBcsUi]::RectOf($w1Grid)
      $fNew = [NOACore]::FocusedHandle()
      $fNewRc = [BkBcsUi]::RectOf($fNew)
      $newRowY = [int][Math]::Round((($fNewRc.T + $fNewRc.B) / 2.0) - $w1GridRect.T)
      if ($newRowY -lt 18 -or $newRowY -gt ($w1GridRect.B - $w1GridRect.T - 12)) { $newRowY = 28 }
      Log ("New 10031 row centered at client cy=$newRowY (gridTop=$($w1GridRect.T))")

      $todayCompact = (Get-Date).ToString("ddMMyy")
      if ($targetCompact -ne $todayCompact) {
        Phys-Key 0x24
        Wait-Pump 50
        Send-BcsNumericKeys $targetCompact
        Wait-Pump 150
        $gotDNew = ([NOACore]::Text($w1H13)) -replace '[^0-9]', ''
        if ($gotDNew -ne $targetCompact) {
          Log ("Date readback retry: got '$gotDNew', refocusing w1H13 + Home")
          [BkBcsUi]::PostClickClient($w1Grid, [Math]::Max(20, ($w1GridRect.R - $w1GridRect.L) - 50), $newRowY)
          Wait-Pump 120
          [void][BkBcsUi]::SendMessage($w1H13, 0x00B1, [IntPtr]0, [IntPtr]-1)
          Wait-Pump 60
          Phys-Key 0x24
          Wait-Pump 60
          Send-BcsNumericKeys $targetCompact
          Wait-Pump 150
          $gotDNew = ([NOACore]::Text($w1H13)) -replace '[^0-9]', ''
        }
        Log ("New 10031 row date read-back: '$gotDNew' (want '$targetCompact')")
        if ($gotDNew -ne $targetCompact) { throw "10031 date read-back mismatch: '$gotDNew' != '$targetCompact'" }
      }

      Set-W1SessionFields $w1Grid $w1H12 $w1H10 $newRowY $targetMode $targetEval $T_MIKTZOI

      if ($TestOne) {
        Save-Diag "bcs_testone_new_session"
        Log "TestOne: prepared new 10031 session cleanly without saving (NOA blocks opening W2 before W1 save)"
        $null = Close-NoaWindows $p
        Send-BcsReport $first "prepared_no_save" "TestOne verified new 10031 session without save"
        [void]$processed.Add($first.outbox_id)
        break
      }

      $btnSaveW1b = [BkBcsUi]::FindChildById($w1, 1004)
      Front-Win $mainH
      if (Test-Handle $btnSaveW1b) { Mark-OwnInput 1500; [void][BkBcsUi]::PostMessage($btnSaveW1b, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
      else { Ctrl-Phys-Key 0x53 }
      Wait-Pump 600
      $dlgErr = Get-TopDlg $p
      if ($dlgErr -ne [IntPtr]::Zero) {
        Save-Diag "bcs_session_savedlg"
        throw ("Dialog after saving 10031 session: " + (Get-NoaTitle $dlgErr))
      }

      # Open W2 and verify its header date matches $targetCompact (NOA may resort W1 after save!)
      $w2 = Open-W2ForDate $p $mainH $w1 $w1Grid $w1H13 $w1H10 $btn1016 $targetCompact $targetSlash
      if (-not (Test-Handle $w2)) { throw "Could not open W2 for newly created date $targetSlash" }
    }

    $btn1019 = [BkBcsUi]::FindChildById($w2, 1019)
    $btn1030 = [BkBcsUi]::FindChildById($w2, 1030)
    $pbdw1006 = [BkBcsUi]::FindChildById($w2, 1006)
    if (-not (Test-Handle $btn1019) -or -not (Test-Handle $pbdw1006)) {
      throw "Missing W2 controls (1019 or 1006)"
    }
    $gridRect = [BkBcsUi]::RectOf($pbdw1006)
    $scoreColX = [Math]::Max(20, [int][Math]::Round(($gridRect.R - $gridRect.L) * 0.17))

    $chunkSize = 25
    $rowPos = 0
    for ($offset = 0; $offset -lt $grpRows.Count; $offset += $chunkSize) {
      $endIdx = [Math]::Min($offset + $chunkSize - 1, $grpRows.Count - 1)
      $batch = @($grpRows[$offset..$endIdx])
      $didBulk = $false

      if ((Test-Handle $btn1030) -and (-not $TestOne) -and ($grpRows.Count -gt 30) -and ($batch.Count -ge 2)) {
        Set-Stage ($offset + 1) $grpRows.Count ("Bulk 1030 x$($batch.Count): $($batch[0].cow_number)..$($batch[-1].cow_number)")
        Log ("Bulk 1030 adding $($batch.Count) cows ($($batch[0].cow_number)..$($batch[-1].cow_number))")
        foreach ($dPre30 in @(Get-NoaTopWindows $p)) {
          $tPre30 = Get-NoaTitle $dPre30
          Log ("Pre-1030 popup '$tPre30' - dismissing")
          $bOkPre30 = [BkBcsUi]::FindChildById($dPre30, 1018)
          if (-not (Test-Handle $bOkPre30)) { $bOkPre30 = [BkBcsUi]::FindButton($dPre30, $T_ISHUR) }
          if (Test-Handle $bOkPre30) { [void][BkBcsUi]::PostMessage($bOkPre30, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
          else { [void][BkBcsUi]::PostMessage($dPre30, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
          Wait-Pump 180
        }
        $fPre30 = Get-FocusInfo
        if (-not $fPre30 -or -not [BkBcsUi]::IsChild($w2, $fPre30.Handle)) {
          $mdiW2b = [BkBcsUi]::GetParent($w2)
          if (Test-Handle $mdiW2b) { [void][BkBcsUi]::SendMessage($mdiW2b, 0x0222, $w2, [IntPtr]::Zero); Wait-Pump 150 }
        }
        if ([BkBcsUi]::GetForegroundWindow() -ne $mainH) { $null = Front-Win $mainH; Wait-Pump 150 }
        $null = Mark-OwnInput 1500
        [void][BkBcsUi]::PostMessage($btn1030, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
        $d30Open = Wait-Until -TimeoutMs 5000 -Why "1030 bulk cow picker" -Condition {
          foreach ($cand30 in @(Get-NoaTopWindows $p)) {
            if (Test-Handle ([BkBcsUi]::FindChildById($cand30, 1002))) { $script:__bk_foundD30 = $cand30; return $true }
          }
          return $false
        }
        if ($d30Open) {
          $d30 = [IntPtr]$script:__bk_foundD30
          $null = Wait-Until -TimeoutMs 2500 -Why "1030 edit focus" -Condition {
            $ft = Get-FocusInfo
            ($ft -and $ft.Id -eq 10 -and $ft.ParentId -eq 1001 -and [BkBcsUi]::IsChild($d30, $ft.Handle))
          }
          Wait-Pump 150
          $f30 = Get-FocusInfo
          if ($f30 -and $f30.Id -eq 10 -and $f30.ParentId -eq 1001) {
            foreach ($br in $batch) {
              $wantCow30 = [string]$br.cow_number
              $f30Cell = Get-FocusInfo
              if (-not $f30Cell -or $f30Cell.Id -ne 10 -or $f30Cell.ParentId -ne 1001 -or (-not [BkBcsUi]::IsChild($d30, $f30Cell.Handle))) {
                throw "Bulk 1030 lost focus before cow=$wantCow30 (id=$($f30Cell.Id) par=$($f30Cell.ParentId))"
              }
              $null = Set-BcsEditViaPaste $f30Cell.Handle $wantCow30 $true $d30
              Send "{TAB}" 65
            }
            $bPick30 = [BkBcsUi]::FindChildById($d30, 1002)
            if (-not (Test-Handle $bPick30)) { $bPick30 = [BkBcsUi]::FindButton($d30, $T_BAHAR) }
            if (Test-Handle $bPick30) {
              if ([BkBcsUi]::GetForegroundWindow() -ne $d30) { $null = Front-Win $d30; Wait-Pump 120 }
              $null = Mark-OwnInput 1500
              [void][BkBcsUi]::PostMessage($bPick30, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
              $bulkSw = [Diagnostics.Stopwatch]::StartNew()
              $noDlgSw = [Diagnostics.Stopwatch]::StartNew()
              $zeroDlgStreak = 0
              $bulkSettled = $false
              $bulkFallback = $false
              $sawReject1924 = $false
              while ($bulkSw.ElapsedMilliseconds -lt 45000) {
                Wait-Pump 80
                $dlgs30 = @(Get-NoaTopWindows $p)
                if ($dlgs30.Count -eq 0) {
                  $fSettled = Get-FocusInfo
                  if ($fSettled -and $fSettled.Id -eq 11 -and $fSettled.ParentId -eq 1006 -and [BkBcsUi]::IsChild($w2, $fSettled.Handle)) {
                    $zeroDlgStreak++
                    if ($zeroDlgStreak -ge 3) { $bulkSettled = $true; break }
                  } else {
                    $zeroDlgStreak = 0
                    if ($noDlgSw.ElapsedMilliseconds -gt 4500) {
                      Write-BkLog ("Bulk 1030 closed with focus id=$($fSettled.Id) par=$($fSettled.ParentId) inW2=$(if($fSettled){[BkBcsUi]::IsChild($w2,$fSettled.Handle)}else{$false}) - falling back cleanly to 1019")
                      $null = Save-Diag ("bcs_1030_nosettle_" + $batch[0].cow_number)
                      $sawReject1924 = $true
                      $bulkSettled = $true
                      break
                    }
                  }
                  continue
                }
                $zeroDlgStreak = 0
                $hasD30 = ($dlgs30 -contains $d30)
                $otherDlgs = @($dlgs30 | Where-Object { $_ -ne $d30 })
                if ($otherDlgs.Count -gt 0) {
                  $od = $otherDlgs[0]
                  $ot = Get-NoaTitle $od
                  if ($ot -match 'BKR1923|BKR1924') {
                    $noDlgSw.Restart()
                    if ($ot -match 'BKR1924') { $sawReject1924 = $true }
                    Log ("Bulk 1030 criteria warning ($ot) - confirming OK")
                    $bOk30 = [BkBcsUi]::FindChildById($od, 1018)
                    if (-not (Test-Handle $bOk30)) { $bOk30 = [BkBcsUi]::FindButton($od, $T_ISHUR) }
                    if (Test-Handle $bOk30) { [void][BkBcsUi]::PostMessage($bOk30, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
                    else { [void][BkBcsUi]::PostMessage($od, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
                    Wait-Pump 80
                    continue
                  }
                  Log ("Bulk 1030 dialog (hasD30=$hasD30 title=$ot) - closing and falling back to 1019")
                  $null = Save-Diag ("bcs_1030_fallback_" + $batch[0].cow_number)
                  foreach ($dd in $otherDlgs) {
                    $bOkF = [BkBcsUi]::FindChildById($dd, 1018)
                    if (-not (Test-Handle $bOkF)) { $bOkF = [BkBcsUi]::FindButton($dd, $T_ISHUR) }
                    if (-not (Test-Handle $bOkF)) { $bOkF = [BkBcsUi]::FindButton($dd, $T_LO) }
                    if (Test-Handle $bOkF) { [void][BkBcsUi]::PostMessage($bOkF, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 200 }
                    else { [void][BkBcsUi]::PostMessage($dd, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 200 }
                  }
                  $bulkFallback = $true
                } elseif ($noDlgSw.ElapsedMilliseconds -gt 4500) {
                  Log "Bulk 1030 dialog stayed open >4s - closing and falling back to 1019"
                  $null = Save-Diag ("bcs_1030_stuck_" + $batch[0].cow_number)
                  $bulkFallback = $true
                }
                if ($bulkFallback) {
                  if ($dlgs30 -contains $d30) {
                    $bClose30 = [BkBcsUi]::FindChildById($d30, 1003)
                    if (Test-Handle $bClose30) { [void][BkBcsUi]::PostMessage($bClose30, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
                    else { [void][BkBcsUi]::PostMessage($d30, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
                    $null = Wait-Until -TimeoutMs 3000 -Why "close 1030 dialog" -Condition { (Get-NoaTopWindows $p).Count -eq 0 }
                  }
                  break
                }
              }
              if (-not $bulkSettled -and -not $bulkFallback) {
                $null = Save-Diag ("bcs_1030_nosettle_" + $batch[0].cow_number)
                throw "Bulk 1030 did not settle onto W2 דרוג (id=11) within 25s"
              }
              if ($bulkSettled -and $sawReject1924) {
                Log "Bulk 1030 had BKR1924 (rejected cow(s)) - discarding dirty W2 via Close-NoaWindows and falling back to per-cow 1019"
                $null = Close-NoaWindows $p -DiscardUnsaved
                if (-not (Assert-NoaZeroWindows $p)) { throw "Could not discard dirty W2 after BKR1924" }
                $null = Front-Win $mainH
                $null = Mark-OwnInput 2000
                [void][BkBcsUi]::PostMessage($mainH, 0x0111, [IntPtr]10031, [IntPtr]::Zero)
                $w1Re = Wait-Until -TimeoutMs 10000 -Why "reopen 10031 after BKR1924 discard" -Condition { (Get-NoaInnerList $p).Count -ge 1 }
                if (-not $w1Re) { throw "NOA 10031 did not reopen after BKR1924 discard" }
                $w1 = [IntPtr](@(Get-NoaInnerList $p)[0])
                Wait-Pump 300
                $w1Grid = [BkBcsUi]::FindChildById($w1, 1006)
                $w1H10  = if (Test-Handle $w1Grid) { [BkBcsUi]::FindChildById($w1Grid, 10) } else { [IntPtr]::Zero }
                $w1H12  = if (Test-Handle $w1Grid) { [BkBcsUi]::FindChildById($w1Grid, 12) } else { [IntPtr]::Zero }
                $w1H13  = if (Test-Handle $w1Grid) { [BkBcsUi]::FindChildById($w1Grid, 13) } else { [IntPtr]::Zero }
                $btn1016 = [BkBcsUi]::FindChildById($w1, 1016)
                $w2 = Open-W2ForDate $p $mainH $w1 $w1Grid $w1H13 $w1H10 $btn1016 $targetCompact $targetSlash
                $btn1019 = [BkBcsUi]::FindChildById($w2, 1019)
                $btn1030 = [BkBcsUi]::FindChildById($w2, 1030)
                $pbdw1006 = [BkBcsUi]::FindChildById($w2, 1006)
                if (-not (Test-Handle $btn1019) -or -not (Test-Handle $pbdw1006)) { throw "Missing W2 controls after BKR1924 reopen" }
                $gridRect = [BkBcsUi]::RectOf($pbdw1006)
                $scoreColX = [Math]::Max(20, [int][Math]::Round(($gridRect.R - $gridRect.L) * 0.17))
                $bulkSettled = $false
                $bulkFallback = $true
              }
              if ($bulkSettled) {
                for ($idx = $batch.Count - 1; $idx -ge 0; $idx--) {
                  $br = $batch[$idx]
                  $bcow = [string]$br.cow_number
                  $bscore = [string]$br.bcs_score
                  $rowPos = $offset + ($batch.Count - $idx)
                  Set-Stage $rowPos $grpRows.Count ("BCS " + $bcow + " -> " + $bscore)
                  $null = Wait-Until -TimeoutMs 500 -Why "bulk 1030 reverse cell settle" -Condition {
                    $ftB = Get-FocusInfo
                    ($ftB -and $ftB.Id -eq 11 -and $ftB.ParentId -eq 1006 -and [BkBcsUi]::IsChild($w2, $ftB.Handle))
                  }
                  $focB = Get-FocusInfo
                  $cellTxt = if ($focB -and (Test-Handle $focB.Handle)) { ([BkField]::WmText($focB.Handle)).Trim() } else { "" }
                  if (-not $focB -or $focB.Id -ne 11 -or $focB.ParentId -ne 1006 -or $cellTxt -ne '0') {
                    $null = Save-Diag ("bcs_1030_badcell_" + $bcow)
                    throw ("Bulk 1030 reverse cell mismatch cow=$bcow idx=$idx (id=$($focB.Id) par=$($focB.ParentId) txt='$cellTxt' want id=11 txt='0')")
                  }
                  $null = Set-BcsEditViaPaste $focB.Handle $bscore $false $w2
                  Wait-Pump 35
                  if ($idx -gt 0) { Send "+{TAB}" 85 }
                  else { Send "{TAB}" 95 }
                  $scoreErrB = Get-TopDlg $p
                  if ($scoreErrB -ne [IntPtr]::Zero) {
                    $sebTitle = Get-NoaTitle $scoreErrB
                    $null = Save-Diag ("bcs_score_err_" + $bcow)
                    throw ("Bulk 1030 score dialog on cow=$bcow score=${bscore}: $sebTitle")
                  }
                }
                $saveSentRows += $batch
                $didBulk = $true
              }
            }
          } else {
            Log ("Bulk 1030 initial focus unexpected (id=$($f30.Id) par=$($f30.ParentId)) - closing for 1019 fallback")
            $bClose30 = [BkBcsUi]::FindChildById($d30, 1003)
            if (Test-Handle $bClose30) { [void][BkBcsUi]::PostMessage($bClose30, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
            else { [void][BkBcsUi]::PostMessage($d30, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
            $null = Wait-Until -TimeoutMs 3000 -Why "close 1030 bad focus" -Condition { (Get-NoaTopWindows $p).Count -eq 0 }
          }
        }
      }

      if (-not $didBulk) {
        foreach ($r in $batch) {
          $rowPos++
          $cow = [string]$r.cow_number
          $scoreStr = [string]$r.bcs_score
          Set-Stage $rowPos $grpRows.Count ("BCS " + $cow + " -> " + $scoreStr)

          # Ensure W2 is MDI-active and dismiss any delayed info dialog (e.g. BKR9930) before opening 1019
          foreach ($dPre in @(Get-NoaTopWindows $p)) {
            $tPre = Get-NoaTitle $dPre
            Log ("Pre-1019 popup '$tPre' - dismissing")
            $bOkPre = [BkBcsUi]::FindChildById($dPre, 1018)
            if (-not (Test-Handle $bOkPre)) { $bOkPre = [BkBcsUi]::FindButton($dPre, $T_ISHUR) }
            if (Test-Handle $bOkPre) { [void][BkBcsUi]::PostMessage($bOkPre, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
            else { [void][BkBcsUi]::PostMessage($dPre, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
            Wait-Pump 180
          }
          $fBefore1019 = Get-FocusInfo
          if (-not $fBefore1019 -or -not [BkBcsUi]::IsChild($w2, $fBefore1019.Handle)) {
            $mdiW2 = [BkBcsUi]::GetParent($w2)
            if (Test-Handle $mdiW2) { [void][BkBcsUi]::SendMessage($mdiW2, 0x0222, $w2, [IntPtr]::Zero); Wait-Pump 150 }
          }

          # Open single-cow picker (1019 הוסף -> "בחירת בן בקר")
          # Never call Front-Win unconditionally on an already-active modal dialog: its ALT tap swallows the 1st typed digit!
          $null = Mark-OwnInput 1500
          [void][BkBcsUi]::PostMessage($btn1019, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
          $cDlg = [IntPtr]::Zero
          $cowDlgOpen = Wait-Until -TimeoutMs 5000 -Why "single cow dialog" -Condition {
            foreach ($candDlg in @(Get-NoaTopWindows $p)) {
              if (Test-Handle ([BkBcsUi]::FindChildById($candDlg, 1014))) { $script:__bk_foundCDlg = $candDlg; return $true }
              $tCand = Get-NoaTitle $candDlg
              if ($tCand -match 'BKR9930|GBL') {
                $bOkC = [BkBcsUi]::FindChildById($candDlg, 1018)
                if (-not (Test-Handle $bOkC)) { $bOkC = [BkBcsUi]::FindButton($candDlg, $T_ISHUR) }
                if (Test-Handle $bOkC) { [void][BkBcsUi]::PostMessage($bOkC, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
              }
            }
            return $false
          }
          if (-not $cowDlgOpen) { throw "Single-cow dialog (1019) did not open for cow $cow" }
          $cDlg = [IntPtr]$script:__bk_foundCDlg
          $null = Wait-Until -TimeoutMs 2500 -Why "single cow edit focus" -Condition {
            $ft = Get-FocusInfo
            ($ft -and $ft.Id -eq 10 -and [BkBcsUi]::IsChild($cDlg, $ft.Handle))
          }
          Wait-Pump 80
          $fPick0 = Get-FocusInfo
          if (-not $fPick0 -or -not [BkBcsUi]::IsChild($cDlg, $fPick0.Handle) -or $fPick0.Id -ne 10) {
            $dw1007 = [BkBcsUi]::FindChildById($cDlg, 1007)
            if (Test-Handle $dw1007) {
              $rDw = [BkBcsUi]::RectOf($dw1007)
              [BkBcsUi]::PostClickClient($dw1007, [Math]::Max(20, [int](($rDw.R - $rDw.L) * 0.45)), [Math]::Max(15, [int](($rDw.B - $rDw.T) * 0.65)))
              Wait-Pump 120
            }
            $fPick0 = Get-FocusInfo
          }
          if (-not $fPick0 -or -not [BkBcsUi]::IsChild($cDlg, $fPick0.Handle) -or $fPick0.Id -ne 10) {
            throw ("Picker Edit focus (10) not ready for cow $cow (got id=$($fPick0.Id))")
          }
          $null = Set-BcsEditViaPaste $fPick0.Handle $cow $true $cDlg
          $fPicker = Get-FocusInfo
          if (-not $fPicker -or -not [BkBcsUi]::IsChild($cDlg, $fPicker.Handle) -or $fPicker.Id -ne 10 -or $fPicker.Digits -ne $cow) {
            $null = Save-Diag ("bcs_picker_badtxt_" + $cow)
            [void][BkBcsUi]::PostMessage($cDlg, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
            $null = Wait-Until -TimeoutMs 3000 -Why "close bad 1019 picker" -Condition { (Get-NoaTopWindows $p).Count -eq 0 }
            throw ("Cow picker 1019 text mismatch for $cow (got '$($fPicker.Digits)' id=$($fPicker.Id))")
          }
          $btnPick = [BkBcsUi]::FindChildById($cDlg, 1014)
          if (-not (Test-Handle $btnPick)) { $btnPick = [BkBcsUi]::FindButton($cDlg, $T_BAHAR) }
          if (-not (Test-Handle $btnPick)) { throw "Pick button (1014/בחר) not found in cow dialog" }
          $null = Mark-OwnInput 1500
          [void][BkBcsUi]::PostMessage($btnPick, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)

          $pickerDone = Wait-Until -TimeoutMs 4000 -Why "cow picker result" -Condition {
            $dlgs = @(Get-NoaTopWindows $p)
            ($dlgs.Count -eq 0) -or ($dlgs.Count -ge 2) -or ($dlgs[0] -ne $cDlg)
          }
          Wait-Pump 250

          $dlgsNow = @(Get-NoaTopWindows $p)
          if ($dlgsNow.Count -gt 0) {
            $errDlg = @($dlgsNow | Where-Object { $_ -ne $cDlg }) | Select-Object -First 1
            if (-not $errDlg) { $errDlg = $dlgsNow[0] }
            $etitle = Get-NoaTitle $errDlg
            $hasPickerStill = ($dlgsNow -contains $cDlg)
            $isCriteriaWarn = (-not $hasPickerStill) -and ($dlgsNow.Count -eq 1) -and ($etitle -match 'BKR1923')

            if ($isCriteriaWarn) {
              Log ("Cow $cow criteria warning ($etitle) - confirming OK and continuing to enter BCS score $scoreStr")
              $bOk = [BkBcsUi]::FindChildById($errDlg, 1018)
              if (-not (Test-Handle $bOk)) { $bOk = [BkBcsUi]::FindButton($errDlg, $T_ISHUR) }
              if (Test-Handle $bOk) { [void][BkBcsUi]::PostMessage($bOk, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
              else { [void][BkBcsUi]::PostMessage($errDlg, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
              $null = Wait-Until -TimeoutMs 3000 -Why "close BKR1923 warning" -Condition { (Get-NoaTopWindows $p).Count -eq 0 }
              Wait-Pump 180
            } elseif ($etitle -match 'BKR1924') {
              Log ("Cow $cow skipped ($etitle - score date before calving date)")
              foreach ($d in $dlgsNow) {
                $bOk = [BkBcsUi]::FindChildById($d, 1018)
                if (-not (Test-Handle $bOk)) { $bOk = [BkBcsUi]::FindButton($d, $T_ISHUR) }
                if (-not (Test-Handle $bOk)) { $bOk = [BkBcsUi]::FindButton($d, $T_LO) }
                if (Test-Handle $bOk) { [void][BkBcsUi]::PostMessage($bOk, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 160 }
                else { [void][BkBcsUi]::PostMessage($d, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 160 }
              }
              $null = Send-BcsReport $r "duplicate_skipped" ("NOA skipped BKR1924: " + $etitle)
              [void]$processed.Add($r.outbox_id)
              continue
            } else {
              $null = Save-Diag ("bcs_cow_err_" + $cow)
              Log ("Cow $cow picker dialog: $etitle")
              foreach ($d in $dlgsNow) {
                $bOk = [BkBcsUi]::FindChildById($d, 1018)
                if (-not (Test-Handle $bOk)) { $bOk = [BkBcsUi]::FindButton($d, $T_ISHUR) }
                if (-not (Test-Handle $bOk)) { $bOk = [BkBcsUi]::FindButton($d, $T_LO) }
                if (Test-Handle $bOk) { [void][BkBcsUi]::PostMessage($bOk, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 200 }
                else { [void][BkBcsUi]::PostMessage($d, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 200 }
              }
              $null = Send-BcsReport $r "failed" ("cow picker dialog: " + $etitle)
              [void]$processed.Add($r.outbox_id)
              continue
            }
          }

          # Ensure focus is on W2's דרוג column (Edit id=11 inside W2's pbdw 1006, confirming any late BKR1923!)
          $null = Wait-Until -TimeoutMs 1500 -Why "W2 score cell focus ($cow)" -Condition {
            foreach ($dLate in @(Get-NoaTopWindows $p)) {
              $tLate = Get-NoaTitle $dLate
              if ($tLate -match 'BKR1923|BKR9930') {
                Log ("Cow $cow late dialog ($tLate) - confirming OK")
                $bOkL = [BkBcsUi]::FindChildById($dLate, 1018)
                if (-not (Test-Handle $bOkL)) { $bOkL = [BkBcsUi]::FindButton($dLate, $T_ISHUR) }
                if (Test-Handle $bOkL) { [void][BkBcsUi]::PostMessage($bOkL, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) }
                else { [void][BkBcsUi]::PostMessage($dLate, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) }
                Wait-Pump 150
              }
            }
            $ftW2 = Get-FocusInfo
            ($ftW2 -and [BkBcsUi]::IsChild($w2, $ftW2.Handle) -and $ftW2.Id -eq 11 -and $ftW2.ParentId -eq 1006)
          }
          $focScore = Get-FocusInfo
          if (-not $focScore -or -not [BkBcsUi]::IsChild($w2, $focScore.Handle) -or $focScore.Id -ne 11 -or $focScore.ParentId -ne 1006) {
            if ($focScore -and [BkBcsUi]::IsChild($w2, $focScore.Handle)) {
              Send "{TAB}" 180
              $focScore = Get-FocusInfo
            }
          }
          if (-not $focScore -or -not [BkBcsUi]::IsChild($w2, $focScore.Handle) -or $focScore.Id -ne 11 -or $focScore.ParentId -ne 1006) {
            $null = Save-Diag ("bcs_nofocus_" + $cow)
            throw ("Could not focus W2 דרוג (id=11) for cow $cow (got id=$($focScore.Id) par=$($focScore.ParentId))")
          }
          $cur1019Txt = ([BkField]::WmText($focScore.Handle)).Trim()
          if ($cur1019Txt -ne '0') {
            $null = Save-Diag ("bcs_badcell1019_" + $cow)
            throw ("1019 cell safety guard cow=$cow (txt='$cur1019Txt' want '0')")
          }
          $null = Set-BcsEditViaPaste $focScore.Handle $scoreStr $false $w2
          Wait-Pump 40
          Send "{TAB}" 110

          $scoreErrDlg = Get-TopDlg $p
          if ($scoreErrDlg -ne [IntPtr]::Zero) {
            $setitle = Get-NoaTitle $scoreErrDlg
            $null = Save-Diag ("bcs_score_err_" + $cow)
            $bOk2 = [BkBcsUi]::FindChildById($scoreErrDlg, 1018)
            if (-not (Test-Handle $bOk2)) { $bOk2 = [BkBcsUi]::FindButton($scoreErrDlg, $T_ISHUR) }
            if (Test-Handle $bOk2) { [void][BkBcsUi]::PostMessage($bOk2, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero); Wait-Pump 200 }
            $null = Send-BcsReport $r "failed" ("score dialog: " + $setitle)
            [void]$processed.Add($r.outbox_id)
            if ($TestOne) { $null = Close-NoaWindows $p; break }
            continue
          }

          if ($TestOne) {
            $null = Save-Diag ("bcs_testone_" + $cow)
            Log "TestOne: entered cow=$cow score=$scoreStr cleanly, stopping before Ctrl+S"
            $null = Close-NoaWindows $p
            $null = Send-BcsReport $r "prepared_no_save" "TestOne verified without save"
            [void]$processed.Add($r.outbox_id)
            break
          }
          $saveSentRows += $r
        }
      }

      if ($TestOne -or $exitCode -ne 0) { break }

      # Flush after every non-empty batch so $saveSentRows is always empty before any next 1030 BKR1924 discard!
      if ($saveSentRows.Count -gt 0 -and ($offset + $batch.Count) -lt $grpRows.Count) {
        Log ("Checkpoint flush: saving " + $saveSentRows.Count + " rows at $($offset + $batch.Count)/$($grpRows.Count)")
        $saveRc = Save-W2ChunkAndVerify $p $mainH $w2 $saveSentRows $processed
        $saveSentRows = @()
        if ($saveRc -ne 0) { $exitCode = $saveRc; break }
        $w2 = Open-W2ForDate $p $mainH $w1 $w1Grid $w1H13 $w1H10 $btn1016 $targetCompact $targetSlash
        $btn1019 = [BkBcsUi]::FindChildById($w2, 1019)
        $btn1030 = [BkBcsUi]::FindChildById($w2, 1030)
        $pbdw1006 = [BkBcsUi]::FindChildById($w2, 1006)
        if (-not (Test-Handle $btn1019) -or -not (Test-Handle $pbdw1006)) { throw "Missing W2 controls after checkpoint reopen" }
        $gridRect = [BkBcsUi]::RectOf($pbdw1006)
        $scoreColX = [Math]::Max(20, [int][Math]::Round(($gridRect.R - $gridRect.L) * 0.17))
      }
    }

    if ($TestOne) { break }
    if ($exitCode -ne 0) { break }

    if ($saveSentRows.Count -gt 0) {
      $saveRcFinal = Save-W2ChunkAndVerify $p $mainH $w2 $saveSentRows $processed
      $saveSentRows = @()
      if ($saveRcFinal -ne 0) { $exitCode = $saveRcFinal; break }
    }
    $null = Close-NoaWindows $p
  }
} catch {
  Log ("STOPPED: " + $_.Exception.Message)
  if ($exitCode -eq 0) { $exitCode = 1 }
  # Do NOT mark unsaved $saveSentRows as save_attempted (Save-W2ChunkAndVerify handles its own errors);
  # let finally release all uncommitted rows as prepared_no_save -> pending so recovery retries them cleanly.
} finally {
  $remRows = @($rows | Where-Object { -not $processed.Contains($_.outbox_id) })
  if ($remRows.Count -gt 0) {
    Send-BcsReportBatch $remRows "prepared_no_save" "run ended before completing row"
  }
  try { Release-StuckKeys } catch {}
  try { Hide-Banner } catch {}
  Exit-BakaiRobotLock
}
exit $exitCode
