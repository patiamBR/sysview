import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Arquivo para persistir secret key entre reinicializações
SECRET_FILE = BASE_DIR / ".secret_key"
if SECRET_FILE.exists():
    SECRET_KEY = SECRET_FILE.read_text().strip()
else:
    SECRET_KEY = secrets.token_hex(32)
    try:
        SECRET_FILE.write_text(SECRET_KEY)
    except Exception:
        pass

# Configurações de Rede e Acesso (Loopback Seguro - Proxy Reverso Obrigatório)
HOST = os.getenv("SYSVIEW_HOST", "127.0.0.1")
PORT = int(os.getenv("SYSVIEW_PORT", "8000"))

# Segurança e Sessão
MANDATORY_2FA = True
JWT_ALGORITHM = "HS256"
SESSION_EXPIRE_HOURS = int(os.getenv("SYSVIEW_SESSION_HOURS", "24"))
INACTIVITY_TIMEOUT_MINUTES = 30
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

# Gerenciador de Arquivos
ROOT_DIR = os.getenv("SYSVIEW_ROOT_DIR", "/")
MAX_UPLOAD_SIZE_MB = int(os.getenv("SYSVIEW_MAX_UPLOAD_MB", "2048")) # 2GB padrão

# Versão do software
APP_NAME = "SysView Linux Server Manager"
APP_VERSION = "1.0.0"
