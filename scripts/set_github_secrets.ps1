# GitHub Secrets 일괄 등록 (GitHub CLI 필요)
# 사용: EcoMoni 폴더에서  .\scripts\set_github_secrets.ps1
# 사전: winget install GitHub.cli  후  gh auth login

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$envFile = Join-Path $root ".env"

if (-not (Test-Path $envFile)) {
    Write-Error ".env 파일이 없습니다: $envFile"
}

Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*([^#=]+)=(.*)$') {
        Set-Variable -Name $matches[1].Trim() -Value $matches[2].Trim() -Scope Script
    }
}

$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    Write-Error "gh CLI가 없습니다. winget install GitHub.cli 후 gh auth login 하세요."
}

Set-Location $root
gh secret set TELEGRAM_BOT_TOKEN --body $TELEGRAM_BOT_TOKEN
gh secret set TELEGRAM_CHAT_ID --body $TELEGRAM_CHAT_ID
gh secret set FRED_API_KEY --body $FRED_API_KEY
Write-Host "GitHub Secrets 등록 완료 (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, FRED_API_KEY)"
