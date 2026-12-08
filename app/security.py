import os
import sys
import time
import sqlite3
import pyotp
import qrcode
import io
import base64
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List, Tuple
from fastapi import Request, HTTPException, status, WebSocket

import config

# Diretório para armazenamento do banco de dados de segurança
DATA_DIR = Path(config.BASE_DIR) / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "security.db"

# Parâmetros de segurança
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
INACTIVITY_TIMEOUT_MINUTES = 30

def get_db_connection() -> sqlite3.Connection:
    """Cria conexão com o banco SQLite com row_factory ativada."""
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn

def init_security_db():
    """Inicializa as tabelas de segurança, auditoria e 2FA."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        
        # 1. Tentativas de login para Rate Limiting
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ip_address TEXT NOT NULL,
                username TEXT NOT NULL,
                timestamp REAL NOT NULL,
                success INTEGER NOT NULL
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_attempts_ip ON login_attempts(ip_address, timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_attempts_user ON login_attempts(username, timestamp)")

        # 2. Configurações de segurança do usuário (2FA / Roles / Senha Sysview)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_security (
                username TEXT PRIMARY KEY,
                password_hash TEXT,
                totp_secret TEXT,
                totp_enabled INTEGER DEFAULT 0,
                role TEXT DEFAULT 'admin',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        # Adiciona coluna password_hash se a tabela já existia sem ela
        try:
            cursor.execute("ALTER TABLE user_security ADD COLUMN password_hash TEXT")
        except Exception:
            pass

        # 3. Logs de Auditoria
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                datetime_str TEXT NOT NULL,
                ip_address TEXT NOT NULL,
                user_agent TEXT,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT,
                status TEXT NOT NULL
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(username)")

        # 4. Controle de Sessões Ativas (para timeout por inatividade e revogação)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS active_sessions (
                session_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                ip_address TEXT NOT NULL,
                created_at REAL NOT NULL,
                last_activity REAL NOT NULL
            )
        """)
        conn.commit()

# Inicializar o banco ao carregar o módulo
init_security_db()

# ----------------- RATE LIMITING & BRUTE FORCE -----------------

def check_login_rate_limit(ip_address: str, username: str):
    """
    Verifica se o IP ou o usuário excederam o limite de tentativas falhas.
    Lança HTTPException 429 caso esteja bloqueado.
    """
    now = time.time()
    window_start = now - (LOCKOUT_MINUTES * 60)

    with get_db_connection() as conn:
        cursor = conn.cursor()
        # Contar falhas recentes do mesmo IP ou mesmo usuário
        cursor.execute("""
            SELECT COUNT(*), MAX(timestamp) 
            FROM login_attempts 
            WHERE (ip_address = ? OR username = ?) 
              AND success = 0 
              AND timestamp >= ?
        """, (ip_address, username, window_start))
        
        row = cursor.fetchone()
        fail_count = row[0] if row else 0
        last_failure = row[1] if row and row[1] else 0

        if fail_count >= MAX_LOGIN_ATTEMPTS:
            # Calcular tempo restante de bloqueio
            elapsed = now - last_failure
            remaining_seconds = int((LOCKOUT_MINUTES * 60) - elapsed)
            remaining_minutes = max(1, (remaining_seconds + 59) // 60)

            if remaining_seconds > 0:
                audit_log(
                    username=username,
                    action="LOGIN_BLOCKED",
                    details=f"Bloqueio ativo por força bruta ({fail_count} tentativas). Restam {remaining_minutes} min.",
                    ip_address=ip_address,
                    status="BLOCKED"
                )
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Muitas tentativas incorretas. Acesso bloqueado temporariamente. Tente novamente em {remaining_minutes} minuto(s)."
                )

