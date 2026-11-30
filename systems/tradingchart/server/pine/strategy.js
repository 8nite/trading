/**
 * Pine Script Strategy Engine
 * Manages position state, order execution, and performance metrics calculation.
 */

export class StrategyEngine {
  constructor(options = {}) {
    this.initialCapital = options.initial_capital || 100000;
    this.currency = options.currency || 'USD';
    this.commission = options.commission_value || 0;
    this.commissionType = options.commission_type || 'percent';
    this.slippage = options.slippage || 0;
    this.pyramiding = options.pyramiding || 0;
    this.defaultQtyType = options.default_qty_type || 'fixed';
    this.defaultQtyValue = options.default_qty_value || 1;
    this.processOrderOnClose = options.process_orders_on_close || false;

    this.reset();
  }

  reset() {
    this.equity = this.initialCapital;
    this.cash = this.initialCapital;
    this.position = 0;          // positive = long, negative = short, 0 = flat
    this.avgEntryPrice = 0;
    this.trades = [];
    this.executions = [];
    this.openTrade = null;
    this.pendingOrders = [];
    this.openExitOrders = {};   // persistent bracket orders: { entryId → { stop, limit, ... } }
    this.equityCurve = [];
    this.drawdownCurve = [];
    this.peakEquity = this.initialCapital;
    this.barIndex = 0;
  }

  processBar(bar, barIndex) {
    this.barIndex = barIndex;

    // Step 1: Execute pending orders from previous bar (entries, manual closes)
    // Must happen BEFORE bracket check so that entries update position first
    const prevPending = this.pendingOrders.slice();
    this.pendingOrders = [];
    for (const order of prevPending) {
      this.executeOrder(order, bar);
    }

    // Step 2: Check persistent bracket exit orders (stop-loss / take-profit)
    // Runs AFTER entries so position reflects newly opened trades
    if (this.position !== 0) {
      const isLong = this.position > 0;
      for (const [fromId, exitOrder] of Object.entries(this.openExitOrders)) {
        let hitSL = false;
        let hitTP = false;
        if (exitOrder.stopPrice != null) {
          hitSL = isLong ? bar.low <= exitOrder.stopPrice : bar.high >= exitOrder.stopPrice;
        }
        if (exitOrder.limitPrice != null) {
          hitTP = isLong ? bar.high >= exitOrder.limitPrice : bar.low <= exitOrder.limitPrice;
        }
        if (hitSL || hitTP) {
          // Both hit same bar → prefer TP (better price for trader)
          let fillPrice;
          if (hitTP) {
            fillPrice = exitOrder.limitPrice;
          } else {
            // Stop-loss hit. Bar-gap realism (architecture B2): if the bar
            // OPENS beyond the stop trigger (gap-through), fill at the bar's
            // open (worse for the trader), not the trigger price. On a non-gap
            // bar (open on the safe side of the trigger), fill at the trigger
            // as before — so gap-free windows produce identical results.
            const gapThrough = isLong
              ? bar.open < exitOrder.stopPrice   // long stop below; gap-down opens below trigger
              : bar.open > exitOrder.stopPrice;   // short stop above; gap-up opens above trigger
            fillPrice = gapThrough ? bar.open : exitOrder.stopPrice;
          }
          const closeOrder = {
            id: exitOrder.id,
            type: 'close',
            qty: exitOrder.qty || Math.abs(this.position),
            direction: isLong ? 'long' : 'short',
            price: fillPrice,
            comment: hitTP ? 'TP HIT' : (fillPrice !== exitOrder.stopPrice ? 'SL HIT (gap-fill)' : 'SL HIT')
          };
          delete this.openExitOrders[fromId];
          this.executeOrder(closeOrder, bar);
          break; // process one exit per bar
        }
      }
    } else {
      this.openExitOrders = {};
    }

    // Update equity
    const unrealizedPL = this.position !== 0
      ? (bar.close - this.avgEntryPrice) * this.position
      : 0;
    this.equity = this.cash + unrealizedPL;

    if (this.equity > this.peakEquity) this.peakEquity = this.equity;
    this.equityCurve.push({ time: bar.timestamp, value: this.equity });
    this.drawdownCurve.push({
      time: bar.timestamp,
      value: this.peakEquity > 0 ? (this.equity - this.peakEquity) / this.peakEquity * 100 : 0
    });
  }

