/**
 * Console Module — Logs, data output, and JS console
 */

const MAX_RENDERED_LOG_ENTRIES = 300;

export class ConsoleModule {
  constructor(app) {
    this.app = app;
    this.logCount = 0;
  }

  init() {
    this.logsContainer = document.getElementById('console-logs');
    this.dataContainer = document.getElementById('console-data');
    this.jsContainer = document.getElementById('console-js');
    this.jsOutput = document.getElementById('js-output');
    this.jsInput = document.getElementById('js-input');
    this.countEl = document.getElementById('console-count');

    // Toggle console
    document.getElementById('btn-toggle-console').addEventListener('click', () => {
      document.getElementById('console-panel').classList.toggle('hidden');
    });

    // Clear button
    document.getElementById('btn-clear-console').addEventListener('click', () => this.clear());

    // Console tab switching
    const tabs = document.querySelectorAll('#console-panel .panel-tab');
    tabs.forEach(tab => {
      tab.addEventListener('click', () => {
        tabs.forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        const name = tab.dataset.tab;
        this.logsContainer.classList.toggle('hidden', name !== 'logs');
        this.dataContainer.classList.toggle('hidden', name !== 'data');
        this.jsContainer.classList.toggle('hidden', name !== 'js');
      });
    });

    // JS input
    this.jsInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        this.executeJS(this.jsInput.value);
        this.jsInput.value = '';
      }
    });
  }

  log(level, message, barIndex) {
    this.logCount++;
    this.countEl.textContent = this.logCount;

    this.logsContainer.appendChild(this.createLogEntry(level, message, barIndex));
    while (this.logsContainer.childElementCount > MAX_RENDERED_LOG_ENTRIES) {
      this.logsContainer.firstElementChild?.remove();
    }
    this.logsContainer.scrollTop = this.logsContainer.scrollHeight;

    // Show console if it's hidden and there's an error
    if (level === 'error') {
      document.getElementById('console-panel').classList.remove('hidden');
    }
  }

  renderLogs(logs = [], meta = null) {
    const visibleLogs = logs.length > MAX_RENDERED_LOG_ENTRIES
      ? logs.slice(-MAX_RENDERED_LOG_ENTRIES)
      : logs;
    const hiddenClientLogs = Math.max(0, logs.length - visibleLogs.length);
    const fragment = document.createDocumentFragment();

    this.logsContainer.innerHTML = '';

    if (meta?.truncated) {
      fragment.appendChild(this.createLogEntry(
        'warning',
        `Showing ${meta.kept} of ${meta.total} script logs. Narrow the date range or disable debug logs for full detail.`
      ));
    }

    if (hiddenClientLogs > 0) {
      fragment.appendChild(this.createLogEntry(
        'warning',
        `Browser console is rendering only the latest ${visibleLogs.length} returned logs.`
      ));
    }

    for (const log of visibleLogs) {
      fragment.appendChild(this.createLogEntry(log.level, log.message, log.barIndex));
    }

    this.logsContainer.appendChild(fragment);
    this.logsContainer.scrollTop = this.logsContainer.scrollHeight;
    this.logCount = meta?.total ?? logs.length;
    this.countEl.textContent = String(this.logCount);

    if (visibleLogs.some((log) => log.level === 'error')) {
      document.getElementById('console-panel').classList.remove('hidden');
    }
  }

  logData(message) {
    const entry = document.createElement('div');
    entry.className = 'log-entry';
    entry.innerHTML = `
      <span class="log-time">${new Date().toLocaleTimeString()}</span>
      <span class="log-level info">DATA</span>
      <span class="log-message">${this.escapeHtml(String(message))}</span>
    `;
    this.dataContainer.appendChild(entry);
  }

  clear() {
    this.logsContainer.innerHTML = '';
    this.dataContainer.innerHTML = '';
    this.jsOutput.innerHTML = '';
    this.logCount = 0;
    this.countEl.textContent = '0';
  }

  executeJS(code) {
    // Show input
    const inputLine = document.createElement('div');
    inputLine.className = 'js-result input';
    inputLine.textContent = `> ${code}`;
    this.jsOutput.appendChild(inputLine);

    try {
      // Execute in context with tc access
      const result = new Function('tc', `return ${code}`)(window.tc);
      const resultLine = document.createElement('div');
      resultLine.className = 'js-result output';
      resultLine.textContent = this.formatResult(result);
      this.jsOutput.appendChild(resultLine);
    } catch (err) {
      try {
        // Try as statement
        new Function('tc', code)(window.tc);
        const resultLine = document.createElement('div');
        resultLine.className = 'js-result output';
        resultLine.textContent = 'undefined';
        this.jsOutput.appendChild(resultLine);
      } catch (err2) {
        const errorLine = document.createElement('div');
        errorLine.className = 'js-result error';
        errorLine.textContent = err2.message;
        this.jsOutput.appendChild(errorLine);
      }
    }

    this.jsOutput.scrollTop = this.jsOutput.scrollHeight;
  }

  formatResult(value) {
    if (value === undefined) return 'undefined';
    if (value === null) return 'null';
    if (typeof value === 'object') {
      try { return JSON.stringify(value, null, 2).slice(0, 500); }
      catch { return String(value); }
    }
    return String(value);
  }

  escapeHtml(text) {
    return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  createLogEntry(level, message, barIndex) {
    const entry = document.createElement('div');
    entry.className = 'log-entry';
    entry.innerHTML = `
      <span class="log-time">${barIndex !== undefined ? `#${barIndex}` : ''}</span>
      <span class="log-level ${level}">${level}</span>
      <span class="log-message">${this.escapeHtml(String(message))}</span>
    `;
    return entry;
  }
}
