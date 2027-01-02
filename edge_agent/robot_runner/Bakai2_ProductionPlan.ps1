param(
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [int]$WaitExcelSeconds = 30,
    [string[]]$Years = @("2027")
)
$YearList = @($Years | ForEach-Object { ([string]$_) -split '[,\s;]+' } | Where-Object { $_ -match '^\d{4}$' } | ForEach-Object { [int]$_ })
if ($YearList.Count -eq 0) { $YearList = @(2027) }

$ErrorActionPreference = "Stop"
$RobotDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $RobotDir "Bakai2_Paths.ps1")
$ExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
. (Join-Path $RobotDir "Bakai2_HerdData.ps1") -AsLibrary -ExportDir $ExportDir -ConfigPath $ConfigPath

Add-Type -AssemblyName System.Drawing
if (-not ('PlanWinHelper' -as [type])) {
    Add-Type @"
using System;
using System.Runtime.InteropServices;
public class PlanWinHelper {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p, EnumProc cb, IntPtr l);
    [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, UIntPtr dwExtraInfo);
    public static IntPtr FindCtrl(IntPtr root, int ctrlId) {
        IntPtr hit = IntPtr.Zero;
        EnumChildWindows(root, delegate(IntPtr h, IntPtr l) {
            if (GetDlgCtrlID(h) == ctrlId) { hit = h; return false; }
            return true;
        }, IntPtr.Zero);
        return hit;
    }
    public static void LeftClick(int x, int y) {
        SetCursorPos(x, y);
        mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
        mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
    }
}
"@
}

function U([int[]]$Codes) { return -join ($Codes | ForEach-Object { [char]$_ }) }

$HebHet = U @(0x05D7)  # ח
$HebTav = U @(0x05EA)  # ת
$TitleNeedle = U @(0x05EA,0x05D5,0x05DB,0x05E0,0x05D9,0x05EA,0x0020,0x05D9,0x05D9,0x05E6,0x05D5,0x05E8) # תוכנית ייצור
$TitleAlt    = U @(0x05EA,0x05DB,0x05E0,0x05D9,0x05EA,0x0020,0x05D9,0x05E6,0x05D5,0x05E8)           # תכנית יצור

