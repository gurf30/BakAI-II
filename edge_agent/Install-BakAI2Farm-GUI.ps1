<#
.SYNOPSIS
    BakAI-II Graphical Step-by-Step Windows Farm Installer & Diagnostics Wizard.
    Supports importing a JSON seed from /app/install/, checking versions/licenses,
    configuring farm_identity.json & scheduled tasks, running onboarding, and verifying cloud status.
#>
param(
    [string]$ConfigPath = "C:\BakAI2_Data\config\farm_identity.json",
    [string]$SeedFile = ""
)

if ([System.Threading.Thread]::CurrentThread.ApartmentState -ne [System.Threading.ApartmentState]::STA) {
    $argsList = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "-ConfigPath", $ConfigPath)
    if ($SeedFile) { $argsList += @("-SeedFile", $SeedFile) }
    $p = Start-Process -FilePath "powershell.exe" -ArgumentList $argsList -Wait -PassThru
    exit $p.ExitCode
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PrereqScript = Join-Path $PSScriptRoot "Check-BakAI2Prereqs.ps1"
$TaskSetupScript = Join-Path $PSScriptRoot "setup_scheduled_tasks.ps1"
$CattleEyeScript = Join-Path $PSScriptRoot "Setup-CattleEye.ps1"
$EdgeScript = Join-Path $PSScriptRoot "bakai_edge_agent.py"
$OnboardingScript = Join-Path $PSScriptRoot "robot_runner\Run-FarmOnboarding.ps1"
$AfimilkScript = Join-Path $PSScriptRoot "robot_runner\Run-AfimilkLactation.ps1"
$EnvPath = Join-Path $RepoRoot ".env.local"

$FontMain = New-Object System.Drawing.Font("Segoe UI", 9.5)
$FontBold = New-Object System.Drawing.Font("Segoe UI", 10, [System.Drawing.FontStyle]::Bold)
$FontTitle = New-Object System.Drawing.Font("Segoe UI", 13, [System.Drawing.FontStyle]::Bold)
$FontMono = New-Object System.Drawing.Font("Consolas", 9)

$BrandNavy = [System.Drawing.Color]::FromArgb(27, 54, 93)
$BgCream = [System.Drawing.Color]::FromArgb(247, 245, 239)

$form = New-Object System.Windows.Forms.Form
$form.Text = "BakAI-II — אשף התקנת רפת ובדיקת מצב"
$form.Size = New-Object System.Drawing.Size(920, 680)
$form.StartPosition = "CenterScreen"
$form.RightToLeft = [System.Windows.Forms.RightToLeft]::Yes
$form.RightToLeftLayout = $true
$form.BackColor = $BgCream
$form.Font = $FontMain

# Top Header
$hdr = New-Object System.Windows.Forms.Panel
$hdr.Dock = "Top"
$hdr.Height = 56
$hdr.BackColor = $BrandNavy
$form.Controls.Add($hdr)

$hdrLbl = New-Object System.Windows.Forms.Label
$hdrLbl.Text = "אשף התקנה שלב-אחר-שלב ובדיקת מערכת | BakAI-II"
$hdrLbl.ForeColor = [System.Drawing.Color]::White
$hdrLbl.Font = $FontTitle
$hdrLbl.AutoSize = $true
$hdrLbl.Location = New-Object System.Drawing.Point(16, 15)
$hdr.Controls.Add($hdrLbl)

# Bottom Log + Nav Bar
$navBar = New-Object System.Windows.Forms.Panel
$navBar.Dock = "Bottom"
$navBar.Height = 46
$navBar.BackColor = [System.Drawing.Color]::White
$form.Controls.Add($navBar)

$btnBack = New-Object System.Windows.Forms.Button
$btnBack.Text = "→ הקודם"
$btnBack.Size = New-Object System.Drawing.Size(110, 32)
$btnBack.Location = New-Object System.Drawing.Point(16, 7)
$navBar.Controls.Add($btnBack)

