document.addEventListener('DOMContentLoaded', function () {
    loadStatus();
    loadMarkets();
    loadPredictions();
    setInterval(loadStatus, 30000);
    setInterval(loadMarkets, 60000);
    setInterval(loadPredictions, 60000);
});

function switchTab(tab) {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.style.display = 'none');
    document.getElementById('tab-' + tab).style.display = '';
    event.target.classList.add('active');
}

function fmt$(v) {
    if (v === null || v === undefined || isNaN(v)) return 'N/A';
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }).format(v);
}

function fmtDate(s) {
    if (!s) return 'N/A';
    try { return new Date(s).toLocaleDateString(); } catch { return s; }
}

function fmtAge(iso) {
    if (!iso) return '';
    const diff = Date.now() - new Date(iso).getTime();
    const m = Math.floor(diff / 60000);
    if (m < 60) return m + 'm ago';
    const h = Math.floor(m / 60);
    if (h < 24) return h + 'h ago';
    return Math.floor(h / 24) + 'd ago';
}

// Time remaining until market resolution
function timeRemaining(endDate) {
    if (!endDate) return null;
    const diff = new Date(endDate).getTime() - Date.now();
    if (diff <= 0) return { text: 'Expired', color: '#d73a49', urgent: true };
    const days = Math.floor(diff / 86400000);
    const hours = Math.floor((diff % 86400000) / 3600000);
    if (days > 365) return { text: `${Math.floor(days/365)}y ${days%365}d`, color: '#6a737d', urgent: false };
    if (days > 30) return { text: `${Math.floor(days/30)}mo ${days%30}d`, color: '#6a737d', urgent: false };
    if (days > 7) return { text: `${days}d`, color: '#6a737d', urgent: false };
    if (days > 0) return { text: `${days}d ${hours}h`, color: '#f6a623', urgent: days <= 3 };
    return { text: `${hours}h`, color: '#d73a49', urgent: true };
}

// Signal strength: combines confidence and edge into one actionable metric
function signalStrength(confidence, edge) {
    if (confidence == null || edge == null) return null;
    const score = confidence * Math.abs(edge);
    if (score >= 0.15) return { label: 'STRONG', color: '#28a745', bg: '#e6f9ec' };
    if (score >= 0.05) return { label: 'MODERATE', color: '#f6a623', bg: '#fff8e6' };
    return { label: 'WEAK', color: '#888', bg: '#f0f2f5' };
}

// ── Status ────────────────────────────────────────────────────────────────────
function loadStatus() {
    fetch('/api/status')
        .then(r => r.json())
        .then(d => {
            const badge = document.getElementById('status-badge');
            const isOk = d.last_fetch_status === 'OK';
            badge.textContent = isOk ? '● Live' : '● Error';
            badge.className = 'status-badge' + (isOk ? '' : ' error');

            document.getElementById('status-panel').innerHTML = `
                <div class="status-item">
                    <span class="status-label">Last Fetch</span>
                    <span class="status-value">${d.last_fetch_timestamp ? new Date(d.last_fetch_timestamp).toLocaleString() : 'N/A'}</span>
                </div>
                <div class="status-item">
                    <span class="status-label">Fetch Status</span>
                    <span class="status-value ${isOk ? 'status-ok' : 'status-error'}">${d.last_fetch_status}</span>
                </div>
                <div class="status-item">
                    <span class="status-label">Markets in DB</span>
                    <span class="status-value">${d.total_markets_in_db}</span>
                </div>
                <div class="status-item">
                    <span class="status-label">Circuit Breaker</span>
                    <span class="status-value ${d.circuit_breaker_state === 'CLOSED' ? 'status-ok' : 'status-error'}">${d.circuit_breaker_state}</span>
                </div>
            `;
        })
        .catch(() => {
            document.getElementById('status-panel').innerHTML = '<span class="status-error">Status unavailable</span>';
        });
}

// ── Markets ───────────────────────────────────────────────────────────────────
let predictionsMap = {};
let marketsData = [];
let marketsSortKey = 'liquidity';
let marketsSortDir = 'desc';

function loadMarkets() {
    fetch('/api/markets')
        .then(r => r.json())
        .then(data => {
            if (data.error) return;
            marketsData = data;
            renderMarketsTable();
            updateMarketsSortIndicators();
        });
}

