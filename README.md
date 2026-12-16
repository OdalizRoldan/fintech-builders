# FINTECH BUILDERS · Build Your Own Digital Wallet

Billetera digital multimoneda (Bs, USD, USDT) sobre AWS serverless.
AWS AI User Group Bolivia × Wallbit · 17 de diciembre de 2026.

```
backend/    SAM: Cognito + API Gateway (JWT) + Lambda (Python 3.13) + DynamoDB
frontend/   HTML/CSS/JS sin frameworks, servido por S3 + CloudFront
challenge/  verificador automático del desafío (puntaje sobre 100)
docs/       guía paso a paso del taller
scripts/    deploy.ps1: despliega todo y genera frontend/config.js
```

- Guía del taller: [docs/GUIA-TALLER.md](docs/GUIA-TALLER.md)
- Desplegar: `.\scripts\deploy.ps1` (requiere AWS CLI y SAM CLI)
- Pruebas locales: `cd backend; python -m pytest` (requiere `moto[dynamodb]` y `pytest`)
- Desafío: `python challenge/check.py --api <ApiUrl> --client-id <UserPoolClientId> --region <tu-region>`

*Don't just use fintech. Build it.*
