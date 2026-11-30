/**
 * TradingChart — Main Application Entry Point
 */

import { ChartModule } from './modules/chart.js';
import { EditorModule } from './modules/editor.js';
import { ReportModule } from './modules/report.js';
import { ConsoleModule } from './modules/console.js';
import { ToolbarModule } from './modules/toolbar.js';
import { JSInjection } from './modules/js-injection.js';
import { apiFetch, API_TIMEOUTS } from './modules/api.js';

const SESSION_STORAGE_KEY = 'tradingchart:session';
const AUTO_REFRESH_MS = 60000;

class App {
  constructor() {
    this.currentInstrument = null;
    this.currentTimeframe = '1m';
    this.currentScript = null;
    this.currentScriptId = null;
    this.ohlcData = [];
    this.currentDateRange = { from: null, to: null };
    this.activeLoadRequestId = 0;
    this.autoRefreshTimer = null;
  }

  async init() {
    // Initialize modules
    this.chart = new ChartModule(this);
    this.editor = new EditorModule(this);
    this.report = new ReportModule(this);
    this.console = new ConsoleModule(this);
    this.toolbar = new ToolbarModule(this);
    this.jsInjection = new JSInjection(this);

    this.chart.init();
    this.editor.init();
    this.report.init();
    this.console.init();
    this.toolbar.init();
    this.jsInjection.init();
    this.restoreSession();
    this.toolbar.setActiveTimeframe(this.currentTimeframe);
    this.toolbar.setDateRange(this.currentDateRange);
    this.bootstrapSession();
    this.startAutoRefresh();

    // Keyboard shortcuts
    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        this.runScript();
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 's') {
        e.preventDefault();
        this.editor.saveScript();
      }
    });

    this.showToast('TradingChart ready', 'info');
  }

  async loadData(instrument, timeframe, dateRange = this.toolbar?.getDateRange(), options = {}) {
    if (!instrument) return;
    const { silent = false } = options;
    const requestId = ++this.activeLoadRequestId;

    this.currentInstrument = instrument;
    this.currentTimeframe = timeframe || this.currentTimeframe;
    this.currentDateRange = dateRange || { from: null, to: null };
    this.toolbar?.setActiveTimeframe(this.currentTimeframe);
    this.toolbar?.setDateRange(this.currentDateRange);
    this.persistSession();

    try {
      const params = new URLSearchParams({ timeframe: this.currentTimeframe });
      if (this.currentDateRange.from) params.set('from', this.currentDateRange.from);
      if (this.currentDateRange.to) params.set('to', this.currentDateRange.to);
      params.set('limit', String(this.getLoadLimit(this.currentTimeframe, this.currentDateRange)));

      const res = await apiFetch(`/api/ohlc/${instrument}?${params.toString()}`);
      const json = await res.json();
      if (requestId !== this.activeLoadRequestId) return;

      if (json.data && json.data.length > 0) {
        this.ohlcData = json.data;
        this.chart.setData(json.data);
        const rangeLabel = this.currentDateRange.from || this.currentDateRange.to
          ? `, ${this.currentDateRange.from || 'start'} -> ${this.currentDateRange.to || 'end'}`
          : '';
        this.console.logData(`Loaded ${json.data.length} bars for ${instrument} (${this.currentTimeframe}${rangeLabel})`);

        // Auto-run script if one is loaded
        if (this.editor.getCode().trim()) {
          this.runScript();
        }
      } else {
        if (!silent) {
          this.showToast('No data found for this instrument', 'error');
        }
      }
    } catch (err) {
      if (requestId !== this.activeLoadRequestId) return;
      if (!silent) {
        this.showToast(`Failed to load data: ${err.message}`, 'error');
      } else {
        this.console?.log('error', `Auto-refresh failed: ${err.message}`);
      }
    }
  }

  async runScript() {
    const code = this.editor.getCode();
    if (!code.trim()) {
      this.showToast('No script to run', 'error');
      return;
    }
    if (!this.currentInstrument) {
      this.showToast('Please load an instrument first', 'error');
      return;
    }

    this.console.clear();
    this.console.log('info', 'Executing script...');

    try {
      const selectedRange = this.currentDateRange || { from: null, to: null };
      const visibleRange = (!selectedRange.from && !selectedRange.to)
        ? this.chart.getVisibleTimeRange()
        : null;
      const executionRange = {
        from: selectedRange.from || visibleRange?.from || null,
        to: selectedRange.to || visibleRange?.to || null,
      };

      const res = await apiFetch('/api/pine/execute', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        timeoutMs: API_TIMEOUTS.pineExecute,
        body: JSON.stringify({
          code,
          instrument: this.currentInstrument,
          timeframe: this.currentTimeframe,
          from: executionRange.from,
          to: executionRange.to,
        })
      });

      const result = await res.json();

      if (result.error) {
        this.console.log('error', result.error);
        this.showToast(`Script error: ${result.error}`, 'error');
        return;
      }

      // Apply results to chart
      this.chart.clearOverlays();

      // Add plot series
      if (result.plots) {
        for (const [name, plotData] of Object.entries(result.plots)) {
          this.chart.addPlotSeries(name, plotData);
        }
      }

      // Add markers
      if (result.markers && result.markers.length > 0) {
        this.chart.addMarkers(result.markers);
      }

      if (result.executions && result.executions.length > 0) {
        this.chart.addExecutionMarkers(result.executions);
      }

      // Add drawings
      if (result.drawings && result.drawings.length > 0) {
        this.chart.addDrawings(result.drawings);
      }

      // Show strategy report
      if (result.performance) {
        this.report.show(result.performance);
      } else {
        this.report.hide();
      }

      this.console.renderLogs(result.logs || [], result.logMeta);

      if (selectedRange.from || selectedRange.to) {
        this.console.log('info', `Date filter: ${executionRange.from || 'start'} -> ${executionRange.to || 'end'}`);
      } else if (visibleRange) {
        this.console.log('info', `Visible window: ${visibleRange.from} -> ${visibleRange.to}`);
      }
      this.console.log('info', `Script executed in ${result.executionTime} (${result.bars} bars)`);
      this.showToast('Script executed successfully', 'success');

      // Output data to console
      this.console.logData(
        `Script result: ${result.scriptType}, ${Object.keys(result.plots || {}).length} plots, ${(result.markers || []).length} script markers, ${(result.executions || []).length} executions`
      );

    } catch (err) {
      this.console.log('error', `Execution failed: ${err.message}`);
      this.showToast(`Script error: ${err.message}`, 'error');
    }
  }

  showToast(message, type = 'info') {
    const existing = document.querySelector('.toast');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;
    document.body.appendChild(toast);

    setTimeout(() => toast.remove(), 3000);
  }

  persistSession() {
    try {
      const payload = {
        instrument: this.currentInstrument,
        timeframe: this.currentTimeframe,
        dateRange: this.currentDateRange,
        scriptName: this.editor?.nameInput?.value || 'Untitled Script',
        code: this.editor?.getCode?.() || '',
      };
      localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(payload));
    } catch (err) {
      console.warn('Failed to persist session:', err);
    }
  }

  restoreSession() {
    try {
      const raw = localStorage.getItem(SESSION_STORAGE_KEY);
      if (!raw) return;

      const session = JSON.parse(raw);
      this.currentInstrument = session.instrument || null;
      this.currentTimeframe = session.timeframe || '1m';
      this.currentDateRange = session.dateRange || { from: null, to: null };

      if (session.scriptName && this.editor?.nameInput) {
        this.editor.nameInput.value = session.scriptName;
      }
      if (typeof session.code === 'string' && session.code.trim()) {
        this.editor.setCode(session.code);
      }
    } catch (err) {
      console.warn('Failed to restore session:', err);
    }
  }

  scheduleDeferredSessionLoad() {
    if (!this.currentInstrument) return;

    setTimeout(async () => {
      if (!this.currentInstrument || this.ohlcData.length > 0) return;
      await this.toolbar.loadInstruments({ preferredSelection: this.currentInstrument, silent: true });
      if (this.ohlcData.length === 0) {
        await this.loadData(this.currentInstrument, this.currentTimeframe, this.currentDateRange);
      }
    }, 300);
  }

  bootstrapSession() {
    setTimeout(async () => {
      await this.toolbar.loadInstruments({ preferredSelection: this.currentInstrument });
      if (this.currentInstrument && this.ohlcData.length === 0) {
        await this.loadData(this.currentInstrument, this.currentTimeframe, this.currentDateRange);
      }
      this.scheduleDeferredSessionLoad();
    }, 0);
  }

  startAutoRefresh() {
    if (this.autoRefreshTimer) clearInterval(this.autoRefreshTimer);

    this.autoRefreshTimer = setInterval(() => {
      if (!this.currentInstrument || document.hidden) return;
      this.loadData(
        this.currentInstrument,
        this.currentTimeframe,
        this.currentDateRange,
        { silent: true }
      );
    }, AUTO_REFRESH_MS);
  }

  focusTradeFromExecution(execution) {
    if (!execution || !this.report) return;
    this.report.focusTradeByExecution(execution);
  }

  async focusChartOnTrade(trade) {
    if (!trade?.entryTime || !this.currentInstrument) return;

    const minutesPerBar = this.timeframeToMinutes(this.currentTimeframe);
    const barsHeld = Math.max(trade.barsHeld || 0, 1);
    const paddingBars = Math.max(20, barsHeld * 3);
    const padMs = paddingBars * minutesPerBar * 60 * 1000;

    const entryMs = new Date(trade.entryTime).getTime();
    const exitMs = new Date(trade.exitTime || trade.entryTime).getTime();
    const range = {
      from: new Date(entryMs - padMs).toISOString(),
      to: new Date(exitMs + padMs).toISOString(),
    };

    const loadedStartMs = this.ohlcData.length ? new Date(this.ohlcData[0].timestamp).getTime() : null;
    const loadedEndMs = this.ohlcData.length ? new Date(this.ohlcData[this.ohlcData.length - 1].timestamp).getTime() : null;
    const needsReload = !loadedStartMs || !loadedEndMs || entryMs < loadedStartMs || exitMs > loadedEndMs;

    if (needsReload) {
      if (this.toolbar?.dateFromInput) this.toolbar.dateFromInput.value = this.toDatetimeLocal(range.from);
      if (this.toolbar?.dateToInput) this.toolbar.dateToInput.value = this.toDatetimeLocal(range.to);
      await this.loadData(this.currentInstrument, this.currentTimeframe, range);
    }

    this.chart.focusTrade(trade, minutesPerBar);
  }

  getLoadLimit(timeframe, dateRange) {
    if (!dateRange?.from || !dateRange?.to) {
      return 10000;
    }

    const fromMs = new Date(dateRange.from).getTime();
    const toMs = new Date(dateRange.to).getTime();
    if (Number.isNaN(fromMs) || Number.isNaN(toMs) || toMs <= fromMs) {
      return 10000;
    }

    const minutesPerBar = this.timeframeToMinutes(timeframe);
    const estimatedBars = Math.ceil((toMs - fromMs) / (minutesPerBar * 60 * 1000)) + 2;
    return Math.min(Math.max(estimatedBars, 1000), 1000000);
  }

  timeframeToMinutes(timeframe) {
    const lookup = {
      '1m': 1,
      '5m': 5,
      '15m': 15,
      '30m': 30,
      '1h': 60,
      '4h': 240,
      '1d': 1440,
      '1w': 10080,
    };
    return lookup[timeframe] || 1;
  }

  toDatetimeLocal(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
}

// Boot
const app = new App();
window.app = app;
app.init();
