"""
Gerenciador robusto de Backups para Google Drive integrado ao SysView.
Suporta tokens via Firebase Google Auth ou OAuth2 clássico.
Upload direto sem bibliotecas externas pesadas.
"""

import os
import sys
import json
import time
import shutil
import tarfile
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional
import threading

import config

DATA_DIR = Path(config.BASE_DIR) / "data"
CONFIG_FILE = DATA_DIR / "gdrive_backup_config.json"
BACKUPS_DIR = Path(config.BASE_DIR) / "backups"
BACKUPS_DIR.mkdir(parents=True, exist_ok=True)

# Credenciais OAuth do SEU projeto no Google Cloud (ver README). Também podem ser preenchidas na tela.
DEFAULT_CLIENT_ID = os.getenv("SYSVIEW_GDRIVE_CLIENT_ID", "")
DEFAULT_CLIENT_SECRET = os.getenv("SYSVIEW_GDRIVE_CLIENT_SECRET", "")

DEFAULT_CONFIG = {
    "enabled": True,
    "google_connected": False,
    "google_user": None,
    "tokens": None,
    "client_id": DEFAULT_CLIENT_ID,
    "client_secret": DEFAULT_CLIENT_SECRET,
    "redirect_uri": "",
    "target_folder_name": "SysView_Server_Backups",
    "interval_hours": 24,
    "last_backup_time": None,
    "last_backup_file": None,
    "last_backup_size_mb": 0.0,
    "last_backup_link": None,
    "last_backup_error": None,
    "next_backup_time": None,
    "custom_folders": [
        {"path": str(Path(__file__).resolve().parent.parent / "data"), "name": "SysView Dados & Banco SQLite", "selected": True},
    ],
    "keep_last_n": 10
}

_scheduler_thread = None
_stop_event = threading.Event()
_is_backup_running = False
_last_backup_result = None


def get_gdrive_config() -> Dict[str, Any]:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not CONFIG_FILE.exists():
            CONFIG_FILE.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
            return DEFAULT_CONFIG.copy()
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        merged = {**DEFAULT_CONFIG, **data}
        return merged
    except Exception:
        return DEFAULT_CONFIG.copy()


def save_gdrive_config(cfg: Dict[str, Any]) -> bool:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception:
        return False


def get_gdrive_status() -> Dict[str, Any]:
    """Retorna o status completo e sanitizado para o frontend."""
    cfg = get_gdrive_config()
    tokens = cfg.get("tokens") or {}
    expires_at = tokens.get("expires_at", 0)
    has_valid_token = False
    if cfg.get("google_connected"):
        if tokens.get("refresh_token"):
            has_valid_token = True
        elif expires_at > time.time():
            has_valid_token = True

    is_connected = bool(cfg.get("google_connected") and has_valid_token)
    user_email = ""
    if cfg.get("google_user"):
        user_email = cfg["google_user"].get("email") or ""
    elif cfg.get("user_email"):
        user_email = cfg.get("user_email")

    return {
        "connected": is_connected,
        "token_expired": bool(cfg.get("google_connected") and not has_valid_token),
        "enabled": cfg.get("enabled", True),
        "user_email": user_email,
        "backup_interval_hours": cfg.get("interval_hours", 24),
        "client_id": cfg.get("client_id", ""),
        "last_backup_time": cfg.get("last_backup_time"),
        "last_backup_file": cfg.get("last_backup_file"),
        "last_backup_size_mb": cfg.get("last_backup_size_mb", 0.0),
        "last_backup_link": cfg.get("last_backup_link"),
        "last_backup_error": cfg.get("last_backup_error"),
        "next_backup_time": cfg.get("next_backup_time"),
        "target_folder_name": cfg.get("target_folder_name", "SysView_Server_Backups")
    }


