import os
import re
import time
import json
import threading
import urllib.request
import urllib.error
import urllib.parse
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

import psutil

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_FILE = DATA_DIR / "alerts_config.json"
INCIDENTS_FILE = DATA_DIR / "incidents.json"

_cooldowns: Dict[str, float] = {}
_service_last_status: Dict[str, str] = {}
_monitor_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()

DEFAULT_PHONE = ""
SERVER_NAME = socket.gethostname()


def _get_default_config() -> Dict[str, Any]:
    return {
        "enabled": True,
        # WhatsApp via Evolution API (opcional): URL, chave e instância da SUA Evolution API
        "evolution_url": "",
        "evolution_apikey": "",
        "evolution_instance": "",
        "whatsapp_phone": DEFAULT_PHONE,
        "channels": {
            "whatsapp": False,
            "telegram": False,
            "webhook": False,
        },
        "telegram_token": "",
        "telegram_chat_id": "",
        "webhook_url": "",
        # 1. Hardware e Recursos
        "notify_cpu": True,
        "notify_ram": True,
        "notify_disk": True,
        "notify_load": True,
        "thresholds": {
            "cpu_percent": 85,
            "ram_percent": 90,
            "disk_percent": 85,
            "load_1m": 4.0,
        },
        # 2. Serviços e Aplicações
        "notify_services": True,
        "notify_service_recovery": True,  # Notificar retorno / restauração de serviços e APIs
        # Monitoramento por serviço: {"id-do-serviço": false} desliga o alerta daquele serviço
        "services": {},
        # 3. Segurança e Auditoria
        "notify_security_login": True,   # Notificar login de admin com 2FA
        "notify_security_brute": True,   # Notificar tentativas de invasão/bloqueio
        # 4. Manutenção e Operações
        "notify_backup_created": True,   # Notificar quando backup for criado
        "notify_cleanup_done": False,    # Notificar quando limpeza for executada
        # Cooldown / Frequência
        "cooldown_minutes": 15,
    }


def get_alerts_config() -> Dict[str, Any]:
    default_cfg = _get_default_config()
    if not CONFIG_FILE.exists():
        return default_cfg
    try:
        saved_cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        merged = {**default_cfg, **saved_cfg}
        for k in ("thresholds", "channels", "services"):
            if k in default_cfg:
                merged[k] = {**default_cfg[k], **(saved_cfg.get(k) or {})}
        return merged
    except Exception:
        return default_cfg


def save_alerts_config(cfg: Dict[str, Any]) -> bool:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception:
        return False


def is_alert_enabled(option_name: str) -> bool:
    cfg = get_alerts_config()
    if not cfg.get("enabled", False):
        return False
    return bool(cfg.get(option_name, False))


