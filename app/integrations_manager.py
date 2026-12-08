import os
import re
import time
import json
import ssl
import sqlite3
import subprocess
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional
from concurrent.futures import ThreadPoolExecutor

import psutil
import threading

# Verificações HTTP opcionais: SYSVIEW_HEALTH_CHECKS="Minha API|http://127.0.0.1:3000/health,Site|https://exemplo.com"
HEALTH_CHECKS = []
for _item in os.getenv("SYSVIEW_HEALTH_CHECKS", "").split(","):
    if "|" in _item:
        _n, _u = _item.split("|", 1)
        if _n.strip() and _u.strip():
            HEALTH_CHECKS.append((_n.strip(), _u.strip()))

# Serviços systemd comuns exibidos quando existirem na máquina
COMMON_UNITS = [
    ("ssh.service", "Acesso SSH"), ("docker.service", "Docker Engine"), ("nginx.service", "Nginx"),
    ("caddy.service", "Caddy"), ("apache2.service", "Apache"), ("tailscaled.service", "Tailscale VPN"),
    ("cron.service", "Agendador cron"), ("postgresql.service", "PostgreSQL"), ("mysql.service", "MySQL"),
    ("redis-server.service", "Redis"), ("fail2ban.service", "Fail2ban"), ("sysview.service", "SysView"),
]

_process_cache: Dict[int, psutil.Process] = {}


def _format_uptime(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return "-"
    secs = int(seconds)
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, sec = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {sec}s"
    return f"{sec}s"


def _parse_size_to_mb(size_str: str) -> float:
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]+)", size_str or "")
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit.startswith("g"):
        return round(val * 1024.0, 1)
    if unit.startswith("m"):
        return round(val, 1)
    if unit.startswith("k"):
        return round(val / 1024.0, 2)
    if unit == "b":
        return round(val / (1024.0 * 1024.0), 3)
    return round(val, 1)