$btnNext = New-Object System.Windows.Forms.Button
$btnNext.Text = "הבא ←"
$btnNext.Size = New-Object System.Drawing.Size(110, 32)
$btnNext.Location = New-Object System.Drawing.Point(134, 7)
$btnNext.BackColor = $BrandNavy
$btnNext.ForeColor = [System.Drawing.Color]::White
$btnNext.FlatStyle = "Flat"
$navBar.Controls.Add($btnNext)

$lblStatus = New-Object System.Windows.Forms.Label
$lblStatus.Text = "מוכן"
$lblStatus.AutoSize = $true
$lblStatus.Location = New-Object System.Drawing.Point(265, 14)
$navBar.Controls.Add($lblStatus)

$logBox = New-Object System.Windows.Forms.TextBox
$logBox.Dock = "Bottom"
$logBox.Height = 120
$logBox.Multiline = $true
$logBox.ScrollBars = "Vertical"
$logBox.ReadOnly = $true
$logBox.Font = $FontMono
$logBox.RightToLeft = [System.Windows.Forms.RightToLeft]::No
$logBox.BackColor = [System.Drawing.Color]::FromArgb(15, 23, 42)
$logBox.ForeColor = [System.Drawing.Color]::FromArgb(226, 232, 240)
$form.Controls.Add($logBox)

function Write-GuiLog([string]$Msg) {
    $line = "[$(Get-Date -Format 'HH:mm:ss')] $Msg"
    $logBox.AppendText($line + [Environment]::NewLine)
    $lblStatus.Text = $Msg
    [System.Windows.Forms.Application]::DoEvents()
}

# TabControl (5 Steps)
$tabs = New-Object System.Windows.Forms.TabControl
$tabs.Dock = "Fill"
$tabs.Font = $FontBold
$form.Controls.Add($tabs)
$tabs.BringToFront()

$tp1 = New-Object System.Windows.Forms.TabPage("1. בדיקת מחשב ורישיונות")
$tp2 = New-Object System.Windows.Forms.TabPage("2. פרטי רפת ונתיבים")
$tp3 = New-Object System.Windows.Forms.TabPage("3. שמירה ומשימות מתוזמנות")
$tp4 = New-Object System.Windows.Forms.TabPage("4. טעינת עדר והיסטוריה")
$tp5 = New-Object System.Windows.Forms.TabPage("5. בדיקת מצב כוללת")
$tabs.TabPages.AddRange(@($tp1, $tp2, $tp3, $tp4, $tp5))

# === TAB 1: Prerequisites & License Check ===
$btnRunPrereq = New-Object System.Windows.Forms.Button
$btnRunPrereq.Text = "🔍 בדוק תוכנות, גרסאות ורישיונות עכשיו"
$btnRunPrereq.Size = New-Object System.Drawing.Size(270, 34)
$btnRunPrereq.Location = New-Object System.Drawing.Point(16, 12)
$btnRunPrereq.BackColor = $BrandNavy
$btnRunPrereq.ForeColor = [System.Drawing.Color]::White
$btnRunPrereq.FlatStyle = "Flat"
$tp1.Controls.Add($btnRunPrereq)

$btnInstallHttpx = New-Object System.Windows.Forms.Button
$btnInstallHttpx.Text = "📦 התקן חבילת httpx (Python)"
$btnInstallHttpx.Size = New-Object System.Drawing.Size(210, 34)
$btnInstallHttpx.Location = New-Object System.Drawing.Point(296, 12)
$tp1.Controls.Add($btnInstallHttpx)

$lvPrereq = New-Object System.Windows.Forms.ListView
$lvPrereq.View = "Details"
$lvPrereq.FullRowSelect = $true
$lvPrereq.GridLines = $true
$lvPrereq.Font = $FontMain
$lvPrereq.Location = New-Object System.Drawing.Point(16, 56)
$lvPrereq.Size = New-Object System.Drawing.Size(860, 320)
[void]$lvPrereq.Columns.Add("רכיב", 190)
[void]$lvPrereq.Columns.Add("סטטוס", 140)
[void]$lvPrereq.Columns.Add("פרטים / גרסה / מיקום", 520)
$tp1.Controls.Add($lvPrereq)

