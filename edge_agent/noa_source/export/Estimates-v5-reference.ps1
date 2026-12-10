param([switch]$NoBanner,[ValidateSet('cows','bulls','both')][string]$Only='both')
# combined build: NOA_ExportCore.ps1 v1.4 + NOA_Export_Estimates.ps1 v4.3
# NOA_ExportCore.ps1 - v1.0 (2026-11-15)
# Shared "full process" for EVERY NOA export: banner, run lock, focus validation, mouse-abort,
# Ctrl+E to open the export dialog (owner 15/11/2026), '' as the confirmation key, new-EXCEL
# detection, content validation, SaveAs into NOAShare and log upload.
# Any export script dot-sources this file and uses only its stages:
#   . "$PSScriptRoot\NOA_ExportCore.ps1"
#   Start-ExportSession -Version 'x' -Task ' ...'
#   Set-ExportStep 1 ' ' 60 ; Send-ExportKeys ... ; Wait-ExportWait 5
#   $dlg = Open-ExportDialog ; if(Confirm-ExportDialog) then Wait-ExportWorkbook 150 then Save-ExportWorkbook
#   Stop-ExportSession $rc

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class NXC1 {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr h, uint msg, IntPtr w, StringBuilder l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr h, int id, byte[] riid, [MarshalAs(UnmanagedType.IUnknown)] out object o);
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll", EntryPoint="GetWindowThreadProcessId")]
  public static extern uint ThreadOf(IntPtr h, IntPtr pidOut);
  public static List<IntPtr> Kids(IntPtr h){ var l=new List<IntPtr>(); EnumChildWindows(h,(c,p)=>{l.Add(c);return true;},IntPtr.Zero); return l; }
  public static List<IntPtr> Tops(uint pid){ var l=new List<IntPtr>(); EnumWindows((h,p)=>{uint id; GetWindowThreadProcessId(h,out id); if(id==pid) l.Add(h); return true;},IntPtr.Zero); return l; }
  public static void CtrlKey(byte vk){
    keybd_event(0x11,0x1D,0,UIntPtr.Zero); System.Threading.Thread.Sleep(90);
    keybd_event(vk,0,0,UIntPtr.Zero);      System.Threading.Thread.Sleep(90);
    keybd_event(vk,0,2,UIntPtr.Zero);      System.Threading.Thread.Sleep(90);
    keybd_event(0x11,0x1D,2,UIntPtr.Zero);
  }
  public static void AltTap(){
    keybd_event(0x12,0x38,0,UIntPtr.Zero); System.Threading.Thread.Sleep(70);
    keybd_event(0x12,0x38,2,UIntPtr.Zero);
  }
  public static void KeyTap(byte vk){
    keybd_event(vk,0,0,UIntPtr.Zero); System.Threading.Thread.Sleep(80);
    keybd_event(vk,0,2,UIntPtr.Zero);
  }
  public static IntPtr FindExcel7(IntPtr main){
    IntPtr r = IntPtr.Zero;
    EnumChildWindows(main,(h,l)=>{ var sb=new StringBuilder(64); GetClassNameW(h,sb,64); if(sb.ToString()=="EXCEL7"){ r=h; return false; } return true; }, IntPtr.Zero);
    return r;
  }
}
"@

