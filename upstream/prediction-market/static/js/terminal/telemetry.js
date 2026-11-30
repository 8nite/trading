/**
 * telemetry.js — Terminal V4.2 footer execution telemetry (§2.6).
 *
 * Renders median trade size, average trade size, VWAP sum, total deposits,
 * volume and fill count. The authoritative source is GET
 * /api/engine/telemetry — every displayed figure equals that response's
 * field after formatting (VAL-UI-018 exact-match contract), refreshed on a
 * 5 s cadence plus an immediate refresh whenever a fill event streams in.
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var REFRESH_MS = 5000;
    var els = {};

    function render(t) {
        if (!t) return;
        // sizes are shares; money fields get $ + thousands separators.
        // Rounding matches the validator's ±$0.01 tolerance exactly.
        els.median.textContent = String(Math.round(Number(t.median_size || 0)));
        els.avg.textContent = Number(t.avg_size || 0).toFixed(1);
        els.vwap.textContent = F.money(t.vwap_sum || 0);
        els.deposits.textContent = F.money(t.deposits || 0);
        els.volume.textContent = F.money(t.volume || 0);
        els.fills.textContent = String(Math.round(Number(t.fill_count || 0)));
        // publish for wallet cross-checks (VAL-CROSS-102/113)
        var W = window.TermWallet = window.TermWallet || {};
        W.telemetryFillCount = Math.round(Number(t.fill_count || 0));
        W.telemetryVolume = t.volume || 0;
    }

    function refresh() {
        return fetch('/api/engine/telemetry', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(render)
            .catch(function () { /* degraded boot: keep last values */ });
    }

    document.addEventListener('DOMContentLoaded', function () {
        els = {
            median: document.querySelector('[data-tel="median_size"]'),
            avg: document.querySelector('[data-tel="avg_size"]'),
            vwap: document.querySelector('[data-tel="vwap_sum"]'),
            deposits: document.querySelector('[data-tel="deposits"]'),
            volume: document.querySelector('[data-tel="volume"]'),
            fills: document.querySelector('[data-tel="fill_count"]'),
            src: document.getElementById('footer-src')
        };
        refresh();
        setInterval(refresh, REFRESH_MS);
        BUS.on('fill', function () { setTimeout(refresh, 250); });
        BUS.on('status', function (mode) {
            els.src.textContent = 'src ' + mode;
        });
    });
}());
