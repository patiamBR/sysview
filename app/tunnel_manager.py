import os
import re
import time
import socket
import io
import base64
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional

try:
    import qrcode
except ImportError:
    qrcode = None

CONTAINER_NAME = "sysview-tunnel"
SYSVIEW_PORT = 8888


def get_local_ip() -> str:
    """Retorna o IP da rede local (LAN)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "192.168.100.55"


def get_tailscale_ip() -> Optional[str]:
    """Retorna o IP da interface Tailscale se disponível."""
    try:
        res = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=3)
        if res.returncode == 0:
            ip = res.stdout.strip()
            if ip:
                return ip
    except Exception:
        pass
    return None


def generate_qr_data_uri(text: str) -> str:
    """Gera um QR Code PNG em base64 Data URI sem depender de serviços externos."""
    if not text or qrcode is None:
        return ""
    try:
        img = qrcode.make(text)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f"data:image/png;base64,{b64}"
    except Exception:
        return ""


def get_tunnel_status() -> Dict[str, Any]:
    """Verifica se o container do túnel Cloudflare do SysView está ativo e retorna URLs e QR Codes."""
    local_ip = get_local_ip()
    ts_ip = get_tailscale_ip()

    is_running = False
    public_url = None

    try:
        inspect_res = subprocess.run(
            ["docker", "inspect", CONTAINER_NAME, "--format", "{{.State.Running}}"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if inspect_res.returncode == 0 and "true" in inspect_res.stdout.strip().lower():
            is_running = True
    except Exception:
        pass

    if is_running:
        try:
            logs_res = subprocess.run(
                ["docker", "logs", "--tail", "60", CONTAINER_NAME],
                capture_output=True,
                text=True,
                timeout=4,
            )
            raw = logs_res.stdout + logs_res.stderr
            urls = re.findall(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", raw)
            if urls:
                public_url = urls[-1]
        except Exception:
            pass

    local_url = f"http://{local_ip}:{SYSVIEW_PORT}"
    ts_url = f"http://{ts_ip}:{SYSVIEW_PORT}" if ts_ip else None

    return {
        "active": is_running,
        "public_url": public_url,
        "public_qr": generate_qr_data_uri(public_url) if public_url else "",
        "local_url": local_url,
        "local_qr": generate_qr_data_uri(local_url),
        "tailscale_url": ts_url,
        "tailscale_qr": generate_qr_data_uri(ts_url) if ts_url else "",
        "port": SYSVIEW_PORT,
    }


def start_tunnel() -> Dict[str, Any]:
    """Inicia o container do túnel Cloudflare e aguarda a geração da URL pública."""
    try:
        # Garante remoção prévia
        subprocess.run(["docker", "rm", "-f", CONTAINER_NAME], capture_output=True, text=True, timeout=5)

        # Inicia novo container do túnel
        cmd = [
            "docker", "run", "-d",
            "--name", CONTAINER_NAME,
            "--net=host",
            "--restart=unless-stopped",
            "cloudflare/cloudflared:latest",
            "tunnel", "--no-autoupdate",
            "--url", f"http://127.0.0.1:{SYSVIEW_PORT}",
        ]
        run_res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if run_res.returncode != 0:
            return {"success": False, "error": f"Falha ao iniciar Docker: {run_res.stderr.strip()}"}

        # Aguarda a URL ser impressa nos logs (até 8 segundos)
        for _ in range(8):
            time.sleep(1.0)
            logs_res = subprocess.run(
                ["docker", "logs", "--tail", "40", CONTAINER_NAME],
                capture_output=True,
                text=True,
                timeout=3,
            )
            raw = logs_res.stdout + logs_res.stderr
            urls = re.findall(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", raw)
            if urls:
                break

        status = get_tunnel_status()
        status["success"] = True
        return status
    except Exception as e:
        return {"success": False, "error": str(e)}


def stop_tunnel() -> Dict[str, Any]:
    """Encerra e remove o container do túnel Cloudflare."""
    try:
        subprocess.run(["docker", "rm", "-f", CONTAINER_NAME], capture_output=True, text=True, timeout=8)
        status = get_tunnel_status()
        status["success"] = True
        status["active"] = False
        status["public_url"] = None
        status["public_qr"] = ""
        return status
    except Exception as e:
        return {"success": False, "error": str(e)}