# ---------------- text helpers (never put Hebrew literals in this file) ----------------
$script:H = { param($codes) ([char[]]$codes -join '') }
$script:T = @{
  Brand   = (& $script:H @(0x05D1,0x05E7,0x05D0,0x05D9))
  Warn    = (& $script:H @(0x05D0,0x05DC,0x0020,0x05EA,0x05D2,0x05E2,0x0020,0x05D1,0x05DE,0x05E7,0x05DC,0x05D3,0x05EA,0x0020,0x05D5,0x05D1,0x05DE,0x05E2,0x05DB,0x05DC,0x05D3,0x05EA))
  Soon    = (& $script:H @(0x05D4,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05DE,0x05EA,0x05D7,0x05D9,0x05DC,0x0020,0x05D1,0x05E2,0x05D5,0x05D3))
  Abort   = (& $script:H @(0x05D4,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05E0,0x05E2,0x05E6,0x05E8))
  Export  = (& $script:H @(0x05D9,0x05D9,0x05E6,0x05D5,0x05D0))
  Confirm = [string][char]0x05D0                     # aleph -> confirm
  Kaf     = [string][char]0x05E7                     # kaf -> File menu
  Tzadi   = [string][char]0x05E6                     # tzadi -> Export
}
$script:MOUSE_THRESHOLD_PX = 250
$script:ExportDir = 'C:\AIShare\NOAShare'
$script:LogFile   = ''
$script:Forms     = @()
$script:Lbl1      = $null
$script:Lbl2      = $null
$script:StepNo    = 0
$script:StepName  = ''
$script:Remain    = 0
$script:NoaPid    = 0
$script:NoaFrame  = [IntPtr]::Zero
$script:LockFile  = 'C:\AIShare\NOAShare\noa_export.lock'
$script:LastMouse = [System.Windows.Forms.Cursor]::Position
$script:FarmKey   = ''
$script:Session   = ''

. 'C:\AIShare\AutoCopy\NOA_RobotCore.ps1'
function Assert-BakaiFarm { Assert-Identity }

function ExportLog($m){
  $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m"
  Write-Host $line
  if($script:LogFile){ try { $line | Add-Content -LiteralPath $script:LogFile -Encoding UTF8 } catch {} }
  # heartbeat: the lock file's write time proves the run is alive
  try { if(Test-Path -LiteralPath $script:LockFile){ (Get-Item -LiteralPath $script:LockFile).LastWriteTime = Get-Date } } catch {}
}

# ---------------- banner ----------------
function Show-Banner($stepLeft){
  if(-not $script:Forms.Count){ return }
  $hdr = "$($script:T.Brand)  $($script:Session)  -  $($script:StepName)  -  $($script:T.Warn)"
  $sub = if($script:Remain -gt 0){ "step $($script:StepNo)  |  ~$([int]$script:Remain)s left  |  $([int]$stepLeft)s" } else { "step $($script:StepNo)" }
  foreach($f in $script:Forms){
    foreach($c in $f.Controls){
      if($c.Tag -eq 'h'){ $c.Text = $hdr } elseif($c.Tag -eq 's'){ $c.Text = $sub }
    }
  }
  try { [System.Windows.Forms.Application]::DoEvents() } catch {}
}
function Close-Banner { foreach($f in $script:Forms){ try { $f.Close(); $f.Dispose() } catch {} }; $script:Forms=@(); try { [System.Windows.Forms.Application]::DoEvents() } catch {} }

