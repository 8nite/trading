/**
 * edge.js — Terminal V4.2 bottom-left: edge matrix scatter (§2.6).
 *
 * One point per active token: model fair probability (x) vs market mid
 * price (y), both in [0,1]. A drawn diagonal parity line marks fair ==
 * market; points off the line carry edge (the panel's reason to exist).
 * Tokens whose book is missing/stale render as highlighted hollow points.
 * An average-edge label in cents recomputes from live data every tick
 * (VAL-UI-017). Axes + diagonal render even with zero points so the empty
 * state stays coherent (VAL-CROSS-115).
 */
(function () {
    'use strict';

    var BUS = window.TermBus;

    var canvas = null, ctx = null;
    var lastSig = '';

    function tokenPoints(snap) {
        var out = [];
        var fv = (snap && snap.fair_values) || {};
        var wins = ((snap && snap.windows) || []).filter(function (w) {
            var st = String(w.status || '').toUpperCase();
            return st === 'ACTIVE' || st === 'EXPIRING' || st === 'CREATED';
        });
        wins.forEach(function (w) {
            var blk = fv[w.id];
            var p = blk ? Number(blk.p_up) : NaN;
            if (!isFinite(p)) return;                 // no model output yet
            var ub = Number(w.best_bid_cents), ua = Number(w.best_ask_cents);
            var upMid = (isFinite(ub) && isFinite(ua) && ub > 0 && ua > 0)
                ? (ub + ua) / 2 : null;
            var db = Number(w.down_best_bid_cents);
            var da = Number(w.down_best_ask_cents);
            var dnMid = (isFinite(db) && isFinite(da) && db > 0 && da > 0)
                ? (db + da) / 2 : null;
            if (upMid !== null) {
                out.push({ label: w.asset + '·' +
                    String(w.timeframe).toUpperCase() + ' U',
                           x: p, y: upMid / 100,
                           offline: !w.best_bid_size });
            }
            // DOWN fair = 1 − P(Up) on the same binary contract
            if (dnMid !== null) {
                out.push({ label: w.asset + '·' +
                    String(w.timeframe).toUpperCase() + ' D',
                           x: 1 - p, y: dnMid / 100,
                           offline: true });          // sizes not polled for DN
            }
        });
        return out;
    }

    function draw(snap) {
        if (!ctx) return;
        var w = canvas.clientWidth || canvas.width;
        var h = canvas.clientHeight || canvas.height;
        if (canvas.width !== w || canvas.height !== h) {
            canvas.width = w; canvas.height = h;
        }
        ctx.clearRect(0, 0, w, h);
        ctx.fillStyle = '#07090c';
        ctx.fillRect(0, 0, w, h);

        var mL = 30, mR = 8, mT = 10, mB = 18;       // margins for axes
        var pw = w - mL - mR, ph = h - mT - mB;

        function px(x) { return mL + x * pw; }
        function py(y) { return mT + (1 - y) * ph; }

        // frame
        ctx.strokeStyle = '#1d2633';
        ctx.lineWidth = 1;
        ctx.strokeRect(mL - 0.5, mT - 0.5, pw + 1, ph + 1);

        // gridlines at .25/.50/.75
        ctx.strokeStyle = '#131a24';
        ctx.fillStyle = '#45536a';
        ctx.font = '9px monospace';
        [0.25, 0.5, 0.75].forEach(function (g) {
            ctx.beginPath();
            ctx.moveTo(px(g) + 0.5, mT);
            ctx.lineTo(px(g) + 0.5, mT + ph);
            ctx.stroke();
            ctx.fillText(Math.round(g * 100) + '', px(g) - 6, h - 6);
            ctx.beginPath();
            ctx.moveTo(mL, py(g) + 0.5);
            ctx.lineTo(mL + pw, py(g) + 0.5);
            ctx.stroke();
            ctx.fillText(Math.round(g * 100) + '', 8, py(g) + 3);
        });
        // axis captions
        ctx.fillText('fair%', mL + pw / 2 - 12, h - 6);
        ctx.save();
        ctx.translate(8, mT + ph / 2 + 14);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText('mkt¢', 0, 0);
        ctx.restore();

        // parity diagonal (fair == market): drawn even with zero points
        ctx.strokeStyle = '#3a4b61';
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.moveTo(px(0), py(0));
        ctx.lineTo(px(1), py(1));
        ctx.stroke();
        ctx.setLineDash([]);

        var pts = tokenPoints(snap);
        var edges = [];
        pts.forEach(function (p) {
            edges.push((p.x - p.y) * 100);           // cents of edge
            var cx = px(p.x), cy = py(p.y);
            var dist = Math.abs(p.x - p.y);
            if (p.offline) {
                // offline/dead-book tokens: highlighted amber hollow ring
                ctx.strokeStyle = '#ffb347';
                ctx.lineWidth = 1.4;
                ctx.beginPath();
                ctx.arc(cx, cy, 4, 0, Math.PI * 2);
                ctx.stroke();
            } else {
                ctx.fillStyle = p.x > p.y ? '#35d07f' : '#ff5c5c';
                ctx.beginPath();
                ctx.arc(cx, cy, 3 + Math.min(3, dist * 40), 0, Math.PI * 2);
                ctx.fill();
            }
            ctx.fillStyle = '#66788f';
            ctx.font = '8px monospace';
            ctx.fillText(p.label, cx + 6, cy + 3);
        });

        var avgEl = document.getElementById('edge-avg');
        var nEl = document.getElementById('edge-count');
        if (avgEl) {
            avgEl.textContent = pts.length
                ? ((edges.reduce(function (a, b) { return a + b; }, 0)
                    / edges.length >= 0 ? '+' : '') +
                   (edges.reduce(function (a, b) { return a + b; }, 0)
                       / edges.length).toFixed(2) + '¢/share')
                : '—';
        }
        if (nEl) nEl.textContent = String(pts.length);

        if (!pts.length) {
            ctx.fillStyle = '#45536a';
            ctx.font = '9px monospace';
            ctx.fillText('no active tokens — parity line armed', mL + 10,
                         mT + 16);
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        canvas = document.getElementById('edge-canvas');
        if (canvas) ctx = canvas.getContext('2d');

        BUS.on('state', function (snap) {
            // repaint only when a coordinate could have moved (cheap sig):
            // p_up values, book quotes or the window set changed.
            var sigParts = (((snap || {}).windows) || []).map(function (w) {
                return w.id + ':' + w.best_bid_cents + ':' +
                    w.best_ask_cents + ':' + w.down_best_bid_cents + ':' +
                    w.down_best_ask_cents + ':' + w.status;
            }).join('|');
            Object.keys(((snap || {}).fair_values) || {}).forEach(
                function (k) {
                    sigParts += '|' + k + ':' +
                        (snap.fair_values[k].p_up || 0).toFixed(4);
                });
            if (sigParts !== lastSig) {
                lastSig = sigParts;
                draw(snap);
            }
        });
    });

    window.TermEdge = { redraw: function (snap) {
        draw(snap || BUS.snapshot());
    } };
}());
