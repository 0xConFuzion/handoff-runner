/* Handoff Runner — client */
'use strict';

// Import all modules and initialize the app
import { S } from './state.js';
import { $, $$, esc, icon, applyIcons } from './dom.js';
import { relativeTime, formatBytes, formatDuration, clock, runDate, durationOf, basename, engineLabelFrom, runEngineLabel, median, statusLabel } from './format.js';
import { api } from './api.js';
import { toast } from './ui/toast.js';
import { applyTheme, cycleTheme, renderThemeButton } from './ui/theme.js';
import { TABS, setTab, applyTab } from './tabs.js';

// Import feature modules
import { renderQueue } from './modules/queue.js';
import { renderHero, currentItem } from './modules/runner.js';
import { renderEngineCard, loadProfiles, setupProfileManagement } from './modules/settings.js';

// Initialize the application
function initApp() {
  // Set up theme
  applyTheme();
  
  // Apply icons to the DOM
  applyIcons();
  
  // Set up tab navigation
  bindTabKeyboard();
  
  // Set up event listeners
  setupEventListeners();
  
  // Render initial state
  renderHero();
  renderEngineCard();
  renderQueue();
  
  // Start polling for updates
  startPolling();
}

// Set up tab navigation keyboard events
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

// Set up event listeners
function setupEventListeners() {
  // Tab switching
  document.addEventListener('click', (event) => {
    const tabButton = event.target.closest('[data-tab]');
    if (tabButton) {
      setTab(tabButton.dataset.tab);
      
      // Initialize profile management when settings tab is loaded
      if (tabButton.dataset.tab === 'settings') {
        setTimeout(() => {
          loadProfiles();
          setupProfileManagement();
        }, 100);
      }
    }
  });
  
  // Global run button
  const runBtn = $('#globalRunBtn');
  if (runBtn) {
    runBtn.addEventListener('click', () => {
      // Handle global run
    });
  }
  
  // Global stop button
  const stopBtn = $('#globalStopBtn');
  if (stopBtn) {
    stopBtn.addEventListener('click', () => {
      // Handle global stop
    });
  }
}

// Start polling for updates
function startPolling() {
  // Poll for updates every second
  setInterval(() => {
    // Update logic here
  }, 1000);
}

// Initialize the app when DOM is loaded
document.addEventListener('DOMContentLoaded', initApp);

// Expose minimal HR object for globals used by page.evaluate
window.HR = {
  S,
  api,
  toast,
  applyIcons,
  $,
  $$,
  esc,
  icon,
  relativeTime,
  formatBytes,
  formatDuration,
  clock,
  runDate,
  durationOf,
  basename,
  engineLabelFrom,
  runEngineLabel,
  median,
  statusLabel,
  TABS,
  setTab,
  applyTab
};