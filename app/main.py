import os
import sys
import asyncio
import traceback
import secrets
import tempfile
import zipfile
from typing import Optional, List
from pathlib import Path

from fastapi import (
    FastAPI, Request, Response, Depends, HTTPException, status,
    WebSocket, WebSocketDisconnect, UploadFile, File, Form, Query,
    BackgroundTasks
)
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

import config
from app import auth
from app import security
from app import system_monitor
from app import file_manager
from app import docker_manager
from app import services_manager
from app import integrations_manager
from app import tunnel_manager
from app import alerts_manager
from app import maintenance_manager
from app import hardware_manager
from app import gdrive_backup_manager
from app import firebase_manager

app = FastAPI(
    title=config.APP_NAME,
    version=config.APP_VERSION,
    description="Painel de Controle e Gerenciador de Arquivos Web Seguro para Ubuntu Server"
)

# Compressão das respostas (HTML, JS, CSS e JSON grandes)
app.add_middleware(GZipMiddleware, minimum_size=1024)

@app.middleware("http")
async def static_cache_headers(request: Request, call_next):
    """Arquivos com ?v= (cache-buster) ficam em cache por 1 ano; o resto revalida via ETag."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        if "v=" in request.url.query:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
    return response

# CORS Seguro com Suporte a LAN, Tailscale, Cloudflare e Localhost (HTTP e HTTPS)
app.add_middleware(
    CORSMiddleware,
    # O painel chama a API na mesma origem (não precisa de CORS). Origens extras só se configuradas.
    allow_origins=[
        o if o.startswith("http") else f"https://{o}"
        for o in os.getenv("SYSVIEW_TRUSTED_ORIGINS", "").split(",") if o.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

# Modelos Pydantic para validação
class LoginRequest(BaseModel):
    username: str
    password: str

class Verify2FARequest(BaseModel):
    temp_token: str
    code: str

class FirebaseGoogleLoginRequest(BaseModel):
    id_token: str

class SetupAndVerify2FARequest(BaseModel):
    temp_token: str
    secret: str
    code: str

class Enable2FARequest(BaseModel):
    secret: str
    code: str

class MkdirRequest(BaseModel):
    parent_path: str
    folder_name: str

class CreateFileRequest(BaseModel):
    parent_path: str
    file_name: str
    content: Optional[str] = ""

class SaveFileRequest(BaseModel):
    file_path: str
    content: str

class RenameRequest(BaseModel):
    old_path: str
    new_name: str

class DeleteRequest(BaseModel):
    path: str

class ChmodRequest(BaseModel):
    path: str
    mode: str

class DockerActionRequest(BaseModel):
    action: str

class ServiceActionRequest(BaseModel):
    action: str

class GDriveConfigPayload(BaseModel):
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    redirect_uri: Optional[str] = None
    folders_to_backup: Optional[List[str]] = None
    backup_interval_hours: Optional[int] = None
    enabled: Optional[bool] = None
    access_token: Optional[str] = None
    user_email: Optional[str] = None

class GDriveExchangeCodePayload(BaseModel):
    code: str
    redirect_uri: Optional[str] = None

# ----------------- ROTAS DE AUTENTICAÇÃO BLINDADAS -----------------

@app.post("/api/auth/login")
def login(credentials: LoginRequest, request: Request, response: Response):
    """
    Autenticação contra o PAM do Ubuntu Server com:
    - Proteção contra força bruta (Rate Limiting por IP e Usuário)
    - Suporte a 2FA / TOTP (Dois Fatores)
    - Registro em Logs de Auditoria
    """
    client_ip = auth.get_client_ip(request)
    username = credentials.username.strip()

    # 1. Verificar Rate Limit (bloqueia tentativas repetidas)
    security.check_login_rate_limit(client_ip, username)

    # 2. Autenticar no PAM
    success = auth.authenticate_linux_user(username, credentials.password)
    if not success:
        security.record_login_attempt(client_ip, username, False, "Senha incorreta ou usuário inexistente")
        try:
            alerts_manager.notify_security_brute(username, client_ip, "Senha incorreta ou usuário inexistente")
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais inválidas. Verifique o usuário e senha do servidor Ubuntu."
        )

    # 3. 2FA OBRIGATÓRIO PARA TODOS OS LOGINS
    if security.is_totp_enabled(username):
        temp_token = auth.create_temp_2fa_token(username)
        return {
            "require_2fa": True,
            "require_2fa_setup": False,
            "temp_token": temp_token,
            "message": "Autenticação primária correta. Informe o código 2FA do seu aplicativo autenticador."
        }
    else:
        # Se ainda não ativou 2FA, exige configuração obrigatória imediata no primeiro acesso
        setup_data = security.generate_totp_setup(username)
        temp_token = auth.create_temp_2fa_setup_token(username, setup_data["secret"])
        security.audit_log(username, "2FA_SETUP_REQUIRED", "Configuração de 2FA exigida no login", ip_address=client_ip, status="INFO")
        return {
            "require_2fa": False,
            "require_2fa_setup": True,
            "temp_token": temp_token,
            "setup": setup_data,
            "message": "Autenticação em Dois Fatores (2FA) é obrigatória. Escaneie o QR Code no seu celular para concluir o acesso."
        }

@app.post("/api/auth/setup-and-verify-2fa")
def setup_and_verify_2fa(payload: SetupAndVerify2FARequest, request: Request, response: Response):
    """Ativa o 2FA obrigatório e emite o token de sessão final."""
    client_ip = auth.get_client_ip(request)
    token_data = auth.decode_access_token(payload.temp_token)
    if not token_data or token_data.get("type") != "2fa_setup_pending":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão de configuração 2FA expirada ou inválida. Faça login novamente."
        )

    username = token_data["sub"]
    token_secret = token_data.get("secret")
    if not token_secret or token_secret != payload.secret.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Chave secreta inválida."
        )

    # Validar o código contra o segredo
    success = security.verify_and_enable_totp(username, token_secret, payload.code)
    if not success:
        security.audit_log(username, "2FA_SETUP_FAILED", "Código 2FA inválido fornecido durante configuração obrigatória.", ip_address=client_ip, status="FAIL")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código 2FA inválido ou expirado. Verifique o relógio do seu celular e tente novamente."
        )

    session_id = secrets.token_hex(16)
    security.register_session(session_id, username, client_ip)
    security.record_login_attempt(client_ip, username, True, "Primeiro login com ativação obrigatória de 2FA")

    user_info = auth.get_user_info(username)
    token = auth.create_access_token({"sub": username, "uid": user_info.get("uid"), "session_id": session_id})

    response.set_cookie(
        key="sysview_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=config.SESSION_EXPIRE_HOURS * 3600
    )

    return {
        "success": True,
        "token": token,
        "user": user_info,
        "message": "Autenticação em Dois Fatores configurada com sucesso!"
    }

@app.post("/api/auth/verify-2fa")
def verify_2fa(payload: Verify2FARequest, request: Request, response: Response):
    """Valida o código de 6 dígitos do 2FA para emissão do token de sessão final."""
    client_ip = auth.get_client_ip(request)
    
    token_data = auth.decode_access_token(payload.temp_token)
    if not token_data or token_data.get("type") != "2fa_pending":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão de validação 2FA expirada ou inválida. Faça login novamente."
        )

    username = token_data["sub"]

    # Verificar código TOTP
    valid = security.verify_totp_code(username, payload.code)
    if not valid:
        security.audit_log(username, "2FA_FAILED", "Código 2FA incorreto informado no login.", ip_address=client_ip, status="FAIL")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Código 2FA inválido ou expirado. Verifique o relógio do seu celular e tente novamente."
        )

    # Sucesso 2FA
    session_id = secrets.token_hex(16)
    security.register_session(session_id, username, client_ip)
    security.record_login_attempt(client_ip, username, True, "Login concluído com sucesso via 2FA/TOTP")
    try:
        alerts_manager.notify_admin_login(username, client_ip)
    except Exception:
        pass

    user_info = auth.get_user_info(username)
    token = auth.create_access_token({"sub": username, "uid": user_info.get("uid"), "session_id": session_id})

    response.set_cookie(
        key="sysview_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=config.SESSION_EXPIRE_HOURS * 3600
    )

    return {
        "success": True,
        "token": token,
        "user": user_info,
        "message": "Autenticação 2FA confirmada com sucesso!"
    }

@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get("sysview_token") or request.headers.get("authorization", "").replace("Bearer ", "")
    if token:
        payload = auth.decode_access_token(token)
        if payload and "session_id" in payload:
            security.revoke_session(payload["session_id"])
            security.audit_log(payload.get("sub", "unknown"), "LOGOUT", "Sessão encerrada pelo usuário.", ip_address=auth.get_client_ip(request))
            
    response.delete_cookie("sysview_token")
    return {"success": True, "message": "Sessão encerrada com sucesso."}

@app.get("/api/auth/me")
def get_me(user: dict = Depends(auth.get_current_user)):
    return user

@app.get("/api/auth/firebase/config")
def get_firebase_config_endpoint():
    """Retorna credenciais públicas do Firebase para o frontend inicializar o Google Auth."""
    return firebase_manager.get_firebase_config()

@app.post("/api/auth/firebase/google")
def login_with_firebase_google(payload: FirebaseGoogleLoginRequest, request: Request, response: Response):
    """
    Autenticação direta com Google via Firebase:
    - Valida ID Token assinado pelo Google/Firebase
    - Mapeia email autenticado do Google (liberado em SYSVIEW_GOOGLE_EMAILS) para usuário administrador do servidor
    - Cria sessão JWT blindada e auditada no SysView
    """
    client_ip = auth.get_client_ip(request)
    result = firebase_manager.verify_firebase_id_token(payload.id_token)
    
    if not result.get("success"):
        security.record_login_attempt(client_ip, "google_auth", False, result.get("error", "Token inválido"))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=result.get("error", "Falha na validação do token Google/Firebase")
        )

    email = result["email"]
    # Conta Google liberada entra como SYSVIEW_GOOGLE_USER (padrão: o usuário que roda o SysView)
    import pwd
    target_username = os.getenv("SYSVIEW_GOOGLE_USER") or pwd.getpwuid(os.getuid()).pw_name
    user_info = auth.get_user_info(target_username)
    if not user_info:
        raise HTTPException(status_code=500, detail=f"Usuário '{target_username}' (SYSVIEW_GOOGLE_USER) não existe neste servidor.")

    # Cria sessão do SysView
    session_id = secrets.token_hex(16)
    security.register_session(session_id, target_username, client_ip)
    security.record_login_attempt(client_ip, f"google:{email}", True, f"Login bem-sucedido via Google/Firebase ({email})")
    security.audit_log(
        target_username,
        "FIREBASE_GOOGLE_LOGIN",
        f"Login com Google bem-sucedido: {email} ({result.get('name')})",
        ip_address=client_ip,
        status="SUCCESS"
    )

    try:
        alerts_manager.notify_admin_login(f"{target_username} (via Google: {email})", client_ip)
    except Exception:
        pass

    token = auth.create_access_token({
        "sub": target_username,
        "uid": user_info.get("uid", 1000),
        "session_id": session_id,
        "google_email": email
    })

    response.set_cookie(
        key="sysview_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=config.SESSION_EXPIRE_HOURS * 3600
    )

    return {
        "success": True,
        "token": token,
        "user": user_info,
        "google_user": {
            "email": email,
            "name": result.get("name"),
            "picture": result.get("picture")
        },
        "message": f"Bem-vindo(a), {result.get('name') or email}! Login com Google realizado com sucesso."
    }

# ----------------- CONFIGURAÇÃO DE 2FA / TOTP -----------------

@app.get("/api/security/2fa/setup")
def setup_2fa(user: dict = Depends(auth.get_current_user)):
    """Gera chave secreta e imagem de QR Code para vincular no app autenticador."""
    setup_data = security.generate_totp_setup(user["username"])
    return setup_data

@app.post("/api/security/2fa/enable")
def enable_2fa(payload: Enable2FARequest, user: dict = Depends(auth.get_current_user)):
    """Confirma o código de 6 dígitos e ativa o 2FA para o usuário."""
    success = security.verify_and_enable_totp(user["username"], payload.secret, payload.code)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código 2FA incorreto. O autenticador não foi ativado."
        )
    return {"success": True, "message": "Autenticação em Dois Fatores (2FA) ativada com sucesso!"}

@app.post("/api/security/2fa/disable")
def disable_2fa(user: dict = Depends(auth.get_current_user)):
    """Impede desativação total de 2FA pois a política de segurança do servidor exige 2FA ativo."""
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="A política de segurança deste servidor exige 2FA ativo para todas as contas. O 2FA não pode ser desativado."
    )

# ----------------- LOGS DE AUDITORIA -----------------

@app.get("/api/security/audit-logs")
def fetch_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: dict = Depends(auth.get_current_user)
):
    """Retorna os logs de auditoria do sistema."""
    return security.get_audit_logs(limit=limit, offset=offset)

# ----------------- ROTAS DE MONITORAMENTO -----------------

@app.get("/api/system/overview")
def system_overview(user: dict = Depends(auth.get_current_user)):
    return system_monitor.get_system_overview()

@app.get("/api/system/hardware")
def system_hardware(user: dict = Depends(auth.get_current_user)):
    """Retorna especificações completas de hardware da máquina hospedeira."""
    return hardware_manager.get_system_hardware_info()

@app.get("/api/system/metrics")
def system_metrics(user: dict = Depends(auth.get_current_user)):
    return system_monitor.get_cached_telemetry()

@app.get("/api/system/processes")
def system_processes(
    sort: str = Query("cpu"),
    limit: int = Query(25, ge=5, le=100),
    user: dict = Depends(auth.get_current_user)
):
    if sort not in ("cpu", "memory"):
        sort = "cpu"
    return system_monitor.get_top_processes(limit=limit, sort_by=sort)

@app.post("/api/system/processes/{pid}/kill")
def kill_process(pid: int, request: Request, user: dict = Depends(auth.get_current_user)):
    """Encerra um processo (registra em log de auditoria)."""
    import psutil
    try:
        proc = psutil.Process(pid)
        proc_name = proc.name()
        proc.terminate()
        
        security.audit_log(
            username=user["username"],
            action="PROCESS_KILL",
            details=f"Processo '{proc_name}' (PID {pid}) finalizado.",
            ip_address=auth.get_client_ip(request),
            status="SUCCESS"
        )
        return {"success": True, "message": f"Processo '{proc_name}' (PID {pid}) finalizado."}
    except psutil.AccessDenied:
        security.audit_log(
            username=user["username"],
            action="PROCESS_KILL_DENIED",
            details=f"Permissão negada ao tentar matar PID {pid}.",
            ip_address=auth.get_client_ip(request),
            status="FAIL"
        )
        raise HTTPException(status_code=403, detail=f"Permissão negada para finalizar o processo PID {pid}.")
    except psutil.NoSuchProcess:
        raise HTTPException(status_code=404, detail=f"Processo PID {pid} não encontrado.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ----------------- WEBSOCKET DE MÉTRICAS COM VALIDAÇÃO DE ORIGIN -----------------

@app.websocket("/ws/metrics")
async def websocket_metrics(websocket: WebSocket):
    """Transmite telemetria validando Origin contra CSWSH e token de sessão."""
    await websocket.accept()

    # Validação de Origin (Proteção contra Cross-Site WebSocket Hijacking)
    if not security.validate_websocket_origin(websocket):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    token = websocket.query_params.get("token") or websocket.cookies.get("sysview_token")
    if not token or not auth.decode_access_token(token):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        while True:
            metrics = await run_in_threadpool(system_monitor.get_cached_telemetry)
            await websocket.send_json(metrics)
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass

# ----------------- WEBSOCKET DE TERMINAL INTERATIVO (PTY + TMUX) -----------------

@app.websocket("/ws/terminal")
async def websocket_terminal(
    websocket: WebSocket,
    session_id: str = Query("default"),
    cols: int = Query(80),
    rows: int = Query(24),
    tz: Optional[str] = Query(None)
):
    """Terminal interativo com PTY real rodando sob o usuário autenticado."""
    await websocket.accept()

    # Validação de Origin (Proteção contra Cross-Site WebSocket Hijacking)
    if not security.validate_websocket_origin(websocket):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    token = websocket.query_params.get("token") or websocket.cookies.get("sysview_token")
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    payload = auth.decode_access_token(token)
    if not payload or "sub" not in payload or payload.get("type") == "2fa_pending":
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    username = payload["sub"]
    client_tz = tz or websocket.query_params.get("tz") or "America/Manaus"

    from app.terminal_manager import terminal_manager
    session = terminal_manager.get_or_create(session_id, username, cols, rows, timezone=client_tz)
    session.resize(cols, rows)

    loop = asyncio.get_event_loop()
    queue = asyncio.Queue()

    def on_pty_readable():
        if session.master_fd is None:
            return
        try:
            data = os.read(session.master_fd, 4096)
            if data:
                asyncio.run_coroutine_threadsafe(queue.put(data.decode("utf-8", errors="replace")), loop)
        except (BlockingIOError, InterruptedError):
            pass
        except Exception:
            pass

    try:
        loop.add_reader(session.master_fd, on_pty_readable)
    except Exception:
        pass

    async def pty_to_websocket():
        try:
            while True:
                chunk = await queue.get()
                await websocket.send_text(chunk)
        except Exception:
            pass

    async def inactivity_checker():
        """Monitora inatividade do terminal web e encerra após 30 min sem uso."""
        try:
            while True:
                await asyncio.sleep(60)
                if session.is_idle_timeout():
                    security.audit_log(username, "TERMINAL_TIMEOUT", f"Sessão de terminal desconectada por inatividade (ID: {session_id})", ip_address=client_ip, status="WARNING")
                    try:
                        await websocket.send_text("\r\n\x1b[33m⚠ Sessão do terminal desconectada por inatividade (30 minutos sem interação).\x1b[0m\r\n")
                        await websocket.close(code=status.WS_1000_NORMAL_CLOSURE)
                    except Exception:
                        pass
                    break
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    sender_task = asyncio.create_task(pty_to_websocket())
    timeout_task = asyncio.create_task(inactivity_checker())
    client_ip = auth.get_client_ip(websocket)
    security.audit_log(username, "TERMINAL_START", f"Sessão de terminal aberta (ID: {session_id})", ip_address=client_ip)

    try:
        while True:
            msg = await websocket.receive_text()
            session.touch()
            if msg.startswith("{") and "resize" in msg:
                try:
                    import json
                    cmd = json.loads(msg)
                    if cmd.get("type") == "resize":
                        session.resize(cmd.get("cols", 80), cmd.get("rows", 24))
                        continue
                except Exception:
                    pass
            session.write(msg)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        sender_task.cancel()
        timeout_task.cancel()
        if session.master_fd:
            try:
                loop.remove_reader(session.master_fd)
            except Exception:
                pass
        security.audit_log(username, "TERMINAL_END", f"Sessão de terminal desconectada (ID: {session_id})", ip_address=client_ip)

# ----------------- GERENCIADOR DE ARQUIVOS (AUDITADO E PROTEGIDO) -----------------

@app.get("/api/files/list")
def list_files(path: str = Query("/"), user: dict = Depends(auth.get_current_user)):
    try:
        if path == "~" or not path:
            path = user.get("home", "/")
        return file_manager.list_directory(path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/files/folder-size")
def get_folder_size_endpoint(path: str = Query(...), user: dict = Depends(auth.get_current_user)):
    """Calcula sob demanda o tamanho de uma pasta específica no disco."""
    try:
        return file_manager.get_folder_size(path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/files/download")
def download_file(
    path: str = Query(...),
    background_tasks: BackgroundTasks = None,
    request: Request = None,
    user: dict = Depends(auth.get_current_user)
):
    target_path = file_manager.safe_resolve_path(path)
    if not target_path.exists():
        raise HTTPException(status_code=404, detail="Arquivo ou pasta não encontrado.")

    # 1. DOWNLOAD DE ARQUIVO INDIVIDUAL
    if target_path.is_file():
        security.audit_log(
            username=user["username"],
            action="FILE_DOWNLOAD",
            details=f"Download de arquivo: {str(target_path)}",
            ip_address=auth.get_client_ip(request) if request else "127.0.0.1"
        )
        return FileResponse(
            path=str(target_path),
            filename=target_path.name,
            media_type="application/octet-stream"
        )

    # 2. DOWNLOAD DE PASTA INTEIRA COMPACTADA EM .ZIP
    elif target_path.is_dir():
        # Trava de segurança: impede zipar a raiz "/" pura do sistema
        if str(target_path) in ("/", ""):
            raise HTTPException(status_code=400, detail="Não é permitido compactar o diretório raiz (/) inteiro.")

        safe_folder_name = target_path.name if target_path.name else "pasta_servidor"
        zip_filename = f"{safe_folder_name}.zip"

        temp_dir = tempfile.gettempdir()
        temp_zip = tempfile.NamedTemporaryFile(delete=False, suffix=".zip", dir=temp_dir)
        temp_zip.close()

        try:
            with zipfile.ZipFile(temp_zip.name, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for root, dirs, files in os.walk(target_path):
                    for file in files:
                        full_file_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_file_path, target_path)
                        try:
                            zf.write(full_file_path, arcname=rel_path)
                        except (PermissionError, FileNotFoundError, OSError):
                            continue
        except Exception as e:
            if os.path.exists(temp_zip.name):
                try:
                    os.remove(temp_zip.name)
                except Exception:
                    pass
            raise HTTPException(status_code=500, detail=f"Erro ao compactar pasta: {str(e)}")

        security.audit_log(
            username=user["username"],
            action="FOLDER_DOWNLOAD_ZIP",
            details=f"Download de pasta compactada (.zip): {str(target_path)} ({zip_filename})",
            ip_address=auth.get_client_ip(request) if request else "127.0.0.1"
        )

        if background_tasks:
            background_tasks.add_task(os.remove, temp_zip.name)

        return FileResponse(
            path=temp_zip.name,
            filename=zip_filename,
            media_type="application/zip",
            background=background_tasks
        )
    else:
        raise HTTPException(status_code=400, detail="Tipo de item inválido para download.")

@app.post("/api/files/upload")
async def upload_files(
    destination: str = Form(...),
    files: List[UploadFile] = File(...),
    request: Request = None,
    user: dict = Depends(auth.get_current_user)
):
    dest_path = file_manager.safe_resolve_path(destination)
    if not dest_path.exists() or not dest_path.is_dir():
        raise HTTPException(status_code=400, detail="Diretório de destino inválido.")

    saved_files = []
    for file in files:
        # Sanitizar nome de arquivo contra path traversal
        clean_name = os.path.basename(file.filename)
        target_file = dest_path / clean_name
        try:
            with open(target_file, "wb") as buffer:
                while content := await file.read(1024 * 1024):
                    buffer.write(content)
            saved_files.append(clean_name)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Erro ao salvar '{clean_name}': {str(e)}")

    security.audit_log(
        username=user["username"],
        action="FILE_UPLOAD",
        details=f"Upload de {len(saved_files)} arquivo(s) em '{destination}': {', '.join(saved_files[:5])}",
        ip_address=auth.get_client_ip(request) if request else "127.0.0.1"
    )

    return {"success": True, "saved_files": saved_files, "count": len(saved_files)}

@app.post("/api/files/mkdir")
def make_directory(payload: MkdirRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    try:
        new_dir = file_manager.create_directory(payload.parent_path, payload.folder_name)
        security.audit_log(user["username"], "FILE_MKDIR", f"Criada pasta: {new_dir}", ip_address=auth.get_client_ip(request))
        return {"success": True, "created_path": new_dir}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/files/create-file")
def make_file(payload: CreateFileRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    try:
        new_file = file_manager.create_file(payload.parent_path, payload.file_name, payload.content or "")
        security.audit_log(user["username"], "FILE_CREATE", f"Criado arquivo: {new_file}", ip_address=auth.get_client_ip(request))
        return {"success": True, "created_path": new_file}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/files/read")
def read_file(path: str = Query(...), user: dict = Depends(auth.get_current_user)):
    try:
        return file_manager.read_text_file(path)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/files/save")
def save_file(payload: SaveFileRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    try:
        file_manager.save_text_file(payload.file_path, payload.content)
        security.audit_log(user["username"], "FILE_EDIT", f"Arquivo editado e salvo: {payload.file_path}", ip_address=auth.get_client_ip(request))
        return {"success": True, "message": "Arquivo salvo com sucesso!"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/files/rename")
def rename(payload: RenameRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    try:
        new_path = file_manager.rename_item(payload.old_path, payload.new_name)
        security.audit_log(user["username"], "FILE_RENAME", f"Renomeado '{payload.old_path}' para '{new_path}'", ip_address=auth.get_client_ip(request))
        return {"success": True, "new_path": new_path}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/files/delete")
def delete(payload: DeleteRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    try:
        file_manager.delete_item(payload.path)
        security.audit_log(user["username"], "FILE_DELETE", f"Excluído: {payload.path}", ip_address=auth.get_client_ip(request), status="WARNING")
        return {"success": True, "message": "Item removido com sucesso."}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/files/chmod")
def chmod(payload: ChmodRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    try:
        file_manager.change_permissions(payload.path, payload.mode)
        security.audit_log(user["username"], "FILE_CHMOD", f"Chmod de '{payload.path}' para {payload.mode}", ip_address=auth.get_client_ip(request))
        return {"success": True, "message": f"Permissões alteradas para {payload.mode}."}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

# ----------------- GESTÃO DOCKER -----------------

@app.get("/api/docker/containers")
def get_docker_containers(user: dict = Depends(auth.get_current_user)):
    """Retorna a lista completa de containers Docker com status e portas."""
    return {"containers": docker_manager.list_containers()}

@app.post("/api/docker/containers/{container_id}/action")
async def container_action_endpoint(container_id: str, payload: DockerActionRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    """Inicia, pausa, para ou reinicia um container Docker."""
    res = await run_in_threadpool(docker_manager.action_container, container_id, payload.action)
    integrations_manager.invalidate_status_cache()
    security.audit_log(user["username"], "DOCKER_ACTION", f"{payload.action} no container {container_id}", ip_address=auth.get_client_ip(request))
    if not res["success"]:
        raise HTTPException(status_code=400, detail=res["message"])

    # Dispara checagem imediata de alertas após 1.2s para atualizar status e notificar na hora
    async def _trigger_alert():
        await asyncio.sleep(1.2)
        try:
            await asyncio.to_thread(alerts_manager.check_and_alert_now)
        except Exception:
            pass
    asyncio.create_task(_trigger_alert())

    return res

@app.get("/api/docker/containers/{container_id}/logs")
def container_logs_endpoint(container_id: str, tail: int = 150, user: dict = Depends(auth.get_current_user)):
    """Obtém as linhas de log em tempo real do container Docker."""
    res = docker_manager.get_container_logs(container_id, tail)
    return res

# ----------------- SERVIÇOS SYSTEMD -----------------

@app.get("/api/services")
def get_services_endpoint(user: dict = Depends(auth.get_current_user)):
    """Lista serviços essenciais e gerais do systemd com status."""
    return services_manager.list_services()

@app.post("/api/services/{service_name}/action")
async def service_action_endpoint(service_name: str, payload: ServiceActionRequest, request: Request, user: dict = Depends(auth.get_current_user)):
    """Inicia, reinicia ou para um serviço systemd."""
    res = await run_in_threadpool(services_manager.action_service, service_name, payload.action)
    integrations_manager.invalidate_status_cache()
    security.audit_log(user["username"], "SERVICE_ACTION", f"{payload.action} no serviço {service_name}", ip_address=auth.get_client_ip(request))
    if not res["success"]:
        raise HTTPException(status_code=400, detail=res["message"])

    # Dispara checagem imediata de alertas após 1.2s
    async def _trigger_alert():
        await asyncio.sleep(1.2)
        try:
            await asyncio.to_thread(alerts_manager.check_and_alert_now)
        except Exception:
            pass
    asyncio.create_task(_trigger_alert())

    return res

@app.get("/api/services/{service_name}/logs")
def service_logs_endpoint(service_name: str, lines: int = 60, user: dict = Depends(auth.get_current_user)):
    """Obtém logs do journalctl para o serviço especificado."""
    res = services_manager.get_service_logs(service_name, lines)
    return res

# ----------------- APIS, SERVIÇOS & FIREBASE -----------------

@app.get("/api/integrations")
def get_integrations_endpoint(user: dict = Depends(auth.get_current_user)):
    """Retorna status completo das APIs, serviços, containers, túneis e Firebase."""
    return integrations_manager.get_integrations_status()

# ----------------- TÚNEL CLOUDFLARE & ACESSO EXTERNO -----------------

@app.get("/api/tunnel/status")
def get_tunnel_status_endpoint(user: dict = Depends(auth.get_current_user)):
    """Retorna status do túnel Cloudflare e endereços de acesso (Local, Tailscale, Público)."""
    return tunnel_manager.get_tunnel_status()

@app.post("/api/tunnel/start")
def start_tunnel_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Inicia o túnel Cloudflare para acesso público seguro na porta 8888."""
    security.audit_log(user["username"], "TUNNEL_START", "Ativação do túnel Cloudflare para SysView", ip_address=auth.get_client_ip(request))
    return tunnel_manager.start_tunnel()

