/**
 * Engine-level test: bar-gap stop-fill semantics (architecture B2, VAL-MT4-009)
 *
 * Proves that stop orders triggered by bars OPENING BEYOND the trigger
 * (gap-through) fill at the bar's OPEN, not the trigger price.
 * Also proves that non-gap bars still fill at the trigger (no regression).
 *
 * Run directly (no service restart needed):
 *   node /home/herbert/tradingchart/scripts/tests/test-bar-gap-stop-fill.mjs
 *
 * Exits 0 on success, 1 on failure.
 */

import { StrategyEngine } from '../../server/pine/strategy.js';

let passed = 0;
let failed = 0;

function assert(cond, msg) {
  if (cond) {
    passed++;
    console.log(`  ✓ ${msg}`);
  } else {
    failed++;
    console.error(`  ✗ ${msg}`);
  }
}

function approxEq(a, b, eps = 1e-9) {
  return Math.abs(a - b) < eps;
}

/**
 * Build synthetic bars for a simple long-then-stop scenario.
 * @param {object} gapBar - the bar that should trigger the stop
 * @returns {Array} bars array
 */
function makeBars(gapBar) {
  // Bar 0: entry bar (strategy.entry fires here, fills at close=100)
  // Bar 1: the stop-trigger bar (passed in)
  return [
    { timestamp: new Date('2025-04-01T09:00:00Z'), open: 100, high: 101, low: 99, close: 100, volume: 1000 },
    gapBar,
  ];
}

/**
 * Run a long position with a stop-loss through the StrategyEngine directly.
 * @param {number} stopPrice - the stop-loss trigger price
 * @param {object} gapBar - the second bar (stop-trigger bar)
 * @returns {object} { fillPrice, trades, executions }
 */
function runLongWithStop(stopPrice, gapBar) {
  const engine = new StrategyEngine({ initial_capital: 100000, commission_value: 0, slippage: 0 });
  engine.reset();

  const bars = makeBars(gapBar);

  // Simulate what the interpreter does bar-by-bar:
  // Bar 0: strategy.entry('long', 'long', 1, null, 'entry', bar0) → pending order
  //         processBar executes it at bar0.close = 100
  // Bar 1: strategy.exit('stop', 'long', null, null, stopPrice, 'stop', bar1) → bracket order
  //         processBar checks the bracket and fills

  // Bar 0: entry
  engine.entry('long', 'long', 1, null, 'entry', bars[0]);
  engine.processBar(bars[0], 0);

  // After bar 0, position should be long 1 at price 100
  // Bar 1: set the bracket stop BEFORE processBar (as the interpreter does:
  //   strategy.exit is called during bar execution, then processBar runs after)
  engine.exit('stop', 'long', null, null, stopPrice, 'stop', bars[1]);
  engine.processBar(bars[1], 1);

  const trades = engine.trades;
  const execs = engine.executions;
  const exitExec = execs.find(e => e.action === 'exit');

  return {
    fillPrice: exitExec ? exitExec.price : null,
    trades,
    executions: execs,
    position: engine.position,
  };
}

/**
 * Run a short position with a stop-loss.
 */
function runShortWithStop(stopPrice, gapBar) {
  const engine = new StrategyEngine({ initial_capital: 100000, commission_value: 0, slippage: 0 });
  engine.reset();

  const bars = makeBars(gapBar);

  // Bar 0: short entry at close=100
  engine.entry('short', 'short', 1, null, 'entry', bars[0]);
  engine.processBar(bars[0], 0);

  // Bar 1: bracket stop above
  engine.exit('stop', 'short', null, null, stopPrice, 'stop', bars[1]);
  engine.processBar(bars[1], 1);

  const execs = engine.executions;
  const exitExec = execs.find(e => e.action === 'exit');

  return {
    fillPrice: exitExec ? exitExec.price : null,
    trades: engine.trades,
    executions: execs,
    position: engine.position,
  };
}

// ─── Tests ─────────────────────────────────────────────────────────────────

console.log('\n╔══════════════════════════════════════════════════════════════╗');
console.log('║  Bar-Gap Stop-Fill Semantics Test (VAL-MT4-009)            ║');
console.log('║  Architecture B2: gap-through → fill at open, not trigger  ║');
console.log('╚══════════════════════════════════════════════════════════════╝\n');

// ── LONG position tests ──
console.log('── LONG position (stop below entry) ──');

// Test 1: Gap-through bar — long stop at 98, bar opens at 95 (below stop)
{
  const stop = 98;
  const gapBar = { timestamp: new Date('2025-04-01T09:01:00Z'), open: 95, high: 96, low: 94, close: 94.5, volume: 1000 };
  const result = runLongWithStop(stop, gapBar);

  console.log(`  Gap-through: stop=${stop}, bar.open=${gapBar.open}, bar.low=${gapBar.low}`);
  console.log(`  → fill price = ${result.fillPrice} (expected: ${gapBar.open} = bar.open)`);

  assert(result.fillPrice !== null, 'stop was triggered (exit execution exists)');
  assert(approxEq(result.fillPrice, gapBar.open), `gap-through fills at bar.open (${gapBar.open}), not trigger (${stop})`);
  assert(!approxEq(result.fillPrice, stop), `fill price ≠ trigger price (${stop}) — old behavior is gone`);
  assert(result.position === 0, 'position is flat after stop-out');
}

