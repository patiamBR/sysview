/**
 * SysView - File Manager Module (Responsivo Desktop & Mobile)
 */

class FileManager {
    constructor() {
        this.currentPath = '/';
        this.currentItems = [];
        this.parentPath = null;
        this.editingFilePath = null;
        this.folderSizes = {};
    }

    init() {
        this.bindEvents();
    }

    bindEvents() {
        document.getElementById('fileSearchInput')?.addEventListener('input', (e) => {
            this.filterFiles(e.target.value);
        });

        document.getElementById('currentPathInput')?.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                this.navigate(e.target.value.trim() || '/');
            }
        });

        // Drag & Drop
        const dropZone = document.getElementById('fileListContainer');
        if (dropZone) {
            ['dragenter', 'dragover'].forEach(eventName => {
                dropZone.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropZone.classList.add('drag-over');
                }, false);
            });

            ['dragleave', 'drop'].forEach(eventName => {
                dropZone.addEventListener(eventName, (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    dropZone.classList.remove('drag-over');
                }, false);
            });

            dropZone.addEventListener('drop', (e) => {
                const files = e.dataTransfer.files;
                if (files.length > 0) {
                    this.uploadFiles(files);
                }
            });
        }

        const fileUploadInput = document.getElementById('hiddenFileInput');
        fileUploadInput?.addEventListener('change', (e) => {
            if (e.target.files.length > 0) {
                this.uploadFiles(e.target.files);
            }
        });
    }

    async navigate(path = '/') {
        try {
            window.app.showLoading(true);
            const res = await fetch(`/api/files/list?path=${encodeURIComponent(path)}`);
            if (res.status === 401) {
                window.app.handleAuthError();
                return;
            }
            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Falha ao acessar diretório.');
            }

            const data = await res.json();
            this.currentPath = data.current_path;
            this.parentPath = data.parent_path;
            this.currentItems = data.items;

            this.renderBreadcrumbs(data.breadcrumbs);
            this.renderFileList(data.items);
            this.updateStatusBar(data);

            const pathInput = document.getElementById('currentPathInput');
            if (pathInput) pathInput.value = this.currentPath;

        } catch (error) {
            window.app.showToast(error.message, 'error');
        } finally {
            window.app.showLoading(false);
        }
    }

    renderBreadcrumbs(breadcrumbs) {
        const container = document.getElementById('fileBreadcrumbs');
        if (!container) return;

        container.innerHTML = breadcrumbs.map((bc, idx) => {
            const isLast = idx === breadcrumbs.length - 1;
            return `
                <button onclick="window.fileManager.navigate('${bc.path}')" 
                        class="px-2 py-1 rounded text-xs transition-colors shrink-0 ${isLast ? 'text-sky-400 font-semibold bg-slate-800' : 'text-slate-400 hover:text-white hover:bg-slate-800/60'}">
                    ${bc.name}
                </button>
                ${!isLast ? '<span class="text-slate-600 text-xs">/</span>' : ''}
            `;
        }).join('');
    }

    getFileIcon(item) {
        if (item.is_dir) {
            return `<svg class="w-5 h-5 text-amber-400 shrink-0" fill="currentColor" viewBox="0 0 20 20"><path d="M2 6a2 2 0 012-2h5l2 2h5a2 2 0 012 2v6a2 2 0 01-2 2H4a2 2 0 01-2-2V6z"></path></svg>`;
        }

        const ext = item.extension.toLowerCase();
        if (['.zip', '.tar', '.gz', '.bz2', '.7z', '.rar'].includes(ext)) {
            return `<svg class="w-5 h-5 text-purple-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"></path></svg>`;
        }
        if (['.py', '.sh', '.bash', '.js', '.ts', '.html', '.css', '.php', '.c', '.cpp'].includes(ext)) {
            return `<svg class="w-5 h-5 text-emerald-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4"></path></svg>`;
        }
        if (['.conf', '.cfg', '.yaml', '.yml', '.json', '.xml', '.env', '.ini'].includes(ext)) {
            return `<svg class="w-5 h-5 text-sky-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"></path><path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"></path></svg>`;
        }
        if (['.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'].includes(ext)) {
            return `<svg class="w-5 h-5 text-pink-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z"></path></svg>`;
        }
        if (['.log', '.txt', '.md'].includes(ext)) {
            return `<svg class="w-5 h-5 text-slate-300 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"></path></svg>`;
        }

        return `<svg class="w-5 h-5 text-slate-400 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M7 21h10a2 2 0 002-2V9.414a1 1 0 00-.293-.707l-5.414-5.414A1 1 0 0012.586 3H7a2 2 0 00-2 2v14a2 2 0 002 2z"></path></svg>`;
    }

    isEditableFile(item) {
        if (item.is_dir) return false;
        const ext = item.extension.toLowerCase();
        const editableExtensions = [
            '.txt', '.log', '.conf', '.cfg', '.yaml', '.yml', '.json',
            '.sh', '.bash', '.py', '.js', '.ts', '.html', '.css', '.md',
            '.ini', '.env', '.service', '.xml', '.sql', '.toml'
        ];
        return editableExtensions.includes(ext) || item.size_bytes < 500000;
    }

    renderFileList(items) {
        const tbody = document.getElementById('fileTableBody');
        if (!tbody) return;

        if (items.length === 0) {
            tbody.innerHTML = `
                <tr>
                    <td colspan="6" class="text-center py-10 text-slate-500 text-xs sm:text-sm">
                        <svg class="w-10 h-10 mx-auto mb-2 text-slate-600 opacity-60" fill="none" stroke="currentColor" stroke-width="1.5" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z"></path></svg>
                        Pasta vazia. Arraste arquivos aqui para upload.
                    </td>
                </tr>
            `;
            return;
        }

        tbody.innerHTML = items.map(item => {
            const icon = this.getFileIcon(item);
            const isEditable = this.isEditableFile(item);
            const folderSizeText = item.is_dir 
                ? (this.folderSizes[item.path] || `<button onclick="event.stopPropagation(); window.fileManager.fetchFolderSize('${item.path}')" class="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-sky-400 hover:text-sky-300 transition-colors text-[11px] font-mono" title="Calcular tamanho desta pasta">📐 Calcular</button>`)
                : item.size_formatted;

            return `
                <tr class="border-b border-slate-800/60 hover:bg-slate-800/40 transition-colors">
                    <td class="py-2.5 px-3 sm:px-4">
                        <div class="flex items-center gap-2.5">
                            ${icon}
                            <div class="overflow-hidden">
                                <span class="cursor-pointer font-medium text-xs sm:text-sm hover:text-sky-400 transition-colors block truncate max-w-[180px] sm:max-w-xs md:max-w-md" 
                                      onclick="${item.is_dir ? `window.fileManager.navigate('${item.path}')` : (isEditable ? `window.fileManager.openEditor('${item.path}')` : `window.fileManager.downloadFile('${item.path}')`)}">
                                    ${item.name}
                                </span>
                                <!-- Detalhes compactos visíveis no mobile -->
                                <div class="text-[10px] text-slate-500 font-mono sm:hidden flex items-center gap-1.5 mt-0.5">
                                    <span data-folder-path-mobile="${item.path}">${folderSizeText}</span>
                                    <span>•</span>
                                    <span onclick="window.fileManager.openChmodModal('${item.path}', '${item.octal_mode}')" class="text-slate-400 underline">${item.octal_mode}</span>
                                </div>
                            </div>
                        </div>
                    </td>
                    <td class="py-2.5 px-3 sm:px-4 text-xs font-mono text-slate-400 whitespace-nowrap hidden sm:table-cell" data-folder-path="${item.path}">${folderSizeText}</td>
                    <td class="py-2.5 px-3 sm:px-4 text-xs font-mono text-slate-400 whitespace-nowrap cursor-pointer hover:text-sky-400 hidden md:table-cell" 
                        onclick="window.fileManager.openChmodModal('${item.path}', '${item.octal_mode}')" 
                        title="Editar permissões">
                        <span class="px-1.5 py-0.5 rounded bg-slate-800/80">${item.permissions}</span> (${item.octal_mode})
                    </td>
                    <td class="py-2.5 px-3 sm:px-4 text-xs text-slate-400 whitespace-nowrap hidden lg:table-cell">${item.owner}:${item.group}</td>
                    <td class="py-2.5 px-3 sm:px-4 text-xs text-slate-400 whitespace-nowrap hidden lg:table-cell">${item.mtime_epoch ? new Date(item.mtime_epoch * 1000).toLocaleString('pt-BR') : item.mtime}</td>
                    <td class="py-2.5 px-3 sm:px-4 text-right whitespace-nowrap">
                        <div class="flex items-center justify-end gap-1">
                            ${!item.is_dir ? `
                                <button onclick="window.fileManager.downloadFile('${item.path}')" title="Baixar arquivo" class="p-1.5 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-white transition-colors">
                                    <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"></path></svg>
                                </button>
                            ` : `
                                <button onclick="window.fileManager.downloadFolder('${item.path}')" title="Baixar pasta inteira compactada (.zip)" class="p-1.5 rounded-lg hover:bg-amber-950/60 text-amber-400 hover:text-amber-300 transition-colors">
                                    <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"></path></svg>
                                </button>
                            `}

                            ${isEditable ? `
                                <button onclick="window.fileManager.openEditor('${item.path}')" title="Editar arquivo" class="p-1.5 rounded-lg hover:bg-slate-700 text-sky-400 hover:text-sky-300 transition-colors">
                                    <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z"></path></svg>
                                </button>
                            ` : ''}

                            <button onclick="window.fileManager.openRenameModal('${item.path}', '${item.name}')" title="Renomear" class="p-1.5 rounded-lg hover:bg-slate-700 text-slate-400 hover:text-white transition-colors">
                                <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"></path></svg>
                            </button>

                            <button onclick="window.fileManager.deleteItem('${item.path}', '${item.name}', ${item.is_dir})" title="Excluir" class="p-1.5 rounded-lg hover:bg-red-950 text-red-400 hover:text-red-300 transition-colors">
                                <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"></path></svg>
                            </button>
                        </div>
                    </td>
                </tr>
            `;
        }).join('');
    }

    filterFiles(keyword) {
        const term = keyword.toLowerCase().trim();
        if (!term) {
            this.renderFileList(this.currentItems);
            return;
        }
        const filtered = this.currentItems.filter(item => item.name.toLowerCase().includes(term));
        this.renderFileList(filtered);
    }

    updateStatusBar(data) {
        const statsEl = document.getElementById('fileStatusStats');
        if (statsEl) {
            statsEl.innerText = `${data.total_items} itens (${data.total_dirs} pastas, ${data.total_files} arquivos) • Total: ${data.total_size_formatted}`;
        }
    }

    goUp() {
        if (this.parentPath) {
            this.navigate(this.parentPath);
        }
    }

    refresh() {
        this.navigate(this.currentPath);
    }

    downloadFile(filePath) {
        const link = document.createElement('a');
        const token = window.app?.token || localStorage.getItem('sysview_token') || '';
        link.href = `/api/files/download?path=${encodeURIComponent(filePath)}&token=${encodeURIComponent(token)}`;
        link.download = '';
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        window.app.showToast('Download do arquivo iniciado...', 'info');
    }

    downloadFolder(folderPath) {
        window.app.showToast('Compactando pasta em ZIP... O download começará em instantes.', 'info');
        const link = document.createElement('a');
        const token = window.app?.token || localStorage.getItem('sysview_token') || '';
        link.href = `/api/files/download?path=${encodeURIComponent(folderPath)}&token=${encodeURIComponent(token)}`;
        link.download = '';
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
    }

    downloadCurrentFolder() {
        if (!this.currentPath || this.currentPath === '/') {
            window.app.showToast('Não é possível compactar o diretório raiz do sistema (/)', 'warning');
            return;
        }
        this.downloadFolder(this.currentPath);
    }

    async uploadFiles(fileList) {
        if (!fileList || fileList.length === 0) return;

        const formData = new FormData();
        formData.append('destination', this.currentPath);
        for (let i = 0; i < fileList.length; i++) {
            formData.append('files', fileList[i]);
        }

        try {
            window.app.showToast(`Enviando ${fileList.length} arquivo(s)...`, 'info');
            window.app.showLoading(true);

            const res = await fetch('/api/files/upload', {
                method: 'POST',
                body: formData
            });

            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Falha no upload dos arquivos.');
            }

            const data = await res.json();
            window.app.showToast(`Upload concluído (${data.count} arquivo(s))!`, 'success');
            this.refresh();
        } catch (error) {
            window.app.showToast(error.message, 'error');
        } finally {
            window.app.showLoading(false);
            const input = document.getElementById('hiddenFileInput');
            if (input) input.value = '';
        }
    }

    promptCreateFolder() {
        const name = prompt('Nome da nova pasta:');
        if (!name || !name.trim()) return;

        fetch('/api/files/mkdir', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ parent_path: this.currentPath, folder_name: name.trim() })
        })
        .then(res => res.json().then(data => ({ status: res.status, ok: res.ok, data })))
        .then(result => {
            if (!result.ok) throw new Error(result.data.detail || 'Falha ao criar pasta.');
            window.app.showToast('Pasta criada com sucesso!', 'success');
            this.refresh();
        })
        .catch(err => window.app.showToast(err.message, 'error'));
    }

    promptCreateFile() {
        const name = prompt('Nome do novo arquivo (ex: script.sh, config.yaml):');
        if (!name || !name.trim()) return;

        fetch('/api/files/create-file', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ parent_path: this.currentPath, file_name: name.trim(), content: '' })
        })
        .then(res => res.json().then(data => ({ status: res.status, ok: res.ok, data })))
        .then(result => {
            if (!result.ok) throw new Error(result.data.detail || 'Falha ao criar arquivo.');
            window.app.showToast('Arquivo criado com sucesso!', 'success');
            this.refresh();
        })
        .catch(err => window.app.showToast(err.message, 'error'));
    }

    async openEditor(filePath) {
        try {
            window.app.showLoading(true);
            const res = await fetch(`/api/files/read?path=${encodeURIComponent(filePath)}`);
            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Não foi possível ler o arquivo.');
            }

            const data = await res.json();
            this.editingFilePath = data.path;

            document.getElementById('editorFileName').innerText = data.name;
            document.getElementById('editorFilePath').innerText = data.path;
            document.getElementById('editorFileSize').innerText = data.size_formatted;
            document.getElementById('editorTextArea').value = data.content;

            document.getElementById('fileEditorModal').classList.remove('hidden');
        } catch (error) {
            window.app.showToast(error.message, 'error');
        } finally {
            window.app.showLoading(false);
        }
    }

    closeEditor() {
        this.editingFilePath = null;
        document.getElementById('fileEditorModal').classList.add('hidden');
    }

    async saveEditorFile() {
        if (!this.editingFilePath) return;
        const content = document.getElementById('editorTextArea').value;

        try {
            window.app.showLoading(true);
            const res = await fetch('/api/files/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ file_path: this.editingFilePath, content })
            });

            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Falha ao salvar arquivo.');
            }

            window.app.showToast('Arquivo salvo com sucesso!', 'success');
            this.closeEditor();
            this.refresh();
        } catch (error) {
            window.app.showToast(error.message, 'error');
        } finally {
            window.app.showLoading(false);
        }
    }

    openRenameModal(itemPath, oldName) {
        const newName = prompt(`Renomear "${oldName}" para:`, oldName);
        if (!newName || newName.trim() === oldName) return;

        fetch('/api/files/rename', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ old_path: itemPath, new_name: newName.trim() })
        })
        .then(res => res.json().then(data => ({ ok: res.ok, data })))
        .then(result => {
            if (!result.ok) throw new Error(result.data.detail || 'Falha ao renomear.');
            window.app.showToast('Item renomeado com sucesso!', 'success');
            this.refresh();
        })
        .catch(err => window.app.showToast(err.message, 'error'));
    }

    deleteItem(itemPath, name, isDir) {
        const confirmMsg = isDir 
            ? `Tem certeza que deseja excluir a pasta "${name}" e TODO o conteúdo?` 
            : `Tem certeza que deseja excluir o arquivo "${name}"?`;

        if (!confirm(confirmMsg)) return;

        fetch('/api/files/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: itemPath })
        })
        .then(res => res.json().then(data => ({ ok: res.ok, data })))
        .then(result => {
            if (!result.ok) throw new Error(result.data.detail || 'Falha ao excluir item.');
            window.app.showToast(`Item excluído com sucesso!`, 'success');
            this.refresh();
        })
        .catch(err => window.app.showToast(err.message, 'error'));
    }

    async fetchFolderSize(dirPath) {
        // Encontrar as células na tabela desktop e mobile
        const cells = document.querySelectorAll(`[data-folder-path="${dirPath}"], [data-folder-path-mobile="${dirPath}"]`);
        cells.forEach(c => {
            c.innerHTML = '<span class="inline-flex items-center gap-1 text-slate-500 text-[11px]"><svg class="animate-spin h-3 w-3 text-sky-400" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg> Calculando...</span>';
        });

        try {
            const res = await fetch(`/api/files/folder-size?path=${encodeURIComponent(dirPath)}`);
            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                throw new Error(errData.detail || 'Falha ao calcular tamanho.');
            }
            const data = await res.json();
            const formatted = data.size_formatted || '0 B';
            this.folderSizes[dirPath] = formatted;
            
            cells.forEach(c => {
                c.innerHTML = `<span class="text-teal-400 font-semibold" title="${data.size_bytes.toLocaleString()} bytes">${formatted}</span>`;
            });
        } catch (err) {
            console.error('Erro ao buscar tamanho da pasta:', err);
            cells.forEach(c => {
                c.innerHTML = `<button onclick="event.stopPropagation(); window.fileManager.fetchFolderSize('${dirPath}')" class="text-red-400 hover:text-red-300 text-[11px]" title="${err.message}">⚠️ Repetir</button>`;
            });
        }
    }

    async calculateAllFolderSizes() {
        const dirs = this.currentItems.filter(item => item.is_dir);
        if (dirs.length === 0) {
            window.app?.showToast?.('Nenhuma pasta encontrada nesta visualização.', 'info');
            return;
        }

        window.app?.showToast?.(`Calculando tamanho de ${dirs.length} pastas...`, 'info');
        for (const dir of dirs) {
            await this.fetchFolderSize(dir.path);
        }
    }

    openChmodModal(itemPath, currentMode) {
        const newMode = prompt(`Alterar permissões (chmod octal) de "${itemPath}":`, currentMode);
        if (!newMode || newMode.trim() === currentMode) return;

        fetch('/api/files/chmod', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: itemPath, mode: newMode.trim() })
        })
        .then(res => res.json().then(data => ({ ok: res.ok, data })))
        .then(result => {
            if (!result.ok) throw new Error(result.data.detail || 'Falha ao alterar permissões.');
            window.app.showToast('Permissões alteradas com sucesso!', 'success');
            this.refresh();
        })
        .catch(err => window.app.showToast(err.message, 'error'));
    }
}

window.fileManager = new FileManager();
