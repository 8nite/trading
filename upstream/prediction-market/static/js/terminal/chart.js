/**
 * chart.js — Terminal V4.2 center-top: reference-spot candlesticks +
 * binary order ladder with the window selector (architecture §2.6).
 *
 * Chart: 5 s OHLC buckets built server-side from real SpotFeed ticks
 * (spots.BTC.chart, bounded tail) rendered on Canvas. Candles grow/update
 * in place from streamed snapshots — never a page reload (VAL-UI-012).
 * Broker fills overlay as markers (recent_fills).
 *
 * Ladder: the terminal's primary interactive control. Window selector chips
 * (one per active window) switch which book/quotes the ladder shows; the
 * selected chip is visually highlighted and every chip responds to clicks
 * (VAL-CROSS-111). Rows cover a cent-level focus range around the market
 * mid — always including 40¢–60¢ — showing the MARKET best bid/ask and the
 * BOT's own resting quotes in distinct styles (VAL-UI-013).
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var LADDER_ROWS = 21;          // odd → a mid row exists
    var FOCUS_MIN = 40, FOCUS_MAX = 60;

    var chartCanvas = null, chartCtx = null;
    var ladderBody = null, chipRow = null, ladderNote = null;
    var selectedWindow = null;     // user-picked focus window id
    var lastCandleKey = -1;
    var lastPaintSig = '';

    /* =============================================================== chart */

    function drawChart(snap) {
        if (!chartCtx) return;
        var spots = (snap && snap.spots) || {};
        var btc = spots.BTC || {};
        var candles = btc.chart || [];
        var fills = (snap && snap.recent_fills) || [];

        var w = chartCanvas.clientWidth || chartCanvas.width;
        var h = chartCanvas.clientHeight || chartCanvas.height;
        // keep backing store matched to CSS size for crisp 1:1 pixels
        if (chartCanvas.width !== w || chartCanvas.height !== h) {
            chartCanvas.width = w;
            chartCanvas.height = h;
        }
        var ctx = chartCtx;
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = '#07090c';
        ctx.fillRect(0, 0, w, h);

        // axes frame + labels even with zero data (coherent empty state)
        ctx.strokeStyle = '#1d2633';
        ctx.lineWidth = 1;
        ctx.strokeRect(0.5, 0.5, w - 1, h - 1);
        ctx.fillStyle = '#45536a';
        ctx.font = '9px monospace';

        if (!candles.length) {
            ctx.fillText('waiting for spot ticks…', 10, h / 2);
            lastCandleKey = -1;
            return;
        }

        // price range over visible candles (+ small pad)
        var lo = Infinity, hi = -Infinity;
        candles.forEach(function (c) {
            lo = Math.min(lo, c.l); hi = Math.max(hi, c.h);
        });
        var pad = Math.max((hi - lo) * 0.06, hi * 0.0002);
        lo -= pad; hi += pad;
        var padR = 62;                       // right gutter for price scale
        var plotW = w - padR - 8, plotH = h - 20;
        var x0 = 6, y0 = 8;

        function py(p) { return y0 + (1 - (p - lo) / (hi - lo)) * plotH; }

        // horizontal gridlines + right-side price labels
        var gridN = 4, i, gv;
        ctx.strokeStyle = '#131a24';
        for (i = 0; i <= gridN; i++) {
            gv = lo + (hi - lo) * i / gridN;
            var gy = Math.round(py(gv)) + 0.5;
            ctx.beginPath();
            ctx.moveTo(x0, gy); ctx.lineTo(x0 + plotW, gy);
            ctx.stroke();
            ctx.fillStyle = '#45536a';
            ctx.fillText('$' + Math.round(gv).toLocaleString('en-US'),
                         x0 + plotW + 6, gy + 3);
        }

        // candles: slot width fixed by bucket count so the newest sits at
        // the right edge and history scrolls left as new buckets arrive
        var n = candles.length;
        var slot = plotW / Math.max(48, n);   // ≥48 slots keeps early growth sane
        var bodyW = Math.max(2, Math.min(11, slot * 0.62));
        for (i = 0; i < n; i++) {
            var c = candles[i];
            var cx = x0 + plotW - (n - 1 - i) * slot - slot / 2;
            var upBar = c.c >= c.o;
            ctx.strokeStyle = ctx.fillStyle =
                upBar ? '#35d07f' : '#ff5c5c';
            // wick
            ctx.beginPath();
            ctx.moveTo(Math.round(cx) + 0.5, py(c.h));
            ctx.lineTo(Math.round(cx) + 0.5, py(c.l));
            ctx.stroke();
            // body
            var yo = py(c.o), yc = py(c.c);
            var top = Math.min(yo, yc), bh = Math.max(1, Math.abs(yc - yo));
            ctx.fillRect(Math.round(cx - bodyW / 2), top, bodyW, bh);
        }

        // fill markers: map each fill's ts onto the nearest candle slot
        var firstT = candles[0].t, bucketS = (n > 1)
            ? Math.max(1, candles[n - 1].t - candles[n - 2].t) : 5;
        ctx.fillStyle = '#ffb347';
        fills.forEach(function (f) {
            var ts = Number(f.ts || 0);
            if (!ts) return;
            var idx = Math.round((ts - firstT) / bucketS);
            if (idx < 0 || idx > n - 1) return;
            var mx = x0 + plotW - (n - 1 - idx) * slot - slot / 2;
            ctx.beginPath();                 // ▲ marker under the candle
            ctx.moveTo(mx, y0 + plotH - 2);
            ctx.lineTo(mx - 4, y0 + plotH + 4);
            ctx.lineTo(mx + 4, y0 + plotH + 4);
            ctx.closePath();
            ctx.fill();
        });

        // live last-price tag
        var last = candles[n - 1].c;
        var ly = py(last);
        ctx.fillStyle = '#53c6e0';
        ctx.fillRect(x0 + plotW, ly - 7, padR - 4, 14);
        ctx.fillStyle = '#04222b';
        ctx.font = 'bold 9px monospace';
        ctx.fillText('$' + Math.round(last).toLocaleString('en-US'),
                     x0 + plotW + 3, ly + 3);

        lastCandleKey = candles[n - 1].t;
    }

    /* ============================================================== ladder */

    function laneOf(win) {
        return String(win.asset || '?').toUpperCase() + '-' +
            String(win.timeframe || '?').toUpperCase();
    }

    function activeWindows(snap) {
        return ((snap && snap.windows) || []).filter(function (w) {
            var st = String(w.status || '').toUpperCase();
            return st === 'ACTIVE' || st === 'EXPIRING' || st === 'CREATED';
        });
    }

    function pickFocus(wins) {
        if (selectedWindow && wins.some(function (w) {
                return w.id === selectedWindow; })) return selectedWindow;
        // auto: soonest-expiring 5m, else soonest any
        var sorted = wins.slice().sort(function (a, b) {
            return (a.window_end || 0) - (b.window_end || 0);
        });
        var five = sorted.filter(function (w) { return w.timeframe === '5m'; });
        return (five[0] || sorted[0] || {}).id || null;
    }

    /** UP-token mid in cents from live books (fallback: gamma best bid/ask). */
    function upMid(win) {
        var b = Number(win.best_bid_cents), a = Number(win.best_ask_cents);
        if (isFinite(b) && isFinite(a) && b > 0 && a > 0) return (b + a) / 2;
        return null;
    }

    /**
     * Focus range: always include [40,60]; extend toward the mid by half a
     * ladder so off-range mids stay visible. Extreme mids (≥80¢ / ≤20¢)
     * anchor the window at the book edge so the traded side stays visible.
     */
    function focusRange(mid) {
        var lo = FOCUS_MIN, hi = FOCUS_MAX;
        if (mid !== null) {
            var m = Math.round(mid);
            if (m >= 80) { lo = 99 - LADDER_ROWS + 1; hi = 99; }
            else if (m <= 20) { lo = 1; hi = LADDER_ROWS; }
            else {
                var half = Math.floor(LADDER_ROWS / 2);
                var mlo = m - half, mhi = m + half;
                lo = Math.min(lo, Math.max(1, mlo));
                hi = Math.max(hi, Math.min(99, mhi));
                while (hi - lo < LADDER_ROWS - 1) {
                    if (lo > 1) lo--; else if (hi < 99) hi++; else break;
                }
                while (hi - lo > LADDER_ROWS - 1) {   // clamp width back
                    if (m - lo > hi - m) hi--; else lo++;
                }
            }
        }
        return { lo: lo, hi: hi };
    }

    function renderChips(snap, wins, focusId) {
        chipRow.innerHTML = '';
        if (!wins.length) {
            var note = document.createElement('span');
            note.className = 'empty-note';
            note.textContent = 'no active windows';
            chipRow.appendChild(note);
            return;
        }
        wins.forEach(function (w) {
            var chip = document.createElement('button');
            chip.type = 'button';
            chip.className = 'ladder-chip' + (w.id === focusId
                ? ' selected' : '');
            chip.dataset.wid = w.id;
            var dot = document.createElement('span');
            dot.className = 'chip-dot ' +
                (String(w.asset).toLowerCase() === 'btc' ? 'btc' : 'eth');
            chip.appendChild(dot);
            chip.appendChild(document.createTextNode(
                laneOf(w) + ' · ' + F.mmss(Math.max(0,
                    (w.window_end || 0) - Date.now() / 1000))));
            if (w.id === focusId) {
                var m = upMid(w);
                chip.title = 'focus ' + w.id +
                    (m !== null ? ' (mid ≈ ' + Math.round(m) + '¢)' : '');
            }
            chip.addEventListener('click', function () {
                selectedWindow = w.id;       // instant focus switch; no dead
                paintLadder(BUS.snapshot()); // clicks — repaint immediately
            });
            chipRow.appendChild(chip);
        });
    }

    /** One ladder row: price + market side + bot side at that cent. */
    function renderLadderRows(snap, win, focusId) {
        ladderBody.innerHTML = '';
        if (!win) {
            var note = document.createElement('div');
            note.className = 'empty-note';
            note.textContent = 'awaiting an active window…';
            ladderBody.appendChild(note);
            ladderNote.textContent = '—';
            return;
        }
        var mid = upMid(win);
        var rng = focusRange(mid);
        // bot resting quotes for this window (UP token), by price
        var botBid = {}, botAsk = {};
        ((snap && snap.open_orders) || []).forEach(function (o) {
            if (o.window_id !== win.id) return;
            var p = Math.round(Number(o.price_cents));
            if (!isFinite(p)) return;
            if (String(o.side).toUpperCase() === 'BUY') {
                botBid[p] = (botBid[p] || 0) + Number(o.size || 0);
            } else {
                botAsk[p] = (botAsk[p] || 0) + Number(o.size || 0);
            }
        });
        var mktBid = Number(win.best_bid_cents);
        var mktAsk = Number(win.best_ask_cents);
        var bidSize = Number(win.best_bid_size);
        var askSize = Number(win.best_ask_size);

        ladderNote.textContent = laneOf(win) +
            (mid !== null ? ' · mid ' + Math.round(mid) + '¢' : '') +
            ' · market ' + (isFinite(mktBid) ? mktBid + '/' : '—/') +
            (isFinite(mktAsk) ? mktAsk + '¢' : '—¢');

        // asks descend to the spread, then bids descend (book convention)
        var prices = [];
        for (var p = rng.hi; p >= rng.lo; p--) prices.push(p);
        prices.forEach(function (p) {
            var row = document.createElement('div');
            row.className = 'lad-row';
            var hasMktBid = p === mktBid, hasMktAsk = p === mktAsk;
            if (hasMktBid) row.classList.add('mkt-bid-row');
            if (hasMktAsk) row.classList.add('mkt-ask-row');

            var px = document.createElement('span');
            px.className = 'lad-px mono-num';
            px.textContent = p + '¢';
            if (mid !== null && p <= mid) px.classList.add('bid-side');

            var mkt = document.createElement('span');
            mkt.className = 'lad-mkt mono-num';
            if (hasMktBid) {
                mkt.innerHTML = '<b class="up">BID</b> ' +
                    (isFinite(bidSize) && bidSize > 0
                        ? F.compact(bidSize) : '');
                mkt.title = 'market best bid';
            } else if (hasMktAsk) {
                mkt.innerHTML = '<b class="down">ASK</b> ' +
                    (isFinite(askSize) && askSize > 0
                        ? F.compact(askSize) : '');
                mkt.title = 'market best ask';
            }

            var bot = document.createElement('span');
            bot.className = 'lad-bot mono-num';
            if (botBid[p]) {
                bot.innerHTML = '<span class="bot-tag">BOT B</span>' +
                    '<span class="bot-size">' + botBid[p] + '</span>';
                row.classList.add('bot-bid-row');
            } else if (botAsk[p]) {
                bot.innerHTML = '<span class="bot-tag">BOT A</span>' +
                    '<span class="bot-size">' + botAsk[p] + '</span>';
                row.classList.add('bot-ask-row');
            }
            row.title = win.id + ' @ ' + p + '¢';
            row.appendChild(px);
            row.appendChild(bot);
            row.appendChild(mkt);
            ladderBody.appendChild(row);
        });
    }

    function paintLadder(snap) {
        if (!ladderBody) return;
        var wins = activeWindows(snap);
        var focusId = pickFocus(wins);
        renderChips(snap, wins, focusId);
        var focusWin = wins.filter(function (w) {
            return w.id === focusId; })[0] || null;
        renderLadderRows(snap, focusWin, focusId);
    }

    /* --------------------------------------------------------------- boot */

    document.addEventListener('DOMContentLoaded', function () {
        chartCanvas = document.getElementById('spot-chart');
        if (chartCanvas) chartCtx = chartCanvas.getContext('2d');
        chipRow = document.getElementById('ladder-chips');
        ladderBody = document.getElementById('ladder-body');
        ladderNote = document.getElementById('ladder-note');

        BUS.on('state', function (snap) {
            if (chartCtx) {
                // repaint only when the newest bucket or payload changed —
                // avoids pointless canvas churn between 1 Hz ticks while
                // still proving growth across observation pairs.
                var candles = (((snap || {}).spots || {}).BTC || {}).chart;
                var sig = candles && candles.length
                    ? (candles[candles.length - 1].t + ':' +
                       candles.length + ':' + candles[candles.length - 1].c)
                    : '';
                var fillsSig = ((snap.recent_fills || []).length);
                var full = sig + '|' + fillsSig;
                if (full !== lastPaintSig) {
                    lastPaintSig = full;
                    drawChart(snap);
                }
            }
            paintLadder(snap);
        });
    });

    // test hook: force a repaint (used by manual verification)
    window.TermChart = { redraw: function (snap) {
        drawChart(snap || BUS.snapshot());
        paintLadder(snap || BUS.snapshot());
    } };
}());