def record_login_attempt(ip_address: str, username: str, success: bool, details: str = ""):
    """Registra uma tentativa de login e alimenta os logs de auditoria."""
    now = time.time()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO login_attempts (ip_address, username, timestamp, success)
            VALUES (?, ?, ?, ?)
        """, (ip_address, username, now, 1 if success else 0))
        
        # Limpar tentativas antigas (mais de 24h)
        cleanup_time = now - 86400
        cursor.execute("DELETE FROM login_attempts WHERE timestamp < ?", (cleanup_time,))
        conn.commit()

    action = "LOGIN_SUCCESS" if success else "LOGIN_FAILED"
    audit_log(
        username=username,
        action=action,
        details=details or ("Login bem-sucedido" if success else "Senha incorreta ou usuário inexistente"),
        ip_address=ip_address,
        status="SUCCESS" if success else "FAIL"
    )

# ----------------- LOGS DE AUDITORIA -----------------

def audit_log(
    username: str,
    action: str,
    details: str = "",
    ip_address: str = "127.0.0.1",
    user_agent: Optional[str] = None,
    status: str = "INFO"
):
    """Grava um registro auditável no banco SQLite."""
    now = time.time()
    datetime_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO audit_logs (timestamp, datetime_str, ip_address, user_agent, username, action, details, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (now, datetime_str, ip_address, user_agent or "N/A", username, action, details, status))
            conn.commit()
    except Exception as e:
        print(f"[AUDIT LOG ERROR] {e}", file=sys.stderr)

def get_audit_logs(limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    """Recupera os registros de auditoria mais recentes."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, datetime_str, ip_address, username, action, details, status
            FROM audit_logs
            ORDER BY id DESC
            LIMIT ? OFFSET ?
        """, (limit, offset))
        rows = cursor.fetchall()
        return [dict(row) for row in rows]

# ----------------- 2FA / TOTP (Dois Fatores) -----------------

def is_totp_enabled(username: str) -> bool:
    """Verifica se o usuário possui 2FA ativo."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT totp_enabled FROM user_security WHERE username = ?", (username,))
        row = cursor.fetchone()
        return bool(row and row["totp_enabled"] == 1)

def get_totp_secret(username: str) -> Optional[str]:
    """Retorna o segredo TOTP do usuário."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT totp_secret FROM user_security WHERE username = ?", (username,))
        row = cursor.fetchone()
        return row["totp_secret"] if row else None

def generate_totp_setup(username: str) -> Dict[str, Any]:
    """
    Gera um novo segredo TOTP e renderiza o QR Code em Base64 (PNG).
    Compatível com Google Authenticator, Authy, etc.
    """
    secret = pyotp.random_base32()
    totp = pyotp.TOTP(secret)
    provisioning_uri = totp.provisioning_uri(
        name=username,
        issuer_name="SysView Ubuntu Server"
    )

    # Gerar imagem do QR Code em memória
    qr = qrcode.QRCode(
        version=1,
        box_size=6,
        border=2
    )
    qr.add_data(provisioning_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    qr_base64 = base64.b64encode(buffered.getvalue()).decode("utf-8")

    return {
        "secret": secret,
        "qr_code_image": f"data:image/png;base64,{qr_base64}",
        "manual_entry_key": secret
    }

def verify_and_enable_totp(username: str, secret: str, code: str) -> bool:
    """Valida o código de teste e ativa permanentemente o 2FA para o usuário."""
    totp = pyotp.TOTP(secret)
    if not totp.verify(code.strip()):
        return False

    now = time.time()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO user_security (username, totp_secret, totp_enabled, created_at, updated_at)
            VALUES (?, ?, 1, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                totp_secret = excluded.totp_secret,
                totp_enabled = 1,
                updated_at = excluded.updated_at
        """, (username, secret, now, now))
        conn.commit()

    audit_log(username, "2FA_ENABLED", "Autenticação em dois fatores (TOTP) ativada.", status="SUCCESS")
    return True