  entry(id, direction, qty, price, comment, bar) {
    const dir = direction === 'long' ? 1 : -1;
    const orderQty = (qty || this.defaultQtyValue) * dir;

    // Check if we need to reverse position
    if ((this.position > 0 && dir < 0) || (this.position < 0 && dir > 0)) {
      this.openExitOrders = {}; // cancel bracket orders before reversing
      // Close existing position first
      this.pendingOrders.push({
        id: `close_${id}`,
        type: 'close',
        qty: Math.abs(this.position),
        direction: this.position > 0 ? 'long' : 'short',
        price,
        comment: `Close before ${id}`
      });
    }

    // Check pyramiding
    if (this.position !== 0 && Math.sign(this.position) === dir) {
      // Same direction — check pyramiding limit
      // Allow for now (simplified)
    }

    this.pendingOrders.push({
      id,
      type: 'entry',
      qty: Math.abs(orderQty),
      direction: direction,
      dirSign: dir,
      price,
      comment: comment || id
    });
  }

  exit(id, fromId, qty, limitPrice, stopPrice, comment, bar) {
    // Store as persistent bracket order — fired when bar high/low crosses stop/limit
    // NOT processed immediately (unlike closePosition which fires at bar close)
    this.openExitOrders[fromId || 'default'] = {
      id,
      fromId,
      qty: qty || null,
      limitPrice: limitPrice || null,
      stopPrice: stopPrice || null,
      comment: comment || id
    };
  }

  closePosition(id, comment) {
    if (this.position === 0) return;
    this.openExitOrders = {}; // cancel bracket orders when manually closing
    this.pendingOrders.push({
      id: id || 'close',
      type: 'close',
      qty: Math.abs(this.position),
      direction: this.position > 0 ? 'long' : 'short',
      price: null,  // fill at bar close
      comment: comment || 'Close position'
    });
  }

  closeAll(comment) {
    this.closePosition('close_all', comment);
  }

  order(id, direction, qty, limitPrice, stopPrice, comment) {
    const dir = direction === 'long' ? 1 : -1;
    this.pendingOrders.push({
      id,
      type: 'order',
      qty: qty || this.defaultQtyValue,
      direction,
      dirSign: dir,
      limitPrice,
      stopPrice,
      comment: comment || id
    });
  }

  cancel(id) {
    this.pendingOrders = this.pendingOrders.filter(o => o.id !== id);
  }

  cancelAll() {
    this.pendingOrders = [];
  }