def _http_probe(
    url: str,
    timeout: float = 2.5,
    verify_ssl: bool = True,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    hdrs = {"User-Agent": "SysView-HealthCheck/1.0"}
    if headers:
        hdrs.update(headers)

    ctx = None
    if not verify_ssl and url.startswith("https://"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

    try:
        req = urllib.request.Request(url, headers=hdrs)
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = None
            try:
                parsed = json.loads(raw)
            except Exception:
                pass
            return {
                "ok": 200 <= resp.status < 400,
                "status_code": resp.status,
                "latency_ms": latency_ms,
                "json": parsed,
                "error": None,
            }
    except urllib.error.HTTPError as e:
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        raw = ""
        parsed = None
        try:
            raw = e.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
        except Exception:
            pass
        return {
            "ok": False,
            "status_code": e.code,
            "latency_ms": latency_ms,
            "json": parsed,
            "error": f"HTTP {e.code}",
        }
    except Exception as e:
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": latency_ms,
            "json": None,
            "error": str(e),
        }


def _get_process_usage(pid: int, total_ram_bytes: int) -> Dict[str, Any]:
    if pid <= 0:
        return {"cpu_percent": 0.0, "ram_mb": 0.0, "ram_percent": 0.0, "uptime_seconds": None, "threads": 0}
    try:
        proc = _process_cache.get(pid)
        if proc is None or not proc.is_running():
            proc = psutil.Process(pid)
            proc.cpu_percent(interval=None)
            _process_cache[pid] = proc

        procs = [proc]
        try:
            procs.extend(proc.children(recursive=True))
        except Exception:
            pass

        cpu_sum = 0.0
        rss_sum = 0
        threads_sum = 0
        for p in procs:
            try:
                cp = _process_cache.get(p.pid)
                if cp is None:
                    p.cpu_percent(interval=None)
                    _process_cache[p.pid] = p
                    cp = p
                cpu_sum += cp.cpu_percent(interval=None)
                rss_sum += cp.memory_info().rss
                threads_sum += cp.num_threads()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        uptime_sec = max(0.0, time.time() - proc.create_time())
        ram_mb = round(rss_sum / (1024 * 1024), 1)
        ram_pct = round((rss_sum / total_ram_bytes) * 100, 2) if total_ram_bytes > 0 else 0.0
        return {
            "cpu_percent": min(100.0, round(cpu_sum, 1)),
            "ram_mb": ram_mb,
            "ram_percent": ram_pct,
            "uptime_seconds": int(uptime_sec),
            "threads": threads_sum,
        }
    except Exception:
        return {"cpu_percent": 0.0, "ram_mb": 0.0, "ram_percent": 0.0, "uptime_seconds": None, "threads": 0}


def _inspect_systemd_unit(unit_name: str, total_ram_bytes: int) -> Dict[str, Any]:
    try:
        cmd = [
            "systemctl",
            "show",
            unit_name,
            "-p",
            "MainPID,ActiveState,SubState,LoadState,Description,NRestarts,ActiveEnterTimestampMonotonic",
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=4)
        info = dict(line.split("=", 1) for line in res.stdout.strip().splitlines() if "=" in line)
        pid = int(info.get("MainPID", 0) or 0)
        usage = _get_process_usage(pid, total_ram_bytes)
        active = info.get("ActiveState", "unknown")
        sub = info.get("SubState", "unknown")
        is_running = active in ("active", "activating") or sub in ("running", "listening")

        if usage["uptime_seconds"] is None and is_running:
            try:
                with open("/proc/uptime", "r") as f:
                    boot_sec = float(f.read().split()[0])
                mono_us = int(info.get("ActiveEnterTimestampMonotonic", 0) or 0)
                if mono_us > 0:
                    usage["uptime_seconds"] = max(0, int(boot_sec - (mono_us / 1_000_000)))
            except Exception:
                pass

        return {
            "exists": info.get("LoadState") != "not-found",
            "active_state": active,
            "sub_state": sub,
            "is_running": is_running,
            "pid": pid,
            "restarts": int(info.get("NRestarts", 0) or 0),
            "description": info.get("Description", ""),
            **usage,
        }
    except Exception as e:
        return {
            "exists": False,
            "active_state": "error",
            "sub_state": "error",
            "is_running": False,
            "pid": 0,
            "restarts": 0,
            "description": str(e),
            "cpu_percent": 0.0,
            "ram_mb": 0.0,
            "ram_percent": 0.0,
            "uptime_seconds": None,
            "threads": 0,
        }


def _collect_docker_stats(with_stats: bool = True) -> Dict[str, Dict[str, Any]]:
    containers: Dict[str, Dict[str, Any]] = {}
    try:
        ps_res = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{json .}}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
        if ps_res.returncode != 0:
            return containers

        names: List[str] = []
        for line in ps_res.stdout.strip().splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            name = raw.get("Names", "").lstrip("/")
            if not name:
                continue
            names.append(name)
            containers[name] = {
                "id": raw.get("ID", ""),
                "name": name,
                "image": raw.get("Image", ""),
                "state": raw.get("State", "").lower(),
                "status_text": raw.get("Status", ""),
                "ports": raw.get("Ports", ""),
                "cpu_percent": 0.0,
                "ram_mb": 0.0,
                "ram_percent": 0.0,
                "uptime_seconds": None,
                "pids": 0,
            }

        if not names:
            return containers

        # `docker stats` leva ~2s; o monitor de alertas só precisa do estado (light)
        st_res = None if not with_stats else subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=6,
        )
        if st_res is not None and st_res.returncode == 0:
            for line in st_res.stdout.strip().splitlines():
                if not line.strip():
                    continue
                st = json.loads(line)
                name = st.get("Name", "").lstrip("/")
                if name in containers:
                    cpu_str = st.get("CPUPerc", "0%").replace("%", "").strip()
                    mem_pct_str = st.get("MemPerc", "0%").replace("%", "").strip()
                    mem_usage = st.get("MemUsage", "0MiB / 0MiB").split("/")[0].strip()
                    try:
                        containers[name]["cpu_percent"] = round(float(cpu_str), 1)
                    except ValueError:
                        pass
                    try:
                        containers[name]["ram_percent"] = round(float(mem_pct_str), 2)
                    except ValueError:
                        pass
                    containers[name]["ram_mb"] = _parse_size_to_mb(mem_usage)
                    try:
                        containers[name]["pids"] = int(st.get("PIDs", 0) or 0)
                    except ValueError:
                        pass

        insp_res = subprocess.run(
            ["docker", "inspect", "--format", "{{.Name}}|{{.State.StartedAt}}|{{.RestartCount}}", *names],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
        if insp_res.returncode == 0:
            now = datetime.now(timezone.utc)
            for line in insp_res.stdout.strip().splitlines():
                parts = line.split("|")
                if len(parts) >= 3:
                    name = parts[0].lstrip("/")
                    started_at = parts[1].strip()
                    restarts = parts[2].strip()
                    if name in containers:
                        containers[name]["restarts"] = int(restarts or 0)
                        if containers[name]["state"] == "running" and started_at and not started_at.startswith("0001-"):
                            try:
                                clean_ts = re.sub(r"\.(\d{6})\d+", r".\1", started_at.replace("Z", "+00:00"))
                                dt = datetime.fromisoformat(clean_ts)
                                containers[name]["uptime_seconds"] = max(0, int((now - dt).total_seconds()))
                            except Exception:
                                pass
    except Exception:
        pass
    return containers


def _svc_entry(**kw) -> Dict[str, Any]:
    base = {
        "id": "", "name": "", "category": "", "runtime": "", "control_type": None, "control_target": None,
        "port": None, "health_url": None, "status": "offline", "status_label": "Parado",
        "latency_ms": None, "http_code": None, "uptime_seconds": None, "cpu_percent": 0.0,
        "ram_mb": 0.0, "ram_percent": 0.0, "pid": None, "restarts": 0, "details": "",
        "responsibility": "", "how_it_works": "",
    }
    base.update(kw)
    base["uptime_formatted"] = _format_uptime(base.get("uptime_seconds"))
    return base


def _systemd_entry(unit: str, label: str, st: Dict[str, Any]) -> Dict[str, Any]:
    running = st["is_running"]
    return _svc_entry(
        id=unit.replace(".service", "").replace(".socket", ""),
        name=label, category="Serviço do Sistema", runtime="systemd",
        control_type="systemd", control_target=unit, port="Local / Socket",
        status="healthy" if running else "offline",
        status_label="Operacional" if running else "Parado",
        uptime_seconds=st["uptime_seconds"], cpu_percent=st["cpu_percent"], ram_mb=st["ram_mb"],
        ram_percent=st["ram_percent"], pid=st["pid"] or None, restarts=st["restarts"],
        details=st.get("description") or f"{st['active_state']} / {st['sub_state']}",
    )


def _get_integrations_status_uncached(light: bool = False) -> Dict[str, Any]:
    total_ram_bytes = psutil.virtual_memory().total
    services: List[Dict[str, Any]] = []

    custom_units: List[str] = []
    try:
        for unit_file in Path("/etc/systemd/system").glob("*.service"):
            if not unit_file.is_symlink() and not unit_file.name.startswith("autovt@"):
                custom_units.append(unit_file.name)
    except Exception:
        pass
    common_names = {u for u, _ in COMMON_UNITS}
    units = [(u, l) for u, l in COMMON_UNITS] + [
        (u, u.replace(".service", "").replace("-", " ").title()) for u in sorted(custom_units) if u not in common_names
    ]

    with ThreadPoolExecutor(max_workers=10) as pool:
        f_docker = pool.submit(_collect_docker_stats, not light)
        f_http = [(n, u, pool.submit(_http_probe, u, 2.5, True)) for n, u in HEALTH_CHECKS]
        f_units = [(u, l, pool.submit(_inspect_systemd_unit, u, total_ram_bytes)) for u, l in units]
        docker_map = f_docker.result()
        http_res = [(n, u, f.result()) for n, u, f in f_http]
        unit_res = [(u, l, f.result()) for u, l, f in f_units]

    # 1. Verificações HTTP configuradas
    for name, url, pr in http_res:
        services.append(_svc_entry(
            id="http-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"),
            name=name, category="Verificação HTTP", runtime="HTTP", health_url=url,
            port=(re.findall(r":(\d+)", url.split("//", 1)[-1]) or [""])[0] or None,
            status="healthy" if pr["ok"] else "offline",
            status_label="Respondendo" if pr["ok"] else "Sem resposta",
            latency_ms=pr["latency_ms"], http_code=pr["status_code"], details=url,
        ))

    # 2. Containers Docker
    for name, c in sorted(docker_map.items()):
        running = c.get("state") == "running"
        services.append(_svc_entry(
            id=name, name=name, category="Container Docker", runtime=f"Docker ({c.get('image', '')})",
            control_type="docker", control_target=c.get("id") or name, port=c.get("ports") or None,
            status="healthy" if running else ("degraded" if c.get("state") in ("paused", "restarting") else "offline"),
            status_label="Rodando" if running else (c.get("state") or "Parado").capitalize(),
            uptime_seconds=c.get("uptime_seconds"), cpu_percent=c.get("cpu_percent", 0.0),
            ram_mb=c.get("ram_mb", 0.0), ram_percent=c.get("ram_percent", 0.0),
            restarts=c.get("restarts", 0), details=c.get("status_text", ""),
        ))

    # 3. Serviços systemd (comuns que existem + criados em /etc/systemd/system ativos ou habilitados)
    for unit, label, st in unit_res:
        if not st["exists"]:
            continue
        if unit not in common_names and not st["is_running"]:
            try:
                en = subprocess.run(["systemctl", "is-enabled", unit], capture_output=True, text=True, timeout=2)
                if en.stdout.strip() != "enabled":
                    continue
            except Exception:
                continue
        services.append(_systemd_entry(unit, label, st))

    total_cpu = round(sum(x["cpu_percent"] for x in services), 1)
    total_ram_mb = round(sum(x["ram_mb"] for x in services), 1)
    total_ram_pct = round((total_ram_mb * 1024 * 1024 / total_ram_bytes) * 100, 1) if total_ram_bytes > 0 else 0.0

    return {
        "timestamp": time.time(),
        "summary": {
            "total": len(services),
            "healthy": sum(1 for x in services if x["status"] == "healthy"),
            "degraded": sum(1 for x in services if x["status"] == "degraded"),
            "offline": sum(1 for x in services if x["status"] == "offline"),
            "total_cpu_percent": total_cpu,
            "total_ram_mb": total_ram_mb,
            "total_ram_percent": total_ram_pct,
        },
        "services": services,
        "firebase": None,
        "whatsapp": None,
    }


_status_lock = threading.Lock()
_status_cache = {"at": 0.0, "data": None}


def get_integrations_status(light: bool = False) -> Dict[str, Any]:
    """Cache de 4s (a coleta com `docker stats` leva ~2s).
    light=True (monitor de alertas): reaproveita a coleta completa se tiver <10s; senão coleta sem CPU/RAM dos containers."""
    if light:
        cached = _status_cache["data"]
        if cached is not None and time.monotonic() - _status_cache["at"] < 10.0:
            return cached
        return _get_integrations_status_uncached(light=True)
    with _status_lock:
        now = time.monotonic()
        if _status_cache["data"] is None or now - _status_cache["at"] >= 4.0:
            _status_cache["data"] = _get_integrations_status_uncached()
            _status_cache["at"] = time.monotonic()
        return _status_cache["data"]


def invalidate_status_cache() -> None:
    """Chamado após iniciar/parar container ou serviço: a próxima leitura vem fresca."""
    _status_cache["at"] = 0.0
