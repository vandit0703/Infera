(() => {
  const library = document.getElementById('documentLibrary');
  const rows = document.getElementById('documentRows');
  if (!library || !rows) return;

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const terminal = new Set(['completed', 'failed']);
  const labels = {
    pending: 'Uploaded', uploaded: 'Uploaded', queued: 'Queued', processing: 'Starting',
    extracting: 'Extracting text', ocr_processing: 'OCR processing', chunking: 'Creating chunks',
    generating_embeddings: 'Generating embeddings', indexing: 'Building search index',
    completed: 'Completed', failed: 'Failed',
  };
  let timer;

  function render(item) {
    const row = rows.querySelector(`[data-document-id="${item.id}"]`);
    if (!row) return;
    row.dataset.status = item.status;
    const label = row.querySelector('[data-status-label]');
    const bar = row.querySelector('[data-processing-progress]');
    const error = row.querySelector('[data-processing-error]');
    const retry = row.querySelector('[data-retry-form]');
    label.className = `status-pill status-${item.status}`;
    label.querySelector('i').className = `status-dot status-${item.status}`;
    label.lastChild.textContent = labels[item.stage] || labels[item.status] || item.stage;
    bar.setAttribute('aria-valuenow', String(item.progress));
    bar.querySelector('span').style.width = `${item.progress}%`;
    error.textContent = item.error || '';
    retry.hidden = item.status !== 'failed';
  }

  async function refresh() {
    try {
      const response = await fetch(library.dataset.statusUrl, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (!response.ok) throw new Error(`Status check failed (${response.status}).`);
      const statuses = await response.json();
      statuses.forEach(render);
      const hasWork = statuses.some((item) => !terminal.has(item.status));
      if (!hasWork && timer) {
        window.clearInterval(timer);
        timer = null;
      }
    } catch (_error) {
      // A later poll retries transient status endpoint failures without interrupting the upload UI.
    }
  }

  rows.addEventListener('submit', async (event) => {
    const form = event.target.closest('[data-retry-form]');
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { Accept: 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'same-origin',
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || 'Could not queue a retry.');
      render(payload);
      if (!timer) timer = window.setInterval(refresh, 2500);
      refresh();
    } catch (error) {
      rowError(form, error.message);
    } finally {
      button.disabled = false;
    }
  });

  function rowError(form, message) {
    const error = form.closest('td').querySelector('[data-processing-error]');
    error.textContent = message;
  }

  refresh();
  if ([...rows.querySelectorAll('[data-document-row]')].some((row) => !terminal.has(row.dataset.status))) {
    timer = window.setInterval(refresh, 2500);
  }
})();
