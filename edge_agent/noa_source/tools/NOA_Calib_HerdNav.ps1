# NOA_Calib_HerdNav.ps1 - single, focused CALIBRATION probe for the herd-data screen navigation.
# Farm: Avidan 155100 / AVIDAN-AFI. Written 09/12/2026 for task prepare_avidan_navigation
# (goal herd-export-parity-1209).
#
# WHAT THIS IS: a probe, not an export robot. It never exports, never saves, never types and never
# presses a key. It reads window handles, window titles and the NOA menu, and - only with -Invoke -
# POSTS one WM_COMMAND message (a message, not a keystroke: it cannot reach any other application).
#
# WHY: the herd-data screen is not one of the NOA reports (the 135-report index of 22/11/2026 has no
# such report), so the reports-list route cannot open it. The one fact that is missing before the
# navigation stage in NOA_Export_AllEvents_v23.v65.ps1 can be trusted is the menu command that opens
# the screen on this farm. This probe measures exactly that one fact.
#
# ACCEPTANCE (one line, printed and written to the report):
#   HERDNAV_RESULT=ALREADY_OPEN          the herd screen is already on display (exact title match)
#   HERDNAV_RESULT=MENU_ID id=<n>        posting that menu command opened it within 10 s
#   HERDNAV_RESULT=MENU_WINDOW_CONTROL id=<n> class=<c>   a control in the main-menu window opened it
#   HERDNAV_RESULT=NOT_FOUND             none of the above - the full inventory below is the next input
# Exit codes: 0 accepted result, 5 NOT_FOUND, 8 wrong farm, 1 NOA not running, 7 bad arguments.
param(
  [switch]$Invoke,                       # post the herd menu command and measure the result
  [switch]$OpenMainMenu,                 # additionally open the NOA main-menu window and dump it
  [string]$OutDir = 'C:\AIShare\NOAShare\_robot_test'
)
$ErrorActionPreference = 'Continue'
$stamp = (Get-Date).ToString('yyyyMMdd_HHmmss')
New-Item -ItemType Directory -Force $OutDir | Out-Null
$report = Join-Path $OutDir ('herdnav_calib_' + $stamp + '.txt')
$H = { param($codes) ([char[]]$codes -join '') }
$herdTitle  = & $H @(0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05E0,0x05EA,0x05D5,0x05E0,0x05D9,0x05DD,0x0020,0x05D5,0x05D8,0x05D9,0x05E4,0x05D5,0x05DC,0x0020,0x05D1,0x05D1,0x05E0,0x05D9,0x0020,0x05D1,0x05E7,0x05E8)
$mainMenu   = & $H @(0x05EA,0x05E4,0x05E8,0x05D9,0x05D8,0x0020,0x05E8,0x05D0,0x05E9,0x05D9)
$mainMenuS  = & $H @(0x05EA,0x05E4,0x05E8,0x05D9,0x05D8)
function Out($m){ $line = [string]$m; $line | Add-Content -LiteralPath $report -Encoding UTF8; Write-Host $line }
function HexOf($s){ if(-not $s){ return '' }; return ((($s.ToCharArray()) | ForEach-Object { '{0:X4}' -f [int]$_ }) -join ' ') }

Out ('=== herd-nav calibration ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ===')
Out ('COMPUTERNAME=' + $env:COMPUTERNAME + ' user=' + $env:USERNAME)
Out ('herd title     = ' + $herdTitle + '   HEX: ' + (HexOf $herdTitle))
Out ('main menu label= ' + $mainMenu + '   HEX: ' + (HexOf $mainMenu))

