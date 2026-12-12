/* Modal dialogs with focus trap and inert background */
import { esc } from '../dom.js';
import { renderFields } from '../modules/fields.js';

export function openFormModal(options) {
  const modal = document.createElement('div');
  modal.id = 'form-modal-' + Date.now();
  modal.className = 'modal';
  
  // Create overlay if it doesn't exist
  let overlay = $('#modalOverlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'modalOverlay';
    document.body.appendChild(overlay);
  }
  
  // Set inert on background elements
  const backgroundElements = document.querySelectorAll('main, header, footer, .tab-panel, .segmented');
  backgroundElements.forEach(el => {
    if (el !== modal) {
      el.inert = true;
      el.setAttribute('aria-hidden', 'true');
    }
  });
  
  // Build modal content
  const title = options.title ? '<h3 class="modal-title">' + esc(options.title) + '</h3>' : '';
  const subtitle = options.subtitle ? '<p class="modal-subtitle">' + esc(options.subtitle) + '</p>' : '';
  const body = options.body ? '<div class="modal-body">' + options.body + '</div>' : '';
  const footer = options.footer ? '<div class="modal-footer">' + options.footer + '</div>' : '';
  
  modal.innerHTML = `
    <div class="modal-content">
      ${title}
      ${subtitle}
      ${body}
      ${footer}
    </div>
  `;
  
  document.body.appendChild(modal);
  
  // Focus the first focusable element in the modal
  const focusableElements = modal.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
  if (focusableElements.length > 0) {
    focusableElements[0].focus();
  }
  
  // Add focus trap
  const focusTrap = (event) => {
    if (event.key === 'Tab') {
      const firstElement = focusableElements[0];
      const lastElement = focusableElements[focusableElements.length - 1];
      
      if (event.shiftKey && document.activeElement === firstElement) {
        event.preventDefault();
        lastElement.focus();
      } else if (!event.shiftKey && document.activeElement === lastElement) {
        event.preventDefault();
        firstElement.focus();
      }
    }
  };
  
  modal.addEventListener('keydown', focusTrap);
  modal.dataset.focusTrap = 'active';
  
  // Show modal and overlay
  modal.classList.add('is-active');
  overlay.classList.add('is-active');
  
  // Add close handlers
  const closeModal = () => {
    modal.classList.remove('is-active');
    overlay.classList.remove('is-active');
    
    // Remove inert from background elements
    backgroundElements.forEach(el => {
      if (el !== modal) {
        el.inert = false;
        el.removeAttribute('aria-hidden');
      }
    });
    
    // Remove focus trap
    modal.removeEventListener('keydown', focusTrap);
    delete modal.dataset.focusTrap;
    
    // Remove modal from DOM
    modal.remove();
  };
  
  overlay.addEventListener('click', closeModal);
  const closeButtons = modal.querySelectorAll('[data-close]');
  closeButtons.forEach(button => {
    button.addEventListener('click', closeModal);
  });
  
  // Return cleanup function
  return closeModal;
}

export function openModal(modalId, options = {}) {
  const modal = $(`#${modalId}`);
  if (!modal) return;
  
  // Create overlay if it doesn't exist
  let overlay = $('#modalOverlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'modalOverlay';
    document.body.appendChild(overlay);
  }
  
  // Set inert on background elements
  const backgroundElements = document.querySelectorAll('main, header, footer, .tab-panel, .segmented');
  backgroundElements.forEach(el => {
    if (el !== modal) {
      el.inert = true;
      el.setAttribute('aria-hidden', 'true');
    }
  });
  
  // Focus the first focusable element in the modal
  const focusableElements = modal.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
  if (focusableElements.length > 0) {
    focusableElements[0].focus();
  }
  
  // Add focus trap
  const focusTrap = (event) => {
    if (event.key === 'Tab') {
      const firstElement = focusableElements[0];
      const lastElement = focusableElements[focusableElements.length - 1];
      
      if (event.shiftKey && document.activeElement === firstElement) {
        event.preventDefault();
        lastElement.focus();
      } else if (!event.shiftKey && document.activeElement === lastElement) {
        event.preventDefault();
        firstElement.focus();
      }
    }
  };
  
  modal.addEventListener('keydown', focusTrap);
  modal.dataset.focusTrap = 'active';
  
  // Show modal and overlay
  modal.classList.add('is-active');
  overlay.classList.add('is-active');
  
  // Add close handlers
  const closeModal = () => {
    modal.classList.remove('is-active');
    overlay.classList.remove('is-active');
    
    // Remove inert from background elements
    backgroundElements.forEach(el => {
      if (el !== modal) {
        el.inert = false;
        el.removeAttribute('aria-hidden');
      }
    });
    
    // Remove focus trap
    modal.removeEventListener('keydown', focusTrap);
    delete modal.dataset.focusTrap;
  };
  
  overlay.addEventListener('click', closeModal);
  const closeButtons = modal.querySelectorAll('[data-modal-close]');
  closeButtons.forEach(button => {
    button.addEventListener('click', closeModal);
  });
  
  // Return cleanup function
  return closeModal;
}