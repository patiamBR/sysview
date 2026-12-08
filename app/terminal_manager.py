import os
import sys
import time
import pty
import fcntl
import termios
import struct
import asyncio
import signal
import shutil
from typing import Dict, Optional, Tuple
from fastapi import WebSocket, WebSocketDisconnect

class TerminalSession:
    def __init__(self, session_id: str, username: str, cols: int = 80, rows: int = 24, timezone: Optional[str] = None):
        self.session_id = session_id
        self.username = username
        self.cols = cols
        self.rows = rows
        self.timezone = timezone or "America/Manaus"
        self.master_fd: Optional[int] = None
        self.pid: Optional[int] = None
        self.websocket: Optional[WebSocket] = None
        self.last_activity: float = time.time()
        self.timeout_seconds: int = 1800  # 30 minutos de inatividade máxima
        self.loop = asyncio.get_event_loop()

    def touch(self):
        """Atualiza o timestamp da última atividade da sessão do terminal."""
        self.last_activity = time.time()

    def is_idle_timeout(self) -> bool:
        """Verifica se a sessão ultrapassou o tempo limite de inatividade."""
        return (time.time() - self.last_activity) > self.timeout_seconds

    def start(self):
        """Inicia um PTY real executando como o usuário autenticado."""
        # Cria o par PTY master/slave
        master_fd, slave_fd = pty.openpty()
        self.master_fd = master_fd

        # Ajusta o tamanho inicial do terminal
        self.resize(self.cols, self.rows)

        # Verificar se tmux está disponível para persistência de sessão
        has_tmux = shutil.which("tmux") is not None
        tmux_session_name = f"sysview_{self.username}_{self.session_id}"

        pid = os.fork()
        if pid == 0:
            # PROCESSO FILHO
            os.close(master_fd)
            os.setsid()

            # Conectar slave_fd ao stdin, stdout e stderr
            for fd in (0, 1, 2):
                os.dup2(slave_fd, fd)
            if slave_fd > 2:
                os.close(slave_fd)

            # Definir variáveis de ambiente adequadas para terminal rico em cores
            env = os.environ.copy()
            env["TERM"] = "xterm-256color"
            env["COLORTERM"] = "truecolor"
            env["LANG"] = "pt_BR.UTF-8" if "pt_BR.UTF-8" in os.popen("locale -a").read() else "en_US.UTF-8"
            env["TZ"] = self.timezone

            # SEGURANÇA CRÍTICA:
            # Executa com su -l para carregar todo o ambiente do usuário autenticado
            # Exporta TZ explicitamente no shell_cmd para garantir que su -l herde o fuso horário local do dispositivo cliente
            if has_tmux:
                shell_cmd = (
                    f"export TZ='{self.timezone}'; "
                    f"tmux set-environment -g TZ '{self.timezone}' 2>/dev/null; "
                    f"tmux -u new-session -A -s '{tmux_session_name}' \\; "
                    f"set-option -ga terminal-overrides ',xterm*:smcup@:rmcup@' \\; "
                    f"set-option -g history-limit 10000 \\; "
                    f"set-option -g status-style 'bg=#181b1e,fg=#d5d8dc' \\; "
                    f"set-option -g status-left '#[bg=#3f837b,fg=#e6e8ea,bold] SYSVIEW #[bg=#22262a,fg=#d5d8dc] #S #[bg=default,fg=default] ' \\; "
                    f"set-option -g status-right '#[fg=#8a919b]%d/%m #[fg=#c9ced6,bold]%H:%M #[bg=#3f837b,fg=#e6e8ea,bold] {self.username} #[default]' \\; "
                    f"set-window-option -g window-status-current-style 'bg=#336b65,fg=#e6e8ea,bold' \\; "
                    f"set-window-option -g window-status-style 'bg=#181b1e,fg=#8e959d'"
                )
            else:
                shell_cmd = f"export TZ='{self.timezone}'; exec bash -l"

            # Executar comando sob o usuário logado
            args = ["/bin/su", "-l", self.username, "-c", shell_cmd]
            os.execvpe(args[0], args, env)
            sys.exit(1)
        else:
            # PROCESSO PAI
            os.close(slave_fd)
            self.pid = pid

            # Configurar master_fd como não-bloqueante
            fl = fcntl.fcntl(self.master_fd, fcntl.F_GETFL)
            fcntl.fcntl(self.master_fd, fcntl.F_SETFL, fl | os.O_NONBLOCK)

    def resize(self, cols: int, rows: int):
        """Redimensiona o PTY enviando ioctl TIOCSWINSZ para notificar o sistema operacional."""
        self.cols = max(10, min(cols, 300))
        self.rows = max(5, min(rows, 150))
        if self.master_fd:
            winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
            try:
                fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, winsize)
            except Exception:
                pass

    def write(self, data: str):
        """Escreve dados de entrada (digitação do usuário) no PTY."""
        self.touch()
        if self.master_fd:
            try:
                os.write(self.master_fd, data.encode("utf-8", errors="ignore"))
            except Exception:
                pass

    def kill(self):
        """Finaliza a sessão e libera descritores."""
        if self.master_fd:
            try:
                self.loop.remove_reader(self.master_fd)
            except Exception:
                pass
            try:
                os.close(self.master_fd)
            except Exception:
                pass
            self.master_fd = None

        if self.pid:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except Exception:
                pass
            self.pid = None


class TerminalManager:
    """Gerencia múltiplas sessões de terminal ativas."""
    def __init__(self):
        self.sessions: Dict[str, TerminalSession] = {}

    def get_or_create(self, session_id: str, username: str, cols: int = 80, rows: int = 24, timezone: Optional[str] = None) -> TerminalSession:
        key = f"{username}_{session_id}"
        if key not in self.sessions or self.sessions[key].master_fd is None:
            session = TerminalSession(session_id, username, cols, rows, timezone=timezone)
            session.start()
            self.sessions[key] = session
        return self.sessions[key]

    def remove(self, session_id: str, username: str):
        key = f"{username}_{session_id}"
        if key in self.sessions:
            self.sessions[key].kill()
            del self.sessions[key]

terminal_manager = TerminalManager()
