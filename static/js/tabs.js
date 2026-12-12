/* Tab registry and management */
export const TABS = [
  {
    id: 'queue',
    label: 'Queue',
    icon: 'file',
    panelId: 'queuePanel',
    hidden: () => false,
    onEnter: () => {
      refreshFilesQuiet();
    }
  },
  {
    id: 'runner',
    label: 'Runner',
    icon: 'terminal',
    panelId: 'runnerPanel',
    hidden: () => false,
    onEnter: () => {
      // Handle runner tab specific logic
      requestAnimationFrame(() => {
        const terminal = $('#terminal');
        if (terminal && $('#autoScroll').checked && S.autoScrollPinned) {
          terminal.scrollTop = terminal.scrollHeight;
        }
      });
    }
  },
  {
    id: 'history',
    label: 'History',
    icon: 'history',
    panelId: 'historyPanel',
    hidden: () => false,
    onEnter: () => {
      if (!S.historyLoaded) loadHistory();
      else renderHistory();
    }
  },
  {
    id: 'models',
    label: 'Models',
    icon: 'chip',
    panelId: 'modelsPanel',
    hidden: () => false,
    onEnter: () => {
      loadModelsTab();
    }
  },
  {
    id: 'settings',
    label: 'Settings',
    icon: 'server',
    panelId: 'settingsPanel',
    hidden: () => false,
    onEnter: () => {
      populateSettings();
      loadOpenCodeModels(false);
      loadGgufModels(false);
      loadSystem();
      loadLlamaInstallOptions(false);
      renderApiMeta();
      renderLlamaInstaller();
      renderModelDownload(S.modelDownload);
      loadPlugins();
    }
  },

  {
    id: 'performance',
    label: 'Performance',
    icon: 'spark',
    panelId: 'performancePanel',
    hidden: () => !(S.settings && S.settings.perf_enabled),
    onEnter: () => {
      loadPerformance();
    }
  }
];

export function setTab(tab, push = true) {
  const allowed = TABS.map(t => t.id);
  if (!allowed.includes(tab)) tab = 'queue';
  if (tab === 'performance' && !(S.settings && S.settings.perf_enabled)) tab = 'queue';
  if (S.settingsDirty && S.tab === 'settings' && tab !== 'settings') {
    openDirtySettingsDialog(tab);
    return;
  }
  applyTab(tab, push);
}

export function applyTab(tab, push = true) {
  const previousTab = S.tab;
  S.tab = tab;
  document.body.dataset.tab = tab;
  if (previousTab !== tab) {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }
  
  // Update segmented buttons
  $$('.segmented-item').forEach((button) => {
    const active = button.dataset.tab === tab;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
    button.tabIndex = active ? 0 : -1;
  });
  
  // Update tab panels
  $$('.tab-panel').forEach((panel) => {
    const active = panel.dataset.panel === tab;
    panel.classList.toggle('is-active', active);
    panel.setAttribute('aria-hidden', active ? 'false' : 'true');
  });
  
  // Update URL hash
  if (push && location.hash !== '#' + tab) {
    window.history.pushState({ tab }, '', '#' + tab);
  } else if (!push && location.hash !== '#' + tab) {
    window.history.replaceState({ tab }, '', '#' + tab);
  }
  
  // Execute tab-specific logic
  const tabConfig = TABS.find(t => t.id === tab);
  if (tabConfig && typeof tabConfig.onEnter === 'function') {
    tabConfig.onEnter();
  }
  
  updateDocumentTitle();
}