  executeOrder(order, bar) {
    const fillPrice = order.price || bar.close;
    const slippage = this.slippage;

    if (order.type === 'close' || order.type === 'exit') {
      if (this.position === 0) return;

      const closeQty = Math.min(order.qty, Math.abs(this.position));
      const tradeDirection = this.position > 0 ? 'long' : 'short';
      const exitPrice = order.limitPrice || order.stopPrice || fillPrice;
      const adjustedPrice = this.position > 0
        ? exitPrice - slippage
        : exitPrice + slippage;

      const pnl = (adjustedPrice - this.avgEntryPrice) * (this.position > 0 ? closeQty : -closeQty);
      const commission = this.calcCommission(closeQty, adjustedPrice);
      const entryCommission = this.openTrade?.commission || 0;
      const realizedPnl = pnl - commission - entryCommission;


      this.cash += adjustedPrice * closeQty * Math.sign(this.position) + pnl - commission;

      if (this.openTrade) {
        this.openTrade.exitPrice = adjustedPrice;
        this.openTrade.exitBar = this.barIndex;
        this.openTrade.exitTime = bar.timestamp;
        this.openTrade.pnl = realizedPnl;
        this.openTrade.commission += commission;
        this.openTrade.barsHeld = this.barIndex - this.openTrade.entryBar;
        this.openTrade.comment = order.comment;
        this.trades.push({ ...this.openTrade });
      }

      this.recordExecution({
        id: order.id,
        action: 'exit',
        orderType: order.type,
        tradeDirection,
        side: tradeDirection === 'long' ? 'sell' : 'buy',
        qty: closeQty,
        price: adjustedPrice,
        time: bar.timestamp,
        barIndex: this.barIndex,
        comment: order.comment,
        commission,
        pnl: realizedPnl,
        tradeId: this.openTrade?.id || null,
      });

      if (this.openTrade) {
        this.openTrade = null;
      }

      if (closeQty >= Math.abs(this.position)) {
        this.position = 0;
        this.avgEntryPrice = 0;
      } else {
        this.position = this.position > 0
          ? this.position - closeQty
          : this.position + closeQty;
      }
    } else if (order.type === 'entry' || order.type === 'order') {
      const entryPrice = fillPrice + (order.dirSign > 0 ? slippage : -slippage);
      const commission = this.calcCommission(order.qty, entryPrice);

      this.cash -= entryPrice * order.qty * order.dirSign + commission;
      this.position += order.qty * order.dirSign;
      this.avgEntryPrice = entryPrice;

      this.openTrade = {
        id: order.id,
        direction: order.direction,
        entryPrice,
        entryBar: this.barIndex,
        entryTime: bar.timestamp,
        qty: order.qty,
        commission,
        pnl: 0,
        exitPrice: 0,
        exitBar: 0,
        exitTime: null,
        barsHeld: 0,
        comment: order.comment
      };

      this.recordExecution({
        id: order.id,
        action: 'entry',
        orderType: order.type,
        tradeDirection: order.direction,
        side: order.direction === 'long' ? 'buy' : 'sell',
        qty: order.qty,
        price: entryPrice,
        time: bar.timestamp,
        barIndex: this.barIndex,
        comment: order.comment,
        commission,
        pnl: null,
        tradeId: order.id,
      });
    }
  }

  calcCommission(qty, price) {
    if (this.commissionType === 'percent') {
      return price * qty * this.commission / 100;
    }
    return this.commission * qty;
  }

