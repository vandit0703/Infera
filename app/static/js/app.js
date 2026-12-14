(() => {
  const root = document.documentElement;
  const themeToggle = document.getElementById('themeToggle');
  const storedTheme = localStorage.getItem('infera-theme');
  if (storedTheme) root.dataset.theme = storedTheme;

  function syncThemeIcon() {
    const icon = themeToggle?.querySelector('i');
    if (icon) icon.className = root.dataset.theme === 'dark' ? 'bi bi-sun' : 'bi bi-moon-stars';
  }
  syncThemeIcon();
  themeToggle?.addEventListener('click', () => {
    root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    localStorage.setItem('infera-theme', root.dataset.theme);
    syncThemeIcon();
  });

  document.getElementById('mobileMenu')?.addEventListener('click', () => {
    document.getElementById('sidebar')?.classList.toggle('sidebar-open');
  });

  document.querySelectorAll('.toast-close').forEach((button) => {
    button.addEventListener('click', () => button.closest('.app-toast')?.remove());
  });
  document.querySelectorAll('.app-toast').forEach((toast) => {
    window.setTimeout(() => toast.classList.add('toast-leaving'), 5200);
    window.setTimeout(() => toast.remove(), 5600);
  });

  const backdrop = document.getElementById('confirmBackdrop');
  let pendingForm = null;
  document.querySelectorAll('form[data-confirm]').forEach((form) => {
    form.addEventListener('submit', (event) => {
      if (form.dataset.confirmed === 'true') return;
      event.preventDefault();
      pendingForm = form;
      document.getElementById('confirmMessage').textContent = form.dataset.confirm;
      backdrop.hidden = false;
      document.getElementById('confirmProceed').focus();
    });
  });
  document.getElementById('confirmCancel')?.addEventListener('click', () => {
    backdrop.hidden = true;
    pendingForm = null;
  });
  document.getElementById('confirmProceed')?.addEventListener('click', () => {
    if (!pendingForm) return;
    pendingForm.dataset.confirmed = 'true';
    pendingForm.requestSubmit();
  });
  backdrop?.addEventListener('click', (event) => {
    if (event.target === backdrop) document.getElementById('confirmCancel').click();
  });

  const filter = document.getElementById('documentFilter');
  filter?.addEventListener('input', () => {
    const value = filter.value.trim().toLowerCase();
    document.querySelectorAll('[data-document-row]').forEach((row) => {
      row.hidden = !row.dataset.name.includes(value);
    });
  });

  const uploadForm = document.querySelector('[data-upload-form]');
  const fileInput = document.getElementById('fileInput');
  const selectedFiles = document.getElementById('uploadSelected');
  const uploadStatus = document.getElementById('uploadStatus');
  const uploadProgress = document.getElementById('uploadProgress');
  const uploadProgressValue = document.getElementById('uploadProgressValue');
  const uploadSubmit = document.getElementById('uploadSubmit');
  const uploadSelect = uploadForm?.querySelector('.upload-select');
  const renderFiles = () => {
    if (!fileInput?.files.length || !selectedFiles) return;
    selectedFiles.textContent = `${fileInput.files.length} file${fileInput.files.length === 1 ? '' : 's'} selected`;
    uploadSelect.textContent = 'Choose different files';
  };
  fileInput?.addEventListener('change', renderFiles);
  uploadForm?.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!fileInput.files.length) {
      uploadStatus.textContent = 'Choose at least one file to upload.';
      fileInput.focus();
      return;
    }
    uploadSubmit.disabled = true;
    uploadSelect.setAttribute('aria-disabled', 'true');
    uploadSubmit.textContent = 'Uploading...';
    uploadProgress.hidden = false;
    uploadStatus.textContent = 'Starting upload...';

    const request = new XMLHttpRequest();
    request.open('POST', uploadForm.action);
    request.setRequestHeader('Accept', 'application/json');
    request.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
    request.upload.addEventListener('progress', (progressEvent) => {
      if (!progressEvent.lengthComputable) return;
      const percent = Math.round((progressEvent.loaded / progressEvent.total) * 100);
      uploadProgressValue.style.width = `${percent}%`;
      uploadProgress.setAttribute('aria-valuenow', String(percent));
      uploadStatus.textContent = percent === 100 ? 'Upload bytes sent. Saving files and queueing processing...' : `Uploading ${percent}%`;
    });
    request.addEventListener('load', () => {
      if (request.status >= 200 && request.status < 400) {
        let result = {};
        try { result = JSON.parse(request.responseText); } catch (_error) { /* keep a useful generic success message */ }
        uploadProgressValue.style.width = '100%';
        uploadProgress.setAttribute('aria-valuenow', '100');
        uploadStatus.textContent = [result.message || 'Upload complete — Processing queued.', ...(result.errors || [])].join(' ');
        window.setTimeout(() => window.location.assign(uploadForm.action), 450);
        return;
      }
      let failure = {};
      try { failure = JSON.parse(request.responseText); } catch (_error) { /* response may be HTML */ }
      uploadStatus.textContent = failure.errors?.join(' ') || failure.error || `Upload failed (HTTP ${request.status}). Check the file and try again.`;
      uploadSubmit.disabled = false;
      uploadSubmit.textContent = 'Upload documents';
      uploadSelect.removeAttribute('aria-disabled');
    });
    request.addEventListener('error', () => {
      uploadStatus.textContent = 'Upload failed. Check your connection and try again.';
      uploadSubmit.disabled = false;
      uploadSubmit.textContent = 'Upload documents';
      uploadSelect.removeAttribute('aria-disabled');
    });
    request.send(new FormData(uploadForm));
  });
  uploadForm?.addEventListener('dragover', (event) => {
    event.preventDefault();
    uploadForm.classList.add('drag-active');
  });
  uploadForm?.addEventListener('dragleave', () => uploadForm.classList.remove('drag-active'));
  uploadForm?.addEventListener('drop', (event) => {
    event.preventDefault();
    uploadForm.classList.remove('drag-active');
    if (event.dataTransfer.files.length && fileInput) {
      fileInput.files = event.dataTransfer.files;
      renderFiles();
    }
  });

  const transcript = document.getElementById('chatTranscript');
  if (location.hash === '#latest') transcript?.lastElementChild?.scrollIntoView({ block: 'nearest' });
  const question = document.getElementById('questionInput');
  question?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      question.form.requestSubmit();
    }
  });
})();
