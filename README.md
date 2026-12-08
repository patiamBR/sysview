# SysView

Painel web leve para administrar um servidor Linux pelo navegador (e pelo celular, como app PWA).

*Lightweight web panel to manage a Linux server from the browser. English summary at the end.*

## O que tem
- **Dashboard em tempo real**: CPU por núcleo, RAM, swap, discos, rede, temperatura e processos que mais consomem
- **Terminal** no navegador (sessões persistentes com tmux)
- **Gerenciador de arquivos**: navegar, enviar, baixar (pastas viram .zip), editar, renomear, permissões
- **Docker**: listar, iniciar, parar, reiniciar e ver logs de containers
- **Serviços systemd**: status, iniciar/parar/reiniciar e logs
- **Serviços & APIs**: visão única de containers, serviços e verificações HTTP com uptime, CPU e RAM
- **Alertas**: CPU, RAM, disco, carga, queda/volta de serviços, logins — por WhatsApp (Evolution API), Telegram ou webhook
- **Backups**: local (.tar.gz) e agendado no Google Drive
- **Segurança**: login com usuário/senha do Linux (PAM), **2FA obrigatório**, bloqueio por tentativas, auditoria, timeout por inatividade

## Instalação (Ubuntu 22.04+ / Debian 12+)

```bash
git clone https://github.com/patiamBR/sysview.git
cd sysview
sudo bash install.sh
```

O instalador pergunta o usuário Linux que vai rodar o painel, a porta (padrão 8000) e se o painel pode usar `sudo` para ações administrativas. Depois acesse `http://IP-DO-SERVIDOR:8000`, entre com **o usuário escolhido e a senha Linux dele** e configure o 2FA (Google Authenticator, Authy, etc.).

Sem perguntas:
```bash
SYSVIEW_USER=fulano SYSVIEW_PORT=8000 NON_INTERACTIVE=1 sudo -E bash install.sh
```

| Comando | Para quê |
|---|---|
| `sudo systemctl restart sysview` | aplicar mudanças na configuração |
| `sudo journalctl -u sysview -f` | ver logs |
| `git pull && sudo bash install.sh` | atualizar (dados e configuração são mantidos) |
| `sudo bash uninstall.sh` | remover o serviço (`APAGAR_ARQUIVOS=1` apaga a pasta também) |

## Configuração
Tudo fica em `/etc/sysview/sysview.env` (reinicie o serviço depois de editar).

| Variável | Descrição |
|---|---|
| `SYSVIEW_PORT` | porta do painel |
| `SYSVIEW_HEALTH_CHECKS` | verificações HTTP: `Minha API\|http://127.0.0.1:3000/health,Site\|https://exemplo.com` |
| `SYSVIEW_BACKUP_PATHS` | pastas/arquivos extras no backup local: `/etc/nginx,/srv/app/.env` |
| `SYSVIEW_TRUSTED_ORIGINS` | domínios extras de acesso (proxy reverso, Tailscale MagicDNS): `painel.exemplo.com` |
| `SYSVIEW_SESSION_HOURS` | duração da sessão (padrão 24) |
| `SYSVIEW_GOOGLE_EMAILS` / `SYSVIEW_FIREBASE_*` | login com Google (opcional, veja abaixo) |
| `SYSVIEW_GDRIVE_CLIENT_ID` / `SYSVIEW_GDRIVE_CLIENT_SECRET` | backup no Google Drive (opcional) |

### WhatsApp (opcional)
Precisa de uma [Evolution API](https://github.com/EvolutionAPI/evolution-api) rodando. No painel, abra **Alertas** e preencha URL, API key, instância e o número que vai receber os avisos.

### Backup no Google Drive (opcional)
1. No [Google Cloud Console](https://console.cloud.google.com/) crie um projeto, ative a **Google Drive API** e crie uma credencial **OAuth (Aplicativo da Web)**.
2. Em *URIs de redirecionamento autorizados* coloque o endereço do painel (ex.: `https://painel.exemplo.com/`).
3. Coloque o Client ID e o Client Secret no `sysview.env` (ou na própria tela de backup) e clique em conectar.

### Login com Google (opcional)
Crie um projeto no [Firebase](https://console.firebase.google.com/), ative *Authentication → Google*, adicione o domínio do painel em *domínios autorizados* e preencha `SYSVIEW_FIREBASE_PROJECT_ID`, `SYSVIEW_FIREBASE_API_KEY`, `SYSVIEW_FIREBASE_APP_ID` e `SYSVIEW_GOOGLE_EMAILS` (só esses e-mails entram).

## Segurança — leia antes de usar
- O SysView dá **acesso total ao servidor** (terminal e arquivos). **Não exponha a porta direto na internet.** Use VPN (Tailscale, WireGuard) ou um proxy reverso com HTTPS (Caddy, Nginx).
- Com a opção sudo, o usuário do painel pode iniciar/parar/reiniciar qualquer serviço, limpar logs/cache e reiniciar o servidor sem senha (regras em `/etc/sudoers.d/sysview`).
- Encontrou uma falha? Abra uma *issue* sem detalhes sensíveis pedindo contato.

## Desenvolvimento
Backend em Python (FastAPI + psutil), frontend em HTML/JS puro com Tailwind pré-compilado.
Se mudar classes CSS no HTML/JS, gere o CSS de novo com `tools/build-css.sh` (precisa de Node.js).

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
./venv/bin/uvicorn app.main:app --port 8000
```

---

## English
SysView is a self-hosted web panel for Linux servers: live metrics, web terminal, file manager, Docker and systemd control, alerts (WhatsApp/Telegram/webhook), local and Google Drive backups, PAM login with mandatory 2FA. The UI is in Portuguese.

Install on Ubuntu/Debian: `git clone https://github.com/patiamBR/sysview.git && cd sysview && sudo bash install.sh`, then open `http://SERVER-IP:8000` and log in with the Linux user chosen during install. Configuration lives in `/etc/sysview/sysview.env`. Do not expose it directly to the internet: use a VPN or an HTTPS reverse proxy.

## Licença / License
[MIT](LICENSE)