function renderMarketsTable() {
    document.getElementById('markets-count').textContent = marketsData.length;
    const tbody = document.querySelector('#markets-table tbody');
    tbody.innerHTML = '';

    // Sort
    const sorted = [...marketsData].sort((a, b) => {
        let va = a[marketsSortKey];
        let vb = b[marketsSortKey];
        if (marketsSortKey === 'outcomes') {
            va = (a.outcomes || []).length;
            vb = (b.outcomes || []).length;
        }
        if (marketsSortKey === 'prediction') {
            const pa = predictionsMap[a.id];
            const pb = predictionsMap[b.id];
            va = pa ? pa.probability_yes : -1;
            vb = pb ? pb.probability_yes : -1;
        }
        if (va == null) return marketsSortDir === 'asc' ? -1 : 1;
        if (vb == null) return marketsSortDir === 'asc' ? 1 : -1;
        if (typeof va === 'string' && typeof vb === 'string') {
            return marketsSortDir === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va);
        }
        return marketsSortDir === 'asc' ? va - vb : vb - va;
    });

    sorted.forEach(m => {
        const outcomes = (m.outcomes || []).map(o => {
            const name = o.name || o;
            const price = (o && o.price != null) ? ` ${Math.round(o.price * 100)}¢` : '';
            return `<span class="outcome-chip">${name}${price}</span>`;
        }).join('');

        // Show prediction hint inline if available
        const pred = predictionsMap[m.id];
        let predHint = '';
        if (pred) {
            const yesPct = Math.round(pred.probability_yes * 100);
            const side = pred.recommended_side || '?';
            const sideColor = side === 'YES' ? '#28a745'
                : side === 'NO' ? '#d73a49'
                : side === 'PASS' ? '#888' : '#aaa';
            const sideBg = side === 'YES' ? '#e6f9ec'
                : side === 'NO' ? '#fde8e8'
                : side === 'PASS' ? '#f0f2f5' : '#f0f2f5';
            predHint = `<span class="table-pred-hint" style="background:${sideBg};color:${sideColor}">${side} ${yesPct}%</span>`;
        }

        const tr = document.createElement('tr');
        tr.innerHTML = `
            <td><a href="/market/${m.id}">${m.question}</a></td>
            <td>${predHint || '<span class="muted">—</span>'}</td>
            <td>${outcomes || '—'}</td>
            <td>${fmt$(m.liquidity)}</td>
            <td>${fmtDate(m.end_date)}</td>
            <td>
                <a href="/market/${m.id}">Detail</a> ·
                <a href="#" onclick="triggerPredictionFromDashboard('${m.id}', this); return false;">Predict</a>
            </td>
        `;
        tbody.appendChild(tr);
    });
}

// Sortable headers for markets table
document.addEventListener('click', function(e) {
    const th = e.target.closest('#markets-table thead th[data-sort]');
    if (!th) return;
    const key = th.dataset.sort;
    if (marketsSortKey === key) {
        marketsSortDir = marketsSortDir === 'asc' ? 'desc' : 'asc';
    } else {
        marketsSortKey = key;
        marketsSortDir = 'desc';
    }
    updateMarketsSortIndicators();
    renderMarketsTable();
});

function updateMarketsSortIndicators() {
    document.querySelectorAll('#markets-table thead th[data-sort]').forEach(th => {
        const key = th.dataset.sort;
        const arrow = key === marketsSortKey ? (marketsSortDir === 'asc' ? ' ▲' : ' ▼') : ' ▾';
        th.textContent = th.textContent.replace(/ [▲▼▾]$/, '') + arrow;
    });
}

function triggerPredictionFromDashboard(marketId, link) {
    link.textContent = 'Running…';
    link.style.color = '#f6a623';
    fetch(`/api/predictions/trigger/${marketId}`, { method: 'POST' })
        .then(r => r.json())
        .then(() => {
            link.textContent = 'Triggered ✓';
            setTimeout(() => { link.textContent = 'Predict'; link.style.color = ''; loadPredictions(); }, 30000);
        })
        .catch(() => { link.textContent = 'Error'; });
}

// ── Predictions ───────────────────────────────────────────────────────────────
let predictionsData = [];
let predictionsSortKey = 'predicted_at';
let predictionsSortDir = 'desc';

function loadPredictions() {
    fetch('/api/predictions')
        .then(r => r.json())
        .then(data => {
            // Build lookup map for markets table
            predictionsMap = {};
            data.forEach(p => { predictionsMap[p.market_id] = p; });

            predictionsData = data;
            renderPredictionsTable();
            updateSortIndicators();

            // Re-render markets table to show inline hints
            loadMarkets();
        })
        .catch(() => {
            document.querySelector('#predictions-table tbody').innerHTML =
                '<tr><td colspan="9" class="loading">Failed to load predictions.</td></tr>';
        });
}

