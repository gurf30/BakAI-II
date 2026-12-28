# Bakai2_EstimatesExport.ps1 - Export NOA Genetic Breeding Estimates (Cows & Bulls) into BakAI-II.
# Screens: WM_COMMAND 10152 (cows & heifers), WM_COMMAND 10151 (bulls).
# Output: <noa_export_dir>\noa_cows_est_yyyyMMdd_HHmmss.xlsx / noa_bulls_est_yyyyMMdd_HHmmss.xlsx
param(
    [ValidateSet("cows", "bulls", "both")]
    [string]$Only = "both",
    [string]$ExportDir = "",
    [string]$ConfigPath = "",
    [int]$ScreenLoadSeconds = 16,
    [int]$WaitCowsSeconds = 240,
    [int]$WaitBullsSeconds = 420
)

$ErrorActionPreference = "Stop"
$RobotDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $RobotDir "Bakai2_Paths.ps1")
$ExportDir = Resolve-BakaiPaths -ConfigPath $ConfigPath -ExportDir $ExportDir
. (Join-Path $RobotDir "Bakai2_HerdData.ps1") -AsLibrary -ExportDir $ExportDir -ConfigPath $ConfigPath

function U([int[]]$Codes) { return -join ($Codes | ForEach-Object { [char]$_ }) }

function Get-AncestorProcessIds {
    $ancestors = New-Object 'System.Collections.Generic.HashSet[int]'
    [void]$ancestors.Add($PID)
    try {
        $procs = @{}
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
            $procs[[int]$_.ProcessId] = [int]$_.ParentProcessId
        }
        $cur = $PID
        for ($i = 0; $i -lt 12; $i++) {
            if (-not $procs.ContainsKey($cur)) { break }
            $p = $procs[$cur]
            if ($p -le 0 -or $ancestors.Contains($p)) { break }
            [void]$ancestors.Add($p)
            $cur = $p
        }
    } catch {}
    return $ancestors
}

function Test-EstimatesDesktopBusy {
    $dataRoot = if ($script:BakaiDataRoot) { $script:BakaiDataRoot } else { "C:\BakAI2_Data" }
    $cfgDir = Join-Path $dataRoot "config"
    foreach ($lockName in @("afimilk_lactation.lock", "afimilk_rumination.lock")) {
        $lp = Join-Path $cfgDir $lockName
        if (Test-Path -LiteralPath $lp) {
            $raw = (Get-Content -LiteralPath $lp -ErrorAction SilentlyContinue | Select-Object -First 1)
            if ([string]$raw -match '^(\d+)\b') {
                $lpid = [int]$Matches[1]
                if ($lpid -gt 0 -and $lpid -ne $PID -and (Get-Process -Id $lpid -ErrorAction SilentlyContinue)) {
                    return "Active lock $lockName (PID=$lpid)"
                }
            }
        }
    }

    $ancestors = Get-AncestorProcessIds
    $busyPattern = 'Bakai2_(AfimilkLactation|AfimilkRumination|Export|HerdData|HerdDataAll|MilkDaily|MilkReviewDetail|InsemEntry|GenericExport|EstimatesExport)|Run-(AfimilkLactation|AfimilkRumination|DailyExports|VetVisitSync|MilkReviewSync|HistoricalBackfill|FarmOnboarding)|AutoTest_Loop'
    try {
        $psProcs = Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue
        foreach ($proc in $psProcs) {
            $procId = [int]$proc.ProcessId
            if ($ancestors.Contains($procId)) { continue }
            $cmd = [string]$proc.CommandLine
            if (-not [string]::IsNullOrWhiteSpace($cmd) -and $cmd -match $busyPattern) {
                return "Active desktop robot PID=$procId ($($Matches[0]))"
            }
        }
    } catch {}
    return ""
}

function Close-AllInnerWindows($NoaProc) {
    for ($r = 1; $r -le 6; $r++) {
        [void](Dismiss-NoaPrompts $NoaProc)
        $inners = @()
        if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) { $inners = @(Get-NoaInnerList $NoaProc) }
        if ($inners.Count -eq 0) { break }
        Log-Step "Closing NOA inner window (remaining=$($inners.Count))"
        [void][NoaWin32]::PostMessage([IntPtr]$inners[0], 0x0010, [IntPtr]::Zero, [IntPtr]::Zero)
        Pump 800
    }
}