def get_incidents(limit: int = 50) -> List[Dict[str, Any]]:
    if not INCIDENTS_FILE.exists():
        return []
    try:
        data = json.loads(INCIDENTS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data[:limit]
        return []
    except Exception:
        return []


def log_incident(severity: str, component: str, message: str) -> None:
    """Registra uma ocorrência no histórico de incidentes."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        incidents = get_incidents(100)
        incident = {
            "id": int(time.time() * 1000),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": severity,  # "warning", "critical", "info"
            "component": component,
            "message": message,
        }
        incidents.insert(0, incident)
        INCIDENTS_FILE.write_text(json.dumps(incidents[:100], indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def clear_incidents() -> bool:
    try:
        if INCIDENTS_FILE.exists():
            INCIDENTS_FILE.write_text("[]", encoding="utf-8")
        return True
    except Exception:
        return False


def _evo_cfg() -> Dict[str, str]:
    cfg = get_alerts_config()
    return {
        "url": (cfg.get("evolution_url") or "").strip().rstrip("/"),
        "apikey": (cfg.get("evolution_apikey") or "").strip(),
        "instance": (cfg.get("evolution_instance") or "").strip(),
    }


def _evo_request(path: str, payload: Optional[dict] = None, timeout: int = 5, evo: Optional[Dict[str, str]] = None):
    evo = evo or _evo_cfg()
    if not evo["url"]:
        raise RuntimeError("Evolution API não configurada (preencha a URL nas configurações de alerta).")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{evo['url']}{path}",
        data=data,
        headers={"Content-Type": "application/json", "apikey": evo["apikey"]},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8") or "null")


def get_whatsapp_status() -> Dict[str, Any]:
    """Estado da Evolution API e da instância (para a UI)."""
    evo = _evo_cfg()
    if not evo["url"]:
        return {"available": False, "status": "not_configured", "needs_qr": False}
    try:
        _, data = _evo_request("/instance/fetchInstances", timeout=3, evo=evo)
        if data and isinstance(data, list):
            items = [d.get("instance", d) for d in data]
            for i in items:
                if i.get("status") in ("open", "connected") and (not evo["instance"] or i.get("instanceName") == evo["instance"]):
                    return {"available": True, "instance": i.get("instanceName"), "status": "connected",
                            "owner": i.get("owner", ""), "profile_name": i.get("profileName", ""), "needs_qr": False}
            first = next((i for i in items if i.get("instanceName") == evo["instance"]), items[0])
            return {"available": True, "instance": first.get("instanceName"), "status": first.get("status", "close"),
                    "owner": first.get("owner", ""), "profile_name": first.get("profileName", ""), "needs_qr": True}
    except Exception as e:
        return {"available": False, "status": "offline", "error": str(e), "needs_qr": False}
    return {"available": False, "status": "offline", "needs_qr": False}


def get_whatsapp_qr_code(instance_name: Optional[str] = None) -> Dict[str, Any]:
    """QR Code (base64) para conectar a instância do WhatsApp."""
    instance_name = instance_name or _get_active_evolution_instance()
    if not instance_name:
        return {"success": False, "error": "Nenhuma instância da Evolution API encontrada."}
    try:
        _, data = _evo_request(f"/instance/connect/{urllib.parse.quote(instance_name)}", timeout=8)
        data = data or {}
        return {"success": True, "instance": instance_name, "base64": data.get("base64"),
                "code": data.get("code"), "pairingCode": data.get("pairingCode")}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _get_active_evolution_instance() -> str:
    """Instância configurada, ou a primeira conectada / existente na Evolution API."""
    evo = _evo_cfg()
    if evo["instance"]:
        return evo["instance"]
    try:
        _, data = _evo_request("/instance/fetchInstances", timeout=3, evo=evo)
        items = [d.get("instance", d) for d in (data or [])]
        for i in items:
            if i.get("status") in ("open", "connected") and i.get("instanceName"):
                return i["instanceName"]
        if items:
            return items[0].get("instanceName", "")
    except Exception:
        pass
    return ""


def dispatch_notification(
    title: str,
    text: str,
    severity: str = "warning",
    override_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Envia notificação via WhatsApp (prioritário), Telegram ou Webhook conforme configuração."""
    cfg = get_alerts_config()
    if override_cfg and isinstance(override_cfg, dict):
        cfg = {**cfg, **override_cfg}

    results = {"whatsapp": None, "telegram": None, "webhook": None}

    icon = "⚠️" if severity == "warning" else ("🚨" if severity == "critical" else "ℹ️")
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    channels = cfg.get("channels", {})

    # 1. WhatsApp via Evolution API (opcional)
    wa_phone = (cfg.get("whatsapp_phone") or "").strip()
    evo = {
        "url": (cfg.get("evolution_url") or "").strip().rstrip("/"),
        "apikey": (cfg.get("evolution_apikey") or "").strip(),
        "instance": (cfg.get("evolution_instance") or "").strip(),
    }
    if channels.get("whatsapp", False) and wa_phone and evo["url"]:
        clean_phone = re.sub(r"\D", "", wa_phone)
        wa_text = f"{icon} *SysView Alerta*\n*{title}*\n\n{text}\n\n_{SERVER_NAME} • {now_str}_"
        instance_name = evo["instance"] or _get_active_evolution_instance()
        path = f"/message/sendText/{urllib.parse.quote(instance_name)}"
        try:
            # Evolution v2: {"number","text"}; v1: {"number","textMessage":{"text"}}
            try:
                st, _ = _evo_request(path, {"number": clean_phone, "text": wa_text}, timeout=8, evo=evo)
            except urllib.error.HTTPError:
                st, _ = _evo_request(path, {"number": clean_phone, "textMessage": {"text": wa_text}}, timeout=8, evo=evo)
            results["whatsapp"] = 200 <= st < 300
        except urllib.error.HTTPError as e:
            results["whatsapp"] = f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            results["whatsapp"] = str(e)

    # 2. Telegram Bot (opcional)
    t_token = cfg.get("telegram_token", "").strip()
    t_chat = cfg.get("telegram_chat_id", "").strip()
    if channels.get("telegram", False) and t_token and t_chat:
        try:
            tg_url = f"https://api.telegram.org/bot{t_token}/sendMessage"
            tg_msg = f"{icon} <b>SysView Alerta</b>\n<b>{title}</b>\n\n{text}\n\n<i>{SERVER_NAME} • {now_str}</i>"
            payload = json.dumps({
                "chat_id": t_chat,
                "text": tg_msg,
                "parse_mode": "HTML",
            }).encode("utf-8")
            req = urllib.request.Request(tg_url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                results["telegram"] = resp.status == 200
        except Exception as e:
            results["telegram"] = str(e)

    # 3. Webhook (opcional)
    w_url = cfg.get("webhook_url", "").strip()
    if channels.get("webhook", False) and w_url:
        try:
            payload = json.dumps({
                "content": f"{icon} **SysView: {title}**\n{text}",
                "text": f"{icon} **SysView: {title}**\n{text}",
                "severity": severity,
            }).encode("utf-8")
            req = urllib.request.Request(w_url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                results["webhook"] = 200 <= resp.status < 400
        except Exception as e:
            results["webhook"] = str(e)

    return results


def notify_admin_login(username: str, ip: str) -> None:
    """Dispara alerta imediato de login administrativo no SysView."""
    if not is_alert_enabled("notify_security_login"):
        return
    msg = f"Usuário *{username}* realizou login administrativo com sucesso no SysView.\n*IP de Origem:* `{ip}`\n*Autenticação:* 2FA/TOTP Aprovado"
    log_incident("info", "Segurança", f"Login 2FA: {username} ({ip})")
    dispatch_notification("Novo Login no SysView", msg, "info")


def notify_security_brute(username: str, ip: str, detail: str = "") -> None:
    """Dispara alerta de tentativa de invasão ou bloqueio por força bruta."""
    if not is_alert_enabled("notify_security_brute"):
        return
    msg = f"Tentativa de login suspeita ou bloqueada para o usuário *{username}*.\n*IP:* `{ip}`\n*Motivo:* {detail}"
    log_incident("critical", "Segurança", f"Tentativa suspeita: {ip} ({username})")
    dispatch_notification("Tentativa de Invasão / Bloqueio", msg, "critical")


def notify_backup_result(success: bool, filename: str = "", size_mb: float = 0.0, error: str = "") -> None:
    """Dispara alerta do resultado de geração de backup."""
    if not is_alert_enabled("notify_backup_created"):
        return
    if success:
        msg = f"Backup do sistema gerado com sucesso!\n*Arquivo:* `{filename}`\n*Tamanho:* {size_mb} MB\n*Conteúdo:* dados do SysView e pastas selecionadas"
        log_incident("info", "Backup", f"Backup criado: {filename} ({size_mb}MB)")
        dispatch_notification("Backup do Sistema Concluído", msg, "info")
    else:
        msg = f"Falha ao gerar backup do servidor!\n*Erro:* {error}"
        log_incident("critical", "Backup", f"Falha no backup: {error}")
        dispatch_notification("Falha na Geração de Backup", msg, "critical")


def notify_cleanup_result(summary: str) -> None:
    """Dispara alerta com resumo de espaço liberado pela limpeza."""
    if not is_alert_enabled("notify_cleanup_done"):
        return
    msg = f"Limpeza segura do sistema executada com sucesso.\n\n*Resumo das ações:*\n{summary}"
    log_incident("info", "Manutenção", f"Limpeza concluída: {summary[:80]}")
    dispatch_notification("Limpeza de Sistema Concluída", msg, "info")


def check_and_alert_now() -> Dict[str, Any]:
    """Verifica periodicamente saúde do hardware e serviços, registrando incidentes e notificando no WhatsApp."""
    cfg = get_alerts_config()
    if not cfg.get("enabled", False):
        return {"status": "disabled", "dispatched": 0}

    now = time.time()
    cooldown_sec = int(cfg.get("cooldown_minutes", 15)) * 60
    thresholds = cfg.get("thresholds", {})
    cpu_limit = float(thresholds.get("cpu_percent", 85))
    ram_limit = float(thresholds.get("ram_percent", 90))
    disk_limit = float(thresholds.get("disk_percent", 85))
    load_limit = float(thresholds.get("load_1m", 4.0))

    dispatched = 0

    # 1. Hardware: CPU
    if cfg.get("notify_cpu", True):
        cpu_usage = psutil.cpu_percent(interval=None)
        if cpu_usage >= cpu_limit:
            k = "hw_cpu"
            if now - _cooldowns.get(k, 0) > cooldown_sec:
                _cooldowns[k] = now
                msg = f"Uso de CPU atingiu {cpu_usage:.1f}% (Limite configurado: {cpu_limit}%)."
                log_incident("warning", "CPU", msg)
                dispatch_notification("Alerta de CPU Elevada", msg, "warning")
                dispatched += 1

    # Hardware: RAM
    if cfg.get("notify_ram", True):
        ram_usage = psutil.virtual_memory().percent
        if ram_usage >= ram_limit:
            k = "hw_ram"
            if now - _cooldowns.get(k, 0) > cooldown_sec:
                _cooldowns[k] = now
                msg = f"Uso de Memória RAM atingiu {ram_usage:.1f}% (Limite configurado: {ram_limit}%)."
                log_incident("critical", "Memória RAM", msg)
                dispatch_notification("Alerta Crítico de Memória RAM", msg, "critical")
                dispatched += 1

    # Hardware: Disco
    if cfg.get("notify_disk", True):
        disk_usage = psutil.disk_usage("/").percent
        if disk_usage >= disk_limit:
            k = "hw_disk"
            if now - _cooldowns.get(k, 0) > cooldown_sec:
                _cooldowns[k] = now
                msg = f"Armazenamento atingiu {disk_usage:.1f}% do disco (Limite: {disk_limit}%)."
                log_incident("critical", "Armazenamento", msg)
                dispatch_notification("Alerta de Disco Quase Cheio", msg, "critical")
                dispatched += 1

    # Hardware: Carga Média (Load Average 1 min)
    if cfg.get("notify_load", True):
        try:
            load1, _, _ = os.getloadavg()
            if load1 >= load_limit:
                k = "hw_load"
                if now - _cooldowns.get(k, 0) > cooldown_sec:
                    _cooldowns[k] = now
                    msg = f"Carga média do servidor (1m) está em {load1:.2f} (Limite configurado: {load_limit})."
                    log_incident("warning", "Carga do Sistema", msg)
                    dispatch_notification("Alerta de Alta Carga do Servidor", msg, "warning")
                    dispatched += 1
        except Exception:
            pass

    # 2. Serviços Individuais da Aplicação & Recuperação
    if cfg.get("notify_services", True):
        svc_cfg = cfg.get("services", {})
        notify_recovery = cfg.get("notify_service_recovery", True)

        try:
            from app.integrations_manager import get_integrations_status
            status = get_integrations_status(light=True)
            for svc in status.get("services", []):
                svc_id = svc.get("id")
                svc_name = svc.get("name")
                svc_status = svc.get("status")

                # Se o monitoramento deste serviço estiver desativado pelo usuário, ignora
                if not svc_cfg.get(svc_id, True):
                    _service_last_status[svc_id] = svc_status
                    continue

                last_status = _service_last_status.get(svc_id)
                is_good = svc_status in ("healthy", "online", "running", "active")
                is_bad = svc_status in ("offline", "degraded", "failed", "dead", "inactive")

                # CASO 1: Serviço está OFFLINE ou DEGRADADO
                if is_bad:
                    k = f"svc_{svc_id}"
                    # Dispara se for primeira detecção de queda ou se expirou o cooldown
                    if (last_status is None or last_status not in ("offline", "degraded", "failed", "dead", "inactive")) or (now - _cooldowns.get(k, 0) > cooldown_sec):
                        _cooldowns[k] = now
                        msg = f"O serviço *{svc_name}* está {svc_status.upper()}!\n*Detalhes:* {svc.get('details')}\n*Porta:* {svc.get('port') or 'N/A'}"
                        log_incident("critical" if svc_status == "offline" else "warning", svc_name, msg)
                        dispatch_notification(f"Falha de Serviço: {svc_name}", msg, "critical")
                        dispatched += 1

                # CASO 2: RECUPERAÇÃO - Serviço voltou a responder e está saudável/online
                elif is_good and last_status in ("offline", "degraded", "failed", "dead", "inactive"):
                    # Remove do cooldown para permitir alerta imediato caso caia novamente
                    _cooldowns.pop(f"svc_{svc_id}", None)

                    if notify_recovery:
                        rec_msg = f"O serviço *{svc_name}* voltou a responder e está ONLINE novamente!\n*Detalhes:* {svc.get('details')}\n*Porta:* {svc.get('port') or 'N/A'}"
                        log_incident("info", svc_name, f"Serviço restabelecido: {svc_name} está online novamente")
                        dispatch_notification(f"Serviço Restaurado: {svc_name}", rec_msg, "info")
                        dispatched += 1

                # Atualiza último status registrado
                _service_last_status[svc_id] = svc_status
        except Exception:
            pass

    return {"status": "ok", "dispatched": dispatched}


def _background_loop():
    while not _stop_event.is_set():
        try:
            check_and_alert_now()
        except Exception:
            pass
        _stop_event.wait(8)


def start_alert_monitor():
    global _monitor_thread
    if _monitor_thread is None or not _monitor_thread.is_alive():
        _stop_event.clear()
        _monitor_thread = threading.Thread(target=_background_loop, daemon=True, name="SysViewAlertMonitor")
        _monitor_thread.start()


def stop_alert_monitor():
    _stop_event.set()