@app.post("/api/tunnel/stop")
def stop_tunnel_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Encerra o túnel Cloudflare do SysView."""
    security.audit_log(user["username"], "TUNNEL_STOP", "Desativação do túnel Cloudflare para SysView", ip_address=auth.get_client_ip(request))
    return tunnel_manager.stop_tunnel()

# ----------------- CENTRAL DE ALERTAS E INCIDENTES -----------------

@app.get("/api/alerts/config")
def get_alerts_config_endpoint(user: dict = Depends(auth.get_current_user)):
    """Retorna configurações de alertas e notificações."""
    return alerts_manager.get_alerts_config()

@app.get("/api/alerts/whatsapp/status")
def get_whatsapp_status_endpoint(user: dict = Depends(auth.get_current_user)):
    """Retorna o estado da conexão WhatsApp na Evolution API."""
    return alerts_manager.get_whatsapp_status()

@app.get("/api/alerts/whatsapp/qr")
def get_whatsapp_qr_endpoint(instance: Optional[str] = None, user: dict = Depends(auth.get_current_user)):
    """Retorna o QR Code base64 da Evolution API para pareamento."""
    return alerts_manager.get_whatsapp_qr_code(instance)

@app.post("/api/alerts/config")
async def save_alerts_config_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Salva configurações de alertas (Telegram, Webhook, WhatsApp, limites)."""
    body = await request.json()
    ok = alerts_manager.save_alerts_config(body)
    security.audit_log(user["username"], "ALERTS_CONFIG_UPDATE", "Configurações de alerta atualizadas", ip_address=auth.get_client_ip(request))
    return {"success": ok}

