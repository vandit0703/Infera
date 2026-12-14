(() => {
  const panel = document.querySelector('[data-dashboard-status-url]');
  const processing = new Set(['queued', 'processing', 'extracting', 'ocr_processing', 'chunking', 'generating_embeddings', 'indexing']);
  const terminal = new Set(['completed', 'failed']);
  const stageNames = { queued: 'Queued', extracting: 'Extracting text', ocr_processing: 'OCR processing', chunking: 'Creating chunks', generating_embeddings: 'Generating embeddings', indexing: 'Building search index', completed: 'Completed', failed: 'Failed' };
  let statusTimer;
  async function refreshProcessing() {
    if (!panel) return;
    try {
      const response = await fetch(panel.dataset.dashboardStatusUrl, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (!response.ok) return;
      const documents = await response.json();
      const counts = { completed: 0, uploaded: 0, processing: 0, failed: 0 };
      for (const item of documents) {
        if (item.status === 'completed') counts.completed += 1;
        else if (item.status === 'failed') counts.failed += 1;
        else if (processing.has(item.status)) counts.processing += 1;
        else counts.uploaded += 1;
        const row = document.querySelector(`[data-dashboard-document][data-document-id="${item.id}"]`);
        if (!row) continue;
        row.dataset.status = item.status;
        const pill = row.querySelector('[data-dashboard-status]');
        pill.className = `status-pill status-${item.status}`;
        pill.textContent = (stageNames[item.stage] || item.stage || item.status).replaceAll('_', ' ');
        row.querySelector('[data-dashboard-stage]').textContent = stageNames[item.stage] || item.stage;
        row.querySelector('[data-dashboard-progress] > span').style.width = `${item.progress}%`;
      }
      Object.entries(counts).forEach(([key, value]) => {
        const target = panel.querySelector(`[data-count="${key}"]`);
        if (target) target.textContent = String(value);
      });
      if (!documents.some((item) => processing.has(item.status)) && statusTimer) {
        window.clearInterval(statusTimer);
        statusTimer = null;
      }
    } catch (_error) { /* next poll retries transient failures */ }
  }
  if (panel) {
    refreshProcessing();
    statusTimer = window.setInterval(refreshProcessing, 3000);
  }

  const canvas = document.getElementById('activityChart');
  if (!canvas || !window.inferaActivity || !window.Chart) return;
  const styles = getComputedStyle(document.documentElement);
  const muted = styles.getPropertyValue('--text-muted').trim();
  const grid = styles.getPropertyValue('--chart-grid').trim();
  const accent = styles.getPropertyValue('--accent').trim();
  new Chart(canvas, {
    type: 'bar',
    data: {
      labels: window.inferaActivity.labels,
      datasets: [{
        data: window.inferaActivity.values,
        backgroundColor: accent,
        hoverBackgroundColor: styles.getPropertyValue('--accent-hover').trim(),
        borderRadius: 3,
        maxBarThickness: 26,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false }, tooltip: { displayColors: false, backgroundColor: '#14231f', padding: 10, titleFont: { family: 'DM Sans' }, bodyFont: { family: 'DM Sans' } } },
      scales: {
        x: { grid: { display: false }, border: { display: false }, ticks: { color: muted, font: { family: 'DM Sans', size: 11 } } },
        y: { beginAtZero: true, precision: 0, border: { display: false, dash: [3, 4] }, grid: { color: grid }, ticks: { color: muted, stepSize: 1, precision: 0, font: { family: 'DM Sans', size: 11 }, padding: 10 } },
      },
    },
  });
})();
