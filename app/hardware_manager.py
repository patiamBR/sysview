"""
Módulo para coletar detalhes completos e organizados sobre o hardware e sistema host.
Suporta bare-metal e ambientes virtualizados (Azure, KVM, Hyper-V, VMware, etc).
"""

import os
import platform
import subprocess
import time
import json
import psutil
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional


def _read_file_safe(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return None


def _run_cmd_safe(cmd: List[str]) -> str:
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=3)
        return res.stdout.strip()
    except Exception:
        return ""


def get_system_hardware_info() -> Dict[str, Any]:
    """Retorna um compilado detalhado de hardware, SO, CPU, memória, armazenamento e rede."""
    
    # 1. Identificação Geral da Máquina e Virtualização
    sys_vendor = _read_file_safe("/sys/class/dmi/id/sys_vendor") or "Generic"
    product_name = _read_file_safe("/sys/class/dmi/id/product_name") or "System Product"
    board_name = _read_file_safe("/sys/class/dmi/id/board_name") or ""
    bios_version = _read_file_safe("/sys/class/dmi/id/bios_version") or ""
    bios_date = _read_file_safe("/sys/class/dmi/id/bios_date") or ""
    chassis_type = _read_file_safe("/sys/class/dmi/id/chassis_type") or ""

    virt_type = _run_cmd_safe(["systemd-detect-virt"])
    if not virt_type:
        if "microsoft" in (sys_vendor + product_name).lower():
            virt_type = "microsoft (Azure/Hyper-V)"
        elif "kvm" in (sys_vendor + product_name).lower():
            virt_type = "kvm"
        else:
            virt_type = "Bare-metal (Físico)"

    # Detectar se é Azure especificamente
    is_azure = False
    if "microsoft" in sys_vendor.lower() or "azure" in platform.release().lower():
        is_azure = True

    # 2. Informações de SO e Kernel
    os_name = "Linux"
    os_version = ""
    os_codename = ""
    try:
        if os.path.exists("/etc/os-release"):
            with open("/etc/os-release", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("PRETTY_NAME="):
                        os_name = line.split("=", 1)[1].strip().strip('"')
                    elif line.startswith("VERSION_ID="):
                        os_version = line.split("=", 1)[1].strip().strip('"')
                    elif line.startswith("VERSION_CODENAME="):
                        os_codename = line.split("=", 1)[1].strip().strip('"')
    except Exception:
        os_name = platform.platform()

    boot_timestamp = psutil.boot_time()
    uptime_seconds = int(time.time() - boot_timestamp)
    days = uptime_seconds // 86400
    hours = (uptime_seconds % 86400) // 3600
    minutes = (uptime_seconds % 3600) // 60
    uptime_str = f"{days}d {hours}h {minutes}m" if days > 0 else f"{hours}h {minutes}m"

    # 3. CPU Especificações
    cpu_model = "Desconhecido"
    cpu_flags = []
    cpu_cache = {}
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if "model name" in line and cpu_model == "Desconhecido":
                    cpu_model = line.split(":", 1)[1].strip()
                elif "flags" in line and not cpu_flags:
                    cpu_flags = line.split(":", 1)[1].strip().split()
                elif "cache size" in line and "l3" not in cpu_cache:
                    cpu_cache["l3_approx"] = line.split(":", 1)[1].strip()
    except Exception:
        pass

    cpu_logical = psutil.cpu_count(logical=True) or 1
    cpu_physical = psutil.cpu_count(logical=False) or 1
    freq = psutil.cpu_freq()
    cpu_freq_current = round(freq.current, 1) if freq and freq.current else None
    cpu_freq_max = round(freq.max, 1) if freq and freq.max else None
    cpu_freq_min = round(freq.min, 1) if freq and freq.min else None

    # Principais recursos suportados da CPU
    important_features = []
    check_flags = [
        ("aes", "AES-NI (Aceleração Criptográfica)"),
        ("vmx", "Intel VT-x (Virtualização Hardware)"),
        ("svm", "AMD-V (Virtualização Hardware)"),
        ("avx", "AVX"),
        ("avx2", "AVX2 (Vetorização Avançada)"),
        ("avx512f", "AVX-512"),
        ("amx_tile", "Intel AMX (Aceleração IA)"),
        ("hypervisor", "Hypervisor Flag Ativa"),
        ("sse4_2", "SSE4.2")
    ]
    for flag, desc in check_flags:
        if flag in cpu_flags:
            important_features.append(desc)

    # 4. Memória RAM e Swap
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()

    ram_total_gb = round(vm.total / (1024**3), 2)
    ram_avail_gb = round(vm.available / (1024**3), 2)
    ram_used_gb = round(vm.used / (1024**3), 2)
    ram_percent = vm.percent

    swap_total_gb = round(sw.total / (1024**3), 2)
    swap_used_gb = round(sw.used / (1024**3), 2)
    swap_percent = sw.percent

    # 5. Armazenamento e Discos Físicos
    disks = []
    mount_seen = set()
    for p in psutil.disk_partitions(all=False):
        if p.mountpoint in mount_seen or p.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay"):
            continue
        mount_seen.add(p.mountpoint)
        try:
            u = psutil.disk_usage(p.mountpoint)
            disks.append({
                "device": p.device,
                "mountpoint": p.mountpoint,
                "fstype": p.fstype,
                "total_gb": round(u.total / (1024**3), 2),
                "used_gb": round(u.used / (1024**3), 2),
                "free_gb": round(u.free / (1024**3), 2),
                "percent": u.percent,
            })
        except Exception:
            pass

    # Discos de bloco brutos via lsblk
    block_devices = []
    try:
        lsblk_out = _run_cmd_safe(["lsblk", "-J", "-o", "NAME,SIZE,TYPE,FSTYPE,MODEL,MOUNTPOINTS"])
        if lsblk_out:
            blk_data = json.loads(lsblk_out)
            block_devices = blk_data.get("blockdevices", [])
    except Exception:
        pass

    # 6. Sensores de Temperatura
    temperatures = []
    try:
        sensor_data = psutil.sensors_temperatures()
        if sensor_data:
            for chip, entries in sensor_data.items():
                for entry in entries:
                    temperatures.append({
                        "sensor": f"{chip} ({entry.label or 'temp'})",
                        "current": entry.current,
                        "high": entry.high,
                        "critical": entry.critical
                    })
    except Exception:
        pass

    # 7. Interfaces de Rede
    network_interfaces = []
    net_addrs = psutil.net_if_addrs()
    net_stats = psutil.net_if_stats()
    for iface_name, addrs in net_addrs.items():
        if iface_name.startswith("veth") or iface_name.startswith("br-"):
            continue
        
        stat = net_stats.get(iface_name)
        ipv4 = []
        ipv6 = []
        mac = None
        for a in addrs:
            # AF_INET = 2, AF_INET6 = 10, AF_PACKET/LINK = 17
            fam = str(a.family)
            if fam in ("2", "AddressFamily.AF_INET"):
                ipv4.append(a.address)
            elif fam in ("10", "AddressFamily.AF_INET6") and not a.address.startswith("fe80"):
                ipv6.append(a.address)
            elif fam in ("17", "AddressFamily.AF_PACKET", "AddressFamily.AF_LINK"):
                mac = a.address

        network_interfaces.append({
            "name": iface_name,
            "is_up": stat.isup if stat else False,
            "speed_mbps": stat.speed if stat and stat.speed > 0 else None,
            "mac": mac,
            "ipv4": ipv4,
            "ipv6": ipv6
        })

    # 8. Carga Média (Load Average)
    try:
        load1, load5, load15 = os.getloadavg()
    except Exception:
        load1, load5, load15 = 0.0, 0.0, 0.0

    return {
        "hardware": {
            "vendor": sys_vendor,
            "model": product_name,
            "board": board_name,
            "bios_version": bios_version,
            "bios_date": bios_date,
            "virtualization": virt_type,
            "is_cloud_azure": is_azure,
        },
        "cpu": {
            "model": cpu_model,
            "architecture": platform.machine(),
            "physical_cores": cpu_physical,
            "logical_cores": cpu_logical,
            "threads_per_core": int(cpu_logical / cpu_physical) if cpu_physical else 1,
            "freq_current_mhz": cpu_freq_current,
            "freq_max_mhz": cpu_freq_max,
            "freq_min_mhz": cpu_freq_min,
            "features": important_features,
            "load_avg": [round(load1, 2), round(load5, 2), round(load15, 2)],
        },
        "memory": {
            "ram_total_gb": ram_total_gb,
            "ram_used_gb": ram_used_gb,
            "ram_available_gb": ram_avail_gb,
            "ram_percent": ram_percent,
            "swap_total_gb": swap_total_gb,
            "swap_used_gb": swap_used_gb,
            "swap_percent": swap_percent,
        },
        "storage": {
            "partitions": disks,
            "block_devices": block_devices,
        },
        "network": {
            "interfaces": network_interfaces,
            "hostname": platform.node(),
        },
        "os": {
            "name": os_name,
            "version": os_version,
            "codename": os_codename,
            "kernel": platform.release(),
            "uptime_str": uptime_str,
            "boot_time": datetime.fromtimestamp(boot_timestamp, timezone.utc).isoformat(),
        },
        "temperatures": temperatures,
    }