@app.post("/api/alerts/test")
async def test_alert_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Envia uma notificação de teste para verificar os canais configurados."""
    override = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            override = body
    except Exception:
        pass
    res = await run_in_threadpool(alerts_manager.dispatch_notification, "Teste de Alerta", "Disparo de teste realizado com sucesso a partir do SysView Server Manager.", "info", override_cfg=override)
    return {"success": True, "results": res}

@app.get("/api/alerts/incidents")
def get_incidents_endpoint(limit: int = 50, user: dict = Depends(auth.get_current_user)):
    """Retorna histórico de incidentes registrados."""
    return alerts_manager.get_incidents(limit)

@app.post("/api/alerts/incidents/clear")
def clear_incidents_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Limpa o histórico de incidentes."""
    ok = alerts_manager.clear_incidents()
    security.audit_log(user["username"], "INCIDENTS_CLEAR", "Histórico de incidentes limpo", ip_address=auth.get_client_ip(request))
    return {"success": ok}

# ----------------- MANUTENÇÃO & BACKUPS -----------------

@app.post("/api/maintenance/cleanup")
def system_cleanup_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Executa limpeza segura do disco (Docker prune, logs vacuum, dnf cache)."""
    res = maintenance_manager.run_system_cleanup()
    security.audit_log(user["username"], "SYSTEM_CLEANUP", f"Limpeza executada: {res.get('summary')}", ip_address=auth.get_client_ip(request))
    try:
        alerts_manager.notify_cleanup_result(res.get("summary", ""))
    except Exception:
        pass
    return res

@app.post("/api/maintenance/backup")
def create_backup_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Gera um backup compactado (.tar.gz) dos bancos, configs e SysView."""
    res = maintenance_manager.create_backup()
    security.audit_log(user["username"], "SYSTEM_BACKUP", f"Backup gerado: {res.get('filename')}", ip_address=auth.get_client_ip(request))
    try:
        alerts_manager.notify_backup_result(
            res.get("success", False),
            filename=res.get("filename", ""),
            size_mb=res.get("size_mb", 0.0),
            error=res.get("error", "")
        )
    except Exception:
        pass
    return res