# === TAB 2: Identity & Paths ===
$btnImportSeedClip = New-Object System.Windows.Forms.Button
$btnImportSeedClip.Text = "📋 הדבק חבילת הגדרות מהפורטל (Clipboard)"
$btnImportSeedClip.Size = New-Object System.Drawing.Size(290, 32)
$btnImportSeedClip.Location = New-Object System.Drawing.Point(16, 12)
$btnImportSeedClip.BackColor = $BrandNavy
$btnImportSeedClip.ForeColor = [System.Drawing.Color]::White
$btnImportSeedClip.FlatStyle = "Flat"
$tp2.Controls.Add($btnImportSeedClip)

$btnImportSeedFile = New-Object System.Windows.Forms.Button
$btnImportSeedFile.Text = "📂 טען מקובץ JSON..."
$btnImportSeedFile.Size = New-Object System.Drawing.Size(170, 32)
$btnImportSeedFile.Location = New-Object System.Drawing.Point(316, 12)
$tp2.Controls.Add($btnImportSeedFile)

$fields = @{}
function Add-FieldRow([System.Windows.Forms.TabPage]$Page, [string]$Key, [string]$Label, [int]$Y, [string]$DefaultVal = "", [string]$BrowseType = "", [switch]$Masked) {
    $lbl = New-Object System.Windows.Forms.Label
    $lbl.Text = $Label
    $lbl.Location = New-Object System.Drawing.Point(16, ($Y + 4))
    $lbl.Size = New-Object System.Drawing.Size(210, 22)
    $Page.Controls.Add($lbl)

    $tb = New-Object System.Windows.Forms.TextBox
    $tb.Text = $DefaultVal
    $tb.Location = New-Object System.Drawing.Point(235, $Y)
    $tb.Size = New-Object System.Drawing.Size(550, 26)
    $tb.RightToLeft = [System.Windows.Forms.RightToLeft]::No
    if ($Masked) { $tb.UseSystemPasswordChar = $true }
    $Page.Controls.Add($tb)
    $fields[$Key] = $tb

    if ($BrowseType) {
        $b = New-Object System.Windows.Forms.Button
        $b.Text = "..."
        $b.Location = New-Object System.Drawing.Point(792, ($Y - 1))
        $b.Size = New-Object System.Drawing.Size(44, 28)
        $b.Add_Click({
            if ($BrowseType -eq "dir") {
                $d = New-Object System.Windows.Forms.FolderBrowserDialog
                if ($tb.Text -and (Test-Path -LiteralPath $tb.Text)) { $d.SelectedPath = $tb.Text }
                if ($d.ShowDialog() -eq "OK") { $tb.Text = $d.SelectedPath }
            } else {
                $d = New-Object System.Windows.Forms.OpenFileDialog
                if ($d.ShowDialog() -eq "OK") { $tb.Text = $d.FileName }
            }
        }.GetNewClosure())
        $Page.Controls.Add($b)
    }
}

Add-FieldRow $tp2 "farm_id" "מזהה משק (Farm ID):" 54 ""
Add-FieldRow $tp2 "farm_name" "שם הרפת (באנגלית):" 88 ""
Add-FieldRow $tp2 "backend_url" "כתובת שרת הענן / מקומי:" 122 "https://bakai-ii-cloud.onrender.com"
Add-FieldRow $tp2 "agent_api_key" "מפתח סוכן (Agent API Key):" 156 "" "" -Masked
Add-FieldRow $tp2 "data_root" "תיקיית נתונים ראשית:" 190 "C:\BakAI2_Data" "dir"
Add-FieldRow $tp2 "noa_exe" "קובץ הפעלת נעה (noa.exe):" 224 "$env:ProgramFiles\NOA\hlv\application\noa.exe" "file"
Add-FieldRow $tp2 "icba_source_path" "קובץ ICBA.DAT:" 258 "C:\Afimilk\ICBA\ICBA.DAT" "file"
Add-FieldRow $tp2 "afimilk_savefile_dir" "תיקיית SAVEFILE (אפיפארם):" 292 "C:\AFIFARM\SAVEFILE" "dir"
Add-FieldRow $tp2 "afimilk_onedrive_afishare_dir" "תיקיית AFIShare (התראות):" 326 (Join-Path $env:USERPROFILE "OneDrive\AIShare\AFIShare") "dir"

