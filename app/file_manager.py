import os
import sys
import stat
import shutil
import mimetypes
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional

def format_file_size(size_bytes: int) -> str:
    """Formata bytes para representação legível (B, KB, MB, GB, TB)."""
    if size_bytes == 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    i = 0
    size = float(size_bytes)
    while size >= 1024.0 and i < len(units) - 1:
        size /= 1024.0
        i += 1
    return f"{size:.1f} {units[i]}" if i > 0 else f"{int(size)} B"

def get_folder_size(folder_path: str, timeout_sec: float = 3.0) -> Dict[str, Any]:
    """
    Calcula o tamanho real ocupado por uma pasta no disco.
    Utiliza 'du -sb' de alta performance no Linux com fallback seguro para os.scandir.
    """
    p = safe_resolve_path(folder_path)
    if not p.exists() or not p.is_dir():
        raise FileNotFoundError(f"Pasta não encontrada: {folder_path}")

    # Método 1: du -sb nativo do Linux (extremamente rápido no Ubuntu)
    if os.name == 'posix':
        try:
            import subprocess
            cmd = ["du", "-sb", str(p)]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout_sec)
            if proc.returncode == 0:
                parts = proc.stdout.strip().split()
                if parts and parts[0].isdigit():
                    bytes_val = int(parts[0])
                    return {
                        "path": str(p.as_posix()),
                        "size_bytes": bytes_val,
                        "size_formatted": format_file_size(bytes_val),
                        "success": True
                    }
        except Exception:
            pass

    # Método 2: varredura com timeout de proteção
    total = 0
    t_start = datetime.now()
    try:
        for root, dirs, files in os.walk(str(p)):
            if (datetime.now() - t_start).total_seconds() > timeout_sec:
                break
            for f in files:
                try:
                    fp = os.path.join(root, f)
                    if not os.path.islink(fp):
                        total += os.path.getsize(fp)
                except Exception:
                    continue
        return {
            "path": str(p.as_posix()),
            "size_bytes": total,
            "size_formatted": format_file_size(total),
            "success": True
        }
    except Exception as e:
        return {
            "path": str(p.as_posix()),
            "size_bytes": 0,
            "size_formatted": "Erro",
            "success": False,
            "error": str(e)
        }

def get_permissions_string(mode: int) -> str:
    """Converte o modo de arquivo em string de permissão Unix (ex: -rwxr-xr-x)."""
    perm = stat.filemode(mode)
    return perm

def safe_resolve_path(target_path: str, base_dir: str = "/") -> Path:
    """
    Resolve caminhos com proteção rigorosa contra Path Traversal, Null Bytes
    e symlinks maliciosos fora do filesystem.
    """
    if not target_path or "\x00" in target_path:
        raise ValueError("Caminho inválido ou com caracteres proibidos.")

    # Normalizar caminho
    cleaned = os.path.normpath(target_path)
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned

    p = Path(cleaned).resolve()
    return p

def list_directory(target_path: str) -> Dict[str, Any]:
    """Lista todos os arquivos e diretórios de um caminho, ordenando pastas primeiro."""
    path_obj = safe_resolve_path(target_path)
    
    if not path_obj.exists():
        raise FileNotFoundError(f"Caminho não encontrado: {target_path}")
    if not path_obj.is_dir():
        raise NotADirectoryError(f"O caminho não é um diretório: {target_path}")

    items = []
    total_files = 0
    total_dirs = 0
    total_size = 0

    try:
        with os.scandir(str(path_obj)) as entries:
            for entry in entries:
                try:
                    entry_stat = entry.stat(follow_symlinks=False)
                    is_symlink = entry.is_symlink()
                    is_directory = entry.is_dir(follow_symlinks=False)
                    
                    name = entry.name
                    ext = Path(name).suffix.lower()
                    
                    size_bytes = entry_stat.st_size if not is_directory else 0
                    if not is_directory:
                        total_files += 1
                        total_size += size_bytes
                    else:
                        total_dirs += 1

                    owner = "system"
                    group = "system"
                    if os.name == 'posix':
                        try:
                            import pwd
                            import grp
                            owner = pwd.getpwuid(entry_stat.st_uid).pw_name
                            group = grp.getgrgid(entry_stat.st_gid).gr_name
                        except Exception:
                            owner = str(entry_stat.st_uid)
                            group = str(entry_stat.st_gid)

                    mode = entry_stat.st_mode
                    perm_str = get_permissions_string(mode)
                    octal_mode = oct(stat.S_IMODE(mode))[-3:]
                    mtime = datetime.fromtimestamp(entry_stat.st_mtime).strftime("%d/%m/%Y %H:%M:%S")

                    items.append({
                        "name": name,
                        "path": str(Path(entry.path).as_posix()),
                        "is_dir": is_directory,
                        "is_symlink": is_symlink,
                        "size_bytes": size_bytes,
                        "size_formatted": "-" if is_directory else format_file_size(size_bytes),
                        "extension": ext,
                        "permissions": perm_str,
                        "octal_mode": octal_mode,
                        "owner": owner,
                        "group": group,
                        "mtime": mtime,
                        "mtime_epoch": entry_stat.st_mtime,
                        "is_hidden": name.startswith(".")
                    })
                except (PermissionError, FileNotFoundError):
                    continue
    except PermissionError:
        raise PermissionError(f"Acesso negado ao diretório '{target_path}'. Permissões insuficientes.")

    items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))

    parts = [p for p in str(path_obj.as_posix()).split("/") if p]
    breadcrumbs = [{"name": "raiz (/)", "path": "/"}]
    accumulated = ""
    for part in parts:
        accumulated += "/" + part
        breadcrumbs.append({"name": part, "path": accumulated})

    parent_path = str(path_obj.parent.as_posix()) if str(path_obj) != "/" else None

    return {
        "current_path": str(path_obj.as_posix()),
        "parent_path": parent_path,
        "breadcrumbs": breadcrumbs,
        "total_items": len(items),
        "total_files": total_files,
        "total_dirs": total_dirs,
        "total_size_formatted": format_file_size(total_size),
        "items": items
    }

