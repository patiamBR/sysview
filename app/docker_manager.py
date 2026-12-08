import subprocess
import json
import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger("sysview.docker")

def list_containers() -> List[Dict[str, Any]]:
    """Lista todos os containers Docker usando a CLI do Docker em formato JSON."""
    try:
        cmd = ["docker", "ps", "-a", "--format", "json"]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8)
        if result.returncode != 0:
            logger.warning(f"docker ps retornou erro: {result.stderr}")
            return []

        containers = []
        for line in result.stdout.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
                # Formata campos essenciais
                cid = raw.get("ID", "")
                name = raw.get("Names", "").replace("/", "")
                image = raw.get("Image", "")
                state = raw.get("State", "").lower() # running, exited, paused
                status = raw.get("Status", "")
                ports = raw.get("Ports", "")
                created = raw.get("RunningFor", raw.get("CreatedAt", ""))
                
                containers.append({
                    "id": cid,
                    "name": name,
                    "image": image,
                    "state": state,
                    "status": status,
                    "ports": ports,
                    "created": created,
                    "raw": raw
                })
            except Exception as parse_err:
                logger.error(f"Erro ao parsear container JSON: {parse_err}")

        # Ordenar: running primeiro, depois por nome
        containers.sort(key=lambda c: (0 if c["state"] == "running" else 1, c["name"]))
        return containers
    except Exception as e:
        logger.error(f"Erro ao listar containers docker: {e}")
        return []

def action_container(container_id: str, action: str) -> Dict[str, Any]:
    """Executa start, stop, restart, pause ou unpause em um container."""
    allowed_actions = {"start", "stop", "restart", "pause", "unpause"}
    if action not in allowed_actions:
        return {"success": False, "message": f"Ação '{action}' não permitida"}

    # Sanitização básica do container_id (alfanumérico e traços)
    safe_id = "".join(c for c in container_id if c.isalnum() or c in "-_")
    if not safe_id:
        return {"success": False, "message": "ID do container inválido"}

    try:
        cmd = ["docker", action, safe_id]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25)
        if result.returncode == 0:
            return {"success": True, "message": f"Container {action} executado com sucesso!"}
        else:
            return {"success": False, "message": result.stderr.strip() or "Erro ao executar ação no Docker"}
    except Exception as e:
        return {"success": False, "message": str(e)}

def get_container_logs(container_id: str, tail: int = 150) -> Dict[str, Any]:
    """Retorna as últimas linhas de log de um container Docker."""
    safe_id = "".join(c for c in container_id if c.isalnum() or c in "-_")
    if not safe_id:
        return {"success": False, "logs": "ID do container inválido"}

    tail_count = max(10, min(tail, 500))
    try:
        cmd = ["docker", "logs", "--tail", str(tail_count), safe_id]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
        # docker logs escreve logs em stdout e stderr dependendo da aplicação
        logs = (result.stdout + "\n" + result.stderr).strip()
        if not logs and result.returncode != 0:
            logs = f"Erro ao obter logs: {result.stderr.strip()}"
        return {"success": True, "logs": logs or "Nenhum registro de log disponível."}
    except Exception as e:
        return {"success": False, "logs": f"Exceção ao buscar logs: {str(e)}"}