# === TAB 3: Save Config, Test Cloud, Scheduled Tasks ===
$chkCloudOnly = New-Object System.Windows.Forms.CheckBox
$chkCloudOnly.Text = "עבודה מול שרת הענן בלבד (ללא התקנת שרת FastAPI מקומי על מחשב זה)"
$chkCloudOnly.Checked = $true
$chkCloudOnly.AutoSize = $true
$chkCloudOnly.Location = New-Object System.Drawing.Point(20, 18)
$tp3.Controls.Add($chkCloudOnly)

$btnSaveAndTest = New-Object System.Windows.Forms.Button
$btnSaveAndTest.Text = "💾 1. שמור הגדרות ובדוק חיבור לענן"
$btnSaveAndTest.Size = New-Object System.Drawing.Size(280, 38)
$btnSaveAndTest.Location = New-Object System.Drawing.Point(20, 56)
$btnSaveAndTest.BackColor = $BrandNavy
$btnSaveAndTest.ForeColor = [System.Drawing.Color]::White
$btnSaveAndTest.FlatStyle = "Flat"
$tp3.Controls.Add($btnSaveAndTest)

$btnRegTasks = New-Object System.Windows.Forms.Button
$btnRegTasks.Text = "⏰ 2. רשום משימות מתוזמנות ב-Windows"
$btnRegTasks.Size = New-Object System.Drawing.Size(280, 38)
$btnRegTasks.Location = New-Object System.Drawing.Point(316, 56)
$tp3.Controls.Add($btnRegTasks)

$btnSetupCattleEye = New-Object System.Windows.Forms.Button
$btnSetupCattleEye.Text = "📹 הגדר CattleEye (אופציונלי)"
$btnSetupCattleEye.Size = New-Object System.Drawing.Size(220, 38)
$btnSetupCattleEye.Location = New-Object System.Drawing.Point(612, 56)
$tp3.Controls.Add($btnSetupCattleEye)

$lblConnResult = New-Object System.Windows.Forms.Label
$lblConnResult.Text = "לחץ 'שמור הגדרות ובדוק חיבור' ולאחר מכן 'רשום משימות מתוזמנות'."
$lblConnResult.Location = New-Object System.Drawing.Point(20, 112)
$lblConnResult.Size = New-Object System.Drawing.Size(830, 180)
$tp3.Controls.Add($lblConnResult)

# === TAB 4: Onboarding & History ===
$lblOnboardNote = New-Object System.Windows.Forms.Label
$lblOnboardNote.Text = "ודא שנעה ואפיפארם פתוחות על המסך לפני ההרצה. בזמן ריצת רובוט אין לגעת במקלדת/עכבר."
$lblOnboardNote.ForeColor = [System.Drawing.Color]::FromArgb(146, 64, 14)
$lblOnboardNote.Location = New-Object System.Drawing.Point(20, 18)
$lblOnboardNote.Size = New-Object System.Drawing.Size(840, 26)
$tp4.Controls.Add($lblOnboardNote)

$btnTestEdge = New-Object System.Windows.Forms.Button
$btnTestEdge.Text = "📤 הרץ בדיקת סוכן העלאה (Edge Agent)"
$btnTestEdge.Size = New-Object System.Drawing.Size(280, 40)
$btnTestEdge.Location = New-Object System.Drawing.Point(20, 56)
$tp4.Controls.Add($btnTestEdge)

$btnRunOnboard = New-Object System.Windows.Forms.Button
$btnRunOnboard.Text = "🐄 אונבורדינג מלא: עדר + טבלאות ייחוס + העלאה"
$btnRunOnboard.Size = New-Object System.Drawing.Size(340, 40)
$btnRunOnboard.Location = New-Object System.Drawing.Point(312, 56)
$btnRunOnboard.BackColor = $BrandNavy
$btnRunOnboard.ForeColor = [System.Drawing.Color]::White
$btnRunOnboard.FlatStyle = "Flat"
$tp4.Controls.Add($btnRunOnboard)

