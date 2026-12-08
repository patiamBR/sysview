/**
 * SysView Linux Server Manager - Main Frontend Controller (With 2FA & Security)
 */

class App {
    constructor() {
        this.token = localStorage.getItem('sysview_token') || null;
        this.user = null;
        this.socket = null;
        this.currentTab = 'dashboard';
        this.systemOverview = null;
        this.reconnectTimer = null;
        
        // Estado do fluxo 2FA no login
        this.temp2faToken = null;

        // Estado de alertas, PWA e logs
        this.lastAlerts = {};
        this.notificationsEnabled = localStorage.getItem('sysview_notify') === 'true';
        this.activeContainerLogId = null;
        this.activeContainerLogName = null;
        this.activeServiceLogName = null;
        this.allServicesCache = [];
    }

    async init() {
        // Aba em segundo plano: fecha o fluxo de métricas (poupa servidor e bateria); volta ao reabrir.
        document.addEventListener('visibilitychange', () => {
            if (document.hidden) {
                clearTimeout(this.reconnectTimer);
                if (this.socket) {
                    const s = this.socket;
                    this.socket = null;
                    s.onclose = null;
                    s.close();
                    this.wsPausedHidden = true;
                }
            } else if (this.wsPausedHidden && this.token) {
                this.wsPausedHidden = false;
                this.connectWebSocket();
            }
        });
        this.initPwa();
        this.initDeviceClock();
        window.fileManager.init();
        window.terminalController.init();

        // Verificar se retornou de autorização OAuth do Google Drive (código na URL)
        const urlParams = new URLSearchParams(window.location.search);
        const gdriveCode = urlParams.get('code');
        if (gdriveCode && this.token) {
            window.history.replaceState({}, document.title, window.location.pathname);
            await this.exchangeGDriveCode(gdriveCode, window.location.origin + '/');
        }

        if (this.token) {
            try {
                const res = await fetch('/api/auth/me', {
                    headers: { 'Authorization': `Bearer ${this.token}` }
                });
                if (res.ok) {
                    this.user = await res.json();
                    this.showDashboard();
                    return;
                }
            } catch (e) {
                console.error(e);
            }
        }

        this.showLogin();
    }

    showLogin() {
        document.getElementById('loginView').classList.remove('hidden');
        document.getElementById('mainView').classList.add('hidden');
        
        // Reset formulários
        document.getElementById('loginCredentialsStep')?.classList.remove('hidden');
        document.getElementById('login2faStep')?.classList.add('hidden');
        document.getElementById('login2faSetupStep')?.classList.add('hidden');
        this.temp2faToken = null;
        this.pendingSetupSecret = null;

        if (this.socket) {
            this.socket.close();
            this.socket = null;
        }
    }

    async showDashboard() {
        document.getElementById('loginView').classList.add('hidden');
        document.getElementById('mainView').classList.remove('hidden');

        if (this.user) {
            const el = document.getElementById('userDisplayName');
            if (el) el.innerText = this.user.username;
            const badge = document.getElementById('userRoleBadge');
            if (badge) {
                if (this.user.is_root) {
                    badge.innerText = 'ROOT';
                    badge.className = 'px-1.5 py-0.5 text-[9px] font-bold rounded bg-red-950 text-red-400 border border-red-800';
                } else if (this.user.is_sudoer) {
                    badge.innerText = 'SUDO';
                    badge.className = 'px-1.5 py-0.5 text-[9px] font-bold rounded bg-amber-950 text-amber-400 border border-amber-800';
                } else {
                    badge.innerText = 'USER';
                    badge.className = 'px-1.5 py-0.5 text-[9px] font-bold rounded bg-slate-800 text-slate-300 border border-slate-700';
                }
            }
        }

        await this.loadOverview();
        window.systemCharts.init();
        this.connectWebSocket();
        this.switchTab('dashboard');
    }

    async login(username, password) {
        try {
            this.showLoading(true);
            const res = await fetch('/api/auth/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password })
            });

            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Falha na autenticação.');

            // Checar se exige código 2FA
            if (data.require_2fa) {
                this.temp2faToken = data.temp_token;
                document.getElementById('loginCredentialsStep').classList.add('hidden');
                document.getElementById('login2faStep').classList.remove('hidden');
                document.getElementById('login2faSetupStep').classList.add('hidden');
                document.getElementById('loginTotpCode').value = '';
                document.getElementById('loginTotpCode').focus();
                this.showToast('Autenticação primária correta. Digite o código 2FA.', 'info');
                return;
            }

            // Checar se exige configuração obrigatória de 2FA (primeiro acesso)
            if (data.require_2fa_setup) {
                this.temp2faToken = data.temp_token;
                this.pendingSetupSecret = data.setup.secret;
                document.getElementById('loginCredentialsStep').classList.add('hidden');
                document.getElementById('login2faStep').classList.add('hidden');
                document.getElementById('login2faSetupStep').classList.remove('hidden');
                document.getElementById('loginSetupQrImg').src = data.setup.qr_code_image;
                document.getElementById('loginSetupKey').innerText = data.setup.manual_entry_key;
                document.getElementById('loginSetupTotpCode').value = '';
                document.getElementById('loginSetupTotpCode').focus();
                this.showToast('2FA obrigatório: escaneie o QR Code e confirme com o código.', 'warning');
                return;
            }

            this.token = data.token;
            this.user = data.user;
            localStorage.setItem('sysview_token', this.token);

            this.showToast('Login efetuado com sucesso!', 'success');
            this.showDashboard();
        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async initFirebase() {
        if (window._firebaseInitialized) return;
        try {
            const res = await fetch('/api/auth/firebase/config');
            if (!res.ok) return;
            const config = await res.json();
            if (!config.enabled) return;  // login Google não configurado neste servidor
            const load = (src) => new Promise((ok, fail) => {
                const el = document.createElement('script'); el.src = src; el.onload = ok; el.onerror = fail;
                document.head.appendChild(el);
            });
            if (!window.firebase) {
                await load('https://www.gstatic.com/firebasejs/9.23.0/firebase-app-compat.js');
                await load('https://www.gstatic.com/firebasejs/9.23.0/firebase-auth-compat.js');
            }
            if (window.firebase && !firebase.apps.length) {
                firebase.initializeApp(config);
                window._firebaseInitialized = true;
                console.log('✔ Firebase App inicializado com sucesso');
            }
        } catch (e) {
            console.error('Erro ao inicializar Firebase:', e);
        }
    }

    async loginWithGoogleFirebase() {
        try {
            this.showLoading(true);
            await this.initFirebase();

            if (!window.firebase || !firebase.auth) {
                throw new Error('SDK do Firebase não foi carregado.');
            }

            const provider = new firebase.auth.GoogleAuthProvider();
            provider.addScope('https://www.googleapis.com/auth/drive.file');
            provider.setCustomParameters({ prompt: 'select_account' });

            // Executa popup de autenticação com o Google
            const result = await firebase.auth().signInWithPopup(provider);
            const idToken = await result.user.getIdToken();
            const credential = result.credential;

            // Envia o ID Token assinado ao backend do SysView para autenticar a sessão
            const res = await fetch('/api/auth/firebase/google', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id_token: idToken })
            });

            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Falha na autorização com Google.');

            this.token = data.token;
            this.user = data.user;
            localStorage.setItem('sysview_token', this.token);

