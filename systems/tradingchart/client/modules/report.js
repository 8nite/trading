/**
 * Report Module — Strategy performance display
 */

import { createChart, ColorType } from 'lightweight-charts';

export class ReportModule {
  constructor(app) {
    this.app = app;
    this.equityChart = null;
    this.performance = null;
    this.activeTab = 'overview';
    this.highlightedTradeIndex = null;
  }

  init() {
    // Tab switching
    this.tabs = Array.from(document.querySelectorAll('.strategy-tab'));
    this.tabs.forEach(tab => {
      tab.addEventListener('click', () => {
        this.setActiveTab(tab.dataset.tab);
      });
    });
  }

  show(performance) {
    this.performance = performance;
    this.highlightedTradeIndex = null;
    document.getElementById('strategy-tabs').classList.remove('hidden');
    document.getElementById('strategy-report').classList.remove('hidden');
    this.setActiveTab('overview');
  }

  hide() {
    document.getElementById('strategy-tabs').classList.add('hidden');
    document.getElementById('strategy-report').classList.add('hidden');
    this.performance = null;
    this.highlightedTradeIndex = null;
  }

  renderTab(tab) {
    const container = document.getElementById('strategy-report');
    if (!this.performance) return;
    this.activeTab = tab;

    switch (tab) {
      case 'overview': this.renderOverview(container); break;
      case 'trades': this.renderTrades(container); break;
      case 'equity': this.renderEquity(container); break;
    }
  }

  setActiveTab(tab) {
    if (!this.tabs) return;
    this.tabs.forEach(t => t.classList.toggle('active', t.dataset.tab === tab));
    this.renderTab(tab);
  }

  renderOverview(container) {
    const p = this.performance;
    container.innerHTML = `
      <div class="report-grid">
        <div class="report-card">
          <span class="label">Net Profit</span>
          <span class="value ${p.netProfit >= 0 ? 'positive' : 'negative'}">
            $${p.netProfit.toLocaleString()} (${p.netProfitPercent}%)
          </span>
        </div>
        <div class="report-card">
          <span class="label">Total Trades</span>
          <span class="value">${p.totalTrades}</span>
        </div>
        <div class="report-card">
          <span class="label">Win Rate</span>
          <span class="value ${p.winRate >= 50 ? 'positive' : 'negative'}">${p.winRate}%</span>
        </div>
        <div class="report-card">
          <span class="label">Profit Factor</span>
          <span class="value ${p.profitFactor >= 1 ? 'positive' : 'negative'}">${p.profitFactor}</span>
        </div>
        <div class="report-card">
          <span class="label">Max Drawdown</span>
          <span class="value negative">$${p.maxDrawdown.toLocaleString()} (${p.maxDrawdownPercent}%)</span>
        </div>
        <div class="report-card">
          <span class="label">Sharpe Ratio</span>
          <span class="value">${p.sharpeRatio}</span>
        </div>
        <div class="report-card">
          <span class="label">Gross Profit</span>
          <span class="value positive">$${p.grossProfit.toLocaleString()}</span>
        </div>
        <div class="report-card">
          <span class="label">Gross Loss</span>
          <span class="value negative">$${p.grossLoss.toLocaleString()}</span>
        </div>
        <div class="report-card">
          <span class="label">Avg Trade</span>
          <span class="value ${p.avgTrade >= 0 ? 'positive' : 'negative'}">$${p.avgTrade}</span>
        </div>
        <div class="report-card">
          <span class="label">Avg Win / Loss</span>
          <span class="value">$${p.avgWin} / $${p.avgLoss}</span>
        </div>
        <div class="report-card">
          <span class="label">Largest Win / Loss</span>
          <span class="value">$${p.largestWin} / $${p.largestLoss}</span>
        </div>
        <div class="report-card">
          <span class="label">Avg Bars in Trade</span>
          <span class="value">${p.avgBarsInTrade}</span>
        </div>
        <div class="report-card">
          <span class="label">Long / Short Wins</span>
          <span class="value">${p.longWins}/${p.longTrades} L, ${p.shortWins}/${p.shortTrades} S</span>
        </div>
        <div class="report-card">
          <span class="label">Max Consec Win/Loss</span>
          <span class="value">${p.maxConsecWins} / ${p.maxConsecLosses}</span>
        </div>
        <div class="report-card">
          <span class="label">Commission</span>
          <span class="value">$${p.totalCommission}</span>
        </div>
        <div class="report-card">
          <span class="label">Sortino Ratio</span>
          <span class="value">${p.sortinoRatio}</span>
        </div>
      </div>
    `;
  }

