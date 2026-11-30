/**
 * degrade.js — Terminal V4.2 stale-data + graceful-degradation badges.
 *
 * Watches the transport status (bus watchdog flips to STALE when no data
 * arrives for ~6 s, e.g. backend SIGSTOP) and the per-poller health from
 * /api/engine/telemetry (spot feed killed/stale via the sanctioned debug
 * seams). Surfaces a visible indicator strip under the header — the
 * connection badge alone is easy to miss at 1280px (VAL-UI-021,
 * VAL-CROSS-110). Renders nothing while everything is healthy.
 */
(function () {
    'use strict';

    var BUS = window.TermBus;
    var CHECK_MS = 3000;

    var strip = null;

    function setPart(id, on, text) {
        var el = document.getElementById(id);
        if (!el) return;
        el.style.display = on ? '' : 'none';
        if (on && text) el.querySelector('.dg-txt').textContent = text;
    }

    function renderTransport(mode) {
        setPart('dg-transport',
            mode === 'stale' || mode === 'init',
            mode === 'stale'
                ? 'STALE — backend not streaming; polling for recovery…'
                : 'CONNECTING — waiting for first engine tick…');
        document.body.classList.toggle('t-degraded', mode === 'stale');
    }

    function checkPollers() {
        fetch('/api/engine/telemetry', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (t) {
                var pollers = (t && t.pollers) || {};
                var spot = pollers.spot || {};
                var dead = spot.killed === true || spot.alive === false;
                var staleFeed = spot.stale_btc === true &&
                    spot.stale_eth === true;
                setPart('dg-spot', dead || staleFeed,
                    dead ? 'SPOT FEED DOWN — failover/degraded mode'
                         : 'SPOT FEED STALE — showing last known prices');
            })
            .catch(function () { /* transport strip covers outage */ });
    }

    document.addEventListener('DOMContentLoaded', function () {
        strip = document.getElementById('degrade-strip');
        BUS.on('status', renderTransport);
        // also react immediately on boot with current transport state
        renderTransport(BUS.transport());
        checkPollers();
        setInterval(checkPollers, CHECK_MS);
    });
}());
