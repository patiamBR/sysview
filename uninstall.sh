#!/usr/bin/env bash
# Remove o serviço SysView. Uso: sudo bash uninstall.sh  (APAGAR_ARQUIVOS=1 para apagar /opt/sysview também)
set -e
[ "$EUID" -eq 0 ] || { echo "Execute como root: sudo bash uninstall.sh"; exit 1; }
DIR=$(systemctl show -p WorkingDirectory --value sysview 2>/dev/null || true)
systemctl disable --now sysview 2>/dev/null || true
rm -f /etc/systemd/system/sysview.service /etc/sudoers.d/sysview /usr/local/bin/sysview-drop-caches
rm -rf /etc/sysview
systemctl daemon-reload
if [ -n "${APAGAR_ARQUIVOS:-}" ] && [ -n "$DIR" ] && [ "$DIR" != "/" ]; then rm -rf "$DIR"; echo "Pasta $DIR apagada."
else echo "Serviço removido. Arquivos e dados mantidos em: ${DIR:-/opt/sysview}"; fi