$btnRunAfiHist = New-Object System.Windows.Forms.Button
$btnRunAfiHist.Text = "📈 השלם היסטוריית תחלובה מאפיפארם (-AllHerd)"
$btnRunAfiHist.Size = New-Object System.Drawing.Size(340, 40)
$btnRunAfiHist.Location = New-Object System.Drawing.Point(20, 110)
$tp4.Controls.Add($btnRunAfiHist)

# === TAB 5: Live Verification ===
$btnCheckAll = New-Object System.Windows.Forms.Button
$btnCheckAll.Text = "🔄 בדוק מצב משימות ומצב חי בענן עכשיו"
$btnCheckAll.Size = New-Object System.Drawing.Size(310, 36)
$btnCheckAll.Location = New-Object System.Drawing.Point(16, 12)
$btnCheckAll.BackColor = $BrandNavy
$btnCheckAll.ForeColor = [System.Drawing.Color]::White
$btnCheckAll.FlatStyle = "Flat"
$tp5.Controls.Add($btnCheckAll)

$lvDiag = New-Object System.Windows.Forms.ListView
$lvDiag.View = "Details"
$lvDiag.FullRowSelect = $true
$lvDiag.GridLines = $true
$lvDiag.Font = $FontMain
$lvDiag.Location = New-Object System.Drawing.Point(16, 56)
$lvDiag.Size = New-Object System.Drawing.Size(860, 320)
[void]$lvDiag.Columns.Add("בדיקה", 230)
[void]$lvDiag.Columns.Add("מצב", 110)
[void]$lvDiag.Columns.Add("פירוט מהמערכת / ענן", 510)
$tp5.Controls.Add($lvDiag)

# Helper functions
function Invoke-Utf8JsonGet([string]$Uri, [hashtable]$Headers = @{}, [int]$TimeoutSec = 20) {
    $resp = Invoke-WebRequest -Uri $Uri -Headers $Headers -Method Get -TimeoutSec $TimeoutSec -UseBasicParsing
    $bytes = $resp.RawContentStream.ToArray()
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    return ($text | ConvertFrom-Json)
}

function Set-EnvKeyLocal([string]$Path, [string]$Key, [string]$Val) {
    $lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $Path) { foreach ($l in (Get-Content -LiteralPath $Path -Encoding UTF8)) { $lines.Add($l) } }
    $esc = if ($Val -notmatch "'") { "'$Val'" } else { "`"$($Val.Replace('\','\\').Replace('"','\"'))`"" }
    $newLine = "$Key=$esc"
    $pat = "^" + [regex]::Escape($Key) + "="
    $rep = $false
    for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match $pat) { $lines[$i] = $newLine; $rep = $true } }
    if (-not $rep) { $lines.Add($newLine) }
    [System.IO.File]::WriteAllLines($Path, $lines, [System.Text.UTF8Encoding]::new($false))
}

function Apply-SeedJson([string]$JsonText) {
    $obj = $JsonText | ConvertFrom-Json
    foreach ($k in @("farm_id", "farm_name", "backend_url", "agent_api_key", "noa_exe", "icba_source_path", "afimilk_savefile_dir", "afimilk_onedrive_afishare_dir")) {
        if ($obj.$k -and $fields.ContainsKey($k)) { $fields[$k].Text = [string]$obj.$k }
    }
    Write-GuiLog "Loaded configuration seed for farm $($fields['farm_id'].Text)"
}

# Load existing config or seed
if ($SeedFile -and (Test-Path -LiteralPath $SeedFile)) {
    try { Apply-SeedJson (Get-Content -LiteralPath $SeedFile -Raw -Encoding UTF8) } catch {}
} elseif (Test-Path -LiteralPath $ConfigPath) {
    try { Apply-SeedJson (Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8) } catch {}
}

