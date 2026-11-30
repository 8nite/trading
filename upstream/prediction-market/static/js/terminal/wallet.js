/**
 * wallet.js — Terminal V4.2 wallet & risk panel (architecture §2.6, left).
 *
 * Renders lifetime PnL (red + minus when negative), total fills, win rate,
 * drawdown index gauge (x/10), directional Up%/Down% split bar and the
 * matched/residual inventory split donut. All values derive from the
 * streamed engine snapshot; the same matched/residual percentages are
 * exposed on window.TermWallet for the Sankey panel to mirror exactly
 * (VAL-UI-011 / VAL-UI-016 consistency).
 *
 * Feature terminal-trade-history-winrate-clarity: adds explicit equity vs
 * deposited vs PnL breakdown with tooltip explaining 'win rate = settled
 * windows won / decided, not dollars — equity = cash + unrealized, PnL =
 * equity - deposited, high price needs higher win% to profit'; shows
 * realized/unrealized split under PnL.
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var TOOLTIP = 'win rate = settled windows won / decided, not dollars \u2014 equity = cash + unrealized, PnL = equity - deposited, high price needs higher win% to profit';

    var el = {};

    var curve = [];            // [{ts, equity}] oldest-first, full history
    var lastDeposited = 0;
    var eqCanvas = null, eqCtx = null;

    function $(id) { return document.getElementById(id); }

    function setText(node, text) {
        if (node && node.textContent !== text) node.textContent = text;
    }

    function render(snap) {
        if (!snap) return;
        var broker = snap.broker || {};
        var risk = snap.risk || {};
        var telemetryFills = null;

        // fill count: prefer the live snapshot's telemetry-equivalent value
        // when present; the state payload does not carry fill_count so the
        // panel falls back to the last known REST telemetry number.
        if (typeof snap.fill_count === 'number') telemetryFills = snap.fill_count;

        /* lifetime PnL = equity − deposited (VAL-UI-019 cross-check)
         * Feature adds realized/unrealized split and explicit equity/deposited lines. */
        var deposited = Number(broker.deposited || 0);
        var equity = Number(broker.equity || 0);
        var realized = Number(broker.realized_pnl);
        if (!isFinite(realized)) realized = 0;
        var unrealized = Number(broker.unrealized_pnl);
        if (!isFinite(unrealized)) unrealized = 0;
        var pnl = equity - deposited;
        // If broker lacks explicit split but equity/deposited give pnl, keep consistent:
        // realized + unrealized should approx equal pnl for trading Pnl; but we display as is.
        setText(el.pnl, F.money(pnl));
        if (el.pnl) {
            el.pnl.classList.remove('neg-pnl', 'up');
            el.pnl.classList.add(pnl < 0 ? 'neg-pnl' : 'up');
            el.pnl.title = TOOLTIP;
        }
        // explicit breakdown lines: equity vs deposited vs PnL + realized/unrealized
        setText(el.equity, 'equity ' + F.money(equity));
        if (el.equity) el.equity.title = TOOLTIP;
        setText(el.deposited, 'deposited ' + F.money(deposited));
        if (el.deposited) el.deposited.title = TOOLTIP;
        // realized / unrealized split under PnL
        if (el.realized) setText(el.realized, 'realized ' + F.money(realized));
        if (el.unrealized) setText(el.unrealized, 'unrealized ' + F.money(unrealized));
        if (el.pnlBreakdown) el.pnlBreakdown.title = 'realized = settled PnL booked; unrealized = open positions marked at mid — ' + TOOLTIP;

        /* fills + win rate — win rate = wins / decided (not dollars) */
        if (telemetryFills !== null && el.fills) {
            setText(el.fills, String(telemetryFills));
        }
        var wins = Math.max(0, Math.round(Number(risk.wins || 0)));
        var losses = Math.max(0, Math.round(Number(risk.losses || 0)));
        var decided = wins + losses;
        setText(el.record, wins + 'W / ' + losses + 'L');
        setText(el.winrate, decided > 0 ? F.pctValue(wins / decided * 100, 1)
                                        : '0%');
        var winTip = (decided > 0 ?
            (wins + ' of ' + decided + ' decided windows won — ') :
            'no settled trades yet — ') + TOOLTIP;
        if (el.winrate) el.winrate.title = winTip;
        if (el.record) el.record.title = winTip;
        if (el.winrateInfo) el.winrateInfo.title = winTip;

        /* drawdown index gauge (x/10, VAL-UI-009) */
        var dd = Math.min(10, Math.max(0, Number(risk.drawdown_index || 0)));
        setText(el.ddVal, dd.toFixed(1) + '/10');
        if (el.ddGauge) el.ddGauge.style.width = (dd * 10).toFixed(1) + '%';

        /* directional split bar (Up% vs Down%, sums ~100%).
         * Engine publishes these as FRACTIONS (0..1) — normalize defensively
         * so either convention renders correctly. */
        var upPct = clampPct(asPercent(risk.up_pct));
        var downPct = clampPct(asPercent(risk.down_pct));
        var total = upPct + downPct;
        var upShare = total > 0 ? upPct / total * 100 : 50;
        var downShare = total > 0 ? downPct / total * 100 : 50;
        // zero-inventory honest empty state: empty bar + explicit labels
        if (total === 0) { upShare = 0; downShare = 0; }
        if (el.dirUp) el.dirUp.style.width = upShare.toFixed(1) + '%';
        if (el.dirDown) el.dirDown.style.width = downShare.toFixed(1) + '%';
        setText(el.dirUpLbl, F.pctValue(upPct, 0) + ' Up');
        setText(el.dirDownLbl, F.pctValue(downPct, 0) + ' Down');

        /* matched / residual split (donut + shared readout for Sankey) */
        var matched = clampPct(asPercent(risk.matched_pct));
        var residual = clampPct(asPercent(risk.residual_pct));
        renderDonut(matched, residual);
        publishSplit(matched, residual);

        lastDeposited = deposited;
        drawCurve();
    }

    function clampPct(v) {
        var n = Number(v);
        if (!isFinite(n) || n < 0) return 0;
        return Math.min(100, n);
    }

    /** Engine publishes inventory shares as 0..1 fractions; accept both. */
    function asPercent(v) {
        var n = Number(v);
        if (!isFinite(n)) return 0;
        return n <= 1 ? n * 100 : n;
    }

    function renderDonut(matched, residual) {
        var svg = el.donut;
        var center = el.splitCenter;
        var total = matched + residual;
        if (!svg) return;
        if (total <= 0.05) {
            svg.innerHTML =
                '<circle cx="21" cy="21" r="15.9" fill="none" stroke="#131a24" stroke-width="6"/>';
            setText(center, '—');
            return;
        }
        // matched share of the two-sided inventory split (donut segments)
        var mShare = matched / total;
        var r = 15.9;
        var circ = 2 * Math.PI * r;
        var mLen = circ * mShare;
        svg.innerHTML =
            '<circle cx="21" cy="21" r="' + r + '" fill="none" stroke="#ffb347"' +
            ' stroke-width="6" stroke-dasharray="0 ' + circ.toFixed(2) + '" transform="rotate(-90 21 21)"/>' +
            '<circle cx="21" cy="21" r="' + r + '" fill="none" stroke="#35d07f"' +
            ' stroke-width="6" stroke-dasharray="' + mLen.toFixed(2) + ' ' +
            circ.toFixed(2) + '" transform="rotate(-90 21 21)"/>' +
            '<circle cx="21" cy="21" r="' + r + '" fill="none" stroke="#ffb347"' +
            ' stroke-width="6" stroke-dasharray="0 ' + circ.toFixed(2) + '"' +
            ' stroke-dashoffset="' + (-mLen).toFixed(2) + '" transform="rotate(-90 21 21)"/>';
        setText(center, '<b>' + Math.round(mShare * 100) + '%</b><br>matched');
        center.innerHTML = '<b>' + Math.round(mShare * 100) + '%</b> matched';
    }

    /* equity curve: full history line + deposited baseline (canvas) */
    function fetchCurve() {
        fetch('/api/engine/equity?limit=20000', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (pts) {
                if (Array.isArray(pts) && pts.length) {
                    curve = pts;
                    drawCurve();
                }
            })
            .catch(function () { /* degraded boot */ });
    }

    function drawCurve() {
        if (!eqCtx || curve.length < 2) return;
        var w = eqCanvas.clientWidth || eqCanvas.width;
        var h = eqCanvas.clientHeight || eqCanvas.height;
        if (eqCanvas.width !== w || eqCanvas.height !== h) {
            eqCanvas.width = w;
            eqCanvas.height = h;
        }
        var ctx = eqCtx;
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = '#07090c';
        ctx.fillRect(0, 0, w, h);
        var lo = Infinity, hi = -Infinity, i;
        for (i = 0; i < curve.length; i++) {
            var e = Number(curve[i].equity);
            if (!isFinite(e)) continue;
            if (e < lo) lo = e;
            if (e > hi) hi = e;
        }
        if (!isFinite(lo) || !isFinite(hi)) return;
        if (isFinite(lastDeposited)) {
            lo = Math.min(lo, lastDeposited);
            hi = Math.max(hi, lastDeposited);
        }
        if (hi - lo < 1) { hi += 1; lo -= 1; }
        var pad = (hi - lo) * 0.08;
        lo -= pad; hi += pad;
        var x0 = 4, y0 = 6, plotW = w - 56, plotH = h - 12;
        function px(t, t0, t1) {
            return x0 + (t1 > t0 ? (t - t0) / (t1 - t0) : 0) * plotW;
        }
        function py(v) { return y0 + (1 - (v - lo) / (hi - lo)) * plotH; }
        // deposited baseline
        if (isFinite(lastDeposited) && lastDeposited > 0) {
            ctx.strokeStyle = '#45536a';
            ctx.setLineDash([4, 3]);
            ctx.beginPath();
            ctx.moveTo(x0, py(lastDeposited));
            ctx.lineTo(x0 + plotW, py(lastDeposited));
            ctx.stroke();
            ctx.setLineDash([]);
        }
        // equity polyline, downsampled to pixel width
        var t0 = Number(curve[0].ts), t1 = Number(curve[curve.length - 1].ts);
        var stride = Math.max(1, Math.floor(curve.length / Math.max(1, plotW)));
        var last = Number(curve[curve.length - 1].equity);
        ctx.strokeStyle = (isFinite(last) && isFinite(lastDeposited) &&
                           last < lastDeposited) ? '#ff5c5c' : '#35d07f';
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        var started = false;
        for (i = 0; i < curve.length; i += stride) {
            var v = Number(curve[i].equity);
            if (!isFinite(v)) continue;
            var cx = px(Number(curve[i].ts), t0, t1), cy = py(v);
            if (!started) { ctx.moveTo(cx, cy); started = true; }
            else ctx.lineTo(cx, cy);
        }
        ctx.stroke();
        // min/max labels + range note
        ctx.fillStyle = '#45536a';
        ctx.font = '9px monospace';
        ctx.fillText(F.money(hi - pad), x0 + plotW + 4, y0 + 8);
        ctx.fillText(F.money(lo + pad), x0 + plotW + 4, y0 + plotH);
        setText(el.range, curve.length + ' pts · ' +
            new Date(t0 * 1000).toLocaleDateString() + ' → now');
    }

    function publishSplit(matched, residual) {
        var total = matched + residual;
        var mPct = total > 0 ? matched / total * 100 : 0;
        var rPct = total > 0 ? residual / total * 100 : 0;
        setText(el.matchedPct, total > 0 ? F.pctValue(mPct, 1) : '—');
        setText(el.residualPct, total > 0 ? F.pctValue(rPct, 1) : '—');
        // shared with sankey.js so both panels show the SAME numbers ±0
        window.TermWallet = window.TermWallet || {};
        window.TermWallet.matchedPct = mPct;
        window.TermWallet.residualPct = rPct;
        window.TermWallet.hasInventory = total > 0;
    }

    document.addEventListener('DOMContentLoaded', function () {
        el = {
            pnl: $('w-pnl'),
            pnlBreakdown: $('w-pnl-breakdown'),
            realized: $('w-realized'),
            unrealized: $('w-unrealized'),
            equity: $('w-equity'),
            deposited: $('w-deposited'),
            fills: $('w-fills'),
            winrate: $('w-winrate'),
            winrateInfo: document.querySelector('.w-info'),
            record: $('w-record'),
            ddVal: $('w-dd-val'),
            ddGauge: $('w-dd-gauge'),
            dirUp: $('w-dir-up'),
            dirDown: $('w-dir-down'),
            dirUpLbl: $('w-dir-up-lbl'),
            dirDownLbl: $('w-dir-down-lbl'),
            donut: $('w-split-donut'),
            splitCenter: $('w-split-center'),
            matchedPct: $('w-matched-pct'),
            residualPct: $('w-residual-pct'),
            range: $('w-equity-range')
        };
        eqCanvas = $('w-equity-curve');
        if (eqCanvas) eqCtx = eqCanvas.getContext('2d');
        BUS.on('state', render);
        fetchCurve();

        // fill counter: keep an authoritative total from REST telemetry
        fetch('/api/engine/telemetry', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (t) {
                if (t && typeof t.fill_count === 'number' && el.fills) {
                    setText(el.fills, String(t.fill_count));
                    window.TermWallet = window.TermWallet || {};
                    window.TermWallet.telemetryFillCount = t.fill_count;
                }
            })
            .catch(function () { /* degraded boot */ });
        BUS.on('fill', function () {
            // optimistic increment between telemetry refreshes keeps the
            // counter visibly alive without contradicting REST for long.
            if (el.fills) {
                var n = parseInt(el.fills.textContent.replace(/[^0-9]/g, ''), 10);
                if (isFinite(n)) setText(el.fills, String(n + 1));
            }
        });
        // re-sync the exact REST number every 30 s (curve rides along —
        // samples land ~1/sec plus on every settlement; the endpoint returns
        // the newest window so the last point tracks the live number)
        setInterval(function () {
            fetchCurve();
            fetch('/api/engine/telemetry', { cache: 'no-store' })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (t) {
                    if (t && typeof t.fill_count === 'number' && el.fills) {
                        setText(el.fills, String(t.fill_count));
                        window.TermWallet = window.TermWallet || {};
                        window.TermWallet.telemetryFillCount = t.fill_count;
                    }
                })
                .catch(function () { });
        }, 30000);
    });
}());
