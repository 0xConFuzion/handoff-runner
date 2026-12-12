/* Toast notifications */
export function toast(message, type = 'info', options = {}) {
  const root = $('#toastRoot');
  const element = document.createElement('div');
  element.className = 'toast toast-' + type;
  if (type === 'error') element.setAttribute('role', 'alert');
  element.innerHTML = icon(type === 'success' ? 'check' : type === 'error' ? 'alert' : 'info') +
    '<span class="toast-message"></span>' +
    (options.action ? '<button class="toast-action" type="button"></button>' : '');
  $('.toast-message', element).textContent = message;
  if (options.action) {
    const action = $('.toast-action', element);
    action.textContent = options.action.label;
    action.addEventListener('click', async () => {
      try { await options.action.onClick(); } catch (error) { toast(error.message, 'error'); }
      element.remove();
    });
  }
  root.append(element);
  while (root.children.length > 4) root.firstElementChild.remove();

  const duration = options.duration != null ? options.duration : (type === 'error' ? 8000 : 3800);
  let timer = null;
  const startTimer = () => {
    timer = setTimeout(() => {
      element.classList.add('is-leaving');
      setTimeout(() => element.remove(), 240);
    }, duration);
  };
  const stopTimer = () => { if (timer) clearTimeout(timer); timer = null; };
  element.addEventListener('mouseenter', stopTimer);
  element.addEventListener('mouseleave', startTimer);
  startTimer();
}