function renderPredictionsTable() {
    const tbody = document.querySelector('#predictions-table tbody');
    if (!predictionsData.length) {
        tbody.innerHTML = '<tr><td colspan="9" class="loading">No predictions yet. Click "Predict" next to any market to run one.</td></tr>';
        return;
    }

    // Sort
    const sorted = [...predictionsData].sort((a, b) => {
        let va = a[predictionsSortKey];
        let vb = b[predictionsSortKey];

        // Derived fields
        if (predictionsSortKey === 'signal') {
            va = signalStrength(a.confidence, a.edge);
            vb = signalStrength(b.confidence, b.edge);
            const order = { 'STRONG': 3, 'MODERATE': 2, 'WEAK': 1 };
            va = order[va?.label] || 0;
            vb = order[vb?.label] || 0;
        }

        if (va == null) return predictionsSortDir === 'asc' ? -1 : 1;
        if (vb == null) return predictionsSortDir === 'asc' ? 1 : -1;

        if (typeof va === 'string' && typeof vb === 'string') {
            return predictionsSortDir === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va);
        }
        return predictionsSortDir === 'asc' ? va - vb : vb - va;
    });

    tbody.innerHTML = sorted.map(p => {
        const yesPct = Math.round(p.probability_yes * 100);
        const marketPct = p.market_price_yes != null ? Math.round(p.market_price_yes * 100) : '—';
        const edgeVal = p.edge != null ? `${p.edge >= 0 ? '+' : ''}${(p.edge * 100).toFixed(1)}` : '—';
        const edgeColor = p.edge >= 0 ? '#28a745' : '#d73a49';
        const confPct = Math.round(p.confidence * 100);
        const confColor = p.confidence > 0.7 ? '#28a745' : p.confidence > 0.4 ? '#f6a623' : '#d73a49';

        const side = p.recommended_side || '?';
        const sideColor = side === 'YES' ? '#28a745' : side === 'NO' ? '#d73a49' : side === 'PASS' ? '#888' : '#aaa';
        const sideBg = side === 'YES' ? '#e6f9ec' : side === 'NO' ? '#fde8e8' : '#f0f2f5';

        const signal = signalStrength(p.confidence, p.edge);
        const signalLabel = signal ? signal.label : '—';
        const signalColor = signal ? signal.color : '#888';
        const signalBg = signal ? signal.bg : '#f0f2f5';

        return `
            <tr>
                <td><a href="/market/${p.market_id}">${p.question}</a></td>
                <td><span class="table-pred-hint" style="background:${sideBg};color:${sideColor}">${side}</span></td>
                <td style="font-weight:700;color:${yesPct >= 50 ? 'var(--green)' : 'var(--red)'}">${yesPct}%</td>
                <td>${marketPct}${marketPct !== '—' ? '%' : ''}</td>
                <td style="font-weight:600;color:${edgeColor}">${edgeVal}${edgeVal !== '—' ? 'pts' : ''}</td>
                <td><span class="confidence-dot" style="background:${confColor}"></span> ${confPct}%</td>
                <td><span class="signal-badge" style="background:${signalBg};color:${signalColor};border-color:${signalColor}33">${signalLabel}</span></td>
                <td>${fmtDate(p.end_date)}</td>
                <td>${fmtAge(p.predicted_at)}</td>
            </tr>
        `;
    }).join('');
}

// Sortable headers for predictions table
document.addEventListener('click', function(e) {
    const th = e.target.closest('#predictions-table thead th[data-sort]');
    if (!th) return;
    const key = th.dataset.sort;
    if (predictionsSortKey === key) {
        predictionsSortDir = predictionsSortDir === 'asc' ? 'desc' : 'asc';
    } else {
        predictionsSortKey = key;
        predictionsSortDir = 'desc';
    }
    updateSortIndicators();
    renderPredictionsTable();
});

function updateSortIndicators() {
    document.querySelectorAll('#predictions-table thead th[data-sort]').forEach(th => {
        const key = th.dataset.sort;
        const arrow = key === predictionsSortKey ? (predictionsSortDir === 'asc' ? ' ▲' : ' ▼') : ' ▾';
        th.textContent = th.textContent.replace(/ [▲▼▾]$/, '') + arrow;
    });
}

// Convert a market question into a prediction statement.
// Strips the trailing "?" so it reads as a statement after the percentage.
// "Will Bitcoin reach $100k?" → "Will Bitcoin reach $100k"
function questionToStatement(q) {
    if (!q) return q;
    return q.trim().replace(/\?+\s*$/, '');
}

