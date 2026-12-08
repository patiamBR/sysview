/**
 * SysView - Real-time Charts Management (Chart.js) - RAM & SWAP Separados
 */

class SystemCharts {
    constructor() {
        this.maxPoints = 30; // 30 segundos de histórico
        this.labels = Array(this.maxPoints).fill('');
        
        this.cpuHistory = Array(this.maxPoints).fill(0);
        this.ramHistory = Array(this.maxPoints).fill(0);
        this.swapHistory = Array(this.maxPoints).fill(0);
        this.netDownHistory = Array(this.maxPoints).fill(0);
        this.netUpHistory = Array(this.maxPoints).fill(0);

        this.cpuChart = null;
        this.ramChart = null;
        this.swapChart = null;
        this.netChart = null;
    }

    init() {
        if (typeof Chart === 'undefined') {
            console.warn('Chart.js ainda não foi carregado.');
            return;
        }

        Chart.defaults.color = '#8a919b';
        Chart.defaults.font.family = "'JetBrains Mono', monospace";
        Chart.defaults.plugins.tooltip.backgroundColor = '#181b1e';
        Chart.defaults.plugins.tooltip.borderColor = 'rgba(255,255,255,0.1)';
        Chart.defaults.plugins.tooltip.borderWidth = 1;
        Chart.defaults.plugins.tooltip.padding = 8;

        this.initCpuChart();
        this.initRamChart();
        this.initSwapChart();
        this.initNetChart();
    }

    initCpuChart() {
        const ctx = document.getElementById('cpuHistoryChart')?.getContext('2d');
        if (!ctx) return;

        const gradient = ctx.createLinearGradient(0, 0, 0, 180);
        gradient.addColorStop(0, 'rgba(79, 157, 148, 0.28)');
        gradient.addColorStop(1, 'rgba(79, 157, 148, 0.0)');

        this.cpuChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: this.labels,
                datasets: [{
                    label: 'CPU (%)',
                    data: this.cpuHistory,
                    borderColor: '#4f9d94',
                    backgroundColor: gradient,
                    borderWidth: 2,
                    tension: 0.35,
                    fill: true,
                    pointRadius: 0
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    y: {
                        min: 0,
                        max: 100,
                        grid: { color: 'rgba(255, 255, 255, 0.04)' },
                        ticks: { callback: v => v + '%' }
                    },
                    x: { grid: { display: false }, ticks: { display: false } }
                },
                plugins: { legend: { display: false } }
            }
        });
    }

    initRamChart() {
        const ctx = document.getElementById('ramHistoryChart')?.getContext('2d');
        if (!ctx) return;

        const ramGradient = ctx.createLinearGradient(0, 0, 0, 180);
        ramGradient.addColorStop(0, 'rgba(108, 142, 191, 0.26)');
        ramGradient.addColorStop(1, 'rgba(108, 142, 191, 0.0)');

        this.ramChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: this.labels,
                datasets: [{
                    label: 'RAM (%)',
                    data: this.ramHistory,
                    borderColor: '#6c8ebf',
                    backgroundColor: ramGradient,
                    borderWidth: 2,
                    tension: 0.35,
                    fill: true,
                    pointRadius: 0
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    y: {
                        min: 0,
                        max: 100,
                        grid: { color: 'rgba(255, 255, 255, 0.04)' },
                        ticks: { callback: v => v + '%' }
                    },
                    x: { grid: { display: false }, ticks: { display: false } }
                },
                plugins: { legend: { display: false } }
            }
        });
    }

    initSwapChart() {
        const ctx = document.getElementById('swapHistoryChart')?.getContext('2d');
        if (!ctx) return;

        const swapGradient = ctx.createLinearGradient(0, 0, 0, 180);
        swapGradient.addColorStop(0, 'rgba(209, 168, 90, 0.22)');
        swapGradient.addColorStop(1, 'rgba(209, 168, 90, 0.0)');

        this.swapChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: this.labels,
                datasets: [{
                    label: 'Swap (%)',
                    data: this.swapHistory,
                    borderColor: '#d1a85a',
                    backgroundColor: swapGradient,
                    borderWidth: 2,
                    tension: 0.35,
                    fill: true,
                    pointRadius: 0
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    y: {
                        min: 0,
                        max: 100,
                        grid: { color: 'rgba(255, 255, 255, 0.04)' },
                        ticks: { callback: v => v + '%' }
                    },
                    x: { grid: { display: false }, ticks: { display: false } }
                },
                plugins: { legend: { display: false } }
            }
        });
    }

    initNetChart() {
        const ctx = document.getElementById('netHistoryChart')?.getContext('2d');
        if (!ctx) return;

        this.netChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: this.labels,
                datasets: [
                    {
                        label: 'Download (KB/s)',
                        data: this.netDownHistory,
                        borderColor: '#4f9d94',
                        borderWidth: 2,
                        tension: 0.3,
                        pointRadius: 0
                    },
                    {
                        label: 'Upload (KB/s)',
                        data: this.netUpHistory,
                        borderColor: '#c47c8e',
                        borderWidth: 2,
                        tension: 0.3,
                        pointRadius: 0
                    }
                ]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                scales: {
                    y: {
                        min: 0,
                        grid: { color: 'rgba(255, 255, 255, 0.04)' },
                        ticks: {
                            callback: v => {
                                if (v >= 1024) return (v / 1024).toFixed(1) + ' MB/s';
                                return v + ' KB/s';
                            }
                        }
                    },
                    x: { grid: { display: false }, ticks: { display: false } }
                },
                plugins: {
                    legend: {
                        display: true,
                        labels: { boxWidth: 10, boxHeight: 10, color: '#8a919b' }
                    }
                }
            }
        });
    }

    update(telemetry) {
        if (!telemetry) return;

        // 1. CPU
        const cpuVal = telemetry.cpu?.percent || 0;
        this.cpuHistory.shift();
        this.cpuHistory.push(cpuVal);
        if (this.cpuChart) {
            this.cpuChart.data.datasets[0].data = this.cpuHistory;
            this.cpuChart.update();
        }

        // 2. RAM (Isolado)
        const ramVal = telemetry.memory?.ram?.percent || 0;
        this.ramHistory.shift();
        this.ramHistory.push(ramVal);
        if (this.ramChart) {
            this.ramChart.data.datasets[0].data = this.ramHistory;
            this.ramChart.update();
        }

        // 3. SWAP (Isolado)
        const swapVal = telemetry.memory?.swap?.percent || 0;
        this.swapHistory.shift();
        this.swapHistory.push(swapVal);
        if (this.swapChart) {
            this.swapChart.data.datasets[0].data = this.swapHistory;
            this.swapChart.update();
        }

        // 4. Network
        const downKb = Math.round((telemetry.network?.download_bytes_per_sec || 0) / 1024);
        const upKb = Math.round((telemetry.network?.upload_bytes_per_sec || 0) / 1024);
        this.netDownHistory.shift();
        this.netDownHistory.push(downKb);
        this.netUpHistory.shift();
        this.netUpHistory.push(upKb);
        if (this.netChart) {
            this.netChart.data.datasets[0].data = this.netDownHistory;
            this.netChart.data.datasets[1].data = this.netUpHistory;
            this.netChart.update();
        }
    }
}

window.systemCharts = new SystemCharts();