function Focus-NewestChild($NoaProc) {
    $newest = $null
    if (Get-Command Get-NoaInnerList -ErrorAction SilentlyContinue) {
        foreach ($h in @(Get-NoaInnerList $NoaProc)) { $newest = $h }
    }
    if ($newest) {
        [NoaWin32]::ActivateMdi([IntPtr]$newest)
        Pump 500
    }
    return $newest
}

function Invoke-EstimatesExportDialog($NoaProc, $ChildHwnd) {
    foreach ($h in @(Get-NoaDialogs $NoaProc)) {
        $title = ""
        try { $title = [string](Get-NoaTitle $h) } catch {}
        if ($title -like "*$HebExport*") {
            if (Confirm-ExportSelector $h) { return }
        }
    }
    if (-not (Dismiss-NoaPrompts $NoaProc)) { throw "A NOA dialog is still open, export was not started" }
    if ($ChildHwnd) {
        [void][NoaWin32]::ActivateMdi([IntPtr]$ChildHwnd)
        Pump 300
        $grid = [NoaWin32]::FocusLargestGrid([IntPtr]$ChildHwnd)
        Log-Step "Estimates FocusLargestGrid handle=$grid"
    }
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Pump 250

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        if ($attempt -eq 1 -or $attempt -eq 3) {
            if ($ChildHwnd) {
                [void][NoaWin32]::ActivateMdi([IntPtr]$ChildHwnd)
                [void][NoaWin32]::FocusLargestGrid([IntPtr]$ChildHwnd)
            }
            if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
            Log-Step "Sending Ctrl+E for estimates grid (attempt $attempt)"
            Ctrl-Phys-Key 0x45
        } else {
            Log-Step "Trying Hebrew menu Alt+Kuf, Tsadi (attempt $attempt)"
            if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
            Send-AltMenu ([string][char]0x05E7) ([string][char]0x05E6) 900
        }

        $selector = $null
        for ($i = 1; $i -le 8; $i++) {
            Pump 500
            $fg = [NOACore]::GetForegroundWindow()
            $title = ""
            try { $title = [string](Get-NoaTitle $fg) } catch {}
            if ($title -like "*$HebExport*") { $selector = $fg; break }
            foreach ($h in @(Get-NoaDialogs $NoaProc)) {
                $dt = ""
                try { $dt = [string](Get-NoaTitle $h) } catch {}
                if ($dt -like "*$HebExport*") { $selector = $h; break }
            }
            if ($selector) { break }
        }
        if ($selector) {
            if (-not (Confirm-ExportSelector $selector)) {
                throw "Export selector opened but confirm button was not clicked"
            }
            return
        }
    }
    throw "Export selector did not open"
}

function Wait-EstimatesSheetReady($Book, [int]$MinRows, [int]$MinCols) {
    $sheet = $Book.Worksheets.Item(1)
    $prevSig = ""
    $stable = 0
    $rows = 0
    $cols = 0
    for ($i = 1; $i -le 120; $i++) {
        $rows = 0
        $cols = 0
        try {
            $rows = [int]$sheet.UsedRange.Rows.Count
            $cols = [int]$sheet.UsedRange.Columns.Count
        } catch {}
        $sig = "${rows}x${cols}"
        Log-Step "Estimates sheet poll ${i}: $sig"
        if ($rows -ge $MinRows -and $cols -ge $MinCols -and $sig -eq $prevSig) {
            $stable++
            if ($stable -ge 2) { return @{ Rows = $rows; Cols = $cols; Sig = $sig } }
        } else {
            $stable = 0
        }
        $prevSig = $sig
        Pump 1000
    }
    throw "Estimates workbook did not meet minimum size (${MinRows}x${MinCols}); got ${rows}x${cols}"
}