function Start-ExportSession {
  param([string]$Version,[string]$Task,[switch]$NoBanner,[switch]$SkipLock)
  $script:Session = $Version
  New-Item -ItemType Directory -Force $script:ExportDir | Out-Null
  New-Item -ItemType Directory -Force (Join-Path $script:ExportDir 'logs') | Out-Null
  $script:LogFile = Join-Path $script:ExportDir ("logs\noa_export_$(Get-Date -Format 'yyyyMMdd').log")

  # single-run lock with heartbeat
  if(-not $SkipLock){
    if(Test-Path -LiteralPath $script:LockFile){
      $age = ((Get-Date) - (Get-Item -LiteralPath $script:LockFile).LastWriteTime).TotalSeconds
      if($age -lt 120){
        $who = (Get-Content -LiteralPath $script:LockFile -ErrorAction SilentlyContinue) -join ' '
        ExportLog "EXIT 3: another NOA export is running (lock age $([int]$age)s, $who)"
        exit 3
      }
      ExportLog "stale lock ($([int]$age)s) - taking over"
    }
    "pid=$PID started=$(Get-Date -Format 'HH:mm:ss') session=$Version" | Set-Content -LiteralPath $script:LockFile -Encoding UTF8
  }

  $p = Get-Process noa -ErrorAction SilentlyContinue | Select-Object -First 1
  if(-not $p){
    ExportLog 'noa.exe is not running - starting it with hlv'
    Connect-Noa
    Start-Sleep -Seconds 15
    $p = Get-Process noa -ErrorAction SilentlyContinue | Select-Object -First 1
  }
  if(-not $p){ ExportLog 'ERROR: noa.exe is not running and could not be started'; if(-not $SkipLock){ Remove-Item $script:LockFile -ErrorAction SilentlyContinue }; exit 1 }
  $script:NoaPid = [uint32]$p.Id
  $script:NoaFrame = [IntPtr]$p.MainWindowHandle

  # leftover blank workbooks from earlier runs
  $blank = & $script:H @(0x05D7,0x05D5,0x05D1,0x05E8,0x05EA)
  Get-Process EXCEL -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -match ("^(" + $blank + "|Book)\d+ - Excel") } | ForEach-Object {
    try { Stop-Process -Id $_.Id -Force; ExportLog "closed leftover blank workbook pid=$($_.Id)" } catch {}
  }

  if(-not $NoBanner){
    foreach($s in [System.Windows.Forms.Screen]::AllScreens){
      $f = New-Object System.Windows.Forms.Form
      $f.FormBorderStyle='None'; $f.StartPosition='Manual'; $f.TopMost=$true; $f.ShowInTaskbar=$false
      $f.BackColor=[System.Drawing.Color]::FromArgb(200,0,0); $f.Width=$s.Bounds.Width; $f.Height=150
      $f.Location=New-Object System.Drawing.Point($s.Bounds.X,[int]($s.Bounds.Y+(($s.Bounds.Height-$f.Height)/2))); $f.RightToLeft='Yes'
      try { $f.ShowWithoutActivation = $true } catch {}
      $a = New-Object System.Windows.Forms.Label; $a.ForeColor='White'; $a.BackColor='Transparent'
      $a.Font=New-Object System.Drawing.Font('Segoe UI',20,[System.Drawing.FontStyle]::Bold); $a.AutoSize=$false
      $a.Width=$s.Bounds.Width; $a.Height=70; $a.Top=10; $a.TextAlign='MiddleCenter'; $a.Tag='h'
      $b = New-Object System.Windows.Forms.Label; $b.ForeColor='White'; $b.BackColor='Transparent'
      $b.Font=New-Object System.Drawing.Font('Segoe UI',18); $b.AutoSize=$false
      $b.Width=$s.Bounds.Width; $b.Height=50; $b.Top=85; $b.TextAlign='MiddleCenter'; $b.Tag='s'
      $f.Controls.Add($a); $f.Controls.Add($b); $f.Show()
      $script:Forms += $f
      if(-not $script:Lbl1){ $script:Lbl1=$a; $script:Lbl2=$b }
    }
  }
  # Owner (15/11/2026): a countdown before the first NOA action, so he can stop working in time.
  # Touching the mouse during the countdown aborts the run immediately (mouse-abort rule).
  Mark-Self
  for($s=10; $s -ge 1; $s--){
    $script:StepName = "$($script:T.Soon) $s"
    Show-Banner 0
    Check-Human
    Start-Sleep -Milliseconds 1000
  }
  $script:StepName = $Task
  Show-Banner 0
  ExportLog "=== $Version started (NOA pid=$($script:NoaPid)) task=$Task ==="

  # farm key for log upload (reuse AutoCopy's key)
  if(-not $script:FarmKey){
    $selfDir = ''
    try { if($PSCommandPath){ $selfDir = Split-Path -Parent $PSCommandPath } } catch {}
    $cands = @("$env:OneDrive\AIShare\AutoCopy", "C:\AIShare\AutoCopy", $selfDir) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -ErrorAction SilentlyContinue) }
    foreach($ak in $cands){
      foreach($f in @(Get-ChildItem $ak -Filter 'AutoCopy_AIShare*.ps1' -ErrorAction SilentlyContinue)){
        $m = Select-String -LiteralPath $f.FullName -Pattern '\$FarmKey\s*=\s*''([^'']+)'''
        if($m){ $script:FarmKey = $m.Matches[0].Groups[1].Value; break }
      }
      if($script:FarmKey){ break }
    }
  }
}

