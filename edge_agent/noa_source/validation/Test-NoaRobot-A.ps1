param([string]$Path)
$ErrorActionPreference='Stop'
$t = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
$bytes = [System.IO.File]::ReadAllBytes($Path)
$bom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
$crlf = $t.Contains("`r`n")
$er=$null;$tk=$null
[System.Management.Automation.Language.Parser]::ParseFile($Path,[ref]$tk,[ref]$er)|Out-Null
$parseOk = ($er.Count -eq 0)
$badTypo = ([string][char]0x05D2 + [char]0x05D5 + [char]0x05D2 + [char]0x05E2 + [char]0x05D5)
$badTypo2 = ([string][char]0x05DE + [char]0x05E1 + [char]0x05D5 + [char]0x05DB + [char]0x05DE + [char]0x05EA)
$th = 0
$m = [regex]::Match($t, 'MOUSE_THRESHOLD_PX\s*=\s*(\d+)')
if($m.Success){ $th = [int]$m.Groups[1].Value }
# R05/R22 (27/11/2026): the guard limit that actually runs is the core's. A robot that declares
# its own smaller limit silently lowers it, so the check reads both and never trusts the robot alone.
$coreTh = 0
$ct = ''
$corePath = Join-Path (Split-Path -Parent $Path) 'NOA_RobotCore.ps1'
if(Test-Path -LiteralPath $corePath){
  $ct = [IO.File]::ReadAllText($corePath)
  $cm = [regex]::Match($ct, '__bk_MouseLimitPx\s*=\s*(\d+)')
  if($cm.Success){ $coreTh = [int]$cm.Groups[1].Value }
}
$effTh = $th
if($effTh -le 0){ $effTh = $coreTh }
$res = @()
function Add($id,$ok,$msg){ $script:res += [pscustomobject]@{Id=$id; Ok=$ok; Msg=$msg} }
Add 'R01' $bom 'UTF-8 with BOM'
Add 'R02' $crlf 'CRLF line endings'
Add 'R03' $parseOk ('parse clean (' + $er.Count + ' errors)')
Add 'R04' (-not ($t -match 'LastInput|GetLastInputInfo')) 'no global LastInput guard'
Add 'R05' ($effTh -ge 250) ('mouse threshold = ' + $effTh + ' (robot=' + $th + ' core=' + $coreTh + ')')
Add 'R06' (-not ($t -match 'Ctrl\+F4|%\{F4\}|\{F4\}')) 'no Ctrl+F4'
Add 'R07' (-not ($t -match 'SendKeys')) 'no raw SendKeys'
Add 'R08' ($t -match 'VirtualScreen|NOA_RobotCore') 'banner on all screens or core'
Add 'R09' (-not ($t.Contains($badTypo) -or $t.Contains($badTypo2))) 'no known banner typos'
Add 'R10' ($t -match 'Assert-BakaiFarm') 'farm identity check'
Add 'R11' (($t -match 'hlv') -or ($t -match 'Start-NoaSession|Start-NoaExport')) 'starts NOA when closed (core or own)'
Add 'R12' ($t -match 'NOA_RobotCore') 'imports shared core'
Add 'R13' (-not ($t -match 'ShowWindow\([^)]*,\s*3\)|SW_MAXIMIZE')) 'never maximizes the NOA window'
Add 'R14' (-not ($t -match 'PostMessage\([^)]*0x0010|CloseChildren|CloseOwn')) 'no private window-close logic'
# ---- rule 7 (owner 24/11/2026): stages 1-4 are one shared procedure in the core ----
Add 'R15' ($t -match 'Start-NoaSession|Start-NoaExport') 'calls the shared session (stages 1-4)'
Add 'R16' (-not ($t -match 'FromArgb\(\s*200\s*,\s*0\s*,\s*0\s*\)')) 'no private banner window'
Add 'R17' (-not ($t -match 'Start-Process[^\n]*noa\.exe')) 'no private NOA launch'
Add 'R18' (-not ($t -match 'Get-Process\s+noa[^\n]*MainWindowHandle')) 'no private NOA startup by main window'
Add 'R19' (-not ($t -match 'function\s+Show-Banner')) 'never shadows the core banner function'
Add 'R20' ($t -match "'MilkDaily'\s*=\s*'[^']+'") 'single-report mode carries its report name'
Add 'R21' ($t -match 'exit 47') 'refuses to select a report when the name is empty'
Add 'R22' (($th -le 0) -or ($coreTh -le 0) -or ($th -ge $coreTh)) ('robot does not declare a mouse limit below the core (' + $th + ' vs ' + $coreTh + ')')
$guardPath = Join-Path (Split-Path -Parent $Path) 'Bakai_FarmGuard.ps1'
$shadow = @()
if(Test-Path -LiteralPath $guardPath){
  $gt = [IO.File]::ReadAllText($guardPath)
  foreach($fn in @('Test-Human','Test-Keyboard','Send','Wait-Safe')){
    if($gt -match ('function\s+' + [regex]::Escape($fn) + '\b')){ $shadow += $fn }
  }
}
$shadowNote = ''
if($shadow.Count -gt 0){ $shadowNote = ' [' + ($shadow -join ',') + ']' }
Add 'R23' ($shadow.Count -eq 0) ('farm guard does not shadow the core guard functions' + $shadowNote)

