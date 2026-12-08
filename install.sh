#!/usr/bin/env bash
# ==============================================================================
# SysView - instalador para Ubuntu/Debian
# Uso:  sudo bash install.sh
# Variáveis opcionais (para instalar sem perguntas):
#   SYSVIEW_USER=fulano SYSVIEW_PORT=8000 SYSVIEW_DIR=/opt/sysview \
#   SYSVIEW_SUDO=sim SYSVIEW_GOOGLE_EMAILS="voce@gmail.com" NON_INTERACTIVE=1 sudo -E bash install.sh
# ==============================================================================
set -euo pipefail

G='\033[0;32m'; B='\033[0;34m'; Y='\033[1;33m'; R='\033[0;31m'; C='\033[0;36m'; N='\033[0m'
say()  { echo -e "${B}$*${N}"; }
warn() { echo -e "${Y}$*${N}"; }
die()  { echo -e "${R}[ERRO] $*${N}"; exit 1; }

[ "$EUID" -eq 0 ] || die "Execute como root: sudo bash install.sh"
command -v apt-get >/dev/null || die "Este instalador é para Ubuntu/Debian (apt-get)."

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${SYSVIEW_DIR:-/opt/sysview}"
SV_USER="${SYSVIEW_USER:-${SUDO_USER:-}}"
PORT="${SYSVIEW_PORT:-8000}"
GIVE_SUDO="${SYSVIEW_SUDO:-sim}"
GOOGLE_EMAILS="${SYSVIEW_GOOGLE_EMAILS:-}"

ask() { # ask VAR "pergunta"
    local __v="$1" __q="$2" __a
    if [ -t 0 ] && [ -z "${NON_INTERACTIVE:-}" ]; then
        read -r -p "$__q [${!__v}]: " __a || true
        [ -n "$__a" ] && printf -v "$__v" '%s' "$__a"
    fi
    return 0
}

echo -e "${C}>>> Instalação do SysView <<<${N}\n"
ask SV_USER    "Usuário Linux que vai rodar o SysView (é com ele que você faz login no painel)"
ask PORT       "Porta do painel"
ask INSTALL_DIR "Pasta de instalação"
ask GIVE_SUDO  "Permitir que o painel reinicie serviços, limpe cache e reinicie o servidor? (sim/nao)"
ask GOOGLE_EMAILS "E-mails Google liberados para login com Google (vazio = desligado)"

[ -n "$SV_USER" ] || die "Informe o usuário (SYSVIEW_USER)."
[ "$SV_USER" != "root" ] || warn "Rodar como root funciona, mas o recomendado é um usuário comum."
id "$SV_USER" >/dev/null 2>&1 || die "Usuário '$SV_USER' não existe. Crie com: sudo adduser $SV_USER"
[[ "$PORT" =~ ^[0-9]+$ ]] || die "Porta inválida: $PORT"

say "[1/6] Instalando dependências do sistema..."
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    python3 python3-venv python3-pip python3-dev libpam0g-dev build-essential \
    lm-sensors tmux curl rsync >/dev/null
modprobe coretemp 2>/dev/null || true
modprobe k10temp 2>/dev/null || true

say "[2/6] Copiando arquivos para $INSTALL_DIR..."
mkdir -p "$INSTALL_DIR"
if [ "$SRC_DIR" != "$INSTALL_DIR" ]; then
    # Não sobrescreve data/ (banco de segurança, alertas) nem a chave secreta numa reinstalação
    rsync -a --delete --exclude venv --exclude data --exclude backups --exclude .secret_key \
        "$SRC_DIR"/ "$INSTALL_DIR"/
fi
mkdir -p "$INSTALL_DIR/data" "$INSTALL_DIR/backups"
chown -R "$SV_USER":"$SV_USER" "$INSTALL_DIR"
chmod 700 "$INSTALL_DIR/data"

say "[3/6] Criando ambiente Python..."
sudo -u "$SV_USER" python3 -m venv "$INSTALL_DIR/venv"
sudo -u "$SV_USER" "$INSTALL_DIR/venv/bin/pip" install -q --upgrade pip
sudo -u "$SV_USER" "$INSTALL_DIR/venv/bin/pip" install -q -r "$INSTALL_DIR/requirements.txt"

say "[4/6] Permissões..."
if getent group docker >/dev/null; then
    usermod -aG docker "$SV_USER" && echo "  • $SV_USER adicionado ao grupo docker (aba Docker)"
fi
SUDOERS=/etc/sudoers.d/sysview
if [[ "$GIVE_SUDO" =~ ^(s|sim|y|yes)$ ]]; then
    cat > /usr/local/bin/sysview-drop-caches <<'EOF'
