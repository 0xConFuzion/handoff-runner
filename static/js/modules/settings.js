import { S } from '../state.js';
import { $, $$, esc, icon } from '../dom.js';
import { api } from '../api.js';
import { toast } from '../ui/toast.js';

// Settings-related functions
export function renderEngineCard() {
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

// Profile management functions
export async function loadProfiles() {
  try {
    const response = await api.get('/api/model-profiles');
    const data = await response.json();
    
    const select = $('#modelProfileSelect');
    if (!select) return;
    
    // Clear existing options except the first one
    while (select.children.length > 1) {
      select.removeChild(select.lastChild);
    }
    
    // Add profile options
    for (const [name, profile] of Object.entries(data.profiles || {})) {
      const option = document.createElement('option');
      option.value = name;
      option.textContent = profile.label || name;
      select.appendChild(option);
    }
    
    // Set the active profile if it exists
    if (data.active && data.profiles[data.active]) {
      select.value = data.active;
    } else {
      select.value = '';
    }
    
    // Update hint with file location
    const hint = $('#modelProfileHint');
    if (hint) {
      hint.textContent = `Profiles fill the engine and model fields. They live in ${data.path}, which git ignores.`;
    }
  } catch (error) {
    console.error('Failed to load profiles:', error);
    toast('Failed to load profiles', 'error');
  }
}

export function setupProfileManagement() {
  const saveBtn = $('#modelProfileSave');
  const updateBtn = $('#modelProfileUpdate');
  const deleteBtn = $('#modelProfileDelete');
  const reloadBtn = $('#modelProfileReload');
  
  if (saveBtn) {
    saveBtn.addEventListener('click', async () => {
      await saveCurrentAsProfile();
    });
  }
  
  if (updateBtn) {
    updateBtn.addEventListener('click', async () => {
      await updateProfile();
    });
  }
  
  if (deleteBtn) {
    deleteBtn.addEventListener('click', async () => {
      await deleteProfile();
    });
  }
  
  if (reloadBtn) {
    reloadBtn.addEventListener('click', async () => {
      await loadProfiles();
    });
  }
}

async function saveCurrentAsProfile() {
  const select = $('#modelProfileSelect');
  if (!select) return;
  
  const profileName = prompt('Enter a name for this profile:');
  if (!profileName) return;
  
  try {
    // Get current settings
    const settings = S.settings;
    
    // Prepare profile data
    const profileData = {
      name: profileName,
      profile: {
        engine: settings.engine || '',
        settings: {}
      }
    };
    
    // Add only the relevant settings to the profile
    for (const [key, value] of Object.entries(settings)) {
      if (key.startsWith('opencode_') || 
          key.startsWith('llama_') || 
          key.startsWith('api_') || 
          key === 'engine' || 
          key === 'model_path' ||
          key === 'models_dir' ||
          key === 'local_plan_model' ||
          key === 'cli_model' ||
          key === 'cli_plan_model' ||
          key === 'command_template' ||
          key === 'api_base_url' ||
          key === 'api_model' ||
          key === 'api_plan_model' ||
          key === 'local_system_prompt' ||
          key === 'local_temperature' ||
          key === 'local_max_tokens' ||
          key === 'api_system_prompt' ||
          key === 'api_temperature' ||
          key === 'api_max_tokens') {
        profileData.profile.settings[key] = value;
      }
    }
    
    const response = await api.post('/api/model-profiles', {
      body: JSON.stringify(profileData)
    });
    
    if (response.ok) {
      toast('Profile saved successfully');
      await loadProfiles();
      // Select the new profile
      select.value = profileName;
    } else {
      const error = await response.json();
      toast(error.error || 'Failed to save profile', 'error');
    }
  } catch (error) {
    console.error('Failed to save profile:', error);
    toast('Failed to save profile', 'error');
  }
}

async function updateProfile() {
  const select = $('#modelProfileSelect');
  if (!select) return;
  
  const currentProfile = select.value;
  if (!currentProfile) {
    toast('No profile selected to update', 'warning');
    return;
  }
  
  try {
    // Get current settings
    const settings = S.settings;
    
    // Prepare profile data
    const profileData = {
      name: currentProfile,
      profile: {
        engine: settings.engine || '',
        settings: {}
      }
    };
    
    // Add only the relevant settings to the profile
    for (const [key, value] of Object.entries(settings)) {
      if (key.startsWith('opencode_') || 
          key.startsWith('llama_') || 
          key.startsWith('api_') || 
          key === 'engine' || 
          key === 'model_path' ||
          key === 'models_dir' ||
          key === 'local_plan_model' ||
          key === 'cli_model' ||
          key === 'cli_plan_model' ||
          key === 'command_template' ||
          key === 'api_base_url' ||
          key === 'api_model' ||
          key === 'api_plan_model' ||
          key === 'local_system_prompt' ||
          key === 'local_temperature' ||
          key === 'local_max_tokens' ||
          key === 'api_system_prompt' ||
          key === 'api_temperature' ||
          key === 'api_max_tokens') {
        profileData.profile.settings[key] = value;
      }
    }
    
    const response = await api.put('/api/model-profiles', {
      body: JSON.stringify(profileData)
    });
    
    if (response.ok) {
      toast('Profile updated successfully');
      await loadProfiles();
    } else {
      const error = await response.json();
      toast(error.error || 'Failed to update profile', 'error');
    }
  } catch (error) {
    console.error('Failed to update profile:', error);
    toast('Failed to update profile', 'error');
  }
}

async function deleteProfile() {
  const select = $('#modelProfileSelect');
  if (!select) return;
  
  const currentProfile = select.value;
  if (!currentProfile) {
    toast('No profile selected to delete', 'warning');
    return;
  }
  
  if (!confirm(`Are you sure you want to delete the profile "${currentProfile}"?`)) {
    return;
  }
  
  try {
    const response = await api.delete(`/api/model-profiles/${encodeURIComponent(currentProfile)}`);
    
    if (response.ok) {
      toast('Profile deleted successfully');
      await loadProfiles();
      select.value = '';
    } else {
      const error = await response.json();
      toast(error.error || 'Failed to delete profile', 'error');
    }
  } catch (error) {
    console.error('Failed to delete profile:', error);
    toast('Failed to delete profile', 'error');
  }
}