@app.get("/api/maintenance/backups")
def list_backups_endpoint(user: dict = Depends(auth.get_current_user)):
    """Lista todos os backups disponíveis."""
    return maintenance_manager.list_backups()

@app.get("/api/maintenance/backups/download/{filename}")
def download_backup_endpoint(filename: str, user: dict = Depends(auth.get_current_user)):
    """Permite download seguro do arquivo de backup compactado."""
    path = maintenance_manager.get_backup_path(filename)
    if not path or not path.exists():
        raise HTTPException(status_code=404, detail="Arquivo de backup não encontrado.")
    return FileResponse(str(path), media_type="application/gzip", filename=filename)

@app.delete("/api/maintenance/backups/{filename}")
def delete_backup_endpoint(filename: str, request: Request, user: dict = Depends(auth.get_current_user)):
    """Exclui um arquivo de backup."""
    ok = maintenance_manager.delete_backup(filename)
    if not ok:
        raise HTTPException(status_code=400, detail="Não foi possível excluir o backup especificado.")
    security.audit_log(user["username"], "BACKUP_DELETE", f"Backup excluído: {filename}", ip_address=auth.get_client_ip(request))
    return {"success": True}

# ----------------- BACKUP GOOGLE DRIVE EM NUVEM -----------------

@app.get("/api/maintenance/gdrive/config")
def get_gdrive_config_endpoint(user: dict = Depends(auth.get_current_user)):
    """Retorna o status da conexão com Google Drive e as configurações de backup."""
    return gdrive_backup_manager.get_gdrive_status()