# ---- #908 (29/11/2026, owner-approved): the gaps found in the MilkDaily review are checks now ----
# R25 is a CORE property (every robot inherits it); R24 and R26-R30 are scoped to the MilkDaily/W257
# robot so that robots which were not part of this patch keep their existing result.
$isMilk = ($t -match "'MilkDaily'\s*=\s*'")
# R24: an export robot starts through Start-NoaExport (shared session + stale Excel/save-dialog cleanup),
# never the bare Start-NoaSession.
Add 'R24' ((-not $isMilk) -or ($t -match 'Start-NoaExport')) 'MilkDaily starts through Start-NoaExport'
# R25: the core must fail closed when the banner cannot be shown - before any NOA window, key or click.
$bannerClosed = ($ct -match 'if\s*\(\s*-not\s*\(Show-Banner[\s\S]{0,400}?exit 20')
Add 'R25' (($ct -eq '') -or (($ct -notmatch 'running without a banner') -and $bannerClosed)) 'core fails closed when the banner is unavailable (exit 20)'
# R26: Ctrl+E is read by the report grid, so it must be preceded by a grid-focus verification.
$ceIdx = $t.IndexOf('Ctrl-Phys-Key 0x45')
$gfIdx = $t.IndexOf('Assert-NoaGridFocus')
Add 'R26' ((-not $isMilk) -or ($ceIdx -lt 0) -or ($gfIdx -ge 0 -and $gfIdx -lt $ceIdx)) 'Ctrl+E is gated by report-grid focus verification'
# R27: that gate lives in the core - a robot must not carry its own copy of it.
Add 'R27' ((-not $isMilk) -or (-not ($t -match 'function\s+Focus-NoaGrid|function\s+Assert-NoaGridFocus|class\s+BkGridFocus'))) 'no private copy of the core grid-focus gate'
# R28: same for the focus guard (core 1.14.0+ rejects the NOA status strip that swallows keys).
Add 'R28' ((-not $isMilk) -or (-not ($t -match 'function\s+Test-NoaFocus|function\s+Restore-Focus'))) 'no private copy of the core focus guard'
# R29: W257 must COMPARE the date field readback with the requested 12 digits, not only log it.
Add 'R29' ((-not $isMilk) -or (($t -match '\$dateGot\s*-ne\s*\$dateWant') -or ($t -match 'Assert-NoaDateRange \$dlg \$FromDigits \$ToDigits'))) 'W257 date range is verified before Show (core gate or explicit comparison)'
# R30: and it must verify the expected report window before exporting.
Add 'R30' ((-not $isMilk) -or ($t -match 'Test-TitleClose\s+\$tt\s+\$wantTitle')) 'W257 verifies the expected report title before Ctrl+E'

