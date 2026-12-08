import os
import sys
import time
import platform
import subprocess
import psutil
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, List

# Cache para cálculo de delta de rede e disco
_prev_net_io = None
_prev_net_time = None
_prev_disk_io = None
_prev_disk_time = None
_cpu_model_cache = None

def get_cpu_model_name() -> str:
    """Extrai o nome do processador no Linux via /proc/cpuinfo."""
    global _cpu_model_cache
    if _cpu_model_cache:
        return _cpu_model_cache

    model = platform.processor() or "Processador Genérico"
    if os.path.exists("/proc/cpuinfo"):
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
                for line in f:
                    if "model name" in line:
                        model = line.split(":", 1)[1].strip()
                        break
        except Exception:
            pass
    _cpu_model_cache = model
    return model

_docker_cache = {"at": 0.0, "data": None}

def get_docker_info() -> Dict[str, Any]:
    """Resumo do Docker com cache de 5s (evita rodar `docker ps` a cada segundo)."""
    now = time.monotonic()
    if _docker_cache["data"] is not None and now - _docker_cache["at"] < 5.0:
        return _docker_cache["data"]
    data = _get_docker_info_uncached()
    _docker_cache["data"] = data
    _docker_cache["at"] = now
    return data

def _get_docker_info_uncached() -> Dict[str, Any]:
    """Retorna dados resumidos do Docker caso o serviço esteja rodando."""
    info = {"available": False, "running": 0, "paused": 0, "stopped": 0, "total": 0}
    try:
        sock_path = "/var/run/docker.sock"
        if os.path.exists(sock_path):
            info["available"] = True
            cmd = "docker ps -a --format '{{.Status}}'"
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=2)
            if res.returncode == 0:
                lines = res.stdout.strip().split("\n")
                if lines and lines[0]:
                    info["total"] = len(lines)
                    for line in lines:
                        if line.startswith("Up"):
                            info["running"] += 1
                        elif "Paused" in line:
                            info["paused"] += 1
                        else:
                            info["stopped"] += 1
    except Exception:
        pass
    return info

def get_system_overview() -> Dict[str, Any]:
    """Retorna dados estáticos e gerais do sistema (OS, Kernel, Uptime, Hostname, IPs, CPU Model)."""
    boot_time = datetime.fromtimestamp(psutil.boot_time())
    uptime_seconds = int(time.time() - psutil.boot_time())
    
    days = uptime_seconds // 86400
    hours = (uptime_seconds % 86400) // 3600
    minutes = (uptime_seconds % 3600) // 60
    uptime_str = f"{days}d {hours}h {minutes}m" if days > 0 else f"{hours}h {minutes}m"

    os_name = platform.system()
    os_version = platform.release()
    distro_name = f"{os_name} {os_version}"
    
    if os.path.exists("/etc/os-release"):
        try:
            with open("/etc/os-release", "r", encoding="utf-8") as f:
                lines = f.readlines()
                info = {}
                for line in lines:
                    if "=" in line:
                        k, v = line.strip().split("=", 1)
                        info[k] = v.strip('"')
                distro_name = info.get("PRETTY_NAME", distro_name)
        except Exception:
            pass

    ip_addresses = []
    try:
        net_if_addrs = psutil.net_if_addrs()
        for iface, addrs in net_if_addrs.items():
            if iface.startswith("lo") or "veth" in iface:
                continue
            for addr in addrs:
                if addr.family == 2:
                    ip_addresses.append({"interface": iface, "ip": addr.address})
    except Exception:
        pass

    return {
        "hostname": platform.node(),
        "os": distro_name,
        "kernel": platform.release(),
        "arch": platform.machine(),
        "uptime": uptime_str,
        "uptime_seconds": uptime_seconds,
        "boot_time": boot_time.strftime("%d/%m/%Y %H:%M:%S"),
        "server_time": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "cpu_model": get_cpu_model_name(),
        "ips": ip_addresses,
        "docker": get_docker_info()
    }

