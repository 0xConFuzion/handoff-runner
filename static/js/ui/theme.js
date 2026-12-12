/* Theme management */
export function systemPrefersDark() {
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

export function applyTheme(mode, persist = true) {
  const themeMode = ['system', 'light', 'dark'].includes(mode) ? mode : 'system';
  const dark = themeMode === 'dark' || (themeMode === 'system' && systemPrefersDark());
  document.documentElement.dataset.themeMode = themeMode;
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  const meta = $('#themeColorMeta');
  if (meta) meta.setAttribute('content', dark ? '#000000' : '#f5f5f7');
  if (persist) localStorage.setItem('hr-theme', themeMode);
  renderThemeButton();
}

export function renderThemeButton() {
  const mode = document.documentElement.dataset.themeMode || 'system';
  const dark = document.documentElement.dataset.theme === 'dark';
  const button = $('#themeBtn');
  if (!button) return;
  button.innerHTML = icon(mode === 'system' ? 'monitor' : dark ? 'sun' : 'moon');
  const label = 'Appearance: ' + (mode === 'system' ? 'System' : dark ? 'Dark' : 'Light') + '. Click to switch.';
  button.setAttribute('aria-label', label);
  button.title = label;
}

export function cycleTheme() {
  const current = document.documentElement.dataset.themeMode || 'system';
  const next = current === 'system' ? 'light' : current === 'light' ? 'dark' : 'system';
  applyTheme(next);
  toast('Appearance: ' + (next === 'system' ? 'System' : next === 'light' ? 'Light' : 'Dark') + '.', 'info', { duration: 1800 });
}