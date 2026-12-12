/* Field rendering helpers */
import { esc } from '../dom.js';

export function renderFields(fields, data = {}) {
  return fields.map((field) => {
    const key = field.key;
    const value = data[key] == null ? '' : data[key];
    const label = '<span>' + esc(field.label || key) + (field.optional ? ' <em>optional</em>' : '') + '</span>';
    
    if (field.type === 'switch') {
      const checked = ['1', 'true', 'on', 'yes'].includes(String(value).toLowerCase());
      return '<div class="switch-row compact"><div><strong>' + esc(field.label || key) + '</strong></div>' +
        '<label class="switch"><input type="checkbox" data-field="' + esc(key) + '"' + (checked ? ' checked' : '') + ' aria-label="' + esc(field.label || key) + '"><span></span></label></div>';
    }
    
    if (field.type === 'textarea') {
      return '<label class="field">' + label + '<textarea data-field="' + esc(key) + '" rows="3">' + esc(value) + '</textarea></label>';
    }
    
    if (field.type === 'select') {
      return '<label class="field">' + label + '<select data-field="' + esc(key) + '">' +
        (field.options || []).map((option) =>
          '<option value="' + esc(option.value) + '"' + (String(option.value) === String(value) ? ' selected' : '') + '>' + esc(option.label) + '</option>'
        ).join('') +
        '</select></label>';
    }
    
    const type = field.type === 'secret' ? 'password' : field.type === 'number' ? 'number' : 'text';
    const placeholder = field.type === 'secret'
      ? (data[key + '__set'] ? 'Saved secret — leave blank to keep' : 'Optional secret')
      : '';

    return '<label class="field">' + label + '<input type="' + type + '" data-field="' + esc(key) + '" value="' + (field.type === 'secret' ? '' : esc(value)) + '" placeholder="' + esc(placeholder) + '" spellcheck="false"></label>';
  }).join('');
}