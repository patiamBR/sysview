/**
 * SysView - Interactive Web Terminal Module (xterm.js + PTY + Tmux)
 */

class TerminalController {
    constructor() {
        this.tabs = [];
        this.activeTabId = null;
        this.isFullscreen = false;
        const defaultFont = window.innerWidth < 640 ? '12' : '14';
        this.fontSize = parseInt(localStorage.getItem('sysview_term_font') || defaultFont);
        this.currentTheme = localStorage.getItem('sysview_term_theme_v3') || 'carvao';

        this.themes = {
            carvao: {
                background: '#101214',
                foreground: '#d5d8dc',
                cursor: '#4f9d94',
                selectionBackground: 'rgba(79, 157, 148, 0.25)',
                black: '#181b1e',
                red: '#c96a6a',
                green: '#6fae7c',
                yellow: '#d1a85a',
                blue: '#6c8ebf',
                magenta: '#c47c8e',
                cyan: '#4f9d94',
                white: '#d5d8dc'
            },
            grafite: {
                background: '#101317',
                foreground: '#c9ced6',
                cursor: '#9fb3c8',
                selectionBackground: 'rgba(127, 156, 187, 0.25)',
                black: '#1c1f24',
                red: '#bd7b7b',
                green: '#8fb59a',
                yellow: '#c9b57f',
                blue: '#7f9cbb',
                magenta: '#a29bc0',
                cyan: '#7fadb6',
                white: '#c9ced6'
            },
            dracula: {
                background: '#0c1220',
                foreground: '#f8f8f2',
                cursor: '#f8f8f2',
                selectionBackground: 'rgba(255, 255, 255, 0.2)',
                black: '#21222c',
                red: '#ff5555',
                green: '#50fa7b',
                yellow: '#f1fa8c',
                blue: '#bd93f9',
                magenta: '#ff79c6',
                cyan: '#8be9fd',
                white: '#f8f8f2'
            },
            monokai: {
                background: '#0f141c',
                foreground: '#f8f8f2',
                cursor: '#f8f8f0',
                selectionBackground: '#49483e',
                black: '#272822',
                red: '#f92672',
                green: '#a6e22e',
                yellow: '#f4bf75',
                blue: '#66d9ef',
                magenta: '#ae81ff',
                cyan: '#a1efe4',
                white: '#f8f8f2'
            },
            onedark: {
                background: '#0a0e17',
                foreground: '#abb2bf',
                cursor: '#528bff',
                selectionBackground: '#3e4451',
                black: '#1e2227',
                red: '#e06c75',
                green: '#98c379',
                yellow: '#e5c07b',
                blue: '#61afef',
                magenta: '#c678dd',
                cyan: '#56b6c2',
                white: '#abb2bf'
            }
        };
    }

    init() {
        // Sincronizar selects com o estado salvo
        const fontSelect = document.getElementById('termFontSizeSelect');
        if (fontSelect) {
            fontSelect.value = String(this.fontSize);
            fontSelect.addEventListener('change', (e) => {
                this.setFontSize(parseInt(e.target.value));
            });
        }

        const themeSelect = document.getElementById('termThemeSelect');
        if (themeSelect) {
            themeSelect.value = this.currentTheme;
            themeSelect.addEventListener('change', (e) => {
                this.setTheme(e.target.value);
            });
        }

        // Redimensionar terminal automaticamente (janela, teclado mobile e fullscreen)
        window.addEventListener('resize', () => this.fitActiveTerminal());
        if (window.visualViewport) {
            window.visualViewport.addEventListener('resize', () => this.fitActiveTerminal());
        }
        const termContainer = document.getElementById('terminalContainers');
        if (termContainer && typeof ResizeObserver !== 'undefined') {
            new ResizeObserver(() => this.fitActiveTerminal()).observe(termContainer);
        }
    }

    createTab(title = null) {
        const tabId = 'term_' + Date.now().toString(36);
        const tabNumber = this.tabs.length + 1;
        const tabTitle = title || `Sessão ${tabNumber}`;

        const tabData = {
            id: tabId,
            title: tabTitle,
            term: null,
            fitAddon: null,
            socket: null,
            containerEl: null
        };

        this.tabs.push(tabData);
        this.renderTabHeaders();
        this.createTerminalInstance(tabData);
        this.switchTab(tabId);
    }