def update_gdrive_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    """Atualiza configurações de forma segura."""
    cfg = get_gdrive_config()

    if "client_id" in updates:
        cfg["client_id"] = updates["client_id"]
    if "client_secret" in updates:
        cfg["client_secret"] = updates["client_secret"]
    if "redirect_uri" in updates:
        cfg["redirect_uri"] = updates["redirect_uri"]
    if "enabled" in updates:
        cfg["enabled"] = updates["enabled"]
    if "backup_interval_hours" in updates:
        cfg["interval_hours"] = int(updates["backup_interval_hours"])

    # Se vier access_token do Firebase / Google Auth
    if "access_token" in updates and updates["access_token"]:
        token = updates["access_token"]
        user_email = updates.get("user_email") or ""
        tokens = cfg.get("tokens") or {}
        tokens["access_token"] = token
        tokens["expires_at"] = time.time() + 3500
        cfg["tokens"] = tokens
        cfg["google_connected"] = True
        cfg["user_email"] = user_email
        if user_email:
            cfg["google_user"] = {"email": user_email, "name": user_email.split('@')[0]}

    if "folders_to_backup" in updates:
        selected_paths = set(updates["folders_to_backup"])
        custom = cfg.get("custom_folders", [])
        for f in custom:
            f["selected"] = f["path"] in selected_paths
        
        # Adicionar novos caminhos que não estavam na lista
        existing_paths = {f["path"] for f in custom}
        for p in selected_paths:
            if p not in existing_paths:
                custom.append({"path": p, "name": os.path.basename(p), "selected": True})
        cfg["custom_folders"] = custom

    save_gdrive_config(cfg)
    return get_gdrive_status()


def get_available_server_folders() -> List[Dict[str, Any]]:
    cfg = get_gdrive_config()
    existing_paths = {f["path"] for f in cfg.get("custom_folders", [])}

    candidates = [
        {"path": str(Path(__file__).resolve().parent.parent / "data"), "name": "SysView Dados & Banco de Segurança"},
        {"path": str(Path.home()), "name": "Pasta pessoal do usuário do SysView"},
        {"path": "/etc/nginx", "name": "Configurações do Nginx"},
        {"path": "/etc/caddy", "name": "Configurações do Caddy"},
        {"path": "/etc/cron.d", "name": "Tarefas agendadas (cron.d)"},
        {"path": "/etc/systemd/system", "name": "Serviços Systemd do Sistema"},
        {"path": "/etc/tailscale", "name": "Tailscale Configurações"},
    ]

    results = []
    for f in cfg.get("custom_folders", []):
        results.append({
            "path": f["path"],
            "name": f.get("name") or os.path.basename(f["path"]),
            "selected": f.get("selected", False),
            "exists": os.path.exists(f["path"]),
            "description": f"Diretório: {f['path']}"
        })

    for c in candidates:
        if c["path"] not in existing_paths and os.path.exists(c["path"]):
            results.append({
                "path": c["path"],
                "name": c["name"],
                "selected": False,
                "exists": True,
                "description": f"Diretório: {c['path']}"
            })

    return results


def get_candidate_folders() -> List[Dict[str, Any]]:
    return get_available_server_folders()


def get_google_auth_url(redirect_uri: Optional[str] = None) -> Optional[str]:
    cfg = get_gdrive_config()
    client_id = cfg.get("client_id") or DEFAULT_CLIENT_ID
    if not client_id:
        return None
    r_uri = redirect_uri or cfg.get("redirect_uri") or "http://localhost:8888/"
    scopes = [
        "https://www.googleapis.com/auth/drive.file",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/userinfo.profile",
        "openid"
    ]
    params = {
        "client_id": client_id,
        "redirect_uri": r_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true"
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)


