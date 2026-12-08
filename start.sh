#!/usr/bin/env bash
# Roda o SysView em primeiro plano (teste), sem systemd. Precisa do install.sh já executado.
cd "$(dirname "$0")"
[ -f /etc/sysview/sysview.env ] && set -a && . /etc/sysview/sysview.env && set +a
exec ./venv/bin/python3 -m uvicorn app.main:app --host 0.0.0.0 --port "${SYSVIEW_PORT:-8000}"