  renderTrades(container) {
    const trades = this.performance.trades || [];
    if (trades.length === 0) {
      container.innerHTML = '<div class="empty-state"><p>No trades</p></div>';
      return;
    }

    container.innerHTML = `
      <table class="trades-table">
        <thead>
          <tr>
            <th>#</th>
            <th>Direction</th>
            <th>Entry Price</th>
            <th>Exit Price</th>
            <th>Qty</th>
            <th>P&L</th>
            <th>Bars</th>
            <th>Comment</th>
          </tr>
        </thead>
        <tbody>
          ${trades.map((t, i) => `
            <tr class="${this.highlightedTradeIndex === i ? 'selected' : ''}" data-trade-index="${i}">
              <td>${i + 1}</td>
              <td style="color: ${t.direction === 'long' ? 'var(--green)' : 'var(--red)'}">${t.direction.toUpperCase()}</td>
              <td>${t.entryPrice}</td>
              <td>${t.exitPrice}</td>
              <td>${t.qty}</td>
              <td style="color: ${t.pnl >= 0 ? 'var(--green)' : 'var(--red)'}">$${t.pnl}</td>
              <td>${t.barsHeld}</td>
              <td>${t.comment || ''}</td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    `;

    container.querySelectorAll('tr[data-trade-index]').forEach((row) => {
      row.addEventListener('dblclick', () => {
        const tradeIndex = Number(row.dataset.tradeIndex);
        const trade = trades[tradeIndex];
        if (!trade) return;

        this.highlightedTradeIndex = tradeIndex;
        this.renderTrades(container);
        this.app.focusChartOnTrade(trade);
      });
    });
  }

  renderEquity(container) {
    const equityCurve = this.performance.equityCurve || [];
    if (equityCurve.length === 0) {
      container.innerHTML = '<div class="empty-state"><p>No equity data</p></div>';
      return;
    }

    container.innerHTML = '<div class="equity-chart-container" id="equity-chart"></div>';
    const chartContainer = document.getElementById('equity-chart');

    if (this.equityChart) {
      try { this.equityChart.remove(); } catch (e) {}
    }

    this.equityChart = createChart(chartContainer, {
      layout: {
        background: { type: ColorType.Solid, color: '#131722' },
        textColor: '#787b86',
        fontFamily: "'Inter', sans-serif",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(42, 46, 57, 0.4)' },
        horzLines: { color: 'rgba(42, 46, 57, 0.4)' },
      },
      rightPriceScale: { borderColor: '#2a2e39' },
      timeScale: { borderColor: '#2a2e39', timeVisible: true },
      width: chartContainer.clientWidth,
      height: 180,
    });

    const areaSeries = this.equityChart.addAreaSeries({
      lineColor: '#2962ff',
      topColor: 'rgba(41, 98, 255, 0.3)',
      bottomColor: 'rgba(41, 98, 255, 0.02)',
      lineWidth: 2,
    });

    const data = equityCurve
      .filter(e => e.value !== null && e.value !== undefined)
      .map(e => ({
        time: Math.floor(new Date(e.time).getTime() / 1000),
        value: e.value
      }));

    // Deduplicate
    const seen = new Set();
    const unique = data.filter(d => {
      if (seen.has(d.time)) return false;
      seen.add(d.time);
      return true;
    });
    unique.sort((a, b) => a.time - b.time);

    areaSeries.setData(unique);
    this.equityChart.timeScale().fitContent();
  }

  focusTradeByExecution(execution) {
    if (!this.performance?.trades?.length) return;

    const tradeIndex = this.performance.trades.findIndex((trade) => {
      if (trade.id !== execution.tradeId) return false;

      if (execution.action === 'entry') {
        return trade.entryBar === execution.barIndex || trade.entryTime === execution.time;
      }

      return trade.exitBar === execution.barIndex || trade.exitTime === execution.time;
    });

    if (tradeIndex === -1) return;

    this.highlightedTradeIndex = tradeIndex;
    this.setActiveTab('trades');

    requestAnimationFrame(() => {
      const row = document.querySelector(`tr[data-trade-index="${tradeIndex}"]`);
      if (!row) return;
      row.scrollIntoView({ block: 'center', behavior: 'smooth' });
    });
  }
}