function Stop-ExportSession($rc){
  Close-Banner
  ExportLog "=== finished exit=$rc ==="
  if($rc -ne 3){ Remove-Item -LiteralPath $script:LockFile -ErrorAction SilentlyContinue }
}

# ---------------- guards ----------------
function Mark-Self { $script:LastMouse = [System.Windows.Forms.Cursor]::Position }
function Dismiss-InfoBox {
  foreach($h in [NXC1]::Tops($script:NoaPid)){
    if(-not [NXC1]::IsWindowVisible($h)){ continue }
    $t = New-Object System.Text.StringBuilder 256; [void][NXC1]::GetWindowTextW($h,$t,256)
    if($t.ToString() -match 'BKR\d+'){
      foreach($c in [NXC1]::Kids($h)){
        $ct = New-Object System.Text.StringBuilder 128; [void][NXC1]::SendMessageW($c,0x000D,[IntPtr]$ct.Capacity,$ct)
        if($ct.Length -eq 0){ [void][NXC1]::GetWindowTextW($c,$ct,128) }
        $okBtn = (& $script:H @(0x05D0,0x05D9,0x05E9,0x05D5,0x05E8))          # ishur
        if($ct.ToString() -match ('^(&)?(' + $okBtn + '|OK)$')){ [void][NXC1]::PostMessage($c,0x00F5,[IntPtr]::Zero,[IntPtr]::Zero); return $true }
      }
      if(Test-NoaFocus){ Send '{ENTER}' 300 }
      return $true
    }
  }
  return $false
}
function Abort-ExportRun($reason){
  ExportLog "ABORTED: $reason - step $($script:StepNo) ($($script:StepName))"
  if($script:Lbl1){ try { $script:Lbl1.Text=$($script:T.Abort); $script:Lbl1.BackColor='Black'; $script:Forms[0].BackColor='Black'
    [System.Windows.Forms.Application]::DoEvents() } catch {} }
  Start-Sleep 4
  Close-Banner; Send-ExportLog
  Remove-Item -LiteralPath $script:LockFile -ErrorAction SilentlyContinue
  exit 9
}
function Check-Human {
  [void](Dismiss-InfoBox)
  $m=[System.Windows.Forms.Cursor]::Position
  $moved = ([math]::Max([math]::Abs($m.X-$script:LastMouse.X),[math]::Abs($m.Y-$script:LastMouse.Y))) -gt $script:MOUSE_THRESHOLD_PX
  if($moved){
    $dx=[math]::Abs($m.X-$script:LastMouse.X); $dy=[math]::Abs($m.Y-$script:LastMouse.Y)
    Abort-ExportRun ("mouse moved dx=$dx dy=$dy px (threshold=$($script:MOUSE_THRESHOLD_PX))")
  }
}
function Test-NoaFocus {
  $fg = [NXC1]::GetForegroundWindow()
  $pid2=[uint32]0; [void][NXC1]::GetWindowThreadProcessId($fg,[ref]$pid2)
  return ($pid2 -eq $script:NoaPid -and $pid2 -ne 0)
}
function Restore-Focus {
  $fg = [NXC1]::GetForegroundWindow()
  $fgThread = [NXC1]::ThreadOf($fg,[IntPtr]::Zero)
  $myThread = [NXC1]::GetCurrentThreadId()
  [NXC1]::AltTap()
  $att=$false
  try { $att = [NXC1]::AttachThreadInput($myThread,$fgThread,$true) } catch {}
  [void][NXC1]::BringWindowToTop($script:NoaFrame)
  [void][NXC1]::SetForegroundWindow($script:NoaFrame)
  Start-Sleep -Milliseconds 250
  if($att){ [void][NXC1]::AttachThreadInput($myThread,$fgThread,$false) }
  Start-Sleep -Milliseconds 200
  if(Test-NoaFocus){ return $true }
  [void][NXC1]::ShowWindow($script:NoaFrame,9)
  [void][NXC1]::SetForegroundWindow($script:NoaFrame)
  Start-Sleep -Milliseconds 300
  return (Test-NoaFocus)
}
function Check-Focus {
  if(Test-NoaFocus){ return }
  ExportLog 'focus left NOA - strong re-focus'
  Mark-Self
  if(Restore-Focus){ return }
  Start-Sleep -Milliseconds 400
  if(Restore-Focus){ ExportLog 're-focus OK on 2nd attempt'; return }
  Abort-ExportRun 'NOA lost keyboard focus and re-focus failed twice'
}
function Set-ExportStep($n,$name,$remain){ $script:StepNo=$n; $script:StepName=$name; $script:Remain=$remain; Show-Banner 0 }

