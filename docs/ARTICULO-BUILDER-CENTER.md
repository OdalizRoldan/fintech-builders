*Don't just use fintech. Build it.* Esta es la guía del taller **FINTECH BUILDERS** del AWS AI User Group Bolivia: vamos a construir, paso a paso, una billetera digital multimoneda (Bs, USD y USDT) con servicios serverless de AWS, y al final la vas a poner a prueba con un verificador automático que le da un puntaje.

## Qué vamos a construir

Una app web donde cada persona puede:

- crear su cuenta e iniciar sesión,
- ver sus saldos en **Bs, USD y USDT** y el valor total de su billetera,
- registrar **ingresos y gastos** con categoría,
- **convertir** entre monedas con tasas configurables y una comisión transparente,
- consultar su **historial** y un resumen del mes.

**No es un banco.** No custodia dinero real: es un libro contable personal. Y justamente esa es la parte difícil de cualquier fintech: llevar bien las cuentas.

## La arquitectura

1. El navegador carga la web (HTML + JavaScript) desde **CloudFront**, que la sirve desde un bucket de **S3** privado.
2. El usuario se registra e inicia sesión con **Amazon Cognito**, que le devuelve un JWT firmado.
3. Cada request al API lleva ese JWT. **API Gateway** lo valida antes de ejecutar cualquier código.
4. Una **Lambda** por dominio (billetera, movimientos, conversiones, tasas) aplica la lógica.
5. **DynamoDB** guarda el libro contable: saldos y movimientos.
6. Cuando Cognito confirma un usuario nuevo, dispara una Lambda que **abre su billetera** con saldos en cero.

| Pieza | Servicio | Su trabajo en la billetera |
|---|---|---|
| Identidad | Amazon Cognito | Registra usuarios y entrega un JWT firmado. Nunca guardamos contraseñas. |
| Puerta | API Gateway (HTTP API) | Valida el JWT **antes** de ejecutar código, aplica CORS y limita el tráfico. |
| Lógica | AWS Lambda (Python) | Una función por dominio: billetera, movimientos, conversiones, tasas. |
| Datos | Amazon DynamoDB | El libro contable, con transacciones atómicas. |
| Frontend | S3 + CloudFront | Sirve la web por HTTPS desde un bucket privado. |

¿Por qué serverless? Pagas por request. Con cero usuarios cuesta prácticamente $0, y escala solo el día que tu idea despega.

## Requisitos

- Una cuenta de AWS. Este taller cuesta centavos; los créditos de una cuenta nueva sobran.
- [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) con credenciales (`aws login` o `aws configure`).
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
- Python 3.13.

> **Tip:** si tu cuenta pertenece a una organización de AWS, revisa qué regiones tienes habilitadas antes de desplegar. Una política de la organización puede bloquear las demás.

**Antes que nada, ponle un tope a tu gasto.** Este presupuesto de $5 te avisa por correo:

```bash
aws budgets create-budget --account-id $(aws sts get-caller-identity --query Account --output text) \
  --budget '{"BudgetName":"taller-wallet","BudgetLimit":{"Amount":"5","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST"}' \
  --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":80},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"TU_CORREO"}]}]'
```

## Paso 1 · Datos primero: diseña el libro contable

En DynamoDB **primero piensas en las preguntas** que hará tu app, y después en las llaves:

| Pregunta de la app | Llave |
|---|---|
| ¿Cuáles son mis saldos? | `PK=USER#<id>`, `SK` empieza con `BALANCE#` |
| ¿Mis últimos movimientos? | `PK=USER#<id>`, `SK` empieza con `TX#`, orden descendente |
| ¿Cuánto gasté en diciembre? | `SK` empieza con `TX#2026-12` (una sola consulta) |
| ¿Este request ya se procesó? | `SK=IDEMP#<llave>` (expira solo con TTL) |
| ¿Cuál es la tasa vigente? | `PK=CONFIG`, `SK=RATES` |

Es una sola tabla (*single-table design*) con `PK` + `SK`. Como la fecha va dentro del `SK`, los movimientos quedan **ordenados por tiempo sin hacer nada**.

**Regla de oro: el dinero nunca es `float`.**

```python
>>> 0.1 + 0.2
0.30000000000000004
```

Guardamos **enteros en centavos** (`1250` = Bs 12.50) y calculamos con `Decimal`.

## Paso 2 · Identidad con Cognito

- **User Pool** con el email como usuario y una política de contraseñas.
- **App client** sin secreto, porque es una app de navegador.
- Grupo **`admin`**: solo sus miembros pueden cambiar las tasas.
- Dos **triggers**, Lambdas que Cognito invoca por su cuenta:
  - `PreSignUp` confirma al usuario automáticamente. **Solo para el taller**: en producción se verifica el correo.
  - `PostConfirmation` **abre la billetera** con saldos en 0. La billetera nace cuando nace el usuario: arquitectura orientada a eventos.

## Paso 3 · La puerta: API Gateway con autorizador JWT

```yaml
Auth:
  DefaultAuthorizer: CognitoJwt
  Authorizers:
    CognitoJwt:
      JwtConfiguration:
        issuer: https://cognito-idp.<region>.amazonaws.com/<UserPoolId>
        audience: [<ClientId>]
```

API Gateway responde `401` a cualquier request sin un token válido, **antes** de que corra tu código. La Lambda toma la identidad del token ya verificado (`claims.sub`), **nunca** de un `userId` que mande el cliente.

## Paso 4 · La lógica: Lambdas

