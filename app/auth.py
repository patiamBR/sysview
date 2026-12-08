import os
import sys
import time
import secrets
import jwt
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from fastapi import Request, HTTPException, status, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

import config
from app import security

http_bearer = HTTPBearer(auto_error=False)

def authenticate_linux_user(username: str, password: str) -> bool:
    """
    Autentica o usuário para acesso ao SysView.
    1. PAM do Linux.
    2. Fallback para spwd/crypt (quando roda como root).
    """
    if not username or not password:
        return False

    # 2. Tentativa via PAM (Pluggable Authentication Modules)
    try:
        import pam
        p = pam.pam()
        result = p.authenticate(username, password)
        if result:
            return True
    except ImportError:
        pass
    except Exception as e:
        print(f"[AUTH PAM ERROR] {e}", file=sys.stderr)

    # 2. Tentativa via spwd e crypt (apenas Linux nativo como root)
    if os.name == 'posix':
        try:
            import spwd
            import crypt
            sp = spwd.getspnam(username)
            if sp and sp.sp_pwdp:
                crypted = crypt.crypt(password, sp.sp_pwdp)
                if crypted == sp.sp_pwdp:
                    return True
        except Exception:
            pass

    return False

def get_user_info(username: str) -> Dict[str, Any]:
    """Retorna dados do usuário do sistema Linux (UID, GID, Home, Grupos, Status 2FA)."""
    user_info = {
        "username": username,
        "is_root": False,
        "is_sudoer": False,
        "home": "/home/" + username,
        "uid": 1000,
        "gid": 1000,
        "groups": [],
        "totp_enabled": security.is_totp_enabled(username)
    }

    if os.name == 'posix':
        try:
            import pwd
            import grp
            pw = pwd.getpwnam(username)
            user_info["uid"] = pw.pw_uid
            user_info["gid"] = pw.pw_gid
            user_info["home"] = pw.pw_dir
            user_info["is_root"] = (pw.pw_uid == 0)

            user_groups = [g.gr_name for g in grp.getgrall() if username in g.gr_mem]
            primary_grp = grp.getgrgid(pw.pw_gid).gr_name
            if primary_grp not in user_groups:
                user_groups.append(primary_grp)
            user_info["groups"] = user_groups

            if pw.pw_uid == 0 or "sudo" in user_groups or "wheel" in user_groups or "admin" in user_groups:
                user_info["is_sudoer"] = True
        except Exception as e:
            print(f"[USER INFO ERROR] {e}", file=sys.stderr)

    return user_info

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """Cria um token JWT assinado incluindo session_id único."""
    to_encode = data.copy()
    if "session_id" not in to_encode:
        to_encode["session_id"] = secrets.token_hex(16)
        
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(hours=config.SESSION_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, config.SECRET_KEY, algorithm=config.JWT_ALGORITHM)
    return encoded_jwt

def create_temp_2fa_token(username: str) -> str:
    """Cria um token temporário de 5 minutos exclusivo para validação do 2FA."""
    to_encode = {
        "sub": username,
        "type": "2fa_pending",
        "exp": datetime.utcnow() + timedelta(minutes=5)
    }
    return jwt.encode(to_encode, config.SECRET_KEY, algorithm=config.JWT_ALGORITHM)

def create_temp_2fa_setup_token(username: str, secret: str) -> str:
    """Cria um token temporário de 10 minutos exclusivo para configuração inicial obrigatória do 2FA."""
    to_encode = {
        "sub": username,
        "type": "2fa_setup_pending",
        "secret": secret,
        "exp": datetime.utcnow() + timedelta(minutes=10)
    }
    return jwt.encode(to_encode, config.SECRET_KEY, algorithm=config.JWT_ALGORITHM)

def decode_access_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, config.SECRET_KEY, algorithms=[config.JWT_ALGORITHM])
        return payload
    except Exception:
        return None

def get_client_ip(request: Request) -> str:
    """Extrai o IP real do cliente considerando possíveis proxies reversos."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"

async def get_current_user(request: Request, credentials: Optional[HTTPAuthorizationCredentials] = Depends(http_bearer)) -> Dict[str, Any]:
    """
    Valida o usuário via Bearer Token ou Cookie.
    Aplica verificação de Timeout por Inatividade (30 minutos).
    """
    token = None
    if credentials:
        token = credentials.credentials
    elif "sysview_token" in request.cookies:
        token = request.cookies.get("sysview_token")
    elif "token" in request.query_params:
        token = request.query_params.get("token")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Não autenticado. Por favor, realize o login.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(token)
    if not payload or "sub" not in payload or payload.get("type") in ("2fa_pending", "2fa_setup_pending"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão inválida ou expirada. Faça login novamente.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Validar Timeout por Inatividade no banco SQLite
    session_id = payload.get("session_id")
    if session_id:
        is_active = security.validate_and_touch_session(session_id)
        if not is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sessão expirada por inatividade (30 min sem uso). Faça login novamente.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    username = payload["sub"]
    user_info = get_user_info(username)
    user_info["session_id"] = session_id
    return user_info

async def require_admin_user(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Exige que o usuário seja Root ou possua privilégios de Sudo."""
    if not current_user.get("is_root") and not current_user.get("is_sudoer"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado: esta operação exige privilégios de administrador (sudo)."
        )
    return current_user
