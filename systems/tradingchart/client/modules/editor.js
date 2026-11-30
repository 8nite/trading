/**
 * Editor Module — Code editor with Pine Script support
 * Uses a textarea with syntax highlighting as a lightweight alternative to Monaco
 */

import { apiFetch } from './api.js';

export class EditorModule {
  constructor(app) {
    this.app = app;
    this.currentScriptId = null;
    this.editor = null;
  }

  init() {
    this.container = document.getElementById('code-editor');
    this.nameInput = document.getElementById('script-name');

    // Create textarea editor
    this.textarea = document.createElement('textarea');
    this.textarea.className = 'code-textarea';
    this.textarea.spellcheck = false;
    this.textarea.value = this.getDefaultScript();
    this.container.appendChild(this.textarea);
    this.textarea.addEventListener('input', () => this.app.persistSession());
    this.nameInput.addEventListener('input', () => this.app.persistSession());

    // Tab key support
    this.textarea.addEventListener('keydown', (e) => {
      if (e.key === 'Tab') {
        e.preventDefault();
        const start = this.textarea.selectionStart;
        const end = this.textarea.selectionEnd;
        this.textarea.value = this.textarea.value.substring(0, start) + '    ' + this.textarea.value.substring(end);
        this.textarea.selectionStart = this.textarea.selectionEnd = start + 4;
      }
    });

    // Panel tabs
    const panelTabs = document.querySelectorAll('#editor-panel .panel-tab');
    panelTabs.forEach(tab => {
      tab.addEventListener('click', () => {
        panelTabs.forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        const tabName = tab.dataset.tab;
        document.getElementById('editor-tab-content').classList.toggle('hidden', tabName !== 'editor');
        document.getElementById('scripts-tab-content').classList.toggle('hidden', tabName !== 'scripts');
        if (tabName === 'scripts') this.loadScriptsList();
      });
    });

    // Buttons
    document.getElementById('btn-new-script').addEventListener('click', () => this.newScript());
    document.getElementById('btn-save-script').addEventListener('click', () => this.saveScript());
    document.getElementById('btn-run-script').addEventListener('click', () => this.app.runScript());

    // Toggle editor
    document.getElementById('btn-toggle-editor').addEventListener('click', () => {
      const panel = document.getElementById('editor-panel');
      panel.classList.toggle('hidden');
    });
  }

  getCode() {
    return this.textarea.value;
  }

  setCode(code) {
    this.textarea.value = code;
    this.app.persistSession();
  }

  getDefaultScript() {
    return `//@version=5
indicator("My Script", overlay=true)

// Simple Moving Average
length = input.int(20, title="SMA Length")
src = close

smaValue = ta.sma(src, length)
plot(smaValue, color=color.blue, linewidth=2, title="SMA")
`;
  }

  newScript() {
    this.currentScriptId = null;
    this.nameInput.value = 'Untitled Script';
    this.setCode(this.getDefaultScript());
    this.app.persistSession();
  }

  async saveScript() {
    const name = this.nameInput.value || 'Untitled Script';
    const code = this.getCode();

    try {
      let res;
      if (this.currentScriptId) {
        res = await apiFetch(`/api/scripts/${this.currentScriptId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, code })
        });
      } else {
        res = await apiFetch('/api/scripts', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, code })
        });
      }

      const result = await res.json();
      if (result._id) {
        this.currentScriptId = result._id;
        this.app.showToast('Script saved', 'success');
      }
    } catch (err) {
      this.app.showToast(`Save failed: ${err.message}`, 'error');
    }
  }

  async loadScript(id) {
    try {
      const res = await apiFetch(`/api/scripts/${id}`);
      const script = await res.json();
      this.currentScriptId = script._id;
      this.nameInput.value = script.name;
      this.setCode(script.code);
      this.app.persistSession();

      // Switch to editor tab
      document.querySelectorAll('#editor-panel .panel-tab').forEach(t => t.classList.remove('active'));
      document.querySelector('#editor-panel .panel-tab[data-tab="editor"]').classList.add('active');
      document.getElementById('editor-tab-content').classList.remove('hidden');
      document.getElementById('scripts-tab-content').classList.add('hidden');

      this.app.showToast(`Loaded: ${script.name}`, 'info');
    } catch (err) {
      this.app.showToast(`Load failed: ${err.message}`, 'error');
    }
  }

  async loadScriptsList() {
    const container = document.getElementById('scripts-list');
    try {
      const res = await apiFetch('/api/scripts');
      const scripts = await res.json();

      if (scripts.length === 0) {
        container.innerHTML = `
          <div class="empty-state">
            <p>No scripts saved yet. Create a new script in the editor.</p>
          </div>`;
        return;
      }

      container.innerHTML = scripts.map(s => `
        <div class="script-item" data-id="${s._id}">
          <div class="script-info">
            <span class="script-title">${s.name}</span>
            <span class="script-type">${s.type || 'indicator'}</span>
          </div>
          <div class="script-actions">
            <button class="delete-btn" data-id="${s._id}" title="Delete">✕</button>
          </div>
        </div>
      `).join('');

      // Click handlers
      container.querySelectorAll('.script-item').forEach(item => {
        item.addEventListener('click', (e) => {
          if (e.target.classList.contains('delete-btn')) return;
          this.loadScript(item.dataset.id);
        });
      });

      container.querySelectorAll('.delete-btn').forEach(btn => {
        btn.addEventListener('click', async (e) => {
          e.stopPropagation();
          if (confirm('Delete this script?')) {
            await apiFetch(`/api/scripts/${btn.dataset.id}`, { method: 'DELETE' });
            this.loadScriptsList();
          }
        });
      });
    } catch (err) {
      container.innerHTML = `<div class="empty-state"><p>Failed to load scripts</p></div>`;
    }
  }
}
