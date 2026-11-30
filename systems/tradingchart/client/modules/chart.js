/**
 * Chart Module — Lightweight Charts integration
 */

import { createChart, ColorType, LineStyle, CrosshairMode, CandlestickSeries, LineSeries, HistogramSeries, createSeriesMarkers } from 'lightweight-charts';

export class ChartModule {
  constructor(app) {
    this.app = app;
    this.chart = null;
    this.mainSeries = null;
    this.overlaySeries = [];
    this.pricelines = [];
    this.markersPlugin = null;
    this.scriptMarkers = [];
    this.executionMarkers = [];
    this.executionMarkerMap = new Map();
  }

  init() {
    const container = document.getElementById('chart');
    this.chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: '#131722' },
        textColor: '#d1d4dc',
        fontFamily: "'Inter', sans-serif",
        fontSize: 12,
      },
      grid: {
        vertLines: { color: 'rgba(42, 46, 57, 0.6)' },
        horzLines: { color: 'rgba(42, 46, 57, 0.6)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(42, 46, 57, 0.8)', width: 1, style: LineStyle.Dashed },
        horzLine: { color: 'rgba(42, 46, 57, 0.8)', width: 1, style: LineStyle.Dashed },
      },
      rightPriceScale: {
        borderColor: '#2a2e39',
        scaleMargins: { top: 0.1, bottom: 0.1 },
      },
      timeScale: {
        borderColor: '#2a2e39',
        timeVisible: true,
        secondsVisible: false,
      },
      watermark: {
        visible: true,
        fontSize: 48,
        horzAlign: 'center',
        vertAlign: 'center',
        color: 'rgba(42, 46, 57, 0.5)',
        text: 'TradingChart',
      },
    });

    this.mainSeries = this.chart.addSeries(CandlestickSeries, {
      upColor: '#26a69a',
      downColor: '#ef5350',
      borderUpColor: '#26a69a',
      borderDownColor: '#ef5350',
      wickUpColor: '#26a69a',
      wickDownColor: '#ef5350',
    });

    // Responsive resize
    const resizeObserver = new ResizeObserver(entries => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect;
        this.chart.applyOptions({ width, height });
      }
    });
    resizeObserver.observe(container);

    this.chart.subscribeClick((param) => {
      this.handleChartClick(param);
    });

    // Expose to window for JS injection
    window.tc = window.tc || {};
    window.tc.chart = this.chart;
    window.tc.mainSeries = this.mainSeries;
  }

  setData(bars) {
    const data = bars.map(b => ({
      time: this.toChartTime(b.timestamp),
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
    }));

    // Deduplicate by time
    const seen = new Set();
    const unique = data.filter(d => {
      const key = d.time;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });

    unique.sort((a, b) => a.time - b.time);
    this.mainSeries.setData(unique);

    // Update watermark
    if (this.app.currentInstrument) {
      this.chart.applyOptions({
        watermark: { text: this.app.currentInstrument }
      });
    }

    // Fit content
    this.chart.timeScale().fitContent();

    // Expose data for JS injection
    window.tc.data = bars;
  }

  getVisibleTimeRange() {
    if (!this.chart || this.app.ohlcData.length === 0) return null;

    const loadedRange = this.getLoadedTimeRange();
    const visibleRange = this.chart.timeScale().getVisibleRange();

    if (!visibleRange?.from || !visibleRange?.to) {
      return loadedRange;
    }

    const fromSec = this.normalizeChartTime(visibleRange.from);
    const toSec = this.normalizeChartTime(visibleRange.to);

    if (fromSec === null || toSec === null) {
      return loadedRange;
    }

    const clampedFrom = Math.max(loadedRange.fromSec, Math.floor(fromSec));
    const clampedTo = Math.min(loadedRange.toSec, Math.ceil(toSec));

    if (clampedFrom > clampedTo) {
      return loadedRange;
    }

    return {
      from: new Date(clampedFrom * 1000).toISOString(),
      to: new Date(clampedTo * 1000).toISOString(),
      fromSec: clampedFrom,
      toSec: clampedTo,
    };
  }

  clearOverlays() {
    for (const s of this.overlaySeries) {
      try { this.chart.removeSeries(s); } catch (e) {}
    }
    this.overlaySeries = [];

    for (const pl of this.pricelines) {
      try { this.mainSeries.removePriceLine(pl); } catch (e) {}
    }
    this.pricelines = [];

    // Clear markers
    if (this.markersPlugin) {
      this.markersPlugin.setMarkers([]);
      this.markersPlugin = null;
    }
    this.scriptMarkers = [];
    this.executionMarkers = [];
    this.executionMarkerMap.clear();
  }

  addPlotSeries(name, plotData) {
    const { values, options } = plotData;
    const color = this.resolveColor(options.color);

    // Filter valid values
    const data = values
      .filter(v => v.value !== null && v.value !== undefined && !isNaN(v.value))
      .map(v => ({
        time: this.toChartTime(v.time),
        value: v.value
      }));

    // Deduplicate
    const seen = new Set();
    const unique = data.filter(d => {
      if (seen.has(d.time)) return false;
      seen.add(d.time);
      return true;
    });
    unique.sort((a, b) => a.time - b.time);

    if (unique.length === 0) return;

    // Determine if it's an overlay (same price range) or separate pane
    const mainData = this.app.ohlcData;
    const avgMain = mainData.reduce((s, b) => s + b.close, 0) / mainData.length;
    const avgPlot = unique.reduce((s, v) => s + v.value, 0) / unique.length;
    const ratio = avgPlot / avgMain;

    let series;
    if (options.style === 'histogram') {
      series = this.chart.addSeries(HistogramSeries, {
        color,
        priceScaleId: ratio > 0.5 && ratio < 2 ? 'right' : name,
        priceFormat: { type: 'price', precision: 5, minMove: 0.00001 },
      });
    } else {
      series = this.chart.addSeries(LineSeries, {
        color,
        lineWidth: options.linewidth || 1,
        priceScaleId: ratio > 0.5 && ratio < 2 ? 'right' : name,
        priceFormat: { type: 'price', precision: 5, minMove: 0.00001 },
        lastValueVisible: false,
        crosshairMarkerVisible: true,
      });
    }

    series.setData(unique);
    this.overlaySeries.push(series);

    // Expose
    window.tc[name] = { series, data: unique };
  }

  addMarkers(markers) {
    this.scriptMarkers = markers.map(m => {
      const time = this.toChartTime(m.time);
      let position = 'belowBar';
      let shape = 'arrowUp';
      let color = m.color || '#2196F3';

      if (m.location === 'abovebar') { position = 'aboveBar'; shape = 'arrowDown'; }
      if (m.style === 'shape_triangledown') shape = 'arrowDown';
      if (m.style === 'shape_circle') shape = 'circle';
      if (m.style === 'shape_square') shape = 'square';

      return {
        time,
        position,
        shape,
        color: this.resolveColor(color),
        text: m.text || '',
        size: 1,
      };
    });

    this.refreshMarkers();
  }

  addExecutionMarkers(executions) {
    this.executionMarkerMap.clear();
    this.executionMarkers = executions
      .map((execution, index) => this.mapExecutionMarker(execution, index))
      .filter(Boolean);

    this.refreshMarkers();
  }

  addDrawings(drawings) {
    for (const d of drawings) {
      if (d.type === 'hline') {
        const pl = this.mainSeries.createPriceLine({
          price: d.price,
          color: this.resolveColor(d.color),
          lineWidth: 1,
          lineStyle: d.linestyle === 'dashed' ? LineStyle.Dashed : LineStyle.Dotted,
          axisLabelVisible: true,
          title: d.title || '',
        });
        this.pricelines.push(pl);
      }
    }
  }

  refreshMarkers() {
    const markerData = [...this.scriptMarkers, ...this.executionMarkers]
      .sort((a, b) => a.time - b.time);

    if (markerData.length === 0) {
      if (this.markersPlugin) {
        this.markersPlugin.setMarkers([]);
      }
      return;
    }

    if (this.markersPlugin) {
      this.markersPlugin.setMarkers(markerData);
    } else {
      this.markersPlugin = createSeriesMarkers(this.mainSeries, markerData);
    }
  }

  mapExecutionMarker(execution, index) {
    if (!execution?.time || !execution?.action || !execution?.tradeDirection) {
      return null;
    }

    const isEntry = execution.action === 'entry';
    const isLong = execution.tradeDirection === 'long';
    const text = this.buildExecutionMarkerText(execution, isEntry, isLong);
    const markerId = `execution:${execution.tradeId || execution.id || 'unknown'}:${execution.action}:${execution.barIndex}:${index}`;

    this.executionMarkerMap.set(markerId, execution);

    return {
      id: markerId,
      time: this.toChartTime(execution.time),
      position: isEntry
        ? (isLong ? 'belowBar' : 'aboveBar')
        : (isLong ? 'aboveBar' : 'belowBar'),
      shape: isEntry ? (isLong ? 'arrowUp' : 'arrowDown') : 'circle',
      color: isEntry
        ? (isLong ? '#26a69a' : '#ef5350')
        : this.resolveExecutionExitColor(execution),
      text,
      size: 1,
    };
  }

  handleChartClick(param) {
    const markerId = param?.hoveredObjectId;
    if (!markerId || typeof markerId !== 'string') return;

    const execution = this.executionMarkerMap.get(markerId);
    if (!execution) return;

    this.app.focusTradeFromExecution(execution);
  }

  focusTrade(trade, timeframeMinutes = 1) {
    if (!this.chart || !trade?.entryTime) return;

    const entrySec = this.toChartTime(trade.entryTime);
    const exitSec = trade.exitTime ? this.toChartTime(trade.exitTime) : entrySec;
    const barsHeld = Math.max(trade.barsHeld || 0, 1);
    const paddingBars = Math.max(20, barsHeld * 3);
    const padSec = paddingBars * timeframeMinutes * 60;

    this.chart.timeScale().setVisibleRange({
      from: entrySec - padSec,
      to: exitSec + padSec,
    });
  }

  buildExecutionMarkerText(execution, isEntry, isLong) {
    const base = isEntry ? (isLong ? 'LE' : 'SE') : (isLong ? 'LX' : 'SX');
    if (!isEntry && typeof execution.pnl === 'number' && Number.isFinite(execution.pnl)) {
      const pnl = execution.pnl >= 0 ? `+${this.formatCompactNumber(execution.pnl)}` : this.formatCompactNumber(execution.pnl);
      return `${base} ${pnl}`;
    }
    return base;
  }

  resolveExecutionExitColor(execution) {
    if (typeof execution.pnl !== 'number' || !Number.isFinite(execution.pnl)) {
      return '#2196F3';
    }
    return execution.pnl >= 0 ? '#26a69a' : '#ef5350';
  }

  formatCompactNumber(value) {
    if (Math.abs(value) >= 1000) return value.toFixed(0);
    if (Math.abs(value) >= 100) return value.toFixed(1);
    if (Math.abs(value) >= 1) return value.toFixed(2);
    return value.toFixed(3);
  }

  toChartTime(timestamp) {
    const d = timestamp instanceof Date ? timestamp : new Date(timestamp);
    return Math.floor(d.getTime() / 1000);
  }

  getLoadedTimeRange() {
    const first = this.app.ohlcData[0];
    const last = this.app.ohlcData[this.app.ohlcData.length - 1];
    const fromSec = this.toChartTime(first.timestamp);
    const toSec = this.toChartTime(last.timestamp);

    return {
      from: new Date(fromSec * 1000).toISOString(),
      to: new Date(toSec * 1000).toISOString(),
      fromSec,
      toSec,
    };
  }

  normalizeChartTime(time) {
    if (typeof time === 'number') return time;
    if (typeof time === 'string') return Math.floor(new Date(time).getTime() / 1000);
    if (time && typeof time === 'object' && typeof time.timestamp === 'number') return time.timestamp;
    return null;
  }

  resolveColor(color) {
    if (!color) return '#2196F3';
    if (typeof color === 'object') return color.color || '#2196F3';
    return color;
  }
}
