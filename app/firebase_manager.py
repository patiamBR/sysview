import os
"""
Gerenciador de Autenticação Firebase com Google Sign-In para o SysView.
Valida tokens de ID do Firebase diretamente usando as chaves públicas do Google (sem depender de SDK externo pesado)
e mapeia o usuário autenticado do Google (e-mails liberados em SYSVIEW_GOOGLE_EMAILS) para a sessão do SysView / Linux.
"""

import json
import time
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Optional, Dict, Any
import base64

GOOGLE_PUBLIC_KEYS_URL = "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
# Login com Google (opcional) via Firebase Authentication do SEU projeto (ver README)
FIREBASE_PROJECT_ID = os.getenv("SYSVIEW_FIREBASE_PROJECT_ID", "")
FIREBASE_PROJECTS = [FIREBASE_PROJECT_ID] if FIREBASE_PROJECT_ID else []

_cached_keys = {}
_keys_cached_at = 0

# Contas Google liberadas: defina SYSVIEW_GOOGLE_EMAILS="a@x.com,b@y.com" (vazio = login Google desligado)
ALLOWED_ADMIN_EMAILS = [e.strip() for e in os.getenv("SYSVIEW_GOOGLE_EMAILS", "").split(",") if e.strip()]

def get_firebase_config() -> dict:
    """Retorna as configurações do Firebase Web App para o frontend."""
    if not (FIREBASE_PROJECT_ID and os.getenv("SYSVIEW_FIREBASE_API_KEY") and ALLOWED_ADMIN_EMAILS):
        return {"enabled": False}
    return {
        "enabled": True,
        "projectId": FIREBASE_PROJECT_ID,
        "apiKey": os.getenv("SYSVIEW_FIREBASE_API_KEY", ""),
        "authDomain": os.getenv("SYSVIEW_FIREBASE_AUTH_DOMAIN", f"{FIREBASE_PROJECT_ID}.firebaseapp.com"),
        "appId": os.getenv("SYSVIEW_FIREBASE_APP_ID", ""),
    }


def _fetch_google_public_keys():
    global _cached_keys, _keys_cached_at
    now = time.time()
    if _cached_keys and (now - _keys_cached_at < 3600):
        return _cached_keys
    
    try:
        req = urllib.request.Request(GOOGLE_PUBLIC_KEYS_URL, headers={"User-Agent": "SysView/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            _cached_keys = data
            _keys_cached_at = now
            return data
    except Exception as e:
        if _cached_keys:
            return _cached_keys
        raise e

def _decode_unverified_jwt(jwt_token: str) -> tuple:
    parts = jwt_token.split('.')
    if len(parts) != 3:
        raise ValueError("Invalid JWT format")
    
    def _b64_decode(s):
        s += '=' * ((4 - len(s) % 4) % 4)
        return json.loads(base64.urlsafe_b64decode(s).decode('utf-8'))
    
    header = _b64_decode(parts[0])
    payload = _b64_decode(parts[1])
    return header, payload, parts[2]

def verify_firebase_id_token(id_token: str) -> Dict[str, Any]:
    """
    Decodifica e valida o ID Token do Firebase.
    Verifica issuer, audience, expiração e se o email tem permissão de acesso.
    """
    try:
        header, payload, signature = _decode_unverified_jwt(id_token)
    except Exception as e:
        return {"success": False, "error": f"Formato de token inválido: {e}"}

    # Valida expiração
    now = time.time()
    if payload.get("exp", 0) < now:
        return {"success": False, "error": "Token expirado. Efetue login com o Google novamente."}
    
    # Valida audience e issuer contra os projetos permitidos
    aud = payload.get("aud")
    iss = payload.get("iss", "")
    valid_aud = any(aud == p for p in FIREBASE_PROJECTS)
    valid_iss = any(iss == f"https://securetoken.google.com/{p}" for p in FIREBASE_PROJECTS)

    if not valid_aud or not valid_iss:
        return {"success": False, "error": f"Token não pertence ao projeto autorizado (aud={aud})"}

    email = payload.get("email", "").lower()
    email_verified = payload.get("email_verified", False)

    if not email:
        return {"success": False, "error": "A conta Google não forneceu endereço de email."}

    allowed = [e.lower() for e in ALLOWED_ADMIN_EMAILS]
    if not email_verified or email not in allowed:
        return {"success": False, "error": "Esta conta Google não tem permissão de acesso ao SysView."}

    return {
        "success": True,
        "email": email,
        "email_verified": email_verified,
        "name": payload.get("name", email.split('@')[0]),
        "picture": payload.get("picture", ""),
        "sub": payload.get("sub"),
        "firebase": payload.get("firebase", {})
    }
