/**
 * lifecycle.js — Terminal V4.2 contract lifecycle panel (architecture §2.6,
 * right column).
 *
 * Top: one row per live window (BTC/ETH × 5m/15m) with a countdown bar that
 * decreases every tick and a status chip CREATED→ACTIVE→EXPIRING→SETTLED.
 * Bottom: resolution matrix of recent settlements — green (won), red
 * (expired worthless), gray (pending) — including prior-session settled rows
 * pulled from /api/engine/windows (which merges the persisted engine_windows
 * table).
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var MATRIX_ROWS = 24;          // recent settlements shown
    var grid, matrix, note;
    var rowEls = {};               // window_id → {root, countdown, fill, status}
    var pendingIds = [];           // ids currently rendered as PENDING
    var tickClock;                 // last snapshot wall-clock (epoch seconds)

    /* ------------------------------------------------------------ windows */

    function statusOf(w, nowS) {
        // Server status wins; EXPIRING is also derivable near the boundary.
        var st = String(w.status || 'CREATED').toUpperCase();
        return st;
    }

    function renderWindowRow(w, nowS) {
        var st = statusOf(w, nowS);
        var start = Number(w.window_start || 0);
        var end = Number(w.window_end || 0);
        var dur = (end > start) ? (end - start) : 0;
        var rec = rowEls[w.id];
        if (!rec) {
            var root = document.createElement('div');
            root.className = 'win-row';
            root.innerHTML =
                '<div class="win-head">' +
                '  <span class="win-name"></span>' +
                '  <span class="status-chip mono-num"></span>' +
                '</div>' +
                '<span class="win-countdown mono-num up"></span>' +
                '<div class="countdown-track"><div class="countdown-fill"></div></div>';
            grid.appendChild(root);
            rec = rowEls[w.id] = {
                root: root,
                name: root.querySelector('.win-name'),
                chip: root.querySelector('.status-chip'),
                countdown: root.querySelector('.win-countdown'),
                fill: root.querySelector('.countdown-fill'),
                // cache bounds atomically with creation so tickLocal never
                // sees a row whose end/duration are unset (NaN guard).
                end: end,
                dur: Math.max(1, dur)
            };
        } else {
            rec.end = end;
            if (dur > 0) rec.dur = dur;
        }
        // keep the local-ticker clock fresh even when this row's snapshot
        // fields are absent
        tickClock = nowS;

        rec.name.textContent = w.asset + ' · ' + w.timeframe.toUpperCase();
        var settledTag = w.settled_outcome ? ' (' + String(w.settled_outcome) + ')' : '';
        rec.chip.textContent = st + settledTag;
        rec.chip.className = 'status-chip mono-num st-' + st;

        if (st === 'SETTLED') {
            rec.countdown.textContent = F.mmss(0);
            rec.fill.style.width = '0%';
            rec.root.classList.add('settled');
            rec.root.classList.remove('expiring');
            rec.countdown.classList.remove('up');
            rec.countdown.classList.add('dim');
        } else {
            var remaining = dur > 0 ? Math.max(0, end - nowS) : 0;
            var frac = dur > 0 ? remaining / dur : 1;
            rec.root.classList.remove('settled');
            rec.root.classList.toggle('expiring', st === 'EXPIRING');
            rec.countdown.classList.add('up');
            rec.countdown.classList.remove('dim');
            rec.countdown.textContent = F.mmss(remaining) +
                (st === 'EXPIRING' ? ' ⚠' : '');
            rec.fill.style.width =
                (Math.min(1, Math.max(0, frac)) * 100).toFixed(2) + '%';
        }
    }

    function renderWindows(snap) {
        if (!grid) return;
        var nowS = Date.now() / 1000;
        var wins = (snap && snap.windows) || [];
        var live = wins.filter(function (w) {
            return w && String(w.status || '').toUpperCase() !== 'SETTLED';
        });
        // newest-start first so the freshest window leads
        live.sort(function (a, b) { return (b.window_start || 0) - (a.window_start || 0); });
        for (var i = 0; i < live.length; i++) renderWindowRow(live[i], nowS);

        // coherent empty state: show placeholder only when nothing is live
        var emptyEl = grid.querySelector('.empty-note');
        if (emptyEl) emptyEl.style.display = live.length ? 'none' : '';

        // prune rows for ids no longer present at all (should be rare)
        var ids = {};
        for (i = 0; i < live.length; i++) ids[live[i].id] = true;
        Object.keys(rowEls).forEach(function (id) {
            if (!ids[id]) { rowEls[id].root.remove(); delete rowEls[id]; }
        });

        note.textContent = live.length ? (live.length + ' active') : 'no active windows';
        grid.classList.toggle('empty', !live.length);

        renderMatrix(snap, wins, nowS);
    }

    /** Local-tick countdown smoothing between snapshots (bar keeps moving).
     *  Computes its own clock: setInterval supplies no args, so a parameter
     *  would arrive undefined and poison every arithmetic op with NaN. */
    function tickLocal() {
        var nowS = tickClock || (Date.now() / 1000);
        Object.keys(rowEls).forEach(function (id) {
            var rec = rowEls[id];
            if (!rec.end) return;
            var remaining = Math.max(0, rec.end - nowS);
            var dur = rec.dur || 1;
            if (!rec.root.classList.contains('settled')) {
                rec.countdown.textContent = F.mmss(remaining) +
                    (rec.root.classList.contains('expiring') ? ' ⚠' : '');
                rec.fill.style.width =
                    (Math.min(1, remaining / dur) * 100).toFixed(2) + '%';
            }
        });
    }

    /* ---------------------------------------------------- resolution matrix */

    /**
     * Color contract (VAL-UI-015):
     *   green → SETTLED where our held side WON (or outcome UP/DOWN with no
     *           position ⇒ treat "won" as informational win color only when
     *           we profited; without position data the cell shows the outcome
     *           in neutral-green as the resolved winner direction),
     *   red   → SETTLED where the window expired worthless for us,
     *   gray  → ACTIVE/EXPIRING/CREATED (pending).
     * Position-awareness comes from /api/engine/positions; sessions without
     * positions fall back to outcome-direction coloring (UP=green winner).
     */
    var positionsByWindow = {};

    function loadPositions() {
        fetch('/api/engine/positions', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : []; })
            .then(function (rows) {
                positionsByWindow = {};
                (rows || []).forEach(function (p) {
                    if (!p || !p.window_id) return;
                    positionsByWindow[p.window_id] = positionsByWindow[p.window_id] || {};
                    positionsByWindow[p.window_id][p.side] = Number(p.shares || 0);
                });
                // re-render the matrix with fresh verdicts: a window that
                // settled while held flips gray → green/red immediately.
                if (matrix && pendingIds.length) {
                    var snap = BUS.snapshot();
                    if (snap) renderMatrix(snap, snap.windows || [], Date.now() / 1000);
                }
            })
            .catch(function () { });
    }

    function matrixCell(w) {
        var st = String(w.status || '').toUpperCase();
        var cell = document.createElement('div');
        cell.className = 'res-cell';
        cell.dataset.wid = w.id;
        var outcome = w.settled_outcome ? String(w.settled_outcome).toUpperCase() : null;

        var cls, tag;
        if (st === 'SETTLED' && outcome) {
            // Position-aware verdict when we held shares on the window:
            // green = our heavy side matched the resolution, red = it expired
            // worthless. Without a position the cell shows the resolved
            // direction in neutral winner-green (informational).
            var pos = positionsByWindow[w.id] || {};
            var upShares = pos.UP || 0, downShares = pos.DOWN || 0;
            if (upShares || downShares) {
                var wonUp = outcome === 'UP' && upShares > downShares;
                var wonDown = outcome === 'DOWN' && downShares > upShares;
                cls = (wonUp || wonDown) ? 'res-won' : 'res-lost';
                tag = (wonUp || wonDown) ? 'WON ' + F.compact(Math.max(upShares, downShares)) :
                    'LOST ' + F.compact(Math.max(upShares, downShares));
            } else {
                cls = 'res-won';
                tag = outcome;
            }
            cell.title = w.id + ' settled ' + outcome +
                ((upShares || downShares) ?
                    ' (held UP×' + upShares + ' DOWN×' + downShares + ')' : '');
        } else {
            cls = '';
            tag = 'PENDING';
            cell.title = w.id + ' pending (' + st + ')';
        }
        if (cls) cell.classList.add(cls);

        var label = w.asset + '·' + w.timeframe.toUpperCase();
        cell.innerHTML = label +
            ' <span class="mono-num" style="opacity:.6">…' +
            String(w.id).slice(-4) + '</span>' +
            '<span class="res-outcome">' + tag + '</span>';
        return cell;
    }

    function renderMatrix(snap, wins, nowS) {
        if (!matrix) return;
        var settled = wins.filter(function (w) {
            return String(w.status || '').toUpperCase() === 'SETTLED' &&
                w.settled_outcome;
        });
        // most recent settlements first (by window end), then pending cells
        settled.sort(function (a, b) { return (b.window_end || 0) - (a.window_end || 0); });

        var pending = wins.filter(function (w) {
            var st = String(w.status || '').toUpperCase();
            return st !== 'SETTLED';
        }).sort(function (a, b) { return (b.window_end || 0) - (a.window_end || 0); });

        var cells = [];
        pendingIds = [];
        var i;
        for (i = 0; i < settled.length && cells.length < MATRIX_ROWS; i++) {
            cells.push(matrixCell(settled[i]));
        }
        for (i = 0; i < pending.length && cells.length < MATRIX_ROWS; i++) {
            if (!cells.some(function (c) { return c.dataset.wid === pending[i].id; })) {
                cells.push(matrixCell(pending[i]));
                pendingIds.push(pending[i].id);
            }
        }
        matrix.innerHTML = '';
        if (!cells.length) {
            var noteEl = document.createElement('div');
            noteEl.className = 'empty-note';
            noteEl.textContent = 'no settlements yet — pending gray until resolved';
            matrix.appendChild(noteEl);
        } else {
            cells.forEach(function (c) { matrix.appendChild(c); });
        }
    }

    /* --------------------------------------------------------------- boot */

    document.addEventListener('DOMContentLoaded', function () {
        grid = document.getElementById('window-grid');
        matrix = document.getElementById('resolution-matrix');
        note = document.getElementById('lc-note');

        // Coherent empty state for stretches with zero live windows
        // (engine settles everything before the next discovery).
        var emptyEl = document.createElement('div');
        emptyEl.className = 'empty-note';
        emptyEl.textContent = 'awaiting next window…';
        grid.appendChild(emptyEl);

        BUS.on('state', function (snap) {
            var wins = (snap && snap.windows) || [];
            // Cache bounds BEFORE painting so a freshly created row already
            // carries end/duration when the local ticker fires.
            wins.forEach(function (w) {
                if (!w || !w.id) return;
                var end = Number(w.window_end || 0);
                var start = Number(w.window_start || 0);
                if (!rowEls[w.id]) return;
                rowEls[w.id].end = end;
                if (end > start) rowEls[w.id].dur = Math.max(1, end - start);
            });
            renderWindows(snap);
        });
        BUS.on('lifecycle_event', function (ev) {
            if (!ev || ev.to !== 'SETTLED') return;
            loadPositions();          // refresh verdicts on settlement events
        });
        setInterval(tickLocal, 500);          // countdown advances between ticks
        loadPositions();
        setInterval(loadPositions, 15000);    // keep win/loss coloring current
    });
}());