function Wait-ExportWait($sec){
  $end=(Get-Date).AddSeconds($sec); $start=Get-Date
  while((Get-Date) -lt $end){
    Start-Sleep -Milliseconds 200
    Show-Banner ((Get-Date)-$start).TotalSeconds
    Check-Human
  }
  $script:Remain = [math]::Max(0,$script:Remain-$sec)
}
function Send-ExportKeys($keys,$ms=400){
  Check-Human
  Check-Focus
  Send $keys 0
  Mark-Self
  Wait-ExportWait ($ms/1000.0)
}

# ---------------- the export dialog ----------------
function Find-ExportDialog {
  $ok = & $script:H @(0x0026,0x05D0,0x05E9,0x05E8)          # the confirm button
  foreach($h in [NXC1]::Tops($script:NoaPid)){
    if(-not [NXC1]::IsWindowVisible($h)){ continue }
    foreach($c in [NXC1]::Kids($h)){
      $sb=New-Object System.Text.StringBuilder 128
      [void][NXC1]::GetWindowTextW($c,$sb,128)
      $hex = ((($sb.ToString().ToCharArray()) | ForEach-Object { '{0:X4}' -f [int]$_ }) -join ' ')
      if($hex -eq '0026 05D0 05E9 05E8'){ return $h }
    }
  }
  return [IntPtr]::Zero
}

function Open-ExportDialog {
  # Owner (15/11/2026): prefer Ctrl+E. The menu path (Alt, then , then ) stays as a fallback
  # because Ctrl+E only works when the report grid itself holds keyboard focus.
  for($attempt=1; $attempt -le 3; $attempt++){
    Check-Human
    if($attempt -eq 2){ ExportLog '  dialog: fallback to the Alt menu sequence' }
    if($attempt -eq 3){ ExportLog '  dialog: retry Ctrl+E' }
    if($attempt -eq 1 -or $attempt -eq 3){
      Check-Focus
      Focus-NoaGrid
      [NXC1]::CtrlKey(0x45)                                  # Ctrl+E
      Mark-Self
    } else {
      Send-ExportKeys $script:T.Kaf 300
      Send-ExportKeys $script:T.Tzadi 300
    }
    for($i=1; $i -le 6; $i++){
      Start-Sleep -Seconds 1
      $d = Find-ExportDialog
      if($d -ne [IntPtr]::Zero){ ExportLog "  export dialog open after $i s (attempt $attempt)"; return $d }
    }
    ExportLog '  no dialog yet'
  }
  return [IntPtr]::Zero
}

