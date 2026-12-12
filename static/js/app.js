/* Handoff Runner — client */
'use strict';
/* -- restored shared helpers (from the pre-split A1 snapshot) ---------- */
const ICONS = {
  play: '<path d="M8 5.2v13.6L19 12z" fill="currentColor" stroke="none"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2.6" fill="currentColor" stroke="none"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  refresh: '<path d="M20 11.5a8 8 0 1 1-2.4-5.7"/><path d="M20 4v5.2h-5.2"/>',
  trash: '<path d="M4 7h16M9.5 7V5h5v2M18 7l-1 13H7L6 7"/><path d="M10 11v5M14 11v5"/>',
  grip: '<circle cx="9" cy="6" r="1.25" fill="currentColor" stroke="none"/><circle cx="15" cy="6" r="1.25" fill="currentColor" stroke="none"/><circle cx="9" cy="12" r="1.25" fill="currentColor" stroke="none"/><circle cx="15" cy="12" r="1.25" fill="currentColor" stroke="none"/><circle cx="9" cy="18" r="1.25" fill="currentColor" stroke="none"/><circle cx="15" cy="18" r="1.25" fill="currentColor" stroke="none"/>',
  eye: '<path d="M2.5 12S6 5.6 12 5.6 21.5 12 21.5 12 18 18.4 12 18.4 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  file: '<path d="M14 3H6.5A1.5 1.5 0 0 0 5 4.5v15A1.5 1.5 0 0 0 6.5 21h11a1.5 1.5 0 0 0 1.5-1.5V8z"/><path d="M14 3v5h5"/>',
  terminal: '<path d="m4 17 6-6-6-6"/><path d="M12 19h8"/>',
  spark: '<path d="M12 3.5l1.6 4.9 4.9 1.6-4.9 1.6L12 16.5l-1.6-4.9L5.5 10l4.9-1.6z"/><path d="M18.5 16.5l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/>',
  chip: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>',
  history: '<path d="M3 12a9 9 0 1 0 2.6-6.3"/><path d="M3 4.5V9h4.5"/><path d="M12 8v4.5l3 1.8"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.2 4.2"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 6.5"/>',
  alert: '<path d="M12 3.5 2.8 20h18.4z"/><path d="M12 9v5M12 17.2v.1"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 10.5v6M12 7.4v.1"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 4.1 1.9c-.9.7-1.6 1.2-1.6 2.6M12 17.3v.1"/>',
  monitor: '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.2 5.2l1.4 1.4M17.4 17.4l1.4 1.4M18.8 5.2l-1.4 1.4M6.6 17.4l-1.4 1.4"/>',
  download: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M4.5 19.5h15"/>',
  chevronRight: '<path d="m9 5 7 7-7 7"/>',
  chevronUp: '<path d="m6 15 6-6 6 6"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>',
  folder: '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4l2 2.2h9A1.5 1.5 0 0 1 21 8.7v9.8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  edit: '<path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17z"/><path d="m14.5 6.5 3 3"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.1M7 16.5h.1"/>',
  more: '<circle cx="5" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
};

const S = {
  files: [],
  runner: { state: 'idle', run: null, current_item_id: null, pending_approval: null, tasks: [], context: null },
  pendingReview: null,
  settings: {},
  modelProfiles: {},
  detected: [],
  llama: {},
  llamaLastLog: '',
  sandbox: { available: true },
  gpu: {},
  installer: {},
  installOptions: null,
  modelDownload: {},
  plugins: [],
  models: { source: '', sources: [], sourceSignature: '', loaded: false, query: '', sort: 'downloads', skip: 0, models: [], detail: null, loading: false, hasMore: false },
  version: '',
  paths: {},
  system: null,
  backups: null,
  history: [],
  historyLoaded: false,
  historyFilter: '',
  historyStatus: 'all',
  historyLimit: 100,
  queueFilter: '',
  stepsPreview: {},
  opencodeModels: [],
  opencodeAuth: [],
  opencodeTotal: 0,
  ggufModels: [],
  apiModels: [],
  perf: { summary: null, loaded: false, requestId: 0 },
  tab: 'queue',
  dragFilename: null,
  es: null,
  termLines: 0,
  termEntries: [],
  pendingLogs: [],
  logFrame: null,
  partialLines: new Map(),
  autoScrollPinned: true,
  unseenLines: 0,
  settingsPopulated: false,
  settingsDirty: false,
  savedFormValues: null,
  seenSnapshot: false,
  lastActiveItemId: null,
  modal: null,
  suppressAutoConfirm: false,
  importHighlights: new Set(),
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[character]));
}

function icon(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || '') + '</svg>';
}

function applyIcons(root = document) {
  $$('[data-icon]', root).forEach((element) => {
    if (element.querySelector('svg')) return;
    element.insertAdjacentHTML('afterbegin', icon(element.dataset.icon));
  });
}

function prefSet(key, value) {
  try { localStorage.setItem(key, value); } catch (error) { /* ignore */ }
}

function relativeTime(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  const seconds = (Date.now() - date.getTime()) / 1000;
  if (seconds < 45) return 'just now';
  if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + 'm ago';
  if (seconds < 86400) return Math.round(seconds / 3600) + 'h ago';
  if (seconds < 604800) return Math.round(seconds / 86400) + 'd ago';
  const options = { month: 'short', day: 'numeric' };
  if (date.getFullYear() !== new Date().getFullYear()) options.year = 'numeric';
  return date.toLocaleDateString(undefined, options);
}

function formatBytes(bytes) {
  const number = Number(bytes) || 0;
  if (number < 1024) return number + ' B';
  if (number < 1048576) return (number / 1024).toFixed(1) + ' KB';
  if (number < 1073741824) return (number / 1048576).toFixed(1) + ' MB';
  if (number < 1099511627776) return (number / 1073741824).toFixed(1) + ' GB';
  return (number / 1099511627776).toFixed(1) + ' TB';
}

function formatDuration(ms) {
  if (ms == null || Number.isNaN(ms)) return '—';
  const total = Math.max(0, Math.round(ms / 1000));
  if (total < 60) return total + 's';
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return minutes + 'm ' + (total % 60) + 's';
  return Math.floor(minutes / 60) + 'h ' + (minutes % 60) + 'm';
}

function clock(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

function runDate(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function durationOf(run) {
  if (!run || !run.started_at) return null;
  const start = new Date(run.started_at).getTime();
  const end = run.finished_at ? new Date(run.finished_at).getTime() : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, end - start);
}

function basename(path) {
  if (!path) return '';
  return String(path).split('/').pop();
}

function engineLabelFrom(value) {
  if (!value) return '—';
  if (value === 'preview') return 'Preview';
  if (value === 'opencode') return 'OpenCode';
  if (value === 'cli') return 'Custom CLI';
  if (value === 'local') return 'llama.cpp';
  if (value === 'api') return 'Local API';
  const plugin = (S.plugins || []).find((entry) => entry.kind === 'provider' && entry.id === value);
  if (plugin) return plugin.name;
  return value;
}

function runEngineLabel(run) {
  if (!run) return '—';
  if (run.engine) return engineLabelFrom(run.engine);
  const template = run.command_template || '';
  if (template.startsWith('OpenCode')) return 'OpenCode';
  if (template.startsWith('llama.cpp')) return 'llama.cpp';
  if (template.startsWith('Local API')) return 'Local API';
  return 'Custom CLI';
}

function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : Math.round((sorted[middle - 1] + sorted[middle]) / 2);
}

function statusLabel(status) {
  if (status === 'success') return 'Succeeded';
  if (status === 'failed') return 'Failed';
  if (status === 'cancelled') return 'Cancelled';
  if (status === 'skipped') return 'Skipped';
  return status;
}

/* -- toasts -------------------------------------------------------------- */
function toast(message, type = 'info', options = {}) {
  const root = $('#toastRoot');
  const element = document.createElement('div');
  element.className = 'toast toast-' + type;
  if (type === 'error') element.setAttribute('role', 'alert');
  element.innerHTML = icon(type === 'success' ? 'check' : type === 'error' ? 'alert' : 'info') +
    '<span class="toast-message"></span>' +
    (options.action ? '<button class="toast-action" type="button"></button>' : '');
  $('.toast-message', element).textContent = message;
  if (options.action) {
    const action = $('.toast-action', element);
    action.textContent = options.action.label;
    action.addEventListener('click', async () => {
      try { await options.action.onClick(); } catch (error) { toast(error.message, 'error'); }
      element.remove();
    });
  }
  root.append(element);
  while (root.children.length > 4) root.firstElementChild.remove();

  const duration = options.duration != null ? options.duration : (type === 'error' ? 8000 : 3800);
  let timer = null;
  const startTimer = () => {
    timer = setTimeout(() => {
      element.classList.add('is-leaving');
      setTimeout(() => element.remove(), 240);
    }, duration);
  };
  const stopTimer = () => { if (timer) clearTimeout(timer); timer = null; };
  element.addEventListener('mouseenter', stopTimer);
  element.addEventListener('mouseleave', startTimer);
  startTimer();
}

function setPending(button, pending, label) {
  if (!button) return;
  if (pending) {
    if (!button.dataset.originalHtml) button.dataset.originalHtml = button.innerHTML;
    button.disabled = true;
    if (label) button.textContent = label;
  } else {
    button.disabled = false;
    if (button.dataset.originalHtml) {
      button.innerHTML = button.dataset.originalHtml;
      delete button.dataset.originalHtml;
    }
  }
}