@app.post("/api/maintenance/gdrive/config")
def save_gdrive_config_endpoint(payload: GDriveConfigPayload, request: Request, user: dict = Depends(auth.get_current_user)):
    """Atualiza as credenciais OAuth e pastas para backup no Google Drive."""
    updates = {}
    if payload.client_id is not None:
        updates["client_id"] = payload.client_id.strip()
    if payload.client_secret is not None:
        updates["client_secret"] = payload.client_secret.strip()
    if payload.redirect_uri is not None:
        updates["redirect_uri"] = payload.redirect_uri.strip()
    if payload.folders_to_backup is not None:
        updates["folders_to_backup"] = payload.folders_to_backup
    if payload.backup_interval_hours is not None:
        updates["backup_interval_hours"] = int(payload.backup_interval_hours)
    if payload.enabled is not None:
        updates["enabled"] = bool(payload.enabled)
    if payload.access_token is not None:
        updates["access_token"] = payload.access_token.strip()
    if payload.user_email is not None:
        updates["user_email"] = payload.user_email.strip()

    cfg = gdrive_backup_manager.update_gdrive_config(updates)
    security.audit_log(user["username"], "GDRIVE_CONFIG_UPDATE", "Configuração de backup do Google Drive atualizada", ip_address=auth.get_client_ip(request))
    return {"success": True, "config": cfg}

