import os
import os
import re
import time
import shutil
import tarfile
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

BACKUPS_DIR = Path(__file__).resolve().parent.parent / "backups"
SYSVIEW_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
# Pastas/arquivos extras no backup local: SYSVIEW_BACKUP_PATHS="/etc/nginx,/srv/app/.env"
EXTRA_BACKUP_PATHS = [p.strip() for p in os.getenv("SYSVIEW_BACKUP_PATHS", "").split(",") if p.strip()]


def _run_sudo_cmd(args: list, timeout: int = 20) -> str:
    """Executa um comando privilegiado via `sudo -n` (sem senha; regras criadas pelo install.sh)."""
    try:
        res = subprocess.run(["sudo", "-n", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return (res.stdout + res.stderr).strip()
    except Exception as e:
        return str(e)


def run_system_cleanup() -> Dict[str, Any]:
    """
    Executa limpeza segura do servidor:
    1. docker image prune -f (imagens órfãs)
    2. docker container prune -f (containers parados)
    3. journalctl --vacuum-time=3d (logs antigos do systemd)
    4. apt-get clean (cache de pacotes)
    """
    results = {}
    details = []

    # 1. Docker Images Prune
    try:
        res = subprocess.run(["docker", "image", "prune", "-f"], capture_output=True, text=True, timeout=15)
        out = (res.stdout + res.stderr).strip()
        reclaimed_m = re.search(r"Total reclaimed space:\s*([0-9.]+\s*[a-zA-Z]+)", out)
        reclaimed = reclaimed_m.group(1) if reclaimed_m else "0 B"
        results["docker_images"] = reclaimed
        details.append(f"Docker Imagens: {reclaimed} liberados.")
    except Exception as e:
        results["docker_images"] = str(e)

    # 2. Docker Containers Prune
    try:
        res = subprocess.run(["docker", "container", "prune", "-f"], capture_output=True, text=True, timeout=10)
        out = (res.stdout + res.stderr).strip()
        reclaimed_m = re.search(r"Total reclaimed space:\s*([0-9.]+\s*[a-zA-Z]+)", out)
        reclaimed = reclaimed_m.group(1) if reclaimed_m else "0 B"
        results["docker_containers"] = reclaimed
        details.append(f"Docker Containers: {reclaimed} liberados.")
    except Exception as e:
        results["docker_containers"] = str(e)

    # 3. Journalctl Vacuum
    try:
        out = _run_sudo_cmd(["journalctl", "--vacuum-time=3d"])
        details.append("Systemd Logs: mantidos apenas últimos 3 dias.")
        results["journalctl"] = out
    except Exception as e:
        results["journalctl"] = str(e)

    # 4. Cache de pacotes
    try:
        out = _run_sudo_cmd(["apt-get", "clean"])
        details.append("Cache de pacotes (apt) esvaziado.")
        results["pkg_cache"] = out
    except Exception as e:
        results["pkg_cache"] = str(e)

    return {
        "success": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "summary": " • ".join(details),
        "results": results,
    }


def create_backup() -> Dict[str, Any]:
    """
    Gera um backup .tar.gz em backups/ com os dados do SysView
    e as pastas extras de SYSVIEW_BACKUP_PATHS.
    """
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_filename = f"sysview_backup_{ts_str}.tar.gz"
    backup_filepath = BACKUPS_DIR / backup_filename
    temp_dir = Path(f"/tmp/backup_staging_{ts_str}")

    try:
        temp_dir.mkdir(parents=True, exist_ok=True)

        # 2. Copia dados do SysView
        sv_dest = temp_dir / "sysview_data"
        if SYSVIEW_DATA_DIR.exists():
            shutil.copytree(SYSVIEW_DATA_DIR, sv_dest, dirs_exist_ok=True)

        # Pastas/arquivos extras configurados
        for extra in EXTRA_BACKUP_PATHS:
            src = Path(extra)
            dest = temp_dir / "extras" / src.as_posix().lstrip("/")
            try:
                if src.is_dir():
                    shutil.copytree(src, dest, dirs_exist_ok=True, symlinks=True)
                elif src.is_file():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)
            except Exception:
                pass

        # 4. Cria arquivo compactado TAR.GZ
        with tarfile.open(backup_filepath, "w:gz") as tar:
            tar.add(temp_dir, arcname=f"backup_{ts_str}")

        # Limpeza do staging
        shutil.rmtree(temp_dir, ignore_errors=True)

        size_mb = round(backup_filepath.stat().st_size / (1024 * 1024), 2)
        return {
            "success": True,
            "filename": backup_filename,
            "size_mb": size_mb,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "download_url": f"/api/maintenance/backups/download/{backup_filename}",
        }
    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        return {"success": False, "error": str(e)}


def list_backups() -> List[Dict[str, Any]]:
    """Lista todos os backups existentes ordenados do mais recente para o mais antigo."""
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    backups = []
    try:
        for f in BACKUPS_DIR.glob("sysview_backup_*.tar.gz"):
            stat = f.stat()
            backups.append({
                "filename": f.name,
                "size_mb": round(stat.st_size / (1024 * 1024), 2),
                "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                "download_url": f"/api/maintenance/backups/download/{f.name}",
            })
        backups.sort(key=lambda x: x["created_at"], reverse=True)
    except Exception:
        pass
    return backups


def delete_backup(filename: str) -> bool:
    """Remove um arquivo de backup de forma segura."""
    clean_name = Path(filename).name
    if not clean_name.startswith("sysview_backup_") or not clean_name.endswith(".tar.gz"):
        return False
    target = BACKUPS_DIR / clean_name
    if target.exists() and target.is_file():
        try:
            target.unlink()
            return True
        except Exception:
            return False
    return False


def get_backup_path(filename: str) -> Optional[Path]:
    """Retorna o caminho seguro do arquivo para download."""
    clean_name = Path(filename).name
    if not clean_name.startswith("sysview_backup_") or not clean_name.endswith(".tar.gz"):
        return None
    target = BACKUPS_DIR / clean_name
    if target.exists() and target.is_file():
        return target
    return None
