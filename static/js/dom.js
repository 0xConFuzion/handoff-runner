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

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

export function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[character]));
}

export function icon(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || '') + '</svg>';
}

export function applyIcons(root = document) {
  $$('[data-icon]', root).forEach((element) => {
    if (element.querySelector('svg')) return;
    element.insertAdjacentHTML('afterbegin', icon(element.dataset.icon));
  });
}

/**
 * Focus management helper - ensures elements receive focus properly
 */
export function ensureFocus(element, options = {}) {
  const { preventScroll = true, focusVisible = false } = options;
  
  if (element) {
    if (focusVisible) {
      element.focus({ preventScroll, focusVisible: true });
    } else {
      element.focus({ preventScroll });
    }
  }
}

/**
 * Focus trap helper - manages focus within a container
 */
export function focusTrap(container, options = {}) {
  const { 
    initialFocus = null,
    escapeDeactivates = true,
    clickOutsideDeactivates = false 
  } = options;
  
  const focusableElements = $$('[tabindex]:not([tabindex="-1"]), button, input, select, textarea', container)
    .filter(el => !el.hasAttribute('disabled') && el.offsetParent !== null);
  
  if (focusableElements.length === 0) return;
  
  const firstFocusable = focusableElements[0];
  const lastFocusable = focusableElements[focusableElements.length - 1];
  
  // Set initial focus
  if (initialFocus) {
    initialFocus.focus();
  } else {
    firstFocusable.focus();
  }
  
  // Handle tab navigation
  function handleTab(event) {
    if (event.key !== 'Tab') return;
    
    if (event.shiftKey && document.activeElement === firstFocusable) {
      event.preventDefault();
      lastFocusable.focus();
    } else if (!event.shiftKey && document.activeElement === lastFocusable) {
      event.preventDefault();
      firstFocusable.focus();
    }
  }
  
  // Handle escape key
  function handleEscape(event) {
    if (event.key === 'Escape' && escapeDeactivates) {
      deactivate();
    }
  }
  
  // Handle click outside
  function handleClickOutside(event) {
    if (!container.contains(event.target) && clickOutsideDeactivates) {
      deactivate();
    }
  }
  
  // Deactivate focus trap
  function deactivate() {
    container.removeEventListener('keydown', handleTab);
    document.removeEventListener('keydown', handleEscape);
    if (clickOutsideDeactivates) {
      document.removeEventListener('mousedown', handleClickOutside);
    }
  }
  
  // Activate focus trap
  container.addEventListener('keydown', handleTab);
  document.addEventListener('keydown', handleEscape);
  if (clickOutsideDeactivates) {
    document.addEventListener('mousedown', handleClickOutside);
  }
  
  return deactivate;
}

/**
 * Get the previously focused element for modal return focus
 */
export function getPreviousFocus() {
  return document.activeElement;
}

/**
 * Focus management helper - ensures elements receive focus properly
 */
export function ensureFocus(element, options = {}) {
  const { preventScroll = true, focusVisible = false } = options;
  
  if (element) {
    if (focusVisible) {
      element.focus({ preventScroll, focusVisible: true });
    } else {
      element.focus({ preventScroll });
    }
  }
}

/**
 * Focus trap helper - manages focus within a container
 */
export function focusTrap(container, options = {}) {
  const { 
    initialFocus = null,
    escapeDeactivates = true,
    clickOutsideDeactivates = false 
  } = options;
  
  const focusableElements = $$('[tabindex]:not([tabindex="-1"]), button, input, select, textarea', container)
    .filter(el => !el.hasAttribute('disabled') && el.offsetParent !== null);
  
  if (focusableElements.length === 0) return;
  
  const firstFocusable = focusableElements[0];
  const lastFocusable = focusableElements[focusableElements.length - 1];
  
  // Set initial focus
  if (initialFocus) {
    initialFocus.focus();
  } else {
    firstFocusable.focus();
  }
  
  // Handle tab navigation
  function handleTab(event) {
    if (event.key !== 'Tab') return;
    
    if (event.shiftKey && document.activeElement === firstFocusable) {
      event.preventDefault();
      lastFocusable.focus();
    } else if (!event.shiftKey && document.activeElement === lastFocusable) {
      event.preventDefault();
      firstFocusable.focus();
    }
  }
  
  // Handle escape key
  function handleEscape(event) {
    if (event.key === 'Escape' && escapeDeactivates) {
      deactivate();
    }
  }
  
  // Handle click outside
  function handleClickOutside(event) {
    if (!container.contains(event.target) && clickOutsideDeactivates) {
      deactivate();
    }
  }
  
  // Deactivate focus trap
  function deactivate() {
    container.removeEventListener('keydown', handleTab);
    document.removeEventListener('keydown', handleEscape);
    if (clickOutsideDeactivates) {
      document.removeEventListener('mousedown', handleClickOutside);
    }
  }
  
  // Activate focus trap
  container.addEventListener('keydown', handleTab);
  document.addEventListener('keydown', handleEscape);
  if (clickOutsideDeactivates) {
    document.addEventListener('mousedown', handleClickOutside);
  }
  
  return deactivate;
}

/**
 * Focus trap helper - manages focus within a container
 */
export function focusTrap(container, options = {}) {
  const { 
    initialFocus = null,
    escapeDeactivates = true,
    clickOutsideDeactivates = false 
  } = options;
  
  const focusableElements = $$('[tabindex]:not([tabindex="-1"]), button, input, select, textarea', container)
    .filter(el => !el.hasAttribute('disabled') && el.offsetParent !== null);
  
  if (focusableElements.length === 0) return;
  
  const firstFocusable = focusableElements[0];
  const lastFocusable = focusableElements[focusableElements.length - 1];
  
  // Set initial focus
  if (initialFocus) {
    initialFocus.focus();
  } else {
    firstFocusable.focus();
  }
  
  // Handle tab navigation
  function handleTab(event) {
    if (event.key !== 'Tab') return;
    
    if (event.shiftKey && document.activeElement === firstFocusable) {
      event.preventDefault();
      lastFocusable.focus();
    } else if (!event.shiftKey && document.activeElement === lastFocusable) {
      event.preventDefault();
      firstFocusable.focus();
    }
  }
  
  // Handle escape key
  function handleEscape(event) {
    if (event.key === 'Escape' && escapeDeactivates) {
      deactivate();
    }
  }
  
  // Handle click outside
  function handleClickOutside(event) {
    if (!container.contains(event.target) && clickOutsideDeactivates) {
      deactivate();
    }
  }
  
  // Deactivate focus trap
  function deactivate() {
    container.removeEventListener('keydown', handleTab);
    document.removeEventListener('keydown', handleEscape);
    if (clickOutsideDeactivates) {
      document.removeEventListener('mousedown', handleClickOutside);
    }
  }
  
  // Activate focus trap
  container.addEventListener('keydown', handleTab);
  document.addEventListener('keydown', handleEscape);
  if (clickOutsideDeactivates) {
    document.addEventListener('mousedown', handleClickOutside);
  }
  
  return deactivate;
}