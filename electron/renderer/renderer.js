'use strict';

const elements = {
  status: document.getElementById('engine-status'),
  statusDot: document.getElementById('status-dot'),
  connection: document.getElementById('connection-label'),
  backendHeading: document.getElementById('backend-heading'),
  backendMessage: document.getElementById('backend-message'),
  version: document.getElementById('app-version'),
  librarySelect: document.getElementById('library-select'),
  libraryCount: document.getElementById('library-count'),
  selectedLibrary: document.getElementById('selected-library-name'),
  libraryNote: document.getElementById('library-note'),
  engineState: document.getElementById('engine-state'),
  engineStateDot: document.getElementById('engine-state-dot'),
  engineDetail: document.getElementById('engine-detail'),
  engineStart: document.getElementById('engine-start-button'),
  refresh: document.getElementById('refresh-button'),
  newLibrary: document.getElementById('new-library-button'),
  toast: document.getElementById('toast')
};

const pendingRequests = new Map();
let libraries = [];
let selectedLibraryId = null;
let backendReady = false;
let toastTimer;

function showToast(message, isError = false) {
  elements.toast.textContent = message;
  elements.toast.classList.toggle('toast-error', isError);
  elements.toast.classList.add('visible');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => elements.toast.classList.remove('visible'), 3500);
}

function setBackendState(state, detail) {
  const ready = state === 'ready';
  elements.status.textContent = ready ? 'LOCAL BACKEND READY' : state.toUpperCase();
  elements.statusDot.classList.toggle('online', ready);
  elements.statusDot.classList.toggle('offline', state === 'error');
  elements.connection.textContent = ready ? 'CONNECTED TO LOCAL BACKEND' : 'LOCAL BACKEND ' + state.toUpperCase();
  elements.backendHeading.textContent = ready ? 'Your local workspace is ready' : 'Connecting to your local workspace';
  elements.backendMessage.textContent = ready
    ? 'Private local backend connected. Inference engine status is shown below.'
    : (detail || 'Waiting for the local backend…');
}

function handleBackendEvent(event) {
  if (!event || typeof event.type !== 'string') return;

  if (event.type === 'ready') {
    backendReady = true;
    setBackendState('ready', event.message);
    elements.engineStart.disabled = false;
    refreshWorkspace();
  } else if (event.type === 'error') {
    const pending = event.request_id ? pendingRequests.get(event.request_id) : null;
    if (pending) {
      pendingRequests.delete(event.request_id);
      clearTimeout(pending.timer);
      pending.reject(new Error(event.message || 'The backend reported an error.'));
    } else {
      showToast(event.message || 'The backend reported an error.', true);
    }
  }

  for (const [requestId, pending] of pendingRequests) {
    if (event.type === pending.expectedType) {
      pendingRequests.delete(requestId);
      clearTimeout(pending.timer);
      pending.resolve(event);
      break;
    }
  }

  if (event.type === 'engine_status' || event.type === 'engine_started' || event.type === 'engine_stopped') {
    updateEngine(event);
  }
  if (event.type === 'library_created') {
    showToast('Library created.');
    loadLibraries();
  }
  if (event.type === 'library_renamed' && event.renamed) {
    loadLibraries();
  }
  if (event.type === 'library_deleted' && event.deleted) {
    loadLibraries();
  }
}

function sendRequest(type, payload = {}, expectedType = type, timeoutMs = 30000) {
  if (!backendReady) return Promise.reject(new Error('The local backend is not ready yet.'));
  const requestId = crypto.randomUUID();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pendingRequests.delete(requestId);
      reject(new Error('The local backend did not respond in time.'));
    }, timeoutMs);
    pendingRequests.set(requestId, { expectedType, resolve, reject, timer });
    window.vault.sendBackendMessage({ ...payload, type, request_id: requestId })
      .catch(error => {
        const pending = pendingRequests.get(requestId);
        if (!pending) return;
        pendingRequests.delete(requestId);
        clearTimeout(timer);
        reject(error);
      });
  });
}