function Run-PrereqScan {
    $lvPrereq.Items.Clear()
    Write-GuiLog "Running prerequisites & licenses scan..."
    if (-not (Test-Path -LiteralPath $PrereqScript)) { Write-GuiLog "Missing $PrereqScript"; return }
    $raw = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $PrereqScript) | Out-String
    try { $d = $raw | ConvertFrom-Json } catch { Write-GuiLog "Scan parse error"; return }
    $add = { param($n, $s, $det) $it = New-Object System.Windows.Forms.ListViewItem(@($n, $s, $det)); [void]$lvPrereq.Items.Add($it) }
    & $add "Windows / PowerShell" "תקין" "$($d.os.caption) | PS $($d.powershell.version) | פנוי $($d.disk_c_free_gb) GB"
    & $add "Git" $(if($d.git.installed){"תקין"}else{"חסר"}) $(if($d.git.installed){"$($d.git.version) ($($d.git.path))"}else{"יש להתקין Git"})
    $py = ($d.python.candidates | Where-Object { $_.cmd -eq "python" } | Select-Object -First 1)
    if (-not $py) { $py = $d.python.candidates | Select-Object -First 1 }
    & $add "Python + httpx" $(if($py -and $py.modules.httpx){"תקין"}else{"לבדיקה"}) $(if($py){"$($py.version) | httpx=$($py.modules.httpx) | pythonw=$($py.has_pythonw)"}else{"Python לא נמצא"})
    $lic = ($d.excel_office.office_licenses | ForEach-Object { "$($_.name): $($_.status)" }) -join "; "
    & $add "Excel ורישוי Office" $(if($d.excel_office.excel_installed){"מותקן"}else{"חסר"}) "$($d.excel_office.excel_version) | $lic"
    $noa = $d.noa.executables | Select-Object -First 1
    & $add "תוכנת נעה (noa.exe)" $(if($noa){"אותרה"}else{"אמת נתיב"}) $(if($noa){"$($noa.path) (v$($noa.product_version))"}else{"לא אותר בנתיב ברירת מחדל"})
    $icba = $d.afifarm.icba_candidates | Select-Object -First 1
    & $add "אפיפארם ICBA.DAT" $(if($icba){"אותר"}else{"אמת נתיב"}) $(if($icba){"$($icba.path) ($($icba.last_write))"}else{"לא אותר"})
    $afiSh = $d.afifarm.afishare_candidates | Select-Object -First 1
    & $add "SAVEFILE / AFIShare" $(if($d.afifarm.savefile_dir){"אותרו"}else{"אמת תיקיות"}) "SAVEFILE=$($d.afifarm.savefile_dir) | AFIShare=$($afiSh.path)"
    & $add "רשת (Render + GitHub)" $(if($d.network.bakai2_cloud.ok -and $d.network.github.ok){"מחובר"}else{"בעיה"}) "Cloud=$($d.network.bakai2_cloud.status_code) | GitHub=$($d.network.github.status_code)"

    # Pre-fill missing fields from detected paths
    if ($noa -and -not $fields["noa_exe"].Text) { $fields["noa_exe"].Text = $noa.path }
    if ($icba -and -not $fields["icba_source_path"].Text) { $fields["icba_source_path"].Text = $icba.path }
    if ($d.afifarm.savefile_dir -and -not $fields["afimilk_savefile_dir"].Text) { $fields["afimilk_savefile_dir"].Text = $d.afifarm.savefile_dir }
    if ($afiSh -and -not $fields["afimilk_onedrive_afishare_dir"].Text) { $fields["afimilk_onedrive_afishare_dir"].Text = $afiSh.path }
    Write-GuiLog "Prerequisites scan finished."
}

$btnRunPrereq.Add_Click({ Run-PrereqScan })
$btnInstallHttpx.Add_Click({
    Write-GuiLog "Installing Python httpx..."
    $outTxt = (& python -m pip install httpx 2>&1) | Out-String
    Write-GuiLog $outTxt
    Run-PrereqScan
})
$btnImportSeedClip.Add_Click({
    try { Apply-SeedJson ([System.Windows.Forms.Clipboard]::GetText()) }
    catch { [System.Windows.Forms.MessageBox]::Show("הלוח אינו מכיל JSON תקין: $($_.Exception.Message)", "שגיאה") }
})
$btnImportSeedFile.Add_Click({
    $d = New-Object System.Windows.Forms.OpenFileDialog
    $d.Filter = "JSON files (*.json)|*.json|All files (*.*)|*.*"
    if ($d.ShowDialog() -eq "OK") {
        try { Apply-SeedJson (Get-Content -LiteralPath $d.FileName -Raw -Encoding UTF8) }
        catch { [System.Windows.Forms.MessageBox]::Show("שגיאה בטעינת הקובץ: $($_.Exception.Message)", "שגיאה") }
    }
})

