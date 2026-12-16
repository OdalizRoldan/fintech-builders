# Despliega backend + frontend de la billetera.
# Uso:  .\scripts\deploy.ps1 [-Stage dev] [-Region us-east-1] [-Profile mi-perfil]
param(
  [string]$Stage = "dev",
  [string]$Region = "us-east-1",
  [string]$Profile = ""
)
# "Continue": SAM y la AWS CLI escriben progreso en stderr, y Windows PowerShell 5.1
# con "Stop" lo trataria como error. Revisamos $LASTEXITCODE en cada paso.
$ErrorActionPreference = "Continue"
if ($Profile) { $env:AWS_PROFILE = $Profile }
$root = Split-Path -Parent $PSScriptRoot
$stack = "fintech-wallet-$Stage"

Write-Host "==> 1/3 Backend (SAM): $stack en $Region" -ForegroundColor Cyan
Push-Location "$root\backend"
try {
  sam build
  if ($LASTEXITCODE -ne 0) { throw "sam build fallo" }
  sam deploy --stack-name $stack --region $Region --resolve-s3 --capabilities CAPABILITY_IAM `
    --parameter-overrides "Stage=$Stage" --no-confirm-changeset --no-fail-on-empty-changeset
  if ($LASTEXITCODE -ne 0) { throw "sam deploy fallo" }
} finally { Pop-Location }

Write-Host "==> 2/3 Leyendo Outputs del stack" -ForegroundColor Cyan
$outputs = @{}
(aws cloudformation describe-stacks --stack-name $stack --region $Region --query "Stacks[0].Outputs" --output json | ConvertFrom-Json) |
  ForEach-Object { $outputs[$_.OutputKey] = $_.OutputValue }
if (-not $outputs.ApiUrl) { throw "No se pudieron leer los Outputs del stack $stack" }

$config = @"
window.WALLET_CONFIG = {
  region: "$($outputs.Region)",
  apiUrl: "$($outputs.ApiUrl)",
  userPoolClientId: "$($outputs.UserPoolClientId)",
};
"@
Set-Content -Path "$root\frontend\config.js" -Value $config -Encoding utf8

Write-Host "==> 3/3 Frontend -> S3 + CloudFront" -ForegroundColor Cyan
aws s3 sync "$root\frontend" "s3://$($outputs.WebBucketName)" --delete --exclude "config.example.js" --region $Region
if ($LASTEXITCODE -ne 0) { throw "s3 sync fallo" }

Write-Host ""
Write-Host "Listo." -ForegroundColor Green
Write-Host "  Web:        $($outputs.WebUrl)"
Write-Host "  API:        $($outputs.ApiUrl)"
Write-Host "  UserPoolId: $($outputs.UserPoolId)"
Write-Host ""
Write-Host "Para volverte admin (cambiar tasas):"
Write-Host "  aws cognito-idp admin-add-user-to-group --user-pool-id $($outputs.UserPoolId) --username TU_CORREO --group-name admin --region $Region"
