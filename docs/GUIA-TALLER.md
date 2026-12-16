# FINTECH BUILDERS · Build Your Own Digital Wallet

> *Don't just use fintech. Build it.*
> AWS AI User Group Bolivia · 17 de diciembre de 2026

Guía paso a paso para construir una **billetera digital multimoneda (Bs, USD, USDT)** con servicios serverless de AWS. Al final pruebas tu billetera con un verificador automático y obtienes un puntaje.

---

## 0. Qué vamos a construir

Una app donde cada persona puede:

- crear su cuenta e iniciar sesión,
- ver sus saldos en **Bs, USD y USDT** y el valor total de su billetera,
- registrar **ingresos y gastos** con categoría,
- **convertir** entre monedas con tasas configurables y una comisión transparente,
- consultar su **historial** y un resumen del mes.

**No es un banco.** No custodia dinero real: es un libro contable personal. Esa es justamente la parte difícil de cualquier fintech: llevar bien las cuentas.

## 1. La arquitectura

```mermaid
flowchart LR
    U[Navegador] -->|HTML/JS| CF[CloudFront + S3]
    U -->|1. email + contraseña| COG[Amazon Cognito]
    COG -->|JWT| U
    U -->|2. request + JWT| APIGW[API Gateway<br/>HTTP API + autorizador JWT]
    APIGW --> L1[Lambda wallet]
    APIGW --> L2[Lambda transactions]
    APIGW --> L3[Lambda conversions]
    APIGW --> L4[Lambda rates]
    L1 & L2 & L3 & L4 --> DDB[(DynamoDB<br/>libro contable)]
    COG -. trigger PostConfirmation .-> LT[Lambda abre billetera] --> DDB
```

| Pieza | Servicio | Su trabajo en la billetera |
|---|---|---|
| Identidad | **Amazon Cognito** | Registra usuarios y entrega un JWT firmado. Nunca guardamos contraseñas. |
| Puerta | **API Gateway (HTTP API)** | Valida el JWT **antes** de ejecutar código, aplica CORS y limita el tráfico. |
| Lógica | **AWS Lambda** (Python) | Una función por dominio: billetera, movimientos, conversiones, tasas. |
| Datos | **Amazon DynamoDB** | El libro contable: saldos y movimientos, con transacciones atómicas. |
| Frontend | **S3 + CloudFront** | Sirve la web por HTTPS desde un bucket privado. |

¿Por qué serverless? Pagas por request. Con cero usuarios cuesta prácticamente $0 y escala sola el día que tu idea despega.

## 2. Requisitos

- Cuenta de AWS (los créditos de una cuenta nueva sobran: este taller cuesta centavos).
- [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) configurada (`aws configure` o `aws login`).
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
- Python 3.13.

**Antes que nada: ponle un tope a tu gasto.** Crea un presupuesto de $5 que te avise por correo:

```bash
aws budgets create-budget --account-id $(aws sts get-caller-identity --query Account --output text) \
  --budget '{"BudgetName":"taller-wallet","BudgetLimit":{"Amount":"5","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST"}' \
  --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":80},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"TU_CORREO"}]}]'
```

## 3. Paso a paso

Todo el backend vive en un solo archivo de infraestructura como código: [`backend/template.yaml`](../backend/template.yaml). Lo construimos por capas.

### Paso 1 · Datos primero: diseña el libro contable

En DynamoDB **primero piensas en las preguntas** que hará tu app y después en las tablas:

| Pregunta de la app | Llave |
|---|---|
| ¿Cuáles son mis saldos? | `PK=USER#<id>`, `SK` empieza con `BALANCE#` |
| ¿Mis últimos movimientos? | `PK=USER#<id>`, `SK` empieza con `TX#`, orden descendente |
| ¿Cuánto gasté en diciembre? | `SK` empieza con `TX#2026-12` (una sola consulta) |
| ¿Este request ya se procesó? | `SK=IDEMP#<llave>` (expira solo con TTL) |
| ¿Cuál es la tasa vigente? | `PK=CONFIG`, `SK=RATES` |

Una sola tabla (*single-table design*) con `PK` + `SK`. Como la fecha va dentro del `SK`, los movimientos quedan **ordenados por tiempo sin hacer nada**.

