document.addEventListener('DOMContentLoaded', function () {
    loadMarketDetails();
    loadPredictions();
});

function fmt$(v) {
    if (v === null || v === undefined || isNaN(v)) return 'N/A';
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }).format(v);
}

// ── Market details ────────────────────────────────────────────────────────────
function loadMarketDetails() {
    fetch(`/api/markets/${MARKET_ID}`)
        .then(r => r.json())
        .then(d => {
            document.getElementById('market-question').textContent = d.question || 'Unknown';
            const polyUrl = d.slug ? `https://polymarket.com/event/${d.slug}` : null;
            const outcomesStr = (d.outcomes || []).map(o => {
                const name = o.name || o;
                const price = (o && o.price != null) ? ` ${Math.round(o.price * 100)}¢` : '';
                return `${name}${price}`;
            }).join(', ');
            document.getElementById('market-meta').innerHTML = `
                <span>💧 Liquidity: <strong>${fmt$(d.liquidity)}</strong></span>
                <span>📅 Ends: <strong>${d.end_date ? new Date(d.end_date).toLocaleDateString() : 'N/A'}</strong></span>
                <span>Outcomes: <strong>${outcomesStr}</strong></span>
                ${polyUrl ? `<span><a href="${polyUrl}" target="_blank" rel="noopener">🔗 View on Polymarket</a></span>` : ''}
            `;
        });
}

// ── Predictions ───────────────────────────────────────────────────────────────
function loadPredictions() {
    fetch(`/api/predictions/${MARKET_ID}`)
        .then(r => r.json())
        .then(preds => {
            const content = document.getElementById('prediction-content');
            if (!preds.length) return; // keep default message
            renderPrediction(preds[0], content);
        });
}

function renderOdds(p) {
    if (p.market_price_yes == null) return '';
    const marketPct = Math.round(p.market_price_yes * 100);
    const edge = p.edge || 0;
    const edgePct = (edge * 100).toFixed(1);
    const edgeSign = edge >= 0 ? '+' : '';
    const side = p.recommended_side || 'UNKNOWN';
    const kellyPct = p.kelly_fraction != null ? (p.kelly_fraction * 100).toFixed(1) : '0.0';
    const sideColor = side === 'YES' ? '#28a745' : side === 'NO' ? '#d73a49' : '#888';
    return `
        <div class="odds-row" style="margin-bottom:1rem">
            <div class="odds-cell"><span class="odds-label">Market YES</span><span class="odds-val">${marketPct}¢</span></div>
            <div class="odds-cell"><span class="odds-label">Edge</span><span class="odds-val" style="color:${edge >= 0 ? '#28a745' : '#d73a49'}">${edgeSign}${edgePct} pts</span></div>
            <div class="odds-cell"><span class="odds-label">Bet</span><span class="odds-val" style="color:${sideColor};font-weight:600">${side}</span></div>
            <div class="odds-cell"><span class="odds-label">Kelly</span><span class="odds-val">${kellyPct}%</span></div>
        </div>
    `;
}

function renderPrediction(p, container) {
    const yesPct = Math.round(p.probability_yes * 100);
    const noPct = 100 - yesPct;
    const confColor = p.confidence > 0.7 ? '#28a745' : p.confidence > 0.4 ? '#f6a623' : '#d73a49';
    const factors = (p.key_factors || []).map(f => `<span class="factor-tag">${f}</span>`).join('');

    container.innerHTML = `
        <div style="margin-bottom:1rem">
            <div style="display:flex;justify-content:space-between;font-size:11px;color:#6a737d;margin-bottom:4px">
                <span>YES</span><span>NO</span>
            </div>
            <div class="prob-bar" style="--yes-pct:${yesPct}%;height:12px;border-radius:6px"></div>
            <div style="display:flex;justify-content:space-between;margin-top:6px;font-size:1.4rem;font-weight:700">
                <span style="color:#28a745">${yesPct}%</span>
                <span style="color:#d73a49">${noPct}%</span>
            </div>
            <div style="font-size:12px;color:#6a737d;margin-top:4px">
                <span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${confColor};margin-right:4px"></span>
                Confidence: ${Math.round(p.confidence * 100)}%
                · Model: ${p.model}
                · ${new Date(p.predicted_at).toLocaleString()}
            </div>
        </div>
        ${renderOdds(p)}
        ${p.reasoning ? `<div style="font-size:13px;line-height:1.6;margin-bottom:1rem">${p.reasoning}</div>` : ''}
        ${factors ? `<div class="key-factors" style="margin-bottom:1rem">${factors}</div>` : ''}
        <div class="debate-section">
            <strong style="font-size:12px;color:#6a737d">DEBATE</strong>
            <div class="debate-grid">
                <div class="debate-card bull-card">
                    <strong>🐂 Bull (YES)</strong>
                    ${p.bull_argument || '—'}
                </div>
                <div class="debate-card bear-card">
                    <strong>🐻 Bear (NO)</strong>
                    ${p.bear_argument || '—'}
                </div>
            </div>
        </div>
    `;
}

function triggerPrediction() {
    const btn = document.getElementById('predict-btn');
    btn.disabled = true;
    btn.textContent = 'Running… (takes ~30s)';

    fetch(`/api/predictions/trigger/${MARKET_ID}`, { method: 'POST' })
        .then(r => r.json())
        .then(() => {
            btn.textContent = 'Waiting for result…';
            // Poll every 5s for up to 2 minutes
            let tries = 0;
            const poll = setInterval(() => {
                tries++;
                fetch(`/api/predictions/${MARKET_ID}`)
                    .then(r => r.json())
                    .then(preds => {
                        if (preds.length) {
                            clearInterval(poll);
                            btn.disabled = false;
                            btn.textContent = 'Re-run Prediction';
                            renderPrediction(preds[0], document.getElementById('prediction-content'));
                        } else if (tries > 24) {
                            clearInterval(poll);
                            btn.disabled = false;
                            btn.textContent = 'Run Prediction';
                        }
                    });
            }, 5000);
        })
        .catch(() => {
            btn.disabled = false;
            btn.textContent = 'Run Prediction';
        });
}