// Test 2: Non-gap bar — long stop at 98, bar opens at 99 (above stop, safe side), low touches 98
{
  const stop = 98;
  const normalBar = { timestamp: new Date('2025-04-01T09:01:00Z'), open: 99, high: 99.5, low: 97.5, close: 97.8, volume: 1000 };
  const result = runLongWithStop(stop, normalBar);

  console.log(`  Non-gap: stop=${stop}, bar.open=${normalBar.open}, bar.low=${normalBar.low}`);
  console.log(`  → fill price = ${result.fillPrice} (expected: ${stop} = trigger)`);

  assert(result.fillPrice !== null, 'stop was triggered (exit execution exists)');
  assert(approxEq(result.fillPrice, stop), `non-gap bar fills at trigger (${stop}), not open (${normalBar.open})`);
  assert(result.position === 0, 'position is flat after stop-out');
}

// Test 3: Gap-through where open == stop exactly (boundary: open AT trigger, not beyond)
{
  const stop = 98;
  const boundaryBar = { timestamp: new Date('2025-04-01T09:01:00Z'), open: 98, high: 98.5, low: 97, close: 97.2, volume: 1000 };
  const result = runLongWithStop(stop, boundaryBar);

  console.log(`  Boundary: stop=${stop}, bar.open=${boundaryBar.open} (open == trigger)`);
  console.log(`  → fill price = ${result.fillPrice} (expected: ${stop} = trigger, open is AT not beyond)`);

  assert(result.fillPrice !== null, 'stop was triggered');
  assert(approxEq(result.fillPrice, stop), `open == trigger fills at trigger (${stop}) — not a gap-through`);
}

// ── SHORT position tests ──
console.log('\n── SHORT position (stop above entry) ──');

// Test 4: Gap-through bar — short stop at 102, bar opens at 105 (above stop)
{
  const stop = 102;
  const gapBar = { timestamp: new Date('2025-04-01T09:01:00Z'), open: 105, high: 106, low: 104, close: 105.5, volume: 1000 };
  const result = runShortWithStop(stop, gapBar);

  console.log(`  Gap-through: stop=${stop}, bar.open=${gapBar.open}, bar.high=${gapBar.high}`);
  console.log(`  → fill price = ${result.fillPrice} (expected: ${gapBar.open} = bar.open)`);

  assert(result.fillPrice !== null, 'stop was triggered (exit execution exists)');
  assert(approxEq(result.fillPrice, gapBar.open), `gap-through fills at bar.open (${gapBar.open}), not trigger (${stop})`);
  assert(!approxEq(result.fillPrice, stop), `fill price ≠ trigger price (${stop}) — old behavior is gone`);
  assert(result.position === 0, 'position is flat after stop-out');
}

// Test 5: Non-gap bar — short stop at 102, bar opens at 101 (below stop, safe side), high touches 102
{
  const stop = 102;
  const normalBar = { timestamp: new Date('2025-04-01T09:01:00Z'), open: 101, high: 102.5, low: 100.5, close: 101.2, volume: 1000 };
  const result = runShortWithStop(stop, normalBar);

  console.log(`  Non-gap: stop=${stop}, bar.open=${normalBar.open}, bar.high=${normalBar.high}`);
  console.log(`  → fill price = ${result.fillPrice} (expected: ${stop} = trigger)`);

  assert(result.fillPrice !== null, 'stop was triggered');
  assert(approxEq(result.fillPrice, stop), `non-gap bar fills at trigger (${stop}), not open (${normalBar.open})`);
  assert(result.position === 0, 'position is flat after stop-out');
}

// ── Old-vs-new comparison (the delta is the point of the test) ──
console.log('\n── Old-vs-new comparison (the delta proves the fix) ──');

{
  const stop = 98;
  const gapBar = { timestamp: new Date('2025-04-01T09:01:00Z'), open: 95, high: 96, low: 94, close: 94.5, volume: 1000 };

  // New behavior (current engine): gap-through → fill at open
  const newResult = runLongWithStop(stop, gapBar);

  // Old behavior (simulated): fill at trigger
  const oldFillPrice = stop;

  // Compute P&L delta
  const entryPrice = 100;
  const newPnl = (newResult.fillPrice - entryPrice) * 1; // long: (exit - entry) * qty
  const oldPnl = (oldFillPrice - entryPrice) * 1;

  console.log(`  Gap-through long: entry=100, stop(trigger)=${stop}, bar.open=${gapBar.open}`);
  console.log(`  OLD fill (trigger): ${oldFillPrice} → P&L = ${oldPnl}`);
  console.log(`  NEW fill (open):    ${newResult.fillPrice} → P&L = ${newPnl}`);
  console.log(`  Delta: new P&L is ${newPnl - oldPnl} worse than old (gap-fill realism)`);

  assert(newPnl < oldPnl, 'gap-through stop-out realizes WORSE P&L than trigger-price fill (the realism fix)');
  assert(approxEq(newResult.fillPrice, gapBar.open), 'new fill == bar.open');
  assert(approxEq(oldFillPrice, stop), 'old fill == trigger (simulated)');
  assert(newResult.fillPrice !== oldFillPrice, 'old vs new fill prices differ (the delta is the point)');
}

// ── Summary ──
console.log('\n══════════════════════════════════════════════════════════════');
console.log(`  Results: ${passed} passed, ${failed} failed`);
console.log('══════════════════════════════════════════════════════════════');

if (failed > 0) {
  console.error('\n  FAIL: bar-gap stop-fill semantics test failed.');
  process.exit(1);
}

console.log('\n  PASS: bar-gap stop-fill semantics verified.');
console.log('  - Gap-through bars fill at open (worse), not trigger');
console.log('  - Non-gap bars fill at trigger (no regression)');
console.log('  - Old-vs-new delta proven (gap-fill is strictly worse for the trader)');
process.exit(0);