$btnSaveAndTest.Add_Click({
    $fid = $fields["farm_id"].Text.Trim()
    $fname = $fields["farm_name"].Text.Trim()
    $burl = $fields["backend_url"].Text.Trim().TrimEnd("/")
    $akey = $fields["agent_api_key"].Text.Trim()
    $droot = $fields["data_root"].Text.Trim()
    if (-not $fid -or -not $fname -or -not $burl) {
        [System.Windows.Forms.MessageBox]::Show("יש למלא מזהה משק, שם רפת וכתובת שרת", "חסר מידע")
        return
    }
    foreach ($sub in @("config", "logs", "exports\noa", "exports\afimilk", "exports\icba", "exports\cattleeye", "queue\pending", "queue\verified", "queue\failed")) {
        New-Item -ItemType Directory -Path (Join-Path $droot $sub) -Force | Out-Null
    }
    $cfgObj = [ordered]@{
        farm_id = $fid
        farm_name = $fname
        machine_name = $env:COMPUTERNAME
        noa_exe = $fields["noa_exe"].Text.Trim()
        icba_source_path = $fields["icba_source_path"].Text.Trim()
        afimilk_savefile_dir = $fields["afimilk_savefile_dir"].Text.Trim()
        afimilk_onedrive_afishare_dir = $fields["afimilk_onedrive_afishare_dir"].Text.Trim()
        noa_export_dir = (Join-Path $droot "exports\noa")
        afimilk_export_dir = (Join-Path $droot "exports\afimilk")
        icba_export_dir = (Join-Path $droot "exports\icba")
        cattleeye_export_dir = (Join-Path $droot "exports\cattleeye")
        backend_url = $burl
        farm_guard = (Join-Path $RepoRoot "edge_agent\robot_runner\Bakai_FarmGuard.ps1")
    }
    if ($akey) { $cfgObj["agent_api_key"] = $akey }
    $targetCfg = Join-Path $droot "config\farm_identity.json"
    [System.IO.File]::WriteAllText($targetCfg, ($cfgObj | ConvertTo-Json -Depth 4) + "`n", [System.Text.UTF8Encoding]::new($false))
    if ($akey) { Set-EnvKeyLocal $EnvPath "AGENT_API_KEY" $akey }
    Set-EnvKeyLocal $EnvPath "CORE_API_URL" $burl
    Set-EnvKeyLocal $EnvPath "BAKAI_DATA_ROOT" $droot
    Write-GuiLog "Saved $targetCfg and .env.local"

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $hdrs = @{}
        if ($akey) { $hdrs["X-API-Key"] = $akey }
        $probe = Invoke-Utf8JsonGet "$burl/api/farms/$fid/onboarding-status" $hdrs 15
        $lblConnResult.Text = "✅ נשמר והחיבור לענן תקין! (farm=$fid, herd_all_bootstrap_done=$($probe.herd_all_bootstrap_done))"
        $lblConnResult.ForeColor = [System.Drawing.Color]::FromArgb(22, 101, 52)
        Write-GuiLog "Cloud connection verified OK."
    } catch {
        $lblConnResult.Text = "⚠️ ההגדרות נשמרו, אך בדיקת החיבור נכשלה: $($_.Exception.Message)"
        $lblConnResult.ForeColor = [System.Drawing.Color]::FromArgb(153, 27, 27)
        Write-GuiLog "Cloud connection error: $($_.Exception.Message)"
    }
})

$btnRegTasks.Add_Click({
    $droot = $fields["data_root"].Text.Trim()
    $targetCfg = Join-Path $droot "config\farm_identity.json"
    $argsList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $TaskSetupScript, "-RepoRoot", $RepoRoot, "-ConfigPath", $targetCfg, "-LogDir", (Join-Path $droot "logs"))
    if ($chkCloudOnly.Checked) { $argsList += "-SkipBackend" }
    Write-GuiLog "Registering Windows Scheduled Tasks..."
    $res = (& powershell.exe @argsList 2>&1) | Out-String
    Write-GuiLog $res
})