            // Agora salva o Access Token do Google Drive com o token de autenticação emitido
            if (credential && credential.accessToken) {
                try {
                    await fetch('/api/maintenance/gdrive/config', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': `Bearer ${this.token}`
                        },
                        body: JSON.stringify({
                            access_token: credential.accessToken,
                            user_email: result.user.email,
                            enabled: true
                        })
                    });
                } catch (err) {
                    console.warn('Erro ao salvar token de backup no login:', err);
                }
            }

            this.showToast(data.message || 'Login com Google realizado com sucesso!', 'success');
            this.showDashboard();

        } catch (error) {
            console.error('Google Firebase Login error:', error);
            if (error.code === 'auth/popup-closed-by-user') {
                this.showToast('Login cancelado pelo usuário.', 'warning');
            } else {
                this.showToast(error.message || 'Falha ao autenticar com o Google.', 'error');
            }
        } finally {
            this.showLoading(false);
        }
    }

    async submit2faLogin(code) {
        if (!this.temp2faToken) return;

        try {
            this.showLoading(true);
            const res = await fetch('/api/auth/verify-2fa', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ temp_token: this.temp2faToken, code: code.trim() })
            });

            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Código 2FA incorreto.');

            this.token = data.token;
            this.user = data.user;
            localStorage.setItem('sysview_token', this.token);

            this.showToast('Autenticação 2FA confirmada com sucesso!', 'success');
            this.showDashboard();
        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async submit2faSetup(code) {
        if (!this.temp2faToken || !this.pendingSetupSecret) return;

        try {
            this.showLoading(true);
            const res = await fetch('/api/auth/setup-and-verify-2fa', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    temp_token: this.temp2faToken,
                    secret: this.pendingSetupSecret,
                    code: code.trim()
                })
            });

            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Código 2FA incorreto.');

            this.token = data.token;
            this.user = data.user;
            localStorage.setItem('sysview_token', this.token);

            this.showToast('2FA configurado e autenticado com sucesso!', 'success');
            this.showDashboard();
        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    cancel2faLogin() {
        this.showLogin();
    }

    async logout() {
        try {
            await fetch('/api/auth/logout', { method: 'POST' });
        } catch (e) {}
        
        this.token = null;
        this.user = null;
        localStorage.removeItem('sysview_token');
        if (this.socket) {
            this.socket.close();
            this.socket = null;
        }
        this.showLogin();
        this.showToast('Sessão encerrada com segurança.', 'info');
    }

    handleAuthError() {
        this.logout();
        this.showToast('Sessão expirada. Faça login novamente.', 'error');
    }

    async loadOverview() {
        try {
            const res = await fetch('/api/system/overview', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (res.ok) {
                this.systemOverview = await res.json();
                
                const hn = document.getElementById('serverHostname');
                if (hn) {
                    hn.innerText = this.systemOverview.hostname;
                    hn.style.color = '#e6e8eb';
                }
                const os = document.getElementById('serverOs');
                if (os) os.innerText = this.systemOverview.os;
                const kn = document.getElementById('serverKernel');
                if (kn) kn.innerText = `Kernel: ${this.systemOverview.kernel} (${this.systemOverview.arch})`;
                const up = document.getElementById('serverUptime');
                if (up) up.innerText = this.systemOverview.uptime;
                
                const ips = this.systemOverview.ips.map(i => `${i.interface}: ${i.ip}`).join(' | ');
                const ipEl = document.getElementById('serverIps');
                if (ipEl) ipEl.innerText = ips || '127.0.0.1';

                const cpuModelEl = document.getElementById('cpuModelDetail');
                if (cpuModelEl) cpuModelEl.innerText = this.systemOverview.cpu_model || 'CPU';

                const dk = this.systemOverview.docker;
                const dkEl = document.getElementById('dockerSummaryVal');
                if (dkEl) {
                    if (dk && dk.available) {
                        dkEl.innerText = `${dk.running} rodando (${dk.total} total)`;
                    } else {
                        dkEl.innerText = 'Inativo / Não instalado';
                    }
                }
            }
        } catch (e) {
            console.error('Erro ao carregar overview:', e);
        }
    }

    connectWebSocket() {
        if (this.socket) return;

        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${protocol}//${window.location.host}/ws/metrics?token=${this.token}`;

        this.socket = new WebSocket(wsUrl);

        this.socket.onopen = () => {
            const statusIndicator = document.getElementById('wsStatus');
            if (statusIndicator) {
                statusIndicator.className = 'w-2 h-2 rounded-full bg-emerald-500 shadow-sm shadow-emerald-500/50 animate-pulse';
                statusIndicator.title = 'Conectado em tempo real';
            }
        };

        this.socket.onmessage = (event) => {
            try {
                const telemetry = JSON.parse(event.data);
                this.handleTelemetry(telemetry);
            } catch (e) {
                console.error('Erro ao processar telemetria:', e);
            }
        };

        this.socket.onclose = () => {
            const statusIndicator = document.getElementById('wsStatus');
            if (statusIndicator) {
                statusIndicator.className = 'w-2 h-2 rounded-full bg-red-500';
                statusIndicator.title = 'Desconectado';
            }
            this.socket = null;
            if (this.token && !document.hidden) {
                clearTimeout(this.reconnectTimer);
                this.reconnectTimer = setTimeout(() => this.connectWebSocket(), 3000);
            }
        };
    }

    handleTelemetry(telemetry) {
        window.systemCharts.update(telemetry);

        const cpu = telemetry.cpu;
        if (cpu) {
            const cpEl = document.getElementById('cpuPercentVal');
            if (cpEl) cpEl.innerText = `${cpu.percent.toFixed(1)}%`;
            const cpBar = document.getElementById('cpuProgressBar');
            if (cpBar) cpBar.style.width = `${Math.min(100, cpu.percent)}%`;
            
            const cpCores = document.getElementById('cpuCoresCount');
            if (cpCores) cpCores.innerText = `${cpu.core_count_physical}C / ${cpu.core_count_logical}T`;
            
            const cpFreq = document.getElementById('cpuFreqVal');
            if (cpFreq) cpFreq.innerText = cpu.frequency.current ? `${(cpu.frequency.current / 1000).toFixed(2)} GHz` : 'N/A';
            
            const cpLoad = document.getElementById('cpuLoadAvg');
            if (cpLoad) cpLoad.innerText = `Load: ${cpu.load_average.join(', ')}`;

            const coresContainer = document.getElementById('cpuCoresMiniBars');
            if (coresContainer && cpu.cores) {
                coresContainer.innerHTML = cpu.cores.map((val, idx) => `
                    <div class="flex-1 flex flex-col items-center gap-0.5">
                        <div class="w-full bg-slate-800/80 rounded h-10 sm:h-12 flex items-end overflow-hidden p-0.5">
                            <div class="w-full rounded transition-all duration-300 ${val > 85 ? 'bg-red-500' : (val > 60 ? 'bg-amber-500' : 'bg-sky-400')}" 
                                 style="height: ${val}%"></div>
                        </div>
                        <span class="text-[8px] font-mono text-slate-500">C${idx}</span>
                    </div>
                `).join('');
            }
        }

        const mem = telemetry.memory;
        if (mem) {
            const ram = mem.ram;
            const swap = mem.swap;
            
            // 1. RAM (Totalmente Separado)
            const rp = document.getElementById('ramPercentVal');
            if (rp) rp.innerText = `${ram.percent.toFixed(1)}%`;
            const rBar = document.getElementById('ramProgressBar');
            if (rBar) rBar.style.width = `${Math.min(100, ram.percent)}%`;
            const rDet = document.getElementById('ramUsageDetails');
            if (rDet) rDet.innerText = `${ram.used_gb} GB / ${ram.total_gb} GB`;
            const rFree = document.getElementById('ramFreeDetails');
            if (rFree) rFree.innerText = `Livre: ${ram.free_gb} GB • Disp: ${ram.available_gb} GB`;

            // 2. SWAP (Totalmente Separado)
            const swEl = document.getElementById('swapPercentVal');
            if (swEl) swEl.innerText = `${swap.percent.toFixed(1)}%`;
            const swBar = document.getElementById('swapProgressBar');
            if (swBar) swBar.style.width = `${Math.min(100, swap.percent)}%`;
            const swDet = document.getElementById('swapUsageDetails');
            if (swDet) swDet.innerText = `${swap.used_mb} MB / ${swap.total_mb} MB`;
            const swStatus = document.getElementById('swapStatusBadge');
            if (swStatus) {
                // Cor só quando há algo a observar: < 10% é normal (neutro)
                if (swap.percent >= 50) {
                    swStatus.innerText = 'Uso alto (atenção)';
                    swStatus.className = 'text-[10px] text-red-400 font-mono font-bold';
                } else if (swap.percent >= 10) {
                    swStatus.innerText = 'Uso moderado';
                    swStatus.className = 'text-[10px] text-amber-400 font-mono';
                } else {
                    swStatus.innerText = swap.percent === 0 ? 'Sem uso' : 'Normal';
                    swStatus.className = 'text-[10px] text-slate-400 font-mono';
                }
            }

            // Detalhes extras
            const memExtra = document.getElementById('memExtraStats');
            if (memExtra) memExtra.innerText = `Cache: ${ram.cached_gb} GB • Buffers: ${ram.buffers_mb} MB`;
        }

        const disk = telemetry.disk;
        if (disk) {
            const readKb = (disk.io.read_bytes_per_sec / 1024).toFixed(0);
            const writeKb = (disk.io.write_bytes_per_sec / 1024).toFixed(0);
            const dIo = document.getElementById('diskIoSpeed');
            if (dIo) dIo.innerText = `R: ${readKb} KB/s | W: ${writeKb} KB/s`;

            const diskContainer = document.getElementById('diskPartitionsList');
            if (diskContainer && disk.partitions) {
                diskContainer.innerHTML = disk.partitions.map(part => {
                    const totalGb = (part.total / (1024 ** 3)).toFixed(1);
                    const usedGb = (part.used / (1024 ** 3)).toFixed(1);
                    const freeGb = (part.free / (1024 ** 3)).toFixed(1);
                    const barColor = part.percent > 90 ? 'bg-red-500' : (part.percent > 75 ? 'bg-amber-500' : 'bg-emerald-500');

                    return `
                        <div class="p-2.5 sm:p-3 rounded-xl bg-slate-900/60 border border-slate-800 flex flex-col gap-1.5">
                            <div class="flex items-center justify-between text-xs">
                                <div class="flex items-center gap-1.5 truncate">
                                    <span class="font-bold text-white font-mono text-xs sm:text-sm">${part.mountpoint}</span>
                                    <span class="text-slate-500 text-[10px]">(${part.fstype})</span>
                                </div>
                                <span class="font-mono text-slate-300 font-semibold text-xs">${part.percent}%</span>
                            </div>
                            <div class="w-full bg-slate-800 h-1.5 rounded-full overflow-hidden">
                                <div class="${barColor} h-full transition-all duration-300" style="width: ${part.percent}%"></div>
                            </div>
                            <div class="flex justify-between text-[10px] sm:text-[11px] text-slate-400 font-mono">
                                <span>U: ${usedGb} GB</span>
                                <span>L: ${freeGb} GB</span>
                                <span>Total: ${totalGb} GB</span>
                            </div>
                        </div>
                    `;
                }).join('');
            }
        }

        const temps = telemetry.temperatures;
        if (temps) {
            this.renderTemperatures(temps);
        }

        const net = telemetry.network;
        if (net) {
            const downSpeed = this.formatSpeed(net.download_bytes_per_sec);
            const upSpeed = this.formatSpeed(net.upload_bytes_per_sec);
            const nDown = document.getElementById('netDownVal');
            if (nDown) nDown.innerText = downSpeed;
            const nUp = document.getElementById('netUpVal');
            if (nUp) nUp.innerText = upSpeed;

            const ifaceContainer = document.getElementById('networkInterfacesList');
            if (ifaceContainer && net.interfaces) {
                ifaceContainer.innerHTML = net.interfaces.map(ifc => {
                    const rxMb = (ifc.bytes_recv / (1024 ** 2)).toFixed(1);
                    const txMb = (ifc.bytes_sent / (1024 ** 2)).toFixed(1);
                    return `
                        <div class="flex items-center justify-between p-2 rounded-lg bg-slate-900/40 border border-slate-800/80 text-xs">
                            <div class="flex items-center gap-2">
                                <span class="w-2 h-2 rounded-full ${ifc.is_up ? 'bg-emerald-400' : 'bg-slate-600'}"></span>
                                <span class="font-mono font-semibold text-white">${ifc.name}</span>
                            </div>
                            <div class="text-[11px] font-mono text-slate-400">
                                ⬇️ ${rxMb} MB | ⬆️ ${txMb} MB
                            </div>
                        </div>
                    `;
                }).join('');
            }
        }

        if (telemetry.docker) {
            const dkEl = document.getElementById('dockerSummaryVal');
            if (dkEl) dkEl.innerText = `${telemetry.docker.running} rodando (${telemetry.docker.total} total)`;
            const sBadge = document.getElementById('sidebarDockerBadge');
            if (sBadge) sBadge.innerText = telemetry.docker.running;
            const rBadge = document.getElementById('dockerRunningCountBadge');
            if (rBadge) rBadge.innerText = `${telemetry.docker.running} rodando`;
        }

        if (telemetry.top_processes) {
            this.renderDashboardTopProcesses(telemetry.top_processes);
        }

        this.checkSystemAlerts(telemetry);
    }

    renderDashboardTopProcesses(data) {
        if (!data) return;

        // Top 5 CPU
        const cpuListEl = document.getElementById('dashTopCpuList');
        if (cpuListEl && data.top_cpu) {
            cpuListEl.innerHTML = data.top_cpu.map(p => `
                <div class="flex items-center justify-between p-2 sm:p-2.5 rounded-lg bg-slate-900/60 border border-slate-800/80 text-xs hover:border-slate-700 transition-colors">
                    <div class="flex items-center gap-1.5 sm:gap-2 min-w-0 flex-1 mr-2">
                        <span class="font-mono text-[10px] text-slate-500 shrink-0">#${p.pid}</span>
                        <span class="font-mono font-bold text-white truncate text-xs" title="${p.name}">${p.name}</span>
                        <span class="text-[10px] text-slate-500 shrink-0 hidden sm:inline">(${p.user})</span>
                    </div>
                    <div class="flex items-center gap-1.5 shrink-0 font-mono">
                        <span class="px-1.5 py-0.5 rounded text-[10px] sm:text-[11px] font-bold bg-sky-950 text-sky-400 border border-sky-800 shrink-0">
                            CPU ${p.cpu.toFixed(1)}%
                        </span>
                        <span class="text-[10px] text-slate-400 shrink-0 hidden sm:inline">
                            RAM ${p.memory.toFixed(1)}%
                        </span>
                    </div>
                </div>
            `).join('');
        }

        // Top 5 Memória
        const memListEl = document.getElementById('dashTopMemList');
        if (memListEl && data.top_mem) {
            memListEl.innerHTML = data.top_mem.map(p => `
                <div class="flex items-center justify-between p-2 sm:p-2.5 rounded-lg bg-slate-900/60 border border-slate-800/80 text-xs hover:border-slate-700 transition-colors">
                    <div class="flex items-center gap-1.5 sm:gap-2 min-w-0 flex-1 mr-2">
                        <span class="font-mono text-[10px] text-slate-500 shrink-0">#${p.pid}</span>
                        <span class="font-mono font-bold text-white truncate text-xs" title="${p.name}">${p.name}</span>
                        <span class="text-[10px] text-slate-500 shrink-0 hidden sm:inline">(${p.user})</span>
                    </div>
                    <div class="flex items-center gap-1.5 shrink-0 font-mono">
                        <span class="px-1.5 py-0.5 rounded text-[10px] sm:text-[11px] font-bold bg-purple-950 text-purple-400 border border-purple-800 shrink-0">
                            RAM ${p.memory.toFixed(1)}%
                        </span>
                        <span class="text-[10px] text-slate-400 shrink-0 hidden sm:inline">
                            CPU ${p.cpu.toFixed(1)}%
                        </span>
                    </div>
                </div>
            `).join('');
        }
    }

    renderTemperatures(tempData) {
        if (!tempData) return;
        const sensors = tempData.sensors || [];
        if (sensors.length === 0) return;

        // Card Resumo do Dashboard
        const pkgTemp = tempData.package_temp || sensors[0].current;
        const maxTemp = tempData.max_temp || pkgTemp;
        
        const sumEl = document.getElementById('cpuTempSummary');
        if (sumEl) sumEl.innerText = `${pkgTemp.toFixed(1)}°C`;
        
        const maxEl = document.getElementById('cpuTempMaxSummary');
        if (maxEl) maxEl.innerText = `Pico: ${maxTemp.toFixed(1)}°C`;

        const badge = document.getElementById('cpuTempBadge');
        if (badge) {
            if (maxTemp >= 80) {
                badge.innerText = 'CRÍTICO';
                badge.className = 'px-1.5 py-0.5 text-[9px] font-bold rounded bg-red-950 text-red-400 border border-red-800';
            } else if (maxTemp >= 65) {
                badge.innerText = 'ALTO';
                badge.className = 'px-1.5 py-0.5 text-[9px] font-bold rounded bg-amber-950 text-amber-400 border border-amber-800';
            } else {
                badge.innerText = 'NORMAL';
                badge.className = 'px-1.5 py-0.5 text-[9px] font-bold rounded bg-emerald-950 text-emerald-400 border border-emerald-800';
            }
        }

        // Aba Dedicada: Destaques Térmicos
        const tabPkg = document.getElementById('tabThermalPackage');
        if (tabPkg) tabPkg.innerText = `${pkgTemp.toFixed(1)}°C`;

        const tabMax = document.getElementById('tabThermalMax');
        if (tabMax) tabMax.innerText = `${maxTemp.toFixed(1)}°C`;

        const headroom = Math.max(0, 100 - maxTemp).toFixed(1);
        const tabHeadroom = document.getElementById('tabThermalHeadroom');
        if (tabHeadroom) tabHeadroom.innerText = `+${headroom}°C`;

        // Renderizar Categorias de Sensores
        const container = document.getElementById('temperatureGrid');
        if (container) {
            const categories = tempData.categories || { cpu: sensors, chipset_acpi: [], peripherals: [] };

            const renderSensorCard = (s) => {
                const temp = s.current;
                const isHot = temp >= 80;
                const isWarm = temp >= 65 && temp < 80;
                const textColor = isHot ? 'text-red-400' : (isWarm ? 'text-amber-400' : 'text-emerald-400');
                const barColor = isHot ? 'bg-red-500' : (isWarm ? 'bg-amber-500' : 'bg-emerald-400');
                const borderColor = isHot ? 'border-red-900/60' : (isWarm ? 'border-amber-900/60' : 'border-slate-800');

                return `
                    <div class="p-3.5 rounded-xl bg-slate-900/70 border ${borderColor} flex flex-col gap-2.5">
                        <div class="flex items-center justify-between">
                            <div class="truncate">
                                <div class="text-xs font-bold text-white truncate">${s.label}</div>
                                <div class="text-[10px] text-slate-500 font-mono">${s.chip}</div>
                            </div>
                            <div class="text-right shrink-0">
                                <div class="text-lg font-bold font-mono ${textColor}">${temp.toFixed(1)}°C</div>
                                <span class="text-[9px] font-mono text-slate-500">Crit: ${s.critical}°C</span>
                            </div>
                        </div>
                        <!-- Barra Térmica Proporcional ao Limite Crítico -->
                        <div class="w-full bg-slate-800 h-1.5 rounded-full overflow-hidden">
                            <div class="${barColor} h-full transition-all duration-300" style="width: ${s.percentage}%"></div>
                        </div>
                        <div class="flex justify-between text-[10px] text-slate-400 font-mono">
                            <span>Margem: +${s.headroom}°C</span>
                            <span class="${textColor} font-semibold">${s.status}</span>
                        </div>
                    </div>
                `;
            };

            let html = '';

            // 1. Processador
            if (categories.cpu && categories.cpu.length > 0) {
                html += `
                    <div class="col-span-full">
                        <div class="flex items-center gap-2 mb-2 text-xs font-bold text-white uppercase tracking-wider">
                            <span class="text-sky-400">💻</span> Processador (Package & Cores)
                        </div>
                        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                            ${categories.cpu.map(renderSensorCard).join('')}
                        </div>
                    </div>
                `;
            }

            // 2. Chipset & ACPI
            if (categories.chipset_acpi && categories.chipset_acpi.length > 0) {
                html += `
                    <div class="col-span-full mt-2">
                        <div class="flex items-center gap-2 mb-2 text-xs font-bold text-white uppercase tracking-wider">
                            <span class="text-purple-400">🔌</span> Placa-Mãe & Chipset (PCH / ACPI)
                        </div>
                        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                            ${categories.chipset_acpi.map(renderSensorCard).join('')}
                        </div>
                    </div>
                `;
            }

            // 3. Periféricos (Wi-Fi, etc.)
            if (categories.peripherals && categories.peripherals.length > 0) {
                html += `
                    <div class="col-span-full mt-2">
                        <div class="flex items-center gap-2 mb-2 text-xs font-bold text-white uppercase tracking-wider">
                            <span class="text-emerald-400">📶</span> Conectividade & Periféricos
                        </div>
                        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                            ${categories.peripherals.map(renderSensorCard).join('')}
                        </div>
                    </div>
                `;
            }

            container.innerHTML = html;
        }
    }

    formatSpeed(bytesPerSec) {
        if (!bytesPerSec || bytesPerSec === 0) return '0 KB/s';
        const kb = bytesPerSec / 1024;
        if (kb >= 1024) return (kb / 1024).toFixed(1) + ' MB/s';
        return kb.toFixed(1) + ' KB/s';
    }

    switchTab(tabName) {
        this.currentTab = tabName;

        document.querySelectorAll('.nav-tab-btn').forEach(btn => {
            const isTarget = btn.dataset.tab === tabName;
            if (btn.classList.contains('mobile-tab-btn')) {
                btn.className = `mobile-tab-btn ios-touch flex-1 min-w-0 flex flex-col items-center justify-center py-1 transition-colors nav-tab-btn ${isTarget ? 'text-emerald-400 font-bold' : 'text-slate-400'}`;
            } else {
                btn.className = `nav-tab-btn flex items-center gap-3 px-3.5 py-2.5 rounded-xl font-medium transition-all w-full text-left ${isTarget ? 'bg-gradient-to-r from-emerald-500/20 to-teal-500/20 text-emerald-400 border border-emerald-500/40 shadow-sm shadow-emerald-500/20' : 'text-slate-400 hover:text-white hover:bg-slate-800/60'}`;
            }
        });

        ['Dashboard', 'Integrations', 'Docker', 'Services', 'Processes', 'Files', 'Thermal', 'Security', 'Terminal', 'Maintenance', 'Hardware'].forEach(name => {
            const el = document.getElementById(`tab${name}`);
            if (el) {
                if (name.toLowerCase() === tabName.toLowerCase()) {
                    el.classList.remove('hidden');
                    el.style.display = '';
                } else {
                    el.classList.add('hidden');
                    el.style.display = 'none';
                }
            }
        });

        if (this.integrationsTimer) {
            clearInterval(this.integrationsTimer);
            this.integrationsTimer = null;
        }

        if (tabName === 'integrations') {
            this.loadIntegrations();
            this.integrationsTimer = setInterval(() => this.loadIntegrations(true), 5000);
        }
        if (tabName === 'docker') this.loadDockerContainers();
        if (tabName === 'services') this.loadServices();
        if (tabName === 'processes') this.loadProcesses();
        if (tabName === 'maintenance') this.loadMaintenanceData();
        if (tabName === 'hardware') this.loadHardwareSpecs();
        if (tabName === 'files' && window.fileManager.currentItems.length === 0) {
            window.fileManager.navigate('~');
        }
        if (tabName === 'security') {
            this.loadSecurityView();
        }
        if (tabName === 'terminal') {
            if (window.terminalController.tabs.length === 0) {
                window.terminalController.createTab();
            } else {
                setTimeout(() => window.terminalController.fitActiveTerminal(), 100);
            }
        }
    }

    toggleMobileDrawer(open) {
        const overlay = document.getElementById('mobileDrawerOverlay');
        const drawer = document.getElementById('mobileSidebarDrawer');
        if (!drawer || !overlay) return;

        if (open) {
            overlay.classList.remove('hidden');
            drawer.classList.remove('-translate-x-full');
            document.body.style.overflow = 'hidden';
        } else {
            drawer.classList.add('-translate-x-full');
            overlay.classList.add('hidden');
            document.body.style.overflow = '';
        }
    }

    // ---------------- SEGURANÇA & AUDITORIA (NOVIDADE ETAPA 1) ----------------

    async loadSecurityView() {
        await this.loadAuditLogs();
        this.update2faStatusUI();
    }

    update2faStatusUI() {
        const isEnabled = this.user?.totp_enabled || false;
        const statusEl = document.getElementById('security2faStatus');
        const actionBtn = document.getElementById('security2faActionBtn');
        
        if (statusEl && actionBtn) {
            if (isEnabled) {
                statusEl.innerHTML = `<span class="px-2 py-0.5 rounded-full bg-emerald-950 text-emerald-400 border border-emerald-800 text-xs font-semibold">✔ 2FA Ativo e Protegido</span>`;
                actionBtn.innerText = 'Desativar 2FA';
                actionBtn.className = 'px-3 py-1.5 rounded-lg bg-red-950 hover:bg-red-900 border border-red-800 text-red-300 text-xs font-semibold transition-colors';
                actionBtn.onclick = () => this.promptDisable2FA();
            } else {
                statusEl.innerHTML = `<span class="px-2 py-0.5 rounded-full bg-amber-950 text-amber-400 border border-amber-800 text-xs font-semibold">⚠ 2FA Desativado</span>`;
                actionBtn.innerText = 'Ativar 2FA (TOTP)';
                actionBtn.className = 'px-3.5 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-xs font-semibold shadow-md shadow-sky-600/20 transition-all';
                actionBtn.onclick = () => this.open2faSetupModal();
            }
        }
    }

    async open2faSetupModal() {
        try {
            this.showLoading(true);
            const res = await fetch('/api/security/2fa/setup', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) throw new Error('Não foi possível gerar segredo 2FA.');

            const data = await res.json();
            this.currentSetupSecret = data.secret;

            document.getElementById('setupQrCodeImg').src = data.qr_code_image;
            document.getElementById('setupManualKey').innerText = data.manual_entry_key;
            document.getElementById('setupTotpCodeInput').value = '';
            document.getElementById('setup2faModal').classList.remove('hidden');
        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    close2faSetupModal() {
        document.getElementById('setup2faModal').classList.add('hidden');
    }

    async confirmEnable2FA() {
        const code = document.getElementById('setupTotpCodeInput').value.trim();
        if (!code || code.length !== 6) {
            this.showToast('Digite o código de 6 dígitos gerado no app.', 'error');
            return;
        }

        try {
            this.showLoading(true);
            const res = await fetch('/api/security/2fa/enable', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ secret: this.currentSetupSecret, code })
            });

            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Falha ao ativar 2FA.');

            this.showToast('2FA ativado com sucesso!', 'success');
            if (this.user) this.user.totp_enabled = true;
            this.close2faSetupModal();
            this.update2faStatusUI();
            this.loadAuditLogs();
        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async promptDisable2FA() {
        if (!confirm('Deseja realmente desativar a autenticação em dois fatores (2FA)? Sua conta ficará menos protegida.')) return;

        try {
            this.showLoading(true);
            const res = await fetch('/api/security/2fa/disable', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });

            if (!res.ok) throw new Error('Falha ao desativar 2FA.');

            this.showToast('2FA desativado.', 'info');
            if (this.user) this.user.totp_enabled = false;
            this.update2faStatusUI();
            this.loadAuditLogs();
        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async loadAuditLogs() {
        try {
            const res = await fetch('/api/security/audit-logs?limit=30', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) return;

            const logs = await res.json();
            const tbody = document.getElementById('auditLogsTableBody');
            if (!tbody) return;

            tbody.innerHTML = logs.map(l => {
                let badgeClass = 'bg-slate-800 text-slate-300';
                if (l.status === 'SUCCESS') badgeClass = 'bg-emerald-950 text-emerald-400 border border-emerald-800';
                else if (l.status === 'FAIL' || l.status === 'BLOCKED') badgeClass = 'bg-red-950 text-red-400 border border-red-800';
                else if (l.status === 'WARNING') badgeClass = 'bg-amber-950 text-amber-400 border border-amber-800';

                const logTime = l.timestamp ? new Date(l.timestamp * 1000).toLocaleString('pt-BR') : l.datetime_str;
                return `
                    <tr class="border-b border-slate-800/60 hover:bg-slate-800/30 transition-colors">
                        <td class="py-2.5 px-3 font-mono text-[11px] text-slate-400 whitespace-nowrap">${logTime}</td>
                        <td class="py-2.5 px-3 text-xs font-semibold text-white">${l.username}</td>
                        <td class="py-2.5 px-3 font-mono text-xs font-bold text-sky-400">${l.action}</td>
                        <td class="py-2.5 px-3 text-xs text-slate-300 truncate max-w-xs md:max-w-md">${l.details || '-'}</td>
                        <td class="py-2.5 px-3 font-mono text-xs text-slate-400">${l.ip_address}</td>
                        <td class="py-2.5 px-3 text-right">
                            <span class="px-2 py-0.5 rounded text-[10px] font-bold ${badgeClass}">${l.status}</span>
                        </td>
                    </tr>
                `;
            }).join('');
        } catch (e) {
            console.error('Erro ao carregar auditoria:', e);
        }
    }

    // ---------------- PROCESSOS ----------------

    async loadProcesses(sortBy = 'cpu') {
        try {
            this.showLoading(true);
            const res = await fetch(`/api/system/processes?sort=${sortBy}&limit=25`, {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) throw new Error('Falha ao obter processos.');

            const procs = await res.json();
            const tbody = document.getElementById('processTableBody');
            if (!tbody) return;

            tbody.innerHTML = procs.map(p => `
                <tr class="border-b border-slate-800/60 hover:bg-slate-800/30 transition-colors">
                    <td class="py-2 px-3 sm:px-4 font-mono text-xs text-slate-400">${p.pid}</td>
                    <td class="py-2 px-3 sm:px-4 font-semibold text-white text-xs truncate max-w-[120px] sm:max-w-none">${p.name}</td>
                    <td class="py-2 px-3 sm:px-4 text-xs text-slate-400 hidden sm:table-cell">${p.user}</td>
                    <td class="py-2 px-3 sm:px-4 font-mono text-xs ${p.cpu > 50 ? 'text-red-400 font-bold' : (p.cpu > 20 ? 'text-amber-400' : 'text-slate-300')}">${p.cpu}%</td>
                    <td class="py-2 px-3 sm:px-4 font-mono text-xs text-slate-300">${p.memory}%</td>
                    <td class="py-2 px-3 sm:px-4 text-right">
                        <button onclick="window.app.killProcess(${p.pid}, '${p.name}')" title="Encerrar Processo" class="p-1 rounded hover:bg-red-950 text-red-400 hover:text-red-300 transition-colors">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"></path></svg>
                        </button>
                    </td>
                </tr>
            `).join('');

        } catch (error) {
            this.showToast(error.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async killProcess(pid, name) {
        if (!confirm(`Deseja realmente finalizar o processo "${name}" (PID ${pid})?`)) return;

        try {
            const res = await fetch(`/api/system/processes/${pid}/kill`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Não foi possível finalizar.');
            this.showToast(data.message, 'success');
            this.loadProcesses();
        } catch (error) {
            this.showToast(error.message, 'error');
        }
    }

    showToast(message, type = 'info') {
        const container = document.getElementById('toast-container');
        if (!container) return;

        const toast = document.createElement('div');
        toast.className = `toast toast-${type}`;
        
        let icon = `<svg class="w-4 h-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path></svg>`;
        if (type === 'success') {
            icon = `<svg class="w-4 h-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"></path></svg>`;
        } else if (type === 'error') {
            icon = `<svg class="w-4 h-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path></svg>`;
        }

        toast.innerHTML = `${icon}<span>${message}</span>`;
        container.appendChild(toast);

        setTimeout(() => {
            toast.style.opacity = '0';
            toast.style.transform = 'translateY(15px)';
            toast.style.transition = 'all 0.25s ease';
            setTimeout(() => toast.remove(), 250);
        }, 3200);
    }

    showLoading(isLoading) {
        const loader = document.getElementById('globalLoader');
        if (loader) {
            if (isLoading) loader.classList.remove('hidden');
            else loader.classList.add('hidden');
        }
    }

    // ---------------- RELÓGIO DO DISPOSITIVO LOCAL ----------------

    initDeviceClock() {
        const update = () => {
            const el = document.getElementById('deviceLocalClock');
            if (el) {
                const now = new Date();
                el.innerText = now.toLocaleTimeString('pt-BR', {
                    hour: '2-digit',
                    minute: '2-digit',
                    second: '2-digit'
                });
            }
        };
        update();
        setInterval(update, 1000);
    }

    // ---------------- PWA & INSTALAÇÃO ----------------

    initPwa() {
        window.deferredPwaPrompt = null;

        // Se já estiver em modo standalone (já instalado como PWA)
        const isStandalone = window.navigator.standalone || window.matchMedia('(display-mode: standalone)').matches;
        if (isStandalone) {
            console.log('App rodando em modo Standalone PWA.');
            return;
        }

        window.addEventListener('beforeinstallprompt', (e) => {
            e.preventDefault();
            window.deferredPwaPrompt = e;
            
            const btn = document.getElementById('btnInstallPwa');
            if (btn) btn.classList.remove('hidden');
            const card = document.getElementById('sidebarInstallCard');
            if (card) card.classList.remove('hidden');
        });

        window.addEventListener('appinstalled', () => {
            window.deferredPwaPrompt = null;
            const btn = document.getElementById('btnInstallPwa');
            if (btn) btn.classList.add('hidden');
            const card = document.getElementById('sidebarInstallCard');
            if (card) card.classList.add('hidden');
            this.showToast('SysView instalado com sucesso!', 'success');
        });

        // No iOS, se não estiver instalado, mostra o botão para abrir o guia
        const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent);
        if (isIos && !isStandalone) {
            const btn = document.getElementById('btnInstallPwa');
            if (btn) btn.classList.remove('hidden');
            const card = document.getElementById('sidebarInstallCard');
            if (card) card.classList.remove('hidden');
        }
    }

    promptPwaInstall() {
        const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent);
        const isStandalone = window.navigator.standalone || window.matchMedia('(display-mode: standalone)').matches;

        if (isIos && !isStandalone) {
            this.openPwaIosModal();
            return;
        }

        if (window.deferredPwaPrompt) {
            window.deferredPwaPrompt.prompt();
            window.deferredPwaPrompt.userChoice.then((choiceResult) => {
                if (choiceResult.outcome === 'accepted') {
                    this.showToast('Instalação aceita!', 'success');
                }
                window.deferredPwaPrompt = null;
            });
        } else {
            this.showToast('Para instalar: abra o menu do seu navegador e escolha "Instalar aplicativo" ou "Adicionar à tela inicial".', 'info', 5000);
        }
    }

    openPwaIosModal() {
        document.getElementById('pwaIosModal')?.classList.remove('hidden');
    }

    closePwaIosModal() {
        document.getElementById('pwaIosModal')?.classList.add('hidden');
    }

    // ---------------- ALERTAS & NOTIFICAÇÕES ----------------

    async toggleNotifications() {
        if (!('Notification' in window)) {
            this.showToast('Seu navegador não suporta notificações web.', 'error');
            return;
        }

        if (Notification.permission === 'granted') {
            this.notificationsEnabled = !this.notificationsEnabled;
            localStorage.setItem('sysview_notify', this.notificationsEnabled ? 'true' : 'false');
            this.showToast(this.notificationsEnabled ? 'Notificações de alerta ativadas!' : 'Notificações de alerta silenciadas.', 'info');
        } else {
            const perm = await Notification.requestPermission();
            if (perm === 'granted') {
                this.notificationsEnabled = true;
                localStorage.setItem('sysview_notify', 'true');
                this.showToast('Permissão de notificações concedida!', 'success');
                new Notification('SysView Monitor', {
                    body: 'Notificações ativadas para CPU, temperatura e discos.',
                    icon: '/static/icons/icon-192.png'
                });
            } else {
                this.showToast('Permissão de notificações negada no navegador.', 'warning');
            }
        }
    }

    checkSystemAlerts(telemetry) {
        if (!telemetry) return;

        // CPU > 90%
        if (telemetry.cpu && telemetry.cpu.percent > 90) {
            this.triggerAlert('cpu', `Uso de CPU crítico: ${telemetry.cpu.percent.toFixed(1)}%`);
        }

        // Temperatura > 80°C
        if (telemetry.temperatures && telemetry.temperatures.current > 80) {
            this.triggerAlert('temp', `Temperatura do processador crítica: ${telemetry.temperatures.current}°C`);
        }

        // Disco > 90%
        if (telemetry.disk && telemetry.disk.partitions) {
            for (let part of telemetry.disk.partitions) {
                if (part.percent > 90) {
                    this.triggerAlert(`disk_${part.mountpoint}`, `Partição ${part.mountpoint} com ${part.percent}% de ocupação!`);
                }
            }
        }
    }

    triggerAlert(key, message) {
        const now = Date.now();
        const last = this.lastAlerts[key] || 0;
        // Respeitar 5 minutos entre alertas idênticos para não inundar
        if (now - last < 5 * 60 * 1000) return;

        this.lastAlerts[key] = now;
        this.showToast(`⚠️ Alerta: ${message}`, 'error', 6000);

        if (this.notificationsEnabled && 'Notification' in window && Notification.permission === 'granted') {
            try {
                new Notification('SysView - Alerta Crítico', {
                    body: message,
                    icon: '/static/icons/icon-192.png',
                    badge: '/static/icons/icon-192.png'
                });
            } catch (e) {
                console.warn('Erro ao disparar notificação:', e);
            }
        }
    }

    // ---------------- AÇÕES RÁPIDAS (CACHE & REBOOT) ----------------

    async dropCaches() {
        if (!confirm('Deseja liberar a memória cache do sistema (drop_caches)?')) return;
        try {
            this.showLoading(true);
            const res = await fetch('/api/system/drop-caches', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (res.ok) {
                this.showToast(data.message || 'Cache liberado!', 'success');
            } else {
                throw new Error(data.detail || 'Erro ao liberar cache');
            }
        } catch (e) {
            this.showToast(e.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    confirmReboot() {
        document.getElementById('rebootConfirmModal')?.classList.remove('hidden');
    }

    closeRebootModal() {
        document.getElementById('rebootConfirmModal')?.classList.add('hidden');
    }

    async executeReboot() {
        this.closeRebootModal();
        try {
            this.showLoading(true);
            const res = await fetch('/api/system/reboot', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (res.ok) {
                this.showToast(data.message || 'Reiniciando servidor...', 'warning', 10000);
            } else {
                throw new Error(data.detail || 'Erro ao agendar reinicialização');
            }
        } catch (e) {
            this.showToast(e.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    // ---------------- DOCKER MANAGEMENT ----------------

    async loadDockerContainers() {
        const container = document.getElementById('dockerContainerList');
        if (!container) return;

        try {
            const res = await fetch('/api/docker/containers', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) throw new Error('Falha ao listar containers');
            const data = await res.json();
            const containers = data.containers || [];

            const rCount = containers.filter(c => c.state === 'running').length;
            const rBadge = document.getElementById('dockerRunningCountBadge');
            if (rBadge) rBadge.innerText = `${rCount} rodando`;
            const sBadge = document.getElementById('sidebarDockerBadge');
            if (sBadge) sBadge.innerText = rCount;

            if (containers.length === 0) {
                container.innerHTML = `
                    <div class="glass-card p-8 rounded-2xl col-span-2 text-center">
                        <div class="text-4xl mb-2">🐳</div>
                        <h4 class="text-sm font-bold text-white">Nenhum container encontrado</h4>
                        <p class="text-xs text-slate-400 mt-1">Nenhum container Docker ativo ou pausado neste servidor.</p>
                    </div>
                `;
                return;
            }

            container.innerHTML = containers.map(c => {
                const isRunning = c.state === 'running';
                const isPaused = c.state === 'paused';
                const badgeColor = isRunning ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30' : (isPaused ? 'bg-amber-500/20 text-amber-400 border-amber-500/30' : 'bg-red-500/20 text-red-400 border-red-500/30');

                return `
                    <div class="glass-card p-4 sm:p-5 rounded-xl sm:rounded-2xl flex flex-col justify-between gap-3">
                        <div>
                            <div class="flex items-start justify-between gap-2">
                                <div class="truncate flex-1">
                                    <div class="flex items-center gap-2">
                                        <h3 class="text-sm font-bold text-white font-mono truncate">${c.name}</h3>
                                        <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border font-mono ${badgeColor}">
                                            ${c.state.toUpperCase()}
                                        </span>
                                    </div>
                                    <div class="text-[11px] text-slate-400 font-mono truncate mt-0.5" title="${c.image}">
                                        ${c.image}
                                    </div>
                                </div>
                                <span class="text-[10px] font-mono text-slate-500 shrink-0">#${c.id.substring(0, 8)}</span>
                            </div>

                            <div class="mt-3 grid grid-cols-2 gap-2 text-[11px] font-mono bg-slate-950/60 p-2.5 rounded-xl border border-slate-800/80">
                                <div>
                                    <span class="text-slate-500 text-[10px] block">Status</span>
                                    <span class="text-slate-200 text-xs truncate block">${c.status}</span>
                                </div>
                                <div>
                                    <span class="text-slate-500 text-[10px] block">Portas</span>
                                    <span class="text-sky-400 text-xs truncate block">${c.ports || 'Nenhuma'}</span>
                                </div>
                            </div>
                        </div>

                        <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/60">
                            <button onclick="window.app.viewContainerLogs('${c.id}', '${c.name}')" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold flex items-center gap-1.5 transition-colors ios-touch cursor-pointer">
                                <span>📜</span>
                                <span>Ver Logs</span>
                            </button>

                            <div class="flex items-center gap-1.5">
                                ${isRunning ? `
                                    <button onclick="window.app.containerAction('${c.id}', 'restart')" title="Reiniciar" class="p-1.5 rounded-lg bg-sky-950 hover:bg-sky-900 border border-sky-800/80 text-sky-400 text-xs font-semibold transition-colors ios-touch cursor-pointer">
                                        <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path></svg>
                                    </button>
                                    <button onclick="window.app.containerAction('${c.id}', 'stop')" title="Parar" class="p-1.5 rounded-lg bg-red-950 hover:bg-red-900 border border-red-800/80 text-red-400 text-xs font-semibold transition-colors ios-touch cursor-pointer">
                                        <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path><path stroke-linecap="round" stroke-linejoin="round" d="M9 10a1 1 0 011-1h4a1 1 0 011 1v4a1 1 0 01-1 1h-4a1 1 0 01-1-1v-4z"></path></svg>
                                    </button>
                                ` : `
                                    <button onclick="window.app.containerAction('${c.id}', 'start')" class="px-3 py-1.5 rounded-lg bg-emerald-950 hover:bg-emerald-900 border border-emerald-800/80 text-emerald-400 text-xs font-semibold flex items-center gap-1 transition-colors ios-touch cursor-pointer">
                                        <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"></path><path stroke-linecap="round" stroke-linejoin="round" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path></svg>
                                        <span>Iniciar</span>
                                    </button>
                                `}
                            </div>
                        </div>
                    </div>
                `;
            }).join('');
        } catch (e) {
            container.innerHTML = `<div class="glass-card p-6 rounded-xl col-span-2 text-center text-red-400 text-xs font-mono">${e.message}</div>`;
        }
    }

    async containerAction(containerId, action, askConfirm = true) {
        if (action === 'stop' && askConfirm) {
            if (!confirm(`Tem certeza que deseja PARAR o container "${containerId}"?\n\nEsta ação interromperá o serviço associado.`)) {
                return;
            }
        }
        try {
            this.showLoading(true);
            const res = await fetch(`/api/docker/containers/${containerId}/action`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ action })
            });
            const data = await res.json();
            if (res.ok) {
                this.showToast(data.message || 'Ação executada com sucesso!', 'success');
                this.loadDockerContainers();
            } else {
                throw new Error(data.detail || 'Erro ao executar ação');
            }
        } catch (e) {
            this.showToast(e.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async viewContainerLogs(containerId, name) {
        this.activeContainerLogId = containerId;
        this.activeContainerLogName = name;
        const modal = document.getElementById('containerLogsModal');
        const title = document.getElementById('containerLogsTitle');
        const body = document.getElementById('containerLogsBody');

        if (title) title.innerText = `Logs de ${name} (#${containerId.substring(0, 8)})`;
        if (body) body.innerText = 'Buscando logs mais recentes...';
        if (modal) modal.classList.remove('hidden');

        await this.refreshContainerLogs();
    }

    async refreshContainerLogs() {
        if (!this.activeContainerLogId) return;
        const body = document.getElementById('containerLogsBody');
        try {
            const res = await fetch(`/api/docker/containers/${this.activeContainerLogId}/logs?tail=200`, {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (body) {
                body.innerText = data.logs || 'Sem logs disponíveis.';
                body.scrollTop = body.scrollHeight;
            }
        } catch (e) {
            if (body) body.innerText = `Erro ao carregar logs: ${e.message}`;
        }
    }

    copyContainerLogs() {
        const body = document.getElementById('containerLogsBody');
        if (body && body.innerText) {
            navigator.clipboard.writeText(body.innerText).then(() => {
                this.showToast('Logs copiados para a área de transferência!', 'success');
            });
        }
    }

    closeContainerLogsModal() {
        document.getElementById('containerLogsModal')?.classList.add('hidden');
        this.activeContainerLogId = null;
        this.activeContainerLogName = null;
    }

    // ---------------- SERVIÇOS SYSTEMD ----------------

    async loadServices() {
        const container = document.getElementById('servicesListContainer');
        if (!container) return;

        try {
            const res = await fetch('/api/services', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) throw new Error('Falha ao obter lista de serviços');
            const data = await res.json();
            this.allServicesCache = data.priority && data.priority.length > 0 ? data.priority : data.all || [];

            const activeCount = this.allServicesCache.filter(s => s.is_running).length;
            const badge = document.getElementById('servicesCountBadge');
            if (badge) badge.innerText = `${activeCount} ativos`;
            const sBadge = document.getElementById('sidebarServicesBadge');
            if (sBadge) sBadge.innerText = activeCount;

            this.renderServices(this.allServicesCache);
        } catch (e) {
            container.innerHTML = `<div class="glass-card p-6 rounded-xl text-center text-red-400 text-xs font-mono">${e.message}</div>`;
        }
    }

    filterServices(query) {
        const q = (query || '').toLowerCase().trim();
        if (!q) {
            this.renderServices(this.allServicesCache);
            return;
        }
        const filtered = this.allServicesCache.filter(s => s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q));
        this.renderServices(filtered);
    }

    renderServices(services) {
        const container = document.getElementById('servicesListContainer');
        if (!container) return;

        if (services.length === 0) {
            container.innerHTML = `<div class="glass-card p-6 rounded-xl text-center text-slate-400 text-xs font-mono">Nenhum serviço encontrado.</div>`;
            return;
        }

        container.innerHTML = services.map(s => {
            const isRunning = s.is_running;
            const badgeClass = isRunning ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30' : 'bg-slate-800 text-slate-400 border-slate-700';

            return `
                <div class="glass-card p-3 sm:p-4 rounded-xl flex flex-wrap items-center justify-between gap-3 hover:border-slate-700 transition-colors">
                    <div class="flex items-center gap-3 min-w-0 flex-1">
                        <span class="w-2.5 h-2.5 rounded-full ${isRunning ? 'bg-emerald-400 shadow-sm shadow-emerald-400/50' : 'bg-slate-600'} shrink-0"></span>
                        <div class="truncate min-w-0">
                            <div class="flex items-center gap-2">
                                <span class="font-bold text-white font-mono text-xs sm:text-sm truncate">${s.name}</span>
                                <span class="px-2 py-0.5 rounded-full text-[9px] font-bold border font-mono ${badgeClass}">${s.sub}</span>
                            </div>
                            <div class="text-[11px] text-slate-400 truncate mt-0.5">${s.description || s.unit}</div>
                        </div>
                    </div>

                    <div class="flex items-center gap-2 shrink-0">
                        <button onclick="window.app.viewServiceLogs('${s.name}')" title="Ver logs via journalctl" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold flex items-center gap-1 transition-colors ios-touch cursor-pointer">
                            <span>📜</span>
                            <span class="hidden sm:inline">Logs</span>
                        </button>

                        ${isRunning ? `
                            <button onclick="window.app.serviceAction('${s.name}', 'stop')" title="Parar Serviço" class="px-2.5 py-1 rounded-lg bg-rose-950/70 hover:bg-rose-900 border border-rose-800 text-rose-300 text-xs font-semibold flex items-center gap-1 transition-colors ios-touch cursor-pointer">
                                <span>Parar</span>
                            </button>
                        ` : `
                            <button onclick="window.app.serviceAction('${s.name}', 'start')" title="Iniciar Serviço" class="px-2.5 py-1 rounded-lg bg-emerald-950/70 hover:bg-emerald-900 border border-emerald-800 text-emerald-300 text-xs font-semibold flex items-center gap-1 transition-colors ios-touch cursor-pointer">
                                <span>Iniciar</span>
                            </button>
                        `}

                        <button onclick="window.app.serviceAction('${s.name}', 'restart')" title="Reiniciar Serviço" class="px-2.5 py-1 rounded-lg bg-sky-950 hover:bg-sky-900 border border-sky-800 text-sky-400 text-xs font-semibold flex items-center gap-1 transition-colors ios-touch cursor-pointer">
                            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path></svg>
                            <span>Reiniciar</span>
                        </button>
                    </div>
                </div>
            `;
        }).join('');
    }

    async serviceAction(serviceName, action, askConfirm = true) {
        if (action === 'stop' && askConfirm) {
            if (!confirm(`Tem certeza que deseja PARAR o serviço "${serviceName}"?\n\nEsta ação interromperá a execução do serviço.`)) {
                return;
            }
        }
        try {
            this.showLoading(true);
            const res = await fetch(`/api/services/${serviceName}/action`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ action })
            });
            const data = await res.json();
            if (res.ok) {
                this.showToast(data.message || 'Serviço executado com sucesso!', 'success');
                this.loadServices();
            } else {
                throw new Error(data.detail || 'Erro na ação de serviço');
            }
        } catch (e) {
            this.showToast(e.message, 'error');
        } finally {
            this.showLoading(false);
        }
    }

    async viewServiceLogs(serviceName) {
        this.activeServiceLogName = serviceName;
        const modal = document.getElementById('serviceLogsModal');
        const title = document.getElementById('serviceLogsTitle');
        const body = document.getElementById('serviceLogsBody');

        if (title) title.innerText = `Journalctl: ${serviceName}.service`;
        if (body) body.innerText = 'Consultando logs do systemd...';
        if (modal) modal.classList.remove('hidden');

        await this.refreshServiceLogs();
    }

    async refreshServiceLogs() {
        if (!this.activeServiceLogName) return;
        const body = document.getElementById('serviceLogsBody');
        try {
            const res = await fetch(`/api/services/${this.activeServiceLogName}/logs?lines=80`, {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (body) {
                body.innerText = data.logs || 'Sem logs registrados.';
                body.scrollTop = body.scrollHeight;
            }
        } catch (e) {
            if (body) body.innerText = `Erro ao obter logs: ${e.message}`;
        }
    }

    closeServiceLogsModal() {
        document.getElementById('serviceLogsModal')?.classList.add('hidden');
        this.activeServiceLogName = null;
    }

    // ---------------- APIS, SERVIÇOS & FIREBASE ----------------

    async loadIntegrations(silent = false) {
        if (silent && (document.hidden || this.integrationsLoading)) return;
        this.integrationsLoading = true;
        try {
            const res = await fetch('/api/integrations', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) throw new Error('Falha ao consultar APIs e serviços');
            const data = await res.json();
            this.renderIntegrations(data);
        } catch (e) {
            if (!silent) {
                const grid = document.getElementById('integrationsServicesGrid');
                if (grid) grid.innerHTML = `<div class="glass-card p-6 rounded-xl col-span-2 text-center text-red-400 text-xs font-mono">${e.message}</div>`;
            }
        } finally {
            this.integrationsLoading = false;
        }
    }

    _formatIsoLocal(isoStr) {
        if (!isoStr) return '-';
        try {
            const d = new Date(isoStr);
            if (isNaN(d.getTime())) return isoStr;
            return d.toLocaleString('pt-BR');
        } catch {
            return isoStr;
        }
    }

    renderIntegrations(data) {
        const sum = data.summary || {};
        const fb = data.firebase || {};
        const wa = data.whatsapp || {};

        const sbBadge = document.getElementById('sidebarIntegrationsBadge');
        if (sbBadge) {
            const hasProblems = (sum.offline || 0) > 0 || (sum.degraded || 0) > 0;
            sbBadge.innerText = `${sum.healthy || 0}/${sum.total || 0}`;
            sbBadge.className = `ml-auto px-1.5 py-0.5 text-[9px] font-bold rounded-full border ${
                hasProblems
                    ? 'bg-amber-500/20 text-amber-400 border-amber-500/30'
                    : 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30'
            }`;
        }

        const overallBadge = document.getElementById('integrationsOverallBadge');
        if (overallBadge) {
            if (sum.offline > 0) {
                overallBadge.innerText = `${sum.offline} offline`;
                overallBadge.className = 'text-[11px] px-2 py-0.5 rounded-full bg-red-500/20 text-red-400 border border-red-500/30 font-mono';
            } else if (sum.degraded > 0) {
                overallBadge.innerText = `${sum.degraded} com alerta`;
                overallBadge.className = 'text-[11px] px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-400 border border-amber-500/30 font-mono';
            } else {
                overallBadge.innerText = 'Todos operacionais';
                overallBadge.className = 'text-[11px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-400 border border-emerald-500/30 font-mono';
            }
        }

        const lastUpd = document.getElementById('integrationsLastUpdate');
        if (lastUpd) {
            lastUpd.innerText = `Atualizado: ${new Date().toLocaleTimeString('pt-BR')}`;
        }

        const kActive = document.getElementById('intKpiActive');
        if (kActive) kActive.innerText = `${sum.healthy || 0} / ${sum.total || 0}`;
        const kSub = document.getElementById('intKpiHealthSub');
        if (kSub) kSub.innerText = `${sum.degraded || 0} alerta(s) • ${sum.offline || 0} offline`;

        const kCpu = document.getElementById('intKpiCpu');
        if (kCpu) kCpu.innerText = `${(sum.total_cpu_percent || 0).toFixed(1)}%`;
        const kRam = document.getElementById('intKpiRam');
        if (kRam) kRam.innerText = `${(sum.total_ram_mb || 0).toFixed(1)} MB`;
        const kRamPct = document.getElementById('intKpiRamPct');
        if (kRamPct) kRamPct.innerText = `${sum.total_ram_percent || 0}% da memória total`;

        const svcList = data.services || [];
        const kFb = document.getElementById('intKpiFbStatus');
        if (kFb) kFb.innerText = `${svcList.filter(s => s.control_type === 'docker').length} container(s)`;
        const kWa = document.getElementById('intKpiWaStatus');
        if (kWa) kWa.innerText = `${svcList.filter(s => s.control_type === 'systemd').length} serviço(s) systemd`;

        const grid = document.getElementById('integrationsServicesGrid');
        if (grid) {
            grid.innerHTML = (data.services || []).map(svc => {
                const statusBadge = svc.status === 'healthy'
                    ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30'
                    : (svc.status === 'degraded'
                        ? 'bg-amber-500/20 text-amber-400 border-amber-500/30'
                        : 'bg-red-500/20 text-red-400 border-red-500/30');
                const dotColor = svc.status === 'healthy'
                    ? 'bg-emerald-400'
                    : (svc.status === 'degraded' ? 'bg-amber-400 animate-pulse' : 'bg-red-400');

                const cpuVal = Math.min(100, svc.cpu_percent || 0);
                const ramVal = Math.min(100, svc.ram_percent || 0);
                const latencyHtml = svc.latency_ms !== null && svc.latency_ms !== undefined
                    ? `<span class="px-1.5 py-0.5 rounded bg-slate-800/80 text-slate-300 border border-slate-700/60">HTTP ${svc.http_code || '-'} • ${svc.latency_ms} ms</span>`
                    : '';

                return `
                    <div class="glass-card p-4 rounded-xl flex flex-col justify-between gap-3">
                        <div class="flex items-start justify-between gap-2">
                            <div class="flex items-center gap-2.5 min-w-0">
                                <span class="w-2.5 h-2.5 rounded-full ${dotColor} shrink-0"></span>
                                <div class="min-w-0">
                                    <div class="text-sm font-bold text-white truncate">${svc.name}</div>
                                    <div class="text-[11px] text-slate-400 font-mono truncate">${svc.category} • ${svc.runtime}</div>
                                </div>
                            </div>
                            <span class="px-2 py-0.5 text-[10px] font-bold rounded-full border ${statusBadge} shrink-0">${svc.status_label}</span>
                        </div>

                        ${(svc.responsibility || svc.how_it_works) ? `
                        <div class="p-2.5 rounded-lg bg-slate-900/45 border border-slate-800/60 space-y-1 text-[11px] leading-relaxed">
                            ${svc.responsibility ? `<div class="text-slate-200"><span class="text-sky-400 font-semibold">Função:</span> ${svc.responsibility}</div>` : ''}
                            ${svc.how_it_works ? `<div class="text-slate-400"><span class="text-slate-300 font-semibold">Como funciona:</span> ${svc.how_it_works}</div>` : ''}
                        </div>
                        ` : ''}

                        <div class="grid grid-cols-3 gap-2">
                            <div class="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800/70">
                                <div class="text-[10px] text-slate-400 uppercase">Uptime</div>
                                <div class="text-xs font-bold font-mono text-white mt-0.5 truncate">${svc.uptime_formatted || '-'}</div>
                            </div>
                            <div class="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800/70">
                                <div class="flex items-center justify-between text-[10px] text-slate-400 uppercase">
                                    <span>CPU</span>
                                    <span class="font-mono text-sky-400 font-bold">${(svc.cpu_percent || 0).toFixed(1)}%</span>
                                </div>
                                <div class="w-full bg-slate-800 h-1.5 rounded-full overflow-hidden mt-1.5">
                                    <div class="bg-sky-500 h-full transition-all" style="width: ${cpuVal}%"></div>
                                </div>
                            </div>
                            <div class="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800/70">
                                <div class="flex items-center justify-between text-[10px] text-slate-400 uppercase">
                                    <span>RAM</span>
                                    <span class="font-mono text-purple-400 font-bold">${(svc.ram_mb || 0).toFixed(0)} MB</span>
                                </div>
                                <div class="w-full bg-slate-800 h-1.5 rounded-full overflow-hidden mt-1.5">
                                    <div class="bg-purple-500 h-full transition-all" style="width: ${Math.min(100, ramVal * 3)}%"></div>
                                </div>
                            </div>
                        </div>

                        <div class="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400">
                            <div class="flex flex-wrap items-center gap-1.5 min-w-0">
                                <span class="px-1.5 py-0.5 rounded bg-slate-800/80 border border-slate-700/60">Porta: ${svc.port}</span>
                                <span class="px-1.5 py-0.5 rounded bg-slate-800/80 border border-slate-700/60">PID/Tasks: ${svc.pid || '-'}</span>
                                ${latencyHtml}
                                ${svc.restarts ? `<span class="px-1.5 py-0.5 rounded bg-amber-950/60 text-amber-400 border border-amber-800/60">Reinícios: ${svc.restarts}</span>` : ''}
                            </div>
                        </div>

                        <div class="flex items-center justify-between gap-2 pt-2 border-t border-slate-800/60 text-[11px]">
                            <span class="text-slate-400 truncate font-mono">${svc.details || ''}</span>
                            <div class="flex items-center gap-1.5 shrink-0">
                                <button onclick="window.app.integrationLogs('${svc.control_type}', '${svc.control_target}')" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-[11px] font-semibold transition-all cursor-pointer" title="Ver logs em tempo real">Logs</button>
                                ${svc.id !== 'sysview' ? `
                                    ${(svc.status === 'healthy' || svc.status === 'degraded') ? `
                                        <button onclick="window.app.integrationAction('${svc.control_type}', '${svc.control_target}', 'stop')" class="px-2.5 py-1 rounded-lg bg-rose-950/60 hover:bg-rose-900/80 text-rose-300 border border-rose-800/70 text-[11px] font-semibold transition-all cursor-pointer" title="Parar o serviço">Parar</button>
                                    ` : `
                                        <button onclick="window.app.integrationAction('${svc.control_type}', '${svc.control_target}', 'start')" class="px-2.5 py-1 rounded-lg bg-emerald-950/60 hover:bg-emerald-900/80 text-emerald-300 border border-emerald-800/70 text-[11px] font-semibold transition-all cursor-pointer" title="Iniciar o serviço">Iniciar</button>
                                    `}
                                    <button onclick="window.app.integrationAction('${svc.control_type}', '${svc.control_target}', 'restart')" class="px-2.5 py-1 rounded-lg bg-sky-950/70 hover:bg-sky-900 text-sky-300 border border-sky-800/70 text-[11px] font-semibold transition-all cursor-pointer" title="Reiniciar o serviço">Reiniciar</button>
                                ` : ''}
                            </div>
                        </div>
                    </div>
                `;
            }).join('');
        }
    }

    async integrationAction(controlType, target, action) {
        if (action === 'stop') {
            if (!confirm(`Deseja realmente PARAR o serviço "${target}"?`)) return;
        }
        try {
            if (controlType === 'docker') {
                await this.containerAction(target, action);
            } else {
                await this.serviceAction(target, action);
            }
        } catch (e) {
            alert(`Erro ao executar ${action} no serviço ${target}: ` + e.message);
        }
        setTimeout(() => this.loadIntegrations(true), 1500);
    }

    async integrationRestart(controlType, target) {
        await this.integrationAction(controlType, target, 'restart');
    }

    async integrationLogs(controlType, target) {
        if (controlType === 'docker') {
            await this.viewContainerLogs(target, target);
        } else {
            await this.viewServiceLogs(target);
        }
    }

    // ---------------- UTILITÁRIOS ----------------

    copyText(text) {
        if (!text) return;
        navigator.clipboard.writeText(text).then(() => {
            alert('Copiado para a área de transferência: ' + text);
        }).catch(() => {
            prompt('Copie o endereço abaixo:', text);
        });
    }

    // ---------------- 1. CONEXÃO RÁPIDA, QR CODE & TÚNEL ----------------

    async openQuickConnectModal() {
        const modal = document.getElementById('quickConnectModal');
        if (modal) modal.classList.remove('hidden');
        await this.loadTunnelStatus();
    }

    closeQuickConnectModal() {
        const modal = document.getElementById('quickConnectModal');
        if (modal) modal.classList.add('hidden');
    }

    async loadTunnelStatus() {
        try {
            const res = await fetch('/api/tunnel/status', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) throw new Error('Falha ao carregar status de conexão');
            const data = await res.json();
            
            // Local
            const localUrl = document.getElementById('qcLocalUrl');
            if (localUrl) localUrl.innerText = data.local_url || 'http://192.168.100.55:8888';
            const localLink = document.getElementById('qcLocalLink');
            if (localLink) localLink.href = data.local_url || '#';
            const localQr = document.getElementById('qcLocalQr');
            if (localQr && data.local_qr) localQr.src = data.local_qr;

            // Tailscale
            const tsUrl = document.getElementById('qcTailscaleUrl');
            if (tsUrl) tsUrl.innerText = data.tailscale_url || 'Tailscale não detectado';
            const tsLink = document.getElementById('qcTailscaleLink');
            if (tsLink) tsLink.href = data.tailscale_url || '#';
            const tsQr = document.getElementById('qcTailscaleQr');
            if (tsQr && data.tailscale_qr) tsQr.src = data.tailscale_qr;

            // Cloudflare Tunnel
            const badge = document.getElementById('qcTunnelBadge');
            const inactiveBox = document.getElementById('qcTunnelInactiveState');
            const activeBox = document.getElementById('qcTunnelActiveState');
            const pubUrl = document.getElementById('qcPublicUrl');
            const pubLink = document.getElementById('qcPublicLink');
            const pubQr = document.getElementById('qcPublicQr');

            if (data.active && data.public_url) {
                if (badge) {
                    badge.innerText = 'Ativo (Online)';
                    badge.className = 'px-2 py-0.5 rounded-full text-[9px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30';
                }
                if (inactiveBox) inactiveBox.classList.add('hidden');
                if (activeBox) activeBox.classList.remove('hidden');
                if (pubUrl) pubUrl.innerText = data.public_url;
                if (pubLink) pubLink.href = data.public_url;
                if (pubQr && data.public_qr) pubQr.src = data.public_qr;
            } else {
                if (badge) {
                    badge.innerText = 'Inativo';
                    badge.className = 'px-2 py-0.5 rounded-full text-[9px] font-bold bg-slate-800 text-slate-400 border border-slate-700';
                }
                if (inactiveBox) inactiveBox.classList.remove('hidden');
                if (activeBox) activeBox.classList.add('hidden');
            }
        } catch (e) {
            console.error('Erro ao ler túnel:', e);
        }
    }

    async toggleSysviewTunnel(enable) {
        const btn = document.getElementById('btnToggleTunnel');
        const origText = btn ? btn.innerHTML : '';
        if (btn) {
            btn.innerHTML = `<span class="animate-spin inline-block">⏳</span> Aguarde...`;
            btn.disabled = true;
        }
        try {
            const endpoint = enable ? '/api/tunnel/start' : '/api/tunnel/stop';
            const res = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (!data.success && data.error) {
                alert('Erro ao alterar túnel: ' + data.error);
            }
            await this.loadTunnelStatus();
        } catch (e) {
            alert('Falha na comunicação: ' + e.message);
        } finally {
            if (btn) {
                btn.innerHTML = origText;
                btn.disabled = false;
            }
        }
    }

    // ---------------- 2. CENTRAL DE ALERTAS & NOTIFICAÇÕES ----------------

    async openAlertsModal() {
        const modal = document.getElementById('alertsModal');
        if (modal) modal.classList.remove('hidden');
        await this.checkWhatsAppStatus();
        await this.loadAlertsConfig();
        await this.loadIncidents();
    }

    closeAlertsModal() {
        const modal = document.getElementById('alertsModal');
        if (modal) modal.classList.add('hidden');
    }

    switchAlertTab(tab) {
        const btnCfg = document.getElementById('alertTabBtnConfig');
        const btnInc = document.getElementById('alertTabBtnIncidents');
        const contentCfg = document.getElementById('alertTabContentConfig');
        const contentInc = document.getElementById('alertTabContentIncidents');

        if (tab === 'config') {
            if (btnCfg) btnCfg.className = 'px-3 py-1.5 rounded-xl bg-slate-800 text-white text-xs font-semibold';
            if (btnInc) btnInc.className = 'px-3 py-1.5 rounded-xl bg-transparent text-slate-400 hover:text-white text-xs font-semibold';
            if (contentCfg) contentCfg.classList.remove('hidden');
            if (contentInc) contentInc.classList.add('hidden');
        } else {
            if (btnCfg) btnCfg.className = 'px-3 py-1.5 rounded-xl bg-transparent text-slate-400 hover:text-white text-xs font-semibold';
            if (btnInc) btnInc.className = 'px-3 py-1.5 rounded-xl bg-slate-800 text-white text-xs font-semibold';
            if (contentCfg) contentCfg.classList.add('hidden');
            if (contentInc) contentInc.classList.remove('hidden');
            this.loadIncidents();
        }
    }

    async loadAlertsConfig() {
        try {
            const res = await fetch('/api/alerts/config', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) return;
            const cfg = await res.json();
            
            // Geral & WhatsApp
            const en = document.getElementById('alertCfgEnabled');
            if (en) en.checked = cfg.enabled !== false;
            this.alertsCfg = cfg;
            const setText = (id, v) => { const el = document.getElementById(id); if (el) el.value = v || ''; };
            setText('alertCfgWaPhone', cfg.whatsapp_phone);
            setText('alertCfgEvoUrl', cfg.evolution_url);
            setText('alertCfgEvoKey', cfg.evolution_apikey);
            setText('alertCfgEvoInstance', cfg.evolution_instance);
            const cd = document.getElementById('alertCfgCooldown');
            if (cd) cd.value = cfg.cooldown_minutes || 15;

            // Hardware & Limiares
            const th = cfg.thresholds || {};
            const setCheck = (id, val) => { const el = document.getElementById(id); if (el) el.checked = !!val; };
            const setVal = (id, val) => { const el = document.getElementById(id); if (el && val !== undefined) el.value = val; };

            setCheck('alertCfgNotifyCpu', cfg.notify_cpu !== false);
            setVal('alertCfgCpuLimit', th.cpu_percent ?? 85);

            setCheck('alertCfgNotifyRam', cfg.notify_ram !== false);
            setVal('alertCfgRamLimit', th.ram_percent ?? 90);

            setCheck('alertCfgNotifyDisk', cfg.notify_disk !== false);
            setVal('alertCfgDiskLimit', th.disk_percent ?? 85);

            setCheck('alertCfgNotifyLoad', cfg.notify_load !== false);
            setVal('alertCfgLoadLimit', th.load_1m ?? 4.0);

            // Serviços Individuais
            const svcs = cfg.services || {};
            this.renderAlertServiceList(cfg.services || {});
            setCheck('alertCfgNotifyRecovery', cfg.notify_service_recovery !== false);

            // Segurança & Operações
            setCheck('alertCfgNotifyLogin', cfg.notify_security_login !== false);
            setCheck('alertCfgNotifyBrute', cfg.notify_security_brute !== false);
            setCheck('alertCfgNotifyBackup', cfg.notify_backup_created !== false);
            setCheck('alertCfgNotifyCleanup', cfg.notify_cleanup_done === true);
        } catch (e) {
            console.error('Erro ao ler alertas:', e);
        }
    }

    async renderAlertServiceList(svcCfg) {
        const box = document.getElementById('alertSvcList');
        if (!box) return;
        const esc = (t) => String(t ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        try {
            const res = await fetch('/api/integrations', { headers: { 'Authorization': `Bearer ${this.token}` } });
            const data = await res.json();
            const list = data.services || [];
            if (!list.length) {
                box.innerHTML = '<div class="text-[11px] text-slate-400 font-mono">Nenhum serviço encontrado.</div>';
                return;
            }
            box.innerHTML = list.map(svc => `
                <label class="p-2.5 rounded-xl bg-slate-950/70 border border-slate-800 flex items-center gap-2.5 cursor-pointer hover:bg-slate-800/40">
                    <input type="checkbox" data-svc-id="${esc(svc.id)}" ${svcCfg[svc.id] === false ? '' : 'checked'} class="rounded bg-slate-800 border-slate-700 text-emerald-500">
                    <div class="min-w-0">
                        <div class="font-bold text-slate-200 truncate">${esc(svc.name)}</div>
                        <div class="text-[10px] text-slate-400 truncate">${esc(svc.category)}</div>
                    </div>
                </label>`).join('');
        } catch (e) {
            box.innerHTML = `<div class="text-[11px] text-red-400 font-mono">${esc(e.message)}</div>`;
        }
    }

    collectAlertServiceList() {
        const out = { ...((this.alertsCfg || {}).services || {}) };
        document.querySelectorAll('#alertSvcList input[data-svc-id]').forEach(el => {
            out[el.dataset.svcId] = el.checked;
        });
        return out;
    }

    async saveAlertsConfig() {
        try {
            const getCheck = (id, def = true) => { const el = document.getElementById(id); return el ? el.checked : def; };
            const getVal = (id, def = 0) => { const el = document.getElementById(id); return el ? parseFloat(el.value) : def; };

            const payload = {
                enabled: getCheck('alertCfgEnabled', true),
                whatsapp_phone: (document.getElementById('alertCfgWaPhone')?.value || '').trim(),
                evolution_url: (document.getElementById('alertCfgEvoUrl')?.value || '').trim(),
                evolution_apikey: (document.getElementById('alertCfgEvoKey')?.value || '').trim(),
                evolution_instance: (document.getElementById('alertCfgEvoInstance')?.value || '').trim(),
                cooldown_minutes: parseInt(document.getElementById('alertCfgCooldown')?.value || '15', 10),
                channels: {
                    ...((this.alertsCfg || {}).channels || {}),
                    whatsapp: !!((document.getElementById('alertCfgEvoUrl')?.value || '').trim() && (document.getElementById('alertCfgWaPhone')?.value || '').trim()),
                },
                notify_cpu: getCheck('alertCfgNotifyCpu', true),
                notify_ram: getCheck('alertCfgNotifyRam', true),
                notify_disk: getCheck('alertCfgNotifyDisk', true),
                notify_load: getCheck('alertCfgNotifyLoad', true),
                thresholds: {
                    cpu_percent: getVal('alertCfgCpuLimit', 85),
                    ram_percent: getVal('alertCfgRamLimit', 90),
                    disk_percent: getVal('alertCfgDiskLimit', 85),
                    load_1m: getVal('alertCfgLoadLimit', 4.0),
                },
                notify_services: true,
                notify_service_recovery: getCheck('alertCfgNotifyRecovery', true),
                services: this.collectAlertServiceList(),
                notify_security_login: getCheck('alertCfgNotifyLogin', true),
                notify_security_brute: getCheck('alertCfgNotifyBrute', true),
                notify_backup_created: getCheck('alertCfgNotifyBackup', true),
                notify_cleanup_done: getCheck('alertCfgNotifyCleanup', false),
            };

            const res = await fetch('/api/alerts/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            if (data.success) {
                alert('Configurações de alerta salvas com sucesso no SysView!');
            } else {
                alert('Erro ao salvar configurações.');
            }
        } catch (e) {
            alert('Falha ao salvar: ' + e.message);
        }
    }

    async testAlertNotification() {
        const btn = document.querySelector('#alertsModal button[onclick*="testAlertNotification"]');
        const origText = btn ? btn.innerHTML : '';
        if (btn) {
            btn.disabled = true;
            btn.innerHTML = '<span>Enviando WhatsApp...</span>';
        }
        try {
            const phone = (document.getElementById('alertCfgWaPhone')?.value || '').trim();
            const evoUrl = (document.getElementById('alertCfgEvoUrl')?.value || '').trim();
            const res = await fetch('/api/alerts/test', {
                method: 'POST',
                headers: { 
                    'Authorization': `Bearer ${this.token}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    whatsapp_phone: phone,
                    evolution_url: evoUrl,
                    evolution_apikey: (document.getElementById('alertCfgEvoKey')?.value || '').trim(),
                    evolution_instance: (document.getElementById('alertCfgEvoInstance')?.value || '').trim(),
                    channels: { ...((this.alertsCfg || {}).channels || {}), whatsapp: !!(phone && evoUrl) },
                })
            });
            const data = await res.json();
            const results = data.results || {};
            if (results.whatsapp === true) {
                alert(`✔ Alerta de teste enviado com sucesso para o WhatsApp ${phone}!`);
            } else {
                alert(`✖ Falha no disparo do WhatsApp (${phone}):\n${results.whatsapp || 'Erro desconhecido'}`);
            }
        } catch (e) {
            alert('Erro ao testar alerta: ' + e.message);
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.innerHTML = origText;
            }
        }
    }

    async loadIncidents() {
        try {
            const res = await fetch('/api/alerts/incidents', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) return;
            const list = await res.json();
            
            const badge = document.getElementById('headerAlertsBadge');
            if (badge) {
                if (list.length > 0) {
                    badge.innerText = list.length;
                    badge.classList.remove('hidden');
                } else {
                    badge.classList.add('hidden');
                }
            }

            const container = document.getElementById('incidentsListContainer');
            if (!container) return;

            if (list.length === 0) {
                container.innerHTML = `<div class="text-xs text-slate-400 font-mono text-center p-4">Nenhum incidente registrado. Todos os sistemas operando normalmente.</div>`;
                return;
            }

            container.innerHTML = list.map(inc => {
                const color = inc.severity === 'critical' ? 'text-red-400 border-red-800/60 bg-red-950/40' : (inc.severity === 'warning' ? 'text-amber-400 border-amber-800/60 bg-amber-950/40' : 'text-sky-400 border-sky-800/60 bg-sky-950/40');
                const timeStr = this._formatIsoLocal(inc.timestamp);
                return `
                    <div class="p-3 rounded-xl border ${color} flex items-start justify-between gap-2">
                        <div>
                            <div class="font-bold text-xs">${inc.component} <span class="font-normal text-[11px] text-slate-400">(${timeStr})</span></div>
                            <div class="text-xs text-slate-200 mt-0.5">${inc.message}</div>
                        </div>
                        <span class="px-1.5 py-0.5 text-[9px] uppercase font-bold rounded bg-slate-900 font-mono">${inc.severity}</span>
                    </div>
                `;
            }).join('');
        } catch (e) {
            console.error('Erro ao listar incidentes:', e);
        }
    }

    async clearIncidents() {
        if (!confirm('Deseja realmente limpar todo o histórico de incidentes?')) return;
        try {
            await fetch('/api/alerts/incidents/clear', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            await this.loadIncidents();
        } catch (e) {
            alert('Erro ao limpar: ' + e.message);
        }
    }

    // ---------------- 3. MANUTENÇÃO & BACKUPS 1-CLIQUE ----------------

    async loadMaintenanceData() {
        await this.loadBackupsList();
        await this.loadGDriveBackupData();
    }

    async runSystemCleanup() {
        const btn = document.getElementById('btnRunCleanup');
        const box = document.getElementById('cleanupResultBox');
        const origText = btn ? btn.innerHTML : '';
        if (btn) {
            btn.innerHTML = `<span class="animate-spin inline-block">⏳</span> Executando limpeza segura do disco...`;
            btn.disabled = true;
        }
        if (box) box.classList.add('hidden');

        try {
            const res = await fetch('/api/maintenance/cleanup', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (box) {
                box.classList.remove('hidden');
                box.innerHTML = `
                    <div class="font-bold text-emerald-400">✔ Limpeza concluída com sucesso!</div>
                    <div class="text-slate-300 text-[11px] mt-1">${data.summary || 'Espaço liberado.'}</div>
                `;
            }
        } catch (e) {
            alert('Falha ao executar limpeza: ' + e.message);
        } finally {
            if (btn) {
                btn.innerHTML = origText;
                btn.disabled = false;
            }
        }
    }

    async createSystemBackup() {
        const btn = document.getElementById('btnCreateBackup');
        const box = document.getElementById('backupResultBox');
        const origText = btn ? btn.innerHTML : '';
        if (btn) {
            btn.innerHTML = `<span class="animate-spin inline-block">⏳</span> Gerando dump e compactando stack...`;
            btn.disabled = true;
        }
        if (box) box.classList.add('hidden');

        try {
            const res = await fetch('/api/maintenance/backup', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (data.success) {
                if (box) {
                    box.classList.remove('hidden');
                    box.innerHTML = `
                        <div class="font-bold text-sky-300">✔ Backup gerado: ${data.filename} (${data.size_mb} MB)</div>
                        <a href="${data.download_url}" class="inline-block mt-1 px-3 py-1 rounded bg-sky-600 text-white font-semibold text-[11px]">Baixar Agora</a>
                    `;
                }
                await this.loadBackupsList();
            } else {
                alert('Erro ao criar backup: ' + (data.error || 'Falha desconhecida'));
            }
        } catch (e) {
            alert('Falha ao criar backup: ' + e.message);
        } finally {
            if (btn) {
                btn.innerHTML = origText;
                btn.disabled = false;
            }
        }
    }

    async loadBackupsList() {
        try {
            const res = await fetch('/api/maintenance/backups', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) return;
            const list = await res.json();

            const badge = document.getElementById('backupCountBadge');
            if (badge) badge.innerText = `${list.length} arquivo(s)`;

            const container = document.getElementById('backupsListContainer');
            if (!container) return;

            if (list.length === 0) {
                container.innerHTML = `<div class="text-slate-400 text-xs font-mono text-center p-4">Nenhum backup encontrado. Clique em "Criar Novo Backup Agora" acima.</div>`;
                return;
            }

            container.innerHTML = list.map(b => {
                const dateStr = this._formatIsoLocal(b.created_at);
                return `
                    <div class="p-3 rounded-xl bg-slate-950/70 border border-slate-800 flex flex-wrap items-center justify-between gap-3">
                        <div class="min-w-0">
                            <div class="text-xs font-bold font-mono text-white truncate">${b.filename}</div>
                            <div class="text-[11px] text-slate-400 font-mono mt-0.5">Criado em: ${dateStr} • Tamanho: <span class="text-sky-400 font-bold">${b.size_mb} MB</span></div>
                        </div>
                        <div class="flex items-center gap-2 shrink-0">
                            <a href="${b.download_url}" class="px-3 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-xs font-semibold flex items-center gap-1 transition-all">
                                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"></path></svg>
                                <span>Baixar</span>
                            </a>
                            <button onclick="window.app.deleteSystemBackup('${b.filename}')" class="px-2.5 py-1.5 rounded-lg bg-red-950/70 hover:bg-red-900 text-red-300 border border-red-800/60 text-xs font-semibold transition-all">
                                Excluir
                            </button>
                        </div>
                    </div>
                `;
            }).join('');
        } catch (e) {
            console.error('Erro ao ler backups:', e);
        }
    }

    async deleteSystemBackup(filename) {
        if (!confirm(`Deseja realmente excluir permanentemente o arquivo de backup ${filename}?`)) return;
        try {
            const res = await fetch(`/api/maintenance/backups/${encodeURIComponent(filename)}`, {
                method: 'DELETE',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (data.success) {
                await this.loadBackupsList();
            } else {
                alert('Erro ao excluir backup.');
            }
        } catch (e) {
            alert('Falha ao excluir: ' + e.message);
        }
    }

    // ---------------- GOOGLE DRIVE BACKUP EM NUVEM ----------------

    async loadGDriveBackupData() {
        try {
            const res = await fetch('/api/maintenance/gdrive/config', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) return;
            const data = await res.json();
            this.renderGDriveStatus(data);
            await this.loadGDriveCandidateFolders();
        } catch (e) {
            console.error('Erro ao carregar dados do Google Drive:', e);
        }
    }

    renderGDriveStatus(status) {
        const badge = document.getElementById('gdriveStatusBadge');
        const authDesc = document.getElementById('gdriveAuthDesc');
        const btnConnect = document.getElementById('btnConnectGDrive');
        const btnDisconnect = document.getElementById('btnDisconnectGDrive');
        const clientIdInput = document.getElementById('gdriveClientIdInput');
        const intervalSelect = document.getElementById('gdriveIntervalSelect');
        const lastDate = document.getElementById('gdriveLastBackupDate');
        const lastDetails = document.getElementById('gdriveLastBackupDetails');
        const btnBackupNow = document.getElementById('btnGDriveBackupNow');

        if (intervalSelect && status.backup_interval_hours) {
            intervalSelect.value = String(status.backup_interval_hours);
        }
        if (clientIdInput && status.client_id) {
            clientIdInput.value = status.client_id;
        }

        // Render Status Conexão
        if (status.connected) {
            if (badge) {
                badge.innerHTML = `
                    <span class="px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30 flex items-center gap-1.5">
                        <span class="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span> Conectado: ${status.user_email || 'Google Drive'}
                    </span>
                `;
            }
            if (authDesc) {
                authDesc.innerHTML = `<span class="text-emerald-400 font-semibold">✔ Autenticado com sucesso</span> na conta Google: <strong class="text-white">${status.user_email || 'Autenticado'}</strong>`;
            }
            if (btnConnect) btnConnect.classList.add('hidden');
            if (btnDisconnect) btnDisconnect.classList.remove('hidden');
            if (btnBackupNow) btnBackupNow.disabled = false;
        } else if (status.token_expired) {
            if (badge) {
                badge.innerHTML = `
                    <span class="px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-500/20 text-amber-400 border border-amber-500/30 flex items-center gap-1.5">
                        <span class="w-2 h-2 rounded-full bg-amber-500"></span> Sessão Expirada (${status.user_email || 'Google'})
                    </span>
                `;
            }
            if (authDesc) {
                authDesc.innerHTML = `<span class="text-amber-400 font-semibold">⚠️ O token de acesso expirou.</span> Clique em <strong>"Reconectar Google Drive"</strong> para autorizar novo envio à nuvem.`;
            }
            if (btnConnect) {
                btnConnect.classList.remove('hidden');
                btnConnect.querySelector('span').innerText = 'Reconectar Google Drive';
            }
            if (btnDisconnect) btnDisconnect.classList.remove('hidden');
            if (btnBackupNow) btnBackupNow.disabled = false;
        } else {
            if (badge) {
                badge.innerHTML = `
                    <span class="px-2.5 py-1 rounded-full text-xs font-semibold bg-rose-500/20 text-rose-400 border border-rose-500/30 flex items-center gap-1.5">
                        <span class="w-2 h-2 rounded-full bg-rose-500"></span> Desconectado do Google
                    </span>
                `;
            }
            if (authDesc) {
                authDesc.innerText = 'Para sincronizar e salvar os backups na nuvem, autorize sua conta Google clicando ao lado.';
            }
            if (btnConnect) {
                btnConnect.classList.remove('hidden');
                btnConnect.querySelector('span').innerText = 'Fazer Login com Google';
            }
            if (btnDisconnect) btnDisconnect.classList.add('hidden');
        }

        // Render Status do Último Backup
        if (lastDate && lastDetails) {
            if (status.last_backup_time) {
                lastDate.innerText = this._formatIsoLocal(status.last_backup_time);
                let details = `<span class="text-emerald-400">✔ ${status.last_backup_file || 'Backup'}</span>`;
                if (status.last_backup_size_mb) details += ` (${status.last_backup_size_mb} MB)`;
                if (status.last_backup_link) {
                    details += ` • <a href="${status.last_backup_link}" target="_blank" class="text-sky-400 hover:underline">Abrir no Google Drive ↗</a>`;
                }
                lastDetails.innerHTML = details;
            } else if (status.last_backup_error) {
                lastDate.innerText = 'Falha';
                lastDetails.innerHTML = `<span class="text-rose-400">Erro no último backup: ${status.last_backup_error}</span>`;
            } else {
                lastDate.innerText = 'Nenhum backup recente';
                lastDetails.innerText = 'Selecione as pastas e clique em "Fazer Backup Agora" para testar.';
            }
        }

        // Exibir URI de callback correta para configuração no console
        const redirectDisplay = document.getElementById('gdriveRedirectUriDisplay');
        if (redirectDisplay) {
            redirectDisplay.innerText = window.location.origin + '/api/maintenance/gdrive/callback';
        }
    }

    toggleGDriveCredentialsModal() {
        const drawer = document.getElementById('gdriveCredentialsDrawer');
        if (drawer) {
            drawer.classList.toggle('hidden');
        }
    }

    async saveGDriveCredentials() {
        const clientId = document.getElementById('gdriveClientIdInput')?.value.trim();
        const clientSecret = document.getElementById('gdriveClientSecretInput')?.value.trim();

        if (!clientId) {
            alert('Por favor informe o Client ID do Google Cloud.');
            return;
        }

        try {
            const res = await fetch('/api/maintenance/gdrive/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({
                    client_id: clientId,
                    client_secret: clientSecret || undefined
                })
            });
            const data = await res.json();
            if (data.success) {
                alert('Credenciais salvas com sucesso! Agora você pode conectar sua conta Google.');
                this.toggleGDriveCredentialsModal();
                await this.loadGDriveBackupData();
            } else {
                alert('Erro ao salvar credenciais.');
            }
        } catch (e) {
            alert('Erro: ' + e.message);
        }
    }

    async startGDriveOAuth() {
        try {
            await this.initFirebase();

            // Opção 1: Login com Google via Firebase com escopo do Google Drive
            if (window._firebaseInitialized && window.firebase && firebase.auth) {
                const provider = new firebase.auth.GoogleAuthProvider();
                provider.addScope('https://www.googleapis.com/auth/drive.file');
                provider.setCustomParameters({ prompt: 'consent select_account', access_type: 'offline' });

                const result = await firebase.auth().signInWithPopup(provider);
                const credential = result.credential;

                if (credential && credential.accessToken) {
                    const saveRes = await fetch('/api/maintenance/gdrive/config', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'Authorization': `Bearer ${this.token}`
                        },
                        body: JSON.stringify({
                            access_token: credential.accessToken,
                            user_email: result.user.email
                        })
                    });
                    const saveData = await saveRes.json();
                    if (saveData.success) {
                        alert(`✔ Google Drive conectado com sucesso!\nConta: ${result.user.email}`);
                        await this.loadGDriveBackupData();
                        return;
                    }
                }
            }

            // Opção 2 (Fluxo OAuth 2.0 Web do Google Cloud)
            const redirectUri = window.location.origin + '/';
            const res = await fetch(`/api/maintenance/gdrive/auth-url?redirect_uri=${encodeURIComponent(redirectUri)}`, {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (data && data.auth_url) {
                window.open(data.auth_url, '_blank', 'width=550,height=650');
            } else {
                alert('Erro ao gerar autorização do Google Drive: ' + (data.detail || 'Verifique'));
            }
        } catch (e) {
            console.error('Erro na conexão com Google Drive:', e);
            alert('Falha na conexão com Google: ' + e.message);
        }
    }

    async exchangeGDriveCode(code, redirectUri) {
        try {
            const res = await fetch('/api/maintenance/gdrive/exchange-code', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ code: code, redirect_uri: redirectUri })
            });
            const data = await res.json();
            if (data.success) {
                alert(`Conectado com sucesso ao Google Drive: ${data.user_email || ''}!`);
                await this.loadGDriveBackupData();
            } else {
                alert('Erro na troca de código Google: ' + (data.error || 'Código inválido'));
            }
        } catch (e) {
            alert('Erro: ' + e.message);
        }
    }

    async disconnectGDrive() {
        if (!confirm('Deseja realmente desconectar sua conta do Google Drive? Os backups agendados para a nuvem serão pausados.')) return;
        try {
            const res = await fetch('/api/maintenance/gdrive/disconnect', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (data.success) {
                await this.loadGDriveBackupData();
            }
        } catch (e) {
            alert('Erro ao desconectar: ' + e.message);
        }
    }

    async loadGDriveCandidateFolders() {
        const container = document.getElementById('gdriveFoldersList');
        if (!container) return;

        try {
            const res = await fetch('/api/maintenance/gdrive/folders', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) {
                container.innerHTML = `<div class="text-rose-400 text-xs p-3">Erro ao buscar pastas do servidor.</div>`;
                return;
            }
            const folders = await res.json();
            if (!folders || folders.length === 0) {
                container.innerHTML = `<div class="text-slate-400 text-xs p-3">Nenhuma pasta cadastrada. Adicione uma pasta personalizada abaixo.</div>`;
                return;
            }

            container.innerHTML = folders.map((f, idx) => {
                const isChecked = f.selected ? 'checked' : '';
                const borderClass = f.selected ? 'border-emerald-500/50 bg-emerald-950/20' : 'border-slate-800 bg-slate-950/80';
                return `
                    <label class="flex items-start gap-3 p-2.5 rounded-xl border ${borderClass} hover:border-emerald-500/60 transition cursor-pointer select-none">
                        <input type="checkbox" value="${f.path}" ${isChecked} onchange="window.app.toggleGDriveFolderSelection(this)" class="mt-1 w-4 h-4 rounded border-slate-700 text-emerald-500 focus:ring-emerald-500 focus:ring-offset-slate-900 cursor-pointer">
                        <div class="flex-1 min-w-0">
                            <div class="flex items-center justify-between gap-2">
                                <span class="text-xs font-bold text-white flex items-center gap-1.5">
                                    <span>${f.path.endsWith('.env') ? '📄' : '📁'}</span>
                                    <span>${f.name}</span>
                                </span>
                                ${f.exists 
                                    ? '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">Disponível</span>' 
                                    : '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-800 text-slate-400">Opcional</span>'
                                }
                            </div>
                            <div class="text-[11px] font-mono text-emerald-400/90 truncate mt-0.5">${f.path}</div>
                            <div class="text-[10px] text-slate-400 mt-0.5">${f.description || 'Item selecionável para backup'}</div>
                        </div>
                    </label>
                `;
            }).join('');
        } catch (e) {
            console.error('Erro ao listar pastas candidatas:', e);
            container.innerHTML = `<div class="text-rose-400 text-xs p-3">Falha: ${e.message}</div>`;
        }
    }

    async selectAllGDriveFolders(checkAll = true) {
        const checkboxes = document.querySelectorAll('#gdriveFoldersList input[type="checkbox"]');
        const selectedFolders = [];
        checkboxes.forEach(cb => {
            cb.checked = checkAll;
            const parent = cb.closest('label');
            if (parent) {
                if (checkAll) {
                    parent.classList.remove('border-slate-800', 'bg-slate-950/80');
                    parent.classList.add('border-emerald-500/50', 'bg-emerald-950/20');
                } else {
                    parent.classList.add('border-slate-800', 'bg-slate-950/80');
                    parent.classList.remove('border-emerald-500/50', 'bg-emerald-950/20');
                }
            }
            if (checkAll) selectedFolders.push(cb.value);
        });

        try {
            await fetch('/api/maintenance/gdrive/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ folders_to_backup: selectedFolders })
            });
            this.showToast(checkAll ? 'Todas as pastas foram marcadas.' : 'Todas as pastas foram desmarcadas.', 'info');
        } catch (e) {
            console.error('Erro ao atualizar seleção:', e);
        }
    }

    async toggleGDriveFolderSelection(checkbox) {
        const parent = checkbox.closest('label');
        if (parent) {
            if (checkbox.checked) {
                parent.classList.remove('border-slate-800', 'bg-slate-950/80');
                parent.classList.add('border-emerald-500/50', 'bg-emerald-950/20');
            } else {
                parent.classList.add('border-slate-800', 'bg-slate-950/80');
                parent.classList.remove('border-emerald-500/50', 'bg-emerald-950/20');
            }
        }

        const checkboxes = document.querySelectorAll('#gdriveFoldersList input[type="checkbox"]');
        const selectedFolders = [];
        checkboxes.forEach(cb => {
            if (cb.checked) selectedFolders.push(cb.value);
        });

        try {
            await fetch('/api/maintenance/gdrive/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ folders_to_backup: selectedFolders })
            });
        } catch (e) {
            console.error('Erro ao atualizar seleção de pastas:', e);
        }
    }

    async addCustomFolderToBackup() {
        const input = document.getElementById('customFolderPathInput');
        const val = input ? input.value.trim() : '';
        if (!val) {
            alert('Por favor digite o caminho absoluto da pasta (Ex: /var/www ou /etc/nginx).');
            return;
        }

        const checkboxes = document.querySelectorAll('#gdriveFoldersList input[type="checkbox"]');
        const selectedFolders = [];
        checkboxes.forEach(cb => {
            if (cb.checked) selectedFolders.push(cb.value);
        });
        if (!selectedFolders.includes(val)) {
            selectedFolders.push(val);
        }

        try {
            await fetch('/api/maintenance/gdrive/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ folders_to_backup: selectedFolders })
            });
            input.value = '';
            await this.loadGDriveCandidateFolders();
            this.showToast(`Pasta ${val} incluída com sucesso!`, 'success');
        } catch (e) {
            alert('Erro ao incluir pasta: ' + e.message);
        }
    }

    async updateGDriveInterval(hours) {
        try {
            await fetch('/api/maintenance/gdrive/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${this.token}`
                },
                body: JSON.stringify({ backup_interval_hours: parseInt(hours, 10) })
            });
            this.showToast('Intervalo de backup atualizado!', 'success');
        } catch (e) {
            console.error('Erro ao atualizar intervalo:', e);
        }
    }

    async triggerGDriveBackupNow() {
        const btn = document.getElementById('btnGDriveBackupNow');
        const btnText = document.getElementById('btnGDriveBackupNowText');
        const origText = btnText ? btnText.innerText : 'Fazer Backup Agora';

        const progressPanel = document.getElementById('gdriveProgressPanel');
        const progressBar = document.getElementById('gdriveProgressBar');
        const progressPercent = document.getElementById('gdriveProgressPercent');
        const progressStepTitle = document.getElementById('gdriveProgressStepTitle');
        const progressStatusText = document.getElementById('gdriveProgressStatusText');

        const stepDump = document.getElementById('stepDump');
        const stepCompress = document.getElementById('stepCompress');
        const stepUpload = document.getElementById('stepUpload');

        if (btn) btn.disabled = true;
        if (progressPanel) progressPanel.classList.remove('hidden');

        const setStep = (step, percent, text, detail) => {
            if (progressBar) progressBar.style.width = `${percent}%`;
            if (progressPercent) progressPercent.innerText = `${percent}%`;
            if (progressStepTitle) progressStepTitle.innerHTML = `<span class="animate-spin inline-block">⏳</span> ${text}`;
            if (progressStatusText) progressStatusText.innerText = detail;

            // Reset classes
            [stepDump, stepCompress, stepUpload].forEach(el => {
                if (!el) return;
                el.classList.remove('border-emerald-500', 'text-emerald-400', 'bg-emerald-950/40');
                el.classList.add('border-slate-800', 'text-slate-400');
            });

            if (step >= 1 && stepDump) {
                stepDump.classList.add('border-emerald-500', 'text-emerald-400', 'bg-emerald-950/40');
                stepDump.querySelector('.step-icon').innerText = step > 1 ? '✅' : '⏳';
            }
            if (step >= 2 && stepCompress) {
                stepCompress.classList.add('border-emerald-500', 'text-emerald-400', 'bg-emerald-950/40');
                stepCompress.querySelector('.step-icon').innerText = step > 2 ? '✅' : '⏳';
            }
            if (step >= 3 && stepUpload) {
                stepUpload.classList.add('border-emerald-500', 'text-emerald-400', 'bg-emerald-950/40');
                stepUpload.querySelector('.step-icon').innerText = step > 3 ? '✅' : '⏳';
            }
        };

        try {
            // Etapa 1: Gerando dump e copiando arquivos selecionados
            setStep(1, 20, 'Etapa 1/3: Copiando dados...', 'Copiando as pastas selecionadas do servidor...');

            // Animação de progresso enquanto a requisição roda
            let currentPct = 25;
            const progressTimer = setInterval(() => {
                if (currentPct < 70) {
                    currentPct += 5;
                    setStep(2, currentPct, 'Etapa 2/3: Compactando arquivo .tar.gz...', `Compactando diretórios selecionados (${currentPct}%)...`);
                } else if (currentPct < 90) {
                    currentPct += 2;
                    setStep(3, currentPct, 'Etapa 3/3: Enviando ao Google Drive...', `Fazendo upload multipart para pasta SysView_Server_Backups no Drive (${currentPct}%)...`);
                }
            }, 700);

            const res = await fetch('/api/maintenance/gdrive/backup-now', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            clearInterval(progressTimer);

            const data = await res.json();
            if (data.success) {
                setStep(4, 100, 'Processo Concluído com Sucesso!', `Arquivo: ${data.filename} (${data.size_mb} MB)`);
                if (stepUpload) stepUpload.querySelector('.step-icon').innerText = '✅';

                let msg = `✔ Backup gerado e compactado com sucesso!\nArquivo: ${data.filename}\nTamanho: ${data.size_mb} MB\nPastas incluídas: ${data.items_count || 0}`;
                if (data.gdrive_upload && data.gdrive_upload.success) {
                    msg += `\n\n☁ ENVIADO AO GOOGLE DRIVE!\nPasta: SysView_Server_Backups\nID: ${data.gdrive_upload.file_id}`;
                } else if (data.gdrive_upload && !data.gdrive_upload.success) {
                    msg += `\n\n⚠️ Erro no envio ao Google Drive: ${data.gdrive_upload.error}`;
                } else {
                    msg += `\n\n⚠️ Google Drive não conectado. O backup foi salvo localmente. Clique em 'Fazer Login com Google' para enviar à nuvem.`;
                }

                alert(msg);
                await this.loadGDriveBackupData();
                await this.loadBackupsList();
            } else {
                setStep(0, 0, 'Erro no Processo', data.error || 'Falha ao executar backup.');
                alert('Erro ao executar backup: ' + (data.error || 'Falha no backup'));
            }
        } catch (e) {
            alert('Falha na comunicação com o servidor: ' + e.message);
        } finally {
            if (btn) btn.disabled = false;
            if (btnText) btnText.innerText = origText;
        }
    }

    // ---------------- SOBRE O SISTEMA & HARDWARE ----------------

    async loadHardwareSpecs(forceRefresh = false) {
        const titleEl = document.getElementById('hwHostTitle');
        const qCpuModel = document.getElementById('hwQuickCpuModel');
        const qRamTotal = document.getElementById('hwQuickRamTotal');
        const qDiskTotal = document.getElementById('hwQuickDiskTotal');
        if (qCpuModel && forceRefresh) qCpuModel.innerText = 'Carregando...';
        if (qRamTotal && forceRefresh) qRamTotal.innerText = 'Carregando...';
        if (qDiskTotal && forceRefresh) qDiskTotal.innerText = 'Carregando...';

        try {
            const token = this.token || localStorage.getItem('sysview_token') || '';
            const res = await fetch('/api/system/hardware', {
                headers: { 'Authorization': `Bearer ${token}` }
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            this.renderHardwareSpecs(data);
        } catch (e) {
            console.error('Erro ao carregar hardware:', e);
            if (titleEl) titleEl.innerText = 'Sobre o Sistema (Erro ao carregar dados)';
        }
    }

    renderHardwareSpecs(data) {
        if (!data) return;

        const hw = data.hardware || {};
        const cpu = data.cpu || {};
        const mem = data.memory || {};
        const storage = data.storage || {};
        const net = data.network || {};
        const os = data.os || {};

        // 1. Cabeçalho & Badges
        const titleEl = document.getElementById('hwHostTitle');
        if (titleEl) {
            titleEl.innerText = `${os.name || 'Linux'} • ${net.hostname || 'Host'}`;
        }
        const subtitleEl = document.getElementById('hwHostSubtitle');
        if (subtitleEl) {
            subtitleEl.innerText = `Kernel ${os.kernel || '--'} • Ativo há ${os.uptime_str || '--'} • Topologia ${cpu.architecture || 'x86_64'}`;
        }
        const cloudBadge = document.getElementById('hwCloudBadge');
        if (cloudBadge) {
            if (hw.is_cloud_azure) {
                cloudBadge.className = 'px-2 py-0.5 rounded-full text-[10px] font-bold bg-sky-950/90 text-sky-400 border border-sky-800/60 flex items-center gap-1';
                cloudBadge.innerHTML = '<span>☁️</span> Microsoft Azure VM';
            } else if (hw.virtualization && !hw.virtualization.toLowerCase().includes('bare-metal')) {
                cloudBadge.className = 'px-2 py-0.5 rounded-full text-[10px] font-bold bg-purple-950/90 text-purple-300 border border-purple-800/60 flex items-center gap-1';
                cloudBadge.innerHTML = `<span>⚡</span> VM (${hw.virtualization})`;
            } else {
                cloudBadge.className = 'px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-950/90 text-emerald-300 border border-emerald-800/60 flex items-center gap-1';
                cloudBadge.innerHTML = '<span>🖥️</span> Bare-metal Físico';
            }
        }

        // 2. Cards Rápidos de Topo
        const qCpuModel = document.getElementById('hwQuickCpuModel');
        if (qCpuModel) qCpuModel.innerText = cpu.model || 'Processador';
        const qCpuCores = document.getElementById('hwQuickCpuCores');
        if (qCpuCores) qCpuCores.innerText = `${cpu.logical_cores || 1} vCPUs`;
        const qCpuArch = document.getElementById('hwQuickCpuArch');
        if (qCpuArch) qCpuArch.innerText = `${cpu.architecture || 'x86_64'} • ${cpu.physical_cores || 1} Físicos`;

        const qRamTotal = document.getElementById('hwQuickRamTotal');
        if (qRamTotal) qRamTotal.innerText = `${mem.ram_total_gb || 0} GB RAM`;
        const qRamPercent = document.getElementById('hwQuickRamPercent');
        if (qRamPercent) qRamPercent.innerText = `${mem.ram_percent || 0}%`;
        const qRamAvail = document.getElementById('hwQuickRamAvail');
        if (qRamAvail) qRamAvail.innerText = `${mem.ram_available_gb || 0} GB livres (${mem.ram_used_gb || 0} GB em uso)`;

        // Partição Raiz para card rápido
        const rootPart = (storage.partitions || []).find(p => p.mountpoint === '/') || (storage.partitions || [])[0] || {};
        const qDiskTotal = document.getElementById('hwQuickDiskTotal');
        if (qDiskTotal) qDiskTotal.innerText = `${rootPart.total_gb || 0} GB (${rootPart.device || 'Raiz'})`;
        const qDiskPercent = document.getElementById('hwQuickDiskPercent');
        if (qDiskPercent) qDiskPercent.innerText = `${rootPart.percent || 0}%`;
        const qDiskFree = document.getElementById('hwQuickDiskFree');
        if (qDiskFree) qDiskFree.innerText = `${rootPart.free_gb || 0} GB livres (${rootPart.used_gb || 0} GB usados)`;

        const qOsName = document.getElementById('hwQuickOsName');
        if (qOsName) qOsName.innerText = os.name || 'Linux';
        const qKernel = document.getElementById('hwQuickKernel');
        if (qKernel) qKernel.innerText = `Kernel ${os.kernel || '--'}`;
        const qUptime = document.getElementById('hwQuickUptime');
        if (qUptime) qUptime.innerText = os.uptime_str || '--';

        // 3. Bloco Identificação & Chassis
        const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.innerText = val || '--'; };
        setTxt('hwVendor', hw.vendor);
        setTxt('hwProductModel', hw.model);
        setTxt('hwVirtualization', hw.virtualization);
        setTxt('hwBoard', hw.board || 'Padrão da plataforma');
        setTxt('hwBiosVer', hw.bios_version);
        setTxt('hwBiosDate', hw.bios_date);

        // 4. Bloco Processador Detalhado
        setTxt('hwCpuFullName', cpu.model);
        setTxt('hwCpuCoresDetail', `${cpu.physical_cores || 1} núcleos físicos / ${cpu.logical_cores || 1} threads (${cpu.threads_per_core || 1}x por núcleo)`);
        
        let freqStr = '--';
        if (cpu.freq_current_mhz) {
            freqStr = `${(cpu.freq_current_mhz / 1000).toFixed(2)} GHz`;
            if (cpu.freq_max_mhz) freqStr += ` (Max: ${(cpu.freq_max_mhz / 1000).toFixed(2)} GHz)`;
        }
        setTxt('hwCpuFreqDetail', freqStr);

        const loadList = cpu.load_avg || [0, 0, 0];
        setTxt('hwCpuLoadDetail', `${loadList[0]} (1m), ${loadList[1]} (5m), ${loadList[2]} (15m)`);

        // Features pills
        const featContainer = document.getElementById('hwCpuFeaturesPills');
        if (featContainer) {
            const feats = cpu.features || [];
            if (feats.length > 0) {
                featContainer.innerHTML = feats.map(f => 
                    `<span class="px-2 py-0.5 rounded bg-emerald-950/60 border border-emerald-800/40 text-[10px] text-emerald-300 font-mono">${f}</span>`
                ).join('');
            } else {
                featContainer.innerHTML = `<span class="text-[10px] text-slate-500 font-mono">Nenhum recurso especial mapeado</span>`;
            }
        }

        // 5. Tabela de Armazenamento
        const tbody = document.getElementById('hwDisksTableBody');
        if (tbody) {
            const parts = storage.partitions || [];
            if (parts.length === 0) {
                tbody.innerHTML = `<tr><td colspan="7" class="py-3 text-center text-slate-500 font-sans">Nenhuma partição encontrada.</td></tr>`;
            } else {
                tbody.innerHTML = parts.map(p => {
                    const pct = p.percent || 0;
                    const barColor = pct > 85 ? 'bg-red-500' : (pct > 70 ? 'bg-amber-500' : 'bg-emerald-500');
                    return `
                        <tr class="hover:bg-slate-800/30 transition-colors">
                            <td class="py-2.5 font-bold text-white flex items-center gap-1.5">
                                <span class="text-xs">💾</span> ${p.device}
                            </td>
                            <td class="py-2.5 text-slate-300 font-semibold">${p.mountpoint}</td>
                            <td class="py-2.5 text-slate-400 uppercase text-[11px]">${p.fstype}</td>
                            <td class="py-2.5 text-slate-200 font-bold">${p.total_gb} GB</td>
                            <td class="py-2.5 text-slate-400">${p.used_gb} GB</td>
                            <td class="py-2.5 text-emerald-400 font-semibold">${p.free_gb} GB</td>
                            <td class="py-2.5 text-right">
                                <div class="flex items-center justify-end gap-2">
                                    <div class="w-16 h-2 rounded-full bg-slate-800 overflow-hidden shrink-0">
                                        <div class="h-full ${barColor}" style="width: ${pct}%"></div>
                                    </div>
                                    <span class="w-9 text-right font-bold text-xs ${pct > 85 ? 'text-red-400' : (pct > 70 ? 'text-amber-400' : 'text-slate-300')}">${pct}%</span>
                                </div>
                            </td>
                        </tr>
                    `;
                }).join('');
            }
        }

        // 6. Interfaces de Rede
        const netContainer = document.getElementById('hwNetworkCardsGrid');
        const hostBadge = document.getElementById('hwHostnameBadge');
        if (hostBadge) hostBadge.innerText = `Host: ${net.hostname || 'Servidor'}`;

        if (netContainer) {
            const ifaces = net.interfaces || [];
            if (ifaces.length === 0) {
                netContainer.innerHTML = `<div class="p-3 text-xs text-slate-500">Nenhuma interface de rede detectada.</div>`;
            } else {
                netContainer.innerHTML = ifaces.map(iface => {
                    const isUp = iface.is_up;
                    const statusBadge = isUp 
                        ? `<span class="px-1.5 py-0.5 rounded text-[9px] font-bold bg-emerald-950 text-emerald-400 border border-emerald-800/60">ONLINE</span>`
                        : `<span class="px-1.5 py-0.5 rounded text-[9px] font-bold bg-slate-800 text-slate-400 border border-slate-700/60">DOWN</span>`;
                    
                    const ips = (iface.ipv4 || []).join(', ') || 'Nenhum IPv4';
                    const mac = iface.mac || '--';
                    const speed = iface.speed_mbps ? `${iface.speed_mbps} Mbps` : 'Virtual / Dinâmica';

                    let icon = '🌐';
                    if (iface.name.includes('tailscale')) icon = '🔒';
                    else if (iface.name.includes('docker')) icon = '🐳';
                    else if (iface.name === 'lo') icon = '🔄';

                    return `
                        <div class="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800/80 space-y-2">
                            <div class="flex items-center justify-between">
                                <div class="flex items-center gap-1.5 font-bold text-white text-xs">
                                    <span>${icon}</span>
                                    <span>${iface.name}</span>
                                </div>
                                ${statusBadge}
                            </div>
                            <div class="space-y-1 text-[11px] font-mono">
                                <div class="text-emerald-400 font-semibold truncate" title="${ips}">IP: ${ips}</div>
                                <div class="text-slate-400 text-[10px] truncate">MAC: ${mac}</div>
                                <div class="text-slate-500 text-[10px]">Velocidade: ${speed}</div>
                            </div>
                        </div>
                    `;
                }).join('');
            }
        }
    }


    // ---------------- WHATSAPP & EVOLUTION API MONITOR & QR ----------------

    async checkWhatsAppStatus() {
        try {
            const res = await fetch('/api/alerts/whatsapp/status', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            if (!res.ok) return;
            const data = await res.json();
            
            const badge = document.getElementById('alertModalWaStatusBadge');
            const qrBtn = document.getElementById('btnOpenWaQr');
            
            if (badge) {
                if (data.status === 'connected' || data.status === 'open') {
                    badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30';
                    badge.innerHTML = `● Conectado (${data.instance || 'whatsapp'})`;
                    if (qrBtn) qrBtn.classList.add('hidden');
                } else if (data.available) {
                    badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500/20 text-amber-400 border border-amber-500/30';
                    badge.innerHTML = `⚠️ Aguardando Conexão (${data.instance || 'whatsapp'})`;
                    if (qrBtn) qrBtn.classList.remove('hidden');
                } else {
                    badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-semibold bg-red-500/20 text-red-400 border border-red-500/30';
                    badge.innerHTML = '● Evolution API Offline';
                    if (qrBtn) qrBtn.classList.add('hidden');
                }
            }
        } catch (e) {
            console.error('Erro ao verificar status do WhatsApp:', e);
        }
    }

    toggleWhatsAppQrModal(open) {
        const modal = document.getElementById('waQrCodeModal');
        if (!modal) return;
        if (open) {
            modal.classList.remove('hidden');
            this.fetchWhatsAppQr();
        } else {
            modal.classList.add('hidden');
        }
    }

    async fetchWhatsAppQr() {
        const img = document.getElementById('waQrCodeImg');
        const loading = document.getElementById('waQrLoading');
        if (img) img.classList.add('hidden');
        if (loading) loading.classList.remove('hidden');

        try {
            const res = await fetch('/api/alerts/whatsapp/qr', {
                headers: { 'Authorization': `Bearer ${this.token}` }
            });
            const data = await res.json();
            if (data.success && data.base64) {
                if (img) {
                    img.src = data.base64;
                    img.classList.remove('hidden');
                }
                if (loading) loading.classList.add('hidden');
            } else {
                if (loading) loading.innerText = 'Falha ao gerar QR Code: ' + (data.error || 'Instância ocupada');
            }
        } catch (e) {
            if (loading) loading.innerText = 'Erro ao buscar QR: ' + e.message;
        }
    }

}

window.app = new App();

document.addEventListener('DOMContentLoaded', () => {
    window.app.init();

    // Form de credenciais
    document.getElementById('loginForm')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const u = document.getElementById('loginUser').value.trim();
        const p = document.getElementById('loginPassword').value;
        if (u && p) {
            window.app.login(u, p);
        }
    });

    // Form de código 2FA
    document.getElementById('login2faForm')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const code = document.getElementById('loginTotpCode').value.trim();
        if (code) {
            window.app.submit2faLogin(code);
        }
    });

    // Form de configuração obrigatória de 2FA
    document.getElementById('login2faSetupForm')?.addEventListener('submit', (e) => {
        e.preventDefault();
        const code = document.getElementById('loginSetupTotpCode').value.trim();
        if (code) {
            window.app.submit2faSetup(code);
        }
    });
});