function updateEngine(event) {
  const state = event.state || (event.type === 'engine_stopped' ? 'stopped' : 'unknown');
  const ready = state === 'ready';
  elements.engineState.textContent = ready ? 'Ready' : state.replaceAll('_', ' ');
  elements.engineStateDot.classList.toggle('ready', ready);
  elements.engineStateDot.classList.toggle('busy', state === 'starting');
  elements.engineDetail.textContent = event.detail || (ready
    ? 'Generation and embedding services are responding locally.'
    : 'Start the engine when you are ready to ask questions.');
  elements.engineStart.textContent = ready ? 'Engine is running' : 'Start local engine';
  elements.engineStart.disabled = ready || !backendReady;
  if (ready) {
    elements.status.textContent = 'LOCAL ENGINE READY';
    elements.statusDot.classList.add('online');
    elements.backendMessage.textContent = 'Private local backend connected. Generation and embedding endpoints are responding.';
  } else if (backendReady) {
    elements.backendMessage.textContent = state === 'starting'
      ? 'Private local backend connected. The inference engine is starting.'
      : 'Private local backend connected. The inference engine is stopped; start it when you are ready to ask questions.';
  }
}

function renderLibraries() {
  const previous = selectedLibraryId;
  elements.librarySelect.replaceChildren();
  if (!libraries.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = 'No libraries yet';
    elements.librarySelect.append(option);
    selectedLibraryId = null;
  } else {
    for (const library of libraries) {
      const option = document.createElement('option');
      option.value = String(library.id);
      option.textContent = library.name;
      elements.librarySelect.append(option);
    }
    selectedLibraryId = libraries.some(item => item.id === previous) ? previous : libraries[0].id;
    elements.librarySelect.value = String(selectedLibraryId);
  }
  elements.librarySelect.disabled = !backendReady || libraries.length === 0;
  elements.libraryCount.textContent = String(libraries.length);
  const selected = libraries.find(item => item.id === selectedLibraryId);
  elements.selectedLibrary.textContent = selected ? selected.name : 'None';
  elements.libraryNote.textContent = selected
    ? 'This is the active workspace. Your documents and conversations will be organized inside it.'
    : 'Create a library to begin organizing your documents.';
}

async function loadLibraries() {
  try {
    const response = await sendRequest('library_list', {}, 'library_list');
    libraries = Array.isArray(response.libraries) ? response.libraries : [];
    renderLibraries();
  } catch (error) {
    showToast(error.message, true);
  }
}

async function loadEngineStatus() {
  try {
    const response = await sendRequest('engine_status', {}, 'engine_status');
    updateEngine(response);
  } catch (error) {
    showToast(error.message, true);
  }
}

async function refreshWorkspace() {
  if (!backendReady) return;
  await Promise.all([loadLibraries(), loadEngineStatus()]);
}

async function createLibrary() {
  const name = window.prompt('Enter a name for your new library:');
  if (name === null) return;
  if (!name.trim()) {
    showToast('Please enter a library name.', true);
    return;
  }
  try {
    await sendRequest('library_create', { name: name.trim() }, 'library_created');
  } catch (error) {
    showToast(error.message, true);
  }
}

async function startEngine() {
  elements.engineStart.disabled = true;
  elements.engineStart.textContent = 'Starting engine…';
  elements.engineDetail.textContent = 'Starting the local generation and embedding services. This can take a little while.';
  try {
    const response = await sendRequest('engine_start', {}, 'engine_started', 180000);
    updateEngine(response);
    showToast('Local inference engine is ready.');
  } catch (error) {
    elements.engineStart.disabled = false;
    elements.engineStart.textContent = 'Start local engine';
    elements.engineDetail.textContent = error.message;
    showToast(error.message, true);
  }
}

async function initialize() {
  window.vault.onBackendEvent(handleBackendEvent);
  try {
    elements.version.textContent = 'Version ' + await window.vault.getVersion();
    const backend = await window.vault.getBackendStatus();
    if (!backend.running) throw new Error('The local backend process is not running.');
    await window.vault.sendBackendMessage({ type: 'ping' });
  } catch (error) {
    setBackendState('error', error.message);
    elements.engineStart.disabled = true;
    showToast(error.message, true);
  }
}

elements.librarySelect.addEventListener('change', () => {
  selectedLibraryId = Number(elements.librarySelect.value) || null;
  renderLibraries();
});
elements.newLibrary.addEventListener('click', createLibrary);
elements.refresh.addEventListener('click', refreshWorkspace);
elements.engineStart.addEventListener('click', startEngine);

initialize();