**Regla de oro #1: el dinero nunca es `float`.**

```python
>>> 0.1 + 0.2
0.30000000000000004
```

Guardamos **enteros en centavos** (`1250` = Bs 12.50) y calculamos con `Decimal`. Mira [`wallet_core/money.py`](../backend/src/wallet_core/money.py).

### Paso 2 · Identidad con Cognito

- **User Pool** con el email como usuario y una política de contraseñas.
- **App client** sin secreto (es una app de navegador).
- Grupo **`admin`**: solo sus miembros pueden cambiar las tasas.
- Dos **triggers** (Lambdas que Cognito invoca solo):
  - `PreSignUp`: confirma al usuario automáticamente (**solo para el taller**; en producción se verifica el correo).
  - `PostConfirmation`: **abre la billetera** con saldos en 0. La billetera nace cuando nace el usuario: arquitectura orientada a eventos.

### Paso 3 · La puerta: API Gateway con autorizador JWT

```yaml
Auth:
  DefaultAuthorizer: CognitoJwt
  Authorizers:
    CognitoJwt:
      JwtConfiguration:
        issuer: https://cognito-idp.<region>.amazonaws.com/<UserPoolId>
        audience: [<ClientId>]
```

API Gateway rechaza con `401` cualquier request sin un token válido **antes** de que corra tu código. La Lambda lee la identidad del token ya verificado (`claims.sub`), **nunca** de un `userId` que mande el cliente.

### Paso 4 · La lógica: Lambdas

| Endpoint | Lambda | Qué hace |
|---|---|---|
| `GET /wallet` | `wallet.py` | Saldos, valor total en Bs y USD, resumen del mes |
| `POST /transactions` | `transactions.py` | Registra ingreso o gasto |
| `GET /transactions` | `transactions.py` | Historial paginado, filtro por moneda |
| `POST /conversions/quote` | `conversions.py` | Cotiza sin mover dinero |
| `POST /conversions` | `conversions.py` | Ejecuta la conversión |
| `GET /rates` · `PUT /rates` | `rates.py` | Lee tasas · las cambia (solo `admin`) |

Tres ideas que separan una billetera de juguete de una seria:

**a) Atomicidad.** Un gasto es *dos* escrituras: bajar el saldo y guardar el movimiento. Con `TransactWriteItems` pasan **las dos o ninguna**.

**b) Sin sobregiros.** La condición va en la propia escritura, no en un `if` previo (que podría correr en paralelo con otro request):

```python
"UpdateExpression": "SET amount = amount - :a",
"ConditionExpression": "amount >= :a",
```

**c) Idempotencia.** Si la red falla y el cliente reintenta, el gasto **no** debe cobrarse dos veces. El frontend manda un header `Idempotency-Key`; la primera vez guardamos la respuesta y en los reintentos devolvemos la misma, sin volver a mover dinero.

**Conversiones.** Cada moneda se expresa como "unidades por 1 USD" (`USD=1`, `BOB=6.96`, `USDT=1.00`). Cualquier par sale de dos números: `tasa(A→B) = rates[B] / rates[A]`. La comisión (`spreadBps`, en puntos básicos: 50 = 0.50%) se descuenta en la moneda destino, y redondeamos **hacia abajo** lo que recibe el usuario. Los valores por defecto son **de ejemplo**: el admin los cambia con `PUT /rates`.

### Paso 5 · Despliega

```powershell
.\scripts\deploy.ps1          # Windows
```

o a mano:

```bash
cd backend
sam build
sam deploy --guided          # la primera vez; acepta los valores por defecto
```

El script genera `frontend/config.js` con los *Outputs* del stack y sube la web a S3. Abre el `WebUrl` que imprime.

Para volverte admin y poder cambiar tasas:

```bash
aws cognito-idp admin-add-user-to-group --user-pool-id <UserPoolId> --username <tu-correo> --group-name admin
```

(Cierra sesión y vuelve a entrar para que el token incluya el grupo).

### Paso 6 · Pruébala

En la web, activa **"Under the hood"**: verás cada llamada al API con su estado y latencia.

