/**
 * JS Injection Module — Exposes chart and data to window.tc namespace
 */

import { apiFetch, apiUrl, API_TIMEOUTS } from './api.js';

export class JSInjection {
  constructor(app) {
    this.app = app;
  }

  init() {
    // Setup global namespace
    window.tc = window.tc || {};

    // Expose app reference
    window.tc.app = this.app;

    // Helper functions
    window.tc.loadData = (instrument, timeframe, dateRange) => this.app.loadData(instrument, timeframe, dateRange);
    window.tc.run = () => this.app.runScript();
    window.tc.setCode = (code) => this.app.editor.setCode(code);
    window.tc.getCode = () => this.app.editor.getCode();
    window.tc.log = (...args) => this.app.console.log('info', args.join(' '));

    // Fetch OHLC data programmatically
    window.tc.fetchOHLC = async (instrument, timeframe = '1m', dateRange = {}) => {
      const params = new URLSearchParams({ timeframe });
      if (dateRange.from) params.set('from', dateRange.from);
      if (dateRange.to) params.set('to', dateRange.to);
      const res = await apiFetch(`/api/ohlc/${instrument}?${params.toString()}`);
      return await res.json();
    };

    // Execute Pine script programmatically
    window.tc.executePine = async (code, instrument, timeframe = '1m', dateRange = {}) => {
      const res = await apiFetch('/api/pine/execute', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        timeoutMs: API_TIMEOUTS.pineExecute,
        body: JSON.stringify({ code, instrument, timeframe, ...dateRange })
      });
      return await res.json();
    };

    // Import CSV programmatically
    window.tc.importCSV = async (csvContent, instrument) => {
      const blob = new Blob([csvContent], { type: 'text/csv' });
      const formData = new FormData();
      formData.append('file', blob, 'data.csv');
      formData.append('instrument', instrument);
      const res = await apiFetch('/api/ohlc/import', { method: 'POST', body: formData });
      return await res.json();
    };

    console.log('%c TradingChart JS API available at window.tc ', 'background: #2962ff; color: white; font-weight: bold; padding: 4px 8px; border-radius: 4px;');
    console.log(`API base: ${apiUrl('') || 'same-origin'}`);
    console.log('Available: tc.chart, tc.data, tc.loadData(), tc.run(), tc.setCode(), tc.getCode(), tc.fetchOHLC(), tc.executePine(), tc.importCSV()');
  }
}