$ExitCode = 1
try {
    if (-not (Get-Command Enter-NoaReady -ErrorAction SilentlyContinue)) {
        . (Join-Path $RobotDir "NOA_RobotCore.ps1")
    }
    $BannerForm = Start-Banner
    Log-Step "Bakai2_ProductionPlan - waiting 10s pre-run confirmation"
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject "NOA Export: ProductionPlan" -WaitSeconds 10 -ApproveGraceSeconds 2)) {
            Log-Step "Pre-run confirmation declined or user active (exit 9)"
            try { Hide-Banner } catch {}
            exit 9
        }
    } else { Pump 3000 }
    Enable-HumanGuard

    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue
    if (-not (Test-Path -LiteralPath $ExportDir)) { New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1000
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    $script:NoaHwnd = Get-NoaMainHandle $proc
    Log-Step "NOA attached (PID=$($proc.Id)) frame=$script:NoaHwnd"

    # Close any open inner windows so the main menu bar with ח -> ת -> ח is active
    for ($r = 1; $r -le 6; $r++) {
        [void](Dismiss-NoaPrompts $proc)
        $inners = @(Get-NoaInnerList $proc)
        if ($inners.Count -eq 0) { break }
        Log-Step "Closing inner window before ProductionPlan (remaining=$($inners.Count))"
        [void][NoaWin32]::PostMessage([IntPtr]$inners[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 800
    }

    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Send '{ESC}' 200
    Pump 300

    # Open Production Plan via ALT "ח" "ת" "ח"
    Log-Step "Navigating NOA menu via ALT + ח + ת + ח"
    if (Get-Command Mark-OwnInput -ErrorAction SilentlyContinue) { Mark-OwnInput 3500 }
    [System.Windows.Forms.SendKeys]::SendWait('%' + $HebHet)
    Pump 450
    [System.Windows.Forms.SendKeys]::SendWait($HebTav)
    Pump 450
    [System.Windows.Forms.SendKeys]::SendWait($HebHet)
    Pump 1500

    # Verify Production Plan MDI window opened
    $planWin = $null
    for ($p = 1; $p -le 10; $p++) {
        Pump 500
        foreach ($h in @(Get-NoaInnerList $proc)) {
            $wt = ""
            try { $wt = [string](Get-NoaTitle $h) } catch {}
            if ($wt -like "*$TitleNeedle*" -or $wt -like "*$TitleAlt*") { $planWin = $h; break }
        }
        if ($planWin) { break }
    }
    if (-not $planWin) { throw "Production Plan window did not open after ALT+ח+ת+ח" }
    $planTitle = [string](Get-NoaTitle $planWin)
    Log-Step "Opened NOA window: $planTitle"
    [void][NoaWin32]::ActivateMdi([IntPtr]$planWin)
    Pump 1200

    $script:ExportFilePrefix = "noa_production_plan"
    $script:ExportTitleNeedle = ""

    foreach ($yr in $YearList) {
        if (-not (Dismiss-NoaPrompts $proc)) { throw "A NOA dialog is still open before year $yr" }
        [void][NoaWin32]::ActivateMdi([IntPtr]$planWin)
        Pump 500

        $curTitle = [string](Get-NoaTitle $planWin)
        if ($curTitle -notmatch "\b$yr\b") {
            Log-Step "Switching ProductionPlan year to $yr (current: $curTitle)"
            $yearDw = [PlanWinHelper]::FindCtrl([IntPtr]$planWin, 1013)
            $calcBtn = [PlanWinHelper]::FindCtrl([IntPtr]$planWin, 1021)
            if ($yearDw -eq [IntPtr]::Zero -or $calcBtn -eq [IntPtr]::Zero) {
                throw "Year input (1013) or Calc button (1021) not found in ProductionPlan"
            }
            $yrRect = New-Object PlanWinHelper+RECT
            $cbRect = New-Object PlanWinHelper+RECT
            [void][PlanWinHelper]::GetWindowRect($yearDw, [ref]$yrRect)
            [void][PlanWinHelper]::GetWindowRect($calcBtn, [ref]$cbRect)
            $yrX = $yrRect.L + 30
            $yrY = [int](($yrRect.T + $yrRect.B) / 2)
            $cbX = [int](($cbRect.L + $cbRect.R) / 2)
            $cbY = [int](($cbRect.T + $cbRect.B) / 2)

            if (Get-Command Mark-OwnInput -ErrorAction SilentlyContinue) { Mark-OwnInput 3500 }
            [PlanWinHelper]::LeftClick($yrX, $yrY)
            Pump 350
            [System.Windows.Forms.SendKeys]::SendWait('^a')
            Pump 150
            [System.Windows.Forms.SendKeys]::SendWait([string]$yr)
            Pump 300
            [PlanWinHelper]::LeftClick($cbX, $cbY)
            Pump 2200
            [void](Dismiss-NoaPrompts $proc)
            Pump 600
            $afterTitle = [string](Get-NoaTitle $planWin)
            Log-Step "After Calc for ${yr}: window title='$afterTitle'"
        }

        $ts = Get-Date -Format 'yyyyMMdd_HHmmss'
        $pngTarget = Join-Path $ExportDir ("noa_production_plan_" + $yr + "_" + $ts + ".png")
        try {
            $pr = New-Object PlanWinHelper+RECT
            if ([PlanWinHelper]::GetWindowRect([IntPtr]$planWin, [ref]$pr)) {
                $pw = $pr.R - $pr.L; $ph = $pr.B - $pr.T
                if ($pw -gt 0 -and $ph -gt 0) {
                    $bmp = New-Object System.Drawing.Bitmap($pw, $ph)
                    $g = [System.Drawing.Graphics]::FromImage($bmp)
                    $g.CopyFromScreen($pr.L, $pr.T, 0, 0, (New-Object System.Drawing.Size($pw, $ph)))
                    $bmp.Save($pngTarget, [System.Drawing.Imaging.ImageFormat]::Png)
                    $g.Dispose(); $bmp.Dispose()
                    Log-Step "Captured window PNG: $pngTarget"
                }
            }
        } catch {}

        # Export largest grid ('תכנון לפי חודשים') via FocusLargestGrid + WM_COMMAND 10223 (Export Data)
        $knownBooks = Get-ExcelNameMap
        $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
        if (-not (Dismiss-NoaPrompts $proc)) { throw "A NOA dialog is still open, export was not started" }
        $grid = [NoaWin32]::FocusLargestGrid([IntPtr]$planWin)
        if ($grid -eq [IntPtr]::Zero) { throw "ProductionPlan grid (pbdw) was not found" }
        Pump 400
        [void][NoaWin32]::PostMessage($script:NoaHwnd, 0x0111, [IntPtr]10223, [IntPtr]::Zero)
        $selector = $null
        for ($s = 1; $s -le 12; $s++) {
            Pump 500
            $fg = [NOACore]::GetForegroundWindow()
            $t = ""
            try { $t = [string](Get-NoaTitle $fg) } catch {}
            if ($t -like "*$HebExport*") { $selector = $fg; break }
            foreach ($dlg in @(Get-NoaDialogs $proc)) {
                $dt = ""
                try { $dt = [string](Get-NoaTitle $dlg) } catch {}
                if ($dt -like "*$HebExport*") { $selector = $dlg; break }
            }
            if ($selector) { break }
        }
        if (-not $selector) { throw "Export selector did not open after WM_COMMAND 10223" }
        if (-not (Confirm-ExportSelector $selector)) { throw "Export selector buttons were not clicked" }

        $found = $null
        for ($i = 1; $i -le $WaitExcelSeconds; $i++) {
            Pump 1000
            $found = Find-NewHerdWorkbook $knownBooks
            if ($found) { break }
        }
        if (-not $found) { throw "A new Excel workbook did not open for ProductionPlan ($yr)" }
        Log-Step "New workbook ($yr) $($found.Name) A1=$($found.A1)"

        # Wait for full UsedRange row stability (3 consecutive 1s polls)
        $wb = $found.Book
        $excel = $found.App
        $ws = $wb.Worksheets.Item(1)
        $prevRows = -1
        $stable = 0
        $usedRows = 0
        for ($w = 1; $w -le 45; $w++) {
            try { $usedRows = [int]$ws.UsedRange.Rows.Count } catch { $usedRows = 0 }
            if ($usedRows -ge 10 -and $usedRows -eq $prevRows) {
                $stable++
                if ($stable -ge 3) { break }
            } else {
                $stable = 0
            }
            $prevRows = $usedRows
            Pump 1000
        }
        $a1Check = ""
        try { $a1Check = [string]$ws.Cells.Item(1, 1).Text } catch {}
        Log-Step "ProductionPlan ($yr) sheet ready: rows=$usedRows stable=$stable/3 A1='$a1Check'"
        if ($a1Check -notmatch "\b$yr\b") {
            throw "Exported A1 ('$a1Check') does not match requested year $yr"
        }

        $target = Join-Path $ExportDir ("noa_production_plan_" + $yr + "_" + $ts + ".xlsx")
        $excel.DisplayAlerts = $false
        $wb.SaveAs($target, 51)
        Log-Step "SUCCESS: Saved $target ($((Get-Item $target).Length) bytes)"

        $wb.Saved = $true
        $wb.Close($false)
        $remaining = 0
        try { $remaining = [int]$excel.Workbooks.Count } catch { $remaining = -1 }
        if ($remaining -eq 0) { $excel.Quit() }
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wb)
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($excel)
        Pump 600
        foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
            if ($existingExcelPids -notcontains $ex.Id) { Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue }
        }
    }
    for ($r = 1; $r -le 3; $r++) {
        $inners = @(Get-NoaInnerList $proc)
        if ($inners.Count -eq 0) { break }
        [void][NoaWin32]::PostMessage([IntPtr]$inners[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 600
    }
    Log-Step "DONE: ProductionPlan"
    $ExitCode = 0
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    $ExitCode = 1
} finally {
    if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
}
exit $ExitCode
