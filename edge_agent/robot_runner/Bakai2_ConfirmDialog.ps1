# Bakai2_ConfirmDialog.ps1
# Shared 10-second pre-run interactive confirmation dialog for all BakAI-II UI robots (NOA & AfiFarm).
# - Shows a 10s countdown with "Approve & Start (2s)" and "Later (wait 5m idle)" buttons.
# - Mouse moves inside the 10s window are allowed so the user can click a button cleanly.
# - Clicking Approve: marks batch approval file (if in a batch), waits 2s so user releases mouse, returns $true.
# - Clicking Later: returns $false immediately (caller exits 9 and schedules 5m idle resume).
# - If 10s expires with no click: returns $false if any mouse/keyboard input occurred during the 10s, else $true.

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

if (-not ('BkConfirmIdleApi' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class BkConfirmIdleApi {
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

if (-not ('BkConfirmDialogForm' -as [type])) {
    Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @"
using System.Windows.Forms;
public class BkConfirmDialogForm : Form {
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams {
        get {
            var cp = base.CreateParams;
            // WS_EX_NOACTIVATE | WS_EX_TOPMOST (clickable buttons, NO WS_EX_TRANSPARENT)
            cp.ExStyle |= 0x08000000 | 0x00000008;
            return cp;
        }
    }
}
"@
}

function Join-BkDlgChars([int[]]$Codes) {
    return (-join ($Codes | ForEach-Object { [char]$_ }))
}

function Mark-BakaiBatchApproved {
    if (-not [string]::IsNullOrWhiteSpace($env:BAKAI_BATCH_APPROVED_FILE)) {
        try {
            Set-Content -LiteralPath $env:BAKAI_BATCH_APPROVED_FILE -Value "approved" -Encoding UTF8 -ErrorAction SilentlyContinue
        } catch {}
    }
}

function Invoke-BakaiPreRunApproval {
    param(
        [string]$Subject = "BakAI-II Robot",
        [int]$WaitSeconds = 10,
        [int]$ApproveGraceSeconds = 2,
        [scriptblock]$PumpCallback = $null
    )

    if (-not [string]::IsNullOrWhiteSpace($env:BAKAI_BATCH_APPROVED_FILE) -and (Test-Path -LiteralPath $env:BAKAI_BATCH_APPROVED_FILE)) {
        return $true
    }
    if ($env:NOA_NO_BANNER -eq '1') {
        Mark-BakaiBatchApproved
        return $true
    }

    $baseInputMs = [BkConfirmIdleApi]::LastInputMs()

    # Hebrew labels built via Unicode codepoints for Windows PowerShell 5.1 UTF-8/no-BOM safety
    $tHeader = Join-BkDlgChars @(0x05D0,0x05D9,0x05E9,0x05D5,0x05E8,0x0020,0x05D4,0x05E4,0x05E2,0x05DC,0x05EA,0x0020,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x0042,0x0061,0x006B,0x0041,0x0049,0x002D,0x0049,0x0049)
    $tBody   = Join-BkDlgChars @(0x05D4,0x05E8,0x05D5,0x05D1,0x05D5,0x05D8,0x0020,0x05DE,0x05D5,0x05DB,0x05DF,0x0020,0x05DC,0x05D4,0x05EA,0x05D7,0x05D9,0x05DC,0x002E,0x0020,0x05D4,0x05D0,0x05DD,0x0020,0x05DC,0x05D0,0x05E9,0x05E8,0x0020,0x05D4,0x05E4,0x05E2,0x05DC,0x05D4,0x0020,0x05E2,0x05DB,0x05E9,0x05D9,0x05D5,0x0020,0x05D0,0x05D5,0x0020,0x05DC,0x05D3,0x05D7,0x05D5,0x05EA,0x0020,0x05DC,0x05DE,0x05D0,0x05D5,0x05D7,0x05E8,0x0020,0x05D9,0x05D5,0x05EA,0x05E8,0x003F)
    $tCountPfx = Join-BkDlgChars @(0x05DE,0x05EA,0x05D7,0x05D9,0x05DC,0x0020,0x05D1,0x05E2,0x05D5,0x05D3,0x0020)
    $tSecWord  = Join-BkDlgChars @(0x05E9,0x05E0,0x05D9,0x05D5,0x05EA)
    $tBtnOk    = Join-BkDlgChars @(0x05D0,0x05E9,0x05E8,0x0020,0x05D5,0x05D4,0x05E4,0x05E2,0x05DC,0x0020,0x0028,0x0032,0x0020,0x05E9,0x05E0,0x05F3,0x0029)
    $tBtnLater = Join-BkDlgChars @(0x05DE,0x05D0,0x05D5,0x05D7,0x05E8,0x0020,0x05D9,0x05D5,0x05EA,0x05E8,0x0020,0x0028,0x0035,0x0020,0x05D3,0x05E7,0x05F3,0x0020,0x05E9,0x05E7,0x05D8,0x0029)
    $tGraceMsg = Join-BkDlgChars @(0x05DE,0x05D0,0x05D5,0x05E9,0x05E8,0x0021,0x0020,0x05E9,0x05D7,0x05E8,0x05E8,0x0020,0x05E2,0x05DB,0x05D1,0x05E8,0x002F,0x05DE,0x05E7,0x05DC,0x05D3,0x05EA,0x0020,0x2014,0x0020,0x05DE,0x05EA,0x05D7,0x05D9,0x05DC,0x0020,0x05D1,0x05E2,0x05D5,0x05D3,0x0020)

    $form = $null
    $script:__bk_DlgDecision = ""
    try {
        $scr = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
        $w = 560
        $h = 220
        $form = New-Object BkConfirmDialogForm
        $form.FormBorderStyle = 'FixedDialog'
        $form.ControlBox = $false
        $form.TopMost = $true
        $form.ShowInTaskbar = $false
        $form.StartPosition = 'Manual'
        $form.RightToLeft = 'Yes'
        $form.BackColor = [System.Drawing.Color]::White
        $form.Width = $w
        $form.Height = $h
        $form.Left = $scr.Left + [int](($scr.Width - $w) / 2)
        $form.Top = $scr.Top + [Math]::Max(18, [int](($scr.Height - $h) / 3))

        $pnlTop = New-Object System.Windows.Forms.Panel
        $pnlTop.BackColor = [System.Drawing.Color]::FromArgb(185, 28, 28)
        $pnlTop.Dock = 'Top'
        $pnlTop.Height = 46

        $lblHead = New-Object System.Windows.Forms.Label
        $lblHead.Text = $tHeader
        $lblHead.ForeColor = [System.Drawing.Color]::White
        $lblHead.Font = New-Object System.Drawing.Font('Segoe UI', 14, [System.Drawing.FontStyle]::Bold)
        $lblHead.Dock = 'Fill'
        $lblHead.TextAlign = 'MiddleCenter'
        $pnlTop.Controls.Add($lblHead)

        $lblSubj = New-Object System.Windows.Forms.Label
        $lblSubj.Text = $Subject
        $lblSubj.ForeColor = [System.Drawing.Color]::FromArgb(30, 41, 59)
        $lblSubj.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold)
        $lblSubj.SetBounds(16, 54, $w - 36, 22)
        $lblSubj.TextAlign = 'MiddleCenter'

        $lblBody = New-Object System.Windows.Forms.Label
        $lblBody.Text = $tBody
        $lblBody.ForeColor = [System.Drawing.Color]::FromArgb(51, 65, 85)
        $lblBody.Font = New-Object System.Drawing.Font('Segoe UI', 10.5)
        $lblBody.SetBounds(16, 78, $w - 36, 24)
        $lblBody.TextAlign = 'MiddleCenter'

        $lblCount = New-Object System.Windows.Forms.Label
        $lblCount.Text = "$tCountPfx $WaitSeconds $tSecWord..."
        $lblCount.ForeColor = [System.Drawing.Color]::FromArgb(185, 28, 28)
        $lblCount.Font = New-Object System.Drawing.Font('Segoe UI', 13, [System.Drawing.FontStyle]::Bold)
        $lblCount.SetBounds(16, 108, $w - 36, 30)
        $lblCount.TextAlign = 'MiddleCenter'

        $btnOk = New-Object System.Windows.Forms.Button
        $btnOk.Text = $tBtnOk
        $btnOk.BackColor = [System.Drawing.Color]::FromArgb(21, 128, 61)
        $btnOk.ForeColor = [System.Drawing.Color]::White
        $btnOk.FlatStyle = 'Flat'
        $btnOk.FlatAppearance.BorderSize = 0
        $btnOk.Font = New-Object System.Drawing.Font('Segoe UI', 11, [System.Drawing.FontStyle]::Bold)
        $btnOk.TabStop = $false
        $btnOk.SetBounds(290, 150, 230, 42)
        $btnOk.Add_Click({ $script:__bk_DlgDecision = "approve" })

        $btnLater = New-Object System.Windows.Forms.Button
        $btnLater.Text = $tBtnLater
        $btnLater.BackColor = [System.Drawing.Color]::FromArgb(71, 85, 105)
        $btnLater.ForeColor = [System.Drawing.Color]::White
        $btnLater.FlatStyle = 'Flat'
        $btnLater.FlatAppearance.BorderSize = 0
        $btnLater.Font = New-Object System.Drawing.Font('Segoe UI', 11, [System.Drawing.FontStyle]::Bold)
        $btnLater.TabStop = $false
        $btnLater.SetBounds(36, 150, 230, 42)
        $btnLater.Add_Click({ $script:__bk_DlgDecision = "postpone" })

        $form.Controls.Add($pnlTop)
        $form.Controls.Add($lblSubj)
        $form.Controls.Add($lblBody)
        $form.Controls.Add($lblCount)
        $form.Controls.Add($btnOk)
        $form.Controls.Add($btnLater)

        $form.Show()
        $form.Refresh()
        $pnlTop.Refresh()
        [System.Windows.Forms.Application]::DoEvents()

        $deadline = (Get-Date).AddSeconds([Math]::Max(1, $WaitSeconds))
        $lastShown = -1
        while ((Get-Date) -lt $deadline) {
            if ($script:__bk_DlgDecision) { break }
            $rem = [int][Math]::Ceiling(($deadline - (Get-Date)).TotalSeconds)
            if ($rem -lt 0) { $rem = 0 }
            if ($rem -ne $lastShown) {
                $lblCount.Text = "$tCountPfx $rem $tSecWord..."
                $lblCount.Refresh()
                $lastShown = $rem
            }
            try { $form.TopMost = $true; $form.Update() } catch {}
            try { [System.Windows.Forms.Application]::DoEvents() } catch {}
            if ($PumpCallback) { try { & $PumpCallback } catch {} }
            Start-Sleep -Milliseconds 50
        }

        if ($script:__bk_DlgDecision -eq "postpone") {
            return $false
        }

        if ($script:__bk_DlgDecision -eq "approve") {
            $btnOk.Enabled = $false
            $btnLater.Enabled = $false
            $grace = [Math]::Max(1, $ApproveGraceSeconds)
            $gEnd = (Get-Date).AddSeconds($grace)
            $lastG = -1
            while ((Get-Date) -lt $gEnd) {
                $gRem = [int][Math]::Ceiling(($gEnd - (Get-Date)).TotalSeconds)
                if ($gRem -ne $lastG) {
                    $lblCount.ForeColor = [System.Drawing.Color]::FromArgb(21, 128, 61)
                    $lblCount.Text = "$tGraceMsg $gRem $tSecWord..."
                    $lastG = $gRem
                }
                try { [System.Windows.Forms.Application]::DoEvents() } catch {}
                Start-Sleep -Milliseconds 50
            }
            Mark-BakaiBatchApproved
            return $true
        }

        # 10s elapsed without clicking either button:
        # Check whether any human mouse/keyboard activity occurred during the 10s countdown.
        $nowInputMs = [BkConfirmIdleApi]::LastInputMs()
        if ($baseInputMs -ge 0 -and $nowInputMs -ge 0 -and $nowInputMs -ne $baseInputMs) {
            return $false
        }
        Mark-BakaiBatchApproved
        return $true
    } finally {
        try {
            if ($form -and -not $form.IsDisposed) {
                $form.Close()
                $form.Dispose()
            }
        } catch {}
        try { [System.Windows.Forms.Application]::DoEvents() } catch {}
    }
}
