import subprocess
import logging
from typing import List, Dict, Any

logger = logging.getLogger("sysview.services")

# Lista de serviços importantes comumente monitorados em servidores
CORE_SERVICES = [
    "docker", "tailscaled", "ssh", "sysview", "cron",
    "systemd-journald", "NetworkManager", "ufw", "caddy", "nginx",
    "chrony", "containerd", "snapd", "cloudflared"
]

def list_services() -> Dict[str, Any]:
    """Lista serviços do systemd, separando prioritários e gerais."""
    try:
        cmd = ["systemctl", "list-units", "--type=service", "--all", "--no-pager", "--no-legend"]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8)
        if result.returncode != 0:
            return {"priority": [], "all": []}

        all_services = []
        priority_services = []

        for line in result.stdout.strip().splitlines():
            parts = line.strip().split()
            if len(parts) >= 4:
                unit = parts[0]
                load = parts[1]
                active = parts[2]
                sub = parts[3]
                desc = " ".join(parts[4:]) if len(parts) > 4 else ""

                # Nome base sem .service
                base_name = unit.replace(".service", "")
                
                svc_obj = {
                    "unit": unit,
                    "name": base_name,
                    "load": load,
                    "active": active,
                    "sub": sub,
                    "description": desc,
                    "is_running": (active == "active" and sub == "running")
                }

                all_services.append(svc_obj)
                if base_name in CORE_SERVICES:
                    priority_services.append(svc_obj)

        # Ordenar: running primeiro, depois alfabético
        priority_services.sort(key=lambda s: (0 if s["is_running"] else 1, s["name"]))
        all_services.sort(key=lambda s: (0 if s["is_running"] else 1, s["name"]))

        return {
            "priority": priority_services,
            "all": all_services
        }
    except Exception as e:
        logger.error(f"Erro ao listar serviços do systemd: {e}")
        return {"priority": [], "all": []}

def action_service(service_name: str, action: str) -> Dict[str, Any]:
    """Inicia, para ou reinicia um serviço systemd."""
    allowed_actions = {"start", "stop", "restart", "reload"}
    if action not in allowed_actions:
        return {"success": False, "message": f"Ação '{action}' não permitida"}

    # Sanitização do nome do serviço
    safe_name = "".join(c for c in service_name if c.isalnum() or c in "-_@.")
    if not safe_name.endswith(".service"):
        safe_name = f"{safe_name}.service"

    # Proteção de segurança: Não permitir parar ssh ou sysview (pode travar o acesso)
    if action in {"stop"} and ("ssh" in safe_name or "sysview" in safe_name):
        return {"success": False, "message": "Por segurança, não é permitido interromper o serviço SSH ou SysView."}

    try:
        # Executa com sudo restrito sem senha (configurado via /etc/sudoers.d/sysview)
        cmd = ["sudo", "-n", "systemctl", action, safe_name]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
        if result.returncode == 0:
            return {"success": True, "message": f"Serviço {safe_name} ({action}) executado com sucesso!"}
        else:
            return {"success": False, "message": result.stderr.strip() or f"Erro ao executar {action}"}
    except Exception as e:
        return {"success": False, "message": str(e)}

def get_service_logs(service_name: str, lines: int = 60) -> Dict[str, Any]:
    """Retorna os logs mais recentes de um serviço via journalctl."""
    safe_name = "".join(c for c in service_name if c.isalnum() or c in "-_@.")
    if not safe_name.endswith(".service"):
        safe_name = f"{safe_name}.service"

    line_count = max(10, min(lines, 300))
    try:
        cmd = ["journalctl", "-u", safe_name, "-n", str(line_count), "--no-pager"]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        logs = result.stdout.strip()
        if not logs and result.returncode != 0:
            logs = result.stderr.strip()
        return {"success": True, "logs": logs or "Nenhum log registrado para este serviço."}
    except Exception as e:
        return {"success": False, "logs": f"Erro ao consultar journalctl: {str(e)}"}