function Confirm-ExportDialog {
  # Owner (15/11/2026): a single '' confirms ("") - sent through Send-ExportKeys so it is
  # guarded by the mouse check and the focus validation, exactly like every other keystroke.
  Send-ExportKeys $script:T.Confirm 500
  if((Find-ExportDialog) -eq [IntPtr]::Zero){ ExportLog '  confirmed with aleph'; return $true }
  Send-ExportKeys ('%' + $script:T.Confirm) 500
  if((Find-ExportDialog) -eq [IntPtr]::Zero){ ExportLog '  confirmed with Alt+aleph'; return $true }
  $d = Find-ExportDialog
  if($d -ne [IntPtr]::Zero){
    [void][NXC1]::SetForegroundWindow($d); Start-Sleep -Milliseconds 300
    [NXC1]::KeyTap(0x0D)
    Start-Sleep -Seconds 2
    if((Find-ExportDialog) -eq [IntPtr]::Zero){ ExportLog '  confirmed with Enter'; return $true }
  }
  return $false
}

# ---------------- the workbook ----------------
function Get-XlAppByPid($procId){
  $pr = Get-Process -Id $procId -ErrorAction SilentlyContinue
  if(-not $pr -or $pr.MainWindowHandle -eq 0){ return $null }
  $c = [NXC1]::FindExcel7([IntPtr]$pr.MainWindowHandle)
  if($c -eq [IntPtr]::Zero){ return $null }
  $o = $null
  $guid = [Guid]'{00020400-0000-0000-C000-000000000046}'
  if([NXC1]::AccessibleObjectFromWindow($c,-16,$guid.ToByteArray(),[ref]$o) -ge 0 -and $o){
    try { return $o.Application } catch { return $null }
  }
  return $null
}

function Wait-ExportWorkbook {
  param([int]$Seconds=150,[int[]]$PidsBefore=@())
  $hov = & $script:H @(0x05D7,0x05D5,0x05D1,0x05E8,0x05EA)   # the NOA workbook name prefix
  $end = (Get-Date).AddSeconds($Seconds); $n=0
  while((Get-Date) -lt $end){
    $n++
    Check-Human
    $new = @(Get-Process EXCEL -ErrorAction SilentlyContinue | Where-Object { $PidsBefore -notcontains $_.Id })
    foreach($pr in $new){
      $a = Get-XlAppByPid $pr.Id
      if($a -and @($a.Workbooks).Count -ge 1){
        $wb = $a.Workbooks.Item(1)
        $rows = 0
        try { $rows = $wb.Worksheets.Item(1).UsedRange.Rows.Count } catch {
          try { $rows = $wb.UsedRange.Rows.Count } catch {}
        }
        ExportLog "  t+$($n*3)s NEW excel pid=$($pr.Id) wb='$($wb.Name)' rows=$rows"
        if($rows -ge 1){ return [pscustomobject]@{ App=$a; Wb=$wb; Pid=$pr.Id; New=$true; Rows=$rows } }
      }
    }
    foreach($pr in @(Get-Process EXCEL -ErrorAction SilentlyContinue)){
      $a = Get-XlAppByPid $pr.Id
      if(-not $a){ continue }
      foreach($wb in @($a.Workbooks)){
        if($wb.Name -like ($hov + '*') -and -not $wb.ReadOnly){
          $rows=0
          try { $rows=$wb.Worksheets.Item(1).UsedRange.Rows.Count } catch {
            try { $rows=$wb.UsedRange.Rows.Count } catch {}
          }
          ExportLog "  t+$($n*3)s shared excel pid=$($pr.Id) wb='$($wb.Name)' rows=$rows"
          if($rows -ge 1){ return [pscustomobject]@{ App=$a; Wb=$wb; Pid=$pr.Id; New=$false; Rows=$rows } }
        }
      }
    }
    Start-Sleep -Seconds 3
  }
  ExportLog "  no workbook after $Seconds s (excel now: " + ((Get-Process EXCEL -ErrorAction SilentlyContinue | ForEach-Object { "$($_.Id):'$($_.MainWindowTitle)'" }) -join ' | ') + ')'
  return $null
}