def get_cpu_metrics() -> Dict[str, Any]:
    """Retorna métricas de CPU (uso geral, por núcleo, frequências, load averages)."""
    cpu_percent = psutil.cpu_percent(interval=None)
    cpu_cores = psutil.cpu_percent(interval=None, percpu=True)
    
    freq_info = {"current": 0, "min": 0, "max": 0}
    try:
        cpu_freq = psutil.cpu_freq()
        if cpu_freq:
            freq_info = {
                "current": round(cpu_freq.current, 1),
                "min": round(cpu_freq.min, 1) if cpu_freq.min else 0,
                "max": round(cpu_freq.max, 1) if cpu_freq.max else 0,
            }
    except Exception:
        pass

    load_avg = [0.0, 0.0, 0.0]
    try:
        if hasattr(os, "getloadavg"):
            load_avg = [round(x, 2) for x in os.getloadavg()]
        elif hasattr(psutil, "getloadavg"):
            load_avg = [round(x, 2) for x in psutil.getloadavg()]
    except Exception:
        pass

    return {
        "model": get_cpu_model_name(),
        "percent": cpu_percent,
        "cores": cpu_cores,
        "core_count_physical": psutil.cpu_count(logical=False) or 1,
        "core_count_logical": psutil.cpu_count(logical=True) or len(cpu_cores),
        "frequency": freq_info,
        "load_average": load_avg
    }

def get_memory_metrics() -> Dict[str, Any]:
    """Retorna métricas detalhadas e isoladas de Memória RAM e SWAP."""
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()

    return {
        "ram": {
            "total": vm.total,
            "used": vm.used,
            "free": vm.free,
            "available": vm.available,
            "percent": vm.percent,
            "buffers": getattr(vm, "buffers", 0),
            "cached": getattr(vm, "cached", 0),
            "shared": getattr(vm, "shared", 0),
            "total_gb": round(vm.total / (1024 ** 3), 2),
            "used_gb": round(vm.used / (1024 ** 3), 2),
            "free_gb": round(vm.free / (1024 ** 3), 2),
            "available_gb": round(vm.available / (1024 ** 3), 2),
            "cached_gb": round(getattr(vm, "cached", 0) / (1024 ** 3), 2),
            "buffers_mb": round(getattr(vm, "buffers", 0) / (1024 ** 2), 0)
        },
        "swap": {
            "total": swap.total,
            "used": swap.used,
            "free": swap.free,
            "percent": swap.percent,
            "total_gb": round(swap.total / (1024 ** 3), 2),
            "used_gb": round(swap.used / (1024 ** 3), 2),
            "free_gb": round(swap.free / (1024 ** 3), 2),
            "total_mb": round(swap.total / (1024 ** 2), 0),
            "used_mb": round(swap.used / (1024 ** 2), 0),
            "free_mb": round(swap.free / (1024 ** 2), 0),
            "is_active": swap.used > 0
        }
    }

def get_disk_metrics() -> Dict[str, Any]:
    """Retorna partições de disco e atividade de IO."""
    global _prev_disk_io, _prev_disk_time
    
    partitions_data = []
    seen_mounts = set()

    for part in psutil.disk_partitions(all=False):
        if part.mountpoint in seen_mounts:
            continue
        if part.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay"):
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
            partitions_data.append({
                "device": part.device,
                "mountpoint": part.mountpoint,
                "fstype": part.fstype,
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": usage.percent
            })
            seen_mounts.add(part.mountpoint)
        except (PermissionError, FileNotFoundError):
            continue

    read_speed = 0
    write_speed = 0
    now = time.time()
    try:
        current_io = psutil.disk_io_counters()
        if current_io and _prev_disk_io and _prev_disk_time:
            time_delta = now - _prev_disk_time
            if time_delta > 0.1:
                read_speed = max(0, int((current_io.read_bytes - _prev_disk_io.read_bytes) / time_delta))
                write_speed = max(0, int((current_io.write_bytes - _prev_disk_io.write_bytes) / time_delta))
        _prev_disk_io = current_io
        _prev_disk_time = now
    except Exception:
        pass

    return {
        "partitions": partitions_data,
        "io": {
            "read_bytes_per_sec": read_speed,
            "write_bytes_per_sec": write_speed
        }
    }