@app.get("/api/maintenance/gdrive/auth-url")
def get_gdrive_auth_url_endpoint(redirect_uri: Optional[str] = None, user: dict = Depends(auth.get_current_user)):
    """Gera a URL de consentimento OAuth do Google para autorizar o SysView no Google Drive."""
    auth_url = gdrive_backup_manager.get_google_auth_url(redirect_uri)
    if not auth_url:
        raise HTTPException(
            status_code=400,
            detail="Configure primeiro o Client ID do Google Cloud no SysView para poder autenticar."
        )
    return {"auth_url": auth_url}

@app.post("/api/maintenance/gdrive/exchange-code")
def exchange_gdrive_code_endpoint(payload: GDriveExchangeCodePayload, request: Request, user: dict = Depends(auth.get_current_user)):
    """Troca o código de autorização gerado pelo Google pelos tokens de acesso e refresh."""
    res = gdrive_backup_manager.exchange_code_for_tokens(payload.code.strip(), payload.redirect_uri)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Falha ao autenticar com o Google"))
    
    security.audit_log(user["username"], "GDRIVE_AUTH_SUCCESS", f"Google Drive autenticado: {res.get('user_email')}", ip_address=auth.get_client_ip(request))
    return res

@app.post("/api/maintenance/gdrive/disconnect")
def disconnect_gdrive_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Desconecta a conta do Google Drive e limpa os tokens armazenados."""
    gdrive_backup_manager.disconnect_google()
    security.audit_log(user["username"], "GDRIVE_DISCONNECT", "Conta do Google Drive desconectada", ip_address=auth.get_client_ip(request))
    return {"success": True, "message": "Google Drive desconectado com sucesso."}

@app.get("/api/maintenance/gdrive/folders")
def get_gdrive_candidate_folders(user: dict = Depends(auth.get_current_user)):
    """Lista pastas e caminhos candidatos no servidor para seleção de backup."""
    return gdrive_backup_manager.get_candidate_folders()

@app.post("/api/maintenance/gdrive/backup-now")
def trigger_gdrive_backup_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Executa imediatamente a rotina de compactação e upload para o Google Drive."""
    res = gdrive_backup_manager.execute_backup_now(upload_to_gdrive=True)
    security.audit_log(
        user["username"],
        "GDRIVE_BACKUP_EXEC",
        f"Backup Google Drive: {'Sucesso' if res.get('success') else 'Falha'} - {res.get('filename')}",
        ip_address=auth.get_client_ip(request),
        status="INFO" if res.get("success") else "ERROR"
    )
    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("error", "Erro ao executar backup no Google Drive"))
    return res