function Close-NewExcelInstance($Found, $ExistingPids) {
    try { $Found.Book.Saved = $true; $Found.Book.Close($false) } catch {}
    try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($Found.Book) } catch {}
    try { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($Found.App) } catch {}
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    Pump 600
    foreach ($ex in @(Get-Process excel -ErrorAction SilentlyContinue)) {
        if ($ExistingPids -notcontains $ex.Id) {
            Stop-Process -Id $ex.Id -Force -ErrorAction SilentlyContinue
        }
    }
}

function Export-EstimatesTarget($NoaProc, $Target) {
    Close-AllInnerWindows $NoaProc
    if (Get-Command Front-Win -ErrorAction SilentlyContinue) { Front-Win $script:NoaHwnd }
    Send '{ESC}' 200

    Log-Step "Opening NOA screen '$($Target.Key)' via WM_COMMAND $($Target.Cmd)"
    [void][NoaWin32]::PostMessage($script:NoaHwnd, 0x0111, [IntPtr][int]$Target.Cmd, [IntPtr]::Zero)

    # Wait up to ScreenLoadSeconds for NOA screen calculation + grid rendering
    $waitLoops = [Math]::Max(6, $ScreenLoadSeconds)
    for ($s = 1; $s -le $waitLoops; $s++) {
        Pump 1000
        if ($s -ge 3) { [void](Dismiss-NoaPrompts $NoaProc) }
    }

    $child = Focus-NewestChild $NoaProc
    if (-not $child) {
        Pump 2000
        $child = Focus-NewestChild $NoaProc
    }
    if (-not $child) {
        throw "Estimates child window for '$($Target.Key)' (cmd=$($Target.Cmd)) did not open"
    }

    $existingExcelPids = @(Get-Process excel -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $knownBooks = Get-ExcelNameMap
    $script:ExportTitleNeedle = $Target.Needle
    $script:ExportFilePrefix = $Target.Prefix

    Invoke-EstimatesExportDialog $NoaProc $child

    $found = $null
    for ($i = 1; $i -le $Target.WaitSec; $i++) {
        Pump 1000
        $found = Find-NewHerdWorkbook $knownBooks
        if ($found) { break }
    }
    if (-not $found) {
        throw "Excel workbook did not appear within $($Target.WaitSec)s for $($Target.Key)"
    }
    Log-Step "Excel workbook opened '$($found.Name)' A1='$($found.A1)'"

    try {
        $metrics = Wait-EstimatesSheetReady $found.Book $Target.MinRows $Target.MinCols
        $outFile = Join-Path $ExportDir "$($Target.Prefix)_$(Get-Date -Format 'yyyyMMdd_HHmmss').xlsx"
        $excel = $found.App
        $wb = $found.Book
        $excel.DisplayAlerts = $false
        $wb.SaveAs($outFile, 51)
        $bytes = (Get-Item -LiteralPath $outFile).Length
        Log-Step "SUCCESS: Saved $outFile ($bytes bytes, $($metrics.Sig))"
        Close-NewExcelInstance $found $existingExcelPids
        Close-AllInnerWindows $NoaProc
        return $outFile
    } catch {
        Close-NewExcelInstance $found $existingExcelPids
        throw
    }
}

$ExitCode = 1
$BannerForm = $null
$__batchFlag = $null
$lockAcquired = $false

try {
    $busyReason = Test-EstimatesDesktopBusy
    if ($busyReason) {
        Log-Step "SKIP: Desktop busy ($busyReason) - exit 10"
        exit 10
    }

    if (-not (Get-Command Enter-NoaReady -ErrorAction SilentlyContinue)) {
        . (Join-Path $RobotDir "NOA_RobotCore.ps1")
    }

    if (-not (Enter-BakaiRobotLock -FarmId $script:BakaiFarmId)) {
        Log-Step "SKIP: NOA robot lock busy - exit 10"
        exit 10
    }
    $lockAcquired = $true

    $__batchFlag = Enter-BakaiBatchApprovalScope
    $BannerForm = Start-Banner

    $subj = U @(0x05D9,0x05D9,0x05E6,0x05D5,0x05D0,0x0020,0x05D0,0x05D5,0x05DE,0x05D3,0x05E0,0x05D9,0x0020,0x05D4,0x05D5,0x05E8,0x05E9,0x05D4,0x0020,0x0028,0x05E0,0x05E2,0x05D4,0x0029)
    Log-Step "Bakai2_EstimatesExport ($Only) - waiting 10s pre-run confirmation"
    if (Get-Command Invoke-BakaiPreRunApproval -ErrorAction SilentlyContinue) {
        if (-not (Invoke-BakaiPreRunApproval -Subject $subj -WaitSeconds 10 -ApproveGraceSeconds 2)) {
            Log-Step "Pre-run confirmation declined or user active (exit 9)"
            $ExitCode = 9
            try { Hide-Banner } catch {}
            $resArgs = @("-Only", $Only)
            if ($ExportDir) { $resArgs += @("-ExportDir", $ExportDir) }
            if ($ConfigPath) { $resArgs += @("-ConfigPath", $ConfigPath) }
            [void](Register-BakaiResumeTask -TaskName "BakAI2-Resume-EstimatesExport" -ScriptPath $MyInvocation.MyCommand.Path -ScriptArgs $resArgs -IdleMinutes 5)
            exit 9
        }
    } else {
        Pump 5000
    }

    Enable-HumanGuard
    Get-Process excel -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -eq 0 } | Stop-Process -Force -ErrorAction SilentlyContinue

    if (-not (Test-Path -LiteralPath $ExportDir)) {
        New-Item -ItemType Directory -Path $ExportDir -Force | Out-Null
    }

    Log-Step "Connecting to NOA..."
    $proc = Connect-Noa
    if (-not $proc) { throw "Connect-Noa failed" }
    Pump 1200
    $proc = Get-Process noa -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    $script:NoaHwnd = Get-NoaMainHandle $proc
    Log-Step "NOA attached (PID=$($proc.Id)) frame=$script:NoaHwnd"

    # Hebrew title needles matching exact NOA screen titles in Excel A1:
    # cows: "פרות ועגלות", bulls: "עבור פרים"
    $needleCows  = U @(0x05E4,0x05E8,0x05D5,0x05EA,0x0020,0x05D5,0x05E2,0x05D2,0x05DC,0x05D5,0x05EA)
    $needleBulls = U @(0x05E2,0x05D1,0x05D5,0x05E8,0x0020,0x05E4,0x05E8,0x05D9,0x05DD)

    $targets = @()
    if ($Only -eq "cows" -or $Only -eq "both") {
        $targets += [pscustomobject]@{
            Key = "cows"; Cmd = 10152; Prefix = "noa_cows_est"
            Needle = $needleCows; MinRows = 50; MinCols = 20; WaitSec = $WaitCowsSeconds
        }
    }
    if ($Only -eq "bulls" -or $Only -eq "both") {
        $targets += [pscustomobject]@{
            Key = "bulls"; Cmd = 10151; Prefix = "noa_bulls_est"
            Needle = $needleBulls; MinRows = 20; MinCols = 20; WaitSec = $WaitBullsSeconds
        }
    }

    $failed = New-Object System.Collections.Generic.List[string]
    foreach ($t in $targets) {
        try {
            $null = Export-EstimatesTarget $proc $t
        } catch {
            Log-Step "ERROR [$($t.Key)]: $($_.Exception.Message)"
            $failed.Add($t.Key)
            try { Close-AllInnerWindows $proc } catch {}
        }
    }

    if ($failed.Count -gt 0) {
        Log-Step ("FAILED estimates targets: " + ($failed -join ", "))
        $ExitCode = 1
    } else {
        Unregister-BakaiResumeTask -TaskName "BakAI2-Resume-EstimatesExport"
        $ExitCode = 0
    }
} catch {
    Log-Step "ERROR: $($_.Exception.Message)"
    $ExitCode = 1
} finally {
    if ($lockAcquired) { try { Exit-BakaiRobotLock } catch {} }
    Exit-BakaiBatchApprovalScope $__batchFlag
    if ($BannerForm) { try { $BannerForm.Close(); $BannerForm.Dispose() } catch {} }
}
exit $ExitCode
