/**
 * bus.js — Terminal V4.2 transport + shared state hub.
 *
 * Transport strategy (architecture §2.6):
 *   1. Socket.IO client (namespace /terminal) when the CDN script loaded and
 *      the handshake succeeds — events: state_tick, tape_event, fill_event,
 *      lifecycle_event;
 *   2. automatic fallback to a 1 s poll of GET /api/engine/state (+ periodic
 *      tape backfill) whenever the socket is absent or drops; the fallback
 *      also acts as a watchdog while the socket is connected (a stalled feed
 *      flips the badge to STALE and re-enables polling).
 *
 * Panels subscribe via Bus.on('state', fn) etc. and never touch the
 * transport directly. The badge reflects the live transport state at all
 * times (VAL-UI-002 / VAL-API-012).
 */
(function () {
    'use strict';

    var TICK_POLL_MS = 1000;        // fallback cadence (1 s contract)
    var WATCHDOG_MS = 6000;         // no data for this long ⇒ degraded
    var TAPE_BACKFILL_MS = 4000;    // REST tape refresh while socketless

    var state = {
        last: null,                 // latest consolidated snapshot
        transport: 'init',          // init | socket | polling | stale
        lastDataTs: 0,
        listeners: { state: [], tape: [], fill: [], lifecycle: [], status: [] }
    };

    function emit(list, payload) {
        list = state.listeners[list] || [];
        for (var i = 0; i < list.length; i++) {
            try { list[i](payload); }
            catch (e) { console.error('[terminal] listener failed', e); }
        }
    }

    function setTransport(mode) {
        if (state.transport === mode) return;
        state.transport = mode;
        renderBadge();
        emit('status', mode);
    }

    function ingestSnapshot(snap) {
        state.last = snap;
        state.lastDataTs = Date.now();
        emit('state', snap);
    }

    function badgeFor(mode) {
        switch (mode) {
            case 'socket':  return ['live', 'LIVE · WS'];
            case 'polling': return ['live', 'LIVE · POLL'];
            case 'stale':   return ['stale', 'STALE'];
            default:        return ['polling', 'CONNECTING'];
        }
    }

    function renderBadge() {
        var el = document.getElementById('conn-badge');
        if (!el) return;
        var pair = badgeFor(state.transport);
        el.setAttribute('data-state', pair[0]);
        el.textContent = pair[1];
    }

    /* ------------------------------------------------------------ socket */

    var socket = null;

    function wireSocket() {
        if (!window.io) return false;          // CDN unavailable → polling
        try {
            // NOTE: the engine streams on the /terminal namespace; connecting
            // to the default namespace succeeds but never receives events.
            socket = window.io('/terminal', { path: '/socket.io' });
            socket.on('connect', function () {
                setTransport('socket');
                stopPolling();                  // socket owns the stream now
            });
            socket.on('state_tick', function (snap) {
                if (snap) ingestSnapshot(snap);
            });
            socket.on('tape_event', function (ev) { emit('tape', ev); });
            socket.on('fill_event', function (ev) {
                emit('tape', ev);
                emit('fill', ev);
            });
            socket.on('lifecycle_event', function (ev) { emit('lifecycle', ev); });
            socket.on('disconnect', function () { startPolling(); });
            socket.on('connect_error', function () { startPolling(); });
            return true;
        } catch (e) {
            console.warn('[terminal] socket wiring failed, using polling', e);
            socket = null;
            return false;
        }
    }

    /* ----------------------------------------------------------- polling */

    var pollTimer = null;
    var tapeTimer = null;
    var pollingHard = false;

    function pollOnce() {
        fetch('/api/engine/state', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (snap) { if (snap) ingestSnapshot(snap); })
            .catch(function () { /* transient; watchdog handles staleness */ });
    }

    function pollTape() {
        fetch('/api/engine/tape?limit=40', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : []; })
            .then(function (events) {
                for (var i = events.length - 1; i >= 0; i--) {
                    var ev = events[i];
                    emit('tape', ev);
                    if (ev && (ev.kind === 'FILL' || ev.kind === 'MINT_SET')) {
                        emit('fill', ev);
                    }
                }
            })
            .catch(function () { /* ignore */ });
    }

    function startPolling(hard) {
        pollingHard = !!hard || !socket;
        if (pollTimer) return;
        setTransport(pollingHard ? 'polling' : state.transport);
        pollOnce();
        pollTimer = setInterval(pollOnce, TICK_POLL_MS);
        if (pollingHard) {
            pollTape();
            tapeTimer = setInterval(pollTape, TAPE_BACKFILL_MS);
        }
    }

    function stopPolling() {
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
        if (tapeTimer) { clearInterval(tapeTimer); tapeTimer = null; }
        pollingHard = false;
    }

    /* ---------------------------------------------------------- watchdog */

    setInterval(function () {
        var age = Date.now() - state.lastDataTs;
        if (!state.lastDataTs) return;               // nothing yet → CONNECTING
        if (age > WATCHDOG_MS) {
            // stalled stream (backend paused / transport wedged): degrade and
            // make sure some puller is running so recovery is automatic.
            setTransport('stale');
            startPolling(true);
        } else if (state.transport === 'stale') {
            setTransport(socket && socket.connected ? 'socket' : 'polling');
            if (!pollingHard) stopPolling();
        }
    }, 2000);

    /* ------------------------------------------------------------- boot */

    document.addEventListener('DOMContentLoaded', function () {
        renderBadge();
        var wired = wireSocket();
        if (!wired) startPolling(true);              // no socket → pure polling
    });

    window.TermBus = {
        on: function (name, fn) {
            if (state.listeners[name]) state.listeners[name].push(fn);
            // late subscribers get the latest snapshot immediately
            if (name === 'state' && state.last) {
                try { fn(state.last); } catch (e) { console.error(e); }
            }
        },
        transport: function () { return state.transport; },
        snapshot: function () { return state.last; }
    };
}());