# ---------- farm identity (read-only; the same guard every robot uses) ----------
$guard = @('C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1')
if($env:OneDrive){ $guard += (Join-Path (Join-Path $env:OneDrive 'AIShare\AutoCopy') 'Bakai_FarmGuard.ps1') }
if($PSScriptRoot){ $guard += (Join-Path $PSScriptRoot 'Bakai_FarmGuard.ps1') }
$guardPath = $guard | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if(-not $guardPath){ Out 'FARM GUARD: Bakai_FarmGuard.ps1 not found - refusing to touch NOA (exit 8)'; exit 8 }
. $guardPath
Assert-BakaiFarm -Quiet
Out 'farm identity: OK (guard passed)'

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class HN {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L,T,R,B; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct MENUITEMINFO {
    public uint cbSize; public uint fMask; public uint fType; public uint fState; public uint wID;
    public IntPtr hSubMenu; public IntPtr hbmpChecked; public IntPtr hbmpUnchecked; public IntPtr dwItemData;
    public IntPtr dwTypeData; public uint cch; public IntPtr hbmpItem;
  }
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetSubMenu(IntPtr m, int pos);
  [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr m);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuStringW(IntPtr m, uint item, StringBuilder s, int n, uint flag);
  [DllImport("user32.dll")] public static extern bool GetMenuItemInfoW(IntPtr m, uint item, bool byPos, ref MENUITEMINFO info);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
  public static string Cls(IntPtr h){ var sb=new StringBuilder(64); GetClassNameW(h,sb,64); return sb.ToString(); }
  public static string Txt(IntPtr h){ var sb=new StringBuilder(512); GetWindowTextW(h,sb,512); return sb.ToString(); }
  public static string Rect(IntPtr h){ RECT r; if(!GetWindowRect(h,out r)) return '?'; return r.L + ',' + r.T + ' ' + (r.R-r.L) + 'x' + (r.B-r.T); }
  public static List<IntPtr> Kids(IntPtr root){
    var o = new List<IntPtr>();
    EnumChildWindows(root, delegate(IntPtr h, IntPtr l){ o.Add(h); return true; }, IntPtr.Zero);
    return o;
  }
  public static List<IntPtr> Tops(uint pid){
    var o = new List<IntPtr>();
    EnumWindows(delegate(IntPtr h, IntPtr l){ uint p; GetWindowThreadProcessId(h, out p); if(p == pid && IsWindowVisible(h)) o.Add(h); return true; }, IntPtr.Zero);
    return o;
  }
  public static uint IdOf(IntPtr m, int pos){
    MENUITEMINFO mii = new MENUITEMINFO();
    mii.cbSize = (uint)Marshal.SizeOf(typeof(MENUITEMINFO));
    mii.fMask = 0x2;
    if(GetMenuItemInfoW(m, (uint)pos, true, ref mii)) return mii.wID;
    return 0;
  }
  public static string Label(IntPtr m, int pos){
    var sb = new StringBuilder(512);
    GetMenuStringW(m, (uint)pos, sb, 512, 0x400);
    return sb.ToString();
  }
  public static List<string> Items(IntPtr frame){
    var o = new List<string>();
    IntPtr bar = GetMenu(frame);
    if(bar == IntPtr.Zero){ o.Add('0|NO-WIN32-MENU|bar'); return o; }
    int n = GetMenuItemCount(bar);
    for(int i=0; i<n; i++){
      IntPtr sub = GetSubMenu(bar, i);
      if(sub == IntPtr.Zero){ o.Add('0|' + Label(bar,i) + '|bar' + i); continue; }
      int m = GetMenuItemCount(sub);
      for(int j=0; j<m; j++){ o.Add(IdOf(sub,j).ToString() + '|' + Label(sub,j) + '|bar' + i + '/item' + j); }
    }
    return o;
  }
}
"@