function predictionCard(p) {
    const yesPct = Math.round(p.probability_yes * 100);
    const noPct = 100 - yesPct;
    const confColor = p.confidence > 0.7 ? '#28a745' : p.confidence > 0.4 ? '#f6a623' : '#d73a49';
    const factors = (p.key_factors || []).map(f => `<span class="factor-tag">${f}</span>`).join('');
    const oddsBlock = renderOdds(p);

    // Prediction hint: big verdict badge
    const side = p.recommended_side || 'UNKNOWN';
    const sideColor = side === 'YES' ? '#28a745'
        : side === 'NO' ? '#d73a49'
        : side === 'PASS' ? '#888'
        : '#aaa';
    const sideBg = side === 'YES' ? '#e6f9ec'
        : side === 'NO' ? '#fde8e8'
        : side === 'PASS' ? '#f0f2f5'
        : '#f0f2f5';
    const hintLabel = side === 'PASS' ? 'PASS' : side;

    // Build a meaningful prediction statement from the question
    const statement = questionToStatement(p.question);
    const bigPct = yesPct;
    const bigPctColor = yesPct >= 50 ? 'var(--green)' : 'var(--red)';

    // Time remaining
    const time = timeRemaining(p.end_date);
    const timeBadge = time ? `<span class="time-badge" style="color:${time.color}">${time.urgent ? '⏰ ' : ''}${time.text}</span>` : '';

    // Signal strength
    const signal = signalStrength(p.confidence, p.edge);
    const signalBadge = signal ? `<span class="signal-badge" style="background:${signal.bg};color:${signal.color};border-color:${signal.color}33">${signal.label}</span>` : '';

    // AI vs Market comparison
    const marketPct = p.market_price_yes != null ? Math.round(p.market_price_yes * 100) : null;
    const aiVsMarket = marketPct != null ? `
        <div class="ai-vs-market">
            <div class="avm-side">
                <span class="avm-label">AI</span>
                <span class="avm-val" style="color:${bigPctColor}">${yesPct}%</span>
            </div>
            <div class="avm-gap">
                <span class="avm-arrow" style="color:${p.edge >= 0 ? '#28a745' : '#d73a49'}">${p.edge >= 0 ? '▲' : '▼'} ${Math.abs(p.edge * 100).toFixed(1)}pts</span>
            </div>
            <div class="avm-side">
                <span class="avm-label">Market</span>
                <span class="avm-val">${marketPct}%</span>
            </div>
        </div>
    ` : '';

    // Liquidity context
    const liq = p.liquidity != null ? `<span class="liq-tag">${fmt$(p.liquidity)} liquidity</span>` : '';

    return `
        <div class="prediction-card">
            <div class="card-header">
                <h4><a href="/market/${p.market_id}">${p.question}</a></h4>
                <span class="prediction-hint" style="background:${sideBg};color:${sideColor};border-color:${sideColor}33">${hintLabel}</span>
            </div>
            <div class="prediction-big-pct">
                <span class="pct-number" style="color:${bigPctColor}">${bigPct}%</span>
                <span class="pct-statement">${statement}</span>
            </div>
            ${aiVsMarket}
            <div class="prob-bar-wrap">
                <div class="prob-bar" style="--yes-pct:${yesPct}%"></div>
                <div class="prob-values">
                    <span class="yes-val">${yesPct}%</span>
                    <span class="no-val">${noPct}%</span>
                </div>
            </div>
            <div class="context-row">
                ${timeBadge}
                ${signalBadge}
                ${liq}
            </div>
            <div class="confidence-row">
                <span class="confidence-dot" style="background:${confColor}"></span>
                Confidence: ${Math.round(p.confidence * 100)}%
                ${p.edge != null ? `<span class="edge-inline" style="color:${p.edge >= 0 ? '#28a745' : '#d73a49'}"> · Edge: ${p.edge >= 0 ? '+' : ''}${(p.edge * 100).toFixed(1)} pts</span>` : ''}
            </div>
            ${oddsBlock}
            ${p.reasoning ? `<div class="prediction-reasoning">${p.reasoning}</div>` : ''}
            ${factors ? `<div class="key-factors">${factors}</div>` : ''}
            <div class="prediction-meta">
                <span>🤖 ${p.model}</span>
                <span>${fmtAge(p.predicted_at)}</span>
            </div>
        </div>
    `;
}

function renderOdds(p) {
    if (p.market_price_yes == null) return '';
    const marketPct = Math.round(p.market_price_yes * 100);
    const edge = p.edge || 0;
    const edgePct = (edge * 100).toFixed(1);
    const edgeSign = edge >= 0 ? '+' : '';
    const kellyPct = p.kelly_fraction != null ? (p.kelly_fraction * 100).toFixed(1) : '0.0';

    return `
        <div class="odds-row">
            <div class="odds-cell">
                <span class="odds-label">Market YES</span>
                <span class="odds-val">${marketPct}¢</span>
            </div>
            <div class="odds-cell">
                <span class="odds-label">Edge</span>
                <span class="odds-val" style="color:${edge >= 0 ? '#28a745' : '#d73a49'}">${edgeSign}${edgePct} pts</span>
            </div>
            <div class="odds-cell">
                <span class="odds-label">Kelly</span>
                <span class="odds-val">${kellyPct}%</span>
            </div>
        </div>
    `;
}
