<#
  FINTECH BUILDERS - demos en vivo de la billetera, paso a paso.

  Crea un usuario de prueba nuevo (demo+xxxx@example.com, con clave aleatoria
  que nunca se muestra) y recorre cada idea del taller con un request real:

     0. Pruebas unitarias (pytest)           6. Precision: 0.1 + 0.2 = 0.30
     1. La puerta: 401 sin token             7. Idempotencia: 201, 200 replayed, 422
     2. Eventos: billetera nueva en cero     8. Conversion con comision visible
     3. Ingreso                              9. Roles: PUT /rates sin ser admin = 403
     4. Gasto                               10. Historial, del mas reciente al mas antiguo
     5. Sin sobregiros: 409 y saldo intacto  11. Desafio completo (check.py, 100/100)

  Uso (desde la raiz del repo):
     .\scripts\demo-pruebas.ps1               # pausa entre pasos (para la charla)
     .\scripts\demo-pruebas.ps1 -SinPausa     # corre todo de un tiron
     .\scripts\demo-pruebas.ps1 -Solo 5,7     # solo algunos pasos

  Lee la URL del API y el ClientId de frontend/config.js (lo genera deploy.ps1).
#>
param(
  [switch]$SinPausa,
  [int[]]$Solo,
  [string]$Api,
  [string]$ClientId,
  [string]$Region
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

# ---------- configuracion ----------
$cfgFile = Join-Path $Root "frontend\config.js"
if ((-not $Api -or -not $ClientId -or -not $Region) -and (Test-Path $cfgFile)) {
  $cfg = Get-Content $cfgFile -Raw
  if (-not $Api)      { $Api      = [regex]::Match($cfg, 'apiUrl:\s*"([^"]+)"').Groups[1].Value }
  if (-not $ClientId) { $ClientId = [regex]::Match($cfg, 'userPoolClientId:\s*"([^"]+)"').Groups[1].Value }
  if (-not $Region)   { $Region   = [regex]::Match($cfg, 'region:\s*"([^"]+)"').Groups[1].Value }
}
if (-not $Api -or -not $ClientId -or -not $Region) {
  throw "Falta configuracion: pasa -Api, -ClientId y -Region, o genera frontend/config.js con deploy.ps1"
}
$Api = $Api.TrimEnd("/")

# ---------- utilidades ----------
function Show-Step($n, $title, $idea) {
  Write-Host ""
  Write-Host ("=" * 70) -ForegroundColor DarkCyan
  Write-Host (" PASO {0}. {1}" -f $n, $title) -ForegroundColor Cyan
  Write-Host ("   Idea: {0}" -f $idea) -ForegroundColor DarkGray
  Write-Host ("=" * 70) -ForegroundColor DarkCyan
}

function Wait-Next {
  if (-not $SinPausa) { Read-Host "   [Enter] para continuar" | Out-Null }
}

function Should-Run($n) { return (-not $Solo) -or ($Solo -contains $n) }

function Invoke-Api {
  param([string]$Method, [string]$Path, $Body, [string]$Token, [hashtable]$Headers = @{}, [switch]$Quiet)
  $h = @{} + $Headers
  if ($Token) { $h["Authorization"] = $Token }
  $json = $null
  if ($null -ne $Body) { $json = $Body | ConvertTo-Json -Compress -Depth 5 }

  $label = "$Method $Path"
  if ($h.ContainsKey("Idempotency-Key")) { $label += "   (Idempotency-Key: $($h['Idempotency-Key']))" }
  if (-not $Quiet) { Write-Host "   > $label" -ForegroundColor Yellow }
  if ($json -and -not $Quiet) { Write-Host "     body: $json" -ForegroundColor DarkYellow }

  $status = 0; $text = ""
  try {
    $params = @{ Uri = "$Api$Path"; Method = $Method; Headers = $h; UseBasicParsing = $true; ContentType = "application/json" }
    if ($json) { $params.Body = [Text.Encoding]::UTF8.GetBytes($json) }
    $r = Invoke-WebRequest @params
    $status = [int]$r.StatusCode
    $text = [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray())
  } catch [System.Net.WebException] {
    $resp = $_.Exception.Response
    if (-not $resp) { throw }
    $status = [int]$resp.StatusCode
    if ($_.ErrorDetails -and $_.ErrorDetails.Message) { $text = $_.ErrorDetails.Message }
    else {
      $reader = New-Object IO.StreamReader($resp.GetResponseStream(), [Text.Encoding]::UTF8)
      $text = $reader.ReadToEnd()
    }
  }
  $data = $null
  if ($text) { try { $data = $text | ConvertFrom-Json } catch { } }
  if ($Quiet) { return [pscustomobject]@{ Status = $status; Data = $data } }
  $color = if ($status -lt 300) { "Green" } elseif ($status -lt 500) { "Magenta" } else { "Red" }
  Write-Host "   < HTTP $status" -ForegroundColor $color
  if ($text) {
    $short = if ($text.Length -gt 400) { $text.Substring(0, 400) + " ..." } else { $text }
    Write-Host "     $short"
  }
  return [pscustomobject]@{ Status = $status; Data = $data }
}

function Invoke-Cognito($action, $body) {
  $payload = @{ ClientId = $ClientId } + $body | ConvertTo-Json -Compress -Depth 5
  return Invoke-RestMethod -Uri "https://cognito-idp.$Region.amazonaws.com/" -Method POST `
    -Headers @{ "X-Amz-Target" = "AWSCognitoIdentityProviderService.$action" } `
    -ContentType "application/x-amz-json-1.1" -Body $payload
}

function Get-Balance($token, $cur) {
  $r = Invoke-Api GET "/wallet" -Token $token -Quiet
  $v = ($r.Data.balances | Where-Object currency -eq $cur).amount
  Write-Host "     saldo $cur = $v" -ForegroundColor DarkGray
  return ($r.Data.balances | Where-Object currency -eq $cur).amount
}

$results = New-Object System.Collections.Generic.List[object]
function Record($n, $name, [bool]$ok, $detail) {
  $results.Add([pscustomobject]@{ Paso = $n; Prueba = $name; OK = $(if ($ok) { "SI" } else { "NO" }); Detalle = $detail })
  $c = if ($ok) { "Green" } else { "Red" }
  Write-Host ("   Resultado: {0}  {1}" -f $(if ($ok) { "OK" } else { "FALLO" }), $detail) -ForegroundColor $c
}

Write-Host ""
Write-Host " FINTECH BUILDERS - demos en vivo" -ForegroundColor White
Write-Host " API: $Api   Region: $Region" -ForegroundColor DarkGray

# ---------- 0. pruebas unitarias ----------
if (Should-Run 0) {
  Show-Step 0 "Pruebas unitarias (sin tocar AWS)" "La logica del dinero se prueba en segundos, sin nube."
  $py = Join-Path $Root ".venv\Scripts\python.exe"
  if (-not (Test-Path $py)) { $py = "python" }
  Push-Location (Join-Path $Root "backend")
  & $py -m pytest -q tests
  $ok = ($LASTEXITCODE -eq 0)
  Pop-Location
  Record 0 "pytest" $ok "exit code $LASTEXITCODE"
  Wait-Next
}

# ---------- 1. la puerta ----------
if (Should-Run 1) {
  Show-Step 1 "La puerta: sin token no se entra" "API Gateway valida el JWT antes de llamar a Lambda."
  $a = Invoke-Api GET "/wallet"
  $b = Invoke-Api GET "/wallet" -Token "Bearer token-falso"
  Record 1 "401 sin token / token falso" ($a.Status -eq 401 -and $b.Status -eq 401) "sin token=$($a.Status), falso=$($b.Status)"
  Wait-Next
}

# ---------- usuario de prueba ----------
$needsUser = (0..11 | Where-Object { $_ -ge 2 -and $_ -le 10 -and (Should-Run $_) }).Count -gt 0
$token = $null
if ($needsUser) {
  Show-Step 2 "Eventos: registro y billetera nueva" "PostConfirmation abre la billetera; el frontend no lo pide."
  $email = "demo+" + -join ((48..57) + (97..102) | Get-Random -Count 8 | ForEach-Object { [char]$_ }) + "@example.com"
  $pwd = "Demo" + [guid]::NewGuid().ToString("N").Substring(0, 12) + "9"
  Write-Host "   > Cognito SignUp: $email   (la clave es aleatoria y no se muestra)" -ForegroundColor Yellow
  Invoke-Cognito "SignUp" @{ Username = $email; Password = $pwd; UserAttributes = @(@{ Name = "email"; Value = $email }) } | Out-Null
  $auth = Invoke-Cognito "InitiateAuth" @{ AuthFlow = "USER_PASSWORD_AUTH"; AuthParameters = @{ USERNAME = $email; PASSWORD = $pwd } }
  $token = $auth.AuthenticationResult.IdToken
  $pwd = $null
  Write-Host "   < Token recibido (JWT de $($token.Length) caracteres, vale 60 min)" -ForegroundColor Green
  $w = Invoke-Api GET "/wallet" -Token $token
  $zero = ($w.Data.balances | Where-Object { [decimal]$_.amount -ne 0 }).Count -eq 0 -and $w.Data.balances.Count -eq 3
  Record 2 "billetera nueva BOB/USD/USDT en 0" ($w.Status -eq 200 -and $zero) "usuario $email"
  Write-Host "   Consola: DynamoDB > Explore items > Query PK = USER#<sub de este usuario>" -ForegroundColor DarkGray
  Wait-Next
}

# ---------- 3. ingreso ----------
if (Should-Run 3) {
  Show-Step 3 "Ingreso" "Movimiento + saldo en una sola transaccion atomica."
  $r = Invoke-Api POST "/transactions" @{ type = "income"; currency = "BOB"; amount = "1000"; category = "Sueldo" } -Token $token
  $bal = Get-Balance $token "BOB"
  Record 3 "ingreso de Bs 1000" ($r.Status -eq 201 -and [decimal]$bal -eq 1000) "status=$($r.Status), BOB=$bal"
  Wait-Next
}

# ---------- 4. gasto ----------
if (Should-Run 4) {
  Show-Step 4 "Gasto" "El saldo baja exactamente, en centavos enteros."
  $r = Invoke-Api POST "/transactions" @{ type = "expense"; currency = "BOB"; amount = "250.75"; category = "Super" } -Token $token
  $bal = Get-Balance $token "BOB"
  Record 4 "gasto de Bs 250.75" ($r.Status -eq 201) "status=$($r.Status), BOB=$bal"
  Wait-Next
}

# ---------- 5. sobregiro ----------
if (Should-Run 5) {
  Show-Step 5 "Sin sobregiros" "La condicion 'amount >= monto' va DENTRO de la escritura."
  $before = Get-Balance $token "BOB"
  $r = Invoke-Api POST "/transactions" @{ type = "expense"; currency = "BOB"; amount = "100000"; category = "Auto" } -Token $token
  $n = Invoke-Api POST "/transactions" @{ type = "expense"; currency = "BOB"; amount = "-5" } -Token $token
  $after = Get-Balance $token "BOB"
  Record 5 "409 sobregiro, 400 negativo, saldo intacto" ($r.Status -eq 409 -and $n.Status -eq 400 -and $before -eq $after) "sobregiro=$($r.Status), negativo=$($n.Status), BOB $before -> $after"
  Wait-Next
}

# ---------- 6. precision ----------
if (Should-Run 6) {
  Show-Step 6 "Precision: 0.1 + 0.2" "En float da 0.30000000000000004. Aqui, centavos enteros."
  Invoke-Api POST "/transactions" @{ type = "income"; currency = "USD"; amount = 0.1 } -Token $token | Out-Null
  Invoke-Api POST "/transactions" @{ type = "income"; currency = "USD"; amount = 0.2 } -Token $token | Out-Null
  $usd = Get-Balance $token "USD"
  Record 6 "0.1 + 0.2 = 0.30 exacto" ([decimal]$usd -eq [decimal]"0.3") "USD=$usd"
  Wait-Next
}

# ---------- 7. idempotencia ----------
if (Should-Run 7) {
  Show-Step 7 "Idempotencia" "Si el internet falla y la app reintenta, no se cobra dos veces."
  $key = "demo-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
  $body = @{ type = "income"; currency = "USDT"; amount = "10"; category = "Demo" }
  $before = Get-Balance $token "USDT"
  $r1 = Invoke-Api POST "/transactions" $body -Token $token -Headers @{ "Idempotency-Key" = $key }
  $r2 = Invoke-Api POST "/transactions" $body -Token $token -Headers @{ "Idempotency-Key" = $key }
  $r3 = Invoke-Api POST "/transactions" @{ type = "income"; currency = "USDT"; amount = "99" } -Token $token -Headers @{ "Idempotency-Key" = $key }
  $after = Get-Balance $token "USDT"
  $ok = $r1.Status -eq 201 -and $r2.Status -eq 200 -and $r2.Data.replayed -eq $true -and $r3.Status -eq 422 -and ([decimal]$after - [decimal]$before) -eq 10
  Record 7 "201, luego 200 replayed, luego 422" $ok "status=$($r1.Status)/$($r2.Status)/$($r3.Status), USDT +$([decimal]$after - [decimal]$before)"
  Wait-Next
}

# ---------- 8. conversion ----------
if (Should-Run 8) {
  Show-Step 8 "Conversion con comision visible" "Las tasas viven en DynamoDB (CONFIG/RATES); la comision es el spread."
  $rates = Invoke-Api GET "/rates" -Token $token
  $q = Invoke-Api POST "/conversions/quote" @{ from = "BOB"; to = "USDT"; amount = "100" } -Token $token
  $c = Invoke-Api POST "/conversions" @{ from = "BOB"; to = "USDT"; amount = "100" } -Token $token
  Record 8 "cotizar y convertir Bs 100 a USDT" ($q.Status -eq 200 -and $c.Status -eq 201) "spread=$($rates.Data.spreadBps) bps, status=$($c.Status)"
  Wait-Next
}

# ---------- 9. roles ----------
if (Should-Run 9) {
  Show-Step 9 "Roles: solo admin cambia tasas" "El grupo viaja dentro del JWT (cognito:groups)."
  $r = Invoke-Api PUT "/rates" @{ rates = @{ USD = 1; BOB = 1; USDT = 1 }; spreadBps = 0 } -Token $token
  Record 9 "PUT /rates sin ser admin" ($r.Status -eq 403) "status=$($r.Status)"
  Wait-Next
}

# ---------- 10. historial ----------
if (Should-Run 10) {
  Show-Step 10 "Historial" "Una sola Query; DynamoDB ya lo guarda ordenado por fecha."
  $h = Invoke-Api GET "/transactions" -Token $token
  $dates = @($h.Data.items | ForEach-Object { $_.createdAt })
  $sorted = @($dates | Sort-Object -Descending)
  $ok = $h.Status -eq 200 -and (-not (Compare-Object $dates $sorted -SyncWindow 0))
  Record 10 "historial del mas reciente al mas antiguo" $ok "$($dates.Count) movimientos"
  Wait-Next
}

# ---------- 11. desafio ----------
if (Should-Run 11) {
  Show-Step 11 "El desafio completo" "El mismo verificador que usaran los asistentes."
  $py = Join-Path $Root ".venv\Scripts\python.exe"
  if (-not (Test-Path $py)) { $py = "python" }
  & $py (Join-Path $Root "challenge\check.py") --api $Api --client-id $ClientId --region $Region
  Record 11 "check.py" ($LASTEXITCODE -eq 0) "exit code $LASTEXITCODE (0 = 100/100)"
}

# ---------- resumen ----------
Write-Host ""
Write-Host " RESUMEN" -ForegroundColor White
$results | Format-Table -AutoSize | Out-String | Write-Host
$fails = @($results | Where-Object OK -eq "NO").Count
if ($fails -eq 0) { Write-Host " Todo OK." -ForegroundColor Green } else { Write-Host " $fails prueba(s) fallaron." -ForegroundColor Red }
if ($email) { Write-Host " Usuario de prueba creado: $email (puedes borrarlo en Cognito > Users)" -ForegroundColor DarkGray }