# ---- #909 (29/11/2026): the W257 date readback must be honest, shared and fail closed ----
# R31: the core reads another process's control with WM_GETTEXT through SendMessageTimeout. GetWindowText
# is structurally blind outside our own process (NOA_Import_VetVisit v2.9, 29/10/2026) - that was #909.
$coreWm = (($ct -match 'SendMessageTimeout') -and ($ct -match '0x000D'))
Add 'R31' (($ct -eq '') -or $coreWm) 'core reads fields with WM_GETTEXT (SendMessageTimeout)'
# R32: the gate and its pure decision live in the core, so no robot carries its own copy.
Add 'R32' (($ct -eq '') -or (($ct -match 'function\s+Assert-NoaDateRange') -and ($ct -match 'function\s+Test-NoaDateValues'))) 'core owns the W257 date gate (Assert-NoaDateRange/Test-NoaDateValues)'
# R33: the robot calls the shared gate BEFORE Show.
$gateIdx = $t.IndexOf('Assert-NoaDateRange $dlg $FromDigits $ToDigits')
$showIdx = $t.IndexOf('TAB + ENTER sent to show the report')
Add 'R33' ((-not $isMilk) -or ($gateIdx -ge 0 -and ($showIdx -lt 0 -or $gateIdx -lt $showIdx))) 'W257 date gate runs before Show'
# R34: and a failed gate exits 41 inside that branch - Show is never reached.
$gateBlock = ''
if($gateIdx -ge 0){ $gateBlock = $t.Substring($gateIdx, [Math]::Min(700, $t.Length - $gateIdx)) }
Add 'R34' ((-not $isMilk) -or ($gateBlock -match 'exit 41')) 'a failed date gate exits 41 before Show'
# R35: no GetWindowText readback of the date field is left in the robot (the #909 defect itself).
Add 'R35' ((-not $isMilk) -or (-not ($t -match '\[SG\]::Text\(\$edits'))) 'no GetWindowText readback of the date field'
# R36: the decision rejects empty and wrong values (behaviour is exercised by Test-W257Gate.ps1).
$coreDec = ''
if($ct -ne ''){
  $m2 = [regex]::Match($ct, '(?s)function\s+Test-NoaDateValues\s*\{.*?\n\}')
  if($m2.Success){ $coreDec = $m2.Value }
}
Add 'R36' (($ct -eq '') -or (($coreDec -match "Reason='empty'") -and ($coreDec -match "Reason='wrong'"))) 'date gate rejects empty and wrong values'
# R37: the date fields stay keyboard-only - no WM_SETTEXT/Put bypass into them.
Add 'R37' ((-not $isMilk) -or (-not ($t -match 'Set-ControlText\s+\$edits|Put\(\$edits'))) 'date fields are typed by keyboard only (no WM_SETTEXT bypass)'
# ---- #909 v57 (29/11/2026): measured 320013 09:48 - a correct screen, one unreadable box ----
# R38: the W257 range is no longer typed as one 12-digit burst. The burst is what left the start box
# unreadable at gate time, because PowerBuilder keeps an edit window only for the focused column.
Add 'R38' ((-not $isMilk) -or (-not ($t -match 'Send\s+\(\$FromDigits\s*\+\s*\$ToDigits\)'))) 'W257 range is not typed as one 12-digit burst'
# R39 (#909 v58, measured 29/11/2026 09:07): the caret AUTO-ADVANCES to the end box, so a date is
# read from the handle of the box it was typed into - never from "the box that owns the keyboard".
# The pair is captured by role and handed to the shared date gate as observed evidence.
$roleCapture = $t -match 'Capture-NoaDatePair\s+\$dlg\s+\$startBox\s+\$endBox'
$boxRead = $t -match 'Read-NoaDateBox\s+\$dlg\s+\$startBox'
Add 'R39' ((-not $isMilk) -or ($roleCapture -and $boxRead -and ($t -match '-Observed\s+\$observed'))) ('each date is read from its own box and handed to the gate (capture=' + [bool]$roleCapture + ' boxRead=' + [bool]$boxRead + ')')
# R40: the gate accepts those observed reads but still demands live agreement - an observed value
# alone is not evidence. Both failure reasons live in the core, so no robot can weaken it.
Add 'R40' (($ct -eq '') -or (($ct -match '\[string\[\]\]\$Observed') -and ($ct -match "Reason='unreadable'") -and ($ct -match "Reason='drift'"))) 'core gate merges observed reads and still requires live agreement'
# R41 (#909 v58): the ROLE gate is the shared core's, it runs BEFORE the shared date gate and before
# Show, and a value that came from the wrong box is refused there (the 291126 shape).
$roleGateIdx = $t.IndexOf('Assert-NoaDateRoles $rolePair $FromDigits $ToDigits')
$roleExit = ''
if($roleGateIdx -ge 0){ $roleExit = $t.Substring($roleGateIdx, [Math]::Min(400, $t.Length - $roleGateIdx)) }
$rolePure = ''
if($ct -ne ''){
  $m3 = [regex]::Match($ct, '(?s)function\s+Test-NoaDateRoleValues\s*\{.*?\n\}')
  if($m3.Success){ $rolePure = $m3.Value }
}
Add 'R41' ((-not $isMilk) -or (($roleGateIdx -ge 0) -and ($roleGateIdx -lt $gateIdx) -and ($roleExit -match 'exit 41') -and ($rolePure -match "Reason='samebox'") -and ($rolePure -match "Reason='incomplete'"))) 'the shared role gate runs before Show and refuses a wrong-box value'
$fail = @($res | Where-Object { -not $_.Ok })
Write-Host ('--- ' + (Split-Path $Path -Leaf) + ' ---')
foreach($r in $res){ Write-Host ('  ' + $r.Id + ' ' + $(if($r.Ok){'PASS'}else{'FAIL'}) + '  ' + $r.Msg) }
if($fail.Count -eq 0){ Write-Host 'RESULT: PASS'; exit 0 } else { Write-Host ('RESULT: FAIL ' + (($fail | ForEach-Object { $_.Id }) -join ',')); exit 1 }