    createTerminalInstance(tabData) {
        const container = document.getElementById('terminalContainers');
        if (!container) return;

        // Cria elemento DOM exclusivo para esta aba
        const termWrapper = document.createElement('div');
        termWrapper.id = `wrapper_${tabData.id}`;
        termWrapper.className = 'w-full h-full p-2';
        container.appendChild(termWrapper);
        tabData.containerEl = termWrapper;

        // Instancia o xterm.js
        const term = new Terminal({
            cursorBlink: true,
            fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
            fontSize: this.fontSize,
            lineHeight: 1.25,
            theme: this.themes[this.currentTheme] || this.themes.carvao,
            allowTransparency: true,
            scrollback: 10000,
            smoothScrollDuration: 100
        });

        const fitAddon = new FitAddon.FitAddon();
        term.loadAddon(fitAddon);
        term.open(termWrapper);

        tabData.term = term;
        tabData.fitAddon = fitAddon;

        // Focar e abrir teclado virtual no celular ao tocar no quadrado do terminal
        termWrapper.addEventListener('click', () => {
            term.focus();
        });
        termWrapper.addEventListener('touchend', (e) => {
            term.focus();
        });

        // Conectar ao WebSocket do backend
        this.connectSocket(tabData);

        // Enviar dados digitados para o WebSocket
        term.onData((data) => {
            if (tabData.socket && tabData.socket.readyState === WebSocket.OPEN) {
                tabData.socket.send(data);
            }
        });
    }

    connectSocket(tabData) {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const token = window.app?.token || localStorage.getItem('sysview_token');
        const clientTz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'America/Manaus';
        const url = `${protocol}//${window.location.host}/ws/terminal?session_id=${tabData.id}&token=${token}&cols=${tabData.term.cols}&rows=${tabData.term.rows}&tz=${encodeURIComponent(clientTz)}`;

        const socket = new WebSocket(url);
        tabData.socket = socket;

        socket.onopen = () => {
            tabData.term.write('\r\n\x1b[32m✔ Conectado com sucesso ao shell do Ubuntu Server (sessão persistente tmux ativa)\x1b[0m\r\n\r\n');
            this.fitActiveTerminal();
        };

        socket.onmessage = (event) => {
            tabData.term.write(event.data);
        };

        socket.onclose = () => {
            tabData.term.write('\r\n\x1b[31m✕ Sessão do terminal desconectada.\x1b[0m\r\n');
        };

        socket.onerror = () => {
            tabData.term.write('\r\n\x1b[31m✕ Erro na conexão com o terminal.\x1b[0m\r\n');
        };
    }

    switchTab(tabId) {
        this.activeTabId = tabId;

        // Alternar containers visíveis
        this.tabs.forEach(t => {
            if (t.containerEl) {
                if (t.id === tabId) {
                    t.containerEl.style.display = 'block';
                } else {
                    t.containerEl.style.display = 'none';
                }
            }
        });

        this.renderTabHeaders();

        // Dar foco e redimensionar após troca de aba
        setTimeout(() => {
            this.fitActiveTerminal();
            const activeTab = this.tabs.find(t => t.id === tabId);
            activeTab?.term?.focus();
        }, 50);
    }

    closeTab(tabId, event) {
        if (event) event.stopPropagation();

        const index = this.tabs.findIndex(t => t.id === tabId);
        if (index === -1) return;

        const tab = this.tabs[index];
        if (tab.socket) tab.socket.close();
        if (tab.term) tab.term.dispose();
        if (tab.containerEl) tab.containerEl.remove();

        this.tabs.splice(index, 1);

        if (this.tabs.length === 0) {
            this.createTab();
        } else if (this.activeTabId === tabId) {
            this.switchTab(this.tabs[Math.max(0, index - 1)].id);
        } else {
            this.renderTabHeaders();
        }
    }

    renderTabHeaders() {
        const container = document.getElementById('terminalTabHeaders');
        if (!container) return;

        container.innerHTML = this.tabs.map(t => {
            const isActive = t.id === this.activeTabId;
            return `
                <div onclick="window.terminalController.switchTab('${t.id}')"
                     class="flex items-center gap-2 px-3 py-1.5 rounded-t-xl text-xs font-mono transition-all cursor-pointer border-t border-x ${isActive ? 'bg-slate-900 border-slate-700 text-sky-400 font-bold' : 'bg-slate-950/70 border-transparent text-slate-400 hover:text-white'}">
                    <span>>_ ${t.title}</span>
                    <button onclick="window.terminalController.closeTab('${t.id}', event)" class="p-0.5 rounded hover:bg-slate-800 text-slate-500 hover:text-red-400 transition-colors">
                        ✕
                    </button>
                </div>
            `;
        }).join('');
    }

