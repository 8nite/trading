/**
 * Toolbar Module — Instrument selection, timeframe switching, CSV import
 */

import { apiFetch } from './api.js';

export class ToolbarModule {
  constructor(app) {
    this.app = app;
  }

  init() {
    // Instrument select
    this.instrumentSelect = document.getElementById('instrument-select');
    this.dateFromInput = document.getElementById('date-from');
    this.dateToInput = document.getElementById('date-to');
    this.applyRangeButton = document.getElementById('btn-apply-range');
    this.clearRangeButton = document.getElementById('btn-clear-range');

    this.instrumentSelect.addEventListener('change', () => {
      const instrument = this.instrumentSelect.value;
      if (instrument) {
        this.app.loadData(instrument, this.app.currentTimeframe);
      }
    });

    // Timeframe buttons
    const tfBar = document.getElementById('timeframe-bar');
    tfBar.addEventListener('click', (e) => {
      const btn = e.target.closest('.tf-btn');
      if (!btn) return;
      tfBar.querySelectorAll('.tf-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const tf = btn.dataset.tf;
      if (this.app.currentInstrument) {
        this.app.loadData(this.app.currentInstrument, tf);
      } else {
        this.app.currentTimeframe = tf;
        this.app.persistSession();
      }
    });

    this.applyRangeButton.addEventListener('click', () => this.applyDateRange());
    this.clearRangeButton.addEventListener('click', () => this.clearDateRange());
    for (const input of [this.dateFromInput, this.dateToInput]) {
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          this.applyDateRange();
        }
      });
    }

    // Import button & modal
    document.getElementById('btn-import').addEventListener('click', () => this.showImportModal());
    document.getElementById('btn-cancel-import').addEventListener('click', () => this.hideImportModal());
    document.getElementById('btn-confirm-import').addEventListener('click', () => this.doImport());

    // File drop zone
    const dropZone = document.getElementById('file-drop-zone');
    const fileInput = document.getElementById('import-file');

    dropZone.addEventListener('click', () => fileInput.click());
    dropZone.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('drag-over'); });
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
    dropZone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropZone.classList.remove('drag-over');
      if (e.dataTransfer.files.length > 0) {
        fileInput.files = e.dataTransfer.files;
        document.getElementById('file-name').textContent = e.dataTransfer.files[0].name;
      }
    });

    fileInput.addEventListener('change', () => {
      if (fileInput.files.length > 0) {
        document.getElementById('file-name').textContent = fileInput.files[0].name;
      }
    });

    // Modal backdrop close
    document.querySelector('#import-modal .modal-backdrop').addEventListener('click', () => this.hideImportModal());

    setInterval(() => {
      this.loadInstruments({ preserveSelection: true, silent: true });
    }, 15000);
  }

  async loadInstruments(options = {}) {
    const { preserveSelection = false, silent = false, preferredSelection = null } = options;

    try {
      const res = await apiFetch('/api/ohlc');
      const instruments = await res.json();
      const selectedInstrument = preserveSelection
        ? (this.instrumentSelect.value || this.app.currentInstrument)
        : (preferredSelection || this.app.currentInstrument);

      this.instrumentSelect.innerHTML = '<option value="">Select Instrument</option>';
      for (const inst of instruments) {
        const opt = document.createElement('option');
        opt.value = inst.symbol;
        opt.textContent = inst.symbol;
        this.instrumentSelect.appendChild(opt);
      }

      if (selectedInstrument && instruments.some(inst => inst.symbol === selectedInstrument)) {
        this.instrumentSelect.value = selectedInstrument;
        if (!preserveSelection) {
          await this.app.loadData(selectedInstrument, this.app.currentTimeframe, this.getDateRange());
        }
        return;
      }

      if (instruments.length > 0 && !this.app.currentInstrument) {
        this.instrumentSelect.value = instruments[0].symbol;
        await this.app.loadData(instruments[0].symbol, '1m');
      }
    } catch (err) {
      if (!silent) {
        console.error('Failed to load instruments:', err);
      }
    }
  }

  getDateRange() {
    return {
      from: this.toIsoString(this.dateFromInput.value),
      to: this.toIsoString(this.dateToInput.value),
    };
  }

  setDateRange(range = {}) {
    this.dateFromInput.value = range.from ? this.toDatetimeLocal(range.from) : '';
    this.dateToInput.value = range.to ? this.toDatetimeLocal(range.to) : '';
  }

  setActiveTimeframe(timeframe) {
    const tfBar = document.getElementById('timeframe-bar');
    tfBar.querySelectorAll('.tf-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tf === timeframe);
    });
  }

  applyDateRange() {
    const range = this.getDateRange();
    if (range.from && range.to && new Date(range.from) > new Date(range.to)) {
      this.app.showToast('From datetime must be before To datetime', 'error');
      return;
    }

    if (this.app.currentInstrument) {
      this.app.loadData(this.app.currentInstrument, this.app.currentTimeframe, range);
    }
  }

  clearDateRange() {
    this.dateFromInput.value = '';
    this.dateToInput.value = '';

    if (this.app.currentInstrument) {
      this.app.loadData(this.app.currentInstrument, this.app.currentTimeframe, { from: null, to: null });
    }
  }

  showImportModal() {
    document.getElementById('import-modal').classList.remove('hidden');
    document.getElementById('import-instrument').value = '';
    document.getElementById('import-file').value = '';
    document.getElementById('file-name').textContent = '';
    document.getElementById('import-progress').classList.add('hidden');
  }

  hideImportModal() {
    document.getElementById('import-modal').classList.add('hidden');
  }

  async doImport() {
    const instrument = document.getElementById('import-instrument').value.trim();
    const fileInput = document.getElementById('import-file');

    if (!fileInput.files.length) {
      this.app.showToast('Please select a CSV file', 'error');
      return;
    }

    const progressEl = document.getElementById('import-progress');
    progressEl.classList.remove('hidden');
    const progressFill = progressEl.querySelector('.progress-fill');
    const progressText = progressEl.querySelector('.progress-text');

    progressFill.style.width = '30%';
    progressText.textContent = 'Uploading...';

    try {
      const formData = new FormData();
      formData.append('file', fileInput.files[0]);
      if (instrument) {
        formData.append('instrument', instrument);
      }

      progressFill.style.width = '60%';
      progressText.textContent = 'Processing...';

      const res = await apiFetch('/api/ohlc/import', {
        method: 'POST',
        body: formData
      });

      const result = await res.json();

      if (result.success) {
        progressFill.style.width = '100%';
        progressText.textContent = `Done! ${result.totalRecords} bars imported.`;

        this.app.showToast(`Imported ${result.totalRecords} bars for ${result.instrument}`, 'success');

        // Refresh instruments and load the imported one
        await this.loadInstruments();
        this.instrumentSelect.value = result.instrument;
        this.app.loadData(result.instrument, this.app.currentTimeframe);

        setTimeout(() => this.hideImportModal(), 1500);
      } else {
        progressText.textContent = `Error: ${result.error}`;
        this.app.showToast(result.error, 'error');
      }
    } catch (err) {
      progressText.textContent = `Error: ${err.message}`;
      this.app.showToast(`Import failed: ${err.message}`, 'error');
    }
  }

  toIsoString(value) {
    if (!value) return null;
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date.toISOString();
  }

  toDatetimeLocal(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
}
