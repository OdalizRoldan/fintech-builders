"""Triggers de Cognito: la billetera nace cuando nace el usuario (event-driven)."""
from wallet_core.ledger import open_wallet


def pre_signup(event, context):
    # Solo para el taller: confirmamos sin correo de verificacion.
    # En produccion: quita esto y deja que Cognito verifique el email (y activa MFA).
    event["response"]["autoConfirmUser"] = True
    event["response"]["autoVerifyEmail"] = True
    return event


def post_confirmation(event, context):
    if event.get("triggerSource") == "PostConfirmation_ConfirmSignUp":
        attrs = event["request"]["userAttributes"]
        open_wallet(attrs["sub"], attrs.get("email", ""))
    return event  # Cognito exige devolver el evento