@app.on_event("startup")
async def startup_event():
    """Inicia os monitores de alertas e o agendador de backup em segundo plano."""
    alerts_manager.start_alert_monitor()
    gdrive_backup_manager.start_gdrive_scheduler()

# ----------------- AÇÕES RÁPIDAS DE SISTEMA -----------------

@app.post("/api/system/drop-caches")
def drop_caches_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Libera a memória cache / buffers do Linux usando helper seguro via sudoers sem senha."""
    import subprocess
    try:
        cmd = ["sudo", "-n", "/usr/local/bin/sysview-drop-caches"]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        if res.returncode != 0:
            raise Exception(res.stderr.strip() or "Erro ao executar sysview-drop-caches")
        security.audit_log(user["username"], "SYSTEM_DROP_CACHES", "Memória cache liberada via sysview-drop-caches", ip_address=auth.get_client_ip(request))
        return {"success": True, "message": "Cache de memória RAM limpo com sucesso!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/system/reboot")
def reboot_system_endpoint(request: Request, user: dict = Depends(auth.get_current_user)):
    """Agenda reinicialização segura do servidor via sudoers sem senha."""
    import subprocess
    try:
        security.audit_log(user["username"], "SYSTEM_REBOOT", "Solicitação de reinicialização do servidor", ip_address=auth.get_client_ip(request), status="CRITICAL")
        cmd = ["sudo", "-n", "shutdown", "-r", "+1", "SysView Web: servidor reiniciando em 1 minuto"]
        subprocess.Popen(cmd)
        return {"success": True, "message": "Servidor programado para reiniciar em 1 minuto."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ----------------- ARQUIVOS ESTÁTICOS E SPA -----------------

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_index_cache = {"mtime": None, "html": None}

def _index_html() -> Optional[str]:
    """index.html em memória; relê só quando o arquivo muda."""
    index_file = STATIC_DIR / "index.html"
    try:
        mtime = index_file.stat().st_mtime
    except OSError:
        return None
    if _index_cache["mtime"] != mtime:
        _index_cache["html"] = index_file.read_text(encoding="utf-8")
        _index_cache["mtime"] = mtime
    return _index_cache["html"]

@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
def serve_index():
    html = _index_html()
    if html is not None:
        return HTMLResponse(content=html, headers={"Cache-Control": "no-cache"})
    return HTMLResponse("<h1>SysView Linux Server Manager carregando...</h1>")

@app.get("/manifest.json")
def get_manifest():
    manifest_path = STATIC_DIR / "manifest.json"
    if manifest_path.exists():
        return FileResponse(str(manifest_path), media_type="application/manifest+json")
    raise HTTPException(status_code=404, detail="Manifest não encontrado.")

@app.get("/sw.js")
def get_service_worker():
    sw_path = STATIC_DIR / "sw.js"
    if sw_path.exists():
        return FileResponse(str(sw_path), media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})
    raise HTTPException(status_code=404, detail="Service Worker não encontrado.")

@app.get("/{full_path:path}")
def catch_all(full_path: str):
    html = _index_html()
    if html is not None and not full_path.startswith("api/") and not full_path.startswith("ws/"):
        return HTMLResponse(content=html, headers={"Cache-Control": "no-cache"})
    raise HTTPException(status_code=404, detail="Recurso não encontrado.")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, reload=False)