# ---------- the same title normaliser the robot uses (v64 Get-NoaExactReportTitle) ----------
function Get-ExactTitle([string]$Entry){
  $t = [string]$Entry
  if($t -like '*|*'){ $t = $t.Substring($t.LastIndexOf('|')+1) }
  $t = $t.Trim()
  $t = [regex]::Replace($t, '\s*-\s*\d{1,2}/\d{1,2}/\d{4}(\s+.{1,4}\s+\d{1,2}/\d{1,2}/\d{4})?\s*$', '')
  $t = [regex]::Replace($t, '\s+', ' ').Trim()
  return $t
}
function Save-Shot($tag){
  try {
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $b.Width,$b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
    $f = Join-Path $OutDir ('herdnav_calib_' + $stamp + '_' + $tag + '.png')
    $bmp.Save($f, [System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
    Out ('SHOT ' + $f)
  } catch { Out ('SHOT failed: ' + $_.Exception.Message) }
}

$proc = Get-Process -Name noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if(-not $proc){ Out 'NOA is not running - nothing to calibrate (exit 1)'; exit 1 }
$frame = [IntPtr]$proc.MainWindowHandle
Out ('NOA pid=' + $proc.Id + ' frame=' + $frame.ToInt64() + ' class=' + [HN]::Cls($frame) + ' title=' + [HN]::Txt($frame) + ' HEX: ' + (HexOf ([HN]::Txt($frame))))
Out ('foreground=' + [HN]::GetForegroundWindow().ToInt64() + ' (frame is foreground: ' + ([HN]::GetForegroundWindow() -eq $frame) + ')')

function Dump-Screen($why){
  Out ('--- SCREEN DUMP: ' + $why + ' ---')
  $n = 0
  foreach($h in @([HN]::Kids($frame))){
    $c = [HN]::Cls($h)
    if(-not $c.StartsWith('FNWND')){ continue }
    $n++
    $tx = [HN]::Txt($h)
    Out ('  FNWND hwnd=' + $h.ToInt64() + ' vis=' + [HN]::IsWindowVisible($h) + ' ' + [HN]::Rect($h) + ' title=[' + $tx + '] HEX: ' + (HexOf $tx) + ' exact=' + ((Get-ExactTitle ('x|' + $tx)) -eq $herdTitle))
  }
  Out ('  FNWND windows: ' + $n)
  $g = 0
  foreach($h in @([HN]::Kids($frame))){
    if(-not [HN]::Cls($h).StartsWith('pbdw')){ continue }
    $g++
    Out ('  pbdw hwnd=' + $h.ToInt64() + ' vis=' + [HN]::IsWindowVisible($h) + ' ' + [HN]::Rect($h))
  }
  Out ('  pbdw grids: ' + $g)
}
function Get-HerdHits {
  $o = @()
  foreach($h in @([HN]::Kids($frame))){
    $c = [HN]::Cls($h)
    if(-not $c.StartsWith('FNWND')){ continue }
    $tx = [HN]::Txt($h)
    if((Get-ExactTitle ('x|' + $tx)) -eq $herdTitle){ $o += [pscustomobject]@{ Hwnd=$h; Title=$tx } }
  }
  return $o
}
function Wait-Herd([int]$seconds){
  $end = (Get-Date).AddSeconds($seconds)
  while((Get-Date) -lt $end){
    $hits = @(Get-HerdHits)
    if($hits.Count -gt 0){ return $hits }
    Start-Sleep -Milliseconds 500
  }
  return @(Get-HerdHits)
}

Dump-Screen 'before'
Save-Shot 'before'
$items = @([HN]::Items($frame))
Out ('--- MENU INVENTORY (' + $items.Count + ' entries) ---')
foreach($it in $items){
  $p = $it -split '\|', 3
  $lb = if($p.Count -ge 2){ $p[1] } else { '' }
  Out ('  id=' + $p[0] + ' path=' + $(if($p.Count -ge 3){$p[2]}else{''}) + ' label=[' + $lb + '] HEX: ' + (HexOf $lb))
}

$result = 'NOT_FOUND'
$hits = @(Get-HerdHits)
if($hits.Count -gt 0){
  $result = 'ALREADY_OPEN'
  Out ('the herd screen is already on display: hwnd=' + $hits[0].Hwnd.ToInt64() + ' title=[' + $hits[0].Title + ']')
} elseif($Invoke){
  # same pure decision as the robot: exact label, else a SINGLE label starting with the first two words
  $words = @($herdTitle -split ' ')
  $two = ($words[0..1] -join ' ')
  $exact = @(); $prefix = @()
  foreach($it in $items){
    $p = $it -split '\|', 3
    if($p.Count -lt 2){ continue }
    $id = 0
    if(-not [int]::TryParse($p[0], [ref]$id)){ continue }
    if($id -le 0){ continue }
    $lb = ($p[1] -replace '&', '').Trim()
    if($lb -eq $herdTitle){ $exact += $id }
    elseif($lb.StartsWith($two)){ $prefix += $id }
  }
  Out ('menu candidates: exact=' + ($exact -join ',') + ' prefix=' + ($prefix -join ','))
  $id = 0
  if($exact.Count -eq 1){ $id = $exact[0]; Out 'chosen by exact label' }
  elseif($exact.Count -eq 0 -and $prefix.Count -eq 1){ $id = $prefix[0]; Out 'chosen by unique first-two-words prefix' }
  if($id -gt 0){
    Out ('posting WM_COMMAND id=' + $id + ' to frame')
    [void][HN]::PostMessage($frame, 0x0111, [IntPtr][int]$id, [IntPtr]::Zero)
    $hits = @(Wait-Herd 10)
    Dump-Screen ('after WM_COMMAND id=' + $id)
    if($hits.Count -gt 0){ $result = ('MENU_ID id=' + $id); Save-Shot 'after_menu_id' }
  } else {
    Out 'no unique menu command - nothing was posted'
  }
  if($result -eq 'NOT_FOUND' -and $OpenMainMenu){
    # fall back to the main-menu window: open it and look for a control carrying the herd label
    $mmId = 0
    foreach($it in $items){
      $p = $it -split '\|', 3
      if($p.Count -lt 2){ continue }
      $id = 0
      if(-not [int]::TryParse($p[0], [ref]$id)){ continue }
      $lb = ($p[1] -replace '&', '').Trim()
      if($id -gt 0 -and ($lb -eq $mainMenu -or $lb -eq $mainMenuS)){ $mmId = $id; break }
    }
    Out ('main-menu command id=' + $mmId)
    if($mmId -gt 0){
      [void][HN]::PostMessage($frame, 0x0111, [IntPtr][int]$mmId, [IntPtr]::Zero)
      Start-Sleep -Seconds 3
      Dump-Screen 'main menu opened'
      Save-Shot 'main_menu'
      $before = @([HN]::Kids($frame))
      $ctrl = [IntPtr]::Zero; $ctrlCls = ''; $ctrlTxt = ''; $ctrlId = 0
      foreach($h in @([HN]::Kids($frame))){
        $c = [HN]::Cls($h)
        $tx = [HN]::Txt($h)
        if(-not $tx){ continue }
        $n = Get-ExactTitle ('x|' + $tx)
        $lb = ($n -replace '&','').Trim()
        if($lb -eq $herdTitle -or $lb.StartsWith($two)){
          $ctrl = $h; $ctrlCls = $c; $ctrlTxt = $tx; $ctrlId = [HN]::GetDlgCtrlID($h)
          Out ('candidate control: class=' + $c + ' id=' + $ctrlId + ' title=[' + $tx + '] HEX: ' + (HexOf $tx))
          if($lb -eq $herdTitle){ break }
        }
      }
      if($ctrl -ne [IntPtr]::Zero){
        Out ('clicking control (BM_CLICK message) class=' + $ctrlCls + ' id=' + $ctrlId)
        [void][HN]::PostMessage($ctrl, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)
        $hits = @(Wait-Herd 10)
        Dump-Screen 'after control click'
        if($hits.Count -gt 0){ $result = ('MENU_WINDOW_CONTROL id=' + $ctrlId + ' class=' + $ctrlCls); Save-Shot 'after_control' }
      } else {
        Out 'no control in the main-menu window carries the herd label'
      }
    }
  }
} else {
  Out 'no -Invoke: nothing was posted (inventory only)'
}

Out ''
Out ('HERDNAV_RESULT=' + $result)
Out ('report: ' + $report)
if($result -eq 'NOT_FOUND'){ exit 5 }
exit 0