Desde la terminal:

```bash
TOKEN=<IdToken>   # cópialo del sessionStorage del navegador
curl -H "Authorization: $TOKEN" $API/wallet
curl -X POST -H "Authorization: $TOKEN" -H "Idempotency-Key: demo-1" \
     -d '{"type":"income","currency":"BOB","amount":"1500","category":"Sueldo"}' $API/transactions
```

Corre el mismo `curl` dos veces: el saldo sube **una sola vez**.

## 4. El desafío 🏆

Tu billetera (la tuya, con tu propio código) debe cumplir este **contrato**:

| Request | Respuesta esperada |
|---|---|
| Cualquier endpoint sin JWT | `401` |
| `GET /wallet` | `200` · `{"balances":[{"currency":"BOB","amount":"0.00"}, …USD, USDT]}` |
| `POST /transactions` `{"type":"income"\|"expense","currency","amount","category?","note?"}` | `201` (o `200`) |
| Gasto mayor al saldo o monto ≤ 0 | `4xx` y el saldo **no** cambia |
| `POST /conversions` `{"from","to","amount"}` | `201` (o `200`) |
| `GET /rates` | `{"rates":{"USD":"1","BOB":"…","USDT":"…"},"spreadBps":50}` |
| `GET /transactions` | `{"items":[{…,"createdAt":"ISO-8601"}]}`, más reciente primero |
| Header `Idempotency-Key` repetido | No duplica el movimiento |

Corre el verificador (solo usa la librería estándar de Python):

```bash
python challenge/check.py --api <ApiUrl> --client-id <UserPoolClientId> --region <tu-region>
```

| # | Prueba | Puntos |
|---|---|---|
| 1 | Registro e inicio de sesión con Cognito | 5 |
| 2 | Requests sin JWT válido → 401 | 10 |
| 3 | Billetera nueva con BOB, USD y USDT en 0 | 10 |
| 4 | Un ingreso aumenta el saldo | 10 |
| 5 | Un gasto lo disminuye | 10 |
| 6 | Sin sobregiros ni montos negativos | 15 |
| 7 | `0.1 + 0.2 = 0.30` exacto | 10 |
| 8 | Conversión coherente con `GET /rates` | 10 |
| 9 | Idempotencia | 10 |
| 10 | Historial ordenado y datos aislados por usuario | 10 |
| | **Total** | **100** |

## 5. Cuánto cuesta

Con el uso de un taller, todo entra en la capa gratuita o cuesta centavos: Lambda (1M requests gratis al mes), HTTP API (~$1 por millón de requests), DynamoDB on-demand (pago por request), Cognito (capa gratuita para usuarios activos mensuales), CloudFront y S3 (centavos).

**Limpieza al terminar:**

```bash
aws s3 rm s3://<WebBucketName> --recursive
sam delete --stack-name fintech-wallet-dev
```

## 6. De prototipo a producto

Lo que esta versión **no** hace, a propósito, y lo que necesitarías para producción:

- **Identidad:** verificar el correo (quitar el auto-confirm), MFA y protección contra ataques en Cognito.
- **Seguridad:** AWS WAF delante del API, llaves propias en KMS, secretos en Secrets Manager.
- **Auditoría:** DynamoDB Streams → S3 para un registro inmutable de cada cambio de saldo.
- **Observabilidad:** alarmas de CloudWatch sobre errores 5xx y latencia; X-Ray ya está activo.
- **Regulación:** custodiar dinero real exige licencias y cumplimiento (en Bolivia, ASFI). Un registro de finanzas personales como este no custodia dinero.

## 7. Ideas para seguir construyendo

- **Tasas reales:** EventBridge Scheduler + Lambda que consulte una API de tipo de cambio cada hora.
- **Transferencias entre usuarios:** el mismo `TransactWriteItems`, con débito en uno y crédito en otro.
- **Presupuestos y alertas:** "avísame si gasto más de Bs 2000 en comida".
- **Billetera para pymes:** inventario valorizado y precios que siguen al tipo de cambio.
- **Un asesor con IA:** un agente en Amazon Bedrock que lea tu historial y responda "¿en qué se me fue la plata este mes?".