$btnSetupCattleEye.Add_Click({
    $droot = $fields["data_root"].Text.Trim()
    $targetCfg = Join-Path $droot "config\farm_identity.json"
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $CattleEyeScript, "-RepoRoot", $RepoRoot, "-ConfigPath", $targetCfg)
})

$btnTestEdge.Add_Click({
    Write-GuiLog "Running bakai_edge_agent.py..."
    $res = (& python $EdgeScript 2>&1) | Out-String
    Write-GuiLog $res
})

$btnRunOnboard.Add_Click({
    $droot = $fields["data_root"].Text.Trim()
    $targetCfg = Join-Path $droot "config\farm_identity.json"
    Write-GuiLog "Launching NOA full-herd + reference onboarding..."
    $p = Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $OnboardingScript, "-ConfigPath", $targetCfg, "-IncludeReferenceTables") -PassThru
    Write-GuiLog "Onboarding launched (PID $($p.Id))."
})

$btnRunAfiHist.Add_Click({
    $droot = $fields["data_root"].Text.Trim()
    $targetCfg = Join-Path $droot "config\farm_identity.json"
    Write-GuiLog "Launching AfiFarm full-herd lactation history export (-AllHerd)..."
    $p = Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $AfimilkScript, "-AllHerd", "-SkipExisting", "-ConfigPath", $targetCfg) -PassThru
    Write-GuiLog "AfiFarm history export launched (PID $($p.Id))."
})

$btnCheckAll.Add_Click({
    $lvDiag.Items.Clear()
    $addD = {
        param($n, $s, $det)
        $it = New-Object System.Windows.Forms.ListViewItem([string]$n)
        [void]$it.SubItems.Add([string]$s)
        [void]$it.SubItems.Add([string]$det)
        [void]$lvDiag.Items.Add($it)
    }
    foreach ($tn in @("BakAI2-DailyExports", "BakAI2-EdgeAgent", "BakAI2-HerdAllWeekly", "BakAI2-VetVisitWatch", "BakAI2-MilkReviewSync", "BakAI2-CattleEyeSync", "BakAI2-JobRunner")) {
        $t = Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue
        if ($t) {
            $inf = Get-ScheduledTaskInfo -TaskName $tn -ErrorAction SilentlyContinue
            & $addD "משימה: $tn" $t.State.ToString() "LastRun=$($inf.LastRunTime) | LastResult=$($inf.LastTaskResult)"
        } else {
            & $addD "משימה: $tn" "לא רשומה" "הרץ שלב 3"
        }
    }
    $fid = $fields["farm_id"].Text.Trim()
    $burl = $fields["backend_url"].Text.Trim().TrimEnd("/")
    $akey = $fields["agent_api_key"].Text.Trim()
    if ($fid -and $burl) {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $hdrs = @{}
            if ($akey) { $hdrs["X-API-Key"] = $akey }
            $d = Invoke-Utf8JsonGet "$burl/api/admin/farms/$fid/install-diagnostics" $hdrs 20
            foreach ($c in $d.checklist) {
                $stLbl = switch ($c.status) { "ok" { "✅ תקין" } "warn" { "⚠️ חלקי" } default { "⏳ ממתין" } }
                & $addD $c.title $stLbl $c.detail
            }
            Write-GuiLog "Cloud diagnostics refreshed (overall_ready=$($d.overall_ready))."
        } catch {
            & $addD "בדיקת ענן ($fid)" "❌ שגיאה" $_.Exception.Message
            Write-GuiLog "Diagnostics error: $($_.Exception.Message)"
        }
    }
})

$btnBack.Add_Click({ if ($tabs.SelectedIndex -gt 0) { $tabs.SelectedIndex-- } })
$btnNext.Add_Click({ if ($tabs.SelectedIndex -lt ($tabs.TabCount - 1)) { $tabs.SelectedIndex++ } })
$tabs.Add_SelectedIndexChanged({
    $btnBack.Enabled = ($tabs.SelectedIndex -gt 0)
    $btnNext.Enabled = ($tabs.SelectedIndex -lt ($tabs.TabCount - 1))
})

$form.Add_Shown({ Run-PrereqScan })
[void]$form.ShowDialog()