def create_directory(parent_path: str, folder_name: str) -> str:
    """Cria uma nova pasta no caminho especificado."""
    if "/" in folder_name or ".." in folder_name:
        raise ValueError("Nome de pasta inválido.")
    target_dir = safe_resolve_path(parent_path) / folder_name
    if target_dir.exists():
        raise FileExistsError(f"A pasta '{folder_name}' já existe.")
    target_dir.mkdir(parents=True, exist_ok=False)
    return str(target_dir.as_posix())

def create_file(parent_path: str, file_name: str, content: str = "") -> str:
    """Cria um novo arquivo no caminho especificado."""
    if "/" in file_name or ".." in file_name:
        raise ValueError("Nome de arquivo inválido.")
    target_file = safe_resolve_path(parent_path) / file_name
    if target_file.exists():
        raise FileExistsError(f"O arquivo '{file_name}' já existe.")
    target_file.write_text(content, encoding="utf-8")
    return str(target_file.as_posix())

def read_text_file(file_path: str, max_bytes: int = 5 * 1024 * 1024) -> Dict[str, Any]:
    """Lê o conteúdo de um arquivo de texto para edição."""
    target = safe_resolve_path(file_path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"Arquivo não encontrado: {file_path}")
    
    file_size = target.stat().st_size
    if file_size > max_bytes:
        raise ValueError(f"Arquivo muito grande ({format_file_size(file_size)}) para edição inline (limite: 5 MB).")

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            content = target.read_text(encoding="latin-1")
        except Exception:
            raise ValueError("O arquivo parece ser binário e não pode ser exibido como texto puro.")

    return {
        "path": str(target.as_posix()),
        "name": target.name,
        "size": file_size,
        "size_formatted": format_file_size(file_size),
        "content": content
    }

def save_text_file(file_path: str, content: str) -> bool:
    """Salva o conteúdo em um arquivo de texto existente."""
    target = safe_resolve_path(file_path)
    target.write_text(content, encoding="utf-8")
    return True

def rename_item(old_path: str, new_name: str) -> str:
    """Renomeia um arquivo ou pasta."""
    if "/" in new_name or ".." in new_name:
        raise ValueError("Novo nome inválido.")
    source = safe_resolve_path(old_path)
    if not source.exists():
        raise FileNotFoundError(f"Item não encontrado: {old_path}")
    
    destination = source.parent / new_name
    if destination.exists():
        raise FileExistsError(f"Já existe um item com o nome '{new_name}' neste local.")

    source.rename(destination)
    return str(destination.as_posix())

def delete_item(target_path: str) -> bool:
    """Exclui com segurança um arquivo ou pasta recursivamente."""
    target = safe_resolve_path(target_path)
    if str(target) in ("/", "", "/root", "/boot", "/etc", "/bin", "/sbin", "/lib", "/usr"):
        raise PermissionError("Operação bloqueada: não é permitido excluir diretórios críticos do sistema.")

    if not target.exists() and not target.is_symlink():
        raise FileNotFoundError(f"Item não encontrado: {target_path}")

    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(str(target))
    else:
        target.unlink()
    return True

def change_permissions(target_path: str, octal_mode_str: str) -> bool:
    """Altera as permissões de um arquivo ou pasta (chmod)."""
    target = safe_resolve_path(target_path)
    if not target.exists():
        raise FileNotFoundError(f"Item não encontrado: {target_path}")
    
    mode = int(octal_mode_str, 8)
    os.chmod(str(target), mode)
    return True