function Save-ExportWorkbook {
  param($Hit,[string]$FileName,[int]$MinRows=1,[int]$MaxSheets=3)
  if(-not $Hit){ ExportLog 'ERROR: no workbook to save'; return $false }
  $app=$Hit.App; $wb=$Hit.Wb
  $rows=0; $sheets=0
  try { $rows=$wb.Worksheets.Item(1).UsedRange.Rows.Count } catch {}
  try { $sheets=@($wb.Worksheets).Count } catch {}
  ExportLog "workbook '$($wb.Name)' sheets=$sheets rows=$rows (need >=$MinRows, <=$MaxSheets sheets)"
  if($rows -lt $MinRows){ ExportLog "ERROR: too few rows ($rows) - not saving"; try { $wb.Close($false) } catch {}; return $false }
  if($sheets -gt $MaxSheets){ ExportLog "ERROR: too many sheets ($sheets) - not saving"; try { $wb.Close($false) } catch {}; return $false }
  New-Item -ItemType Directory -Force $script:ExportDir | Out-Null
  $full = Join-Path $script:ExportDir $FileName
  if(Test-Path -LiteralPath $full){ Remove-Item -LiteralPath $full -Force -ErrorAction SilentlyContinue }
  try {
    $app.DisplayAlerts = $false
    $wb.SaveAs($full, 51)
    $wb.Close($false)
    $app.DisplayAlerts = $true
  } catch { ExportLog ("ERROR: SaveAs failed: " + $_.Exception.Message); return $false }
  if(-not $Hit.New){
    try {
      $own = @($app.Workbooks).Count
      if($own -le 0){ $app.Quit(); ExportLog '  closed the private Excel instance' }
      else { ExportLog "  left Excel running (owner still has $own workbook(s))" }
    } catch {}
  } else { try { $app.Quit() } catch {} }
  if(Test-Path -LiteralPath $full){ ExportLog "SAVED: $full ($((Get-Item -LiteralPath $full).Length) bytes)"; return $true }
  ExportLog 'ERROR: file was not written'
  return $false
}

