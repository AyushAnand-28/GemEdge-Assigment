// app.js
// Logic for GemEdge Dashboard

// Globals
let ws;
let catChartInstance = null;
let winChartInstance = null;

// DOM Elements
const views = document.querySelectorAll('.view-section');
const navItems = document.querySelectorAll('.nav-item');
const sysStatusText = document.getElementById('sys-status-text');
const sysStatusDot = document.getElementById('sys-status-dot');
const terminal = document.getElementById('terminal-output');

// Navigation
navItems.forEach(item => {
    item.addEventListener('click', (e) => {
        e.preventDefault();
        const targetId = item.getAttribute('data-target');
        
        // Update Active Nav
        navItems.forEach(nav => nav.classList.remove('active'));
        item.classList.add('active');
        
        // Update Active View
        views.forEach(view => view.classList.remove('active'));
        document.getElementById(targetId).classList.add('active');
        
        // Contextual loading
        if (targetId === 'dashboard') loadSummary();
        if (targetId === 'data-view') loadTable();
    });
});

// ── WebSocket & Status ──────────────────────────────────────────────────────

function connectWS() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${protocol}//${window.location.host}/ws`);
    
    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.type === 'log') {
            appendLog(data.text);
        } else if (data.type === 'status') {
            updateStatus(data.status);
        } else if (data.type === 'done') {
            updateStatus('idle');
            appendLog(`\n[Process completed with code ${data.returncode}]\n`);
            loadSummary(); // Refresh data implicitly
        }
    };
    
    ws.onclose = () => {
        setTimeout(connectWS, 2000); // Reconnect
    };
}

function updateStatus(status) {
    if (status === 'running') {
        sysStatusText.textContent = 'Scraping Pipeline Active';
        sysStatusDot.className = 'dot running';
        document.getElementById('btn-run-live').disabled = true;
        document.getElementById('btn-run-mock').disabled = true;
        document.getElementById('btn-stop').disabled = false;
    } else {
        sysStatusText.textContent = 'System Idle';
        sysStatusDot.className = 'dot idle';
        document.getElementById('btn-run-live').disabled = false;
        document.getElementById('btn-run-mock').disabled = false;
        document.getElementById('btn-stop').disabled = true;
    }
}

// ── Terminal ────────────────────────────────────────────────────────────────

function appendLog(text) {
    const el = document.createElement('div');
    el.className = 'log-line';
    
    // Simple log level coloring
    if (text.includes('INFO')) el.classList.add('log-info');
    else if (text.includes('WARNING')) el.classList.add('log-warn');
    else if (text.includes('ERROR') || text.includes('CRITICAL')) el.classList.add('log-error');
    else el.classList.add('log-debug');
    
    el.textContent = text;
    terminal.appendChild(el);
    terminal.scrollTop = terminal.scrollHeight;
}

document.getElementById('btn-clear-logs').addEventListener('click', () => {
    terminal.innerHTML = '';
});

// ── Controls ────────────────────────────────────────────────────────────────

document.getElementById('btn-run-live').addEventListener('click', async () => {
    const headful = document.getElementById('opt-headful').checked;
    const clear = document.getElementById('opt-clear').checked;
    const count = document.getElementById('inp-count').value;
    
    terminal.innerHTML = '';
    await fetch('/api/start', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ headful, clear, count })
    });
    updateStatus('running');
});

document.getElementById('btn-run-mock').addEventListener('click', async () => {
    const count = document.getElementById('inp-count').value;
    terminal.innerHTML = '';
    await fetch('/api/mock', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ bids: count })
    });
    updateStatus('running');
});

document.getElementById('btn-stop').addEventListener('click', async () => {
    await fetch('/api/stop', { method: 'POST' });
});

document.getElementById('btn-refresh-dash').addEventListener('click', () => {
    loadSummary();
    loadTable();
});

// ── Data Loading & Charts ───────────────────────────────────────────────────

async function loadSummary() {
    try {
        const res = await fetch('/api/summary');
        const data = await res.json();
        
        if (data.error) {
            document.getElementById('current-data-file').textContent = "No Data Available";
            return;
        }

        document.getElementById('current-data-file').textContent = data.file;
        
        // Stats
        document.getElementById('stat-bids').textContent = data.total_bids || 0;
        document.getElementById('stat-rows').textContent = data.total_rows || 0;
        document.getElementById('stat-anomalies').textContent = data.anomaly_count || 0;
        document.getElementById('stat-multi').textContent = data.pct_more_than_2_bidders ? `${data.pct_more_than_2_bidders}%` : '0%';

        // Charts
        renderCategoryChart(data.top_categories || {});
        renderWinnersChart(data.repeat_winners || {});
        
    } catch (e) {
        console.error("Failed to load summary", e);
    }
}

async function loadTable() {
    try {
        const res = await fetch('/api/data');
        const data = await res.json();
        
        const thead = document.getElementById('table-headers');
        const tbody = document.getElementById('table-body');
        
        thead.innerHTML = '';
        tbody.innerHTML = '';
        
        if (!data.columns || data.columns.length === 0) return;
        
        // Headers
        data.columns.forEach(col => {
            const th = document.createElement('th');
            th.textContent = col;
            thead.appendChild(th);
        });
        
        // Rows
        data.rows.forEach(row => {
            const tr = document.createElement('tr');
            if (row.is_anomaly === true || row.is_anomaly === "True") {
                tr.classList.add('anomaly-row');
            }
            
            data.columns.forEach(col => {
                const td = document.createElement('td');
                let val = row[col];
                if (val === null) val = '';
                td.textContent = val;
                tr.appendChild(td);
            });
            tbody.appendChild(tr);
        });
        
    } catch (e) {
        console.error("Failed to load table", e);
    }
}

// ── Chart.js Renderers ──────────────────────────────────────────────────────

Chart.defaults.color = '#9aa0c0';
Chart.defaults.font.family = 'Inter';

function renderCategoryChart(catData) {
    const ctx = document.getElementById('categoryChart').getContext('2d');
    if (catChartInstance) catChartInstance.destroy();
    
    const labels = Object.keys(catData);
    const values = Object.values(catData);
    
    catChartInstance = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: labels,
            datasets: [{
                data: values,
                backgroundColor: [
                    '#4e6cff', '#00e5ff', '#ff3d71', '#ffaa00', '#00e676', '#a64aff'
                ],
                borderWidth: 0,
                cutout: '75%'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { position: 'right', labels: { boxWidth: 12 } }
            }
        }
    });
}

function renderWinnersChart(winData) {
    const ctx = document.getElementById('winnersChart').getContext('2d');
    if (winChartInstance) winChartInstance.destroy();
    
    const labels = Object.keys(winData).map(l => l.length > 20 ? l.substring(0, 20)+'...' : l);
    const values = Object.values(winData);
    
    winChartInstance = new Chart(ctx, {
        type: 'bar',
        data: {
            labels: labels,
            datasets: [{
                label: 'Wins',
                data: values,
                backgroundColor: '#4e6cff',
                borderRadius: 4
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false }
            },
            scales: {
                y: { beginAtZero: true, grid: { color: '#2c314a' } },
                x: { grid: { display: false } }
            }
        }
    });
}

// Init
connectWS();
loadSummary();

// Initial API Status Check
fetch('/api/status').then(r => r.json()).then(data => {
    updateStatus(data.is_running ? 'running' : 'idle');
});
