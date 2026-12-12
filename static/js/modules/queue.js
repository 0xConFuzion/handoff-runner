import { S } from '../state.js';
import { $, $$, esc, icon } from '../dom.js';
import { relativeTime, formatBytes, runDate, basename, engineLabelFrom, runEngineLabel, statusLabel } from '../format.js';

// Queue-related functions
export function lastRunBadge(file) {
  const last = file.last_run;
  if (!last) return '';
  const status = last.status || 'unknown';
  const label = status === 'success' ? 'Ran' : status === 'failed' ? 'Failed' : status === 'cancelled' ? 'Stopped' : status;
  const when = last.finished_at ? relativeTime(last.finished_at) : '';
  return '<span class="queue-run-badge is-' + esc(status) + '" title="' + esc(statusLabel(status) + (when ? ' · ' + when : '')) + '">' +
    '<span class="run-badge-dot"></span>' + esc(label) + (when ? ' ' + esc(when) : '') + '</span>';
}

export function queueMeta(file) {
  const bits = [
    file.title && file.title !== file.filename ? file.title : 'Markdown handoff',
    formatBytes(file.size),
    'edited ' + relativeTime(file.modified),
  ];
  return bits.join(' · ');
}

export function renderQueue(preserveFocus = true) {
  // Simplified queue rendering - actual implementation would be in the original app.js
  const list = $('#queueList');
  if (!list) return;
  
  // This is a simplified placeholder - real implementation would populate the queue list
  list.innerHTML = '<div class="empty">Queue loading...</div>';
}