def get_temperatures() -> Dict[str, Any]:
    """
    Coleta e categoriza detalhadamente todas as temperaturas de hardware
    (CPU Package, Cores, PCH Chipset, ACPI, Wi-Fi, NVMe).
    """
    all_sensors = []
    categories = {
        "cpu": [],
        "chipset_acpi": [],
        "peripherals": []
    }
    
    package_temp = 0.0
    max_temp = 0.0

    try:
        if hasattr(psutil, "sensors_temperatures"):
            sensor_data = psutil.sensors_temperatures()
            if sensor_data:
                for chip_name, entries in sensor_data.items():
                    for entry in entries:
                        label = entry.label or chip_name
                        current = round(entry.current, 1) if entry.current else 0.0
                        high = round(entry.high, 1) if entry.high else 80.0
                        critical = round(entry.critical, 1) if entry.critical else 100.0
                        headroom = max(0.0, round(critical - current, 1))

                        # Classificação de status térmico
                        status = "NORMAL"
                        if current >= 80.0:
                            status = "CRITICAL"
                        elif current >= 65.0:
                            status = "WARM"

                        sensor_item = {
                            "chip": chip_name,
                            "label": label,
                            "current": current,
                            "high": high,
                            "critical": critical,
                            "headroom": headroom,
                            "percentage": min(100, int((current / critical) * 100)) if critical > 0 else 50,
                            "status": status
                        }
                        all_sensors.append(sensor_item)

                        if current > max_temp:
                            max_temp = current

                        # Identificar temperatura principal do pacote da CPU
                        chip_lower = chip_name.lower()
                        label_lower = label.lower()
                        if "package" in label_lower or ("coretemp" in chip_lower and package_temp == 0.0):
                            package_temp = current

                        # Categorização
                        if "coretemp" in chip_lower or "k10temp" in chip_lower or "cpu" in chip_lower or "core" in label_lower or "package" in label_lower:
                            categories["cpu"].append(sensor_item)
                        elif "pch" in chip_lower or "acpi" in chip_lower or "thermal_zone" in chip_lower:
                            categories["chipset_acpi"].append(sensor_item)
                        else:
                            categories["peripherals"].append(sensor_item)
    except Exception as e:
        print(f"[TEMP SENSOR ERROR] {e}", file=sys.stderr)

    # Fallback se package_temp não tiver sido detectado especificamente
    if package_temp == 0.0 and all_sensors:
        package_temp = all_sensors[0]["current"]

    # Status térmico geral do servidor
    overall_status = "EXCELENTE"
    if max_temp >= 80.0:
        overall_status = "ALERTA TÉRMICO"
    elif max_temp >= 65.0:
        overall_status = "ELEVADO"

    return {
        "sensors": all_sensors,
        "categories": categories,
        "package_temp": package_temp,
        "max_temp": max_temp,
        "overall_status": overall_status,
        "active_count": len(all_sensors)
    }

def get_network_metrics() -> Dict[str, Any]:
    """Calcula taxas de transferência de rede em tempo real (download/upload) e interfaces."""
    global _prev_net_io, _prev_net_time
    
    download_speed = 0
    upload_speed = 0
    now = time.time()
    
    try:
        current_io = psutil.net_io_counters()
        if current_io and _prev_net_io and _prev_net_time:
            time_delta = now - _prev_net_time
            if time_delta > 0.1:
                download_speed = max(0, int((current_io.bytes_recv - _prev_net_io.bytes_recv) / time_delta))
                upload_speed = max(0, int((current_io.bytes_sent - _prev_net_io.bytes_sent) / time_delta))
        _prev_net_io = current_io
        _prev_net_time = now
    except Exception:
        pass

    interfaces = []
    try:
        per_nic = psutil.net_io_counters(pernic=True)
        stats = psutil.net_if_stats()
        for name, counters in per_nic.items():
            if name.startswith("lo"):
                continue
            st = stats.get(name)
            is_up = st.isup if st else True
            interfaces.append({
                "name": name,
                "is_up": is_up,
                "speed_mbps": st.speed if st else 0,
                "bytes_recv": counters.bytes_recv,
                "bytes_sent": counters.bytes_sent
            })
    except Exception:
        pass

    return {
        "download_bytes_per_sec": download_speed,
        "upload_bytes_per_sec": upload_speed,
        "total_received": _prev_net_io.bytes_recv if _prev_net_io else 0,
        "total_sent": _prev_net_io.bytes_sent if _prev_net_io else 0,
        "interfaces": interfaces
    }

