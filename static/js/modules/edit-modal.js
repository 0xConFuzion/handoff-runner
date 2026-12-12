/* Edit modal for handoffs */
'use strict';

import { S } from '../state.js';
import { $, $$, esc, icon, applyIcons } from '../dom.js';
import { api } from '../api.js';
import { toast } from '../ui/toast.js';
import { setPending } from '../app.js';
import { renderQueue } from '../app.js';

// Define HANDOFF_OVERRIDES for model, mode, enabled, and step models
const HANDOFF_OVERRIDES = [
  {
    key: 'model',
    label: 'Model',
    type: 'string',
    fallback: () => S.settings.engine ? S.settings.engine : 'opencode',
    options: () => [],
    section: 'run'
  },
  {
    key: 'mode', 
    label: 'Mode',
    type: 'string',
    fallback: () => 'steps',
    options: () => ['steps', 'single'],
    section: 'run'
  },
  {
    key: 'enabled',
    label: 'Enabled',
    type: 'boolean',
    fallback: () => true,
    options: () => [],
    section: 'run'
  },
  {
    key: 'step_models',
    label: 'Step Models',
    type: 'object',
    fallback: () => ({}),
    options: () => [],
    section: 'run'
  }
];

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

// Render fields for settings
function renderFields(settings) {
  // This is a placeholder - actual implementation would depend on the settings schema
  return '';
}

function openEditHandoff(filename, content) {
  let dirty = false;
  let stepsData = null;
  
  // Load step data
  const loadSteps = async () => {
    try {
      const data = await api('/api/files/' + encodeURIComponent(filename) + '/steps');
      stepsData = data;
      return data;
    } catch (error) {
      console.error('Failed to load steps:', error);
      return null;
    }
  };
  
  // Render the modal content
  const renderModalContent = async () => {
    const steps = await loadSteps();
    
    let stepsHtml = '';
    if (steps && steps.tasks && steps.tasks.length > 0) {
      stepsHtml = `
        <div class="queue-steps" data-filename="${esc(filename)}">
          <div class="queue-steps-header">
            <h3>Sub-steps</h3>
          </div>
          <div class="queue-steps-body">
            ${steps.tasks.map((task, index) => `
              <div class="queue-step-item">
                <span class="queue-step-index">${index + 1}</span>
                <span class="queue-step-title">${esc(task.title)}</span>
                ${task.model ? `<span class="badge">${esc(shortModel(task.model))}</span>` : ''}
              </div>
            `).join('')}
          </div>
        </div>
      `;
    } else {
      stepsHtml = '<p class="muted">No sub-steps detected in this handoff.</p>';
    }
    
    const content = `
      <div class="edit-modal-content">
        <div class="edit-modal-header">
          <h2>Edit ${esc(filename)}</h2>
          <p class="edit-modal-subtitle">Saving overwrites the markdown file in your handoff folder.</p>
        </div>
        
        <div class="edit-modal-section">
          <h3>Markdown Content</h3>
          <label class="field">
            <span>Content</span>
            <textarea id="editContent" rows="18" spellcheck="false"></textarea>
          </label>
        </div>
        
        <div class="edit-modal-section">
          <h3>Run Settings</h3>
          <div class="edit-modal-settings">
            <div class="field">
              <label>
                <span>Enabled</span>
                <input type="checkbox" id="editEnabled" ${S.files.find(f => f.filename === filename)?.enabled ? 'checked' : ''}>
              </label>
            </div>
            
            <div class="field">
              <label>
                <span>Mode</span>
                <select id="editMode">
                  <option value="steps" ${S.files.find(f => f.filename === filename)?.mode === 'steps' ? 'selected' : ''}>Steps</option>
                  <option value="single" ${S.files.find(f => f.filename === filename)?.mode === 'single' ? 'selected' : ''}>Single</option>
                </select>
              </label>
            </div>
            
            <div class="field">
              <label>
                <span>Model</span>
                <input type="text" id="editModel" 
                  value="${S.files.find(f => f.filename === filename)?.model || ''}"
                  placeholder="Default · ${esc(defaultModelForEngine())}">
                ${S.files.find(f => f.filename === filename)?.model_engine ? modelIgnoredBadge(S.files.find(f => f.filename === filename)?.model_engine) : ''}
              </label>
            </div>
          </div>
        </div>
        
        <div class="edit-modal-section">
          <h3>Sub-steps</h3>
          ${stepsHtml}
        </div>
      </div>
    `;
    
    return content;
  };
  
  const saveChanges = async (modalRoot) => {
    const button = $('#saveHandoffBtn', modalRoot);
    setPending(button, true, 'Saving…');
    
    try {
      // Get the updated content
      const textarea = $('#editContent', modalRoot);
      const newContent = textarea.value;
      
      // Save markdown via PUT
      await api('/api/files/' + encodeURIComponent(filename), { 
        method: 'PUT', 
        body: { content: newContent } 
      });
      
      // Get the updated settings
      const enabled = $('#editEnabled', modalRoot).checked;
      const mode = $('#editMode', modalRoot).value;
      const model = $('#editModel', modalRoot).value;
      
      // Save settings via PATCH if they changed
      const patchData = {};
      const file = S.files.find(f => f.filename === filename);
      
      if (file.enabled !== enabled) {
        patchData.enabled = enabled;
      }
      if (file.mode !== mode) {
        patchData.mode = mode;
      }
      if (file.model !== model) {
        patchData.model = model;
      }
      
      if (Object.keys(patchData).length > 0) {
        await api('/api/files/' + encodeURIComponent(filename), { 
          method: 'PATCH', 
          body: patchData 
        });
      }
      
      // Refresh the files list and render queue
      const data = await api('/api/queue/rescan', { method: 'POST' });
      S.files = data.files;
      renderQueue();
      
      toast('Handoff saved.', 'success');
      return true;
    } catch (error) {
      setPending(button, false);
      toast(error.message, 'error');
      return false;
    }
  };
  
  // Open the form modal
  openFormModal({
    title: 'Edit ' + filename,
    subtitle: 'Saving overwrites the markdown file in your handoff folder.',
    wide: true,
    body: '<div id="editModalContent"></div>',
    focus: 'first',
    footer:
      '<button class="btn btn-secondary" type="button" data-close>Cancel</button>' +
      '<button class="btn btn-primary" id="saveHandoffBtn" type="button">Save changes</button>',
    beforeClose() {
      return !dirty || window.confirm('Discard unsaved edits?');
    },
    onMount(root) {
      // Render the modal content
      renderModalContent().then(content => {
        $('#editModalContent', root).innerHTML = content;
        
        const textarea = $('#editContent', root);
        textarea.value = content;
        textarea.addEventListener('input', () => { dirty = true; });
        
        const save = async () => {
          const success = await saveChanges(root);
          if (success) {
            closeModal(true);
          }
        };
        
        $('#saveHandoffBtn', root).addEventListener('click', save);
        textarea.addEventListener('keydown', (event) => {
          if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') save();
        });
      });
    },
  });
}

export { openEditHandoff, HANDOFF_OVERRIDES };