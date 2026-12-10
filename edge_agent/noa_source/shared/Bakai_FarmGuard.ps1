# Bakai_FarmGuard.ps1 - v1.0 (2026-11-17)
# Shared farm identity guard for every Bakai robot that drives NOA or reads Afimilk.
#
# Why: on 17/11/2026 a job queued for farm 155100 (Avidan) was executed on the farm 320013
# machine, because the queue did not check the farm and the robot did not check its machine.
# The queue is fixed in the backend; this file is the second, local line of defence: a robot
# refuses to touch NOA/Afimilk unless the machine it runs on is the farm the job asked for.
#
# Usage at the top of a robot script:
#   . 'C:\AIShare\AutoCopy\Bakai_FarmGuard.ps1'
#   Assert-BakaiFarm -TargetFarm $FarmId          # $FarmId from the job, may be empty
#
# A manual local run (no -TargetFarm, no BAKAI_JOB_ID) is allowed: the operator sitting in
# front of this machine is working on this machine's farm by definition.
#
# Exit code 8 = wrong farm / unidentified machine. Nothing was touched in NOA.

$script:BakaiFarmFileCandidates = @('C:\AIShare\BakaiFarm.json', 'C:\AIShare\AutoCopy\BakaiFarm.json')
if($env:OneDrive){ $script:BakaiFarmFileCandidates += (Join-Path (Join-Path $env:OneDrive 'AIShare') 'BakaiFarm.json') }
if($env:USERPROFILE){ $script:BakaiFarmFileCandidates += (Join-Path $env:USERPROFILE 'OneDrive\AIShare\BakaiFarm.json') }
$script:BakaiFarmFile = $script:BakaiFarmFileCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if(-not $script:BakaiFarmFile){ $script:BakaiFarmFile = $script:BakaiFarmFileCandidates[0] }

function Get-BakaiFarmIdentity {
  $id = ''; $name = ''; $alias = ''
  if(Test-Path -LiteralPath $script:BakaiFarmFile){
    try {
      $cfg = Get-Content -LiteralPath $script:BakaiFarmFile -Raw -Encoding UTF8 | ConvertFrom-Json
      $id = [string]$cfg.farm_id
      $name = [string]$cfg.farm_name
      $alias = [string]$cfg.alias
    } catch { }
  }
  return [pscustomobject]@{ farm_id = $id; farm_name = $name; alias = $alias; machine = $env:COMPUTERNAME }
}

# Pull a 6-digit farm number out of any text (job note, args, file name).
function Get-BakaiFarmFromText {
  param([string]$Text)
  if(-not $Text){ return '' }
  $m = [regex]::Match($Text, '\b\d{6}\b')
  if($m.Success){ return $m.Value }
  return ''
}

# Stops the robot when the requested farm is not this machine's farm.
# Throws (exit 8) rather than returning a value, so it cannot be ignored by accident.
function Assert-BakaiFarm {
  param(
    [string]$TargetFarm = '',
    [switch]$Quiet
  )
  $me = Get-BakaiFarmIdentity
  if(-not $me.farm_id){
    $msg = 'BAKAI FARM GUARD: this machine has no farm identity (' + $script:BakaiFarmFile + ' missing or without farm_id). Refusing to run. exit 8'
    if(-not $Quiet){ Write-Host $msg -ForegroundColor Red }
    exit 8
  }
  if(-not $TargetFarm -and $env:BAKAI_FARM_ID){ $TargetFarm = [string]$env:BAKAI_FARM_ID }
  if(-not $TargetFarm){
    if(-not $Quiet){ Write-Host ('BAKAI FARM GUARD: local run on farm ' + $me.farm_id + ' (' + $me.farm_name + ')') }
    return $me
  }
  if(([string]$TargetFarm).Trim() -ne $me.farm_id){
    $msg = 'BAKAI FARM GUARD: job is for farm ' + $TargetFarm + ' but this machine is farm ' + $me.farm_id + ' (' + $me.farm_name + '). Nothing was touched. exit 8'
    if(-not $Quiet){ Write-Host $msg -ForegroundColor Red }
    exit 8
  }
  if(-not $Quiet){ Write-Host ('BAKAI FARM GUARD: farm ' + $me.farm_id + ' (' + $me.farm_name + ') confirmed on ' + $me.machine) }
  return $me
}
