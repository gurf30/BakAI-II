# Bakai_FarmGuard.ps1 - v2.0
# Farm identity comes from this machine's farm_identity.json (Install-BakAI2Farm.ps1).
# 320013 and 0320013 are the same farm. A robot never drives NOA for another farm.
# Exit code 8 = wrong farm or unidentified machine. Nothing in NOA was touched.

function Get-BakaiIdentityFile {
    $candidates = @()
    if ($env:BAKAI_CONFIG) { $candidates += $env:BAKAI_CONFIG }
    $dataRoot = "C:\BakAI2_Data"
    if ($env:BAKAI_DATA_ROOT) { $dataRoot = $env:BAKAI_DATA_ROOT }
    $candidates += (Join-Path $dataRoot "config\farm_identity.json")
    return ($candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1)
}

function ConvertTo-BakaiFarmKey([string]$FarmId) {
    $digits = ([string]$FarmId) -replace '\D', ''
    if (-not $digits) { return '' }
    return $digits.TrimStart('0')
}

function Get-BakaiFarmIdentity {
    $id = ''; $name = ''; $alias = ''
    $file = Get-BakaiIdentityFile
    if ($file) {
        try {
            $cfg = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
            $id = [string]$cfg.farm_id
            $name = [string]$cfg.farm_name
            $alias = [string]$cfg.alias
        } catch { }
    }
    $script:BakaiFarmFile = $file
    return [pscustomobject]@{ farm_id = $id; farm_name = $name; alias = $alias; machine = $env:COMPUTERNAME; file = $file }
}

function Get-BakaiFarmFromText {
    param([string]$Text)
    if (-not $Text) { return '' }
    $m = [regex]::Match($Text, '\b\d{6,7}\b')
    if ($m.Success) { return $m.Value }
    return ''
}

function Assert-BakaiFarm {
    param(
        [string]$TargetFarm = '',
        [switch]$Quiet
    )
    $me = Get-BakaiFarmIdentity
    if (-not $me.farm_id) {
        $where = $me.file
        if (-not $where) { $where = 'farm_identity.json' }
        $msg = 'BAKAI FARM GUARD: this machine has no farm identity (' + $where + '). Refusing to run. exit 8'
        if (-not $Quiet) { Write-Host $msg -ForegroundColor Red }
        exit 8
    }
    if (-not $TargetFarm -and $env:BAKAI_FARM_ID) { $TargetFarm = [string]$env:BAKAI_FARM_ID }
    if (-not $TargetFarm) {
        if (-not $Quiet) { Write-Host ('BAKAI FARM GUARD: local run on farm ' + $me.farm_id + ' (' + $me.farm_name + ')') }
        return $me
    }
    if ((ConvertTo-BakaiFarmKey $TargetFarm) -ne (ConvertTo-BakaiFarmKey $me.farm_id)) {
        $msg = 'BAKAI FARM GUARD: job is for farm ' + $TargetFarm + ' but this machine is farm ' + $me.farm_id + ' (' + $me.farm_name + '). Nothing was touched. exit 8'
        if (-not $Quiet) { Write-Host $msg -ForegroundColor Red }
        exit 8
    }
    if (-not $Quiet) { Write-Host ('BAKAI FARM GUARD: farm ' + $me.farm_id + ' (' + $me.farm_name + ') confirmed on ' + $me.machine) }
    return $me
}