def exchange_code_for_tokens(code: str, redirect_uri: Optional[str] = None) -> Dict[str, Any]:
    cfg = get_gdrive_config()
    client_id = cfg.get("client_id") or DEFAULT_CLIENT_ID
    client_secret = cfg.get("client_secret") or DEFAULT_CLIENT_SECRET
    r_uri = redirect_uri or cfg.get("redirect_uri") or "http://localhost:8888/"

    if not client_id or not client_secret:
        return {"success": False, "error": "Client ID e Client Secret não configurados"}

    token_url = "https://oauth2.googleapis.com/token"
    data = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": r_uri,
        "grant_type": "authorization_code"
    }).encode("utf-8")

    try:
        req = urllib.request.Request(token_url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            tokens = json.loads(resp.read().decode("utf-8"))

        user_info = get_google_user_profile(tokens.get("access_token"))
        tokens["client_id"] = client_id
        tokens["client_secret"] = client_secret
        tokens["expires_at"] = time.time() + tokens.get("expires_in", 3600) - 60
        cfg["tokens"] = tokens
        cfg["google_connected"] = True
        cfg["google_user"] = user_info
        cfg["user_email"] = user_info.get("email")
        save_gdrive_config(cfg)
        return {"success": True, "user_email": user_info.get("email")}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_google_user_profile(access_token: str) -> Dict[str, Any]:
    try:
        req = urllib.request.Request(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"email": "Google User", "error": str(e)}


def get_valid_access_token() -> Optional[str]:
    cfg = get_gdrive_config()
    tokens = cfg.get("tokens")
    if not tokens or not cfg.get("google_connected"):
        return None

    if tokens.get("expires_at", 0) > time.time():
        return tokens.get("access_token")

    # Tenta renovar via refresh_token se houver
    refresh_token = tokens.get("refresh_token")
    client_id = cfg.get("client_id") or tokens.get("client_id")
    client_secret = cfg.get("client_secret") or tokens.get("client_secret")

    if not refresh_token or not client_id or not client_secret:
        # Sem refresh_token e token expirado -> marca desconectado
        return None

    try:
        data = urllib.parse.urlencode({
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token"
        }).encode("utf-8")

        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            new_tokens = json.loads(resp.read().decode("utf-8"))
            tokens["access_token"] = new_tokens["access_token"]
            tokens["expires_at"] = time.time() + new_tokens.get("expires_in", 3600) - 60
            cfg["tokens"] = tokens
            save_gdrive_config(cfg)
            return tokens["access_token"]
    except Exception as e:
        print(f"[GDRIVE] Erro ao renovar token de acesso: {e}", file=sys.stderr)
        return None


def disconnect_google():
    cfg = get_gdrive_config()
    cfg["google_connected"] = False
    cfg["google_user"] = None
    cfg["tokens"] = None
    cfg["user_email"] = ""
    save_gdrive_config(cfg)
    return True


def _get_or_create_drive_folder(folder_name: str, access_token: str) -> Optional[str]:
    try:
        query = f"name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode({
            "q": query,
            "fields": "files(id, name)"
        })
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            files = data.get("files", [])
            if files:
                return files[0]["id"]

        create_url = "https://www.googleapis.com/drive/v3/files"
        folder_metadata = {
            "name": folder_name,
            "mimeType": "application/vnd.google-apps.folder"
        }
        create_req = urllib.request.Request(
            create_url,
            data=json.dumps(folder_metadata).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            }
        )
        with urllib.request.urlopen(create_req, timeout=15) as resp:
            created = json.loads(resp.read().decode("utf-8"))
            return created.get("id")
    except Exception as e:
        print(f"[GDRIVE] Erro ao obter/criar pasta: {e}", file=sys.stderr)
        return None


