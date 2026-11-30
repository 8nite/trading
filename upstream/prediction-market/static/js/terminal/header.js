/**
 * header.js — Terminal V4.2 header strip (architecture §2.6).
 *
 * Owns: latency chip (engine ingest→decision median ms), BTC/ETH ticker
 * cards (spot price, short-window probability multiplier, edge target) and
 * the scrolling execution tape (newest-first, DOM capped ~200 rows).
 *
 * Every number comes from the streamed engine state — the banner text is the
 * only fixed copy (it is the strategy identifier itself).
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var TAPE_DOM_CAP = 200;          // oldest rows trimmed beyond this
    var lastSpot = {};               // asset → last rendered price (flash dir)
    var tapeStrip = null;
    // Tape ids currently rendered (VAL-CROSS-102 dedupe): a Set lookup
    // replaces the former linear scan of up to TAPE_DOM_CAP DOM rows per
    // FILL/MINT_SET delivery. Kept in lockstep with the strip: every insert
    // adds its id, every trim removes the evicted row's id.
    var seenTapeIds = new Set();

    /* ------------------------------------------------------------ tickers */

    function shortWindowFor(asset, snap) {
        // newest ACTIVE/EXPIRING 5m window for this asset from the snapshot
        var wins = (snap && snap.windows) || [];
        var best = null;
        for (var i = 0; i < wins.length; i++) {
            var w = wins[i];
            if (!w || w.asset !== asset || w.timeframe !== '5m') continue;
            if (w.status !== 'ACTIVE' && w.status !== 'EXPIRING' &&
                w.status !== 'CREATED') continue;
            if (!best || (w.window_start || 0) > (best.window_start || 0)) {
                best = w;
            }
        }
        return best;
    }

    function fairForWindow(snap, win) {
        if (!win) return null;
        var fv = (snap && snap.fair_values) || {};
        return fv[win.id] || null;
    }

    /** Market mid for the UP token in cents (best bid/ask when present). */
    function upMidCents(snap, win) {
        if (!win) return null;
        var bid = Number(win.best_bid_cents), ask = Number(win.best_ask_cents);
        if (isFinite(bid) && isFinite(ask) && bid > 0 && ask > 0) {
            return (bid + ask) / 2;
        }
        return null;
    }

    /**
     * Short-window probability multiplier: model fair P(Up) ÷ market mid for
     * the active 5m window (×1.00 when aligned). Falls back to fair alone.
     */
    function multLabel(snap, asset) {
        var win = shortWindowFor(asset, snap);
        var fair = fairForWindow(snap, win);
        if (!fair || !isFinite(Number(fair.p_up))) return '5m mult —';
        var p = Number(fair.p_up);                 // probability in (0,1)
        var mid = upMidCents(snap, win);           // cents
        if (mid && mid > 0) {
            var m = p * 100 / mid;
            return '5m ×' + m.toFixed(2) + ' (' + Math.round(p * 100) + '¢/' +
                Math.round(mid) + '¢)';
        }
        return '5m P(Up) ' + Math.round(p * 100) + '%';
    }

    /**
     * Edge target line: the engine's configured directional edge threshold in
     * cents plus the cheapest complete-set cost currently visible for this
     * asset's windows (Σ best asks of Up+Down, when books are attached).
     */
    function edgeLabel(snap, asset) {
        var threshold = (snap && snap.config &&
                         snap.config.ENGINE_EDGE_THRESHOLD_CENTS);
        var thr = isFinite(Number(threshold)) ? Number(threshold) : null;

        var wins = (snap && snap.windows) || [];
        var setCost = null;
        for (var i = 0; i < wins.length; i++) {
            var w = wins[i];
            if (!w || w.asset !== asset) continue;
            var b = Number(w.best_bid_cents), a = Number(w.best_ask_cents);
            // book fields describe the UP token; a complete set costs
            // ask_up + (100 − bid_up) at worst — approximate set cost from
            // the same quote when only one token's book is attached.
            if (a > 0 && b > 0) {
                var cost = a + (100 - b);
                if (setCost === null || cost < setCost) setCost = cost;
            }
        }
        var left = (thr === null ? '—' : Math.round(thr));
        var right = (setCost === null ? '—' : Math.round(setCost));
        return 'edge target ' + left + '¢ · set ' + right + '¢';
    }

    function renderTicker(asset, snap) {
        var card = document.getElementById('ticker-' + asset);
        if (!card) return;
        var spots = (snap && snap.spots) || {};
        var entry = spots[asset] || {};
        var spotEl = card.querySelector('[data-field="spot"]');
        var price = Number(entry.price);
        if (isFinite(price) && price > 0) {
            spotEl.textContent = F.spot(price);
            var prev = lastSpot[asset];
            if (prev !== undefined && price !== prev) {
                spotEl.classList.remove('flash-up', 'flash-down');
                void spotEl.offsetWidth;               // restart animation
                spotEl.classList.add(price > prev ? 'flash-up' : 'flash-down');
            }
            lastSpot[asset] = price;
            var stale = entry.stale === true ||
                (entry.ts && (Date.now() / 1000 - entry.ts) > 20);
            spotEl.classList.toggle('dim', !!stale);
            spotEl.title = stale ? 'spot feed stale' :
                (entry.source ? 'source: ' + entry.source : '');
        }
        card.querySelector('[data-field="mult"]').textContent = multLabel(snap, asset);
        card.querySelector('[data-field="edge"]').textContent = edgeLabel(snap, asset);
    }

    /* ------------------------------------------------------------- latency */

    function renderLatency(snap) {
        var el = document.getElementById('latency-ms');
        if (!el) return;
        var lat = (snap && snap.latency) || {};
        var v = Number(lat.median_ms);
        el.textContent = isFinite(v) ? v.toFixed(v < 10 ? 2 : 0) : '—';
        el.classList.toggle('down', v > 1000);
        var chip = document.getElementById('latency-chip');
        if (chip) chip.title = 'ingest→decision median ms (p95 ' +
            (isFinite(Number(lat.p95_ms)) ? Number(lat.p95_ms).toFixed(0) : '—') + ')';
    }

    /* ---------------------------------------------------------------- tape */

    function ensureTapeDom() {
        if (tapeStrip) return tapeStrip;
        tapeStrip = document.getElementById('tape-strip');
        return tapeStrip;
    }

    function tapeRow(ev) {
        var row = document.createElement('div');
        row.className = 'tape-row';

        var ts = document.createElement('span');
        ts.className = 't-ts mono-num';
        ts.textContent = F.clock(ev.ts);

        var kind = document.createElement('span');
        kind.className = 't-kind kind-' + String(ev.kind || 'INFO');
        kind.textContent = humanKind(ev.kind);

        var sym = document.createElement('span');
        sym.className = 't-sym';
        sym.textContent = ev.symbol || ev.window_id || '';

        var text = document.createElement('span');
        text.className = 't-text';
        text.textContent = ev.text || '';
        row.title = (ev.text || '') +
            (ev.window_id ? ' [' + ev.window_id + ']' : '');

        row.appendChild(ts);
        row.appendChild(kind);
        row.appendChild(sym);
        row.appendChild(text);
        return row;
    }

    function humanKind(kind) {
        switch (kind) {
            case 'FILL': return 'FILL';
            case 'MINT_SET': return 'MINT SET';
            case 'CUT_UP_RISK': return 'CUT UP RISK';
            case 'CUT_DOWN_RISK': return 'CUT DOWN RISK';
            case 'HEDGE_ADD': return 'HEDGE ADD';
            default: return String(kind || 'INFO');
        }
    }

    function appendTapeEvent(ev) {
        var strip = ensureTapeDom();
        if (!strip || !ev) return;
        // newest-first: insert at top; drop the placeholder once real data flows
        var ph = strip.querySelector('.empty-note');
        if (ph) ph.remove();
        // Dedupe by tape id (VAL-CROSS-102): the stream delivers FILL /
        // MINT_SET rows twice by design — once as `tape_event`, once as
        // `fill_event` (bus forwards both to 'tape'). Render each tape
        // entry exactly once.
        if (ev.id !== undefined && ev.id !== null) {
            if (seenTapeIds.has(String(ev.id))) return;
            seenTapeIds.add(String(ev.id));
        }
        var row = tapeRow(ev);
        if (ev.id !== undefined && ev.id !== null) {
            row.dataset.id = String(ev.id);
        }
        strip.insertBefore(row, strip.firstChild);
        while (strip.childElementCount > TAPE_DOM_CAP) {
            var dropped = strip.removeChild(strip.lastElementChild);
            if (dropped.dataset && dropped.dataset.id) {
                seenTapeIds.delete(dropped.dataset.id);   // stay in lockstep
            }
        }
    }

    function backfillTape() {
        var strip = ensureTapeDom();
        if (!strip) return;
        fetch('/api/engine/tape?limit=40', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : []; })
            .then(function (events) {
                if (!events.length) {
                    if (!strip.childElementCount) showBootPlaceholder();
                    return;
                }
                // wire order is newest-first already → append in place,
                // skipping ids we may have already seen live.
                for (var i = 0; i < events.length; i++) {
                    var ev = events[i];
                    if (seenTapeIds.has(String(ev.id))) continue;
                    var row = tapeRow(ev);
                    row.dataset.id = String(ev.id);
                    seenTapeIds.add(String(ev.id));
                    strip.insertBefore(row, strip.firstChild);
                }
                trimTape(strip);
            })
            .catch(function () { /* degraded; live events still flow */ });
    }

    function trimTape(strip) {
        while (strip.childElementCount > TAPE_DOM_CAP) {
            var dropped = strip.removeChild(strip.lastElementChild);
            if (dropped.dataset && dropped.dataset.id) {
                seenTapeIds.delete(dropped.dataset.id);   // stay in lockstep
            }
        }
    }

    function showBootPlaceholder() {
        var strip = ensureTapeStrip();
        if (!strip) return;
        strip.innerHTML = '';
        seenTapeIds.clear();                 // no rows rendered ⇒ none seen
        var note = document.createElement('div');
        note.className = 'empty-note';
        note.textContent = 'waiting for engine boot events…';
        strip.appendChild(note);
    }

    function ensureTapeStrip() {
        return tapeStrip || ensureTapeDom();
    }

    /* --------------------------------------------------------------- boot */

    document.addEventListener('DOMContentLoaded', function () {
        BUS.on('state', function (snap) {
            renderTicker('BTC', snap);
            renderTicker('ETH', snap);
            renderLatency(snap);
        });
        BUS.on('tape', appendTapeEvent);
        backfillTape();                       // prior-session context on load
    });
}());