# ---------------- log upload ----------------
function Send-ExportLog {
  try {
    if(-not (Test-Path -LiteralPath $script:LogFile)){ return }
    if(-not $script:FarmKey){ ExportLog 'WARN: farm key not found - log not uploaded'; return }
    $tail = @(Get-Content -LiteralPath $script:LogFile -Tail 300 -Encoding UTF8)
    $tmp = Join-Path $env:TEMP 'noa_export_robot_last.txt'
    Set-Content -LiteralPath $tmp -Value ($tail -join "`r`n") -Encoding UTF8
    $raw = [IO.File]::ReadAllBytes($tmp)
    $body = [ordered]@{
      folder='NOAShare'; name='noa_export_robot_last.txt'
      modified=(Get-Item -LiteralPath $tmp).LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
      size=$raw.Length; content_base64=[Convert]::ToBase64String($raw)
      sha256=([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($raw)) -replace '-','').ToLower()
    }
    $json = $body | ConvertTo-Json -Depth 3
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    Invoke-RestMethod -Uri 'https://superagent-10cb99b8.base44.app/functions/uploadFarmFile' -Method Post `
      -ContentType 'application/json; charset=utf-8' -Headers @{ 'x-farm-key' = $script:FarmKey } -Body $bytes -TimeoutSec 120 | Out-Null
    ExportLog 'UPLOAD: noa_export_robot_last.txt'
  } catch { ExportLog "WARN: log upload failed: $($_.Exception.Message)" }
}

# ======== export script ========
$ErrorActionPreference = 'Continue'

$Task = (& $H @(0x05D9,0x05D9,0x05E6,0x05D5,0x05D0,0x0020,0x05D0,0x05D5,0x05DE,0x05D3,0x05E0,0x05D9,0x0020,0x05D4,0x05D5,0x05E8,0x05E9,0x05D4) -join '')
Start-ExportSession -Version 'estimates v4.0' -Task $Task -NoBanner:$NoBanner

$rc = 0
try {
  # Exact names inbreeding.py looks for: cows must contain ' ', bulls must contain ' '
  $nmCows  = (& $H @(0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05D0,0x05D5,0x05DE,0x05D3,0x05E0,0x05D9,0x0020,0x05D4,0x05D5,0x05E8,0x05E9,0x05D4,0x0020,0x05E2,0x05D1,0x05D5,0x05E8,0x0020,0x05E4,0x05E8,0x05D5,0x05EA,0x0020,0x05D5,0x05E2,0x05D2,0x05DC,0x05D5,0x05EA) ) -join ''
  $nmBulls = (& $H @(0x05D4,0x05E6,0x05D2,0x05EA,0x0020,0x05D0,0x05D5,0x05DE,0x05D3,0x05E0,0x05D9,0x0020,0x05D4,0x05D5,0x05E8,0x05E9,0x05D4,0x0020,0x05E2,0x05D1,0x05D5,0x05E8,0x0020,0x05E4,0x05E8,0x05D9,0x05DD) ) -join ''
  $jobs = @()
  if($Only -eq 'cows' -or $Only -eq 'both'){
    $jobs += [pscustomobject]@{ Key='cows'; Cmd=10152; MinRows=100; Name=$nmCows }
  }
  if($Only -eq 'bulls' -or $Only -eq 'both'){
    $jobs += [pscustomobject]@{ Key='bulls'; Cmd=10151; MinRows=50; Name=$nmBulls }
  }

  $i = 0
  foreach($j in $jobs){
    $i++
    Set-ExportStep $i "open screen ($($j.Key))" ([math]::Max(10,(3-$i))*90)
    ExportLog "=== $($j.Key): opening screen $($j.Cmd)"
    [void][NXC1]::PostMessage($script:NoaFrame, 0x0111, [IntPtr]$j.Cmd, [IntPtr]::Zero)
    Wait-ExportWait 16

    Set-ExportStep $i "export to Excel ($($j.Key))" ([math]::Max(10,(3-$i))*80)
    $before = @(Get-Process EXCEL -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    ExportLog "  EXCEL processes before export: $($before.Count)"
    $dlg = Open-ExportDialog
    if($dlg -eq [IntPtr]::Zero){ ExportLog "ERROR: $($j.Key) - export dialog did not open"; $rc = 2; break }
    if(-not (Confirm-ExportDialog)){ ExportLog "ERROR: $($j.Key) - confirmation failed"; $rc = 2; break }

    Set-ExportStep $i "waiting for Excel ($($j.Key))" ([math]::Max(10,(3-$i))*60)
    $hit = Wait-ExportWorkbook -Seconds $(if($j.Key -eq 'bulls'){420}else{240}) -PidsBefore $before
    if(-not $hit){ ExportLog "ERROR: $($j.Key) - no Excel workbook appeared"; $rc = 2; break }

    Set-ExportStep $i "saving ($($j.Key))" ([math]::Max(5,(3-$i))*10)
    $name = "$($j.Name) $((Get-Date).ToString('yyyyMMdd HHmm')).xlsx"
    if(-not (Save-ExportWorkbook -Hit $hit -FileName $name -MinRows $j.MinRows -MaxSheets 3)){ $rc = 4; break }
  }

  if($rc -eq 0){ ExportLog 'SUMMARY ok' } else { ExportLog 'SUMMARY failed' }
} catch {
  ExportLog "EXCEPTION: $_"
  $rc = 2
} finally {
  Stop-ExportSession $rc
  Send-ExportLog
}
exit $rc