    fitActiveTerminal() {
        const activeTab = this.tabs.find(t => t.id === this.activeTabId);
        if (activeTab && activeTab.fitAddon && activeTab.term) {
            try {
                activeTab.fitAddon.fit();
                if (activeTab.socket && activeTab.socket.readyState === WebSocket.OPEN) {
                    activeTab.socket.send(JSON.stringify({
                        type: 'resize',
                        cols: activeTab.term.cols,
                        rows: activeTab.term.rows
                    }));
                }
            } catch (e) {}

            // Garante re-ajuste com delay para animações de teclado mobile / viewport
            setTimeout(() => {
                try {
                    activeTab.fitAddon.fit();
                } catch (e) {}
            }, 120);
        }
    }

    setFontSize(newSize) {
        this.fontSize = newSize;
        localStorage.setItem('sysview_term_font', newSize);
        this.tabs.forEach(t => {
            if (t.term) {
                t.term.options.fontSize = newSize;
            }
        });
        this.fitActiveTerminal();
    }

    setTheme(themeName) {
        if (!this.themes[themeName]) return;
        this.currentTheme = themeName;
        localStorage.setItem('sysview_term_theme_v3', themeName);
        this.tabs.forEach(t => {
            if (t.term) {
                t.term.options.theme = this.themes[themeName];
            }
        });
    }

    clearActiveTerminal() {
        const activeTab = this.tabs.find(t => t.id === this.activeTabId);
        if (activeTab && activeTab.term) {
            activeTab.term.clear();
        }
    }

    scrollPage(direction) {
        const activeTab = this.tabs.find(t => t.id === this.activeTabId);
        if (activeTab && activeTab.term) {
            const lines = Math.max(5, Math.floor(activeTab.term.rows * 0.75)) * direction;
            activeTab.term.scrollLines(lines);
        }
    }

    scrollToBottom() {
        const activeTab = this.tabs.find(t => t.id === this.activeTabId);
        if (activeTab && activeTab.term) {
            activeTab.term.scrollToBottom();
            activeTab.term.focus();
        }
    }

    toggleFullscreen() {
        const tabEl = document.getElementById('tabTerminal');
        const btn = document.getElementById('btnTermFullscreen');
        if (!tabEl) return;

        this.isFullscreen = !this.isFullscreen;
        if (this.isFullscreen) {
            tabEl.classList.add('terminal-fullscreen');
            if (btn) btn.innerHTML = `<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 9V4m0 5H4m0 0l5-5m6 5h5m-5 0V4m0 5l5-5M9 15v5m0-5H4m0 0l5 5m6-5h5m-5 0v5m0-5l5 5"></path></svg><span class="hidden sm:inline text-[11px] font-semibold">Sair Tela Cheia</span>`;
        } else {
            tabEl.classList.remove('terminal-fullscreen');
            if (btn) btn.innerHTML = `<svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 8V4m0 0h4M4 4l5 5m11-1V4m0 0h-4m4 0l-5 5M4 16v4m0 0h4m-4 0l5-5m11 5l-5-5m5 5v-4m0 4h-4"></path></svg><span class="hidden sm:inline text-[11px] font-semibold">Tela Cheia</span>`;
        }
        setTimeout(() => this.fitActiveTerminal(), 60);
    }

    // Injeção de teclas de atalho táteis para dispositivos móveis
    sendKey(key) {
        const activeTab = this.tabs.find(t => t.id === this.activeTabId);
        if (!activeTab || !activeTab.socket || activeTab.socket.readyState !== WebSocket.OPEN) return;

        let charToSend = '';
        switch (key) {
            case 'TAB': charToSend = '\t'; break;
            case 'ESC': charToSend = '\x1b'; break;
            case 'CTRL_C': charToSend = '\x03'; break;
            case 'CTRL_D': charToSend = '\x04'; break;
            case 'CTRL_Z': charToSend = '\x1a'; break;
            case 'UP': charToSend = '\x1b[A'; break;
            case 'DOWN': charToSend = '\x1b[B'; break;
            case 'LEFT': charToSend = '\x1b[D'; break;
            case 'RIGHT': charToSend = '\x1b[C'; break;
            default: charToSend = key; break;
        }

        activeTab.socket.send(charToSend);
        activeTab.term.focus();
    }
}

window.terminalController = new TerminalController();