#!/bin/sh
sync && echo 3 > /proc/sys/vm/drop_caches
EOF
    chmod 755 /usr/local/bin/sysview-drop-caches
    SYSTEMCTL="$(command -v systemctl)"; SHUTDOWN="$(command -v shutdown)"
    JOURNALCTL="$(command -v journalctl)"; APTGET="$(command -v apt-get)"
    cat > "$SUDOERS.tmp" <<EOF
# SysView: ações do painel sem senha (gerado por install.sh)
$SV_USER ALL=(root) NOPASSWD: /usr/local/bin/sysview-drop-caches
$SV_USER ALL=(root) NOPASSWD: $SHUTDOWN -r +1 *
$SV_USER ALL=(root) NOPASSWD: $SYSTEMCTL start *, $SYSTEMCTL stop *, $SYSTEMCTL restart *, $SYSTEMCTL reload *
$SV_USER ALL=(root) NOPASSWD: $JOURNALCTL --vacuum-time=3d, $APTGET clean
EOF
    visudo -cf "$SUDOERS.tmp" >/dev/null || die "Arquivo sudoers inválido."
    install -m 440 "$SUDOERS.tmp" "$SUDOERS"; rm -f "$SUDOERS.tmp"
    echo "  • Regras sudo em $SUDOERS"
else
    rm -f "$SUDOERS"
    echo "  • Sem sudo: botões de reiniciar serviço/servidor e limpar cache vão dar erro de permissão."
fi

say "[5/6] Serviço systemd..."
mkdir -p /etc/sysview
if [ -f /etc/sysview/sysview.env ]; then
    echo "  • Mantendo /etc/sysview/sysview.env existente (porta: $(grep ^SYSVIEW_PORT= /etc/sysview/sysview.env | cut -d= -f2))"
    PORT=$(grep ^SYSVIEW_PORT= /etc/sysview/sysview.env | cut -d= -f2)
else
cat > /etc/sysview/sysview.env <<EOF
SYSVIEW_PORT=$PORT
SYSVIEW_HOST=0.0.0.0
SYSVIEW_ROOT_DIR=/
SYSVIEW_SESSION_HOURS=24
SYSVIEW_GOOGLE_EMAILS=$GOOGLE_EMAILS
SYSVIEW_GOOGLE_USER=$SV_USER
# --- Opcionais (veja o README) ---
# Verificações HTTP na aba Serviços:   Nome|URL separados por vírgula
SYSVIEW_HEALTH_CHECKS=
# Pastas/arquivos extras no backup local
SYSVIEW_BACKUP_PATHS=
# Domínios/IPs extras de onde o painel é acessado (proxy, Tailscale MagicDNS)
SYSVIEW_TRUSTED_ORIGINS=
# Login com Google (Firebase Authentication do seu projeto)
SYSVIEW_FIREBASE_PROJECT_ID=
SYSVIEW_FIREBASE_API_KEY=
SYSVIEW_FIREBASE_APP_ID=
# Backup no Google Drive (OAuth do seu projeto no Google Cloud)
SYSVIEW_GDRIVE_CLIENT_ID=
SYSVIEW_GDRIVE_CLIENT_SECRET=
EOF
fi
chmod 640 /etc/sysview/sysview.env; chown root:"$SV_USER" /etc/sysview/sysview.env

cat > /etc/systemd/system/sysview.service <<EOF
[Unit]
Description=SysView - painel do servidor
After=network.target

[Service]
Type=simple
User=$SV_USER
Group=$SV_USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=/etc/sysview/sysview.env
ExecStart=$INSTALL_DIR/venv/bin/python3 -m uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now sysview >/dev/null 2>&1
systemctl restart sysview

say "[6/6] Firewall..."
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
    ufw allow "$PORT"/tcp >/dev/null && echo "  • Porta $PORT liberada no UFW"
else
    echo "  • UFW inativo, nada a fazer"
fi

sleep 2
IP=$(hostname -I | awk '{print $1}')
if curl -fs -o /dev/null "http://127.0.0.1:$PORT/"; then
    echo -e "\n${G}✔ SysView instalado e rodando.${N}"
else
    warn "\nO serviço não respondeu ainda. Veja: sudo journalctl -u sysview -n 50"
fi
echo -e "   Acesse: ${C}http://$IP:$PORT${N}"
echo -e "   Login:  usuário ${G}$SV_USER${N} e a senha Linux dele (o 2FA é configurado no primeiro acesso)"
echo -e "   Configuração: /etc/sysview/sysview.env  |  Logs: sudo journalctl -u sysview -f\n"