def disable_totp(username: str) -> bool:
    """Desativa o 2FA para o usuário."""
    now = time.time()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE user_security
            SET totp_enabled = 0, totp_secret = NULL, updated_at = ?
            WHERE username = ?
        """, (now, username))
        conn.commit()

    audit_log(username, "2FA_DISABLED", "Autenticação em dois fatores desativada.", status="WARNING")
    return True

def verify_totp_code(username: str, code: str) -> bool:
    """Valida um código TOTP durante o fluxo de login."""
    secret = get_totp_secret(username)
    if not secret:
        return False
    totp = pyotp.TOTP(secret)
    # Permite valid_window=1 (30s antes ou depois para compensar relógios levemente descalibrados)
    return totp.verify(code.strip(), valid_window=1)

# ----------------- TIMEOUT DE INATIVIDADE & SESSÕES -----------------

def register_session(session_id: str, username: str, ip_address: str):
    """Registra uma nova sessão ativa com timestamp atual."""
    now = time.time()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO active_sessions (session_id, username, ip_address, created_at, last_activity)
            VALUES (?, ?, ?, ?, ?)
        """, (session_id, username, ip_address, now, now))
        conn.commit()

def validate_and_touch_session(session_id: str) -> bool:
    """
    Verifica se a sessão não atingiu o timeout de inatividade.
    Se estiver válida, atualiza o timestamp da última atividade.
    """
    now = time.time()
    max_idle_seconds = INACTIVITY_TIMEOUT_MINUTES * 60

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT username, last_activity FROM active_sessions WHERE session_id = ?", (session_id,))
        row = cursor.fetchone()
        
        if not row:
            # Sessão não cadastrada ou já revogada
            return False

        last_activity = row["last_activity"]
        if (now - last_activity) > max_idle_seconds:
            # Sessão inativa! Remove do banco
            cursor.execute("DELETE FROM active_sessions WHERE session_id = ?", (session_id,))
            conn.commit()
            return False

        # Sessão ativa: atualiza last_activity
        cursor.execute("UPDATE active_sessions SET last_activity = ? WHERE session_id = ?", (now, session_id))
        conn.commit()
        return True

def revoke_session(session_id: str):
    """Remove uma sessão ativa ao fazer logout."""
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM active_sessions WHERE session_id = ?", (session_id,))
        conn.commit()

def set_user_password(username: str, password: str) -> bool:
    """Define ou atualiza a senha de acesso do SysView para um usuário."""
    import hashlib
    salt = "sysview_salt_2026"
    pwd_hash = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
    now = time.time()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT username FROM user_security WHERE username = ?", (username,))
        if cursor.fetchone():
            cursor.execute(
                "UPDATE user_security SET password_hash = ?, updated_at = ? WHERE username = ?",
                (pwd_hash, now, username)
            )
        else:
            cursor.execute(
                "INSERT INTO user_security (username, password_hash, totp_enabled, created_at, updated_at) VALUES (?, ?, 0, ?, ?)",
                (username, pwd_hash, now, now)
            )
        conn.commit()
    return True

def verify_user_custom_password(username: str, password: str) -> bool:
    """Valida a senha do SysView gravada no banco SQLite."""
    import hashlib
    salt = "sysview_salt_2026"
    pwd_hash = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT password_hash FROM user_security WHERE username = ?", (username,))
        row = cursor.fetchone()
        if row and row["password_hash"]:
            return row["password_hash"] == pwd_hash
    return False

# ----------------- PROTEÇÃO CONTRA WEBSOCKET HIJACKING (ORIGIN) -----------------

def validate_websocket_origin(websocket: WebSocket) -> bool:
    """
    Valida se o cabeçalho Origin da conexão WebSocket é confiável.
    Evita Cross-Site WebSocket Hijacking (CSWSH).
    """
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host")

    if not origin:
        return bool(host)

    origin_clean = origin.replace("http://", "").replace("https://", "").rstrip("/")
    host_clean = host.rstrip("/") if host else ""

    if origin_clean == host_clean:
        return True

    # Origens extras confiáveis (ex.: proxy com outro domínio): SYSVIEW_TRUSTED_ORIGINS="painel.exemplo.com,100.64.0.1:8000"
    trusted = {"localhost", "127.0.0.1"} | {
        o.strip().lower() for o in os.getenv("SYSVIEW_TRUSTED_ORIGINS", "").split(",") if o.strip()
    }
    origin_host = origin_clean.lower()
    if origin_host in trusted or origin_host.split(":")[0] in trusted:
        return True

    return False