  getPerformance() {
    const trades = this.trades;
    if (trades.length === 0) {
      return {
        netProfit: 0, netProfitPercent: 0,
        grossProfit: 0, grossLoss: 0,
        totalTrades: 0, winningTrades: 0, losingTrades: 0,
        winRate: 0, profitFactor: 0,
        avgTrade: 0, avgWin: 0, avgLoss: 0,
        largestWin: 0, largestLoss: 0,
        maxDrawdown: 0, maxDrawdownPercent: 0,
        sharpeRatio: 0, sortinoRatio: 0,
        avgBarsInTrade: 0,
        longTrades: 0, shortTrades: 0,
        longWins: 0, shortWins: 0,
        maxConsecWins: 0, maxConsecLosses: 0,
        totalCommission: 0,
        equityCurve: this.equityCurve,
        drawdownCurve: this.drawdownCurve,
        trades: this.trades
      };
    }

    const wins = trades.filter(t => t.pnl > 0);
    const losses = trades.filter(t => t.pnl <= 0);
    const longs = trades.filter(t => t.direction === 'long');
    const shorts = trades.filter(t => t.direction === 'short');

    const netProfit = trades.reduce((s, t) => s + t.pnl, 0);
    const grossProfit = wins.reduce((s, t) => s + t.pnl, 0);
    const grossLoss = Math.abs(losses.reduce((s, t) => s + t.pnl, 0));
    const totalCommission = trades.reduce((s, t) => s + t.commission, 0);

    // Max drawdown
    let peak = this.initialCapital;
    let maxDD = 0;
    let maxDDPct = 0;
    let runningPnl = 0;
    for (const t of trades) {
      runningPnl += t.pnl;
      const equity = this.initialCapital + runningPnl;
      if (equity > peak) peak = equity;
      const dd = peak - equity;
      const ddPct = peak > 0 ? dd / peak * 100 : 0;
      if (dd > maxDD) maxDD = dd;
      if (ddPct > maxDDPct) maxDDPct = ddPct;
    }

    // Consecutive wins/losses
    let maxConsecWins = 0, maxConsecLosses = 0;
    let consecWins = 0, consecLosses = 0;
    for (const t of trades) {
      if (t.pnl > 0) { consecWins++; consecLosses = 0; }
      else { consecLosses++; consecWins = 0; }
      if (consecWins > maxConsecWins) maxConsecWins = consecWins;
      if (consecLosses > maxConsecLosses) maxConsecLosses = consecLosses;
    }

    // Sharpe & Sortino
    const returns = trades.map(t => t.pnl / this.initialCapital);
    const avgReturn = returns.reduce((s, r) => s + r, 0) / returns.length;
    const stdDev = Math.sqrt(returns.reduce((s, r) => s + Math.pow(r - avgReturn, 2), 0) / returns.length);
    const downDev = Math.sqrt(returns.filter(r => r < 0).reduce((s, r) => s + Math.pow(r, 2), 0) / returns.length);

    return {
      netProfit: round(netProfit, 2),
      netProfitPercent: round(netProfit / this.initialCapital * 100, 2),
      grossProfit: round(grossProfit, 2),
      grossLoss: round(grossLoss, 2),
      totalTrades: trades.length,
      winningTrades: wins.length,
      losingTrades: losses.length,
      winRate: round(wins.length / trades.length * 100, 2),
      profitFactor: grossLoss > 0 ? round(grossProfit / grossLoss, 2) : grossProfit > 0 ? Infinity : 0,
      avgTrade: round(netProfit / trades.length, 2),
      avgWin: wins.length > 0 ? round(grossProfit / wins.length, 2) : 0,
      avgLoss: losses.length > 0 ? round(grossLoss / losses.length, 2) : 0,
      largestWin: wins.length > 0 ? round(Math.max(...wins.map(t => t.pnl)), 2) : 0,
      largestLoss: losses.length > 0 ? round(Math.min(...losses.map(t => t.pnl)), 2) : 0,
      maxDrawdown: round(maxDD, 2),
      maxDrawdownPercent: round(maxDDPct, 2),
      sharpeRatio: stdDev > 0 ? round(avgReturn / stdDev * Math.sqrt(252), 2) : 0,
      sortinoRatio: downDev > 0 ? round(avgReturn / downDev * Math.sqrt(252), 2) : 0,
      avgBarsInTrade: round(trades.reduce((s, t) => s + t.barsHeld, 0) / trades.length, 1),
      longTrades: longs.length,
      shortTrades: shorts.length,
      longWins: longs.filter(t => t.pnl > 0).length,
      shortWins: shorts.filter(t => t.pnl > 0).length,
      maxConsecWins,
      maxConsecLosses,
      totalCommission: round(totalCommission, 2),
      equityCurve: this.equityCurve,
      drawdownCurve: this.drawdownCurve,
      trades: this.trades.map(t => ({
        ...t,
        pnl: round(t.pnl, 2),
        entryPrice: round(t.entryPrice, 5),
        exitPrice: round(t.exitPrice, 5),
        commission: round(t.commission, 2)
      }))
    };
  }

  getExecutions() {
    return this.executions.map(e => ({
      ...e,
      price: round(e.price, 5),
      commission: round(e.commission || 0, 2),
      pnl: e.pnl == null ? null : round(e.pnl, 2),
    }));
  }

  // Expose strategy properties to Pine
  getProperties() {
    return {
      'strategy.position_size': this.position,
      'strategy.position_avg_price': this.avgEntryPrice,
      'strategy.equity': this.equity,
      'strategy.initial_capital': this.initialCapital,
      'strategy.openprofit': this.position !== 0
        ? (this.barClose - this.avgEntryPrice) * this.position
        : 0,
      'strategy.netprofit': this.trades.reduce((s, t) => s + t.pnl, 0),
      'strategy.grossprofit': this.trades.filter(t => t.pnl > 0).reduce((s, t) => s + t.pnl, 0),
      'strategy.grossloss': this.trades.filter(t => t.pnl <= 0).reduce((s, t) => s + t.pnl, 0),
      'strategy.closedtrades': this.trades.length,
      'strategy.wintrades': this.trades.filter(t => t.pnl > 0).length,
      'strategy.losstrades': this.trades.filter(t => t.pnl <= 0).length
    };
  }

  setBarClose(price) {
    this.barClose = price;
  }

  recordExecution(execution) {
    this.executions.push(execution);
  }
}

function round(n, dec) {
  const factor = Math.pow(10, dec);
  return Math.round(n * factor) / factor;
}