/* -- theme --------------------------------------------------------------- */
function systemPrefersDark() {
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

function applyTheme(mode, persist = true) {
  const themeMode = ['system', 'light', 'dark'].includes(mode) ? mode : 'system';
  const dark = themeMode === 'dark' || (themeMode === 'system' && systemPrefersDark());
  document.documentElement.dataset.themeMode = themeMode;
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  const meta = $('#themeColorMeta');
  if (meta) meta.setAttribute('content', dark ? '#000000' : '#f5f5f7');
  if (persist) prefSet('hr-theme', themeMode);
  renderThemeButton();
}

function renderThemeButton() {
  const mode = document.documentElement.dataset.themeMode || 'system';
  const dark = document.documentElement.dataset.theme === 'dark';
  const button = $('#themeBtn');
  if (!button) return;
  button.innerHTML = icon(mode === 'system' ? 'monitor' : dark ? 'sun' : 'moon');
  const label = 'Appearance: ' + (mode === 'system' ? 'System' : dark ? 'Dark' : 'Light') + '. Click to switch.';
  button.setAttribute('aria-label', label);
  button.title = label;
}

function cycleTheme() {
  const current = document.documentElement.dataset.themeMode || 'system';
  const next = current === 'system' ? 'light' : current === 'light' ? 'dark' : 'system';
  applyTheme(next);
  toast('Appearance: ' + (next === 'system' ? 'System' : next === 'light' ? 'Light' : 'Dark') + '.', 'info', { duration: 1800 });
}

/* -- tabs / navigation --------------------------------------------------- */
function setTab(tab, push = true) {
  const allowed = ['queue', 'runner', 'history', 'models', 'settings', 'performance'];
  if (!allowed.includes(tab)) tab = 'queue';
  if (tab === 'performance' && !(S.settings && S.settings.perf_enabled)) tab = 'queue';
  if (S.settingsDirty && S.tab === 'settings' && tab !== 'settings') {
    openDirtySettingsDialog(tab);
    return;
  }
  applyTab(tab, push);
}

function applyTab(tab, push = true) {
  const previousTab = S.tab;
  S.tab = tab;
  document.body.dataset.tab = tab;
  if (previousTab !== tab) {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }
  $$('.segmented-item').forEach((button) => {
    const active = button.dataset.tab === tab;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
    button.tabIndex = active ? 0 : -1;
  });
  $$('.tab-panel').forEach((panel) => {
    const active = panel.dataset.panel === tab;
    panel.classList.toggle('is-active', active);
    panel.setAttribute('aria-hidden', active ? 'false' : 'true');
  });
  if (push && location.hash !== '#' + tab) {
    window.history.pushState({ tab }, '', '#' + tab);
  } else if (!push && location.hash !== '#' + tab) {
    window.history.replaceState({ tab }, '', '#' + tab);
  }
  if (tab === 'history') {
    if (!S.historyLoaded) loadHistory();
    else renderHistory();
  }
  if (tab === 'settings') {
    populateSettings();
    loadOpenCodeModels(false);
    loadGgufModels(false);
    loadSystem();
    loadLlamaInstallOptions(false);
    renderApiMeta();
    renderLlamaInstaller();
    renderModelDownload(S.modelDownload);
  }
  if (tab === 'models') {
    loadModelsTab();
  }
  if (tab === 'performance') {
    loadPerformance();
  }
  if (tab === 'queue') refreshFilesQuiet();
  if (tab === 'runner') {
    requestAnimationFrame(() => {
      const terminal = $('#terminal');
      if (terminal && $('#autoScroll').checked && S.autoScrollPinned) {
        terminal.scrollTop = terminal.scrollHeight;
      }
    });
  }
  updateDocumentTitle();
}




const TERM_MAX = 4000;
const HISTORY_MAX = 500;
const IMPORT_FORMAT_PROMPT = `Reformat the document below as a markdown task list for Handoff Runner.
Use one top-level checkbox per task, with a short imperative title:

- [ ] Short task title
  Relevant detail, constraints, and verification steps.

Keep code fences and links intact. Do not nest checkboxes under checkboxes;
put shared context under a heading above the list. Return only the markdown.

--- DOCUMENT ---
<paste the document here>`;

function prefGet(key, fallback) {
  try {
    const value = localStorage.getItem(key);
    return value == null ? fallback : value;
  } catch (error) {
    return fallback;
  }
}

// prefSet is now handled by the theme module directly using localStorage

function shellQuote(value) {
  return "'" + String(value).replace(/'/g, "'\\''") + "'";
}

async function api(path, options = {}) {
  const config = { ...options };
  if (config.body && typeof config.body !== 'string') config.body = JSON.stringify(config.body);
  config.headers = { 'Content-Type': 'application/json', ...(config.headers || {}) };
  const response = await fetch(path, config);
  let data = {};
  try {
    data = await response.json();
  } catch (error) {
    data = {};
  }
  if (!response.ok) throw new Error(data.error || ('Request failed (' + response.status + ')'));
  return data;
}

/* -- formatting ---------------------------------------------------------- */
function relativeTime(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  const seconds = (Date.now() - date.getTime()) / 1000;
  if (seconds < 45) return 'just now';
  if (seconds < 3600) return Math.max(1, Math.round(seconds / 60)) + 'm ago';
  if (seconds < 86400) return Math.round(seconds / 3600) + 'h ago';
  if (seconds < 604800) return Math.round(seconds / 86400) + 'd ago';
  const options = { month: 'short', day: 'numeric' };
  if (date.getFullYear() !== new Date().getFullYear()) options.year = 'numeric';
  return date.toLocaleDateString(undefined, options);
}

function formatBytes(bytes) {
  const number = Number(bytes) || 0;
  if (number < 1024) return number + ' B';
  if (number < 1048576) return (number / 1024).toFixed(1) + ' KB';
  if (number < 1073741824) return (number / 1048576).toFixed(1) + ' MB';
  if (number < 1099511627776) return (number / 1073741824).toFixed(1) + ' GB';
  return (number / 1099511627776).toFixed(1) + ' TB';
}

function formatDuration(ms) {
  if (ms == null || Number.isNaN(ms)) return '—';
  const total = Math.max(0, Math.round(ms / 1000));
  if (total < 60) return total + 's';
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return minutes + 'm ' + (total % 60) + 's';
  return Math.floor(minutes / 60) + 'h ' + (minutes % 60) + 'm';
}

function clock(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

function runDate(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function durationOf(run) {
  if (!run || !run.started_at) return null;
  const start = new Date(run.started_at).getTime();
  const end = run.finished_at ? new Date(run.finished_at).getTime() : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, end - start);
}

function basename(path) {
  if (!path) return '';
  return String(path).split('/').pop();
}

function engineLabelFrom(value) {
  if (!value) return '—';
  if (value === 'preview') return 'Preview';
  if (value === 'opencode') return 'OpenCode';
  if (value === 'cli') return 'Custom CLI';
  if (value === 'local') return 'llama.cpp';
  if (value === 'api') return 'Local API';
  const plugin = (S.plugins || []).find((entry) => entry.kind === 'provider' && entry.id === value);
  if (plugin) return plugin.name;
  return value;
}

function runEngineLabel(run) {
  if (!run) return '—';
  if (run.engine) return engineLabelFrom(run.engine);
  const template = run.command_template || '';
  if (template.startsWith('OpenCode')) return 'OpenCode';
  if (template.startsWith('llama.cpp')) return 'llama.cpp';
  if (template.startsWith('Local API')) return 'Local API';
  return 'Custom CLI';
}

function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : Math.round((sorted[middle - 1] + sorted[middle]) / 2);
}

function statusLabel(status) {
  if (status === 'success') return 'Succeeded';
  if (status === 'failed') return 'Failed';
  if (status === 'cancelled') return 'Cancelled';
  if (status === 'skipped') return 'Skipped';
  return status;
}

// Toast function is now in ui/toast.js

function setPending(button, pending, label) {
  if (!button) return;
  if (pending) {
    if (!button.dataset.originalHtml) button.dataset.originalHtml = button.innerHTML;
    button.disabled = true;
    if (label) button.textContent = label;
  } else {
    button.disabled = false;
    if (button.dataset.originalHtml) {
      button.innerHTML = button.dataset.originalHtml;
      delete button.dataset.originalHtml;
    }
  }
}

// Theme functions are now in ui/theme.js

/* -- tabs / navigation --------------------------------------------------- */
// Tab functions are now in tabs.js

function bindTabKeyboard() {
  const tablist = $('.segmented');
  if (!tablist) return;
  tablist.addEventListener('keydown', (event) => {
    const tabs = $$('.segmented-item', tablist).filter((tab) => !tab.hidden);
    const index = tabs.indexOf(document.activeElement);
    if (index < 0) return;
    let next = null;
    if (event.key === 'ArrowRight') next = tabs[(index + 1) % tabs.length];
    else if (event.key === 'ArrowLeft') next = tabs[(index - 1 + tabs.length) % tabs.length];
    else if (event.key === 'Home') next = tabs[0];
    else if (event.key === 'End') next = tabs[tabs.length - 1];
    if (next) {
      event.preventDefault();
      next.focus();
      setTab(next.dataset.tab);
    }
  });
}

/* -- hero / engine ------------------------------------------------------- */
function currentItem(run) {
  if (!run || !run.items) return null;
  const running = run.items.filter((item) => item.status === 'running');
  return running.find((item) => item.parent_id) || running[0] || null;
}

function renderHero() {
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  const enabled = S.files.filter((file) => file.enabled).length;
  const count = S.files.length;
  const run = S.runner.run;

  if (running && run) {
    const item = currentItem(run);
    $('#heroEyebrow').textContent = 'Running · ' + (run.completed_items || 0) + ' of ' + run.total_items;
    $('#heroSub').textContent = item
      ? 'Streaming ' + item.filename + ' — every step is recorded in history.'
      : 'Preparing the queue. Live output appears under Runner.';
  } else if (run && S.runner.state === 'idle') {
    $('#heroEyebrow').textContent = run.status === 'success' ? 'Last run finished cleanly' : 'Last run ' + run.status;
    $('#heroSub').textContent = count
      ? enabled + ' of ' + count + ' handoff' + (count === 1 ? '' : 's') + ' enabled. Ready when you are.'
      : 'Add markdown handoffs to begin.';
  } else {
    $('#heroEyebrow').textContent = count
      ? count + ' handoff' + (count === 1 ? '' : 's') + ' in the queue'
      : 'Handoff Runner';
    $('#heroSub').textContent = count
      ? enabled + ' enabled · arrange the order, then hand them to your model.'
      : 'Add markdown handoffs, arrange the queue, and watch every run stream live.';
  }

  const runBtn = $('#globalRunBtn');
  const stopBtn = $('#globalStopBtn');
  const queueHero = $('#queueHero');
  if (queueHero) queueHero.classList.toggle('is-compact', Boolean(run));
  if (runBtn) {
    runBtn.hidden = running;
    runBtn.innerHTML = icon('play') + '<span>' + (enabled ? 'Run ' + enabled : 'Run') + '</span>';
    runBtn.disabled = running || enabled === 0;
    runBtn.title = enabled === 0 ? 'Enable at least one handoff first' : 'Run the enabled handoffs';
  }
  if (stopBtn) {
    stopBtn.hidden = !running;
    stopBtn.disabled = S.runner.state === 'stopping';
    stopBtn.innerHTML = icon('stop') + '<span>' + (S.runner.state === 'stopping' ? 'Stopping…' : 'Stop') + '</span>';
  }
  const dot = $('#navLiveDot');
  if (dot) dot.classList.toggle('is-live', running);
  updateDocumentTitle();
}

function renderEngineCard() {
  const engine = S.settings.engine || 'opencode';
  const dot = $('#engineDot');
  let name = 'OpenCode Go';
  let model = S.settings.opencode_model || 'Default OpenCode model';
  let hint = 'Paid Go models through your signed-in OpenCode account.';
  let dotClass = '';

  if (engine === 'preview') {
    name = 'Preview (cat)';
    model = 'No model · safe file preview';
    hint = 'Streams each markdown handoff without executing it.';
  } else if (engine === 'local') {
    name = 'llama.cpp';
    model = basename(S.settings.model_path) || 'No model selected';
    hint = 'Loaded locally and kept warm between runs.';
    const state = S.llama.state || 'stopped';
    dotClass = state === 'running' ? 'is-running'
      : state === 'loading' ? 'is-loading'
      : state === 'error' ? 'is-error' : '';
  } else if (engine === 'cli') {
    name = 'Custom CLI';
    model = S.settings.command_template || 'No command set';
    hint = 'Any command template you like.';
  } else if (engine === 'api') {
    name = 'Local API';
    model = S.settings.api_model || 'No model selected';
    hint = S.settings.api_base_url ? 'OpenAI-compatible server · ' + S.settings.api_base_url : 'Set a base URL in Settings.';
  } else {
    const descriptor = (S.plugins || []).find((plugin) => plugin.kind === 'provider' && plugin.id === engine);
    if (descriptor) {
      name = descriptor.name;
      model = 'Plugin provider · v' + (descriptor.version || '?');
      hint = descriptor.description || 'External provider plugin.';
    }
  }

  if (S.settings.plan_then_code) hint += ' Plan → code mode is on.';
  if (S.sandbox && S.sandbox.available === false && S.settings.sandbox_runs) {
    hint += ' Bubblewrap is not installed, so confinement is not enforced.';
  }
  $('#engineName').textContent = name;
  $('#engineModel').textContent = model;
  $('#engineModel').title = model;
  $('#engineHint').textContent = hint;
  dot.className = 'status-dot ' + dotClass;
}

/* -- queue --------------------------------------------------------------- */
function lastRunBadge(file) {
  const last = file.last_run;
  if (!last) return '';
  const status = last.status || 'unknown';
  const label = status === 'success' ? 'Ran' : status === 'failed' ? 'Failed' : status === 'cancelled' ? 'Stopped' : status;
  const when = last.finished_at ? relativeTime(last.finished_at) : '';
  return '<span class="queue-run-badge is-' + esc(status) + '" title="' + esc(statusLabel(status) + (when ? ' · ' + when : '')) + '">' +
    '<span class="run-badge-dot"></span>' + esc(label) + (when ? ' ' + esc(when) : '') + '</span>';
}

function queueMeta(file) {
  const bits = [
    file.title && file.title !== file.filename ? file.title : 'Markdown handoff',
    formatBytes(file.size),
    'edited ' + relativeTime(file.modified),
  ];
  return bits.join(' · ');
}

function defaultModelForEngine() {
  const s = S.settings || {};
  if (s.engine === 'api') return s.api_model || 'server default';
  if (s.engine === 'opencode') return s.opencode_model || 'default model';
  if (s.engine === 'local') return s.model_path || 'no model selected';
  if (s.engine === 'cli') return s.cli_model || 'engine default';
  return 'not configurable';
}

function modelSuggestions() {
  const enginesByValue = new Map();
  const add = (list, key, engine) => (list || []).forEach((entry) => {
    const value = typeof entry === 'string' ? entry : entry[key];
    if (!value) return;
    if (!enginesByValue.has(value)) enginesByValue.set(value, new Set());
    enginesByValue.get(value).add(engine);
  });
  if (S.settings.step_models_all_engines) {
    add(S.opencodeModels, 'id', 'opencode');
    add(S.apiModels, 'id', 'api');
    add(S.ggufModels, 'path', 'local');
  } else if (S.settings.engine === 'opencode') add(S.opencodeModels, 'id', 'opencode');
  else if (S.settings.engine === 'api') add(S.apiModels, 'id', 'api');
  else if (S.settings.engine === 'local') add(S.ggufModels, 'path', 'local');
  const current = S.settings.engine;
  return Array.from(enginesByValue, ([value, engines]) => {
    // A model that belongs to the running engine needs no restriction. A
    // model unique to another engine is tagged so it is never misapplied;
    // an ambiguous name (several engines) stays permissive.
    let engine = '';
    if (!engines.has(current) && engines.size === 1) engine = Array.from(engines)[0];
    return { value, engine };
  }).sort((a, b) => a.value.localeCompare(b.value));
}

function modelOptionsHtml() {
  return modelSuggestions()
    .map((entry) => '<option value="' + esc(entry.value) + '" data-engine="' + esc(entry.engine) + '"></option>')
    .join('');
}

function engineForModel(value) {
  const match = modelSuggestions().find((entry) => entry.value === value);
  return match ? match.engine : '';
}

function modelIgnoredBadge(engine) {
  if (!engine || !S.settings.engine || engine === S.settings.engine) return '';
  return '<span class="badge" title="This override is saved for another engine and will be ignored">' +
    'ignored · ' + esc(engine) + '</span>';
}

function shortModel(value) {
  const text = String(value || '');
  const segment = text.split(/[\\/]/).pop() || text;
  return segment.length > 24 ? segment.slice(0, 23) + '…' : segment;
}

function queueModelPanel(file) {
  if (!S.settings.enable_step_models) return '';
  const supported = Boolean(S.settings.model_supported);
  if (!supported) {
    return '<div class="queue-model-row"><p class="muted">Model overrides are not available for this engine.</p></div>';
  }
  const options = modelOptionsHtml();
  return '<div class="queue-model-row">' +
    '<label>Task model ' +
      '<input class="queue-model-input" data-queue-model="' + esc(file.filename) + '"' +
        ' value="' + esc(file.model || '') + '"' +
        ' placeholder="Default · ' + esc(defaultModelForEngine()) + '"' +
        ' list="stepModelOptions">' +
      modelIgnoredBadge(file.model_engine) +
    '</label>' +
  '</div>';
}

function renderQueue(preserveFocus = true) {
  const list = $('#queueList');
  const empty = $('#queueEmpty');
  const filterEmpty = $('#queueFilterEmpty');
  const active = document.activeElement;
  let focusKey = null;
  if (preserveFocus && active && list.contains(active)) {
    const row = active.closest('.queue-item');
    focusKey = {
      filename: row ? row.dataset.filename : null,
      act: active.dataset ? active.dataset.act : null,
      isRow: active === row,
    };
  }

  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  const filter = S.queueFilter.trim().toLowerCase();
  const visible = S.files.filter((file) => {
    if (!filter) return true;
    return (file.filename + ' ' + (file.title || '')).toLowerCase().includes(filter);
  });

  list.innerHTML = '';
  empty.hidden = S.files.length > 0;
  filterEmpty.hidden = !(S.files.length > 0 && visible.length === 0 && filter);
  if (filter) $('#queueFilterText').textContent = 'No handoffs match “' + S.queueFilter.trim() + '”.';
  list.hidden = visible.length === 0;

  visible.forEach((file) => {
    const index = S.files.indexOf(file);
    const row = document.createElement('div');
    row.className = 'queue-item' + (file.enabled ? '' : ' is-paused') + (S.importHighlights.has(file.filename) ? ' is-new' : '');
    row.draggable = !running;
    row.dataset.filename = file.filename;
    row.tabIndex = 0;
    row.setAttribute('aria-label', file.filename + (file.enabled ? '' : ' (paused)'));
    const disableAttr = running ? ' disabled' : '';
    const runTitle = running ? 'A run is already in progress' : 'Run this handoff';
    // One compact status chip: Steps -> Model -> Paused -> Changed -> last run.
    let statusChip = '';
    if (file.mode === 'steps') {
      statusChip = '<span class="badge is-steps" title="Steps mode">Steps</span>';
    } else if (file.model) {
      statusChip = '<span class="badge is-model" title="Model override: ' + esc(shortModel(file.model)) + '">' + esc(shortModel(file.model)) + '</span>';
    } else if (!file.enabled) {
      statusChip = '<span class="badge" title="Paused">Paused</span>';
    } else if (file.changed_since_run) {
      statusChip = '<span class="badge is-stale" title="Changed since last run">Changed</span>';
    } else {
      statusChip = lastRunBadge(file);
    }
    row.innerHTML =
      '<button class="grip" type="button" tabindex="-1" aria-label="Drag to reorder">' + icon('grip') + '</button>' +
      '<span class="queue-index">' + String(index + 1).padStart(2, '0') + '</span>' +
      '<div class="queue-main">' +
        '<div class="queue-title-row">' +
          '<span class="queue-title" title="' + esc(file.filename) + '">' + esc(file.filename) + '</span>' +
          statusChip +
        '</div>' +
        '<div class="queue-meta" title="' + esc(queueMeta(file)) + '">' + esc(queueMeta(file)) + '</div>' +
      '</div>' +
      '<div class="queue-actions">' +
        '<button class="icon-btn xs" type="button" data-act="steps-preview" title="Sub-steps" aria-label="Preview sub-steps for ' + esc(file.filename) + '">' + icon(S.stepsPreview[file.filename] ? 'chevronDown' : 'chevronRight') + '</button>' +
        '<button class="icon-btn xs" type="button" data-act="edit" title="Edit" aria-label="Edit ' + esc(file.filename) + '">' + icon('edit') + '</button>' +
        '<label class="switch" title="Include in queue"><input type="checkbox" data-act="toggle"' + (file.enabled ? ' checked' : '') + ' aria-label="Include ' + esc(file.filename) + '"><span></span></label>' +
        '<button class="icon-btn xs" type="button" data-act="menu" title="More actions" aria-haspopup="true" aria-expanded="false" aria-label="More actions for ' + esc(file.filename) + '">' + icon('more') + '</button>' +
        '<div class="row-menu" hidden>' +
          '<button type="button" data-act="preview">' + icon('eye') + '<span>Preview</span></button>' +
          '<button type="button" data-act="up"' + disableAttr + '>' + icon('chevronUp') + '<span>Move up</span></button>' +
          '<button type="button" data-act="down"' + disableAttr + '>' + icon('chevronDown') + '<span>Move down</span></button>' +
          '<button type="button" class="is-danger" data-act="delete"' + disableAttr + '>' + icon('trash') + '<span>Delete</span></button>' +
        '</div>' +
      '</div>';
    list.append(row);

    const preview = S.stepsPreview[file.filename];
    if (preview) {
      const panel = document.createElement('div');
      panel.className = 'queue-steps';
      panel.dataset.filename = file.filename;
      const configured = S.settings.enable_step_models && S.settings.model_supported;
      const inherited = file.model || defaultModelForEngine();
      let body = '';
      if (preview.loading) body = '<p class="muted">Parsing tasks…</p>';
      else if (preview.error) body = '<p class="muted">' + esc(preview.error) + '</p>';
      else if (!preview.tasks.length) body = '<p class="muted">No tasks detected; this file runs as one step.</p>';
      else {
        body = preview.tasks.map((task) => {
          const saved = (file.step_models || {})[task.key];
          const stepValue = typeof saved === 'string' ? saved : (saved && saved.model) || '';
          const stepEngine = saved && typeof saved === 'object' ? saved.engine || '' : '';
          return '<div class="queue-step">' +
            '<span class="queue-step-index">' + (task.index + 1) + '</span>' +
            '<span class="queue-step-title">' + esc(task.title) + '</span>' +
            '<span class="queue-step-lines">' + esc(task.start_line) + '–' + esc(task.end_line) + '</span>' +
            (task.completed ? '<span class="badge">Done</span>' : '') +
            // Read-only: step models are edited from the Edit window.
            (configured ? '<span class="queue-step-model-read-only" data-step-model="" data-step-file="' + esc(file.filename) +
              '" data-step-key="' + esc(task.key) + '">' + esc(stepValue) + '</span>' : '') +
          '</div>';
        }).join('');
      }
      const modelPanel = queueModelPanel(file);
      panel.innerHTML =
        '<div class="queue-steps-head">' +
          '<span>Sub-steps</span>' +
          '<button class="chip" type="button" data-act="steps" aria-pressed="' + (file.mode === 'steps') + '"' +
            (running ? ' disabled' : '') + '>' + (file.mode === 'steps' ? 'Steps mode on' : 'Run as steps') + '</button>' +
        '</div>' +
        modelPanel + body;
      list.append(panel);
    }
  });

  const datalist = document.createElement('datalist');
  datalist.id = 'stepModelOptions';
  datalist.innerHTML = modelOptionsHtml();
  list.append(datalist);

  const enabled = S.files.filter((file) => file.enabled).length;
  let summary = S.files.length
    ? S.files.length + ' handoff' + (S.files.length === 1 ? '' : 's') + ' · ' + enabled + ' enabled · drag to reorder'
    : 'Nothing queued yet';
  if (filter) summary += ' · ' + visible.length + ' shown';
  $('#queueSummary').textContent = summary;
  $('#handoffPath').textContent = S.settings.handoff_dir || '';
  $('#handoffPath').title = S.settings.handoff_dir || '';

  if (focusKey) {
    const targetRow = visible.find((file) => file.filename === focusKey.filename);
    if (targetRow) {
      const row = $('.queue-item[data-filename="' + CSS.escape(focusKey.filename) + '"]', list);
      let target = null;
      if (row) {
        target = focusKey.act ? $('[data-act="' + focusKey.act + '"]', row) : row;
      }
      if (target) target.focus();
    }
  }

  renderHero();
  renderEngineCard();
}

async function toggleFile(filename, enabled) {
  try {
    const data = await api('/api/queue/toggle', { method: 'POST', body: { filename, enabled } });
    S.files = data.files;
    renderQueue();
  } catch (error) {
    toast(error.message, 'error');
    refreshFilesQuiet();
  }
}

async function toggleQueueSteps(filename) {
  const file = S.files.find((f) => f.filename === filename);
  if (!file) return;
  const mode = file.mode === 'steps' ? 'single' : 'steps';
  try {
    const data = await api('/api/queue/mode', { method: 'POST', body: { filename, mode } });
    S.files = data.files || S.files;
    renderQueue();
    toast(mode === 'steps' ? 'This handoff will run as sub-steps.' : 'Sub-steps disabled.', 'success');
  } catch (error) { toast(error.message, 'error'); }
}

async function toggleStepsPreview(filename) {
  if (S.stepsPreview[filename]) { delete S.stepsPreview[filename]; renderQueue(); return; }
  S.stepsPreview[filename] = { loading: true, error: '', tasks: [] };
  renderQueue();
  try {
    const data = await api('/api/files/' + encodeURIComponent(filename) + '/steps');
    S.stepsPreview[filename] = { loading: false, error: '', tasks: data.tasks || [], source: data.source };
  } catch (error) {
    S.stepsPreview[filename] = { loading: false, error: error.message, tasks: [] };
  }
  renderQueue();
}

async function persistOrder() {
  try {
    const data = await api('/api/queue/order', {
      method: 'POST',
      body: { order: S.files.map((file) => file.filename) },
    });
    S.files = data.files;
    renderQueue();
  } catch (error) {
    toast(error.message, 'error');
    refreshFilesQuiet();
  }
}

function moveBy(filename, delta) {
  const from = S.files.findIndex((file) => file.filename === filename);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= S.files.length) return;
  const [item] = S.files.splice(from, 1);
  S.files.splice(to, 0, item);
  renderQueue();
  persistOrder();
}

function moveOnto(filename, targetFilename, after) {
  const from = S.files.findIndex((file) => file.filename === filename);
  let to = S.files.findIndex((file) => file.filename === targetFilename);
  if (from < 0 || to < 0 || from === to) return;
  const [item] = S.files.splice(from, 1);
  if (from < to) to -= 1;
  if (after) to += 1;
  S.files.splice(to, 0, item);
  renderQueue();
  persistOrder();
}

function fileSignature(files) {
  return JSON.stringify(files.map((file) => [
    file.filename,
    file.enabled,
    file.size,
    file.modified,
    file.title,
    file.last_run ? [file.last_run.status, file.last_run.finished_at, file.last_run.run_id] : null,
    file.changed_since_run,
  ]));
}

async function refreshFilesQuiet() {
  if (S.dragFilename) return;
  try {
    const data = await api('/api/queue/rescan', { method: 'POST' });
    const before = fileSignature(S.files);
    const after = fileSignature(data.files);
    if (before !== after) {
      S.files = data.files;
      renderQueue();
    }
  } catch (error) {
    /* quiet by design */
  }
}

function isMarkdownFile(name) {
  return /\.md$/i.test(name);
}

function handoffTitle(content) {
  for (const line of String(content || '').split('\n', 200)) {
    const text = line.trim().replace(/^#+\s*/, '');
    if (text) return text.slice(0, 120);
  }
  return 'Untitled handoff';
}

function uploadModeLabel(entry, asSteps) {
  if (entry.error) return 'Preview failed';
  const tasks = entry.tasks;
  if (asSteps && tasks >= 2) return 'Steps · ' + tasks + ' tasks';
  if (tasks === 1) return 'Single task';
  if (tasks === 0) return 'No tasks';
  return 'Single handoff';
}

function syncUploadModes(root, state) {
  state.entries.forEach((entry, index) => {
    const badge = $('[data-upload-mode="' + index + '"]', root);
    if (!badge) return;
    const label = uploadModeLabel(entry, state.asSteps);
    badge.textContent = label;
    badge.classList.toggle('is-steps', label.startsWith('Steps'));
  });
}

function uploadPreviewRow(entry, index, asSteps) {
  const label = uploadModeLabel(entry, asSteps);
  return '<div class="upload-row">' +
    '<span class="upload-row-icon" aria-hidden="true">' + icon('file') + '</span>' +
    '<div class="upload-row-main">' +
      '<strong title="' + esc(entry.name) + '">' + esc(entry.name) + '</strong>' +
      '<span class="muted">' + esc(entry.title) + ' · ' + formatBytes(new Blob([entry.content]).size) + '</span>' +
    '</div>' +
    '<span class="badge upload-row-mode' + (label.startsWith('Steps') ? ' is-steps' : '') + '" data-upload-mode="' + index + '">' + esc(label) + '</span>' +
  '</div>';
}

async function commitUploads(root, state) {
  const button = $('#uploadConfirmBtn', root);
  setPending(button, true, 'Adding…');
  const saved = [];
  const renamed = [];
  for (const entry of state.entries) {
    try {
      const data = await api('/api/files', { method: 'POST', body: { filename: entry.name, content: entry.content } });
      const filename = data.filename || entry.name;
      if (filename !== entry.name) renamed.push(entry.name + ' → ' + filename);
      saved.push({ filename, steps: state.asSteps && (entry.tasks || 0) >= 2 });
    } catch (error) {
      toast(entry.name + ': ' + error.message, 'error');
    }
  }
  for (const item of saved) {
    try {
      if (item.steps) {
        await api('/api/queue/mode', { method: 'POST', body: { filename: item.filename, mode: 'steps', importer: state.importerId } });
      }
      if (!state.enabled) {
        await api('/api/queue/toggle', { method: 'POST', body: { filename: item.filename, enabled: false } });
      }
    } catch (error) {
      toast(item.filename + ': ' + error.message, 'error');
    }
  }
  closeModal(true);
  if (!saved.length) return;
  toast('Added ' + saved.length + ' handoff' + (saved.length === 1 ? '' : 's') +
    (renamed.length ? ' · saved as ' + renamed.join(', ') : '') + '.', 'success');
  await refreshFilesQuiet();
  const data = await api('/api/queue/rescan', { method: 'POST' });
  S.files = data.files;
  renderQueue();
}

function openUploadPreview(entries, importerId) {
  const state = { entries, importerId, asSteps: Boolean(importerId), enabled: true };
  const stepsSwitch = importerId
    ? '<div class="switch-row compact import-switch"><div><strong>Auto-detect sub-steps</strong><p>Files with 2+ tasks are added in Steps mode.</p></div>' +
      '<label class="switch"><input type="checkbox" id="uploadAsSteps" checked><span></span></label></div>'
    : '';
  openModal({
    title: 'Add handoffs',
    subtitle: 'Review what will be added before it reaches the queue.',
    wide: true,
    body:
      '<div class="upload-preview">' +
        entries.map((entry, index) => uploadPreviewRow(entry, index, state.asSteps)).join('') +
      '</div>' +
      '<div class="import-options upload-options">' +
        stepsSwitch +
        '<div class="switch-row compact import-switch"><div><strong>Add enabled</strong><p>Uncheck to add the new handoffs paused.</p></div>' +
          '<label class="switch"><input type="checkbox" id="uploadEnabled" checked><span></span></label></div>' +
      '</div>',
    footer:
      '<span class="spacer"></span>' +
      '<button class="btn btn-secondary" type="button" data-close>Cancel</button>' +
      '<button class="btn btn-primary" id="uploadConfirmBtn" type="button">Add ' + entries.length + ' handoff' + (entries.length === 1 ? '' : 's') + '</button>',
    onMount(root) {
      const asSteps = $('#uploadAsSteps', root);
      const enabled = $('#uploadEnabled', root);
      if (asSteps) {
        asSteps.addEventListener('change', () => {
          state.asSteps = asSteps.checked;
          syncUploadModes(root, state);
        });
      }
      enabled.addEventListener('change', () => {
        state.enabled = enabled.checked;
      });
      $('#uploadConfirmBtn', root).addEventListener('click', () => commitUploads(root, state));
    },
  });
}

async function uploadFiles(fileList) {
  const all = Array.from(fileList);
  const files = all.filter((file) => isMarkdownFile(file.name));
  if (!files.length) {
    toast('Only .md files can be added.', 'error');
    return;
  }
  if (files.length < all.length) {
    toast((all.length - files.length) + ' non-markdown file(s) skipped.', 'info');
  }
  const entries = await Promise.all(files.map(async (file) => {
    const content = await file.text();
    return { file, content, name: file.name, title: handoffTitle(content), tasks: null, error: '' };
  }));
  // Preview each file with the first enabled importer so the modal can show
  // whether it will run as one handoff or as sub-steps.
  const importer = enabledImporters()[0];
  if (importer) {
    await Promise.all(entries.map(async (entry) => {
      try {
        const data = await api('/api/importers/' + encodeURIComponent(importer.id) + '/preview', {
          method: 'POST',
          body: {
            content: entry.content,
            source_name: entry.name,
            mode: 'auto',
            include_completed: false,
          },
        });
        entry.tasks = (data.tasks || []).filter((task) => !task.completed).length;
      } catch (error) {
        entry.error = error.message;
      }
    }));
  }
  openUploadPreview(entries, importer ? importer.id : '');
}

/* -- run ----------------------------------------------------------------- */
function maybeRequestNotifications() {
  if (!('Notification' in window)) return;
  if (Notification.permission === 'default' && prefGet('hr-notify-asked', '0') !== '1') {
    prefSet('hr-notify-asked', '1');
    try { Notification.requestPermission(); } catch (error) { /* ignore */ }
  }
}

function notifyRunFinished(run) {
  if (!document.hidden || !('Notification' in window) || Notification.permission !== 'granted') return;
  try {
    new Notification('Handoff Runner · Run #' + run.id, {
      body: 'Run ' + run.status + ' · ' + (run.completed_items || 0) + ' of ' + (run.total_items || 0) + ' handoffs.',
      tag: 'handoff-run-' + run.id,
    });
  } catch (error) { /* ignore */ }
}

function updateDocumentTitle() {
  const run = S.runner.run;
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  if (running && run) {
    const item = currentItem(run);
    document.title = '▶ ' + (run.completed_items || 0) + '/' + (run.total_items || 0) +
      (item ? ' · ' + item.filename : '') + ' — Handoff Runner';
  } else {
    document.title = 'Handoff Runner';
  }
}

function announce(message) {
  const region = $('#srStatus');
  if (!region) return;
  region.textContent = '';
  setTimeout(() => { region.textContent = message; }, 30);
}

function openDirtyRunDialog(filenames) {
  openModal({
    title: 'Unsaved settings',
    subtitle: 'The run uses saved configuration, not the values currently on screen.',
    body: '<p class="modal-text">Save your changes first, or run with the configuration already saved.</p>',
    footer:
      '<button class="btn btn-secondary" type="button" data-close data-focus-cancel>Cancel</button>' +
      '<button class="btn btn-secondary" id="runWithSavedBtn" type="button">Run with saved</button>' +
      '<button class="btn btn-primary" id="saveAndRunBtn" type="button">Save &amp; run</button>',
    focus: 'cancel',
    onMount(root) {
      $('#runWithSavedBtn', root).addEventListener('click', () => {
        closeModal(true);
        startRun(filenames, { skipDirty: true });
      });
      $('#saveAndRunBtn', root).addEventListener('click', async (event) => {
        const button = event.currentTarget;
        setPending(button, true, 'Saving…');
        const ok = await saveSettings({ silent: true });
        setPending(button, false);
        if (ok) {
          closeModal(true);
          startRun(filenames, { skipDirty: true });
        }
      });
    },
  });
}

function openDirtySettingsDialog(nextTab, after) {
  openModal({
    title: 'Unsaved settings',
    subtitle: 'You have changes that have not been saved.',
    body: '<p class="modal-text">Save them before leaving Settings, discard them, or stay here and keep editing.</p>',
    footer:
      '<button class="btn btn-secondary" type="button" data-close data-focus-cancel>Cancel</button>' +
      '<button class="btn btn-secondary" id="discardAndLeaveBtn" type="button">Discard changes</button>' +
      '<button class="btn btn-primary" id="saveAndLeaveBtn" type="button">Save &amp; continue</button>',
    focus: 'cancel',
    onMount(root) {
      $('#discardAndLeaveBtn', root).addEventListener('click', () => {
        populateSettings(true);
        setDirty(false);
        closeModal(true);
        applyTab(nextTab);
        if (typeof after === 'function') after();
      });
      $('#saveAndLeaveBtn', root).addEventListener('click', async (event) => {
        const button = event.currentTarget;
        setPending(button, true, 'Saving…');
        const ok = await saveSettings({ silent: true });
        setPending(button, false);
        if (ok) {
          closeModal(true);
          applyTab(nextTab);
          if (typeof after === 'function') after();
        }
      });
    },
    onClose() {
      if (S.tab === 'settings' && location.hash && location.hash !== '#settings') {
        window.history.replaceState({ tab: 'settings' }, '', '#settings');
      }
    },
  });
}

function staleStartSnapshot(snapshot) {
  const current = S.runner.run;
  // SSE events can arrive before the POST response. Do not let a stale
  // response regress a run that already finished, and never rebuild the
  // terminal from it: live log events are newer than this snapshot.
  return Boolean(current && snapshot.run && (
    current.id > snapshot.run.id ||
    (current.id === snapshot.run.id && S.runner.state === 'idle' && snapshot.state === 'running') ||
    // SSE already delivered live state for this run (including a pending
    // approval); the POST response was captured before the worker started
    // and must not regress it.
    (current.id === snapshot.run.id && (S.runner.state === 'running' || S.runner.state === 'stopping'))
  ));
}

async function startRun(filenames, options = {}) {
  if (S.settingsDirty && !options.skipDirty) {
    openDirtyRunDialog(filenames);
    return;
  }
  maybeRequestNotifications();
  try {
    const payload = filenames ? { filenames } : {};
    const snapshot = await api('/api/run/start', { method: 'POST', body: payload });
    if (!staleStartSnapshot(snapshot)) {
      applyRunnerSnapshot(snapshot, false);
      if (!S.termEntries.length && snapshot.logs && snapshot.logs.length) {
        rebuildTerminal(snapshot.logs);
      }
    }
    // skipDirty means the user already answered the unsaved-settings dialog
    // ("Run with saved" or "Save & run"), so the tab switch must not raise a
    // second one. applyTab is the guard-free implementation.
    if (options.skipDirty) {
      applyTab('runner');
    } else {
      setTab('runner');
    }
    announce('Run started.');
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function stopRun() {
  try {
    await api('/api/run/stop', { method: 'POST' });
    toast('Stopping the run…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

function rerunLast() {
  const run = S.runner.run;
  if (!run || !run.items || !run.items.length) return;
  rerunFrom(run);
}

function rerunFrom(run) {
  const existing = new Set(S.files.map((file) => file.filename));
  const files = [...new Set(run.items.filter((item) => !item.parent_id).map((item) => item.filename))];
  const names = files.filter((name) => existing.has(name));
  if (!names.length) {
    toast('Those handoff files are no longer in the folder.', 'error');
    return;
  }
  if (names.length < files.length) {
    toast((files.length - names.length) + ' missing file(s) will be skipped.', 'info');
  }
  closeModal(true);
  startRun(names);
}

function failedLeaves(run) {
  if (!run || !run.items) return [];
  const failedChildren = new Set();
  run.items.forEach((item) => {
    if (item.parent_id != null && item.status === 'failed') failedChildren.add(item.parent_id);
  });
  return run.items.filter((item) => {
    if (item.status !== 'failed') return false;
    if (item.parent_id == null && failedChildren.has(item.id)) return false;
    return true;
  });
}

async function retryItems(runId, itemIds, whole) {
  try {
    const snapshot = await api('/api/run/retry', {
      method: 'POST',
      body: { run_id: runId, item_ids: itemIds, whole: Boolean(whole) },
    });
    if (!staleStartSnapshot(snapshot)) applyRunnerSnapshot(snapshot, false);
    setTab('runner');
    announce('Retry started.');
  } catch (error) {
    toast(error.message, 'error');
  }
}

function retryFailed() {
  const run = S.runner.run;
  if (!run || !run.items) return;
  const failed = failedLeaves(run);
  if (!failed.length) {
    toast('There are no failed handoffs to retry.', 'info');
    return;
  }
  const whole = Boolean($('#retryWholeHandoff') && $('#retryWholeHandoff').checked);
  retryItems(run.id, failed.map((item) => item.id), whole);
}

/* -- runner -------------------------------------------------------------- */
function renderRunner() {
  const run = S.runner.run;
  const state = S.runner.state;
  const running = state === 'running' || state === 'stopping';
  const item = currentItem(run);
  const pill = $('#runPill');
  const status = running ? (state === 'stopping' ? 'stopping' : 'running') : (run ? run.status : 'idle');

  pill.textContent = status.charAt(0).toUpperCase() + status.slice(1);
  pill.className = 'pill ' + (running ? 'is-running' : run ? 'is-' + run.status : '');

  if (run) {
    $('#runTitle').textContent = running
      ? (item ? item.filename : (state === 'stopping' ? 'Stopping…' : 'Starting…'))
      : 'Run #' + run.id;
    const completedSteps = run.completed_steps ?? run.completed_items ?? 0;
    const totalSteps = run.total_steps ?? run.total_items ?? 0;
    const completedItems = run.completed_items ?? 0;
    const totalItems = run.total_items ?? 0;
    const hasSteps = run.total_steps != null && run.total_steps !== run.total_items;
    const waitingTasks = (S.runner.tasks || []).filter(
      (task) => task.status === 'running' || task.status === 'waiting'
    );
    const waitingItem = run.items && run.items.some((entry) => entry.status === 'waiting_on_tasks');
    $('#runSubtitle').textContent = running
      ? (waitingItem && waitingTasks.length
        ? 'Agent finished · waiting for ' + waitingTasks.length +
          ' background task' + (waitingTasks.length === 1 ? '' : 's') + '.'
        : (hasSteps
          ? 'Working through ' + completedSteps + ' of ' + totalSteps + ' steps · ' +
            completedItems + ' of ' + totalItems + ' files.'
          : 'Working through ' + completedItems + ' of ' + totalItems + ' handoffs.'))
      : (run.status === 'success' ? 'Everything finished cleanly.'
        : run.status === 'cancelled' ? 'Stopped before the queue finished.'
        : run.status === 'failed' ? 'One or more handoffs failed. Open history for the full output.'
        : 'Run finished.');
  } else {
    $('#runTitle').textContent = 'No active run';
    $('#runSubtitle').textContent = 'Start the queue and every handoff will stream here.';
  }

  const headSub = $('#runnerHeadSub');
  if (headSub) {
    if (running && run) {
      headSub.textContent = 'Running ' + (run.completed_items || 0) + ' of ' + run.total_items +
        (item ? ' · ' + item.filename : ' · preparing');
    } else if (run) {
      headSub.textContent = 'Last run #' + run.id + ' · ' + run.status + ' · ' + formatDuration(durationOf(run));
    } else {
      headSub.textContent = 'Start the queue and every handoff will stream here.';
    }
  }

  const completed = run ? (run.completed_steps ?? run.completed_items ?? 0) : 0;
  const total = run ? (run.total_steps ?? run.total_items ?? 0) : 0;
  const progress = total ? Math.min(100, Math.round((completed / total) * 100)) : 0;
  $('#runProgress').style.width = progress + '%';
  $('#runCount').textContent = completed + ' / ' + total;
  const current = running ? (item ? item.filename : '…') : '—';
  $('#runCurrent').textContent = current;
  $('#runCurrent').title = item ? item.filename : '';
  $('#runEngine').textContent = runEngineLabel(run);
  $('#stopBtn').disabled = !running;
  $('#rerunBtn').disabled = running || !run || !run.items || !run.items.length;
  $('#termTitle').textContent = run ? 'Live output · Run #' + run.id : 'Live output';

  const failedCount = failedLeaves(run).length;
  const retryBtn = $('#runnerRetryBtn');
  if (retryBtn) {
    retryBtn.disabled = running || failedCount === 0;
    retryBtn.title = failedCount ? 'Retry ' + failedCount + ' failed item(s)' : 'No failed items';
    retryBtn.innerHTML = icon('refresh') + '<span>Retry failed' + (failedCount ? ' (' + failedCount + ')' : '') + '</span>';
  }

  renderRunItems(run);
  renderRunTasks();
  renderApproval();
  renderLlama();
  renderRunContext();
  renderRunnerStatusBar();
  renderHero();
  updateElapsed();
  updateDocumentTitle();
}

function renderRunContext() {
  const output = $('#runContext');
  if (!output) return;
  const context = S.runner.context || {};
  const used = context.context_tokens;
  const window = context.context_window;
  const hasUsed = used != null && Number.isFinite(Number(used));
  const hasWindow = window != null && Number.isFinite(Number(window)) && Number(window) > 0;
  let label = '—';
  let title = '';
  if (hasUsed) {
    const tokens = Math.max(0, Math.round(Number(used)));
    if (hasWindow) {
      const size = Math.round(Number(window));
      const percent = Math.min(100, Math.round((tokens / size) * 100));
      label = formatTokenCount(tokens) + ' / ' + formatTokenCount(size) + ' · ' + percent + '%';
      title = tokens.toLocaleString() + ' of ' + size.toLocaleString() +
        ' context tokens (' + ((tokens / size) * 100).toFixed(1) + '%)';
    } else {
      label = formatTokenCount(tokens) + ' tok';
      title = tokens.toLocaleString() + ' context tokens (window size unknown)';
    }
  }
  output.textContent = label;
  output.title = title;

  const kvStat = $('#runKvStat');
  if (!kvStat) return;
  const kv = context.kv_cache_pct;
  const hasKv = kv != null && Number.isFinite(Number(kv));
  kvStat.hidden = !hasKv;
  if (hasKv) {
    const value = Math.max(0, Math.min(100, Number(kv)));
    $('#runKv').textContent = Math.round(value) + '%';
    kvStat.title = 'llama.cpp KV cache ' + value.toFixed(1) + '% full';
  }
  
  // Render the new runner status bar
  renderRunnerStatusBar();
}

function renderCommandReviewPanel(data) {
  // Check if command review plugin is enabled and healthy
  const isPluginHealthy = (S.plugins || []).some(plugin => 
    plugin.id === 'command-review' && plugin.enabled === true && plugin.healthy === true
  );
  
  // Show/hide panel based on plugin status
  const panelSection = $('#command-review-panel-section');
  if (panelSection) {
    panelSection.style.display = isPluginHealthy ? 'block' : 'none';
  }
  
  if (!isPluginHealthy) return;
  
  // Update stats
  if (data.stats) {
    $('#reviewed-count').textContent = data.stats.reviewed || 0;
    $('#auto-allowed-count').textContent = data.stats.auto_allowed || 0;
    $('#auto-denied-count').textContent = data.stats.auto_denied || 0;
    $('#escalated-count').textContent = data.stats.escalated || 0;
  }
  
  // Update judge model
  if (data.judge_model) {
    $('#judge-model').textContent = data.judge_model;
  }
  
  // Update last verdict
  if (data.last_verdict) {
    const verdict = data.last_verdict;
    $('#last-decision').textContent = verdict.decision || '-';
    $('#last-risk').textContent = verdict.risk || '-';
    $('#last-reason').textContent = verdict.reason || '-';
    $('#last-source').textContent = verdict.source || '-';
  }
  
  // Update last triage
  if (data.last_triage) {
    $('#last-triage').textContent = data.last_triage;
  }
}

function renderRunnerStatusBar() {
  const statusBar = $('#runnerStatusBar');
  if (!statusBar) return;
  
  // Show the status bar when there's context data or run is active
  const context = S.runner.context || {};
  const hasContext = context.context_tokens != null || context.kv_cache_pct != null;
  const isActive = S.runner.state === 'running' || S.runner.state === 'idle';
  
  if (isActive && (hasContext || S.runner.engine || S.runner.elapsed || S.runner.current)) {
    statusBar.hidden = false;
    statusBar.classList.add('is-active');
    
    // Update context info
    const contextUsed = context.context_tokens;
    const contextWindow = context.context_window;
    let contextLabel = '—';
    if (contextUsed != null) {
      const tokens = Math.max(0, Math.round(Number(contextUsed)));
      if (contextWindow != null && Number(contextWindow) > 0) {
        const size = Math.round(Number(contextWindow));
        const percent = Math.min(100, Math.round((tokens / size) * 100));
        contextLabel = formatTokenCount(tokens) + ' / ' + formatTokenCount(size);
      } else {
        contextLabel = formatTokenCount(tokens) + ' tok';
      }
    }
    $('#statusContext').textContent = contextLabel;
    
    // Update KV cache info
    const kv = context.kv_cache_pct;
    if (kv != null && Number.isFinite(Number(kv))) {
      const value = Math.max(0, Math.min(100, Number(kv)));
      $('#statusKv').textContent = Math.round(value) + '%';
    } else {
      $('#statusKv').textContent = '—';
    }
    
    // Update engine info
    if (S.runner.engine) {
      $('#statusEngine').textContent = S.runner.engine;
    } else {
      $('#statusEngine').textContent = '—';
    }
    
    // Update elapsed time
    if (S.runner.elapsed != null) {
      $('#statusElapsed').textContent = formatDuration(S.runner.elapsed);
    } else {
      $('#statusElapsed').textContent = '00:00';
    }
    
    // Update current step
    if (S.runner.current) {
      $('#statusStep').textContent = S.runner.current;
    } else {
      $('#statusStep').textContent = '—';
    }
  } else {
    statusBar.hidden = true;
    statusBar.classList.remove('is-active');
  }
}

function formatTokenCount(value) {
  const count = Math.max(0, Math.round(Number(value)));
  if (count >= 1_000_000) return (count / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'm';
  if (count >= 1_000) return (count / 1_000).toFixed(1).replace(/\.0$/, '') + 'k';
  return String(count);
}

function previousApprovalId() {
  return S.runner.pending_approval ? S.runner.pending_approval.id : null;
}

function setPendingApproval(approval, previousId) {
  S.runner.pending_approval = approval || null;
  const nextId = approval ? approval.id : null;
  // A resolved approval or a new run's approval never inherits the verdict
  // of the previous one; it appears only via its own review event.
  if (nextId !== previousId) S.pendingReview = null;
}

function renderApproval() {
  const banner = $('#approvalBanner');
  if (!banner) return;
  const pending = S.runner.pending_approval;
  if (!pending) {
    banner.hidden = true;
    S.pendingReview = null;
    return;
  }
  banner.hidden = false;
  const tool = pending.tool_name || 'tool';
  const title = $('#approvalTitle');
  const sub = $('#approvalSub');
  const args = pending.arguments && typeof pending.arguments === 'object' ? pending.arguments : {};
  if (title) title.textContent = 'Approval needed · ' + tool;
  if (sub) {
    sub.textContent = pending.summary
      ? 'Requested: ' + pending.summary
      : 'The local model wants to use a tool that can change the workspace.';
  }
  let detail = '';
  if (tool === 'run_command') {
    detail = String(args.command || pending.summary || '');
  } else if (tool === 'write_file') {
    detail = 'Path: ' + String(args.path || '') + '\n\n' + String(args.content || '');
  } else if (tool === 'edit_file') {
    detail = 'Path: ' + String(args.path || '') +
      '\n\n--- old ---\n' + String(args.old_text || '') +
      '\n\n+++ new +++\n' + String(args.new_text || '');
  } else {
    try { detail = JSON.stringify(args, null, 2); } catch (error) { detail = String(args); }
  }
  if (detail.length > 8000) detail = detail.slice(0, 8000) + '\n…';
  const pre = $('#approvalArgs');
  if (pre) pre.textContent = detail;
  renderApprovalVerdict(pending);
  ['#approvalAllowBtn', '#approvalRunBtn', '#approvalDenyBtn'].forEach((selector) => {
    const button = $(selector);
    if (button) button.disabled = false;
  });
}

function renderApprovalVerdict(pending) {
  const box = $('#approvalVerdict');
  if (!box) return;
  // Re-check the id: S.pendingReview may hold a verdict for an older
  // approval if the pending card changed between events.
  const review = S.pendingReview;
  const verdict = review && pending && review.approval_id === pending.id && review.verdict ? review.verdict : null;
  if (!verdict) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const badge = $('#approvalVerdictBadge');
  badge.textContent = {
    allow: 'Review says: safe to allow',
    deny: 'Review says: do not run',
    escalate: 'Review says: your call',
  }[verdict.decision] || 'Review verdict';
  badge.classList.toggle('is-allow', verdict.decision === 'allow');
  badge.classList.toggle('is-deny', verdict.decision === 'deny');
  badge.classList.toggle('is-escalate', verdict.decision === 'escalate');
  const meta = $('#approvalVerdictMeta');
  if (meta) {
    meta.textContent = [
      verdict.risk + ' risk',
      verdict.confidence + ' confidence',
      verdict.source === 'model' ? 'local model' : 'deterministic judge',
    ].join(' · ');
  }
  const reason = $('#approvalVerdictReason');
  if (reason) reason.textContent = verdict.reason || '';
}

async function decideApproval(decision) {
  const pending = S.runner.pending_approval;
  if (!pending) return;
  const buttons = ['#approvalAllowBtn', '#approvalRunBtn', '#approvalDenyBtn']
    .map((selector) => $(selector))
    .filter(Boolean);
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await api('/api/run/approval', {
      method: 'POST',
      body: { id: pending.id, decision },
    });
    // The response snapshot is not applied here: it can be taken before the
    // worker thread has advanced, so it could resurrect the resolved card or
    // hide the next approval. The SSE stream owns pending approvals.
  } catch (error) {
    toast(error.message, 'error');
    buttons.forEach((button) => { button.disabled = false; });
  }
}

function runItemRow(item, { sub = false, total = 0 } = {}) {
  const row = document.createElement('div');
  row.className = 'run-item' + (sub ? ' is-substep' : '') + ' is-' + item.status;
  row.dataset.itemId = item.id;
  let marker;
  if (item.status === 'running' || item.status === 'waiting_on_tasks') {
    marker = '<span class="mini-spinner"></span>';
  } else if (item.status === 'success') marker = '<span class="status-dot is-running"></span>';
  else if (item.status === 'failed') marker = '<span class="status-dot is-error"></span>';
  else marker = '<span class="status-dot"></span>';
  let timing = '';
  if (item.started_at && item.finished_at) {
    timing = ' · ' + formatDuration(new Date(item.finished_at) - new Date(item.started_at));
  }
  const note = item.note && item.status !== 'success'
    ? '<span class="run-item-note" title="' + esc(item.note) + '">' + esc(item.note) + '</span>'
    : '';
  const hideState = note && (item.status === 'skipped' || item.status === 'cancelled');
  const label = sub
    ? (item.step_index || 0) + '/' + total + ' · ' + (item.title || item.filename)
    : item.filename;
  const badge = !sub && total
    ? '<span class="run-item-badge">' + total + ' step' + (total === 1 ? '' : 's') + '</span>'
    : '';
  const model = item.model
    ? '<span class="run-item-model" title="' + esc(item.model) + '">' +
      esc(shortModel(item.model)) + '</span>'
    : '';
  row.innerHTML = marker +
    '<span class="run-item-name">' + esc(label) + '</span>' +
    badge +
    model +
    note +
    '<span class="run-item-state">' + (hideState ? '' : esc(item.status + timing)) + '</span>';
  if (item.note) row.title = item.note;
  return row;
}

function renderRunItems(run) {
  const container = $('#runItems');
  if (!run || !run.items || !run.items.length) {
    container.innerHTML = '<div class="run-item"><span class="run-item-name muted">No steps yet</span></div>';
    S.lastActiveItemId = null;
    return;
  }
  const parents = run.items.filter((item) => !item.parent_id);
  const children = new Map();
  run.items.filter((item) => item.parent_id).forEach((item) => {
    if (!children.has(item.parent_id)) children.set(item.parent_id, []);
    children.get(item.parent_id).push(item);
  });
  const active = currentItem(run);
  container.innerHTML = '';
  let activeRow = null;
  parents.forEach((item) => {
    const stepRows = children.get(item.id) || [];
    const row = runItemRow(item, { total: stepRows.length });
    if (active && active.id === item.id && !stepRows.length) {
      row.setAttribute('aria-current', 'step');
      activeRow = row;
    }
    container.append(row);
    stepRows.forEach((child) => {
      const childRow = runItemRow(child, { sub: true, total: stepRows.length });
      if (active && active.id === child.id) {
        childRow.setAttribute('aria-current', 'step');
        activeRow = childRow;
      }
      container.append(childRow);
    });
  });
  if (activeRow && S.lastActiveItemId !== active.id) {
    S.lastActiveItemId = active.id;
    requestAnimationFrame(() => {
      const bounds = container.getBoundingClientRect();
      const rowBounds = activeRow.getBoundingClientRect();
      if (rowBounds.top < bounds.top || rowBounds.bottom > bounds.bottom) {
        container.scrollTop += rowBounds.top - bounds.top - (container.clientHeight - rowBounds.height) / 2;
      }
    });
  }
}

function taskElapsed(task) {
  const start = task.started_at || task.created_at;
  if (!start) return '';
  const end = task.finished_at ? new Date(task.finished_at) : new Date();
  return formatDuration(end - new Date(start));
}

function taskRow(task) {
  const row = document.createElement('div');
  row.className = 'run-task is-' + task.status;
  row.dataset.taskId = task.id;
  let marker = '<span class="status-dot"></span>';
  if (task.status === 'running' || task.status === 'waiting') {
    marker = '<span class="mini-spinner"></span>';
  } else if (task.status === 'success') {
    marker = '<span class="status-dot is-running"></span>';
  } else if (task.status === 'failed' || task.status === 'interrupted') {
    marker = '<span class="status-dot is-error"></span>';
  }
  const title = document.createElement('span');
  title.className = 'run-task-name';
  title.textContent = task.title || task.id;
  title.title = task.title || task.id;
  const state = document.createElement('span');
  state.className = 'run-task-state';
  state.textContent = task.status + (taskElapsed(task) ? ' · ' + taskElapsed(task) : '');
  const actions = document.createElement('span');
  actions.className = 'run-task-actions';
  const view = document.createElement('button');
  view.type = 'button';
  view.className = 'term-tool';
  view.textContent = 'Output';
  view.addEventListener('click', () => viewTaskOutput(task.id));
  actions.append(view);
  if (task.status === 'running' || task.status === 'waiting') {
    const stop = document.createElement('button');
    stop.type = 'button';
    stop.className = 'term-tool is-danger';
    stop.textContent = 'Stop';
    stop.addEventListener('click', () => stopTask(task.id));
    actions.append(stop);
  }
  row.append(marker, title, state, actions);
  return row;
}

function renderRunTasks() {
  const wrap = $('#runTasksWrap');
  const container = $('#runTasks');
  if (!wrap || !container) return;
  const tasks = S.runner.tasks || [];
  if (!tasks.length) {
    wrap.hidden = true;
    container.innerHTML = '';
    return;
  }
  wrap.hidden = false;
  const active = tasks.filter(
    (task) => task.status === 'running' || task.status === 'waiting'
  ).length;
  $('#runTasksCount').textContent = active
    ? '(' + active + ' active)'
    : '(' + tasks.length + ')';
  container.innerHTML = '';
  tasks.forEach((task) => container.append(taskRow(task)));
}

function upsertTask(task) {
  if (!task || !task.id) return;
  if (!Array.isArray(S.runner.tasks)) S.runner.tasks = [];
  const index = S.runner.tasks.findIndex((entry) => entry.id === task.id);
  if (index >= 0) S.runner.tasks[index] = { ...S.runner.tasks[index], ...task };
  else S.runner.tasks.push(task);
  renderRunner();
}

function notifyTaskFinished(run, task) {
  if (!task) return;
  const label = task.title || task.id;
  if (task.status === 'success') {
    toast('Background task finished · ' + label, 'success');
  } else if (task.status === 'failed' || task.status === 'interrupted') {
    toast('Background task failed · ' + label, 'error');
  }
  announce('Background task ' + label + ' ' + task.status + '.');
}

async function viewTaskOutput(taskId, { append = false } = {}) {
  const run = S.runner.run;
  if (!run) return;
  try {
    const data = await api(
      '/api/runs/' + run.id + '/tasks/' + encodeURIComponent(taskId) +
      '/output?limit=200000'
    );
    const panel = $('#taskOutput');
    const pre = $('#taskOutputText');
    if (!panel || !pre) return;
    panel.hidden = false;
    panel.dataset.taskId = taskId;
    const task = (S.runner.tasks || []).find((entry) => entry.id === taskId);
    $('#taskOutputTitle').textContent = task ? (task.title || taskId) : ('Task ' + taskId);
    if (append) pre.textContent += data.text || '';
    else pre.textContent = data.text || '(no output yet)';
    pre.scrollTop = pre.scrollHeight;
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function stopTask(taskId) {
  const run = S.runner.run;
  if (!run) return;
  try {
    await api(
      '/api/runs/' + run.id + '/tasks/' + encodeURIComponent(taskId) + '/stop',
      { method: 'POST', body: {} }
    );
    toast('Stopping background task…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}


function updateElapsed() {
  const run = S.runner.run;
  const elapsed = durationOf(run);
  if (elapsed == null) {
    $('#runElapsed').textContent = '00:00';
    return;
  }
  const total = Math.floor(elapsed / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  $('#runElapsed').textContent = (hours ? String(hours).padStart(2, '0') + ':' : '') +
    String(minutes).padStart(2, '0') + ':' + String(seconds).padStart(2, '0');
}

/* -- terminal ------------------------------------------------------------ */
function clearPartialLines() {
  S.partialLines.forEach((line) => line.remove());
  S.partialLines.clear();
}

function dropPartial(itemId) {
  const prefix = String(itemId) + ':';
  S.partialLines.forEach((line, key) => {
    if (key.startsWith(prefix)) {
      line.remove();
      S.partialLines.delete(key);
    }
  });
}

function makeLogLine(entry) {
  const line = document.createElement('div');
  const stream = entry.stream || 'stdout';
  line.className = 'log-line log-' + stream;
  if (stream === 'tool') {
    const text = String(entry.text || '');
    if (text.startsWith('→')) line.classList.add('log-tool-start');
    else if (text.startsWith('←')) line.classList.add('log-tool-result');
  }
  const timestamp = document.createElement('span');
  timestamp.className = 'log-time';
  timestamp.textContent = entry.ts ? clock(entry.ts) : '';
  if (!entry.ts) timestamp.hidden = true;
  const text = document.createElement('span');
  text.className = 'log-text';
  text.textContent = entry.text;
  line.append(timestamp, text);
  return line;
}

function showTerminalEmpty() {
  S.pendingLogs = [];
  if (S.logFrame) {
    cancelAnimationFrame(S.logFrame);
    S.logFrame = null;
  }
  const run = S.runner.run;
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  const item = currentItem(run);
  let title = 'Waiting for a run';
  let sub = 'Output will stream here line by line.';
  if (running) {
    title = item ? 'Starting ' + item.filename + '…' : 'Preparing the run…';
    sub = 'Output will appear as soon as the engine writes to the log.';
  }
  $('#terminal').innerHTML =
    '<div class="terminal-empty">' + icon('terminal') +
    '<strong>' + esc(title) + '</strong><span>' + esc(sub) + '</span></div>';
  S.termLines = 0;
  S.termEntries = [];
  setJumpLatest(0);
}

function rebuildTerminal(logs) {
  const terminal = $('#terminal');
  S.pendingLogs = [];
  if (S.logFrame) {
    cancelAnimationFrame(S.logFrame);
    S.logFrame = null;
  }
  terminal.innerHTML = '';
  S.termLines = 0;
  S.termEntries = [];
  clearPartialLines();
  if (!logs || !logs.length) {
    showTerminalEmpty();
    return;
  }
  const trimmed = logs.length > TERM_MAX ? logs.slice(-TERM_MAX) : logs;
  const fragment = document.createDocumentFragment();
  if (logs.length > TERM_MAX) {
    const notice = document.createElement('div');
    notice.className = 'log-line log-meta log-more';
    notice.innerHTML = '<span class="log-time"></span><span class="log-text">Earlier output omitted — open History for the full log.</span>';
    fragment.append(notice);
  }
  trimmed.forEach((entry) => fragment.append(makeLogLine(entry)));
  terminal.append(fragment);
  S.termEntries = trimmed.map((entry) => ({ ...entry }));
  S.termLines = trimmed.length;
  S.autoScrollPinned = true;
  terminal.scrollTop = terminal.scrollHeight;
  setJumpLatest(0);
}

function appendLog(entry, bulk = false) {
  if (bulk) {
    const terminal = $('#terminal');
    const empty = terminal.querySelector('.terminal-empty');
    if (empty) empty.remove();
    terminal.append(makeLogLine(entry));
    S.termLines += 1;
    S.termEntries.push(entry);
    if (S.termEntries.length > TERM_MAX) S.termEntries = S.termEntries.slice(-TERM_MAX);
    return;
  }
  S.pendingLogs.push(entry);
  if (!S.logFrame) {
    S.logFrame = requestAnimationFrame(flushPendingLogs);
  }
}

function flushPendingLogs() {
  S.logFrame = null;
  if (!S.pendingLogs.length) return;
  const terminal = $('#terminal');
  const autoScrollCheckbox = $('#autoScroll');
  const empty = terminal.querySelector('.terminal-empty');
  if (empty) empty.remove();
  const entries = S.pendingLogs.splice(0, S.pendingLogs.length);
  const fragment = document.createDocumentFragment();
  entries.forEach((entry) => {
    fragment.append(makeLogLine(entry));
    S.termEntries.push(entry);
  });
  terminal.append(fragment);
  S.termLines += entries.length;
  // Optimize: use tracked count instead of querySelectorAll
  while (S.termLines > TERM_MAX) {
    const firstLine = terminal.querySelector('.log-line:not(.log-partial)');
    if (!firstLine) break;
    firstLine.remove();
    S.termLines -= 1;
  }
  if (S.termEntries.length > TERM_MAX) S.termEntries = S.termEntries.slice(-TERM_MAX);

  if (autoScrollCheckbox.checked && S.autoScrollPinned) {
    terminal.scrollTop = terminal.scrollHeight;
  } else {
    S.unseenLines += entries.length;
    setJumpLatest(S.unseenLines);
  }
}

function setJumpLatest(count) {
  const button = $('#jumpLatestBtn');
  if (!button) return;
  if (count > 0) {
    button.hidden = false;
    $('#jumpLatestCount').textContent = String(count);
  } else {
    button.hidden = true;
    $('#jumpLatestCount').textContent = '0';
  }
}

function onTerminalScroll() {
  const terminal = $('#terminal');
  const nearBottom = terminal.scrollHeight - terminal.scrollTop - terminal.clientHeight < 40;
  if (nearBottom) {
    S.autoScrollPinned = true;
    S.unseenLines = 0;
    setJumpLatest(0);
  } else if ($('#autoScroll').checked) {
    S.autoScrollPinned = false;
  }
}

function terminalText() {
  return S.termEntries.map((entry) => (entry.ts ? '[' + clock(entry.ts) + '] ' : '') + entry.text).join('\n');
}

async function copyTerminal() {
  const text = terminalText();
  if (!text) {
    toast('There is no output to copy yet.', 'info');
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    toast('Output copied.', 'success');
  } catch (error) {
    toast('Could not copy the output.', 'error');
  }
}

function downloadText(filename, text, type = 'text/plain;charset=utf-8') {
  const blob = new Blob([text], { type });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function downloadTerminal() {
  const text = terminalText();
  if (!text) {
    toast('There is no output to save yet.', 'info');
    return;
  }
  const run = S.runner.run;
  downloadText('handoff-run-' + (run ? run.id : 'output') + '.log', text);
  toast('Output saved.', 'success');
}

function clearTerminalView() {
  showTerminalEmpty();
  S.pendingLogs = [];
  toast('Visible output cleared. New output will keep streaming.', 'info');
}

/* -- performance ---------------------------------------------------------- */
const PERF_TRENDS = [
  { key: 'cpu', label: 'System CPU', format: (value) => perfPct(value) },
  { key: 'rss', label: 'App RAM', format: (value) => formatBytes(value) },
  { key: 'gpu', label: 'GPU', format: (value) => perfPct(value) },
  { key: 'power', label: 'GPU power', format: (value) => perfWatts(value) },
  { key: 'cpu_temp', label: 'CPU temp', format: (value) => perfTemp(value) },
  { key: 'gpu_temp', label: 'GPU temp', format: (value) => perfTemp(value) },
  { key: 'disk_read', label: 'Disk read', format: (value) => perfRate(value) },
  { key: 'disk_write', label: 'Disk write', format: (value) => perfRate(value) },
  { key: 'kv_cache', label: 'KV cache', format: (value) => perfPct(value) },
  { key: 'gpu_mem_used', label: 'VRAM Used', format: (value) => formatBytes(value) },
];

function perfPct(value) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  return Math.round(Number(value)) + '%';
}

function perfWatts(value) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  return Number(value).toFixed(1) + ' W';
}

function perfTemp(value) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  return Number(value).toFixed(0) + ' °C';
}

function perfRate(value) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  return formatBytes(value) + '/s';
}

function perfDuration(seconds) {
  if (seconds == null || Number.isNaN(Number(seconds))) return '—';
  const value = Number(seconds);
  if (value > 0 && value < 1) return Math.round(value * 1000) + ' ms';
  return formatDuration(value * 1000);
}

function perfContext(tokens) {
  if (tokens == null || !Number.isFinite(Number(tokens))) return '—';
  return formatTokenCount(tokens) + ' tok';
}

function perfMs(milliseconds) {
  if (milliseconds == null || Number.isNaN(Number(milliseconds))) return '—';
  const value = Number(milliseconds);
  return value < 1000 ? Math.round(value) + ' ms' : formatDuration(value);
}

function perfDate(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function perfSetText(selector, text) {
  const element = $(selector);
  if (element) element.textContent = text;
}

function perfSpark(values) {
  const points = (values || [])
    .map((value, index) => [index, value])
    .filter(([, value]) => value != null && Number.isFinite(Number(value)));
  if (points.length < 2) return '<span class="perf-spark-empty">not enough samples</span>';
  let min = Math.min(...points.map((point) => point[1]));
  let max = Math.max(...points.map((point) => point[1]));
  if (max - min < 1e-9) {
    max = min + 1;
    min = Math.max(0, min - 1);
  }
  const last = Math.max(1, (values || []).length - 1);
  const coords = points
    .map(([index, value]) => {
      const x = (index / last) * 100;
      const y = 30 - ((value - min) / (max - min)) * 28;
      return x.toFixed(2) + ',' + y.toFixed(2);
    })
    .join(' ');
  return (
    '<svg class="perf-spark-svg" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true">' +
    '<polyline points="' + coords + '" vector-effect="non-scaling-stroke" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"></polyline>' +
    '</svg>'
  );
}

function perfChart(values, options = {}) {
  const points = (values || [])
    .map((value, index) => [index, value])
    .filter(([, value]) => value != null && Number.isFinite(Number(value)));
  if (points.length < 2) return '<span class="perf-spark-empty">not enough samples</span>';
  
  let min = Math.min(...points.map((point) => point[1]));
  let max = Math.max(...points.map((point) => point[1]));
  
  // Adjust min/max for better visualization
  if (max - min < 1e-9) {
    max = min + 1;
    min = Math.max(0, min - 1);
  }
  
  // Add padding to the min/max for better visualization
  const range = max - min;
  min -= range * 0.1;
  max += range * 0.1;
  
  const last = Math.max(1, (values || []).length - 1);
  const coords = points
    .map(([index, value]) => {
      const x = (index / last) * 100;
      const y = 30 - ((value - min) / (max - min)) * 28;
      return x.toFixed(2) + ',' + y.toFixed(2);
    })
    .join(' ');
  
  // Create SVG with labels and reference line
  const svg = 
    '<svg class="perf-chart-svg" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true">' +
    '<polyline points="' + coords + '" vector-effect="non-scaling-stroke" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"></polyline>' +
    '</svg>';
  
  // Add min/max labels and reference line if requested
  if (options.showLabels) {
    const minLabel = '<span class="perf-chart-label perf-chart-min">' + options.format(min) + '</span>';
    const maxLabel = '<span class="perf-chart-label perf-chart-max">' + options.format(max) + '</span>';
    return '<div class="perf-chart-container">' + minLabel + svg + maxLabel + '</div>';
  }
  
  return svg;
}

function renderPerfSparks(summary) {
  const container = $('#perfSparks');
  if (!container) return;
  const series = (summary && summary.series) || {};
  const rows = PERF_TRENDS.map((trend) => {
    const values = series[trend.key] || [];
    const present = values.filter((value) => value != null && Number.isFinite(Number(value)));
    const latest = present.length ? present[present.length - 1] : null;
    return (
      '<div class="perf-spark-row">' +
        '<span class="perf-spark-label">' + esc(trend.label) + '</span>' +
        '<span class="perf-spark-value">' + esc(trend.format(latest)) + '</span>' +
        '<span class="perf-spark-plot">' + perfSpark(values) + '</span>' +
      '</div>'
    );
  });
  container.innerHTML = rows.join('') || '<p class="muted">Waiting for samples…</p>';
}

function renderPerfVramChart(summary) {
  const container = $('#perfVramChart');
  if (!container) return;
  
  const series = (summary && summary.series) || {};
  const values = series.gpu_mem_used || [];
  
  if (values.length === 0) {
    container.innerHTML = '<p class="muted">Waiting for samples…</p>';
    return;
  }
  
  // Format the chart with min/max labels
  const chartHtml = perfChart(values, {
    showLabels: true,
    format: (value) => formatBytes(value)
  });
  
  container.innerHTML = chartHtml;
}

function renderPerfStats(summary) {
  const live = (summary && summary.live) || {};
  const averages = (summary && summary.averages) || {};

  perfSetText('#perfCpu', perfPct(live.cpu_pct));
  perfSetText(
    '#perfCpuSub',
    averages.cpu_pct == null
      ? 'System-wide busy time'
      : '15m avg ' + perfPct(averages.cpu_pct) + ' · load ' + (live.load1 == null ? '—' : Number(live.load1).toFixed(2))
  );

  perfSetText('#perfRss', live.rss_bytes == null ? '—' : formatBytes(live.rss_bytes));
  perfSetText(
    '#perfRssSub',
    averages.peak_rss_bytes == null
      ? 'App process tree'
      : '15m peak ' + formatBytes(averages.peak_rss_bytes) + ' · ' + (live.threads == null ? '—' : live.threads) + ' threads'
  );

  const aiBusy = Number(live.ai_processes) > 0 || Number(live.ai_rss_bytes) > 0;
  perfSetText('#perfAiRss', aiBusy ? formatBytes(live.ai_rss_bytes || 0) : '—');
  perfSetText(
    '#perfAiRssSub',
    aiBusy
      ? (live.ai_processes == null ? 0 : live.ai_processes) + ' processes · ' + perfPct(live.ai_cpu_pct) + ' CPU'
      : 'No AI processes running'
  );

  const vram = live.gpu_mem_used != null && live.gpu_mem_total
    ? formatBytes(live.gpu_mem_used) + ' / ' + formatBytes(live.gpu_mem_total)
    : 'GPU memory unavailable';
  perfSetText('#perfGpu', live.gpu_util == null ? '—' : perfPct(live.gpu_util));
  perfSetText(
    '#perfGpuSub',
    vram + ' · ' + (live.gpu_temp_c == null ? '—' : perfTemp(live.gpu_temp_c))
  );
}

function renderPerfMeta(summary) {
  const status = (summary && summary.status) || {};
  const db = status.db || {};
  const sampleSeconds = Number(S.settings.perf_sample_seconds) || 0;
  perfSetText('#perfStatusText', status.running ? 'Collecting' : 'Paused');
  const pill = $('#perfStatusPill');
  if (pill) {
    pill.classList.toggle('is-live', Boolean(status.running));
    pill.classList.toggle('is-paused', !status.running);
  }
  const meta = [];
  if (sampleSeconds) meta.push('every ' + sampleSeconds + 's');
  if (status.last_sample_at) meta.push('last sample ' + relativeTime(status.last_sample_at));
  if (db.samples) meta.push(db.samples.toLocaleString() + ' samples');
  if (db.bytes) meta.push(formatBytes(db.bytes));
  perfSetText('#perfSampleMeta', meta.join(' · ') || 'Waiting for samples…');
  perfSetText(
    '#perfSub',
    status.last_error
      ? 'Sampler warning: ' + status.last_error
      : 'Live app, AI, and host metrics from the background sampler.'
  );
  if (summary && summary.error) perfSetText('#perfSub', summary.error);
  const historyMeta = $('#perfHistoryMeta');
  const totals = ((summary && summary.totals) || {}).today || {};
  if (historyMeta) {
    historyMeta.textContent = totals.runs
      ? totals.runs + ' run' + (totals.runs === 1 ? '' : 's') + ' in the last 24h'
      : 'No runs tracked in the last 24h';
  }
}

function renderPerfModels(summary) {
  const container = $('#perfModels');
  if (!container) return;
  const models = (summary && summary.models) || [];
  if (!models.length) {
    container.innerHTML = '<p class="muted">No model timings yet. Run a handoff with the local AI or OpenCode.</p>';
    return;
  }
  const rows = models.map((model) => {
    const runs = Number(model.runs) || 0;
    const success = Number(model.success) || 0;
    const failed = Number(model.failed) || 0;
    const rate = success + failed ? Math.round((success / (success + failed)) * 100) + '%' : '—';
    return (
      '<tr>' +
        '<td><span class="perf-model-name">' + esc(model.model) + '</span></td>' +
        '<td>' + runs + '</td>' +
        '<td>' + esc(rate) + '</td>' +
        '<td>' + perfDuration(model.avg_wall_s) + '</td>' +
        '<td>' + (model.avg_tokens_per_second == null ? '—' : Math.round(model.avg_tokens_per_second) + ' tok/s') + '</td>' +
        '<td>' + perfContext(model.peak_context_tokens) + '</td>' +
        '<td>' + (model.avg_ttft_ms == null ? '—' : perfMs(model.avg_ttft_ms)) + '</td>' +
        '<td>' + esc(relativeTime(model.last_used)) + '</td>' +
      '</tr>'
    );
  });
  container.innerHTML =
    '<div class="table-wrap"><table class="data-table perf-table">' +
    '<thead><tr><th>Model</th><th>Runs</th><th>OK</th><th>Avg time</th><th>Speed</th><th>Peak ctx</th><th>TTFT</th><th>Last used</th></tr></thead>' +
    '<tbody>' + rows.join('') + '</tbody></table></div>';
}

function renderPerfRuns(summary) {
  const container = $('#perfRuns');
  if (!container) return;
  const runs = (summary && summary.runs) || [];
  if (!runs.length) {
    container.innerHTML = '<p class="muted">No tracked runs yet. Enable tracking, then run the queue.</p>';
    return;
  }
  const rows = runs.map((run) => {
    const models = (run.models || []).map((entry) => entry.model).filter(Boolean);
    const result = run.failed
      ? '<span class="perf-result is-failed">' + run.failed + ' failed</span>'
      : run.cancelled
        ? '<span class="perf-result is-cancelled">' + run.cancelled + ' cancelled</span>'
        : '<span class="perf-result is-ok">' + (run.success || 0) + ' ok</span>';
    return (
      '<tr>' +
        '<td><a class="link-btn" href="#history/' + Number(run.run_id) + '" data-perf-run="' + Number(run.run_id) + '">#' + Number(run.run_id) + '</a></td>' +
        '<td>' + esc(perfDate(run.finished_at || run.started_at)) + '</td>' +
        '<td>' + esc(run.engine || '—') + '</td>' +
        '<td>' + result + '</td>' +
        '<td>' + perfDuration(run.wall_s) + '</td>' +
        '<td>' + (run.peak_rss_bytes == null ? '—' : formatBytes(run.peak_rss_bytes)) + '</td>' +
        '<td>' + (run.peak_gpu_mem == null ? '—' : formatBytes(run.peak_gpu_mem)) + '</td>' +
        '<td>' + (run.tokens_per_second == null ? '—' : Math.round(run.tokens_per_second) + ' tok/s') + '</td>' +
        '<td>' + perfContext(run.peak_context_tokens) + '</td>' +
        '<td><span class="perf-run-models">' + esc(models.join(', ') || '—') + '</span></td>' +
      '</tr>'
    );
  });
  container.innerHTML =
    '<div class="table-wrap"><table class="data-table perf-table">' +
    '<thead><tr><th>Run</th><th>Finished</th><th>Engine</th><th>Result</th><th>Time</th><th>Peak RAM</th><th>GPU mem</th><th>Speed</th><th>Peak ctx</th><th>Models</th></tr></thead>' +
    '<tbody>' + rows.join('') + '</tbody></table></div>';
}

function renderPerfHealth(summary) {
  const container = $('#perfHealth');
  if (!container) return;
  const status = (summary && summary.status) || {};
  const db = status.db || {};
  const llama = S.llama || {};
  const rows = [
    ['Sampler', status.running ? 'Running' : 'Paused'],
    ['Last sample', status.last_sample_at ? relativeTime(status.last_sample_at) : '—'],
    ['Samples stored', db.samples == null ? '—' : Number(db.samples).toLocaleString()],
    ['Runs stored', db.runs == null ? '—' : Number(db.runs).toLocaleString()],
    ['Database', db.bytes == null ? '—' : formatBytes(db.bytes) + ' · perf.db'],
    ['llama.cpp', llama.state ? llama.state + (llama.model ? ' · ' + String(llama.model).split(/[\\/]/).pop() : '') : '—'],
  ];
  if (status.last_error) rows.push(['Last warning', status.last_error]);
  container.innerHTML = rows
    .map(
      ([label, value]) =>
        '<div class="perf-health-row"><span>' + esc(label) + '</span><strong>' + esc(value) + '</strong></div>'
    )
    .join('');
}

function renderPerformance(summary) {
  if (!summary) return;
  renderPerfStats(summary);
  renderPerfSparks(summary);
  renderPerfVramChart(summary);
  renderPerfMeta(summary);
  renderPerfModels(summary);
  renderPerfRuns(summary);
  renderPerfHealth(summary);
}

function renderPerfFailure(message) {
  perfSetText('#perfStatusText', 'Unavailable');
  const pill = $('#perfStatusPill');
  if (pill) {
    pill.classList.remove('is-live');
    pill.classList.add('is-paused');
  }
  perfSetText('#perfSub', message || 'Could not load performance data.');
  const container = $('#perfSparks');
  if (container) container.innerHTML = '<p class="muted">' + esc(message || 'Could not load performance data.') + '</p>';
}

async function loadPerformance() {
  const stamp = (S.perf.requestId || 0) + 1;
  S.perf.requestId = stamp;
  try {
    const data = await api('/api/performance/summary');
    if (stamp !== S.perf.requestId) return;
    if (!data || !data.enabled) {
      applyPerformanceVisibility();
      return;
    }
    S.perf.summary = data;
    S.perf.loaded = true;
    renderPerformance(data);
    const samples = data.status && Number(data.status.samples);
    if (S.tab === 'performance' && (!Number.isFinite(samples) || samples < 3)) {
      setTimeout(() => {
        if (S.tab === 'performance') loadPerformance();
      }, 6000);
    }
  } catch (error) {
    if (stamp !== S.perf.requestId) return;
    renderPerfFailure(error.message);
  }
}

function applyPerformanceState(live, current) {
  if (!S.perf.summary) return;
  S.perf.summary.live = live || S.perf.summary.live;
  S.perf.summary.current = current || S.perf.summary.current;
  if (S.runner && S.runner.state === 'running') {
    S.perf.summary.running = true;
  }
  if (S.tab === 'performance') renderPerfStats(S.perf.summary);
}

function applyPerformanceVisibility() {
  const enabled = Boolean(S.settings && S.settings.perf_enabled);
  const tab = $('#tabPerformance');
  if (tab) {
    tab.hidden = !enabled;
    if (!enabled) {
      tab.classList.remove('is-active');
      tab.setAttribute('aria-selected', 'false');
    }
  }
  if (!enabled && S.tab === 'performance') {
    applyTab('queue', false);
  }
}

async function exportPerformance() {
  const button = $('#perfExportBtn');
  setPending(button, true, 'Exporting…');
  try {
    const data = await api('/api/performance/export');
    downloadText('handoff-performance.json', JSON.stringify(data, null, 2), 'application/json');
    toast('Performance history exported.', 'success');
  } catch (error) {
    toast(error.message, 'error');
  } finally {
    setPending(button, false);
  }
}

function resetPerformance() {
  confirmDialog({
    title: 'Reset performance history?',
    text: 'Every sample, run summary, and model timing is deleted. This cannot be undone.',
    confirm: 'Reset history',
    danger: true,
    onConfirm: async () => {
      const data = await api('/api/performance/reset', { method: 'POST' });
      S.perf.summary = data.summary || null;
      if (S.perf.summary) renderPerformance(S.perf.summary);
      toast('Performance history reset.', 'success');
    },
  });
}

/* -- live events --------------------------------------------------------- */
function setConnected(live) {
  const badge = $('#connBadge');
  badge.classList.toggle('is-live', live);
  badge.classList.toggle('is-offline', !live);
  $('#connText').textContent = live ? 'Live' : 'Reconnecting';
  $('#navLiveDot').classList.toggle('is-live', live && (S.runner.state === 'running' || S.runner.state === 'stopping'));
}

function connectEvents() {
  if (S.es) S.es.close();
  const source = new EventSource('/api/run/stream');
  S.es = source;

  source.onopen = () => setConnected(true);
  source.onerror = () => setConnected(false);

  source.addEventListener('snapshot', (event) => {
    const data = JSON.parse(event.data);
    applyRunnerSnapshot(data, true);
  });

  source.addEventListener('status', (event) => {
    const data = JSON.parse(event.data);
    const wasRunning = S.runner.state === 'running' || S.runner.state === 'stopping';
    const previousRunId = S.runner.run ? S.runner.run.id : null;
    const previousId = previousApprovalId();
    S.runner = {
      state: data.state,
      run: data.run,
      current_item_id: data.current_item_id,
      pending_approval: null,
      tasks: data.tasks || S.runner.tasks || [],
      context: data.context || null,
    };
    setPendingApproval(data.pending_approval || null, previousId);
    if (data.state === 'idle') clearPartialLines();
    if (data.state === 'running' && data.run && data.run.id !== previousRunId) {
      rebuildTerminal([]);
      S.lastActiveItemId = null;
    }
    renderRunner();
    renderHero();
    renderQueue();
    renderHistory();
    setConnected(true);
    if (wasRunning && data.state === 'idle') loadHistory();
  });

  source.addEventListener('item', (event) => {
    const data = JSON.parse(event.data);
    const run = S.runner.run;
    if (!run) return;
    const index = run.items.findIndex((item) => item.id === data.item.id);
    if (index >= 0) {
      const previous = run.items[index];
      run.items[index] = { ...previous, ...data.item };
      if (previous.status !== data.item.status) {
        announce(data.item.filename + ' ' + data.item.status + '.');
      }
    } else {
      // A step appended to the active run (e.g. by an enqueue) has no local
      // copy yet; add it so later updates and the progress list see it.
      run.items.push(data.item);
      run.items.sort((a, b) =>
        (a.position - b.position) ||
        ((a.step_index || 0) - (b.step_index || 0)) ||
        (a.id - b.id));
    }
    run.completed_items = data.completed_items;
    if (data.completed_steps != null) run.completed_steps = data.completed_steps;
    S.runner.current_item_id = data.current_item_id;
    renderRunner();
    renderHero();
  });

  source.addEventListener('task_spawned', (event) => {
    upsertTask(JSON.parse(event.data));
  });

  source.addEventListener('task_status', (event) => {
    upsertTask(JSON.parse(event.data));
  });

  source.addEventListener('task_exit', (event) => {
    upsertTask(JSON.parse(event.data));
    const run = S.runner.run;
    if (run) notifyTaskFinished(run, JSON.parse(event.data));
  });

  source.addEventListener('task_output', (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (error) { return; }
    const task = (S.runner.tasks || []).find((entry) => entry.id === data.id);
    if (task) task.last_activity = data.ts;
    const panel = $('#taskOutput');
    if (panel && !panel.hidden && panel.dataset.taskId === data.id) {
      const pre = $('#taskOutputText');
      if (pre) {
        if (pre.textContent === '(no output yet)') pre.textContent = '';
        pre.textContent += (data.text || '') + '\n';
        pre.scrollTop = pre.scrollHeight;
      }
    }
  });

  source.addEventListener('log', (event) => {
    const entry = JSON.parse(event.data);
    dropPartial(entry.item_id);
    appendLog(entry);
  });

  source.addEventListener('log_partial', (event) => {
    const data = JSON.parse(event.data);
    if (!data || !data.text) return;
    const stream = data.stream || 'stdout';
    const key = String(data.item_id) + ':' + stream;
    const terminal = $('#terminal');
    let line = S.partialLines.get(key);
    if (!line || !line.isConnected) {
      const empty = terminal.querySelector('.terminal-empty');
      if (empty) empty.remove();
      line = makeLogLine({ ts: data.ts, text: '', stream });
      line.classList.add('log-partial');
      terminal.append(line);
      S.partialLines.set(key, line);
    }
    line.querySelector('.log-text').textContent = data.text;
    if ($('#autoScroll').checked && S.autoScrollPinned) {
      terminal.scrollTop = terminal.scrollHeight;
    }
  });

  source.addEventListener('approval', (event) => {
    const data = JSON.parse(event.data);
    setPendingApproval(data, previousApprovalId());
    renderApproval();
  });

  source.addEventListener('review', (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (error) { return; }
    if (!data || !data.approval_id) return;
    
    // Handle command review events beyond just 'approval' kind
    if (data.kind === 'command-review') {
      renderCommandReviewPanel(data);
      return;
    }
    
    // Keep original approval handling for backward compatibility
    if (data.kind !== 'approval') return;
    
    const pending = S.runner.pending_approval;
    // Only the currently pending approval may show a verdict. A verdict for
    // an already-resolved or superseded approval must never leak into the
    // next approval card, even if it arrives late.
    if (!pending || pending.id !== data.approval_id) return;
    S.pendingReview = data;
    renderApproval();
  });

  source.addEventListener('tool', (event) => {
    const data = JSON.parse(event.data);
    if (data && data.item_id != null) S.runner.tool_item_id = data.item_id;
  });

  source.addEventListener('context', (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (error) { return; }
    if (!data) return;
    S.runner.context = data;
    renderRunContext();
  });

  source.addEventListener('run', (event) => {
    const data = JSON.parse(event.data);
    applyRunFinished(data.run);
  });

  source.addEventListener('service', (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (error) { return; }
    if (!data || !data.id) return;
    const plugin = (S.plugins || []).find((entry) => entry.id === data.id);
    if (!plugin) return;
    plugin.status = data.status;
    if ($('#pluginServices')) renderPlugins();
    
    // Check if this is the command review plugin and update panel visibility
    if (data.id === 'command-review') {
      setTimeout(checkPluginStatus, 100); // Delay to ensure state is updated
    }
  });

  source.addEventListener('llama', (event) => {
    S.llama = JSON.parse(event.data);
    renderLlama();
    renderEngineCard();
  });

  source.addEventListener('llama_log', (event) => {
    const data = JSON.parse(event.data);
    S.llamaLastLog = data.text;
    renderLlama();
  });

  source.addEventListener('llama_install', (event) => {
    renderInstallerState(JSON.parse(event.data));
  });

  source.addEventListener('model_download', (event) => {
    renderModelDownload(JSON.parse(event.data));
  });

  source.addEventListener('perf', (event) => {
    let data;
    try { data = JSON.parse(event.data); } catch (error) { return; }
    if (data && data.run_finished != null) {
      loadPerformance();
      return;
    }
    if (data && data.live) applyPerformanceState(data.live, data.current);
  });
}

function applyRunnerSnapshot(data, rebuild) {
  const wasRunning = S.runner.state === 'running' || S.runner.state === 'stopping';
  const previousId = previousApprovalId();
  S.runner = {
    state: data.state,
    run: data.run,
    current_item_id: data.current_item_id,
    pending_approval: null,
    tasks: data.tasks || [],
    context: data.context || null,
  };
  setPendingApproval(data.pending_approval || null, previousId);
  if (rebuild) rebuildTerminal(data.logs || []);
  renderRunner();
  renderHero();
  renderEngineCard();
  renderQueue();
  if (!S.seenSnapshot) {
    S.seenSnapshot = true;
    if (data.state === 'running' && S.tab === 'queue') setTab('runner');
  }
  if (wasRunning && data.state === 'idle') loadHistory();
}

function applyRunFinished(run) {
  if (!run) return;
  clearPartialLines();
  S.runner.run = run;
  S.runner.state = 'idle';
  S.runner.current_item_id = null;
  S.runner.pending_approval = null;
  S.runner.tasks = run.tasks || S.runner.tasks || [];
  S.runner.context = null;
  renderRunner();
  renderHero();
  renderQueue();
  loadHistory();
  refreshFilesQuiet();
  notifyRunFinished(run);
  announce('Run ' + run.id + ' ' + run.status + '.');
  if (run.status === 'success') toast('Run #' + run.id + ' finished successfully.', 'success', {
    action: { label: 'History', onClick: () => setTab('history') },
  });
  else if (run.status === 'cancelled') toast('Run #' + run.id + ' was stopped.', 'info');
  else toast('Run #' + run.id + ' failed. Open history for details.', 'error', {
    action: { label: 'Open history', onClick: () => setTab('history') },
  });
  // Hide the status bar when run is finished
  const statusBar = $('#runnerStatusBar');
  if (statusBar) {
    statusBar.hidden = true;
    statusBar.classList.remove('is-active');
  }
}

/* -- history ------------------------------------------------------------- */
const HISTORY_PAGE_SIZE = 50;
const HISTORY_MAX_ROWS = 500;

async function loadHistory(force = false) {
  try {
    // Load the initial page of history
    const data = await api('/api/history?limit=' + HISTORY_PAGE_SIZE);
    S.history = data.runs || [];
    S.historyLoaded = true;
    renderHistory();
  } catch (error) {
    if (force) toast(error.message, 'error');
  }
}

function loadMoreHistory() {
  // Load more history in chunks
  if (S.history.length >= HISTORY_MAX_ROWS || S.historyLimit >= HISTORY_MAX_ROWS) return;
  
  S.historyLimit = Math.min(HISTORY_MAX_ROWS, S.historyLimit + HISTORY_PAGE_SIZE);
  api('/api/history?limit=' + S.historyLimit).then(data => {
    S.history = data.runs || [];
    renderHistory();
  }).catch(error => {
    toast(error.message, 'error');
  });
}

function historySubtitle(run) {
  const engine = runEngineLabel(run);
  const command = String(run.command_template || '');
  if (command && !command.startsWith(engine)) return engine + ' · ' + command;
  return command || engine;
}

function historyMatches(run, filter) {
  if (!filter) return true;
  const haystack = [
    String(run.id),
    run.status,
    runEngineLabel(run),
    run.command_template || '',
    runDate(run.started_at),
    ...(run.items || []).flatMap((item) => [item.filename, item.note || '']),
  ].join(' ').toLowerCase();
  return haystack.includes(filter);
}

function historyCounts() {
  return {
    all: S.history.length,
    success: S.history.filter((run) => run.status === 'success').length,
    failed: S.history.filter((run) => run.status === 'failed').length,
    cancelled: S.history.filter((run) => run.status === 'cancelled').length,
  };
}

function renderHistoryFilters() {
  const container = $('#historyFilters');
  if (!container) return;
  const counts = historyCounts();
  const options = [
    ['all', 'All', counts.all],
    ['success', 'Success', counts.success],
    ['failed', 'Failed', counts.failed],
    ['cancelled', 'Cancelled', counts.cancelled],
  ];
  container.innerHTML = options.map(([value, label, count]) =>
    '<button class="filter-chip' + (S.historyStatus === value ? ' is-active' : '') + '" type="button" data-history-status="' + value + '" aria-pressed="' + (S.historyStatus === value) + '">' +
      esc(label) + ' <span>' + count + '</span></button>'
  ).join('');
}

function renderHistory() {
  const list = $('#historyList');
  const empty = $('#historyEmpty');
  const filterEmpty = $('#historyFilterEmpty');
  if (!list) return;
  
  // Keep filters sticky - use the same filter and status as before
  const filter = S.historyFilter.trim().toLowerCase();
  const runs = S.history.filter((run) => {
    if (S.historyStatus !== 'all' && run.status !== S.historyStatus) return false;
    return historyMatches(run, filter);
  });

  renderHistoryFilters();
  list.innerHTML = '';
  const hasHistory = S.history.length > 0;
  empty.hidden = hasHistory;
  filterEmpty.hidden = !(hasHistory && runs.length === 0);
  $('#historyFilterText').textContent = 'No runs match' + (filter ? ' “' + S.historyFilter.trim() + '”' : '') + '.';
  list.hidden = runs.length === 0;

  const totalHandoffs = S.history.reduce((sum, run) => sum + (run.total_items || 0), 0);
  const successItems = S.history.reduce((sum, run) => sum + (run.success_count || 0), 0);
  const finished = S.history.filter((run) => run.finished_at);
  const durations = finished.map(durationOf).filter((value) => value != null);
  const rate = totalHandoffs ? Math.round((successItems / totalHandoffs) * 100) : 0;
  const medianDuration = median(durations);
  let summary;
  if (!S.history.length) summary = 'Every run, with full output.';
  else if (S.historyStatus !== 'all' || filter) summary = runs.length + ' of ' + S.history.length + ' runs shown';
  else summary = S.history.length + ' run' + (S.history.length === 1 ? '' : 's') + ' · ' +
    totalHandoffs + ' handoffs · ' + rate + '% success' +
    (medianDuration != null ? ' · median ' + formatDuration(medianDuration) : '');
  $('#historySummary').textContent = summary;

  const clear = $('#clearHistoryBtn');
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  if (clear) {
    clear.disabled = running || !S.history.length;
    clear.title = running ? 'Stop the current run before clearing history' : 'Delete every recorded run';
  }
  
  // Implement bounded scroll region with Load more as fallback
  const more = $('#historyMoreBtn');
  if (more) {
    // Show load more button when we haven't reached maximum rows or limit
    more.hidden = S.history.length < HISTORY_PAGE_SIZE || S.history.length >= HISTORY_MAX_ROWS;
  }

  // Only render up to the maximum rows to keep the scroll region bounded
  const visibleRuns = runs.slice(0, HISTORY_MAX_ROWS);
  
  visibleRuns.forEach((run) => {
    const row = document.createElement('div');
    row.className = 'history-row';
    row.dataset.runId = run.id;
    row.tabIndex = 0;
    row.setAttribute('role', 'button');
    row.setAttribute('aria-label', 'Run #' + run.id + ', ' + run.status + ', ' + run.total_items + ' files');
    const success = run.success_count || 0;
    const failed = run.failed_count || 0;
    const cancelled = run.cancelled_count || 0;
    const skipped = run.skipped_count || 0;
    const chips = [
      success ? '<span class="count-chip ok">' + success + ' ok</span>' : '',
      failed ? '<span class="count-chip bad">' + failed + ' failed</span>' : '',
      cancelled ? '<span class="count-chip warn">' + cancelled + ' stopped</span>' : '',
      skipped ? '<span class="count-chip">' + skipped + ' skipped</span>' : '',
    ].join('');
    row.innerHTML =
      '<div class="history-main">' +
        '<span class="pill is-' + esc(run.status) + '">' + esc(run.status) + '</span>' +
        '<div class="history-title-wrap">' +
          '<div class="history-title">Run #' + run.id + ' <span>· ' + run.total_items + ' file' + (run.total_items === 1 ? '' : 's') + '</span></div>' +
          '<div class="history-sub">' + esc(historySubtitle(run)) + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="history-meta">' + esc(runDate(run.started_at)) + ' · ' + formatDuration(durationOf(run)) + '</div>' +
      '<div class="history-counts">' + chips + '</div>' +
      '<div class="history-actions">' +
        '<button class="icon-btn xs" type="button" data-history-action="export" title="Export log" aria-label="Export log for run ' + run.id + '">' + icon('download') + '</button>' +
        '<button class="icon-btn xs is-danger" type="button" data-history-action="delete" title="Delete run" aria-label="Delete run ' + run.id + '"' + (running && S.runner.run && S.runner.run.id === run.id ? ' disabled' : '') + '>' + icon('trash') + '</button>' +
        '<span class="history-chevron" aria-hidden="true">' + icon('chevronRight') + '</span>' +
      '</div>';
    list.append(row);
  });
  
  // Add scroll event listener to implement chunked append
  if (list) {
    const handleScroll = () => {
      // Only load more when we're near the bottom and haven't reached maximum
      if (S.history.length < S.historyLimit && 
          list.scrollHeight - list.scrollTop - list.clientHeight < 100 && 
          !more.hidden) {
        loadMoreHistory();
      }
    };
    
    // Remove any existing scroll listeners to prevent duplicates
    list.removeEventListener('scroll', handleScroll);
    list.addEventListener('scroll', handleScroll);
  }
  
  // Add click handler for Load more button
  if (more) {
    more.addEventListener('click', () => {
      loadMoreHistory();
    });
  }
  
  // Ensure we don't exceed maximum rows in the UI
  if (S.history.length > HISTORY_MAX_ROWS) {
    S.history = S.history.slice(0, HISTORY_MAX_ROWS);
    renderHistory();
  }
}

function formatLogs(logs) {
  return logs.length
    ? logs.map((log) => '[' + clock(log.ts) + '] ' + log.text).join('\n')
    : '(no output recorded)';
}

function buildHistoryItem(item, run, totalSteps) {
  const details = document.createElement('details');
  details.className = 'history-item is-' + item.status + (totalSteps ? ' is-substep' : '');
  details.dataset.itemId = item.id;
  const summary = document.createElement('summary');
  const duration = item.started_at && item.finished_at
    ? formatDuration(new Date(item.finished_at) - new Date(item.started_at))
    : '';
  const label = totalSteps
    ? (item.step_index || 0) + '/' + totalSteps + ' · ' + (item.title || item.filename)
    : item.filename;
  summary.innerHTML =
    '<span class="pill is-' + esc(item.status) + '">' + esc(item.status) + '</span>' +
    '<span class="hi-name"></span>' +
    (item.model ? '<span class="hi-model"></span>' : '') +
    '<span class="item-note"></span>' +
    '<span class="hi-duration">' + esc(duration) + '</span>';
  $('.hi-name', summary).textContent = label;
  if (item.model) {
    const model = $('.hi-model', summary);
    model.textContent = shortModel(item.model);
    model.title = item.model;
  }
  $('.item-note', summary).textContent = item.note || (item.exit_code != null ? 'exit ' + item.exit_code : '');
  const pre = document.createElement('pre');
  pre.textContent = '';
  pre.dataset.loaded = '0';
  const loadLogs = async () => {
    if (pre.dataset.loaded === '1') return;
    pre.dataset.loaded = '1';
    pre.textContent = 'Loading output…';
    try {
      const logData = await api('/api/history/' + run.id + '/items/' + item.id + '/logs');
      pre.textContent = formatLogs(logData.logs || []);
    } catch (error) {
      pre.dataset.loaded = '0';
      pre.textContent = '(could not load output: ' + error.message + ')';
    }
  };
  details.addEventListener('toggle', () => {
    if (details.open) loadLogs();
  });
  details.append(summary, pre);
  if (item.status !== 'success') {
    details.open = true;
    loadLogs();
  }
  return details;
}

async function openRunDetail(runId) {
  try {
    const data = await api('/api/history/' + runId + '?lazy=1');
    const run = data.run;
    const body = document.createElement('div');
    body.innerHTML =
      '<div class="detail-summary">' +
        '<div class="detail-stat"><span>Status</span><strong>' + esc(run.status) + '</strong></div>' +
        '<div class="detail-stat"><span>Started</span><strong>' + esc(runDate(run.started_at)) + '</strong></div>' +
        '<div class="detail-stat"><span>Duration</span><strong>' + formatDuration(durationOf(run)) + '</strong></div>' +
        '<div class="detail-stat"><span>Engine</span><strong>' + esc(runEngineLabel(run)) + '</strong></div>' +
      '</div>' +
      '<div class="detail-path"><span>Working directory</span><code>' + esc(run.workdir || '—') + '</code></div>' +
      '<div class="detail-toolbar">' +
        '<button class="link-btn" type="button" id="expandFailedBtn">Expand failed</button>' +
        '<button class="link-btn" type="button" id="collapseAllBtn">Collapse all</button>' +
        '<button class="link-btn" type="button" id="jumpFailureBtn">Jump to first failure</button>' +
      '</div>' +
      '<div class="history-items"></div>';

    const wrap = $('.history-items', body);
    const parents = run.items.filter((item) => !item.parent_id);
    const children = new Map();
    run.items.filter((item) => item.parent_id).forEach((item) => {
      if (!children.has(item.parent_id)) children.set(item.parent_id, []);
      children.get(item.parent_id).push(item);
    });

    parents.forEach((parent) => {
      const steps = children.get(parent.id) || [];
      if (!steps.length) {
        wrap.append(buildHistoryItem(parent, run, 0));
        return;
      }
      const heading = document.createElement('div');
      heading.className = 'history-group';
      heading.innerHTML =
        '<span class="pill is-' + esc(parent.status) + '">' + esc(parent.status) + '</span>' +
        '<span class="hi-name"></span>' +
        '<span class="history-group-count">' + steps.length + ' steps</span>';
      $('.hi-name', heading).textContent = parent.filename;
      wrap.append(heading);
      steps.forEach((step) => wrap.append(buildHistoryItem(step, run, steps.length)));
    });

    const files = [...new Set(parents.map((item) => item.filename))];

    openModal({
      title: 'Run #' + run.id,
      subtitle: (run.command_template || '') + ' · ' + (run.workdir || ''),
      body,
      wide: true,
      focus: 'close',
      footer:
        '<button class="btn btn-secondary" id="exportRunBtn" type="button">' + icon('download') + 'Export log</button>' +
        '<button class="btn btn-secondary" id="rerunRunBtn" type="button">' + icon('refresh') + 'Re-run ' + files.length + ' file' + (files.length === 1 ? '' : 's') + '</button>' +
        '<button class="btn btn-danger" id="deleteRunBtn" type="button">' + icon('trash') + 'Delete run</button>' +
        '<span class="spacer"></span>' +
        '<button class="btn btn-secondary" data-close type="button">Close</button>',
      onMount(root) {
        $('#exportRunBtn', root).addEventListener('click', () => exportRun(run));
        $('#rerunRunBtn', root).addEventListener('click', () => rerunFrom(run));
        $('#deleteRunBtn', root).addEventListener('click', () => confirmDeleteRun(run));
        const details = $$('.history-item', root);
        $('#expandFailedBtn', root).addEventListener('click', () => {
          details.filter((node) => node.className.includes('is-failed')).forEach((node) => { node.open = true; });
        });
        $('#collapseAllBtn', root).addEventListener('click', () => details.forEach((node) => { node.open = false; }));
        $('#jumpFailureBtn', root).addEventListener('click', () => {
          const failed = details.find((node) => node.querySelector('.pill.is-failed'));
          if (failed) {
            failed.open = true;
            failed.scrollIntoView({ block: 'nearest' });
          } else {
            toast('This run has no failed steps.', 'info');
          }
        });
      },
    });
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function exportRun(run) {
  let fullRun = run;
  if (!fullRun.logs || !fullRun.logs.length) {
    try {
      const data = await api('/api/history/' + run.id);
      fullRun = data.run;
    } catch (error) {
      toast(error.message, 'error');
      return;
    }
  }
  const lines = [
    'Handoff Runner — Run #' + fullRun.id,
    'Status: ' + fullRun.status,
    'Started: ' + fullRun.started_at,
    'Finished: ' + (fullRun.finished_at || '—'),
    'Engine: ' + runEngineLabel(fullRun),
    'Command: ' + (fullRun.command_template || ''),
    'Workdir: ' + (fullRun.workdir || ''),
    '',
  ];
  (fullRun.items || []).forEach((item) => {
    lines.push('=== ' + item.filename + ' [' + item.status + '] ===');
    if (item.note) lines.push('Note: ' + item.note);
    if (item.exit_code != null) lines.push('Exit code: ' + item.exit_code);
    const logs = (fullRun.logs || []).filter((log) => log.item_id === item.id);
    logs.forEach((log) => lines.push('[' + clock(log.ts) + '] ' + log.text));
    lines.push('');
  });
  downloadText('handoff-run-' + fullRun.id + '.log', lines.join('\n'));
  toast('Log exported.', 'success');
}

async function exportRunById(runId) {
  try {
    const data = await api('/api/history/' + runId);
    await exportRun(data.run);
  } catch (error) {
    toast(error.message, 'error');
  }
}

function confirmDeleteRun(run) {
  if (S.runner.state === 'running' || S.runner.state === 'stopping') {
    if (S.runner.run && S.runner.run.id === run.id) {
      toast('Stop the current run before deleting it.', 'info');
      return;
    }
  }
  confirmDialog({
    title: 'Delete run #' + run.id + '?',
    text: 'This deletes the recorded run and all of its output. Handoff files are untouched.',
    confirm: 'Delete run',
    danger: true,
    async onConfirm() {
      await api('/api/history/' + run.id, { method: 'DELETE' });
      closeModal(true);
      await loadHistory(true);
      toast('Run #' + run.id + ' deleted.', 'success');
    },
  });
}

/* -- settings ------------------------------------------------------------ */
function populateSettings(force = false) {
  if (S.settingsPopulated && !force) {
    updateEnginePanels();
    renderSettingsSafety();
    return;
  }
  
  const form = $('#settingsForm');
  if (!form) return;
  
  Object.entries(S.settings).forEach(([key, value]) => {
    const element = form.elements[key];
    if (!element) return;
    if (element.type === 'checkbox') element.checked = Boolean(value);
    else element.value = value == null ? '' : value;
  });
  
  const apiKey = form.elements.api_key;
  if (apiKey) {
    apiKey.value = '';
    apiKey.placeholder = S.settings.api_key_set ? 'Saved key — leave blank to keep' : 'Optional bearer token';
  }
  
  setEngineUI(S.settings.engine || 'opencode');
  renderCliPresets();
  renderOpenCodeMeta();
  renderLlama();
  renderSettingsSafety();
  renderApiMeta();
  renderLlamaInstaller();
  renderModelDownload(S.modelDownload);
  updateEnginePanels();
  renderRetentionControls();
  loadModelProfiles();
  applyPerformanceVisibility();
  S.settingsPopulated = true;
  captureSettingsSnapshot();
  setDirty(false);
  // Initialize scrollspy after settings are populated
  initSettingsScrollspy();
  
  // Initialize retention policy visibility
  initRetentionPolicyVisibility();
  
  // Initialize retention policy visibility
  initRetentionPolicyVisibility();
}

async function loadModelProfiles() {
  let data;
  try {
    data = await api('/api/model-profiles');
  } catch (error) {
    return; // Profiles are optional.
  }
  S.modelProfiles = data.profiles || {};
  const select = $('#modelProfileSelect');
  if (!select) return;
  const chosen = select.value;
  select.innerHTML = '<option value="">Custom / saved settings</option>';
  Object.entries(S.modelProfiles).forEach(([id, profile]) => {
    const option = document.createElement('option');
    option.value = id;
    option.textContent = profile.label && profile.label !== id ? profile.label + ' · ' + id : id;
    select.appendChild(option);
  });
  if (chosen && S.modelProfiles[chosen]) select.value = chosen;
  else if (data.active && S.modelProfiles[data.active]) select.value = data.active;

  const hint = $('#modelProfileHint');
  if (!hint) return;
  const errors = data.errors || [];
  if (errors.length) {
    hint.textContent = 'Profile file: ' + errors[0];
  } else if (data.active && S.modelProfiles[data.active]) {
    hint.textContent = 'Active profile "' + data.active + '" applies at startup. File: ' + (data.path || '');
  } else {
    hint.textContent = 'Profiles fill the engine and model fields. They live in data/model-profiles.json, which git ignores.';
  }
}

function applyModelProfile(profile) {
  const form = $('#settingsForm');
  if (!form || !profile) return;
  const values = Object.assign({}, profile.settings || {});
  if (profile.engine) values.engine = profile.engine;
  Object.entries(values).forEach(([key, value]) => {
    const element = form.elements[key];
    if (!element) return;
    if (element.type === 'checkbox') element.checked = String(value) === '1' || value === true;
    else element.value = value == null ? '' : value;
  });
  if (values.engine) setEngineUI(values.engine);
  refreshDirty();
  renderSettingsSafety();
  renderLlama();
  renderApiMeta();
  updateEnginePanels();
}

function renderRetentionControls() {
  const form = $('#settingsForm');
  if (!form) return;
  const modeField = form.elements.backup_retention_mode;
  const mode = modeField ? modeField.value : 'keep_all';
  if (form.elements.max_backups) {
    form.elements.max_backups.disabled = mode !== 'keep_last';
  }
  if (form.elements.backup_retention_days) {
    form.elements.backup_retention_days.disabled = mode !== 'keep_days';
  }
}

function displayEngine(engine) {
  const options = $$('.engine-option[data-engine]');
  const saved = options.find((button) => button.dataset.engine === engine);
  if (saved && !saved.disabled) return { engine, usable: true };
  const fallback = options.find((button) => button.dataset.engine === 'preview' && !button.disabled)
    || options.find((button) => !button.disabled)
    || null;
  return { engine: fallback ? fallback.dataset.engine : engine, usable: false };
}

function setEngineUI(engine) {
  const input = $('#engineInput');
  if (input) input.value = engine;
  const display = displayEngine(engine).engine;
  $$('.engine-option').forEach((button) => {
    const selected = button.dataset.engine === display;
    button.classList.toggle('is-selected', selected);
    button.setAttribute('aria-pressed', selected ? 'true' : 'false');
  });
  const description = $('#engineDescription');
  if (description) {
    const selected = $$('.engine-option').find((button) => button.dataset.engine === display);
    const small = selected ? selected.querySelector('small') : null;
    description.textContent = small ? small.textContent : '';
  }
  updateEnginePanels();
}

function applyEngineCollapsed(collapsed) {
  const body = $('#engineBody');
  const button = $('#engineCollapseBtn');
  if (body) body.hidden = collapsed;
  if (button) {
    button.setAttribute('aria-expanded', String(!collapsed));
    button.innerHTML = icon(collapsed ? 'chevronDown' : 'chevronUp');
    button.title = collapsed ? 'Expand engine settings' : 'Collapse engine settings';
  }
}

function applyBackupsCollapsed(collapsed) {
  const body = $('#backupsBody');
  const button = $('#backupsCollapseBtn');
  if (body) body.hidden = collapsed;
  if (button) button.setAttribute('aria-expanded', String(!collapsed));
}

function applyPluginsCollapsed(collapsed) {
  const body = $('#pluginsBody');
  const button = $('#pluginsCollapseBtn');
  if (body) body.hidden = collapsed;
  if (button) {
    button.setAttribute('aria-expanded', String(!collapsed));
    button.innerHTML = icon(collapsed ? 'chevronDown' : 'chevronUp');
    button.title = collapsed ? 'Expand plugins settings' : 'Collapse plugins settings';
  }
}

function updateEnginePanels() {
  const engine = $('#engineInput') ? $('#engineInput').value : 'opencode';
  const resolved = displayEngine(engine);
  $$('[data-engine-panel]').forEach((panel) => {
    panel.hidden = panel.dataset.enginePanel !== resolved.engine;
  });
  const note = $('#engineUnavailableNote');
  if (note) {
    note.hidden = resolved.usable;
    if (!resolved.usable) {
      note.textContent = 'The saved engine “' + engine + '” is unavailable. Pick another engine before running.';
    }
  }
}

function renderSettingsSafety() {
  const form = $('#settingsForm');
  if (!form) return;
  const auto = form.elements.opencode_auto;
  const autoNote = $('#autoSafetyNote');
  if (autoNote) autoNote.hidden = !(auto && auto.checked);

  const plan = form.elements.plan_then_code;
  const planOn = Boolean(plan && plan.checked);
  document.querySelectorAll('[data-plan-only]').forEach((field) => {
    field.hidden = !planOn;
  });

  const stepModels = form.elements.enable_step_models;
  const stepModelsAllRow = $('#stepModelsAllRow');
  if (stepModelsAllRow) stepModelsAllRow.hidden = !(stepModels && stepModels.checked);

  const backups = form.elements.backup_before_run;
  const backupPerSubstepRow = $('#backupPerSubstepRow');
  if (backupPerSubstepRow) backupPerSubstepRow.hidden = !(backups && backups.checked);

  const approval = form.elements.tool_approval_mode;
  const approvalNote = $('#approvalSafetyNote');
  if (approvalNote) approvalNote.hidden = !(approval && approval.value === 'never');

  const sandboxNote = $('#sandboxNote');
  const sandboxRow = $('#sandboxRow');
  // The controls apply inside containers as well: the image ships bubblewrap
  // and the app confines each command there, same as on bare metal.
  if (sandboxRow) sandboxRow.hidden = false;
  if (sandboxNote) {
    const available = S.sandbox ? S.sandbox.available !== false : true;
    const on = form.elements.sandbox_runs ? form.elements.sandbox_runs.checked : false;
    sandboxNote.className = 'safety-note' + (available ? ' is-ok' : ' is-warning');
    sandboxNote.hidden = false;
    if (available) {
      sandboxNote.textContent = on ? 'bubblewrap detected. Commands are confined to the working directory.' : 'bubblewrap detected. Turn this on to confine agents.';
    } else {
      sandboxNote.textContent = 'bubblewrap was not found. Runs continue without confinement, even when this is on.';
    }
  }
}

function setDirty(dirty) {
  S.settingsDirty = dirty;
  ['saveState'].forEach((id) => {
    const label = document.getElementById(id);
    if (!label) return;
    label.textContent = dirty ? 'Unsaved changes' : 'All changes saved';
    label.classList.toggle('is-dirty', dirty);
  });
  const savebar = $('#settingsSavebar');
  if (savebar) {
    savebar.classList.toggle('is-dirty', dirty);
    savebar.classList.toggle('hidden', !dirty);
  }
  const discard = $('#discardBtn');
  if (discard) discard.disabled = !dirty;
}

function settingsFormValues() {
  const form = $('#settingsForm');
  const values = {};
  if (!form) return values;
  Array.from(form.elements).forEach((element) => {
    if (!element.name) return;
    if (element.type === 'checkbox') values[element.name] = element.checked ? '1' : '0';
    else if (element.type === 'radio') {
      if (element.checked) values[element.name] = element.value;
    } else values[element.name] = element.value;
  });
  return values;
}

function captureSettingsSnapshot() {
  S.savedFormValues = settingsFormValues();
}

function refreshDirty() {
  const saved = S.savedFormValues || {};
  const current = settingsFormValues();
  const keys = new Set([...Object.keys(saved), ...Object.keys(current)]);
  let dirty = false;
  for (const key of keys) {
    if ((saved[key] ?? '') !== (current[key] ?? '')) {
      dirty = true;
      break;
    }
  }
  setDirty(dirty);
}

// Initialize scrollspy and save bar behavior
function initSettingsScrollspy() {
  const settingsForm = $('#settingsForm');
  if (!settingsForm) return;

  const savebar = $('#settingsSavebar');
  if (!savebar) return;

  // Get the sticky header height (topbar)
  const topbar = document.querySelector('.topbar');
  const topbarHeight = topbar ? topbar.offsetHeight : 0;
  
  // Get the save bar height
  const savebarHeight = savebar.offsetHeight;
  
  // Keep track of which section is active
  let activeSection = null;
  
  // Set up IntersectionObserver for scrollspy
  const observer = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if (entry.isIntersecting) {
        // Find the corresponding jump button
        const sectionId = entry.target.id;
        const jumpButton = document.querySelector(`[data-settings-jump="${sectionId}"]`);
        
        if (jumpButton && activeSection !== sectionId) {
          // Remove active class from all buttons
          $$('[data-settings-jump]').forEach(btn => {
            btn.classList.remove('is-active');
          });
          
          // Add active class to current button
          jumpButton.classList.add('is-active');
          activeSection = sectionId;
        }
      }
    });
  }, {
    root: null,
    rootMargin: `-${topbarHeight + savebarHeight}px 0px -${savebarHeight}px 0px`,
    threshold: 0.3
  });

  // Observe all setting sections
  $$('[id^="settings-"]').forEach(section => {
    observer.observe(section);
  });

}

// Handle retention policy visibility
function initRetentionPolicyVisibility() {
  const retentionModeSelect = $('#backupRetentionMode');
  if (!retentionModeSelect) return;

  // Get the field containers
  const maxBackupsField = $('#maxBackups').closest('.field-grid.two > .field');
  const backupRetentionDaysField = $('#backupRetentionDays').closest('.field-grid.two > .field');

  // Hide all fields initially to make sure they're hidden if needed
  if (maxBackupsField) maxBackupsField.style.display = 'none';
  if (backupRetentionDaysField) backupRetentionDaysField.style.display = 'none';

  // Function to update visibility based on selected policy
  function updateRetentionPolicyVisibility() {
    const selectedValue = retentionModeSelect.value;
    
    if (maxBackupsField) maxBackupsField.style.display = selectedValue === 'keep_last' ? 'block' : 'none';
    if (backupRetentionDaysField) backupRetentionDaysField.style.display = selectedValue === 'keep_days' ? 'block' : 'none';
  }

  // Initial update
  updateRetentionPolicyVisibility();

  // Listen for changes to the retention mode
  retentionModeSelect.addEventListener('change', updateRetentionPolicyVisibility);
}

// Hide save bar after save or discard with animation
function hideSaveBar() {
  const savebar = $('#settingsSavebar');
  if (savebar) {
    savebar.classList.remove('is-dirty');
    savebar.classList.add('hidden');
  }
}


function renderCliPresets() {
  const container = $('#cliPresets');
  if (!container) return;
  const presets = [{ label: 'Preview (cat)', command: 'cat {file}' }];
  S.detected.forEach((cli) => presets.push({ label: cli.label, command: cli.preset }));
  container.innerHTML = presets.map((preset) =>
    '<button class="chip" type="button" data-preset="' + esc(preset.command) + '">' +
      '<span class="dot"></span>' + esc(preset.label) +
    '</button>'
  ).join('') || '<span class="chip is-muted">No CLIs detected</span>';
}

async function loadOpenCodeModels(force) {
  const note = $('#opencodeAuth');
  if (note && !S.opencodeModels.length) note.textContent = 'Checking your OpenCode Go models…';
  try {
    const data = await api('/api/opencode/models' + (force ? '?refresh=1' : ''));
    S.opencodeModels = data.models || [];
    S.opencodeAuth = data.auth || [];
    S.opencodeTotal = data.total || 0;
    renderOpenCodeMeta();
    return true;
  } catch (error) {
    S.opencodeModels = [];
    S.opencodeAuth = [];
    renderOpenCodeMeta();
    if (note) note.textContent = error.message;
    return false;
  }
}

function renderOpenCodeMeta() {
  const datalist = $('#opencodeModels');
  if (datalist) {
    datalist.innerHTML = S.opencodeModels
      .map((model) => '<option value="' + esc(model.id) + '"></option>')
      .join('');
  }
  const meta = $('#opencodeModelMeta');
  if (meta) meta.textContent = S.opencodeModels.length ? S.opencodeModels.length + ' Go models' : '';

  const providers = $('#opencodeProviders');
  if (providers) {
    const bits = [];
    if (S.opencodeModels.length) {
      bits.push('<span class="chip"><span class="dot"></span>opencode-go · ' + S.opencodeModels.length + '</span>');
    }
    const others = Math.max(0, (S.opencodeTotal || 0) - S.opencodeModels.length);
    if (others) bits.push('<span class="chip is-muted">' + others + ' other models</span>');
    providers.innerHTML = bits.join('');
  }

  const auth = $('#opencodeAuth');
  if (auth) {
    if (S.opencodeAuth.length) {
      auth.textContent = 'Signed in · ' + S.opencodeAuth.join(' · ') +
        (S.opencodeModels.length ? '' : ' — no opencode-go models on this account.');
    } else {
      auth.textContent = 'No OpenCode credentials found. Run “opencode auth login” in a terminal.';
    }
  }
}

async function loadGgufModels(force) {
  try {
    const data = await api('/api/models');
    S.ggufModels = data.models || [];
    const datalist = $('#ggufModels');
    if (datalist) {
      datalist.innerHTML = S.ggufModels.map((model) =>
        '<option value="' + esc(model.path) + '">' + esc(model.name + ' · ' + formatBytes(model.size)) + '</option>'
      ).join('');
    }
    return true;
  } catch (error) {
    if (force) toast(error.message, 'error');
    return false;
  }
}

async function loadSystem() {
  try {
    const data = await api('/api/system');
    S.system = data;
    if (data.paths) S.paths = data.paths;
    if (data.sandbox) S.sandbox = data.sandbox;
    const version = $('#systemVersion');
    if (version) version.textContent = data.version || S.version || '—';
    const backups = $('#systemBackups');
    if (backups && data.backups) {
      const snapshots = (data.backups.archives || 0) + (data.backups.legacy || 0);
      backups.textContent = (data.backups.runs || 0) + ' run' + (data.backups.runs === 1 ? '' : 's') +
        ' · ' + snapshots + ' snapshot' + (snapshots === 1 ? '' : 's') +
        ' · ' + formatBytes(data.backups.bytes || 0);
    }
    const dataPath = $('#systemDataPath');
    if (dataPath) dataPath.value = (data.paths && data.paths.data) || '';
    const backupPath = $('#systemBackupsPath');
    if (backupPath) backupPath.value = (data.paths && data.paths.backups) || '';
    renderSettingsSafety();
    renderRetentionControls();
    loadBackups();
    return true;
  } catch (error) {
    /* Settings still work without system details. */
    return false;
  }
}

/* -- backups ------------------------------------------------------------- */
function backupFormatLabel(snapshot) {
  if (snapshot.format === 'zip') return '.zip';
  if (snapshot.format === 'tar.gz') return 'legacy .tar.gz';
  return 'folder';
}

async function loadBackups() {
  const errorBox = $('#backupsError');
  try {
    const data = await api('/api/backups');
    S.backups = data;
    if (errorBox) errorBox.hidden = true;
    renderBackups();
    return true;
  } catch (error) {
    if (errorBox) {
      errorBox.textContent = 'Could not load backups: ' + error.message;
      errorBox.hidden = false;
    }
    return false;
  }
}

function renderBackups() {
  const data = S.backups;
  const list = $('#backupsList');
  if (!data || !list) return;
  const totals = data.totals || {};
  const summary = $('#backupsSummary');
  if (summary) {
    summary.textContent = (totals.runs || 0) + ' run' + (totals.runs === 1 ? '' : 's') +
      ' · ' + (totals.snapshots || 0) + ' snapshot' + (totals.snapshots === 1 ? '' : 's') +
      ' · ' + formatBytes(totals.bytes || 0);
  }
  const runs = data.runs || [];
  const empty = $('#backupsEmpty');
  if (empty) empty.hidden = runs.length !== 0;
  list.innerHTML = runs.map((run) => {
    const snapshots = run.snapshots || [];
    const displayName = run.loose ? 'Loose snapshots' : run.name;
    const rows = snapshots.map((snapshot) =>
      '<div class="backup-snapshot-row">' +
        '<label class="backup-check-wrap">' +
          '<input type="checkbox" data-backup-check data-run="' + esc(run.name) + '" data-snapshot="' + esc(snapshot.name) + '">' +
          '<span class="sr-only">Select ' + esc(snapshot.name) + '</span>' +
        '</label>' +
        '<div class="backup-snapshot-main">' +
          '<span class="backup-snapshot-name">' + esc(snapshot.name) + '</span>' +
          '<span class="backup-snapshot-meta">' + esc(runDate(snapshot.modified_at)) + ' · ' +
            (snapshot.files || 0) + ' file' + (snapshot.files === 1 ? '' : 's') + ' · ' +
            formatBytes(snapshot.bytes || 0) + '</span>' +
        '</div>' +
        '<span class="backup-badge' + (snapshot.format === 'zip' ? ' is-current' : '') + '">' + esc(backupFormatLabel(snapshot)) + '</span>' +
        '<div class="backup-snapshot-actions">' +
          '<button class="link-btn" type="button" data-copy-path="' + esc(snapshot.path) + '">Copy path</button>' +
          '<button class="link-btn" type="button" data-backup-restore data-run="' + esc(run.name) + '" data-snapshot="' + esc(snapshot.name) + '">Restore…</button>' +
        '</div>' +
      '</div>'
    ).join('');
    return '<article class="backup-run" data-backup-run="' + esc(run.name) + '">' +
      '<div class="backup-run-head">' +
        '<button class="backup-run-toggle" type="button" data-backup-toggle aria-expanded="true">' +
          icon('chevronDown') +
          '<span class="backup-run-name">' + esc(displayName) + '</span>' +
        '</button>' +
        '<div class="backup-run-meta">' +
          '<span>' + esc(runDate(run.created_at)) + '</span>' +
          '<span>' + snapshots.length + ' snapshot' + (snapshots.length === 1 ? '' : 's') + '</span>' +
          '<span>' + formatBytes(run.bytes || 0) + '</span>' +
        '</div>' +
        '<div class="backup-run-actions">' +
          '<button class="link-btn" type="button" data-copy-path="' + esc(run.path) + '">Copy path</button>' +
          (run.loose ? '' : '<button class="btn btn-small btn-danger" type="button" data-backup-delete-run data-run="' + esc(run.name) + '">Delete run</button>') +
        '</div>' +
      '</div>' +
      '<div class="backup-snapshots">' + rows +
        '<div class="backup-run-foot">' +
          '<button class="btn btn-small btn-danger" type="button" data-backup-delete-selected data-run="' + esc(run.name) + '" disabled>Delete selected</button>' +
        '</div>' +
      '</div>' +
    '</article>';
  }).join('');
  updateBackupSelection();
}

function updateBackupSelection() {
  $$('.backup-run', $('#backupsList') || document).forEach((run) => {
    const selected = $$('input[data-backup-check]:checked', run).length;
    const button = $('[data-backup-delete-selected]', run);
    if (button) {
      button.disabled = selected === 0;
      button.textContent = selected ? 'Delete selected (' + selected + ')' : 'Delete selected';
    }
    run.classList.toggle('has-selection', selected > 0);
  });
}

function findBackupSnapshot(runName, snapshotName) {
  const runs = (S.backups && S.backups.runs) || [];
  const run = runs.find((entry) => entry.name === runName);
  if (!run) return null;
  const snapshot = (run.snapshots || []).find((entry) => entry.name === snapshotName);
  return snapshot ? { run, snapshot } : null;
}

async function deleteBackupSelection(runName, snapshotNames) {
  const options = { method: 'DELETE' };
  if (snapshotNames) options.body = { snapshots: snapshotNames };
  const data = await api('/api/backups/' + encodeURIComponent(runName), options);
  S.backups = data.backups;
  renderBackups();
  return data;
}

function openBackupRestoreModal(runName, snapshotName) {
  const found = findBackupSnapshot(runName, snapshotName);
  if (!found) return;
  const workdir = (S.settings && S.settings.workdir) || '';
  openModal({
    title: 'Restore snapshot?',
    subtitle: found.snapshot.name,
    body:
      '<p class="modal-text">Restore this snapshot into your saved working directory?</p>' +
      '<label class="field"><span>Target working directory</span><input class="mono" value="' + esc(workdir) + '" readonly></label>' +
      '<div class="safety-note is-warning">' +
        '<span data-icon="alert" aria-hidden="true"></span>' +
        '<span>Files in the snapshot are overwritten. Files created after the snapshot and absent from it are left alone.</span>' +
      '</div>' +
      '<p class="hint">A pre-restore backup is created in <code>data/backups/</code> before anything is written.</p>' +
      '<label class="backup-confirm"><input type="checkbox" id="restoreConfirm">' +
        '<span>I understand that this overwrites files in the working directory.</span></label>',
    footer:
      '<button class="btn btn-secondary" type="button" data-close data-focus-cancel>Cancel</button>' +
      '<button class="btn btn-danger" id="restoreConfirmBtn" type="button" disabled>Restore snapshot</button>',
    focus: 'cancel',
    onMount(root) {
      const check = $('#restoreConfirm', root);
      const button = $('#restoreConfirmBtn', root);
      applyIcons(root);
      check.addEventListener('change', () => { button.disabled = !check.checked; });
      button.addEventListener('click', async () => {
        if (!check.checked) return;
        setPending(button, true, 'Restoring…');
        try {
          const data = await api(
            '/api/backups/' + encodeURIComponent(runName) + '/restore',
            { method: 'POST', body: { snapshot: found.snapshot.name, confirm: true } }
          );
          S.backups = data.backups;
          renderBackups();
          closeModal(true);
          toast('Restored ' + found.snapshot.name + '.', 'success');
        } catch (error) {
          setPending(button, false);
          toast(error.message, 'error');
        }
      });
    },
  });
}

async function applyBackupPolicy(button) {
  setPending(button, true, 'Pruning…');
  try {
    const data = await api('/api/backups/prune', { method: 'POST' });
    S.backups = data.backups;
    renderBackups();
    const count = (data.prune && data.prune.deleted && data.prune.deleted.length) || 0;
    toast(count ? 'Deleted ' + count + ' old snapshot' + (count === 1 ? '' : 's') + '.' : 'No snapshots needed pruning.', 'success');
  } catch (error) {
    toast(error.message, 'error');
  } finally {
    setPending(button, false);
  }
}

async function saveSettings(options = {}) {
  const form = $('#settingsForm');
  if (!form) return false;
  const payload = {};
  $$('[name]', form).forEach((element) => {
    if (!element.name) return;
    let value = element.type === 'checkbox' ? element.checked : element.value;
    if (element.type === 'number') value = value === '' ? 0 : Number(value);
    payload[element.name] = value;
  });
  payload.engine = $('#engineInput').value;
  const saveButton = $('#saveBtn');
  if (!options.noPending) setPending(saveButton, true, 'Saving…');
  try {
    const data = await api('/api/settings', { method: 'POST', body: payload });
    S.settings = data.settings;
    S.files = data.files;
    S.detected = data.detected;
    S.llama = data.llama;
    S.sandbox = data.sandbox || S.sandbox;
    S.settingsPopulated = false;
    populateSettings(true);
    renderQueue();
    renderHero();
    renderEngineCard();
    renderLlama();
    renderHistory();
    setDirty(false);
    // Hide the save bar after successful save
    hideSaveBar();
    if (!options.silent) toast('Settings saved.', 'success');
    loadOpenCodeModels(false);
    loadSystem();
    return true;
  } catch (error) {
    toast(error.message, 'error');
    return false;
  } finally {
    if (!options.noPending) setPending(saveButton, false);
  }
}

function discardSettings() {
  populateSettings(true);
  setDirty(false);
  // Hide the save bar after discard
  hideSaveBar();
  toast('Changes discarded.', 'info');
}

async function startLlama() {
  if (S.settingsDirty) {
    const saved = await saveSettings({ silent: true });
    if (!saved) return;
  }
  const input = $('#settingsForm') ? $('#settingsForm').elements.model_path : null;
  const modelPath = input ? input.value : S.settings.model_path;
  try {
    await api('/api/llama/start', { method: 'POST', body: { model_path: modelPath } });
    toast('Loading the local model…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function stopLlama() {
  try {
    await api('/api/llama/stop', { method: 'POST' });
    toast('Stopping the local model…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

function renderLlama() {
  const state = (S.llama && S.llama.state) || 'stopped';
  const isLocal = S.settings.engine === 'local' || (S.runner.run && S.runner.run.engine === 'local');
  const strip = $('#llamaStrip');
  if (strip) strip.hidden = !isLocal;
  if (!isLocal) return;

  const dotClass = state === 'running' ? 'is-running'
    : state === 'loading' ? 'is-loading'
    : state === 'error' ? 'is-error' : '';
  const title = state === 'running' ? 'Local model ready'
    : state === 'loading' ? 'Loading model…'
    : state === 'error' ? 'Model error'
    : state === 'stopping' ? 'Stopping model…'
    : 'Local model idle';
  const line = S.llamaLastLog || (S.llama && S.llama.message) || basename(S.settings.model_path) || 'No model loaded';
  const busy = state === 'running' || state === 'loading' || state === 'stopping';

  const stripDot = $('#llamaDot');
  if (stripDot) stripDot.className = 'status-dot ' + dotClass;
  const stripTitle = $('#llamaTitle');
  if (stripTitle) stripTitle.textContent = title;
  const stripLine = $('#llamaLine');
  if (stripLine) stripLine.textContent = line;
  const toggle = $('#llamaToggle');
  if (toggle) toggle.textContent = busy ? 'Stop model' : 'Start model';

  const settingsDot = $('#llamaSettingsDot');
  if (settingsDot) settingsDot.className = 'status-dot ' + dotClass;
  const settingsTitle = $('#llamaSettingsTitle');
  if (settingsTitle) settingsTitle.textContent = title;
  const settingsLine = $('#llamaSettingsLine');
  if (settingsLine) settingsLine.textContent = S.llama && S.llama.message ? S.llama.message : line;
  const startButton = $('#llamaStartBtn');
  if (startButton) startButton.disabled = busy;
  const stopButton = $('#llamaStopBtn');
  if (stopButton) stopButton.disabled = !busy;
}

/* -- local API ----------------------------------------------------------- */
function renderApiMeta() {
  const meta = $('#apiModelMeta');
  if (meta) meta.textContent = S.apiModels.length ? S.apiModels.length + ' models' : '';
  const note = $('#apiNote');
  if (!note) return;
  if (S.apiModels.length) {
    note.textContent = 'Found ' + S.apiModels.length + ' model' + (S.apiModels.length === 1 ? '' : 's') + ' on ' + (S.settings.api_base_url || 'the local API') + '.';
  } else if (S.settings.api_key_set) {
    note.textContent = 'A server-side API key is saved. Enter a base URL and load models.';
  } else {
    note.textContent = 'Enter a base URL and load models, or type a model id manually.';
  }
}

async function loadApiModels() {
  const form = $('#settingsForm');
  const button = $('#apiRefresh');
  if (!form) return;
  const base = form.elements.api_base_url.value.trim();
  const key = form.elements.api_key.value;
  if (!base) {
    toast('Set the Local API base URL first.', 'info');
    return;
  }
  setPending(button, true, 'Loading…');
  try {
    const data = await api('/api/localapi/models', { method: 'POST', body: { base_url: base, api_key: key } });
    S.apiModels = data.models || [];
    const datalist = $('#apiModels');
    if (datalist) {
      datalist.innerHTML = S.apiModels
        .map((model) => '<option value="' + esc(model.id) + '">' + esc(model.name || model.id) + '</option>')
        .join('');
    }
    if (S.apiModels.length && !form.elements.api_model.value.trim()) {
      form.elements.api_model.value = S.apiModels[0].id;
      refreshDirty();
    }
    renderApiMeta();
    toast(S.apiModels.length + ' model' + (S.apiModels.length === 1 ? '' : 's') + ' loaded.', 'success');
  } catch (error) {
    S.apiModels = [];
    renderApiMeta();
    toast(error.message, 'error');
  } finally {
    setPending(button, false);
  }
}

/* -- llama.cpp installer ------------------------------------------------- */
function platformText() {
  const gpu = S.gpu || {};
  const bits = [];
  if (gpu.platform) bits.push((gpu.platform.os || '') + ' ' + (gpu.platform.arch || ''));
  if (gpu.name) bits.push(gpu.name.split('\n')[0]);
  if (gpu.vram_mb) bits.push(Math.round(gpu.vram_mb / 1024) + ' GB VRAM');
  if (gpu.vulkan) bits.push('Vulkan');
  if (gpu.rocm) bits.push('ROCm');
  return bits.filter(Boolean).join(' · ');
}

function formatSpeed(bytes) {
  const value = Number(bytes) || 0;
  if (!value) return '';
  return ' · ' + formatBytes(value) + '/s';
}

function variantLabel(value) {
  const found = (S.installOptions && S.installOptions.variants || []).find((variant) => variant.id === value);
  if (found) return found.label;
  const fallback = { cpu: 'CPU', vulkan: 'Vulkan', rocm: 'ROCm', metal: 'Metal', cuda12: 'CUDA 12.x', cuda13: 'CUDA 13.x', 'cuda12-bundled': 'CUDA 12.x + runtime', 'cuda13-bundled': 'CUDA 13.x + runtime' };
  return fallback[value] || value || '';
}

function renderLlamaInstaller() {
  const state = S.installer || {};
  const options = S.installOptions;
  const binary = (S.settings && S.settings.llama_binary) || '';
  const dot = $('#llamaInstallDot');
  const title = $('#llamaInstallTitle');
  const line = $('#llamaInstallLine');
  const meta = $('#llamaInstallMeta');
  const select = $('#llamaVariant');
  const installBtn = $('#llamaInstallBtn');
  const cancelBtn = $('#llamaInstallCancel');
  const progress = $('#llamaInstallProgress');
  const fill = $('#llamaInstallProgressFill');
  const buildNote = $('#llamaBuildNote');
  if (!title) return;

  const active = ['resolving', 'downloading', 'extracting', 'verifying', 'cancelling'].includes(state.state);
  const installed = Boolean(binary);
  if (buildNote) buildNote.hidden = installed;
  if (dot) dot.className = 'status-dot ' + (state.state === 'error' ? 'is-error' : active ? 'is-loading' : installed ? 'is-running' : '');
  title.textContent = installed ? 'llama-server ready' : 'llama-server not found';
  line.textContent = installed
    ? binary + (S.settings.llama_variant ? ' · ' + variantLabel(S.settings.llama_variant) : '')
    : 'Download a managed build, or point the binary field at an existing llama-server.';

  if (select && options && options.variants) {
    const current = select.value;
    select.innerHTML = options.variants
      .map((variant) => '<option value="' + esc(variant.id) + '">' +
        esc(variant.label) + (variant.recommended ? ' · recommended' : '') +
        ' · ' + formatBytes(variant.size) + '</option>')
      .join('');
    const recommended = options.variants.find((variant) => variant.recommended);
    select.value = current && options.variants.some((variant) => variant.id === current)
      ? current
      : (recommended ? recommended.id : options.variants[0].id);
  }

  if (installBtn) {
    installBtn.disabled = active || !options;
    installBtn.textContent = active ? 'Installing…' : installed ? 'Update / reinstall' : 'Download llama.cpp';
  }
  if (cancelBtn) cancelBtn.hidden = !active;

  if (progress && fill) {
    const showProgress = active && (state.percent != null || state.state === 'downloading' || state.state === 'extracting');
    progress.hidden = !showProgress;
    fill.style.width = (state.percent || 0) + '%';
  }
  if (meta) {
    if (state.state === 'error') meta.textContent = state.message || 'Install failed.';
    else if (active) {
      meta.textContent = (state.message || 'Working…') +
        (state.percent != null ? ' · ' + state.percent + '%' : '') +
        (state.bytes && state.total ? ' · ' + formatBytes(state.bytes) + ' / ' + formatBytes(state.total) : '') +
        formatSpeed(state.speed);
    } else if (options) {
      const recommended = options.variants.find((variant) => variant.recommended);
      meta.textContent = platformText() + ' · ' + options.tag +
        (recommended ? ' · recommended ' + recommended.label + ' (' + formatBytes(recommended.size) + ')' : '');
    } else {
      meta.textContent = platformText() || 'Detecting platform and GPU…';
    }
  }
}

async function loadLlamaInstallOptions(force = false) {
  try {
    const data = await api('/api/llama/install-options' + (force ? '?refresh=1' : ''));
    S.installOptions = data;
    if (data.gpu) S.gpu = data.gpu;
    renderLlamaInstaller();
    return true;
  } catch (error) {
    const meta = $('#llamaInstallMeta');
    if (meta) meta.textContent = error.message;
    return false;
  }
}

async function installLlama() {
  const select = $('#llamaVariant');
  if (!select || !select.value) {
    toast('Choose a llama.cpp variant first.', 'info');
    return;
  }
  try {
    const data = await api('/api/llama/install', { method: 'POST', body: { variant: select.value } });
    S.installer = data;
    renderLlamaInstaller();
    toast('Downloading llama.cpp…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function cancelLlamaInstall() {
  try {
    const data = await api('/api/llama/install/cancel', { method: 'POST' });
    S.installer = data;
    renderLlamaInstaller();
    toast('Cancelling install…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

function applyInstalledBinary(state) {
  if (!state || state.state !== 'done' || !state.binary || S._installSeen === state.binary) return;
  S._installSeen = state.binary;
  const form = $('#settingsForm');
  if (form) {
    form.elements.llama_binary.value = state.binary;
    form.elements.llama_gpu_layers.value = state.variant === 'cpu' ? '0' : '99';
  }
  S.settings.llama_binary = state.binary;
  S.settings.llama_gpu_layers = state.variant === 'cpu' ? '0' : '99';
  S.settings.llama_variant = state.variant || '';
  S.settings.llama_tag = state.tag || '';
  loadGgufModels(false);
  renderEngineCard();
  toast('llama.cpp installed and selected.', 'success');
}

function renderInstallerState(state) {
  S.installer = state || {};
  renderLlamaInstaller();
  if (S.installer.state === 'done') applyInstalledBinary(S.installer);
  if (S.installer.state === 'error' && S.installer.message && S._installError !== S.installer.message) {
    S._installError = S.installer.message;
    toast(S.installer.message, 'error');
  }
}

/* -- Hugging Face & model downloads ------------------------------------- */
function modelDownloadActive() {
  return ['resolving', 'downloading', 'verifying', 'cancelling'].includes((S.modelDownload || {}).state);
}

function renderModelDownload(status) {
  S.modelDownload = status || {};
  const state = S.modelDownload;
  const card = $('#modelDownloadCard');
  if (!card) return;
  const active = modelDownloadActive();
  const show = active || ['done', 'error', 'cancelled'].includes(state.state);
  card.hidden = !show;
  if (!show) return;
  const title = $('#modelDownloadTitle');
  const line = $('#modelDownloadLine');
  const fill = $('#modelDownloadProgressFill');
  const cancel = $('#modelDownloadCancel');
  if (title) title.textContent = state.repo ? state.repo + ' · ' + state.file : 'Model download';
  if (line) {
    line.textContent = (state.message || 'Preparing…') +
      (state.percent != null ? ' · ' + state.percent + '%' : '') +
      (state.bytes && state.total ? ' · ' + formatBytes(state.bytes) + ' / ' + formatBytes(state.total) : '') +
      formatSpeed(state.speed);
  }
  if (fill) fill.style.width = (state.percent || 0) + '%';
  if (cancel) cancel.hidden = !active;
  if (state.state === 'done' && state.path && S._modelDownloadSeen !== state.path) {
    S._modelDownloadSeen = state.path;
    const form = $('#settingsForm');
    if (form) {
      form.elements.model_path.value = state.path;
      S.settings.model_path = state.path;
      refreshDirty();
    }
    loadGgufModels(false);
    loadLocalModels();
    toast('Model downloaded and selected. Save settings to use it.', 'success');
  }
  if (state.state === 'error' && state.message && S._modelDownloadError !== state.message) {
    S._modelDownloadError = state.message;
    toast(state.message, 'error');
  }
  if (document.getElementById('modelStatus')) {
    if (active) {
      modelSetStatus((state.message || 'Downloading…') +
        (state.percent != null ? ' · ' + state.percent + '%' : '') +
        (state.bytes && state.total ? ' · ' + formatBytes(state.bytes) + ' / ' + formatBytes(state.total) : ''));
    } else if (state.state === 'done') {
      modelSetStatus('Downloaded ' + (state.file || '') + ' and selected in Settings.');
    } else if (state.state === 'error') {
      modelSetStatus(state.message || 'Download failed.', true);
    } else if (state.state === 'cancelled') {
      modelSetStatus('Download cancelled. Partial data is kept for resume.');
    }
    if (!active && (state.state === 'done' || state.state === 'error' || state.state === 'cancelled')) {
      renderModelBrowser();
    }
  }
  renderModelDownloadState(state);
}

async function cancelModelDownload() {
  const sourceId = (S.modelDownload && S.modelDownload.source_id) || (currentModelSource() || {}).id;
  if (!sourceId) return;
  try {
    const data = await api('/api/model-sources/' + encodeURIComponent(sourceId) + '/download/cancel', { method: 'POST' });
    renderModelDownload(data);
    toast('Cancelling model download…', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

function fitLabel(size) {
  const vram = Number((S.gpu || {}).vram_mb || 0);
  if (!vram || !size) return { text: 'VRAM unknown', className: 'is-muted' };
  const estimated = Number(size) + 512 * 1024 ** 2 + ((Number(S.settings.llama_ctx) || 8192) / 8192) * 512 * 1024 ** 2;
  if (estimated <= vram * 1024 ** 2) return { text: 'Likely fits GPU', className: 'is-ok' };
  if (estimated <= vram * 1024 ** 2 * 1.25) return { text: 'May fit GPU', className: 'is-warn' };
  return { text: 'May exceed VRAM', className: 'is-warn' };
}

function formatModelFile(file) {
  const splitInfo = file.split && file.shard
    ? ' · shard ' + file.shard.index + '/' + file.shard.count
    : '';
  return [
    file.quant || 'GGUF',
    formatBytes(file.size),
    splitInfo ? splitInfo.replace(' · ', '') : '',
    file.is_mmproj ? 'vision projector' : '',
  ].filter(Boolean).join(' · ');
}

function modelDisplayFiles(files) {
  const seen = new Set();
  const output = [];
  files.forEach((file) => {
    if (file.is_mmproj) {
      output.push({ ...file, groupSize: file.size, groupFiles: [file] });
      return;
    }
    if (file.split && file.shard) {
      const key = file.shard.prefix + '-' + file.shard.count;
      if (seen.has(key)) return;
      seen.add(key);
      const group = files.filter((entry) => entry.split && entry.shard &&
        entry.shard.prefix === file.shard.prefix && entry.shard.count === file.shard.count);
      output.push({ ...file, groupSize: group.reduce((sum, entry) => sum + entry.size, 0), groupFiles: group });
      return;
    }
    output.push({ ...file, groupSize: file.size, groupFiles: [file] });
  });
  return output;
}

function modelSetStatus(text, isError = false) {
  const status = document.getElementById('modelStatus');
  if (!status) return;
  status.textContent = text || '';
  status.classList.toggle('is-error', isError);
}

function renderModelBrowser() {
  const container = document.getElementById('modelContent');
  if (!container) return;
  if (S.models.loading) {
    container.innerHTML = '<div class="hf-empty"><span class="mini-spinner"></span><span>Loading…</span></div>';
    return;
  }
  if (S.models.detail) {
    const detail = S.models.detail;
    const files = modelDisplayFiles(detail.files || []);
    container.innerHTML =
      '<div class="hf-model-head">' +
        '<button class="link-btn" data-model-back type="button">← Back to results</button>' +
        '<h3>' + esc(detail.id) + '</h3>' +
        '<p class="hint">' + esc(detail.license || 'License unknown') + ' · ' +
          esc(detail.pipeline_tag || 'GGUF model') + ' · ' +
          Number(detail.downloads || 0).toLocaleString() + ' downloads</p>' +
        '<a class="link-btn" href="' + esc(detail.url) + '" target="_blank" rel="noreferrer">Open on ' + esc((currentModelSource() || {}).name || 'source') + '</a>' +
      '</div>' +
      '<div class="hf-files">' + files.map((file) => {
        const fit = fitLabel(file.groupSize);
        const downloaded = S.settings.model_path && S.settings.model_path.endsWith(file.name);
        const downloadDisabled = file.is_mmproj || modelDownloadActive();
        return '<div class="hf-file-row' + (file.name === detail.recommended ? ' is-recommended' : '') + '">' +
          '<div class="hf-file-main">' +
            '<strong title="' + esc(file.name) + '">' + esc(file.name) + (file.name === detail.recommended ? ' <span class="hf-rec">Recommended</span>' : '') + '</strong>' +
            '<span class="hint">' + esc(formatModelFile(file)) + (file.groupFiles.length > 1 ? ' · ' + file.groupFiles.length + ' shards · ' + formatBytes(file.groupSize) : '') + '</span>' +
          '</div>' +
          '<span class="hf-fit ' + fit.className + '">' + esc(fit.text) + '</span>' +
          '<button class="btn btn-small ' + (downloaded ? 'btn-secondary' : 'btn-primary') + '" type="button" data-model-download="' + esc(file.name) + '" data-model-repo="' + esc(detail.id) + '"' + (downloaded ? ' data-model-existing="1"' : '') + (downloadDisabled ? ' disabled' : '') + '>' +
            (downloaded ? 'Use existing' : file.is_mmproj ? 'Projector' : modelDownloadActive() ? 'Downloading…' : 'Download') +
          '</button>' +
        '</div>';
      }).join('') + '</div>';
    return;
  }
  if (!S.models.models.length) {
    container.innerHTML = '<div class="hf-empty"><span data-icon="search"></span><span>No models found.</span></div>';
    applyIcons(container);
    return;
  }
  container.innerHTML = S.models.models.map((model) => {
    const gated = model.gated ? '<span class="hf-badge is-warn">Gated</span>' : '';
    // Extract quantization info from the model name
    const modelName = String(model.id || model.name || '');
    const quantMatch = modelName.match(/(Q\d+_[A-Z0-9]+|Q\d+_K_[SML]|Q\d+_K|Q\d+_\d)/i);
    const quantization = quantMatch ? quantMatch[0].toUpperCase() : '';
    
    // Determine if model fits GPU based on size (simplified heuristic)
    const fitsGpu = Boolean(model.size && model.size < 8 * 1024 * 1024 * 1024); // Less than 8GB
    
    return '<button class="hf-model-row" type="button" data-model-repo="' + esc(model.id) + '" data-model-quant="' + esc(quantization) + '" data-model-fits-gpu="' + (fitsGpu ? 'true' : 'false') + '">' +
      '<div class="hf-model-main">' +
        '<strong>' + esc(model.id) + '</strong>' +
        '<span class="hint">' + esc(model.pipeline_tag || 'GGUF') + ' · ' + Number(model.downloads || 0).toLocaleString() + ' downloads · ' + Number(model.likes || 0).toLocaleString() + ' likes</span>' +
      '</div>' +
      gated +
      '<span class="hf-row-arrow">' + icon('chevronRight') + '</span>' +
    '</button>';
  }).join('') + '<div class="hf-pagination"><button class="btn btn-secondary btn-small" id="modelMoreBtn" type="button"' + (!S.models.hasMore ? ' disabled' : '') + '>Load more</button></div>';
  document.getElementById('modelMoreBtn').addEventListener('click', () => modelSearch(false));
  
  // Apply browser filters after rendering
  applyBrowserModelFilters();
}

async function modelSearch(reset = true) {
  if (S.models.loading) return;
  const source = currentModelSource();
  if (!source) return;
  const input = document.getElementById('modelSearch');
  const sort = document.getElementById('modelSort');
  if (reset) {
    S.models.query = input ? input.value.trim() : S.models.query;
    S.models.sort = sort ? sort.value : S.models.sort;
    S.models.skip = 0;
    S.models.models = [];
    S.models.detail = null;
  }
  S.models.loading = true;
  modelSetStatus('Searching ' + source.name + '…');
  renderModelBrowser();
  try {
    const params = new URLSearchParams({
      q: S.models.query,
      sort: S.models.sort,
      skip: String(S.models.skip),
      limit: '30',
    });
    
    // Add filter parameters
    const quantizationFilter = $('#quantizationFilter');
    const fitsGpuFilter = $('#fitsGpuFilter');
    
    if (quantizationFilter && quantizationFilter.value) {
      params.set('quantization', quantizationFilter.value);
    }
    if (fitsGpuFilter && fitsGpuFilter.value) {
      params.set('fits_gpu', fitsGpuFilter.value);
    }
    
    const data = await api('/api/model-sources/' + encodeURIComponent(source.id) + '/search?' + params.toString());
    const received = data.models || [];
    S.models.models = reset ? received : S.models.models.concat(received);
    S.models.hasMore = Boolean(data.has_more);
    S.models.skip += received.length;
    modelSetStatus(S.models.models.length + ' GGUF repositories found.');
  } catch (error) {
    modelSetStatus(error.message, true);
  } finally {
    S.models.loading = false;
    renderModelBrowser();
  }
}

async function modelOpenModel(repo) {
  const source = currentModelSource();
  if (!source) return;
  S.models.loading = true;
  S.models.detail = null;
  modelSetStatus('Loading model files…');
  renderModelBrowser();
  try {
    S.models.detail = await api('/api/model-sources/' + encodeURIComponent(source.id) + '/models/' + repo.split('/').map(encodeURIComponent).join('/'));
    modelSetStatus('Choose a GGUF file to download.');
  } catch (error) {
    S.models.detail = null;
    modelSetStatus(error.message, true);
  } finally {
    S.models.loading = false;
    renderModelBrowser();
  }
}

async function modelDownloadFile(repo, filename) {
  const source = currentModelSource();
  if (!source) return;
  if (modelDownloadActive()) {
    toast('A model download is already in progress.', 'info');
    return;
  }
  try {
    const data = await api('/api/model-sources/' + encodeURIComponent(source.id) + '/download', { method: 'POST', body: { repo_id: repo, filename } });
    renderModelDownload(data);
    toast('Model download started.', 'info');
    modelSetStatus('Downloading ' + filename + '…');
  } catch (error) {
    modelSetStatus(error.message, true);
    toast(error.message, 'error');
  }
}

function selectModelPath(path) {
  const form = $('#settingsForm');
  if (form) form.elements.model_path.value = path;
  S.settings.model_path = path;
  refreshDirty();
  loadGgufModels(false);
  loadLocalModels();
  modelSetStatus('Selected ' + path.split('/').pop() + '. Save settings to use it.');
  renderModelBrowser();
  toast('Model selected. Save settings to use it.', 'success');
}

function renderModelDownloadState(state) {
  const status = document.getElementById('modelDownloadStatus');
  if (!status) return;
  if (!state || !state.repo) {
    status.textContent = '';
    return;
  }
  status.textContent = state.repo + ' · ' + state.file + ' · ' + (state.message || '') +
    (state.percent != null ? ' · ' + state.percent + '%' : '');
}

function ensureModelState() {
  if (!S.models.sources) S.models.sources = [];
  if (!S.models.source && S.models.sources.length) S.models.source = S.models.sources[0].id;
  return S.models;
}

function currentModelSource() {
  ensureModelState();
  return (S.models.sources || []).find((source) => source.id === S.models.source) || null;
}

async function loadModelSources() {
  try {
    const data = await api('/api/model-sources');
    S.models.sources = data.sources || [];
    if (data.download) S.modelDownload = data.download;
  } catch (error) {
    S.models.sources = [];
  }
  const select = $('#modelSourceSelect');
  if (select) {
    select.innerHTML = S.models.sources.map((source) =>
      '<option value="' + esc(source.id) + '">' + esc(source.name) + '</option>'
    ).join('');
    select.hidden = S.models.sources.length < 2;
  }
  const signature = S.models.sources.map((source) => source.id).join(',');
  if (signature !== S.models.sourceSignature) {
    S.models.sourceSignature = signature;
    S.models.loaded = false;
  }
  if (!S.models.sources.some((source) => source.id === S.models.source)) {
    S.models.source = S.models.sources.length ? S.models.sources[0].id : '';
    S.models.models = [];
    S.models.detail = null;
  }
  if (select && S.models.source) select.value = S.models.source;
  const browser = $('#modelsBrowser');
  if (browser) browser.hidden = S.models.sources.length === 0;
  const empty = $('#modelsNoSources');
  if (empty) empty.hidden = S.models.sources.length > 0;
  return S.models.sources;
}

async function loadLocalModels() {
  try {
    const data = await api('/api/models');
    S.ggufModels = data.models || [];
    const summary = $('#modelsLocalSummary');
    const list = $('#modelsLocalList');
    const empty = $('#modelsLocalEmpty');
    if (summary) {
      summary.textContent = S.ggufModels.length
        ? S.ggufModels.length + ' GGUF file' + (S.ggufModels.length === 1 ? '' : 's') + ' · ' +
          formatBytes(S.ggufModels.reduce((sum, model) => sum + (model.size || 0), 0)) + ' total'
        : 'No GGUF files found in your models folders.';
    }
    if (list) {
      list.innerHTML = S.ggufModels.map((model) => {
        const quant = (model.name.match(/(IQ\d+_[A-Z0-9]+|Q\d+_K_[SML]|Q\d+_K|Q\d+_\d|Q\d+_[A-Z0-9]+)/i) || [''])[0].toUpperCase() || 'GGUF';
        const selected = S.settings.model_path === model.path;
        return '<div class="hf-file-row' + (selected ? ' is-recommended' : '') + '">' +
          '<div class="hf-file-main">' +
            '<strong title="' + esc(model.path) + '">' + esc(model.name) + '</strong>' +
            '<span class="hint">' + esc(quant) + ' · ' + formatBytes(model.size) + ' · ' + esc(model.directory) + '</span>' +
          '</div>' +
          '<button class="btn btn-small ' + (selected ? 'btn-secondary' : 'btn-primary') + '" type="button" data-use-model="' + esc(model.path) + '">' + (selected ? 'Selected' : 'Use') + '</button>' +
        '</div>';
      }).join('');
    }
    if (empty) empty.hidden = S.ggufModels.length > 0;
    
    // Apply local model filtering
    applyLocalModelFilters();
  } catch (error) {
    toast(error.message, 'error');
  }
}

function applyLocalModelFilters() {
  const searchInput = $('#localModelSearch');
  const sortSelect = $('#localModelSort');
  if (!searchInput || !sortSelect) return;
  
  const searchTerm = searchInput.value.toLowerCase().trim();
  const sortValue = sortSelect.value;
  const listContainer = $('#modelsLocalList');
  if (!listContainer) return;
  
  // Get all model data to sort properly
  const rows = Array.from(listContainer.querySelectorAll('.hf-file-row'));
  let visibleCount = 0;
  
  // Filter rows first
  const filteredRows = rows.filter(row => {
    const name = row.querySelector('strong').textContent.toLowerCase();
    const isVisible = searchTerm === '' || name.includes(searchTerm);
    return isVisible;
  });
  
  // Sort based on selection
  if (sortValue === 'size-asc') {
    filteredRows.sort((a, b) => {
      // Find the model sizes by matching names from S.ggufModels
      const nameA = a.querySelector('strong').textContent;
      const nameB = b.querySelector('strong').textContent;
      
      const modelA = S.ggufModels.find(model => model.name === nameA);
      const modelB = S.ggufModels.find(model => model.name === nameB);
      
      const sizeA = modelA ? modelA.size || 0 : 0;
      const sizeB = modelB ? modelB.size || 0 : 0;
      
      return sizeA - sizeB;
    });
  } else if (sortValue === 'size-desc') {
    filteredRows.sort((a, b) => {
      // Find the model sizes by matching names from S.ggufModels
      const nameA = a.querySelector('strong').textContent;
      const nameB = b.querySelector('strong').textContent;
      
      const modelA = S.ggufModels.find(model => model.name === nameA);
      const modelB = S.ggufModels.find(model => model.name === nameB);
      
      const sizeA = modelA ? modelA.size || 0 : 0;
      const sizeB = modelB ? modelB.size || 0 : 0;
      
      return sizeB - sizeA;
    });
  } else { // name sort
    filteredRows.sort((a, b) => {
      const nameA = a.querySelector('strong').textContent.toLowerCase();
      const nameB = b.querySelector('strong').textContent.toLowerCase();
      return nameA.localeCompare(nameB);
    });
  }
  
  // Re-append sorted rows to container
  filteredRows.forEach(row => listContainer.appendChild(row));
  
  visibleCount = filteredRows.length;
  
  // Update empty state
  const empty = $('#modelsLocalEmpty');
  if (empty) {
    empty.hidden = visibleCount > 0;
  }
}

function applyBrowserModelFilters() {
  const searchInput = $('#modelSearch');
  const quantizationFilter = $('#quantizationFilter');
  const fitsGpuFilter = $('#fitsGpuFilter');
  
  if (!searchInput || !quantizationFilter || !fitsGpuFilter) return;
  
  const searchTerm = searchInput.value.toLowerCase().trim();
  const quantizationValue = quantizationFilter.value;
  const fitsGpuValue = fitsGpuFilter.value;
  
  const contentContainer = $('#modelContent');
  if (!contentContainer) return;
  
  const rows = contentContainer.querySelectorAll('.hf-model-row');
  let visibleCount = 0;
  
  rows.forEach(row => {
    const modelId = row.dataset.modelRepo || '';
    const isVisible = 
      (searchTerm === '' || modelId.toLowerCase().includes(searchTerm)) &&
      (quantizationValue === '' || row.dataset.modelQuant === quantizationValue) &&
      (fitsGpuValue === '' || row.dataset.modelFitsGpu === fitsGpuValue);
    
    row.hidden = !isVisible;
    if (isVisible) visibleCount++;
  });
  
  // Update result count
  const resultCount = $('#modelResultCount');
  if (resultCount) {
    resultCount.textContent = visibleCount + ' model' + (visibleCount !== 1 ? 's' : '') + ' found';
  }
}

function loadModelsTab() {
  loadModelSources().then(() => {
    renderModelBrowser();
    if (S.models.sources.length && !S.models.loaded) {
      S.models.loaded = true;
      modelSearch(true);
    }
  });
  loadLocalModels();
  renderModelDownload(S.modelDownload);
  
  // Set up event listeners for filters
  const localSearch = $('#localModelSearch');
  const localSort = $('#localModelSort');
  
  if (localSearch) {
    localSearch.addEventListener('input', applyLocalModelFilters);
  }
  if (localSort) {
    localSort.addEventListener('change', applyLocalModelFilters);
  }
  
  const browserSearch = $('#modelSearch');
  const quantizationFilter = $('#quantizationFilter');
  const fitsGpuFilter = $('#fitsGpuFilter');
  
  if (browserSearch) {
    browserSearch.addEventListener('input', applyBrowserModelFilters);
  }
  if (quantizationFilter) {
    quantizationFilter.addEventListener('change', applyBrowserModelFilters);
  }
  if (fitsGpuFilter) {
    fitsGpuFilter.addEventListener('change', applyBrowserModelFilters);
  }
}

function bindModelsTab() {
  if (!$('#modelSearch')) return;
  $('#modelSearch').addEventListener('input', () => {
    clearTimeout(S.models.searchTimer);
    S.models.searchTimer = setTimeout(() => modelSearch(true), 350);
  });
  $('#modelSearch').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { event.preventDefault(); modelSearch(true); }
  });
  $('#modelSearchBtn').addEventListener('click', () => modelSearch(true));
  $('#modelSort').addEventListener('change', () => modelSearch(true));
  $('#modelSourceSelect').addEventListener('change', (event) => {
    S.models.source = event.target.value;
    S.models.models = [];
    S.models.detail = null;
    S.models.skip = 0;
    modelSearch(true);
  });
  $('#modelContent').addEventListener('click', (event) => {
    const download = event.target.closest('[data-model-download]');
    if (download) {
      if (download.dataset.modelExisting) {
        const path = S.modelDownload && S.modelDownload.path;
        if (path && path.endsWith(download.dataset.modelDownload)) selectModelPath(path);
        else modelDownloadFile(download.dataset.modelRepo, download.dataset.modelDownload);
        return;
      }
      modelDownloadFile(download.dataset.modelRepo, download.dataset.modelDownload);
      return;
    }
    if (event.target.closest('[data-model-back]')) {
      S.models.detail = null;
      modelSetStatus(S.models.models.length + ' GGUF repositories found.');
      renderModelBrowser();
      return;
    }
    const model = event.target.closest('[data-model-repo]');
    if (model && !event.target.closest('button[data-model-download]')) modelOpenModel(model.dataset.modelRepo);
  });
  $('#modelsLocalList').addEventListener('click', (event) => {
    const button = event.target.closest('[data-use-model]');
    if (button) selectModelPath(button.dataset.useModel);
  });
  $('#modelsRefreshBtn').addEventListener('click', () => {
    loadModelsTab();
    toast('Models refreshed.', 'info');
  });
  const openPlugins = $('#modelsOpenPlugins');
  if (openPlugins) openPlugins.addEventListener('click', () => setTab('settings'));
  
  // Add event listeners for new filters
  const localSearch = $('#localModelSearch');
  const localSort = $('#localModelSort');
  
  if (localSearch) {
    localSearch.addEventListener('input', applyLocalModelFilters);
  }
  if (localSort) {
    localSort.addEventListener('change', applyLocalModelFilters);
  }
  
  const quantizationFilter = $('#quantizationFilter');
  const fitsGpuFilter = $('#fitsGpuFilter');
  
  if (quantizationFilter) {
    quantizationFilter.addEventListener('change', applyBrowserModelFilters);
  }
  if (fitsGpuFilter) {
    fitsGpuFilter.addEventListener('change', applyBrowserModelFilters);
  }
}

/* -- plugin registry UI -------------------------------------------------- */
function pluginById(id) {
  return (S.plugins || []).find((plugin) => plugin.id === id);
}

function renderProviderCards() {
  const picker = $('#enginePicker');
  if (!picker) return;
  $$('.engine-option[data-engine]', picker).forEach((button) => {
    const descriptor = pluginById(button.dataset.engine);
    if (!descriptor) {
      if (button.dataset.engine === 'opencode') {
        button.disabled = true;
        button.title = 'The OpenCode plugin is not installed.';
      }
      return;
    }
    const unavailable = !descriptor.healthy || !descriptor.enabled;
    button.disabled = unavailable;
    button.title = unavailable
      ? (descriptor.error || (descriptor.enabled ? 'Plugin is unhealthy' : 'Plugin is disabled in Plugins.'))
      : (descriptor.description || '');
  });

  $$('.plugin-engine-option', picker).forEach((button) => button.remove());
  $$('#enginePanels [data-plugin-panel]').forEach((panel) => panel.remove());
  const panels = $('.engine-panels');
  (S.plugins || []).filter((plugin) => plugin.kind === 'provider' && !plugin.builtin && plugin.id !== 'opencode').forEach((descriptor) => {
    const card = document.createElement('button');
    card.className = 'engine-option plugin-engine-option';
    card.type = 'button';
    card.dataset.engine = descriptor.id;
    card.setAttribute('aria-pressed', 'false');
    card.innerHTML =
      '<span class="engine-option-icon" data-icon="server" aria-hidden="true"></span>' +
      '<strong>' + esc(descriptor.name) + '</strong>' +
      '<small>' + esc(descriptor.description || 'External provider plugin.') + '</small>';
    card.disabled = !descriptor.healthy || !descriptor.enabled;
    picker.append(card);
    applyIcons(card);
    if (panels) {
      const panel = document.createElement('div');
      panel.className = 'engine-panel';
      panel.dataset.enginePanel = descriptor.id;
      panel.dataset.pluginPanel = '1';
      panel.hidden = true;
      panel.innerHTML =
        '<div class="note">' + esc(descriptor.description || 'External provider plugin.') + '</div>' +
        '<p class="hint">Configure this provider in Settings → Plugins.</p>' +
        '<div class="inline-actions"><button class="btn btn-secondary btn-small" type="button" data-plugin-configure="' + esc(descriptor.id) + '">Configure in Settings</button></div>';
      panels.append(panel);
    }
  });
}

function serviceStatusLine(status) {
  if (!status) return '';
  const bits = [status.running ? 'Running' : 'Stopped'];
  if (status.sent) bits.push(status.sent + ' sent');
  if (status.failed) bits.push(status.failed + ' failed');
  if (status.dropped) bits.push(status.dropped + ' dropped');
  if (status.last_alert) {
    const alert = status.last_alert;
    bits.push('last: ' + alert.rule + ' → ' + alert.provider + (alert.ok ? '' : ' (failed)') + ' · ' + relativeTime(alert.at));
  }
  if (status.stopped_runs) bits.push(status.stopped_runs + ' run' + (status.stopped_runs === 1 ? '' : 's') + ' stopped');
  if (status.retries) bits.push(status.retries + ' retr' + (status.retries === 1 ? 'y' : 'ies'));
  if (status.last_error) bits.push('error: ' + status.last_error);
  return '<p class="hint plugin-status">' + esc(bits.join(' · ')) + '</p>';
}

function commandReviewStatusLine(status) {
  if (!status) return '';
  const bits = [status.running ? 'Running' : 'Stopped'];
  if (status.reviewed) bits.push(status.reviewed + ' reviewed');
  if (status.auto_allowed) bits.push(status.auto_allowed + ' auto-allowed');
  if (status.auto_denied) bits.push(status.auto_denied + ' auto-denied');
  if (status.escalated) bits.push(status.escalated + ' escalated');
  bits.push('model: ' + (status.model || 'unknown') + (status.model_name ? ' · ' + status.model_name : ''));
  if (status.last_verdict) {
    const verdict = status.last_verdict;
    bits.push('last: ' + verdict.decision + ' (' + verdict.risk + ' risk, ' +
      (verdict.source === 'model' ? 'local model' : 'judge') + ') · ' + relativeTime(verdict.at));
  }
  if (status.last_triage) {
    const triage = status.last_triage;
    bits.push('triage: ' + triage.severity + ' ' + triage.category + (triage.real ? '' : ' (expected)'));
  }
  if (status.last_error) bits.push('error: ' + status.last_error);
  return '<p class="hint plugin-status">' + esc(bits.join(' · ')) + '</p>';
}

function pluginRow(descriptor) {
  const isService = descriptor.kind === 'service';
  const isModelSource = descriptor.kind === 'model_source';
  const kindLabel = descriptor.kind === 'workflow' ? 'Workflow' : descriptor.kind === 'importer' ? 'Importer' : isService ? 'Service' : isModelSource ? 'Model source' : 'Provider';
  const kindIcon = descriptor.kind === 'workflow' ? 'refresh' : descriptor.kind === 'importer' ? 'file' : isService ? 'monitor' : isModelSource ? 'download' : 'server';
  const badges = [
    descriptor.builtin ? 'Built-in' : descriptor.bundled ? 'Bundled' : 'Installed',
    kindLabel,
    'v' + (descriptor.version || '?'),
  ];
  if (!descriptor.healthy) badges.push('Error');
  else if (!descriptor.enabled) badges.push('Disabled');
  const configurable = !descriptor.builtin && descriptor.config_schema && descriptor.config_schema.length &&
    descriptor.id !== 'opencode';
  return '<div class="plugin-row' + (descriptor.healthy ? '' : ' is-error') + (descriptor.enabled ? '' : ' is-disabled') + '">' +
    '<span class="plugin-icon" data-icon="' + kindIcon + '" aria-hidden="true"></span>' +
    '<div class="plugin-main">' +
      '<div class="plugin-name-row"><strong>' + esc(descriptor.name) + '</strong>' +
        badges.map((badge) => '<span class="plugin-badge' + (badge === 'Error' ? ' is-error' : badge === 'Disabled' ? ' is-muted' : '') + '">' + esc(badge) + '</span>').join('') +
      '</div>' +
      '<p>' + esc(descriptor.error || descriptor.description || '') + '</p>' +
      // Only show status lines when plugin is enabled
      (isService && descriptor.enabled && descriptor.id === 'command-review' ? commandReviewStatusLine(descriptor.status) :
       isService && descriptor.enabled ? serviceStatusLine(descriptor.status) : '') +
      (descriptor.id === 'opencode' ? '<button class="link-btn" type="button" data-plugin-settings="1">Configure in Settings</button>' : '') +
    '</div>' +
    '<div class="plugin-actions">' +
      (isModelSource ? '<button class="btn btn-small btn-secondary" type="button" data-model-browse="' + esc(descriptor.id) + '"' + (descriptor.enabled ? '' : ' disabled') + '>Browse</button>' : '') +
      // Only show configure button when plugin is enabled and configurable
      (configurable && descriptor.enabled ? '<button class="btn btn-small btn-secondary" type="button" data-plugin-config="' + esc(descriptor.id) + '">Configure</button>' : '') +
      (!descriptor.builtin ? '<label class="switch" title="Enable plugin"><input type="checkbox" data-plugin-toggle="' + esc(descriptor.id) + '"' + (descriptor.enabled ? ' checked' : '') + ' aria-label="Enable ' + esc(descriptor.name) + '"><span></span></label>' : '') +
    '</div>' +
  '</div>';
}

function renderPlugins() {
  const providers = (S.plugins || []).filter((plugin) => plugin.kind === 'provider');
  const importers = (S.plugins || []).filter((plugin) => plugin.kind === 'importer');
  const workflows = (S.plugins || []).filter((plugin) => plugin.kind === 'workflow');
  const services = (S.plugins || []).filter((plugin) => plugin.kind === 'service');
  const modelSources = (S.plugins || []).filter((plugin) => plugin.kind === 'model_source');
  const providerRoot = $('#pluginProviders');
  const importerRoot = $('#pluginImporters');
  const workflowRoot = $('#pluginWorkflows');
  const serviceRoot = $('#pluginServices');
  const modelSourceRoot = $('#pluginModelSources');
  if (providerRoot) {
    providerRoot.innerHTML = providers.map(pluginRow).join('') ||
      '<div class="empty compact"><p>No providers installed.</p></div>';
    applyIcons(providerRoot);
    providerRoot.querySelectorAll('[data-plugin-config]').forEach((button) => {
      button.addEventListener('click', () => openPluginConfig(button.dataset.pluginConfig));
    });
    providerRoot.querySelectorAll('[data-plugin-toggle]').forEach((input) => {
      input.addEventListener('change', () => togglePlugin(input.dataset.pluginToggle, input.checked));
    });
    providerRoot.querySelectorAll('[data-plugin-settings]').forEach((button) => {
      button.addEventListener('click', () => setTab('settings'));
    });
  }
  if (importerRoot) {
    importerRoot.innerHTML = importers.map(pluginRow).join('') ||
      '<div class="empty compact"><p>No importers installed.</p></div>';
    applyIcons(importerRoot);
    importerRoot.querySelectorAll('[data-plugin-config]').forEach((button) => {
      button.addEventListener('click', () => openPluginConfig(button.dataset.pluginConfig));
    });
    importerRoot.querySelectorAll('[data-plugin-toggle]').forEach((input) => {
      input.addEventListener('change', () => togglePlugin(input.dataset.pluginToggle, input.checked));
    });
  }
  if (workflowRoot) {
    workflowRoot.innerHTML = workflows.map(pluginRow).join('') ||
      '<div class="empty compact"><p>No workflows installed.</p></div>';
    applyIcons(workflowRoot);
    workflowRoot.querySelectorAll('[data-plugin-config]').forEach((button) => {
      button.addEventListener('click', () => openPluginConfig(button.dataset.pluginConfig));
    });
    workflowRoot.querySelectorAll('[data-plugin-toggle]').forEach((input) => {
      input.addEventListener('change', () => togglePlugin(input.dataset.pluginToggle, input.checked));
    });
  }
  if (serviceRoot) {
    serviceRoot.innerHTML = services.map(pluginRow).join('') ||
      '<div class="empty compact"><p>No services installed.</p></div>';
    applyIcons(serviceRoot);
    serviceRoot.querySelectorAll('[data-plugin-config]').forEach((button) => {
      button.addEventListener('click', () => openPluginConfig(button.dataset.pluginConfig));
    });
    serviceRoot.querySelectorAll('[data-plugin-toggle]').forEach((input) => {
      input.addEventListener('change', () => togglePlugin(input.dataset.pluginToggle, input.checked));
    });
  }
  if (modelSourceRoot) {
    modelSourceRoot.innerHTML = modelSources.map(pluginRow).join('') ||
      '<div class="empty compact"><p>No model sources installed.</p></div>';
    applyIcons(modelSourceRoot);
    modelSourceRoot.querySelectorAll('[data-plugin-config]').forEach((button) => {
      button.addEventListener('click', () => openPluginConfig(button.dataset.pluginConfig));
    });
    modelSourceRoot.querySelectorAll('[data-plugin-toggle]').forEach((input) => {
      input.addEventListener('change', () => togglePlugin(input.dataset.pluginToggle, input.checked));
    });
    modelSourceRoot.querySelectorAll('[data-model-browse]').forEach((button) => {
      button.addEventListener('click', () => setTab('models'));
    });
  }
  const summary = $('#pluginsSummary');
  if (summary) {
    const errors = (S.plugins || []).filter((plugin) => !plugin.healthy).length;
    summary.textContent = providers.length + ' provider' + (providers.length === 1 ? '' : 's') +
      ' · ' + modelSources.length + ' model source' + (modelSources.length === 1 ? '' : 's') +
      ' · ' + importers.length + ' importer' + (importers.length === 1 ? '' : 's') +
      ' · ' + workflows.length + ' workflow' + (workflows.length === 1 ? '' : 's') +
      ' · ' + services.length + ' service' + (services.length === 1 ? '' : 's') +
      (errors ? ' · ' + errors + ' error' + (errors === 1 ? '' : 's') : '');
  }
  updateImportButtons();
  const banner = $('#pluginErrors');
  if (banner) {
    const failed = (S.plugins || []).filter((plugin) => !plugin.healthy);
    banner.hidden = failed.length === 0;
    const text = $('#pluginErrorsText');
    if (text) text.textContent = failed.map((plugin) => plugin.id + ': ' + (plugin.error || 'unhealthy')).join(' · ');
  }
}

function openPluginConfig(pluginId) {
  const descriptor = pluginById(pluginId);
  if (!descriptor) return;
  const config = descriptor.config || {};
  
  // Use renderFields to generate the fields HTML
  const fields = renderFields(descriptor.config_schema || [], config);
  
  openFormModal({
    title: 'Configure ' + descriptor.name,
    subtitle: 'Plugin v' + (descriptor.version || '?'),
    body: '<div class="plugin-config-form">' + fields + '</div>',
    focus: 'first',
    footer:
      (descriptor.config_actions || []).map((action) =>
        '<button class="btn btn-secondary" type="button" data-plugin-action="' + esc(action.id) + '">' + esc(action.label || action.id) + '</button>'
      ).join('') +
      '<span class="spacer"></span>' +
      '<button class="btn btn-secondary" type="button" data-close>Cancel</button>' +
      '<button class="btn btn-primary" id="pluginConfigSave" type="button">Save plugin settings</button>',
    onMount(root) {
      $$('[data-plugin-action]', root).forEach((button) => {
        button.addEventListener('click', async () => {
          setPending(button, true, 'Sending…');
          try {
            const data = await api('/api/plugins/' + encodeURIComponent(pluginId) + '/action', {
              method: 'POST',
              body: { action: button.dataset.pluginAction },
            });
            const result = data.result || {};
            if (result.ok) {
              toast(result.message || (result.results ? 'Test notification sent.' : 'Action completed.'), 'success');
            } else {
              const failures = (result.results || []).filter((entry) => !entry.ok)
                .map((entry) => entry.provider + ': ' + entry.error).join(' · ');
              toast('Some notifications failed. ' + (failures || 'Unknown error'), 'error');
            }
          } catch (error) {
            toast(error.message, 'error');
          } finally {
            setPending(button, false);
          }
        });
      });
      $('#pluginConfigSave', root).addEventListener('click', async (event) => {
        const button = event.currentTarget;
        const payload = {};
        $$('[data-plugin-field]', root).forEach((input) => {
          payload[input.dataset.pluginField] = input.type === 'checkbox' ? input.checked : input.value;
        });
        setPending(button, true, 'Saving…');
        try {
          const data = await api('/api/plugins/' + encodeURIComponent(pluginId) + '/config', { method: 'POST', body: payload });
          S.plugins = data.plugins || S.plugins;
          S.settings = data.settings || S.settings;
          closeModal(true);
          populateSettings(true);
          renderProviderCards();
          renderPlugins();
          renderEngineCard();
          toast('Plugin settings saved.', 'success');
        } catch (error) {
          setPending(button, false);
          toast(error.message, 'error');
        }
      });
    },
  });
}

async function togglePlugin(pluginId, enabled) {
  try {
    const data = await api('/api/plugins/' + encodeURIComponent(pluginId) + '/enable', { method: 'POST', body: { enabled } });
    S.plugins = data.plugins || S.plugins;
    S.settings = data.settings || S.settings;
    const form = $('#settingsForm');
    if (form && form.elements.plan_then_code) form.elements.plan_then_code.checked = Boolean(S.settings.plan_then_code);
    renderPlugins();
    renderProviderCards();
    renderEngineCard();
    updateDocumentTitle();
    // Close any open plugin config modal if disabling a plugin
    if (!enabled) {
      const modal = $('#pluginConfigModal');
      if (modal && modal.classList.contains('is-active')) {
        closeModal(true);
      }
    }
    toast((enabled ? 'Enabled ' : 'Disabled ') + pluginId + '.', 'success');
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function loadPlugins() {
  try {
    const data = await api('/api/plugins');
    S.plugins = data.plugins || [];
    renderPlugins();
    renderProviderCards();
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function reloadPlugins() {
  try {
    const data = await api('/api/plugins/reload', { method: 'POST' });
    S.plugins = data.plugins || [];
    renderPlugins();
    renderProviderCards();
    renderEngineCard();
    toast('Plugins reloaded.', 'success');
  } catch (error) {
    toast(error.message, 'error');
  }
}

function previewCliCommand() {
  const form = $('#settingsForm');
  const template = form.elements.command_template.value || '';
  const file = S.files[0];
  if (!file) {
    toast('Add a handoff first so the command can be previewed.', 'info');
    return;
  }
  if (!template.trim()) {
    toast('Set a command template first.', 'info');
    return;
  }
  const directory = (S.settings.handoff_dir || '').replace(/\/$/, '');
  const path = directory + '/' + file.filename;
  const mapping = {
    file: path,
    filename: file.filename,
    content: '<handoff contents>',
    dir: directory,
    workdir: S.settings.workdir || '',
    model: form.elements.cli_model ? form.elements.cli_model.value : '',
  };
  const command = template.replace(/\{(file|filename|content|dir|workdir|model)\}/g, (match, key) => {
    return key === 'content' ? "'<handoff contents>'" : shellQuote(mapping[key]);
  });
  openModal({
    title: 'Command preview',
    subtitle: 'The first handoff, with placeholders shell-quoted exactly as the runner does.',
    body: '<pre class="code-block" id="commandPreview"></pre><p class="hint">This preview does not execute anything. The real command substitutes the full handoff contents for <code>{content}</code>.</p>',
    focus: 'close',
    footer: '<button class="btn btn-secondary" data-close type="button">Close</button>',
    onMount(root) {
      $('#commandPreview', root).textContent = command;
    },
  });
}

/* -- modals -------------------------------------------------------------- */
function renderFields(fields, data = {}) {
  return fields.map((field) => {
    const key = field.key;
    const value = data[key] == null ? '' : data[key];
    const label = '<span>' + esc(field.label || key) + (field.optional ? ' <em>optional</em>' : '') + '</span>';

    if (field.type === 'switch') {
      const checked = ['1', 'true', 'on', 'yes'].includes(String(value).toLowerCase());
      return '<div class="switch-row compact"><div><strong>' + esc(field.label || key) + '</strong></div>' +
        '<label class="switch"><input type="checkbox" data-plugin-field="' + esc(key) + '"' + (checked ? ' checked' : '') + ' aria-label="' + esc(field.label || key) + '"><span></span></label></div>';
    }

    if (field.type === 'textarea') {
      return '<label class="field">' + label + '<textarea data-plugin-field="' + esc(key) + '" rows="3">' + esc(value) + '</textarea></label>';
    }

    if (field.type === 'select') {
      return '<label class="field">' + label + '<select data-plugin-field="' + esc(key) + '">' +
        (field.options || []).map((option) =>
          '<option value="' + esc(option.value) + '"' + (String(option.value) === String(value) ? ' selected' : '') + '>' + esc(option.label) + '</option>'
        ).join('') +
        '</select></label>';
    }

    const type = field.type === 'secret' ? 'password' : field.type === 'number' ? 'number' : 'text';
    const placeholder = field.type === 'secret'
      ? (data[key + '__set'] ? 'Saved secret — leave blank to keep' : 'Optional secret')
      : '';

    return '<label class="field">' + label + '<input type="' + type + '" data-plugin-field="' + esc(key) + '" value="' + (field.type === 'secret' ? '' : esc(value)) + '" placeholder="' + esc(placeholder) + '" spellcheck="false"></label>';
  }).join('');
}

function openFormModal(options) {
  openModal(options);
}

function openModal(options) {
  closeModal(true);
  const root = $('#modalRoot');
  const returnFocus = document.activeElement;
  root.innerHTML =
    '<div class="modal-backdrop is-active">' +
      '<div class="modal is-active ' + (options.wide ? 'modal-wide' : '') + '" role="dialog" aria-modal="true" aria-labelledby="modalTitle"' + (options.subtitle ? ' aria-describedby="modalSub"' : '') + ' tabindex="-1">' +
        '<div class="modal-head">' +
          '<div><h2 id="modalTitle"></h2>' + (options.subtitle ? '<p class="modal-sub" id="modalSub"></p>' : '') + '</div>' +
          '<button class="modal-close" type="button" data-close aria-label="Close dialog">' + icon('x') + '</button>' +
        '</div>' +
        '<div class="modal-body" id="modalBody"></div>' +
        '<div class="modal-foot"></div>' +
      '</div>' +
    '</div>';

  const modal = $('.modal', root);
  $('.modal-head h2', root).textContent = options.title || '';
  if (options.subtitle) $('.modal-sub', root).textContent = options.subtitle;
  const body = $('.modal-body', root);
  if (typeof options.body === 'string') body.innerHTML = options.body;
  else if (options.body) body.append(options.body);
  const foot = $('.modal-foot', root);
  if (typeof options.footer === 'string') foot.innerHTML = options.footer;
  else if (options.footer) foot.append(options.footer);

  S.modal = {
    options,
    returnFocus,
    modal,
    keyHandler: null,
  };

  // Handle focus trapping for the modal
  const focusables = $$('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])', modal);
  if (!focusables.length) {
    // If no focusable elements, focus the modal itself
    modal.focus();
  } else {
    // Focus first focusable element
    const first = focusables[0];
    first.focus();
  }

  $$('[data-close]', root).forEach((button) => button.addEventListener('click', () => requestCloseModal()));
  $('.modal-backdrop', root).addEventListener('mousedown', (event) => {
    if (event.target === event.currentTarget) requestCloseModal();
  });

  const trap = (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      requestCloseModal();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusables = $$('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])', modal)
      .filter((element) => element.offsetParent !== null);
    if (!focusables.length) {
      event.preventDefault();
      modal.focus();
      return;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };
  document.addEventListener('keydown', trap);
  S.modal.keyHandler = trap;

  const main = $('#main');
  const topbar = $('.topbar');
  if (main) main.inert = true;
  if (topbar) topbar.inert = true;
  document.body.style.overflow = 'hidden';
  setTimeout(() => {
    let focusTarget = null;
    if (options.focus === 'first') focusTarget = $('input:not([type="hidden"]):not([disabled]), textarea:not([disabled]), select:not([disabled])', modal);
    else if (options.focus === 'close') focusTarget = $('.modal-close', modal);
    else if (options.focus === 'cancel') focusTarget = $('[data-focus-cancel]', modal);
    else if (typeof options.focus === 'string') focusTarget = $(options.focus, modal);
    if (!focusTarget) focusTarget = $('.modal-close', modal) || modal;
    focusTarget.focus();
  }, 40);
  if (options.onMount) options.onMount(root);
}

function requestCloseModal() {
  if (S.modal && S.modal.options.beforeClose && !S.modal.options.beforeClose()) return;
  closeModal(true);
}

function closeModal(force = false) {
  const root = $('#modalRoot');
  if (!root) return;
  if (!force && S.modal && S.modal.options.beforeClose && !S.modal.options.beforeClose()) return;
  const state = S.modal;
  if (state && state.keyHandler) document.removeEventListener('keydown', state.keyHandler);
  root.innerHTML = '';
  document.body.style.overflow = '';
  const main = $('#main');
  const topbar = $('.topbar');
  if (main) main.inert = false;
  if (topbar) topbar.inert = false;
  S.modal = null;
  if (state && state.returnFocus && state.returnFocus.isConnected) {
    try { state.returnFocus.focus(); } catch (error) { /* ignore */ }
  }
  if (state && state.options.onClose) state.options.onClose();
}

function confirmDialog(options) {
  openFormModal({
    title: options.title,
    body: '<p class="modal-text">' + esc(options.text || '') + '</p>',
    footer:
      '<button class="btn btn-secondary" type="button" data-close data-focus-cancel>Cancel</button>' +
      '<button class="btn ' + (options.danger ? 'btn-danger' : 'btn-primary') + '" id="confirmAction" type="button">' +
        esc(options.confirm || 'Confirm') + '</button>',
    focus: 'cancel',
    onMount(root) {
      const button = $('#confirmAction', root);
      button.addEventListener('click', async () => {
        setPending(button, true, 'Working…');
        try {
          await options.onConfirm();
          closeModal(true);
        } catch (error) {
          setPending(button, false);
          toast(error.message, 'error');
        }
      });
    },
  });
}

function openNewHandoff() {
  let dirty = false;
  openFormModal({
    title: 'New handoff',
    subtitle: 'Saved into your handoff folder and appended to the queue.',
    body:
      '<label class="field"><span>Filename</span><input id="newFilename" value="handoff.md" spellcheck="false"></label>' +
      '<label class="field"><span>Content</span><textarea id="newContent" rows="13"># New handoff\n\n## Context\n\nWhat has already happened?\n\n## Goal\n\nWhat should the next agent accomplish?\n\n## Constraints\n\n- Keep changes focused.\n- Leave a short summary when done.\n</textarea></label>',
    footer:
      '<button class="btn btn-secondary" type="button" data-close>Cancel</button>' +
      '<button class="btn btn-primary" id="createHandoffBtn" type="button">Create handoff</button>',
    focus: 'first',
    beforeClose() {
      return !dirty || window.confirm('Discard this handoff draft?');
    },
    onMount(root) {
      const filename = $('#newFilename', root);
      const content = $('#newContent', root);
      const create = async () => {
        const button = $('#createHandoffBtn', root);
        const name = filename.value.trim() || 'handoff.md';
        setPending(button, true, 'Creating…');
        try {
          const data = await api('/api/files', { method: 'POST', body: { filename: name, content: content.value } });
          closeModal(true);
          toast('Handoff created as ' + data.filename + '.', 'success');
          const rescan = await api('/api/queue/rescan', { method: 'POST' });
          S.files = rescan.files;
          renderQueue();
        } catch (error) {
          setPending(button, false);
          toast(error.message, 'error');
        }
      };
      [filename, content].forEach((input) => input.addEventListener('input', () => { dirty = true; }));
      $('#createHandoffBtn', root).addEventListener('click', create);
      content.addEventListener('keydown', (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') create();
      });
    },
  });
}

/* -- task importers ------------------------------------------------------ */
function isOn(value) {
  return ['1', 'true', 'on', 'yes'].includes(String(value == null ? '' : value).toLowerCase());
}

function importerPlugins() {
  return (S.plugins || []).filter((plugin) => plugin.kind === 'importer' && plugin.healthy !== false);
}

function enabledImporters() {
  return importerPlugins().filter((plugin) => plugin.enabled);
}

function updateImportButtons() {
  const available = enabledImporters().length > 0;
  ['#importTasksBtn', '#emptyImportBtn'].forEach((selector) => {
    const button = $(selector);
    if (button) button.hidden = !available;
  });
}

function importModeOptions(selected) {
  const modes = [
    ['auto', 'Auto (detect)'],
    ['checkbox', 'Checkboxes'],
    ['numbered', 'Numbered list'],
    ['sections', 'Sections (headings)'],
    ['document', 'Whole document'],
  ];
  return modes.map(([value, label]) =>
    '<option value="' + value + '"' + (value === selected ? ' selected' : '') + '>' + esc(label) + '</option>'
  ).join('');
}

function importKindLabel(kind) {
  if (kind === 'checkbox') return 'Checkbox';
  if (kind === 'numbered') return 'Numbered';
  if (kind === 'heading') return 'Section';
  if (kind === 'document') return 'Document';
  return kind || 'Task';
}

function importTaskRow(task, state) {
  const isAdded = state.added.has(task.index);
  const completedBlocked = task.completed && !state.includeCompleted;
  const disabled = isAdded || completedBlocked;
  const checked = state.selected.has(task.index) || isAdded;
  const badges = [
    '<span class="badge">' + esc(importKindLabel(task.kind)) + '</span>',
    task.completed ? '<span class="badge is-muted">Done</span>' : '',
    isAdded ? '<span class="badge is-success">Added</span>' : '',
  ].join('');
  return '<div class="import-task' + (isAdded ? ' is-added' : '') + (completedBlocked ? ' is-muted' : '') + '">' +
    '<label class="import-task-check"><input type="checkbox" data-import-task="' + task.index + '"' +
      (checked ? ' checked' : '') + (disabled ? ' disabled' : '') + ' aria-label="Select ' + esc(task.title) + '"></label>' +
    '<div class="import-task-main">' +
      '<div class="import-task-title"><strong>' + esc(task.title) + '</strong>' + badges + '</div>' +
      '<div class="import-task-meta">Lines ' + task.start_line + '–' + task.end_line +
        (task.section ? ' · ' + esc(task.section) : '') + '</div>' +
      (task.excerpt ? '<p class="import-task-excerpt">' + esc(task.excerpt) + '</p>' : '') +
    '</div>' +
    '<button class="btn btn-small btn-secondary" type="button" data-import-add="' + task.index + '"' +
      (disabled ? ' disabled' : '') + '>' + (isAdded ? 'Added' : 'Add') + '</button>' +
  '</div>';
}

function updateImportAddButton(root, state) {
  const button = $('#importAddSelected', root);
  if (!button) return;
  const count = state.tasks.filter((task) =>
    state.selected.has(task.index) && !state.added.has(task.index) &&
    !(task.completed && !state.includeCompleted)
  ).length;
  button.disabled = state.adding || count === 0;
  button.textContent = state.adding ? 'Adding…' : 'Add selected' + (count ? ' (' + count + ')' : '');
  const sub = $('#importAddSubsteps', root);
  if (sub) {
    sub.hidden = state.importerId !== 'markdown-tasks';
    sub.disabled = state.adding || count === 0;
    sub.textContent = state.adding ? 'Adding…' : 'Add as sub-steps' + (count ? ' (' + count + ')' : '');
  }
}

function renderImportResults(root, state) {
  const host = $('#importResults', root);
  if (!host) return;
  if (!state.tasks.length) {
    host.innerHTML = '<div class="import-empty"><span data-icon="file" aria-hidden="true"></span><p>' +
      esc(state.emptyMessage || 'Preview the source to see the tasks it contains.') + '</p></div>';
    applyIcons(host);
    updateImportAddButton(root, state);
    return;
  }
  const eligible = state.tasks.filter((task) =>
    !state.added.has(task.index) && !(task.completed && !state.includeCompleted)
  );
  const allSelected = eligible.length > 0 && eligible.every((task) => state.selected.has(task.index));
  const completed = state.tasks.filter((task) => task.completed).length;
  const warnings = (state.warnings || []).map((warning) =>
    '<div class="import-warning">' + icon('alert') + '<span>' + esc(warning) + '</span></div>'
  ).join('');
  host.innerHTML =
    '<div class="import-summary">' +
      '<div><strong>' + state.tasks.length + ' task' + (state.tasks.length === 1 ? '' : 's') + ' detected</strong>' +
        (completed ? '<span class="muted"> · ' + completed + ' completed</span>' : '') +
        ((state.detectedMode || state.mode) ? '<span class="muted"> · ' + esc(state.detectedMode || state.mode) + '</span>' : '') + '</div>' +
      '<label class="import-select-all"><input type="checkbox" id="importSelectAll"' +
        (allSelected ? ' checked' : '') + '> Select all</label>' +
    '</div>' +
    warnings +
    '<div class="import-task-list">' + state.tasks.map((task) => importTaskRow(task, state)).join('') + '</div>';
  applyIcons(host);

  const selectAll = $('#importSelectAll', host);
  if (selectAll) {
    selectAll.addEventListener('change', (event) => {
      state.tasks.forEach((task) => {
        if (state.added.has(task.index) || (task.completed && !state.includeCompleted)) return;
        if (event.target.checked) state.selected.add(task.index);
        else state.selected.delete(task.index);
      });
      renderImportResults(root, state);
    });
  }
  $$('[data-import-task]', host).forEach((input) => {
    input.addEventListener('change', () => {
      const index = Number(input.dataset.importTask);
      if (input.checked) state.selected.add(index);
      else state.selected.delete(index);
      updateImportAddButton(root, state);
    });
  });
  $$('[data-import-add]', host).forEach((button) => {
    button.addEventListener('click', () => {
      if (state.adding) return;
      addImportTasks(root, state, [Number(button.dataset.importAdd)], false);
    });
  });
  updateImportAddButton(root, state);
}

async function addImportTasks(root, state, indexes, closeAfter, asSteps = false) {
  const selected = indexes.filter((index) => !state.added.has(index));
  if (!selected.length) return;
  if (!state.sourceHash || !state.previewHash) {
    toast('Preview the source before adding tasks.', 'info');
    return;
  }
  const generation = state.generation;
  const importerId = state.importerId;
  const sourceHash = state.sourceHash;
  const previewHash = state.previewHash;
  state.adding = true;
  updateImportAddButton(root, state);
  const endpoint = asSteps ? '/add-substeps' : '/add';
  try {
    const data = await api('/api/importers/' + encodeURIComponent(importerId) + endpoint, {
      method: 'POST',
      body: {
        content: state.content,
        source_name: state.sourceName,
        source_hash: sourceHash,
        preview_hash: previewHash,
        indexes: selected,
        mode: state.mode,
        include_completed: state.includeCompleted,
        enabled: state.enabled,
      },
    });
    S.files = Array.isArray(data.files) ? data.files : S.files;
    S.importHighlights = new Set((data.added || []).map((item) => item.filename));
    renderQueue();
    setTimeout(() => {
      S.importHighlights.clear();
      renderQueue(false);
    }, 5000);
    const count = (data.added || []).length || selected.length;
    const substeps = asSteps && (data.added || [])[0];
    const substepCount = substeps && typeof substeps.tasks === 'number' ? substeps.tasks : selected.length;
    toast(asSteps
      ? 'Added one handoff with ' + substepCount + ' sub-steps.'
      : 'Added ' + count + ' handoff' + (count === 1 ? '' : 's') + '.', 'success');
    if (data.warning) toast(data.warning, 'info');
    const stillCurrent = generation === state.generation &&
      importerId === state.importerId &&
      sourceHash === state.sourceHash &&
      previewHash === state.previewHash;
    if (stillCurrent) {
      selected.forEach((index) => state.added.add(index));
      if (closeAfter) closeModal(true);
      else renderImportResults(root, state);
    }
  } catch (error) {
    toast(error.message, 'error');
  } finally {
    state.adding = false;
    updateImportAddButton(root, state);
  }
}

function openTaskImport() {
  const importers = enabledImporters();
  if (!importers.length) {
    toast('Enable a task importer in Plugins first.', 'error');
    return;
  }
  const first = importers[0];
  const config = first.config || {};
  const modes = ['auto', 'checkbox', 'numbered', 'sections', 'document'];
  const state = {
    importerId: first.id,
    content: '',
    sourceName: 'pasted.md',
    sourceHash: '',
    previewHash: '',
    mode: modes.includes(config.mode) ? config.mode : 'auto',
    detectedMode: '',
    includeCompleted: isOn(config.include_completed),
    enabled: !isOn(config.add_disabled),
    tasks: [],
    selected: new Set(),
    added: new Set(),
    warnings: [],
    emptyMessage: '',
    adding: false,
    generation: 0,
  };
  const importerField = importers.length > 1
    ? '<label class="field"><span>Importer</span><select id="importImporter">' +
        importers.map((plugin) => '<option value="' + esc(plugin.id) + '"' +
          (plugin.id === first.id ? ' selected' : '') + '>' + esc(plugin.name) + '</option>').join('') +
      '</select></label>'
    : '';
  const queuedOptions = ['<option value="">Load from queue…</option>']
    .concat((S.files || []).map((file) =>
      '<option value="' + esc(file.filename) + '">' + esc(file.filename) + '</option>'
    )).join('');

  openModal({
    title: 'Import tasks',
    subtitle: 'Preview the tasks this document contains, then add the ones you want to the queue.',
    wide: true,
    body:
      '<div class="import-form">' +
        importerField +
        '<label class="field"><span>Markdown</span><textarea id="importContent" rows="9" placeholder="Paste markdown, choose a .md file, or load a URL…"></textarea></label>' +
        '<div class="import-source-actions">' +
          '<button class="btn btn-small btn-secondary" id="importChooseFile" type="button">' + icon('file') + 'Choose file</button>' +
          '<label class="field import-queue-pick"><span>Or use an existing handoff</span><select id="importQueued">' + queuedOptions + '</select></label>' +
        '</div>' +
        '<div class="import-url-row">' +
          '<label class="field"><span>Load from URL</span><input id="importUrl" type="url" placeholder="https://example.com/plan.md" spellcheck="false"></label>' +
          '<button class="btn btn-small btn-secondary" id="importUrlBtn" type="button">Load URL</button>' +
        '</div>' +
        '<div class="import-source-name"><label class="field"><span>Source name</span><input id="importSourceName" value="pasted.md" spellcheck="false"></label></div>' +
        '<div class="import-options">' +
          '<label class="field"><span>Detect as</span><select id="importMode">' + importModeOptions(state.mode) + '</select></label>' +
          '<div class="switch-row compact import-switch"><div><strong>Include completed</strong><p>Allow [x] tasks to be added.</p></div>' +
            '<label class="switch"><input type="checkbox" id="importIncludeCompleted"' + (state.includeCompleted ? ' checked' : '') + '><span></span></label></div>' +
          '<div class="switch-row compact import-switch"><div><strong>Add enabled</strong><p>Uncheck to add the new handoffs paused.</p></div>' +
            '<label class="switch"><input type="checkbox" id="importEnabled"' + (state.enabled ? ' checked' : '') + '><span></span></label></div>' +
        '</div>' +
        '<div class="import-preview-head">' +
          '<button class="btn btn-primary" id="importPreviewBtn" type="button">Preview tasks</button>' +
          '<div class="import-preview-side">' +
            '<span class="muted" id="importPreviewHint">Nothing is written until you add tasks.</span>' +
            '<button class="link-btn" id="importPromptBtn" type="button">Copy AI formatting prompt</button>' +
          '</div>' +
        '</div>' +
        '<div id="importResults" aria-live="polite"></div>' +
        '<input id="importFileInput" type="file" accept=".md,text/markdown" hidden>' +
      '</div>',
    footer:
      '<span class="spacer"></span>' +
      '<button class="btn btn-secondary" type="button" data-close>Cancel</button>' +
      '<button class="btn btn-primary" id="importAddSelected" type="button" disabled>Add selected</button>' +
      '<button class="btn btn-secondary" id="importAddSubsteps" type="button" disabled>Add as sub-steps</button>',
    focus: 'first',
    onMount(root) {
      const content = $('#importContent', root);
      const sourceName = $('#importSourceName', root);
      const mode = $('#importMode', root);
      const includeCompleted = $('#importIncludeCompleted', root);
      const enabled = $('#importEnabled', root);
      const previewButton = $('#importPreviewBtn', root);
      const fileInput = $('#importFileInput', root);

      const invalidate = () => {
        state.generation += 1;
        state.tasks = [];
        state.selected.clear();
        state.added.clear();
        state.sourceHash = '';
        state.previewHash = '';
        state.detectedMode = '';
        state.warnings = [];
        state.emptyMessage = '';
        renderImportResults(root, state);
      };
      const setSource = (text, name) => {
        state.content = text;
        state.sourceName = name || 'pasted.md';
        content.value = text;
        content.scrollTop = 0;
        sourceName.value = state.sourceName;
        invalidate();
      };

      content.addEventListener('input', () => {
        state.content = content.value;
        invalidate();
      });
      sourceName.addEventListener('input', () => {
        state.sourceName = sourceName.value.trim() || 'pasted.md';
      });
      mode.addEventListener('change', () => {
        state.mode = mode.value;
        invalidate();
      });
      includeCompleted.addEventListener('change', () => {
        state.includeCompleted = includeCompleted.checked;
        state.tasks.forEach((task) => {
          if (state.added.has(task.index)) return;
          if (state.includeCompleted) state.selected.add(task.index);
          else if (task.completed) state.selected.delete(task.index);
        });
        renderImportResults(root, state);
      });
      enabled.addEventListener('change', () => {
        state.enabled = enabled.checked;
      });

      $('#importChooseFile', root).addEventListener('click', () => fileInput.click());
      fileInput.addEventListener('change', async () => {
        const file = fileInput.files && fileInput.files[0];
        fileInput.value = '';
        if (!file) return;
        if (file.size > 5 * 1024 * 1024) {
          toast('Markdown files are limited to 5 MB.', 'error');
          return;
        }
        const generation = state.generation;
        try {
          const text = await file.text();
          if (generation !== state.generation) return;
          setSource(text, file.name);
        } catch (error) {
          toast('Could not read that file.', 'error');
        }
      });

      $('#importQueued', root).addEventListener('change', async (event) => {
        const filename = event.target.value;
        if (!filename) return;
        const generation = state.generation;
        event.target.disabled = true;
        try {
          const data = await api('/api/files/' + encodeURIComponent(filename) + '/content');
          if (generation !== state.generation) return;
          setSource(data.content, filename);
        } catch (error) {
          toast(error.message, 'error');
        } finally {
          event.target.disabled = false;
        }
      });

      $('#importUrlBtn', root).addEventListener('click', async (event) => {
        const url = $('#importUrl', root).value.trim();
        if (!url) {
          toast('Enter a URL first.', 'info');
          return;
        }
        const button = event.currentTarget;
        const generation = state.generation;
        const importerId = state.importerId;
        setPending(button, true, 'Loading…');
        try {
          const data = await api('/api/importers/' + encodeURIComponent(importerId) + '/fetch', {
            method: 'POST',
            body: { url },
          });
          if (generation !== state.generation || importerId !== state.importerId) return;
          setSource(data.content, data.source_name);
          toast('Loaded ' + data.source_name + '.', 'success');
        } catch (error) {
          toast(error.message, 'error');
        } finally {
          setPending(button, false);
        }
      });

      $('#importPromptBtn', root).addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(IMPORT_FORMAT_PROMPT);
          toast('AI formatting prompt copied.', 'success');
        } catch (error) {
          toast('Could not copy the formatting prompt.', 'error');
        }
      });

      const importerSelect = $('#importImporter', root);
      if (importerSelect) {
        importerSelect.addEventListener('change', () => {
          state.importerId = importerSelect.value;
          const descriptor = pluginById(state.importerId) || {};
          const next = descriptor.config || {};
          state.mode = modes.includes(next.mode) ? next.mode : 'auto';
          state.includeCompleted = isOn(next.include_completed);
          state.enabled = !isOn(next.add_disabled);
          mode.value = state.mode;
          includeCompleted.checked = state.includeCompleted;
          enabled.checked = state.enabled;
          invalidate();
        });
      }

      previewButton.addEventListener('click', async () => {
        const text = content.value;
        if (!text.trim()) {
          toast('Add some markdown first.', 'info');
          return;
        }
        const generation = state.generation;
        const importerId = state.importerId;
        const requestedMode = mode.value;
        setPending(previewButton, true, 'Previewing…');
        try {
          const data = await api('/api/importers/' + encodeURIComponent(importerId) + '/preview', {
            method: 'POST',
            body: {
              content: text,
              source_name: sourceName.value.trim() || 'pasted.md',
              mode: requestedMode,
            },
          });
          if (generation !== state.generation || importerId !== state.importerId) return;
          state.content = text;
          state.sourceName = data.source.name;
          sourceName.value = state.sourceName;
          state.sourceHash = data.source.hash;
          state.previewHash = data.preview_hash || '';
          state.tasks = data.tasks || [];
          state.warnings = data.warnings || [];
          state.mode = requestedMode;
          state.detectedMode = data.mode || requestedMode;
          state.selected = new Set(state.tasks
            .filter((task) => !task.completed || state.includeCompleted)
            .map((task) => task.index));
          state.added.clear();
          state.emptyMessage = state.tasks.length ? '' : 'No tasks found. Try a different detection mode, or choose “Whole document”.';
          renderImportResults(root, state);
        } catch (error) {
          toast(error.message, 'error');
        } finally {
          setPending(previewButton, false);
        }
      });

      $('#importAddSelected', root).addEventListener('click', () => {
        const indexes = state.tasks
          .filter((task) => state.selected.has(task.index) && !state.added.has(task.index))
          .filter((task) => !(task.completed && !state.includeCompleted))
          .map((task) => task.index);
        addImportTasks(root, state, indexes, true);
      });

      $('#importAddSubsteps', root).addEventListener('click', () => {
        if (state.importerId !== 'markdown-tasks') return;
        const indexes = state.tasks
          .filter((task) => state.selected.has(task.index) && !state.added.has(task.index))
          .filter((task) => !(task.completed && !state.includeCompleted))
          .map((task) => task.index);
        addImportTasks(root, state, indexes, true, true);
      });

      renderImportResults(root, state);
    },
  });
}

async function openPreview(filename) {
  try {
    const data = await api('/api/files/' + encodeURIComponent(filename) + '/content');
    openModal({
      title: filename,
      subtitle: 'Raw markdown',
      wide: true,
      body: '<pre class="code-block" id="previewCode"></pre>',
      focus: 'close',
      footer:
        '<button class="btn btn-secondary" id="previewDuplicate" type="button">' + icon('copy') + 'Duplicate</button>' +
        '<button class="btn btn-secondary" id="previewDownload" type="button">' + icon('download') + 'Download</button>' +
        '<button class="btn btn-secondary" id="previewEdit" type="button">' + icon('edit') + 'Edit</button>' +
        '<span class="spacer"></span>' +
        '<button class="btn btn-secondary" type="button" data-close>Close</button>' +
        '<button class="btn btn-primary" id="previewRun" type="button">' + icon('play') + 'Run this handoff</button>',
      onMount(root) {
        $('#previewCode', root).textContent = data.content;
        const runButton = $('#previewRun', root);
        const running = S.runner.state === 'running' || S.runner.state === 'stopping';
        runButton.disabled = running;
        if (running) runButton.title = 'A run is already in progress';
        runButton.addEventListener('click', () => {
          closeModal(true);
          startRun([filename]);
        });
        $('#previewDownload', root).addEventListener('click', () => {
          downloadText(filename, data.content, 'text/markdown;charset=utf-8');
          toast('Handoff downloaded.', 'success');
        });
        $('#previewDuplicate', root).addEventListener('click', async () => {
          try {
            const stem = filename.replace(/\.md$/i, '');
            const copy = stem + '-copy.md';
            const result = await api('/api/files', { method: 'POST', body: { filename: copy, content: data.content } });
            closeModal(true);
            toast('Duplicated as ' + result.filename + '.', 'success');
            const rescan = await api('/api/queue/rescan', { method: 'POST' });
            S.files = rescan.files;
            renderQueue();
          } catch (error) {
            toast(error.message, 'error');
          }
        });
        $('#previewEdit', root).addEventListener('click', () => {
          closeModal(true);
          openEditHandoff(filename, data.content);
        });
      },
    });
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function openEditHandoff(filename) {
  const file = S.files.find((entry) => entry.filename === filename);
  if (!file) return;
  let content = '';
  try {
    const data = await api('/api/files/' + encodeURIComponent(filename) + '/content');
    content = data.content || '';
  } catch (error) {
    toast(error.message, 'error');
    return;
  }

  let steps = [];
  if (S.settings.enable_step_models) {
    try {
      const data = await api('/api/files/' + encodeURIComponent(filename) + '/steps');
      steps = data.tasks || [];
    } catch (error) {
      steps = [];
    }
  }

  let dirty = false;
  const defaultModel = defaultModelForEngine();
  const modelOptions = modelOptionsHtml();
  const savedStepModels = file.step_models || {};
  const stepValue = (key) => {
    const saved = savedStepModels[key];
    return typeof saved === 'string' ? saved : (saved && saved.model) || '';
  };
  const stepsHtml = steps.length
    ? '<div class="edit-window-steps"><h3>Sub-steps</h3>' +
      steps.map((task) => {
        const saved = savedStepModels[task.key];
        const engine = saved && typeof saved === 'object' ? saved.engine || '' : '';
        return '<label class="field"><span>' + esc(task.title) + '</span>' +
          '<input name="step_model:' + esc(task.key) + '" type="text" list="editModelOptions" spellcheck="false"' +
          ' value="' + esc(stepValue(task.key)) + '"' +
          ' placeholder="Default · ' + esc(defaultModel) + '">' +
          modelIgnoredBadge(engine) +
        '</label>';
      }).join('') +
      '</div>'
    : '';

  openFormModal({
    title: 'Edit ' + filename,
    subtitle: 'Update the handoff and the way it runs.',
    wide: true,
    body:
      '<div class="edit-window">' +
        '<label class="field"><span>Content</span><textarea id="editContent" rows="16" spellcheck="false"></textarea></label>' +
        '<div class="edit-window-settings">' +
          '<label class="field"><span>Run mode</span><select name="mode">' +
            '<option value="single">Single run</option>' +
            '<option value="steps">Steps</option>' +
          '</select></label>' +
          '<label class="field"><span>Model override</span>' +
            '<input name="model" type="text" list="editModelOptions" spellcheck="false" placeholder="Default · ' + esc(defaultModel) + '">' +
            '<datalist id="editModelOptions">' + modelOptions + '</datalist>' +
          '</label>' +
          '<label class="switch-row compact"><span>Include in queue</span>' +
            '<span class="switch"><input name="enabled" type="checkbox"><span></span></span>' +
          '</label>' +
        '</div>' +
        stepsHtml +
      '</div>',
    focus: 'first',
    footer:
      '<button class="btn btn-secondary" type="button" id="cancelEditBtn">Cancel</button>' +
      '<button class="btn btn-primary" id="saveHandoffBtn" type="button">Save changes</button>',
    beforeClose() {
      return !dirty || window.confirm('Discard unsaved edits?');
    },
    onMount(root) {
      const textarea = $('#editContent', root);
      const modelInput = $('[name="model"]', root);
      const modeSelect = $('[name="mode"]', root);
      const enabledInput = $('[name="enabled"]', root);
      const stepInputs = $$('[name^="step_model:"]', root);
      textarea.value = content;
      modelInput.value = file.model || '';
      modeSelect.value = file.mode === 'steps' ? 'steps' : 'single';
      enabledInput.checked = Boolean(file.enabled);
      [textarea, modelInput, modeSelect, enabledInput, ...stepInputs].forEach((input) => {
        input.addEventListener('input', () => { dirty = true; });
        input.addEventListener('change', () => { dirty = true; });
      });

      $('#cancelEditBtn', root).addEventListener('click', () => requestCloseModal());
      const save = async () => {
        const button = $('#saveHandoffBtn', root);
        setPending(button, true, 'Saving…');
        try {
          if (textarea.value !== content) {
            await api('/api/files/' + encodeURIComponent(filename), {
              method: 'PUT',
              body: { content: textarea.value },
            });
          }
          const stepModels = {};
          stepInputs.forEach((input) => {
            const key = input.name.slice('step_model:'.length);
            const value = input.value.trim();
            if (value) stepModels[key] = { model: value };
            else if (savedStepModels[key]) stepModels[key] = { model: '' };
          });
          const payload = {
            filename,
            model: modelInput.value.trim(),
            mode: modeSelect.value,
            enabled: enabledInput.checked,
          };
          if (Object.keys(stepModels).length) payload.step_models = stepModels;
          const data = await api('/api/queue/files/' + encodeURIComponent(filename), {
            method: 'PATCH',
            body: payload,
          });
          S.files = data.files || S.files;
          dirty = false;
          closeModal(true);
          renderQueue();
          toast('Handoff saved.', 'success');
        } catch (error) {
          setPending(button, false);
          toast(error.message, 'error');
        }
      };
      $('#saveHandoffBtn', root).addEventListener('click', save);
      textarea.addEventListener('keydown', (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') save();
      });
    },
  });
}

function openHelp() {
  openModal({
    title: 'Keyboard shortcuts & help',
    body:
      '<div class="help-grid">' +
        '<div><kbd>Ctrl/Cmd</kbd> + <kbd>Enter</kbd><span>Run the enabled handoffs</span></div>' +
        '<div><kbd>Ctrl/Cmd</kbd> + <kbd>.</kbd><span>Stop the active run</span></div>' +
        '<div><kbd>Ctrl/Cmd</kbd> + <kbd>S</kbd><span>Save settings</span></div>' +
        '<div><kbd>Alt</kbd> + <kbd>↑</kbd> / <kbd>↓</kbd><span>Reorder the focused handoff</span></div>' +
        '<div><kbd>Enter</kbd> / <kbd>Space</kbd><span>Preview a focused handoff</span></div>' +
        '<div><kbd>R</kbd><span>Run the focused handoff</span></div>' +
        '<div><kbd>?</kbd><span>Open this dialog</span></div>' +
        '<div><kbd>Esc</kbd><span>Close a dialog</span></div>' +
      '</div>' +
      '<p class="hint help-note">Handoff Runner executes commands locally. Only run handoffs you trust, and keep the server bound to 127.0.0.1 unless you understand the exposure.</p>',
    focus: 'close',
    footer: '<button class="btn btn-secondary" type="button" data-close>Close</button>',
  });
}

function confirmDelete(file) {
  confirmDialog({
    title: 'Delete “' + file.filename + '”?',
    text: 'This removes the markdown file from disk as well as from the queue. Run history is kept.',
    confirm: 'Delete file',
    danger: true,
    async onConfirm() {
      let content = null;
      try {
        const data = await api('/api/files/' + encodeURIComponent(file.filename) + '/content');
        content = data.content;
      } catch (error) {
        /* If the file cannot be read, still allow deletion. */
      }
      const data = await api('/api/files/' + encodeURIComponent(file.filename), { method: 'DELETE' });
      S.files = data.files;
      renderQueue();
      toast('Deleted ' + file.filename + '.', 'success', {
        duration: 8000,
        action: content == null ? null : {
          label: 'Undo',
          onClick: async () => {
            await api('/api/files', { method: 'POST', body: { filename: file.filename, content } });
            const rescan = await api('/api/queue/rescan', { method: 'POST' });
            S.files = rescan.files;
            renderQueue();
            toast('Handoff restored.', 'success');
          },
        },
      });
    },
  });
}

/* -- static events ------------------------------------------------------- */
function bindStaticEvents() {
  $$('.segmented-item').forEach((button) => {
    button.addEventListener('click', () => setTab(button.dataset.tab));
  });
  bindTabKeyboard();
  bindModelsTab();

  if ($('#perfRefreshBtn')) $('#perfRefreshBtn').addEventListener('click', () => loadPerformance());
  if ($('#perfExportBtn')) $('#perfExportBtn').addEventListener('click', exportPerformance);
  if ($('#perfResetBtn')) $('#perfResetBtn').addEventListener('click', resetPerformance);
  const perfRuns = $('#perfRuns');
  if (perfRuns) {
    perfRuns.addEventListener('click', (event) => {
      const link = event.target.closest('[data-perf-run]');
      if (!link) return;
      event.preventDefault();
      setTab('history');
      const runId = Number(link.dataset.perfRun);
      if (Number.isFinite(runId)) setTimeout(() => openRunDetail(runId), 150);
    });
  }

  $$('[data-goto]').forEach((button) => {
    button.addEventListener('click', () => setTab(button.dataset.goto));
  });

  window.addEventListener('hashchange', () => {
    setTab(location.hash.replace('#', '') || 'queue', false);
  });

  $('#themeBtn').addEventListener('click', cycleTheme);
  $('#helpBtn').addEventListener('click', openHelp);
  if (window.matchMedia) {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      if ((document.documentElement.dataset.themeMode || 'system') === 'system') applyTheme('system', false);
    });
  }

  $('#globalRunBtn').addEventListener('click', () => startRun(null));
  $('#globalStopBtn').addEventListener('click', stopRun);
  $('#newBtn').addEventListener('click', openNewHandoff);
  $('#importTasksBtn').addEventListener('click', openTaskImport);
  $('#emptyImportBtn').addEventListener('click', openTaskImport);
  $('#stopBtn').addEventListener('click', stopRun);
  $('#approvalAllowBtn').addEventListener('click', () => decideApproval('allow'));
  $('#approvalRunBtn').addEventListener('click', () => decideApproval('allow_all_run'));
  $('#approvalDenyBtn').addEventListener('click', () => decideApproval('deny'));
  $('#rerunBtn').addEventListener('click', rerunLast);
  $('#runnerRetryBtn').addEventListener('click', retryFailed);
  $('#retryWholeHandoff').addEventListener('change', (event) => {
    prefSet('hr-retry-whole', event.target.checked ? '1' : '0');
  });
  $('#runnerHistoryBtn').addEventListener('click', () => setTab('history'));
  $('#llamaToggle').addEventListener('click', () => {
    const state = (S.llama && S.llama.state) || 'stopped';
    if (state === 'running' || state === 'loading' || state === 'stopping') stopLlama();
    else startLlama();
  });

  $('#rescanBtn').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    setPending(button, true);
    try {
      const data = await api('/api/queue/rescan', { method: 'POST' });
      S.files = data.files;
      renderQueue();
      toast('Folder rescanned.', 'success');
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      setPending(button, false);
    }
  });

  $('#chooseBtn').addEventListener('click', () => $('#fileInput').click());
  $('#emptyChooseBtn').addEventListener('click', () => $('#fileInput').click());
  $('#emptyNewBtn').addEventListener('click', openNewHandoff);
  $('#dropzone').addEventListener('click', (event) => {
    if (event.target.closest('button')) return;
    $('#fileInput').click();
  });
  $('#dropzone').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      $('#fileInput').click();
    }
  });

  $('#fileInput').addEventListener('change', async (event) => {
    // Snapshot before clearing: resetting the input can empty the live list.
    const files = Array.from(event.target.files || []);
    event.target.value = '';
    await uploadFiles(files);
  });

  bindFileDrop();
  bindQueueDrag();

  $('#queueFilter').addEventListener('input', (event) => {
    S.queueFilter = event.target.value;
    renderQueue(false);
  });
  $('#queueFilterClearBtn').addEventListener('click', () => {
    S.queueFilter = '';
    $('#queueFilter').value = '';
    renderQueue(false);
  });

  $('#copyPathBtn').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(S.settings.handoff_dir || '');
      toast('Handoff folder copied.', 'success');
    } catch (error) {
      toast('Could not copy the path.', 'error');
    }
  });

  $('#queueList').addEventListener('click', onQueueClick);
  $('#queueList').addEventListener('change', onQueueChange);
  $('#queueList').addEventListener('keydown', onQueueKeydown);

  $('#historySearch').addEventListener('input', (event) => {
    const value = event.target.value;
    clearTimeout(S.historySearchTimer);
    S.historySearchTimer = setTimeout(() => {
      S.historyFilter = value;
      renderHistory();
    }, 120);
  });
  $('#historyFilters').addEventListener('click', (event) => {
    const chip = event.target.closest('[data-history-status]');
    if (!chip) return;
    S.historyStatus = chip.dataset.historyStatus;
    renderHistory();
  });
  $('#historyList').addEventListener('click', onHistoryClick);
  $('#historyList').addEventListener('keydown', onHistoryKeydown);
  $('#clearHistoryFilterBtn').addEventListener('click', () => {
    S.historyFilter = '';
    S.historyStatus = 'all';
    $('#historySearch').value = '';
    renderHistory();
  });
  $('#historyMoreBtn').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    setPending(button, true, 'Loading…');
    S.historyLimit = Math.min(HISTORY_MAX, S.historyLimit + 100);
    await loadHistory(true);
    setPending(button, false);
  });
  $('#clearHistoryBtn').addEventListener('click', () => {
    if (S.runner.state === 'running' || S.runner.state === 'stopping') {
      toast('Stop the current run before clearing history.', 'info');
      return;
    }
    confirmDialog({
      title: 'Clear all run history?',
      text: 'This deletes every recorded run and its output. Your handoff files are untouched.',
      confirm: 'Clear history',
      danger: true,
      async onConfirm() {
        await api('/api/history', { method: 'DELETE' });
        S.historyLimit = 100;
        await loadHistory(true);
        toast('History cleared.', 'success');
      },
    });
  });

  // Settings
  $('#settingsForm').addEventListener('input', (event) => {
    if (event.target.name) {
      refreshDirty();
      renderSettingsSafety();
    }
  });
  $('#settingsForm').addEventListener('change', (event) => {
    if (event.target.name) {
      refreshDirty();
      renderSettingsSafety();
    }
  });
  $('#settingsForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    await saveSettings();
  });
  const profileSelect = $('#modelProfileSelect');
  if (profileSelect) {
    profileSelect.addEventListener('change', (event) => {
      const profile = (S.modelProfiles || {})[event.target.value];
      if (profile) applyModelProfile(profile);
    });
  }
  const profileReload = $('#modelProfileReload');
  if (profileReload) profileReload.addEventListener('click', () => loadModelProfiles());
  
  // Save current settings as a new model profile
  const profileSave = $('#modelProfileSave');
  if (profileSave) {
    profileSave.addEventListener('click', async () => {
      const form = $('#settingsForm');
      if (!form) return;
      
      // Collect current settings from the form
      const formData = new FormData(form);
      const settings = {};
      for (const [key, value] of formData.entries()) {
        if (key.startsWith('plugin.')) {
          // Handle plugin settings
          settings[key] = value;
        } else if (key === 'engine') {
          // For engine setting, we need to check if it's a custom engine or not
          settings.engine = value;
        } else {
          // Standard settings
          settings[key] = value;
        }
      }
      
      // Prompt for profile name
      const profileName = prompt('Enter a name for this model profile:');
      if (!profileName) return;
      
      try {
        setPending(profileSave, true, 'Saving...');
        const response = await api('/api/model-profiles', {
          method: 'POST',
          body: {
            name: profileName,
            profile: { engine: settings.engine || '', settings }
          }
        });
        
        // Reload profiles to include the new one
        await loadModelProfiles();
        
        toast('Profile saved successfully.', 'success');
      } catch (error) {
        toast('Failed to save profile: ' + error.message, 'error');
      } finally {
        setPending(profileSave, false);
      }
    });
  }
  
  // Update the selected model profile
  const profileUpdate = $('#modelProfileUpdate');
  if (profileUpdate) {
    profileUpdate.addEventListener('click', async () => {
      const select = $('#modelProfileSelect');
      if (!select || !select.value) {
        toast('Please select a profile to update.', 'info');
        return;
      }
      
      const profileName = select.value;
      const form = $('#settingsForm');
      if (!form) return;
      
      // Collect current settings from the form
      const formData = new FormData(form);
      const settings = {};
      for (const [key, value] of formData.entries()) {
        if (key.startsWith('plugin.')) {
          // Handle plugin settings
          settings[key] = value;
        } else if (key === 'engine') {
          // For engine setting, we need to check if it's a custom engine or not
          settings.engine = value;
        } else {
          // Standard settings
          settings[key] = value;
        }
      }
      
      try {
        setPending(profileUpdate, true, 'Updating...');
        const response = await api('/api/model-profiles', {
          method: 'POST',
          body: {
            name: profileName,
            profile: { engine: settings.engine || '', settings }
          }
        });
        
        // Reload profiles to reflect changes
        await loadModelProfiles();
        
        toast('Profile updated successfully.', 'success');
      } catch (error) {
        toast('Failed to update profile: ' + error.message, 'error');
      } finally {
        setPending(profileUpdate, false);
      }
    });
  }
  
  // Delete the selected model profile
  const profileDelete = $('#modelProfileDelete');
  if (profileDelete) {
    profileDelete.addEventListener('click', async () => {
      const select = $('#modelProfileSelect');
      if (!select || !select.value) {
        toast('Please select a profile to delete.', 'info');
        return;
      }
      
      const profileName = select.value;
      if (!confirm(`Are you sure you want to delete the profile "${profileName}"?`)) {
        return;
      }
      
      try {
        setPending(profileDelete, true, 'Deleting...');
        await api('/api/model-profiles/' + encodeURIComponent(profileName), {
          method: 'DELETE'
        });
        
        // Reload profiles to remove the deleted one
        await loadModelProfiles();
        
        toast('Profile deleted successfully.', 'success');
      } catch (error) {
        toast('Failed to delete profile: ' + error.message, 'error');
      } finally {
        setPending(profileDelete, false);
      }
    });
  }
  $('#discardBtn').addEventListener('click', discardSettings);
  $('#enginePicker').addEventListener('click', (event) => {
    const button = event.target.closest('.engine-option[data-engine]');
    if (!button || button.disabled) return;
    setEngineUI(button.dataset.engine);
    refreshDirty();
    if (button.dataset.engine === 'opencode') loadOpenCodeModels(false);
    if (button.dataset.engine === 'local') {
      loadGgufModels(false);
      loadLlamaInstallOptions(false);
    }
    if (button.dataset.engine === 'api') renderApiMeta();
  });
  $('#engineCollapseBtn').addEventListener('click', () => {
    const body = $('#engineBody');
    const collapsed = body ? !body.hidden : false;
    applyEngineCollapsed(collapsed);
    prefSet('hr-engine-open', collapsed ? '0' : '1');
  });
  $('#backupsCollapseBtn').addEventListener('click', () => {
    const body = $('#backupsBody');
    const collapsed = body ? !body.hidden : false;
    applyBackupsCollapsed(collapsed);
    prefSet('hr-backups-open', collapsed ? '0' : '1');
  });
  $('#pluginsCollapseBtn').addEventListener('click', () => {
    const body = $('#pluginsBody');
    const collapsed = body ? !body.hidden : false;
    applyPluginsCollapsed(collapsed);
    prefSet('hr-plugins-open', collapsed ? '0' : '1');
  });
  $$('[data-settings-jump]').forEach((button) => {
    button.addEventListener('click', () => {
      const target = document.getElementById(button.dataset.settingsJump);
      if (!target) return;
      $$('[data-settings-jump]').forEach((entry) => {
        entry.classList.toggle('is-active', entry === button);
      });
      target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  });
  $('.engine-panels').addEventListener('click', (event) => {
    const button = event.target.closest('[data-plugin-configure]');
    if (!button) return;
    const openConfig = () => {
      if (S.tab !== 'settings') setTab('settings');
      setTimeout(() => openPluginConfig(button.dataset.pluginConfigure), 100);
    };
    // Saving plugin settings repopulates the whole settings form, so a dirty
    // form must be resolved first instead of being silently overwritten.
    if (S.settingsDirty) openDirtySettingsDialog('settings', openConfig);
    else openConfig();
  });
  $('#cliPresets').addEventListener('click', (event) => {
    const chip = event.target.closest('[data-preset]');
    if (!chip) return;
    const form = $('#settingsForm');
    form.elements.command_template.value = chip.dataset.preset;
    refreshDirty();
  });
  $('#cliPreviewBtn').addEventListener('click', previewCliCommand);
  $('#pluginsReloadBtn').addEventListener('click', reloadPlugins);
  $('#pluginsFolderBtn').addEventListener('click', async () => {
    const path = (S.paths && S.paths.base ? S.paths.base : '') + '/plugins';
    try {
      await navigator.clipboard.writeText(path);
      toast('Plugins folder path copied.', 'success');
    } catch (error) {
      toast('Could not copy the plugins folder path.', 'error');
    }
  });
  $('#apiRefresh').addEventListener('click', loadApiModels);
  $('#llamaInstallBtn').addEventListener('click', installLlama);
  $('#llamaInstallCancel').addEventListener('click', cancelLlamaInstall);
  $('#browseModelsBtn').addEventListener('click', () => setTab('models'));
  $('#modelDownloadCancel').addEventListener('click', cancelModelDownload);
  $('#opencodeRefresh').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    setPending(button, true, 'Refreshing…');
    const ok = await loadOpenCodeModels(true);
    setPending(button, false);
    if (ok) toast('Models refreshed.', 'success');
    else toast('Could not refresh OpenCode models.', 'error');
  });
  $('#llamaRefresh').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    setPending(button, true, 'Scanning…');
    const ok = await loadGgufModels(true);
    setPending(button, false);
    if (ok) toast(S.ggufModels.length + ' model file' + (S.ggufModels.length === 1 ? '' : 's') + ' found.', 'success');
    else toast('Could not scan for models.', 'error');
  });
  $('#llamaStartBtn').addEventListener('click', startLlama);
  $('#llamaStopBtn').addEventListener('click', stopLlama);
  $('#systemRefreshBtn').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    setPending(button, true);
    const ok = await loadSystem();
    setPending(button, false);
    if (ok) toast('System information refreshed.', 'success');
    else toast('Could not load system information.', 'error');
  });
  const retentionMode = $('#backupRetentionMode');
  if (retentionMode) retentionMode.addEventListener('change', renderRetentionControls);
  $('#backupsRefreshBtn').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    setPending(button, true);
    const ok = await loadBackups();
    setPending(button, false);
    if (ok) toast('Backups refreshed.', 'success');
    else toast('Could not load backups.', 'error');
  });
  $('#backupPruneBtn').addEventListener('click', (event) => applyBackupPolicy(event.currentTarget));
  const backupsList = $('#backupsList');
  if (backupsList) {
    backupsList.addEventListener('change', (event) => {
      if (event.target.matches('input[data-backup-check]')) updateBackupSelection();
    });
    backupsList.addEventListener('click', async (event) => {
      const toggle = event.target.closest('[data-backup-toggle]');
      if (toggle) {
        const run = toggle.closest('.backup-run');
        const snapshots = $('.backup-snapshots', run);
        if (snapshots) {
          const hidden = snapshots.hidden;
          snapshots.hidden = !hidden;
          toggle.setAttribute('aria-expanded', hidden ? 'true' : 'false');
          toggle.classList.toggle('is-collapsed', !hidden);
        }
        return;
      }
      const copy = event.target.closest('[data-copy-path]');
      if (copy) {
        try {
          await navigator.clipboard.writeText(copy.dataset.copyPath);
          toast('Path copied.', 'success');
        } catch (error) {
          toast('Could not copy the path.', 'error');
        }
        return;
      }
      const deleteRun = event.target.closest('[data-backup-delete-run]');
      if (deleteRun) {
        const runName = deleteRun.dataset.run;
        confirmDialog({
          title: 'Delete this backup run?',
          text: 'This removes every snapshot in ' + runName + '. Handoff files and the working directory are untouched.',
          confirm: 'Delete run',
          danger: true,
          async onConfirm() {
            await deleteBackupSelection(runName, null);
            toast('Backup run deleted.', 'success');
          },
        });
        return;
      }
      const deleteSelected = event.target.closest('[data-backup-delete-selected]');
      if (deleteSelected) {
        const run = deleteSelected.closest('.backup-run');
        const names = $$('input[data-backup-check]:checked', run).map((input) => input.dataset.snapshot);
        if (!names.length) return;
        confirmDialog({
          title: 'Delete selected snapshots?',
          text: 'This removes ' + names.length + ' snapshot' + (names.length === 1 ? '' : 's') + ' from ' + deleteSelected.dataset.run + '.',
          confirm: 'Delete snapshots',
          danger: true,
          async onConfirm() {
            await deleteBackupSelection(deleteSelected.dataset.run, names);
            toast('Selected snapshots deleted.', 'success');
          },
        });
        return;
      }
      const restore = event.target.closest('[data-backup-restore]');
      if (restore) {
        openBackupRestoreModal(restore.dataset.run, restore.dataset.snapshot);
      }
    });
  }
  $$('[data-copy-field]').forEach((button) => {
    button.addEventListener('click', async () => {
      const field = document.getElementById(button.dataset.copyField);
      if (!field) return;
      try {
        await navigator.clipboard.writeText(field.value);
        toast('Path copied.', 'success');
      } catch (error) {
        toast('Could not copy the path.', 'error');
      }
    });
  });
  const autoInput = $('#settingsForm').elements.opencode_auto;
  if (autoInput) {
    autoInput.addEventListener('change', () => {
      if (S.suppressAutoConfirm) return;
      if (!autoInput.checked) {
        renderSettingsSafety();
        return;
      }
      S.suppressAutoConfirm = true;
      autoInput.checked = false;
      S.suppressAutoConfirm = false;
      confirmDialog({
        title: 'Enable auto-approve?',
        text: 'With --auto, the agent can modify files and run tools without asking for confirmation. Only enable this for handoffs you trust.',
        confirm: 'Enable auto-approve',
        danger: true,
        async onConfirm() {
          S.suppressAutoConfirm = true;
          autoInput.checked = true;
          S.suppressAutoConfirm = false;
          refreshDirty();
          renderSettingsSafety();
        },
      });
    });
  }

  // Terminal tools
  $('#autoScroll').addEventListener('change', (event) => {
    prefSet('hr-auto-scroll', event.target.checked ? '1' : '0');
    if (event.target.checked) {
      S.autoScrollPinned = true;
      S.unseenLines = 0;
      setJumpLatest(0);
      const terminal = $('#terminal');
      terminal.scrollTop = terminal.scrollHeight;
    }
  });
  $('#jumpLatestBtn').addEventListener('click', () => {
    const checkbox = $('#autoScroll');
    checkbox.checked = true;
    prefSet('hr-auto-scroll', '1');
    S.autoScrollPinned = true;
    S.unseenLines = 0;
    setJumpLatest(0);
    const terminal = $('#terminal');
    terminal.scrollTop = terminal.scrollHeight;
  });
  $('#terminal').addEventListener('scroll', onTerminalScroll);
  $('#termTimeBtn').addEventListener('click', () => {
    const terminal = $('#terminal');
    const show = terminal.classList.toggle('hide-time') === false;
    $('#termTimeBtn').setAttribute('aria-pressed', show ? 'true' : 'false');
    prefSet('hr-term-time', show ? '1' : '0');
  });
  $('#termWrapBtn').addEventListener('click', () => {
    const terminal = $('#terminal');
    const wrap = terminal.classList.toggle('nowrap') === false;
    $('#termWrapBtn').setAttribute('aria-pressed', wrap ? 'true' : 'false');
    prefSet('hr-term-wrap', wrap ? '1' : '0');
  });
  $('#termCopyBtn').addEventListener('click', copyTerminal);
  $('#termDownloadBtn').addEventListener('click', downloadTerminal);
  $('#termClearBtn').addEventListener('click', clearTerminalView);
  const taskClose = $('#taskOutputClose');
  if (taskClose) {
    taskClose.addEventListener('click', () => { $('#taskOutput').hidden = true; });
  }
  const taskRefresh = $('#taskOutputRefresh');
  if (taskRefresh) {
    taskRefresh.addEventListener('click', () => {
      const panel = $('#taskOutput');
      if (panel && panel.dataset.taskId) viewTaskOutput(panel.dataset.taskId);
    });
  }

  document.addEventListener('keydown', (event) => {
    if (S.modal) return;
    const tag = document.activeElement ? document.activeElement.tagName : '';    const typing = tag === 'TEXTAREA' || tag === 'INPUT' || tag === 'SELECT';
    if (event.key === '?' && !typing && !S.modal) {
      event.preventDefault();
      openHelp();
    }
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      if (typing) return;
      event.preventDefault();
      if (S.runner.state !== 'running' && S.runner.state !== 'stopping') startRun(null);
    }
    if ((event.metaKey || event.ctrlKey) && event.key === '.') {
      if (S.runner.state === 'running' || S.runner.state === 'stopping') {
        event.preventDefault();
        stopRun();
      }
    }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
      if (S.tab === 'settings') {
        event.preventDefault();
        saveSettings();
      }
    }
  });

  // Pause full-page refresh polling while a modal is open.
  window.addEventListener('beforeunload', (event) => {
    if (S.settingsDirty) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  $('#appErrorRetry').addEventListener('click', () => {
    hideAppError();
    refreshState();
  });

  window.addEventListener('focus', () => {
    if (S.tab === 'queue' && S.runner.state === 'idle') refreshFilesQuiet();
  });

  // Clicking anywhere outside the row actions closes an open overflow menu.
  document.addEventListener('click', (event) => {
    if (!event.target.closest('.queue-actions')) closeRowMenus();
  });
}

function bindFileDrop() {
  const overlay = $('#dropOverlay');
  let depth = 0;
  const hasFiles = (event) => event.dataTransfer && Array.from(event.dataTransfer.types || []).includes('Files');
  document.addEventListener('dragenter', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth += 1;
    overlay.hidden = false;
    document.body.classList.add('is-dragging-files');
  });
  document.addEventListener('dragover', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
  });
  document.addEventListener('dragleave', (event) => {
    if (!hasFiles(event)) return;
    depth = Math.max(0, depth - 1);
    if (depth === 0 || event.relatedTarget === null) {
      depth = 0;
      overlay.hidden = true;
      document.body.classList.remove('is-dragging-files');
    }
  });
  document.addEventListener('drop', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth = 0;
    overlay.hidden = true;
    document.body.classList.remove('is-dragging-files');
    if (event.dataTransfer && event.dataTransfer.files) uploadFiles(event.dataTransfer.files);
  });
  const dropzone = $('#dropzone');
  ['dragenter', 'dragover'].forEach((name) => {
    dropzone.addEventListener(name, (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dropzone.classList.add('is-over');
    });
  });
  ['dragleave', 'dragend'].forEach((name) => {
    dropzone.addEventListener(name, () => dropzone.classList.remove('is-over'));
  });
}

function closeRowMenus() {
  $$('.row-menu').forEach((menu) => { menu.hidden = true; });
  $$('[data-act="menu"]').forEach((button) => button.setAttribute('aria-expanded', 'false'));
}

function onQueueClick(event) {
  const row = event.target.closest('.queue-item');
  const stepsPanel = event.target.closest('.queue-steps');
  if (!row && !stepsPanel) return;
  const filename = row ? row.dataset.filename : stepsPanel.dataset.filename;
  const file = S.files.find((entry) => entry.filename === filename);
  if (!file) return;
  const button = event.target.closest('[data-act]');
  const action = button ? button.dataset.act : null;
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  if (action === 'menu' && row) {
    const menu = $('.row-menu', row);
    const willOpen = Boolean(menu && menu.hidden);
    closeRowMenus();
    if (menu && willOpen) {
      menu.hidden = false;
      button.setAttribute('aria-expanded', 'true');
    }
    return;
  }
  closeRowMenus();
  if (action === 'preview') openPreview(file.filename);
  else if (action === 'edit') openEditHandoff(file.filename);
  else if (action === 'steps' && !running) toggleQueueSteps(file.filename);
  else if (action === 'steps-preview') toggleStepsPreview(file.filename);
  else if (action === 'run' && !running) startRun([file.filename]);
  else if (action === 'delete' && !running) confirmDelete(file);
  else if (action === 'up' && !running) moveBy(file.filename, -1);
  else if (action === 'down' && !running) moveBy(file.filename, 1);
  else if (!button && row && event.target.closest('.queue-main')) openPreview(file.filename);
}

async function onQueueChange(event) {
  if (event.target.dataset.stepModel !== undefined && event.target.dataset.stepKey) {
    const filename = event.target.dataset.stepFile;
    const stepKey = event.target.dataset.stepKey;
    const model = event.target.value.trim();
    try {
      const data = await api('/api/queue/step-model', { method: 'POST',
        body: { filename, step_key: stepKey, model, engine: engineForModel(model) } });
      S.files = data.files || S.files;
      renderQueue();
    } catch (error) {
      toast(error.message, 'error');
      renderQueue();
    }
    return;
  }
  if (event.target.dataset.queueModel) {
    const filename = event.target.dataset.queueModel;
    const model = event.target.value.trim();
    try {
      const data = await api('/api/queue/model', { method: 'POST',
        body: { filename, model, engine: engineForModel(model) } });
      S.files = data.files || S.files;
      renderQueue();
    } catch (error) {
      toast(error.message, 'error');
      renderQueue();
    }
    return;
  }
  if (event.target.dataset.act !== 'toggle') return;
  const row = event.target.closest('.queue-item');
  if (!row) return;
  toggleFile(row.dataset.filename, event.target.checked);
}

function onQueueKeydown(event) {
  const row = event.target.closest('.queue-item');
  if (!row) return;
  const file = S.files.find((entry) => entry.filename === row.dataset.filename);
  if (!file) return;
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  const tag = event.target.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if (event.altKey && event.key === 'ArrowUp') {
    event.preventDefault();
    if (!running) moveBy(file.filename, -1);
  } else if (event.altKey && event.key === 'ArrowDown') {
    event.preventDefault();
    if (!running) moveBy(file.filename, 1);
  } else if (event.key === 'Enter' || event.key === ' ') {
    if (event.target === row) {
      event.preventDefault();
      openPreview(file.filename);
    }
  } else if (event.key.toLowerCase() === 'r' && !running) {
    event.preventDefault();
    startRun([file.filename]);
  } else if (event.key === 'Delete' && !running) {
    event.preventDefault();
    confirmDelete(file);
  }
}

function onHistoryClick(event) {
  const actionButton = event.target.closest('[data-history-action]');
  const row = event.target.closest('[data-run-id]');
  if (!row) return;
  const runId = Number(row.dataset.runId);
  if (actionButton) {
    event.stopPropagation();
    if (actionButton.dataset.historyAction === 'export') exportRunById(runId);
    else if (actionButton.dataset.historyAction === 'delete') {
      const run = S.history.find((entry) => entry.id === runId);
      if (run) confirmDeleteRun(run);
    }
    return;
  }
  openRunDetail(runId);
}

function onHistoryKeydown(event) {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  if (event.target.closest('[data-history-action]')) return;
  const row = event.target.closest('[data-run-id]');
  if (!row) return;
  event.preventDefault();
  openRunDetail(Number(row.dataset.runId));
}

function bindQueueDrag() {
  const list = $('#queueList');
  if (!list) return;

  list.addEventListener('dragstart', (event) => {
    const row = event.target.closest('.queue-item');
    if (!row) return;
    if (S.runner.state === 'running' || S.runner.state === 'stopping') {
      event.preventDefault();
      return;
    }
    S.dragFilename = row.dataset.filename;
    event.dataTransfer.effectAllowed = 'move';
    try { event.dataTransfer.setData('text/plain', S.dragFilename); } catch (error) { /* ignore */ }
    requestAnimationFrame(() => row.classList.add('is-dragging'));
  });

  list.addEventListener('dragend', () => {
    S.dragFilename = null;
    $$('.queue-item', list).forEach((row) => row.classList.remove('is-dragging', 'is-drop-target', 'drop-after'));
  });

  list.addEventListener('dragover', (event) => {
    if (!S.dragFilename) return;
    event.preventDefault();
    const row = event.target.closest('.queue-item');
    $$('.queue-item', list).forEach((item) => item.classList.remove('is-drop-target', 'drop-after'));
    if (!row || row.dataset.filename === S.dragFilename) return;
    row.classList.add('is-drop-target');
    const bounds = row.getBoundingClientRect();
    if (event.clientY > bounds.top + bounds.height / 2) row.classList.add('drop-after');
  });

  list.addEventListener('drop', (event) => {
    if (!S.dragFilename) return;
    event.preventDefault();
    const row = event.target.closest('.queue-item');
    if (!row || row.dataset.filename === S.dragFilename) return;
    const bounds = row.getBoundingClientRect();
    const after = event.clientY > bounds.top + bounds.height / 2;
    const filename = S.dragFilename;
    const target = row.dataset.filename;
    S.dragFilename = null;
    $$('.queue-item', list).forEach((item) => item.classList.remove('is-dragging', 'is-drop-target', 'drop-after'));
    moveOnto(filename, target, after);
  });
}

/* -- boot ---------------------------------------------------------------- */
function showAppError(message) {
  const banner = $('#appError');
  if (!banner) return;
  $('#appErrorText').textContent = message;
  banner.hidden = false;
}

function hideAppError() {
  const banner = $('#appError');
  if (banner) banner.hidden = true;
}

async function refreshState() {
  try {
    const data = await api('/api/state');
    S.files = data.files || [];
    const previousId = previousApprovalId();
    const runnerData = data.runner || { state: 'idle', run: null, current_item_id: null, pending_approval: null };
    S.runner = { ...runnerData, pending_approval: null };
    setPendingApproval(runnerData.pending_approval || null, previousId);
    S.settings = data.settings || {};
    S.detected = data.detected || [];
    S.llama = data.llama || {};
    S.sandbox = data.sandbox || { available: true };
    S.gpu = data.gpu || {};
    S.installer = data.installer || {};
    S.modelDownload = data.model_download || {};
    S.plugins = data.plugins || [];
    S.version = data.version || '';
    S.paths = data.paths || {};
    renderProviderCards();
    renderPlugins();
    populateSettings(true);
    renderQueue();
    renderRunner();
    renderHero();
    renderEngineCard();
    renderLlama();
    renderHistory();
    renderLlamaInstaller();
    renderModelDownload(S.modelDownload);
    renderApiMeta();
    if (data.runner && data.runner.logs) rebuildTerminal(data.runner.logs);
    else showTerminalEmpty();
    hideAppError();
  } catch (error) {
    showAppError(error.message || 'Could not load the app.');
    toast(error.message, 'error');
  }
}

// Load settings schema at startup
async function loadSettingsSchema() {
  try {
    const response = await api('/api/settings/schema');
    S.settingsSchema = response.schema;
    console.log('Settings schema loaded:', S.settingsSchema);
  } catch (error) {
    console.error('Failed to load settings schema:', error);
    // Fall back to a default empty schema if needed
    S.settingsSchema = [];
  }
}

async function init() {
  bindStaticEvents();
  applyEngineCollapsed(prefGet('hr-engine-open', '1') !== '1');
  applyBackupsCollapsed(prefGet('hr-backups-open', '0') !== '1');
  applyPluginsCollapsed(prefGet('hr-plugins-open', '1') !== '1');
  applyIcons();
  applyTheme(document.documentElement.dataset.themeMode || 'system', false);
  const autoScroll = prefGet('hr-auto-scroll', '1') === '1';
  $('#autoScroll').checked = autoScroll;
  const showTime = prefGet('hr-term-time', window.innerWidth < 600 ? '0' : '1') === '1';
  $('#terminal').classList.toggle('hide-time', !showTime);
  $('#termTimeBtn').setAttribute('aria-pressed', showTime ? 'true' : 'false');
  const wrap = prefGet('hr-term-wrap', '1') === '1';
  $('#terminal').classList.toggle('nowrap', !wrap);
  $('#termWrapBtn').setAttribute('aria-pressed', wrap ? 'true' : 'false');
  $('#retryWholeHandoff').checked = prefGet('hr-retry-whole', '0') === '1';

  showTerminalEmpty();
  const hash = location.hash.replace('#', '');
  const [requestedTab, requestedDetail] = hash.split('/');
  const initialTab = ['queue', 'runner', 'history', 'models', 'settings', 'performance'].includes(requestedTab) ? requestedTab : 'queue';
  if (initialTab === 'plugins') {
    applyTab('settings', false);
  }
  applyTab(initialTab, false);
  
  // Load settings schema first
  await loadSettingsSchema();
  await refreshState();
  checkPluginStatus(); // Initialize the command review panel visibility
  connectEvents();
  if (!S.historyLoaded) loadHistory();
  if (initialTab === 'history' && requestedDetail) {
    const runId = Number(requestedDetail);
    if (Number.isFinite(runId)) setTimeout(() => openRunDetail(runId), 350);
  }
  setInterval(updateElapsed, 1000);
  setInterval(() => {
    if (document.visibilityState === 'visible' && S.tab === 'queue' && S.runner.state === 'idle' &&
        !S.modal && !S.dragFilename) {
      refreshFilesQuiet();
    }
  }, 60000);
  setInterval(() => {
    if (document.visibilityState === 'visible' && S.tab === 'performance' && !S.modal) {
      loadPerformance();
    }
  }, 60000);
  
  // Periodically check plugin status to update panel visibility
  setInterval(checkPluginStatus, 5000);
}

function checkPluginStatus() {
  const panelSection = $('#command-review-panel-section');
  if (!panelSection) return;
  
  // Check if command review plugin is enabled and healthy
  const isPluginHealthy = (S.plugins || []).some(plugin => 
    plugin.id === 'command-review' && plugin.enabled === true && plugin.healthy === true
  );
  
  panelSection.style.display = isPluginHealthy ? 'block' : 'none';
}

document.addEventListener('DOMContentLoaded', init);
