/**
 * sankey.js — Terminal V4.2 bottom-right: hedge-flow Sankey (§2.6, SVG).
 *
 * Flow: SIGNALS → three branches [LIMIT FILLS | HEDGES | COMPLETE-SET
 * MINTS] → the inventory split MATCHED% / RESIDUAL%. Branch widths map to
 * real tape-kind counts from the streamed snapshot window; the terminal
 * split mirrors the wallet panel's matched/residual numbers exactly
 * (shared TermWallet values ⇒ ±0 < the ±1 pt tolerance, VAL-UI-016).
 * All widths derive from engine state — zero activity renders a coherent
 * "awaiting flow" diagram, never fabricated proportions.
 */
(function () {
    'use strict';

    var F = window.TermFormat;
    var BUS = window.TermBus;

    var NS = 'http://www.w3.org/2000/svg';
    var W = 560, H = 190;               // viewBox units (CSS scales it)
    var PAD = 14;

    var svg = null;
    var kindTotals = {                  // cumulative counts per tape kind
        FILL: 0, HEDGE_ADD: 0, MINT_SET: 0
    };
    var seenIds = {};                   // tape id → true (dedup)
    var lastSig = '';

    function el(name, attrs) {
        var node = document.createElementNS(NS, name);
        Object.keys(attrs || {}).forEach(function (k) {
            node.setAttribute(k, attrs[k]);
        });
        return node;
    }

    function ribbonPath(x0, y0, x1, y1, w0, w1) {
        // cubic ribbon between two vertical edges (classic sankey link)
        var cx = (x0 + x1) / 2;
        return 'M' + x0 + ',' + (y0 - w0 / 2) +
            ' C' + cx + ',' + (y0 - w0 / 2) + ' ' + cx + ',' +
            (y1 - w1 / 2) + ' ' + x1 + ',' + (y1 - w1 / 2) +
            ' L' + x1 + ',' + (y1 + w1 / 2) +
            ' C' + cx + ',' + (y1 + w1 / 2) + ' ' + cx + ',' +
            (y0 + w0 / 2) + ' ' + x0 + ',' + (y0 + w0 / 2) + ' Z';
    }

    function buildSkeleton() {
        svg.innerHTML = '';
        svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);

        // source node (signals)
        svg.appendChild(el('rect', {
            id: 'sk-src', x: PAD, y: H / 2 - 46, width: 10, height: 92,
            rx: 2, fill: '#53c6e0', opacity: 0.85
        }));
        var srcLbl = el('text', {
            x: PAD + 4, y: H / 2 + 62, fill: '#66788f',
            'font-size': 9, 'text-anchor': 'start'
        });
        srcLbl.textContent = 'SIGNALS';
        srcLbl.id = 'sk-src-lbl';
        svg.appendChild(srcLbl);

        // branch node column
        var branches = [
            ['sk-br-fill', '#35d07f', 'LIMIT FILLS'],
            ['sk-br-hedge', '#9b7bff', 'HEDGES'],
            ['sk-br-mint', '#ffb347', 'COMPLETE SET MINTS']
        ];
        var bx = W * 0.48;
        var tops = [H * 0.16, H * 0.44, H * 0.72];
        branches.forEach(function (b, i) {
            svg.appendChild(el('rect', {
                id: b[0], x: bx, y: tops[i], width: 10, height: 26,
                rx: 2, fill: b[1], opacity: 0.9
            }));
            var lbl = el('text', {
                x: bx + 14, y: tops[i] + 17, fill: '#66788f',
                'font-size': 8.5
            });
            lbl.textContent = b[2];
            svg.appendChild(lbl);
            // ribbons source→branch get ids for width updates
            svg.appendChild(el('path', {
                id: 'sk-link-' + i, fill: b[1], opacity: 0.22
            }));
        });

        // sink column (matched/residual split)
        var sx = W - PAD - 10;
        svg.appendChild(el('rect', {
            id: 'sk-matched', x: sx, y: H * 0.18, width: 10, height: 60,
            rx: 2, fill: '#35d07f', opacity: 0.9
        }));
        svg.appendChild(el('rect', {
            id: 'sk-residual', x: sx, y: H * 0.58, width: 10, height: 40,
            rx: 2, fill: '#ffb347', opacity: 0.9
        }));
        var mLbl = el('text', {
            id: 'sk-matched-lbl', x: sx - 8, y: H * 0.18 + 32,
            fill: '#35d07f', 'font-size': 11, 'font-weight': 'bold',
            'text-anchor': 'end'
        });
        mLbl.textContent = 'MATCHED —';
        svg.appendChild(mLbl);
        var rLbl = el('text', {
            id: 'sk-residual-lbl', x: sx - 8, y: H * 0.58 + 24,
            fill: '#ffb347', 'font-size': 11, 'font-weight': 'bold',
            'text-anchor': 'end'
        });
        rLbl.textContent = 'RESIDUAL —';
        svg.appendChild(rLbl);
        // branch→sink ribbons
        [['sk-out-0', '#35d07f'], ['sk-out-1', '#9b7bff'],
         ['sk-out-2', '#ffb347']].forEach(function (b) {
            svg.appendChild(el('path', {
                id: b[0], fill: b[1], opacity: 0.18
            }));
        });

        // empty-state caption
        var note = el('text', {
            id: 'sk-note', x: W / 2, y: H - 6, fill: '#45536a',
            'font-size': 8.5, 'text-anchor': 'middle'
        });
        note.textContent = 'awaiting flow…';
        svg.appendChild(note);
    }

    function countTape(ev) {
        if (!ev || ev.kind === undefined || seenIds[ev.id]) return;
        seenIds[ev.id] = true;
        if (kindTotals[ev.kind] !== undefined) kindTotals[ev.kind]++;
    }

    function render(snap) {
        if (!svg) return;
        // ingest live events (socketless fallback polls backfill via REST)
        ((snap && snap.__tapeEvents) || []).forEach(countTape);

        var wallet = window.TermWallet || {};
        var hasInv = !!wallet.hasInventory;
        var mPct = Number(wallet.matchedPct || 0);
        var rPct = Number(wallet.residualPct || 0);

        var counts = [kindTotals.FILL, kindTotals.HEDGE_ADD,
                      kindTotals.MINT_SET];
        var total = counts.reduce(function (a, b) { return a + b; }, 0);

        // geometry
        var srcY = H / 2;
        var bx = W * 0.48;
        var tops = [H * 0.16 + 13, H * 0.44 + 13, H * 0.72 + 13];
        var sx = W - PAD - 10;
        var maxW = 34;

        counts.forEach(function (c, i) {
            var frac = total ? c / total : 0;
            var wSrc = Math.max(total ? 3 : 1.2, frac * maxW);
            var link = document.getElementById('sk-link-' + i);
            var outLink = document.getElementById('sk-out-' + i);
            link.setAttribute('d', ribbonPath(
                PAD + 10, srcY - 30 + i * 30, bx, tops[i], wSrc, wSrc));
            outLink.setAttribute('d', ribbonPath(
                bx + 10, tops[i],
                sx, i === 0 ? H * 0.18 + 30 : (i === 1 ? H * 0.58 + 20
                                              : H * 0.58 + 20),
                wSrc, wSrc));
        });

        // split bars mirror the WALLET's percentages exactly
        var mH = hasInv ? Math.max(6, mPct / 100 * 100) : 2;
        var rH = hasInv ? Math.max(6, rPct / 100 * 100) : 2;
        var matched = document.getElementById('sk-matched');
        var residual = document.getElementById('sk-residual');
        matched.setAttribute('height', mH.toFixed(1));
        matched.setAttribute('y', (H * 0.18 + (60 - mH)).toFixed(1));
        residual.setAttribute('height', rH.toFixed(1));

        document.getElementById('sk-matched-lbl').textContent =
            hasInv ? 'MATCHED ' + mPct.toFixed(1) + '%' : 'MATCHED —';
        document.getElementById('sk-residual-lbl').textContent =
            hasInv ? 'RESIDUAL ' + rPct.toFixed(1) + '%' : 'RESIDUAL —';

        var note = document.getElementById('sk-note');
        note.textContent = hasInv
            ? ('flow ' + total + ' event' + (total === 1 ? '' : 's') +
               ' · split mirrors wallet')
            : (total
                ? 'flow ' + total + ' event' + (total === 1 ? '' : 's') +
                  ' · no open inventory yet'
                : 'awaiting flow…');
    }

    function sig(snap) {
        var w = window.TermWallet || {};
        return [w.matchedPct, w.residualPct, w.hasInventory,
                kindTotals.FILL, kindTotals.HEDGE_ADD,
                kindTotals.MINT_SET].join(':');
    }

    document.addEventListener('DOMContentLoaded', function () {
        svg = document.getElementById('sankey-svg');
        if (!svg) return;
        buildSkeleton();
        render(BUS.snapshot());

        BUS.on('state', function (snap) {
            var s = sig(snap);
            if (s !== lastSig) { lastSig = s; render(snap); }
        });
        BUS.on('tape', function (ev) {
            var before = JSON.stringify(kindTotals);
            countTape(ev);
            if (JSON.stringify(kindTotals) !== before) {
                lastSig = '';                 // force repaint next tick
                render(BUS.snapshot());
            }
        });
        // backfill recent kinds so the diagram isn't blank after reloads
        fetch('/api/engine/tape?limit=120', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : []; })
            .then(function (events) {
                events.slice().reverse().forEach(function (ev) {
                    if (!seenIds[String(ev.id)]) {
                        seenIds[String(ev.id)] = true;
                        if (kindTotals[ev && ev.kind] !== undefined) {
                            kindTotals[ev.kind]++;
                        }
                    }
                });
                lastSig = '';
                render(BUS.snapshot());
            })
            .catch(function () { /* degraded boot */ });
    });

    window.TermSankey = { redraw: function (snap) {
        render(snap || BUS.snapshot());
    } };
}());
