/**
 * trade-history.js — Terminal V4.2 Trade History panel
 * (feature terminal-trade-history-winrate-clarity).
 *
 * Paginated table of recent fills from GET /api/engine/fills?limit=50
 * (and /api/engine/positions for context), capped 50 rows newest first.
 * Columns: time (local HH:MM:SS), window_id (BTC-5M etc), side BUY/SELL,
 * price ¢, size, fee $, liquidity MAKER/TAKER, realized PnL per fill where
 * available; auto-refresh on state_tick and fill events, 15s fallback polling,
 * graceful 503 degraded handling, dark desk aesthetic matching existing panels.
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var LIMIT = 50;
    var POLL_MS = 15000;
    var PAGE_SIZE = 10;

    var fills = [];
    var positions = [];
    var currentPage = 0;
    var degradeVisible = false;
    var fetchInFlight = false;

    var el = {};

    function $(id) { return document.getElementById(id); }

    function shortWindowLabel(windowId) {
        var s = String(windowId || '');
        if (!s) return '—';
        var parts = s.split('-');
        // slug form: {asset}-updown-{tf}-{epoch} => asset=parts[0], tf=parts[2]
        if (parts.length >= 3) {
            var asset = parts[0].toUpperCase();
            var tf = parts[2].toUpperCase();
            // tf is like 5m, 15m — keep as is; asset BTC/ETH
            if (asset && tf) return asset + '-' + tf;
        }
        // fallback: truncate raw id for table compactness but keep full in title
        return s.length > 18 ? s.slice(0, 18) + '…' : s;
    }

    function render() {
        if (!el.body) return;
        var total = fills.length;
        var totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
        if (currentPage >= totalPages) currentPage = totalPages - 1;
        if (currentPage < 0) currentPage = 0;

        // empty state
        if (total === 0) {
            el.body.innerHTML = '<tr class="th-empty-row"><td colspan="8" class="th-empty">no fills yet</td></tr>';
            if (el.pagination) el.pagination.style.display = 'none';
            if (el.note) el.note.textContent = 'no fills yet — waiting for first fill';
            return;
        }

        var start = currentPage * PAGE_SIZE;
        var end = Math.min(start + PAGE_SIZE, total);
        var slice = fills.slice(start, end);

        var html = '';
        for (var i = 0; i < slice.length; i++) {
            var f = slice[i];
            var ts = Number(f.ts);
            var timeStr = F.clock(ts);
            var winLabel = shortWindowLabel(f.window_id);
            var fullWin = String(f.window_id || '');
            var side = String(f.side || '').toUpperCase();
            var sideCls = side === 'BUY' ? 'up' : (side === 'SELL' ? 'down' : '');
            var price = F.cents(f.price_cents);
            var size = String(f.size != null ? f.size : '—');
            var fee = F.money(f.fee_usd != null ? f.fee_usd : 0);
            var liq = String(f.liquidity || '—').toUpperCase();
            var liqCls = liq === 'MAKER' ? 'th-maker' : (liq === 'TAKER' ? 'th-taker' : '');
            // realized PnL per fill where available — fills API has no per-fill PnL; show dash
            var pnlVal = f.realized_pnl;
            var pnlStr = (pnlVal !== undefined && pnlVal !== null && isFinite(Number(pnlVal))) ? F.money(Number(pnlVal)) : '—';
            var pnlCls = (isFinite(Number(pnlVal)) && Number(pnlVal) < 0) ? 'down' : (isFinite(Number(pnlVal)) && Number(pnlVal) > 0 ? 'up' : '');

            html += '<tr class="th-row">'
                + '<td class="mono-num th-time" title="' + escapeHtml(String(f.ts || '')) + '">' + escapeHtml(timeStr) + '</td>'
                + '<td class="mono-num th-window" title="' + escapeHtml(fullWin) + '">' + escapeHtml(winLabel) + '</td>'
                + '<td class="mono-num th-side ' + sideCls + '">' + escapeHtml(side) + '</td>'
                + '<td class="mono-num th-price">' + escapeHtml(price) + '</td>'
                + '<td class="mono-num th-size">' + escapeHtml(size) + '</td>'
                + '<td class="mono-num th-fee">' + escapeHtml(fee) + '</td>'
                + '<td class="mono-num th-liq ' + liqCls + '">' + escapeHtml(liq) + '</td>'
                + '<td class="mono-num th-pnl ' + pnlCls + '">' + escapeHtml(pnlStr) + '</td>'
                + '</tr>';
        }
        el.body.innerHTML = html;

        // pagination controls
        if (el.pagination && el.pageInfo) {
            if (total > PAGE_SIZE) {
                el.pagination.style.display = 'flex';
                el.pageInfo.textContent = (currentPage + 1) + ' / ' + totalPages + ' · ' + total + ' fills';
                if (el.prevBtn) el.prevBtn.disabled = currentPage === 0;
                if (el.nextBtn) el.nextBtn.disabled = currentPage >= totalPages - 1;
            } else {
                el.pagination.style.display = 'none';
            }
        }
        if (el.note) {
            el.note.textContent = total + ' fills · newest first · capped ' + LIMIT;
        }
        // positions context note: subtle, not intrusive
        if (el.positionsNote) {
            if (positions && positions.length > 0) {
                el.positionsNote.textContent = positions.length + ' open position' + (positions.length === 1 ? '' : 's');
                el.positionsNote.style.display = 'block';
            } else {
                el.positionsNote.style.display = 'none';
            }
        }
    }

    function escapeHtml(s) {
        return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function setDegrade(show) {
        degradeVisible = !!show;
        if (el.degrade) el.degrade.style.display = show ? 'block' : 'none';
    }

    function fetchFills() {
        if (fetchInFlight) return;
        fetchInFlight = true;
        fetch('/api/engine/fills?limit=' + LIMIT, { cache: 'no-store' })
            .then(function (r) {
                if (!r.ok) {
                    if (r.status === 503) setDegrade(true);
                    // on any non-ok, keep last data but ensure empty state still shows placeholder if never loaded
                    throw new Error('fills fetch ' + r.status);
                }
                setDegrade(false);
                return r.json();
            })
            .then(function (data) {
                var arr = Array.isArray(data) ? data : (data && Array.isArray(data.fills) ? data.fills : []);
                // ensure newest first: API already returns newest first (ts DESC), but enforce sort as fallback
                // Keep capped 50 newest first
                if (arr.length > LIMIT) arr = arr.slice(0, LIMIT);
                // sort newest first if not already sorted: check ts descending
                // Don't re-sort if already descending to preserve stable API order
                var needsSort = false;
                for (var k = 1; k < arr.length; k++) {
                    if (Number(arr[k].ts) > Number(arr[k - 1].ts)) { needsSort = true; break; }
                }
                if (needsSort) {
                    arr.sort(function (a, b) { return Number(b.ts) - Number(a.ts); });
                }
                fills = arr;
                // keep currentPage within bounds after data change; reset to 0 if newest fills arrived and user on first page? Keep position but clamp
                render();
            })
            .catch(function (err) {
                // degraded: keep last fills, show degrade indicator; no console error flood (single warn max)
                if (err && err.message && err.message.indexOf('503') !== -1) {
                    // 503 already handled
                } else {
                    // network error also degraded: show indicator but not spam console
                }
                // if we have never loaded and fetch failed, keep empty state but show degrade
                if (fills.length === 0 && el.body && !el.body.querySelector('.th-empty')) {
                    render();
                }
            })
            .then(function () { fetchInFlight = false; });
    }

    function fetchPositions() {
        fetch('/api/engine/positions', { cache: 'no-store' })
            .then(function (r) {
                if (!r.ok) {
                    if (r.status === 503) {
                        // positions 503 is also degraded; don't clear existing positions
                        return null;
                    }
                    throw new Error('positions fetch ' + r.status);
                }
                return r.json();
            })
            .then(function (data) {
                if (data === null) return; // degraded 503
                var arr = Array.isArray(data) ? data : (data && Array.isArray(data.positions) ? data.positions : []);
                positions = arr;
                // minor re-render for positions note only, not full table unless we use positions to enrich rows
                if (el.positionsNote) {
                    if (positions.length > 0) {
                        el.positionsNote.textContent = positions.length + ' open position' + (positions.length === 1 ? '' : 's');
                        el.positionsNote.style.display = 'block';
                    } else {
                        el.positionsNote.style.display = 'none';
                    }
                }
            })
            .catch(function () {
                // graceful degraded: keep last positions, no console spam
            });
    }

    function fetchAll() {
        fetchFills();
        fetchPositions();
    }

    document.addEventListener('DOMContentLoaded', function () {
        el.body = $('trade-history-body');
        el.pagination = $('trade-history-pagination');
        el.pageInfo = $('th-page-info');
        el.prevBtn = $('th-prev');
        el.nextBtn = $('th-next');
        el.degrade = $('trade-history-degrade');
        el.positionsNote = $('trade-history-positions-note');
        el.note = $('trade-history-note');

        if (el.prevBtn) {
            el.prevBtn.addEventListener('click', function () {
                if (currentPage > 0) { currentPage--; render(); }
            });
        }
        if (el.nextBtn) {
            el.nextBtn.addEventListener('click', function () {
                var totalPages = Math.max(1, Math.ceil(fills.length / PAGE_SIZE));
                if (currentPage < totalPages - 1) { currentPage++; render(); }
            });
        }

        // initial fetch
        fetchAll();
        render();

        // polling fallback 15s for fills+positions with graceful 503 handling
        setInterval(fetchAll, POLL_MS);

        // auto-refresh on state_tick and fill events (bus)
        if (BUS) {
            BUS.on('state', function () {
                fetchFills();
                // also refresh positions context on state tick (15s fallback covers steady polling)
                fetchPositions();
            });
            BUS.on('fill', function () {
                // immediate refresh on fill
                fetchFills();
                // also refresh positions context quickly
                setTimeout(fetchPositions, 250);
            });
        }
        // also listen to tape? fills already covered via fill_event
    });
}());