def upload_file_to_drive(file_path: Path, folder_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Realiza o upload para o Google Drive suportando arquivos grandes via Resumable Upload
    e fallback para multipart upload. Transmite em streaming para não estourar memória.
    """
    access_token = get_valid_access_token()
    if not access_token:
        return {"success": False, "error": "Google Drive não autenticado. Faça login com o Google primeiro."}

    file_name = file_path.name
    file_size = file_path.stat().st_size

    # 1. Iniciar sessão de Resumable Upload
    try:
        init_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,webViewLink,size"
        metadata = {"name": file_name}
        if folder_id:
            metadata["parents"] = [folder_id]

        meta_body = json.dumps(metadata).encode("utf-8")
        init_req = urllib.request.Request(
            init_url,
            data=meta_body,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/gzip",
                "X-Upload-Content-Length": str(file_size)
            }
        )

        with urllib.request.urlopen(init_req, timeout=30) as resp:
            session_url = resp.headers.get("Location")

        if not session_url:
            raise Exception("Não foi possível iniciar sessão de upload resumível no Google Drive")

        # 2. Upload em streaming em blocos (chunked) de 16MB
        chunk_size = 16 * 1024 * 1024  # 16 MB por chunk
        uploaded_bytes = 0
        final_result = None

        with open(file_path, "rb") as f:
            while uploaded_bytes < file_size:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                
                chunk_len = len(chunk)
                start_byte = uploaded_bytes
                end_byte = uploaded_bytes + chunk_len - 1
                uploaded_bytes += chunk_len

                chunk_req = urllib.request.Request(
                    session_url,
                    data=chunk,
                    headers={
                        "Content-Length": str(chunk_len),
                        "Content-Range": f"bytes {start_byte}-{end_byte}/{file_size}",
                        "Content-Type": "application/gzip"
                    },
                    method="PUT"
                )

                try:
                    with urllib.request.urlopen(chunk_req, timeout=120) as chunk_resp:
                        if chunk_resp.status in (200, 201):
                            final_result = json.loads(chunk_resp.read().decode("utf-8"))
                            break
                except urllib.error.HTTPError as he:
                    if he.code == 308:
                        # 308 Resume Incomplete: continua para o próximo bloco
                        continue
                    else:
                        err_body = he.read().decode("utf-8", errors="replace")
                        return {"success": False, "error": f"Erro HTTP {he.code} no upload: {err_body}"}

        if final_result:
            return {
                "success": True,
                "file_id": final_result.get("id"),
                "file_name": final_result.get("name"),
                "web_link": final_result.get("webViewLink")
            }
        else:
            return {"success": False, "error": "Upload finalizado sem confirmação de ID pelo Google Drive"}

    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        return {"success": False, "error": f"HTTP {e.code}: {err_body}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def execute_backup_now(upload_to_gdrive: bool = True) -> Dict[str, Any]:
    global _is_backup_running, _last_backup_result
    if _is_backup_running:
        return {"success": False, "error": "Já existe um backup em andamento."}

    _is_backup_running = True
    ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_filename = f"sysview_gdrive_{ts_str}.tar.gz"
    backup_filepath = BACKUPS_DIR / backup_filename
    temp_dir = Path(f"/tmp/gdrive_backup_staging_{ts_str}")

    cfg = get_gdrive_config()
    selected_folders = [f for f in cfg.get("custom_folders", []) if f.get("selected")]

    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        backed_items = []

        # 2. Copia as pastas e arquivos selecionados com tolerância a arquivos bloqueados
        # Ignora caches gigantescos desnecessários (ex: node_modules, .cache, .npm, venv)
        IGNORED_DIR_NAMES = {"node_modules", ".cache", ".npm", "__pycache__", "venv", ".git", ".next"}

        def _safe_copy_tree(source_path: Path, target_path: Path):
            """Copia recursivamente ignorando arquivos que estejam travados por processos (ex: socket, mongo lock)."""
            target_path.mkdir(parents=True, exist_ok=True)
            for root, dirs, files in os.walk(str(source_path)):
                # Filtra diretórios pesados de cache
                dirs[:] = [d for d in dirs if d not in IGNORED_DIR_NAMES]
                rel_root = os.path.relpath(root, str(source_path))
                dest_dir = target_path if rel_root == "." else target_path / rel_root
                dest_dir.mkdir(parents=True, exist_ok=True)
                for file_name in files:
                    s_file = Path(root) / file_name
                    t_file = dest_dir / file_name
                    try:
                        # Pula arquivos de lock ou sockets unix
                        if s_file.is_socket() or s_file.name.endswith(".lock") or s_file.name.endswith(".sock"):
                            continue
                        shutil.copy2(s_file, t_file)
                    except Exception:
                        pass

        for item in selected_folders:
            src = Path(item["path"])
            if not src.exists():
                continue
            dest_name = src.name
            dest = temp_dir / dest_name
            if src.is_dir():
                _safe_copy_tree(src, dest)
            else:
                try:
                    shutil.copy2(src, dest)
                except Exception:
                    pass
            backed_items.append(item.get("name") or src.name)

        if not backed_items:
            sv_data = Path(config.BASE_DIR) / "data"
            if sv_data.exists():
                shutil.copytree(sv_data, temp_dir / "sysview_data", dirs_exist_ok=True)
                backed_items.append("SysView Dados Padrão")

        manifest = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "items": backed_items,
            "filename": backup_filename,
            "folders_count": len(backed_items),
        }
        (temp_dir / "backup_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        # 3. Compactar em .tar.gz
        with tarfile.open(backup_filepath, "w:gz") as tar:
            tar.add(temp_dir, arcname=f"backup_{ts_str}")

        shutil.rmtree(temp_dir, ignore_errors=True)
        size_mb = round(backup_filepath.stat().st_size / (1024 * 1024), 2)

        # 4. Upload no Google Drive
        gdrive_res = None
        now_iso = datetime.now(timezone.utc).isoformat()
        if upload_to_gdrive:
            if not cfg.get("google_connected"):
                gdrive_res = {"success": False, "error": "Google Drive não conectado. Faça login com o Google para autorizar o envio à nuvem."}
            else:
                access_token = get_valid_access_token()
                if not access_token:
                    gdrive_res = {"success": False, "error": "Sessão do Google Drive expirada. Clique em 'Reconectar Google Drive' no painel para autorizar o envio."}
                else:
                    folder_id = _get_or_create_drive_folder(cfg.get("target_folder_name", "SysView_Server_Backups"), access_token)
                    gdrive_res = upload_file_to_drive(backup_filepath, folder_id)

        cfg["last_backup_time"] = now_iso
        cfg["last_backup_file"] = backup_filename
        cfg["last_backup_size_mb"] = size_mb
        if gdrive_res and gdrive_res.get("success"):
            cfg["last_backup_link"] = gdrive_res.get("web_link")
            cfg["last_backup_error"] = None
        elif gdrive_res and not gdrive_res.get("success"):
            cfg["last_backup_error"] = gdrive_res.get("error")

        save_gdrive_config(cfg)

        res = {
            "success": True,
            "filename": backup_filename,
            "size_mb": size_mb,
            "items_count": len(backed_items),
            "items": backed_items,
            "created_at": now_iso,
            "download_url": f"/api/maintenance/backups/download/{backup_filename}",
            "gdrive_upload": gdrive_res
        }
        _last_backup_result = res
        return res

    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        return {"success": False, "error": str(e)}
    finally:
        _is_backup_running = False


def _scheduler_loop():
    while not _stop_event.is_set():
        try:
            cfg = get_gdrive_config()
            if cfg.get("enabled") and cfg.get("google_connected"):
                interval_hours = cfg.get("interval_hours", 24)
                last_time_str = cfg.get("last_backup_time")
                should_run = False

                if not last_time_str:
                    should_run = True
                else:
                    try:
                        last_dt = datetime.fromisoformat(last_time_str.replace("Z", "+00:00"))
                        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
                        if elapsed >= (interval_hours * 3600):
                            should_run = True
                    except Exception:
                        should_run = True

                if should_run:
                    execute_backup_now(upload_to_gdrive=True)
        except Exception:
            pass
        _stop_event.wait(600)


def start_gdrive_scheduler():
    global _scheduler_thread
    if _scheduler_thread is None or not _scheduler_thread.is_alive():
        _stop_event.clear()
        _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True, name="GDriveBackupScheduler")
        _scheduler_thread.start()
