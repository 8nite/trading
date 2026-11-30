/**
 * Minimal diagnostic: traces pending_dir/pending_zlo at each step for the first 30 bars.
 */
import { readFileSync } from 'fs';
import { MongoClient } from 'mongodb';
import { Interpreter } from '../../server/pine/interpreter.js';
import dotenv from 'dotenv';
dotenv.config();

// Minimal strategy Pine to isolate the pending zone issue
const code = `
//@version=6
strategy('DiagTest', overlay=true, initial_capital=10000, default_qty_type=strategy.fixed, default_qty_value=1)
i_lookback   = input.int(50, 'Lookback Bars (N)', minval=10, maxval=500)
i_buckets    = input.int(50, 'Price Buckets', minval=10, maxval=200)
i_active_pct = input.float(40.0, 'Zone Active Threshold (%)', minval=5.0, maxval=90.0, step=5.0)
i_merge      = input.int(0, 'Merge Distance (buckets)', minval=0, maxval=5)
i_max_zone_w = input.int(7, 'Max Zone Width (buckets)', minval=3, maxval=50)
i_weak_min   = input.int(5, 'Weak', minval=1)
i_min_signal = input.int(5, 'Min Zone Strength', minval=1)
i_confirm    = input.bool(true, 'Require Confirmation')
i_debug      = input.bool(true, 'Debug Logs')

lo = ta.lowest(low,  i_lookback)
hi = ta.highest(high, i_lookback)
rng       = hi - lo
bucket_sz = rng / i_buckets

var float[] hist = array.new_float(200, 0.0)

enough_bars = bar_index >= i_lookback
valid_range = bucket_sz > 0.0

var float[] zone_lo  = array.new_float(0)
var float[] zone_hi  = array.new_float(0)
var int[]   zone_str = array.new_int(0)

if barstate.isconfirmed and enough_bars and valid_range
    array.fill(hist, 0.0)
    for i = 0 to i_lookback - 1
        b_lo    = low[i]
        b_hi    = high[i]
        b_start = math.max(0, int(math.floor((b_lo - lo) / bucket_sz)))
        b_end   = math.min(i_buckets - 1, int(math.floor((b_hi - lo) / bucket_sz)))
        if b_end >= b_start
            for b = b_start to b_end
                if b >= 0 and b < 200
                    array.set(hist, b, array.get(hist, b) + 1.0)
    array.clear(zone_lo)
    array.clear(zone_hi)
    array.clear(zone_str)
    max_visits  = array.max(hist)
    rel_floor   = math.max(float(i_weak_min), max_visits * i_active_pct / 100.0)
    in_zone     = false
    zone_start  = 0
    zone_visits = 0
    gap_count   = 0
    for b = 0 to i_buckets - 1
        visits = int(array.get(hist, b))
        active = visits >= rel_floor
        if in_zone and (b - zone_start) >= i_max_zone_w
            z_top = lo + b * bucket_sz
            array.push(zone_lo,  lo + zone_start * bucket_sz)
            array.push(zone_hi,  z_top)
            array.push(zone_str, zone_visits)
            in_zone     := false
            gap_count   := 0
            zone_visits := 0
        if active
            if not in_zone
                in_zone     := true
                zone_start  := b
                zone_visits := visits
                gap_count   := 0
            else
                zone_visits += visits
                gap_count   := 0
        else
            if in_zone
                if gap_count < i_merge
                    gap_count   += 1
                    zone_visits += visits
                else
                    z_top = lo + math.max(zone_start + 1, b - gap_count) * bucket_sz
                    array.push(zone_lo,  lo + zone_start * bucket_sz)
                    array.push(zone_hi,  z_top)
                    array.push(zone_str, zone_visits)
                    in_zone     := false
                    gap_count   := 0
                    zone_visits := 0
    if in_zone
        array.push(zone_lo,  lo + zone_start * bucket_sz)
        array.push(zone_hi,  math.min(hi, lo + i_buckets * bucket_sz))
        array.push(zone_str, zone_visits)

int n_zones = array.size(zone_lo)
if barstate.isconfirmed and enough_bars
    log.info('[{0}] ZONES={1} | hi={2} lo={3}', bar_index, n_zones,
        n_zones > 0 ? math.round(array.get(zone_hi, 0), 2) : -1,
        n_zones > 0 ? math.round(array.get(zone_lo, 0), 2) : -1)

// Pending state
var float pending_zlo = na
var float pending_zhi = na
var int   pending_dir = 0

if barstate.isconfirmed and enough_bars
    // Check and confirm pending
    if pending_dir != 0 and not na(pending_zlo)
        confirmed_short = pending_dir == -1 and close < pending_zlo
        confirmed_long  = pending_dir ==  1 and close > pending_zhi
        log.info('[{0}] PEND CHECK dir={1} pzlo={2} pzhi={3} c={4} conf_s={5} conf_l={6}',
            bar_index, pending_dir, math.round(pending_zlo,2), math.round(pending_zhi,2),
            math.round(close,2), confirmed_short, confirmed_long)
        if confirmed_short or confirmed_long
            log.info('[{0}] CONFIRMED! Entry would fire', bar_index)
        else
            log.info('[{0}] FAKEOUT', bar_index)

    // Clear pending
    pending_zlo := na
    pending_zhi := na
    pending_dir := 0

    // Detect new breakout
    for i = 0 to n_zones - 1
        zlo_i  = array.get(zone_lo,  i)
        zhi_i  = array.get(zone_hi,  i)
        zstr_i = array.get(zone_str, i)
        if zstr_i < i_min_signal
            continue
        prev_inside = close[1] >= zlo_i and close[1] <= zhi_i
        broke_above = close > zhi_i and prev_inside
        broke_below = close < zlo_i and prev_inside
        if broke_above or broke_below
            dir_i = broke_above ? 1 : -1
            log.info('[{0}] BREAKOUT dir={1} zlo={2} zhi={3} str={4}',
                bar_index, dir_i, math.round(zlo_i,2), math.round(zhi_i,2), zstr_i)
            pending_zlo := zlo_i
            pending_zhi := zhi_i
            pending_dir := dir_i
`;

const client = new MongoClient(process.env.MONGODB_URI);
await client.connect();
const db = client.db(process.env.MONGODB_DB || 'tradingchart');
let bars = await db.collection('ohlc_data')
  .find({ instrument: 'XAUUSD' }).sort({ timestamp: 1 })
  .project({ _id: 0, instrument: 0 }).limit(80).toArray();
await client.close();

const interp = new Interpreter();
const result = interp.execute(code, bars, { inputs: {} });

console.log('\nLogs:');
result.logs.forEach(l => console.log(`  ${l.message}`));
console.log(`\nTotal trades: ${result.performance?.totalTrades ?? 0}`);