| Endpoint | Qué hace |
|---|---|
| `GET /wallet` | Saldos, valor total en Bs y USD, resumen del mes |
| `POST /transactions` | Registra un ingreso o un gasto |
| `GET /transactions` | Historial paginado, con filtro por moneda |
| `POST /conversions/quote` | Cotiza sin mover dinero |
| `POST /conversions` | Ejecuta la conversión |
| `GET /rates` · `PUT /rates` | Lee las tasas · las cambia (solo `admin`) |

Tres ideas separan una billetera de juguete de una seria:

**a) Atomicidad.** Un gasto son *dos* escrituras: bajar el saldo y guardar el movimiento. Con `TransactWriteItems` pasan **las dos o ninguna**.

**b) Sin sobregiros.** La condición va en la propia escritura, no en un `if` previo que podría correr en paralelo con otro request:

```python
"UpdateExpression": "SET amount = amount - :a",
"ConditionExpression": "amount >= :a",
```

**c) Idempotencia.** Si la red falla y el cliente reintenta, el gasto **no** debe cobrarse dos veces. El frontend manda un header `Idempotency-Key`: la primera vez guardamos la respuesta, y en los reintentos devolvemos la misma sin volver a mover dinero.

**Conversiones.** Cada moneda se expresa como "unidades por 1 USD" (`USD=1`, `BOB=6.96`, `USDT=1.00`), así cualquier par sale de dos números: `tasa(A→B) = rates[B] / rates[A]`. La comisión (`spreadBps`, en puntos básicos: 50 = 0.50%) se descuenta en la moneda destino, y lo que recibe el usuario se redondea **hacia abajo**. Esas tasas son de ejemplo: el admin las cambia con `PUT /rates`.

## Paso 5 · Despliega

Todo el backend vive en un solo archivo de infraestructura como código, `template.yaml` (AWS SAM):

```bash
cd backend
sam build
sam deploy --guided    # la primera vez; acepta los valores por defecto
```

Con los *Outputs* del stack configuras la web y la subes al bucket. Después abre el `WebUrl`.

Para volverte admin y poder cambiar las tasas:

```bash
aws cognito-idp admin-add-user-to-group --user-pool-id <UserPoolId> --username <tu-correo> --group-name admin
```

Luego cierra sesión y vuelve a entrar, para que el token incluya el grupo.

## Paso 6 · Pruébala

En la web, activa el panel **"Under the hood"**: verás cada llamada al API con su estado y su latencia.

Desde la terminal:

```bash
TOKEN=<IdToken>   # cópialo del sessionStorage del navegador
curl -H "Authorization: $TOKEN" $API/wallet
curl -X POST -H "Authorization: $TOKEN" -H "Idempotency-Key: demo-1" \
     -d '{"type":"income","currency":"BOB","amount":"1500","category":"Sueldo"}' $API/transactions
```

Corre el mismo `curl` dos veces: el saldo sube **una sola vez**.

## El desafío 🏆

Tu billetera, con tu propio código, debe cumplir este contrato:

| Request | Respuesta esperada |
|---|---|
| Cualquier endpoint sin JWT | `401` |
| `GET /wallet` | `200` con saldos en BOB, USD y USDT |
| `POST /transactions` | `201` (o `200`) |
| Gasto mayor al saldo o monto ≤ 0 | `4xx`, y el saldo **no** cambia |
| `POST /conversions` | `201` (o `200`) |
| `GET /rates` | Tasas y `spreadBps` |
| `GET /transactions` | Movimientos, el más reciente primero |
| `Idempotency-Key` repetido | No duplica el movimiento |

El verificador solo usa la librería estándar de Python:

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

## Cuánto cuesta

Con el uso de un taller, todo entra en la capa gratuita o cuesta centavos: Lambda (1 millón de requests gratis al mes), HTTP API (~$1 por millón de requests), DynamoDB on-demand (pago por request), Cognito (capa gratuita por usuarios activos al mes), CloudFront y S3 (centavos).

**Limpieza al terminar:**

```bash
aws s3 rm s3://<WebBucketName> --recursive
sam delete --stack-name fintech-wallet-dev
```

## De prototipo a producto

Lo que esta versión **no** hace, a propósito, y lo que necesitarías para producción:

- **Identidad:** verificar el correo (quitar el auto-confirm), MFA y protección contra ataques en Cognito.
- **Seguridad:** AWS WAF delante del API, llaves propias en KMS y secretos en Secrets Manager.
- **Auditoría:** DynamoDB Streams → S3, para un registro inmutable de cada cambio de saldo.
- **Observabilidad:** alarmas de CloudWatch sobre errores 5xx y latencia (X-Ray ya viene activo).
- **Regulación:** custodiar dinero real exige licencias y cumplimiento (en Bolivia, la ASFI). Un registro de finanzas personales como este no custodia dinero.

## Ideas para seguir construyendo

- **Tasas reales:** EventBridge Scheduler + una Lambda que consulte una API de tipo de cambio cada hora.
- **Transferencias entre usuarios:** el mismo `TransactWriteItems`, con débito en uno y crédito en otro.
- **Presupuestos y alertas:** "avísame si gasto más de Bs 2000 en comida".
- **Billetera para pymes:** inventario valorizado y precios que siguen al tipo de cambio.
- **Un asesor con IA:** un agente en Amazon Bedrock que lea tu historial y responda "¿en qué se me fue la plata este mes?".

---

El código completo está en [github.com/OdalizRoldan/fintech-builders](https://github.com/OdalizRoldan/fintech-builders). Si lo construyes, cuéntame tu puntaje del desafío. 🚀
