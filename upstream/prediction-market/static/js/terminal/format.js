/**
 * format.js — Terminal V4.2 display formatting helpers.
 *
 * Rules (architecture §2.6 / validation contract):
 *   · money → "$" + thousands separators, 2 decimals (integer cents shown on
 *     ladder/price contexts via cents());
 *   · negative money renders a MINUS SIGN and is styled red by the callers
 *     (negClass());
 *   · percentages always carry the "%" suffix;
 *   · prices are integer cents (engine stores 1..99).
 */
(function () {
    'use strict';

    function fmtMoney(v, decimals) {
        var n = Number(v);
        if (!isFinite(n)) return '$—';
        var dec = (decimals === undefined) ? 2 : decimals;
        var sign = n < 0 ? '-' : '';
        var abs = Math.abs(n);
        var body = abs.toLocaleString('en-US', {
            minimumFractionDigits: dec, maximumFractionDigits: dec
        });
        return sign + '$' + body;
    }

    /** Signed money that callers colorize; keeps the explicit minus. */
    function fmtSignedMoney(v, decimals) {
        var s = fmtMoney(Math.abs(Number(v)), decimals);
        if (!isFinite(Number(v))) return s;
        return (Number(v) < 0 ? '-' : '+') + s;
    }

    function fmtPct(part, whole, decimals) {
        var p = Number(part), w = Number(whole);
        var v = (isFinite(p) && isFinite(w) && w !== 0) ? (p / w * 100) : 0;
        return fmtPctValue(v, decimals);
    }

    function fmtPctValue(v, decimals) {
        var n = Number(v);
        if (!isFinite(n)) n = 0;
        var dec = (decimals === undefined) ? 1 : decimals;
        return n.toFixed(dec) + '%';
    }

    /** Integer-cents price label ("47¢"). */
    function cents(p) {
        var n = Math.round(Number(p));
        return isFinite(n) ? n + '¢' : '—¢';
    }

    /** Spot price with thousands separators, no forced decimals. */
    function spot(v) {
        var n = Number(v);
        if (!isFinite(n)) return '$ —';
        return '$' + n.toLocaleString('en-US', { maximumFractionDigits: 2 });
    }

    /** "1.4k"-style compact counts for tight chips. */
    function compact(n) {
        n = Number(n) || 0;
        if (Math.abs(n) >= 1000000) return (n / 1000000).toFixed(1) + 'M';
        if (Math.abs(n) >= 10000) return (n / 1000).toFixed(1) + 'k';
        return String(n);
    }

    /** Red styling for negative values (VAL-CROSS-112). */
    function negClass(v) {
        return Number(v) < 0 ? 'neg-pnl' : 'up';
    }

    /** HH:MM:SS wall clock from an epoch-seconds ts. */
    function clock(ts) {
        var d = new Date(Number(ts) * 1000);
        if (isNaN(d.getTime())) return '--:--:--';
        function p(x) { return (x < 10 ? '0' : '') + x; }
        return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
    }

    /** mm:ss from remaining seconds; non-finite input renders as "—" so a
     *  countdown never flashes NaN between snapshot and cache fill. */
    function mmss(seconds) {
        var n = Number(seconds);
        if (!isFinite(n)) return '—';
        var s = Math.max(0, Math.round(n));
        var m = Math.floor(s / 60);
        return m + ':' + ((s % 60) < 10 ? '0' : '') + (s % 60);
    }

    window.TermFormat = {
        money: fmtMoney,
        signedMoney: fmtSignedMoney,
        pct: fmtPct,
        pctValue: fmtPctValue,
        cents: cents,
        spot: spot,
        compact: compact,
        negClass: negClass,
        clock: clock,
        mmss: mmss
    };
}());
