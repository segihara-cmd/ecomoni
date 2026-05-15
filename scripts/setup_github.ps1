# EcoMoni GitHub 저장소 생성 + Secrets 등록 + 워크플로 테스트
# 사전: gh auth login (브라우저 로그인 1회)
# 실행: EcoMoni 폴더에서  .\scripts\setup_github.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    Write-Error "gh CLI 없음. winget install GitHub.cli 후 터미널을 다시 열세요."
}

gh auth status 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "GitHub 로그인이 필요합니다. 아래 명령을 실행하세요:"
    Write-Host "  gh auth login"
    exit 1
}

$repoName = "ecomoni"
$user = (gh api user -q .login)
$fullName = "$user/$repoName"

if (-not (git remote get-url origin 2>$null)) {
    Write-Host "저장소 생성: $fullName"
    gh repo create $repoName --public --source=. --remote=origin --description "반도체 레버리지 ETF 매크로 리스크 모니터 (EcoMoni)" --push
} else {
    Write-Host "origin 이미 존재. push만 수행합니다."
    git push -u origin main
}

Write-Host "GitHub Secrets 등록 중..."
& (Join-Path $root "scripts\set_github_secrets.ps1")

Write-Host "워크플로 수동 테스트 실행..."
gh workflow run "EcoMoni Daily Monitor"

Write-Host ""
Write-Host "완료: https://github.com/$fullName"
Write-Host "Actions 탭에서 실행 결과를 확인하세요."
