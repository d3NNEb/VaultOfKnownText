'use strict';

const status = document.getElementById('engine-status');
const message = document.getElementById('backend-message');
const version = document.getElementById('app-version');

async function initialize() {
  try {
    version.textContent = 'Version ' + await window.vault.getVersion();
    window.vault.onBackendEvent(event => {
      if (event.type === 'ready') {
        status.textContent = 'LOCAL BACKEND READY';
        message.textContent = event.message || 'The local application backend is ready.';
        document.querySelector('.status-dot').style.background = '#34d399';
      } else if (event.type === 'error') {
        status.textContent = 'BACKEND ERROR';
        message.textContent = event.message || 'The backend reported an error.';
        document.querySelector('.status-dot').style.background = '#f87171';
      }
    });
    await window.vault.sendBackendMessage({ type: 'ping' });
  } catch (error) {
    status.textContent = 'BACKEND UNAVAILABLE';
    message.textContent = error.message;
    document.querySelector('.status-dot').style.background = '#f87171';
  }
}

initialize();
