import { S } from '../state.js';
import { $, $$, esc, icon } from '../dom.js';

// Runner-related functions
export function renderHero() {
  const running = S.runner.state === 'running' || S.runner.state === 'stopping';
  const enabled = S.files.filter((file) => file.enabled).length;
  const count = S.files.length;
  const run = S.runner.run;

  if (running && run) {
    const item = currentItem(run);
    $('#heroEyebrow').textContent = 'Running · ' + (run.completed_items || 0) + ' of ' + run.total_items;
    $('#heroSub').textContent = item
      ? 'Streaming ' + item.filename + ' — every step is recorded in history.'
      : 'Preparing the queue. Live output appears under Runner.';
  } else if (run && S.runner.state === 'idle') {
    $('#heroEyebrow').textContent = run.status === 'success' ? 'Last run finished cleanly' : 'Last run ' + run.status;
    $('#heroSub').textContent = count
      ? enabled + ' of ' + count + ' handoff' + (count === 1 ? '' : 's') + ' enabled. Ready when you are.'
      : 'Add markdown handoffs to begin.';
  } else {
    $('#heroEyebrow').textContent = count
      ? count + ' handoff' + (count === 1 ? '' : 's') + ' in the queue'
      : 'Handoff Runner';
    $('#heroSub').textContent = count
      ? enabled + ' enabled · arrange the order, then hand them to your model.'
      : 'Add markdown handoffs, arrange the queue, and watch every run stream live.';
  }

  const runBtn = $('#globalRunBtn');
  const stopBtn = $('#globalStopBtn');
  const queueHero = $('#queueHero');
  if (queueHero) queueHero.classList.toggle('is-compact', Boolean(run));
  if (runBtn) {
    runBtn.hidden = running;
    runBtn.innerHTML = icon('play') + '<span>' + (enabled ? 'Run ' + enabled : 'Run') + '</span>';
    runBtn.disabled = running || enabled === 0;
    runBtn.title = enabled === 0 ? 'Enable at least one handoff first' : 'Run the enabled handoffs';
  }
  if (stopBtn) {
    stopBtn.hidden = !running;
    stopBtn.disabled = S.runner.state === 'stopping';
    stopBtn.innerHTML = icon('stop') + '<span>' + (S.runner.state === 'stopping' ? 'Stopping…' : 'Stop') + '</span>';
  }
  const dot = $('#navLiveDot');
  if (dot) dot.classList.toggle('is-live', running);
  updateDocumentTitle();
}

export function currentItem(run) {
  if (!run || !run.items) return null;
  const running = run.items.filter((item) => item.status === 'running');
  return running.find((item) => item.parent_id) || running[0] || null;
}

function updateDocumentTitle() {
  // Implementation would go here
}