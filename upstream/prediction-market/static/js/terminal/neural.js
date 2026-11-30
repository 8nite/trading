/**
 * neural.js — Terminal V4.2 "Neural Shell" (architecture §2.6, center).
 *
 * Three zones fed by the streamed engine snapshot:
 *   · ingest layer   — the 7 named feature vectors per focused window with
 *                      live finite values that change between ticks
 *                      (VAL-UI-022);
 *   · activation     — canvas particle cluster whose intensity maps to the
 *                      features' normalized magnitudes; the frame animates
 *                      and the image changes across observation pairs
 *                      (VAL-UI-023);
 *   · output + lanes — Fair P(Up)% output node (updating) and the four
 *                      execution ribbons BTC-5M / ETH-5M / BTC-15M /
 *                      ETH-15M whose IN FLIGHT counts equal the number of
 *                      OPEN orders in that lane (VAL-CROSS-113).
 */
(function () {
    'use strict';

    var BUS = window.TermBus;

    var FEATURES = [
        ['tick_velocity',        'TICK VELOCITY',        'v'],
        ['contract_set_windows', 'CONTRACT SET WINDOWS', 'w'],
        ['book_depth_imbalance', 'BOOK DEPTH IMBALANCE', 'b'],
        ['tape_flow',            'TAPE FLOW',            't'],
        ['volatility_short',     'VOLATILITY SHORT',     'σ'],
        ['spot_distance',        'SPOT DISTANCE',        'd'],
        ['inventory_imbalance',  'INVENTORY IMBALANCE',  'i']
    ];

    var LANES = ['BTC-5M', 'ETH-5M', 'BTC-15M', 'ETH-15M'];

    var actCanvas = null, actCtx = null;
    var featBody = null, pUpEl = null, confEl = null, laneEls = {}, noteEl;
    var particles = [];
    var magnitudes = [0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1];
    var lastValues = {};          // feature → last rendered text (change tally)
    var lastP = null;

    /* ------------------------------------------------------------ helpers */

    function activeWindows(snap) {
        return ((snap && snap.windows) || []).filter(function (w) {
            var st = String(w.status || '').toUpperCase();
            return st === 'ACTIVE' || st === 'EXPIRING' || st === 'CREATED';
        });
    }

    function pickWindow(wins) {
        var sorted = wins.slice().sort(function (a, b) {
            return (a.window_end || 0) - (b.window_end || 0);
        });
        var five = sorted.filter(function (w) { return w.timeframe === '5m'; });
        return five[0] || sorted[0] || null;
    }

    /** Normalize one feature value into [0,1] for display intensity. */
    function magnitudeOf(name, v) {
        if (v === null || !isFinite(Number(v))) return 0.08;
        var n = Number(v);
        switch (name) {
            case 'book_depth_imbalance':
            case 'inventory_imbalance':
                return Math.min(1, Math.abs(n));       // already [-1,1]
            case 'contract_set_windows':
                var rem = v && Number(v.remaining_s);
                if (isFinite(rem)) {
                    return Math.max(0.08, Math.min(1, rem / 300));
                }
                return 0.5;                    // census-only composite
            case 'tick_velocity':                      // $/min, ±tens
                return Math.min(1, Math.abs(n) / 40);
            case 'volatility_short':                   // log-ret σ ~ 1e-4
                return Math.max(0.08, Math.min(1, n / 0.002));
            case 'tape_flow':                          // churn proxy ±~100
                return Math.min(1, Math.abs(n) / 60);
            case 'spot_distance':                      // fraction of spot
                return Math.min(1, Math.abs(n) / 0.01);
            default:
                return Math.max(0.08, Math.min(1, Math.abs(n)));
        }
    }

    /* -------------------------------------------------------- ingest layer */

    function fmtValue(name, v) {
        if (name === 'contribution') {
            var c = Number(v);
            return isFinite(c) ? (c >= 0 ? '+' : '') + c.toFixed(3) : '—';
        }
        if (v === null || v === undefined) {
            // strike-null degradation: spot_distance may be legitimately
            // absent (engine logs an INFO/WARN tape event for it)
            return name === 'spot_distance' ? 'n/a' : '—';
        }
        if (name === 'contract_set_windows') {
            // composite object: {remaining_s, concurrent_total, ...}
            if (typeof v === 'object' && v !== null) {
                var rem = Number(v.remaining_s);
                var conc = Math.round(Number(v.concurrent_total || 0));
                if (isFinite(rem)) {
                    return Math.round(rem) + 's · ' + conc + 'w';
                }
                return conc + 'w active';
            }
            return '—';
        }
        if (!isFinite(Number(v))) return '—';
        var n = Number(v);
        if (Math.abs(n) >= 1000) return n.toFixed(0);
        if (Math.abs(n) >= 10) return n.toFixed(1);
        return n.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
    }

    function renderFeatures(vec) {
        var changed = 0;
        FEATURES.forEach(function (pair, idx) {
            var name = pair[0], label = pair[1];
            var raw = vec ? (vec[name] !== undefined ? vec[name] : null)
                          : null;
            var txt = fmtValue(name, raw);
            if (lastValues[name] !== undefined &&
                lastValues[name] !== txt) changed++;
            lastValues[name] = txt;
            var row = featBody.children[idx];
            row.querySelector('.nf-val').textContent = txt;
            // magnitude: prefer the model's own contribution when the raw
            // value is absent (e.g. strike-null spot_distance — the
            // documented §6 degradation; the contribution still moves).
            var contrib = vec && vec.__contribs
                ? Number(vec.__contribs[name]) : NaN;
            if (!isFinite(Number(raw)) && isFinite(contrib) &&
                Math.abs(contrib) > 1e-9) {
                txt = fmtValue('contribution', contrib);
                row.querySelector('.nf-val').textContent =
                    txt + ' (contrib)';
                if (lastValues['__c' + name] !== undefined &&
                    lastValues['__c' + name] !== txt) changed++;
                lastValues['__c' + name] = txt;
            }
            var mag = magnitudeOf(name, isFinite(Number(raw))
                ? raw : (isFinite(contrib) ? contrib : null));
            magnitudes[idx] = mag;
            row.style.setProperty('--mag', mag.toFixed(3));
            row.title = label + ' = ' + txt;
        });
        return changed;
    }

    /* -------------------------------------------------- activation cluster */

    function initParticles() {
        particles = [];
        for (var i = 0; i < 42; i++) {
            particles.push({
                x: Math.random(), y: Math.random(),
                vx: (Math.random() - 0.5) * 0.004,
                vy: (Math.random() - 0.5) * 0.004,
                r: 1.2 + Math.random() * 2.2,
                f: Math.floor(Math.random() * 7)   // bound feature index
            });
        }
    }

    function drawActivation(tsMs) {
        if (!actCtx) return;
        var w = actCanvas.clientWidth || actCanvas.width;
        var h = actCanvas.clientHeight || actCanvas.height;
        if (actCanvas.width !== w || actCanvas.height !== h) {
            actCanvas.width = w; actCanvas.height = h;
        }
        var ctx = actCtx;
        ctx.clearRect(0, 0, w, h);

        var cx = w / 2, cy = h / 2, R = Math.min(w, h) / 2 - 6;
        // halo rings
        ctx.strokeStyle = '#131a24';
        [1, 0.72, 0.45].forEach(function (k) {
            ctx.beginPath();
            ctx.arc(cx, cy, R * k, 0, Math.PI * 2);
            ctx.stroke();
        });
        // spokes toward the 7 ingest rows (left edge feed points)
        ctx.strokeStyle = '#10161f';
        for (var s = 0; s < 7; s++) {
            var ang = -Math.PI / 2 + s * (Math.PI * 2 / 7);
            ctx.beginPath();
            ctx.moveTo(cx + Math.cos(ang) * R, cy + Math.sin(ang) * R);
            ctx.lineTo(cx, cy);
            ctx.stroke();
        }
        // core glow tracks mean activation
        var mean = magnitudes.reduce(function (a, b) { return a + b; }, 0)
            / magnitudes.length;
        var g = ctx.createRadialGradient(cx, cy, 2, cx, cy, R * 0.7);
        g.addColorStop(0, 'rgba(83,198,224,' +
            (0.16 + mean * 0.35).toFixed(3) + ')');
        g.addColorStop(1, 'rgba(83,198,224,0)');
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);

        // particles drift; brightness/size map to their feature's magnitude
        var t = tsMs || Date.now();
        particles.forEach(function (p) {
            p.x += p.vx * (0.5 + magnitudes[p.f]);
            p.y += p.vy * (0.5 + magnitudes[p.f]);
            if (p.x < 0.03 || p.x > 0.97) p.vx *= -1;
            if (p.y < 0.05 || p.y > 0.95) p.vy *= -1;
            var m = magnitudes[p.f];
            var pulse = 0.75 + 0.25 * Math.sin(t / 260 + p.x * 9);
            var px = p.x * w, py = h * 0.06 + p.y * h * 0.88;
            ctx.fillStyle = 'rgba(' +
                Math.round(83 + 90 * m) + ',' +
                Math.round(198 - 40 * m) + ',224,' +
                (0.25 + m * 0.65) * pulse + ')';
            ctx.beginPath();
            ctx.arc(px, py, p.r * (0.7 + m * 1.5), 0, Math.PI * 2);
            ctx.fill();
        });
    }

    /* ------------------------------------------------------- output + lanes */

    function renderOutput(win, fv) {
        var p = fv ? Number(fv.p_up) : NaN;
        var conf = fv ? Number(fv.confidence) : NaN;
        if (isFinite(p)) {
            var pctTxt = (p * 100).toFixed(1) + '%';
            if (lastP !== null && lastP !== pctTxt) {
                pUpEl.classList.remove('flash');
                void pUpEl.offsetWidth;
                pUpEl.classList.add('flash');
            }
            lastP = pctTxt;
            pUpEl.textContent = pctTxt;
            pUpEl.classList.toggle('down', p < 0.5);
            pUpEl.classList.toggle('up', p >= 0.5);
        } else {
            pUpEl.textContent = '—';
        }
        confEl.textContent = isFinite(conf)
            ? 'conf ' + conf.toFixed(2) : 'conf —';
        noteEl.textContent = win ? (win.asset + '-' +
            String(win.timeframe).toUpperCase()) : '—';
    }

    function laneKeyOf(w) {
        return String(w.asset || '?').toUpperCase() + '-' +
            String(w.timeframe || '?').toUpperCase();
    }

    function renderLanes(snap) {
        // count OPEN orders per lane from the snapshot's additive field
        var counts = {};
        ((snap && snap.open_orders) || []).forEach(function (o) {
            var parts = String(o.window_id || '').split('-');
            var key = (parts.length >= 3
                ? parts[0].toUpperCase() + '-' + parts[2].toUpperCase()
                : '?-?');
            counts[key] = (counts[key] || 0) + 1;
        });
        LANES.forEach(function (lane) {
            var el = laneEls[lane];
            if (!el) return;
            var n = counts[lane] || 0;
            el.count.textContent = String(n);
            el.root.classList.toggle('hot', n > 0);
            // chips flowing: one dot per open order (cap 8 for DOM sanity)
            var chipBox = el.chips;
            if (chipBox.childElementCount !== Math.min(n, 8)) {
                chipBox.innerHTML = '';
                for (var i = 0; i < Math.min(n, 8); i++) {
                    var d = document.createElement('span');
                    d.className = 'lane-chip' +
                        ((i + Math.floor(Date.now() / 700)) % 2 ? ' alt' : '');
                    chipBox.appendChild(d);
                }
            } else {
                // keep them visibly "flowing" between ticks
                Array.prototype.forEach.call(chipBox.children, function (c, i) {
                    c.className = 'lane-chip' +
                        ((i + Math.floor(Date.now() / 700)) % 2 ? ' alt' : '');
                });
            }
        });
    }

    /* --------------------------------------------------------------- boot */

    document.addEventListener('DOMContentLoaded', function () {
        actCanvas = document.getElementById('neural-canvas');
        if (actCanvas) actCtx = actCanvas.getContext('2d');
        featBody = document.getElementById('neural-features');
        pUpEl = document.getElementById('neural-pup');
        confEl = document.getElementById('neural-conf');
        noteEl = document.getElementById('neural-note');

        // build ingest rows once (stable labels for VAL-UI-022 matching)
        FEATURES.forEach(function (pair) {
            var row = document.createElement('div');
            row.className = 'nf-row';
            row.innerHTML =
                '<span class="nf-dot"></span>' +
                '<span class="nf-name">' + pair[1] + '</span>' +
                '<span class="nf-val mono-num">—</span>';
            featBody.appendChild(row);
        });

        // lane skeletons (fixed 4-lane contract)
        var laneWrap = document.getElementById('neural-lanes');
        LANES.forEach(function (lane) {
            var el = document.createElement('div');
            el.className = 'lane';
            el.innerHTML =
                '<span class="lane-name">' + lane + '</span>' +
                '<span class="lane-chips"></span>' +
                '<span class="lane-count mono-num" title="IN FLIGHT">' +
                '0 <i>IN FLIGHT</i></span>';
            laneWrap.appendChild(el);
            laneEls[lane] = {
                root: el,
                chips: el.querySelector('.lane-chips'),
                count: el.querySelector('.lane-count')
            };
        });

        initParticles();

        BUS.on('state', function (snap) {
            var wins = activeWindows(snap);
            var win = pickWindow(wins);
            var fv = win ? ((snap.fair_values || {})[win.id] || null)
                         : null;
            var vec = fv ? (fv.features || {}) : {};
            // contributions ride along for magnitude fallbacks (e.g.
            // strike-null spot_distance renders its contribution instead)
            vec.__contribs = fv ? (fv.contributions || {}) : {};
            renderFeatures(vec);
            renderOutput(win, fv);
            renderLanes(snap);
        });

        (function loop() {
            drawActivation(Date.now());
            requestAnimationFrame(loop);
        })();
    });
}());