def get_top_processes(limit: int = 25, sort_by: str = "cpu") -> List[Dict[str, Any]]:
    """Retorna os principais processos em execução ordenados por CPU ou Memória."""
    processes = []
    for proc in psutil.process_iter(['pid', 'name', 'username', 'cpu_percent', 'memory_percent', 'status', 'create_time']):
        try:
            pinfo = proc.info
            cpu = pinfo['cpu_percent'] or 0.0
            mem = round(pinfo['memory_percent'] or 0.0, 1)
            
            uptime = int(time.time() - (pinfo['create_time'] or time.time()))
            hours = uptime // 3600
            mins = (uptime % 3600) // 60
            uptime_str = f"{hours}h {mins}m"
            
            processes.append({
                "pid": pinfo['pid'],
                "name": pinfo['name'] or "unknown",
                "user": pinfo['username'] or "system",
                "cpu": round(cpu, 1),
                "memory": mem,
                "status": pinfo['status'] or "running",
                "uptime": uptime_str
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    if sort_by == "memory":
        processes.sort(key=lambda x: x["memory"], reverse=True)
    else:
        processes.sort(key=lambda x: x["cpu"], reverse=True)

    return processes[:limit]

def get_dashboard_top_processes() -> Dict[str, List[Dict[str, Any]]]:
    """Retorna os top 5 processos em CPU e top 5 em Memória de forma leve e rápida."""
    processes = []
    for proc in psutil.process_iter(['pid', 'name', 'username', 'cpu_percent', 'memory_percent', 'status']):
        try:
            pinfo = proc.info
            cpu = round(pinfo['cpu_percent'] or 0.0, 1)
            mem = round(pinfo['memory_percent'] or 0.0, 1)
            name = pinfo['name'] or 'process'
            processes.append({
                "pid": pinfo['pid'],
                "name": name,
                "user": pinfo['username'] or "system",
                "cpu": cpu,
                "memory": mem,
                "status": pinfo['status'] or "running"
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    top_cpu = sorted(processes, key=lambda x: x["cpu"], reverse=True)[:5]
    top_mem = sorted(processes, key=lambda x: x["memory"], reverse=True)[:5]

    return {
        "top_cpu": top_cpu,
        "top_mem": top_mem
    }

def get_full_telemetry() -> Dict[str, Any]:
    """Agrega todas as métricas em tempo real para streaming via WebSocket."""
    return {
        "timestamp": time.time(),
        "cpu": get_cpu_metrics(),
        "memory": get_memory_metrics(),
        "disk": get_disk_metrics(),
        "temperatures": get_temperatures(),
        "network": get_network_metrics(),
        "docker": get_docker_info(),
        "top_processes": get_dashboard_top_processes()
    }


_telemetry_lock = threading.Lock()
_telemetry_cache = {"at": 0.0, "data": None}

def get_cached_telemetry() -> Dict[str, Any]:
    """Telemetria compartilhada: calculada no máximo 1x a cada 0,9s, seja qual for o nº de abas abertas."""
    with _telemetry_lock:
        now = time.monotonic()
        if _telemetry_cache["data"] is None or now - _telemetry_cache["at"] >= 0.9:
            _telemetry_cache["data"] = get_full_telemetry()
            _telemetry_cache["at"] = time.monotonic()
        return _telemetry_cache["data"]
