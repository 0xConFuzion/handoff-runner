export function relativeTime(iso) {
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

export function formatBytes(bytes) {
  const number = Number(bytes) || 0;
  if (number < 1024) return number + ' B';
  if (number < 1048576) return (number / 1024).toFixed(1) + ' KB';
  if (number < 1073741824) return (number / 1048576).toFixed(1) + ' MB';
  if (number < 1099511627776) return (number / 1073741824).toFixed(1) + ' GB';
  return (number / 1099511627776).toFixed(1) + ' TB';
}

export function formatDuration(ms) {
  if (ms == null || Number.isNaN(ms)) return '—';
  const total = Math.max(0, Math.round(ms / 1000));
  if (total < 60) return total + 's';
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return minutes + 'm ' + (total % 60) + 's';
  return Math.floor(minutes / 60) + 'h ' + (minutes % 60) + 'm';
}

export function clock(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

export function runDate(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

export function durationOf(run) {
  if (!run || !run.started_at) return null;
  const start = new Date(run.started_at).getTime();
  const end = run.finished_at ? new Date(run.finished_at).getTime() : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, end - start);
}

export function basename(path) {
  if (!path) return '';
  return String(path).split('/').pop();
}

export function engineLabelFrom(value) {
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

export function runEngineLabel(run) {
  if (!run) return '—';
  if (run.engine) return engineLabelFrom(run.engine);
  const template = run.command_template || '';
  if (template.startsWith('OpenCode')) return 'OpenCode';
  if (template.startsWith('llama.cpp')) return 'llama.cpp';
  if (template.startsWith('Local API')) return 'Local API';
  return 'Custom CLI';
}

export function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : Math.round((sorted[middle - 1] + sorted[middle]) / 2);
}

export function statusLabel(status) {
  if (status === 'success') return 'Succeeded';
  if (status === 'failed') return 'Failed';
  if (status === 'cancelled') return 'Cancelled';
  if (status === 'skipped') return 'Skipped';
  return status;
}