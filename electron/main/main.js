'use strict';

const { app, BrowserWindow, ipcMain } = require('electron');
const { spawn } = require('node:child_process');
const path = require('node:path');

let mainWindow;
let backend;
let backendBuffer = '';

function backendPaths() {
  if (app.isPackaged) {
    const python = process.platform === 'win32' ? 'python.exe' : 'python';
    return {
      command: path.join(process.resourcesPath, 'runtime', python),
      args: [path.join(process.resourcesPath, 'backend', 'main.py')],
      cwd: process.resourcesPath
    };
  }

  const python = process.env.VOKT_PYTHON || (process.platform === 'win32' ? 'py' : 'python3');
  return {
    command: python,
    args: python === 'py'
      ? ['-3.12', path.join(__dirname, '..', '..', 'backend', 'main.py')]
      : [path.join(__dirname, '..', '..', 'backend', 'main.py')],
    cwd: path.join(__dirname, '..', '..')
  };
}

function startBackend() {
  const config = backendPaths();
  backend = spawn(config.command, config.args, {
    cwd: config.cwd,
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONUNBUFFERED: '1' }
  });

  backend.stdout.setEncoding('utf8');
  backend.stdout.on('data', chunk => {
    backendBuffer += chunk;
    const lines = backendBuffer.split(/\r?\n/);
    backendBuffer = lines.pop() || '';
    for (const line of lines) {
      if (!line.trim()) continue;
      try {
        const event = JSON.parse(line);
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send('backend:event', event);
        }
      } catch {
        console.error('[backend] Invalid JSONL output:', line);
      }
    }
  });

  backend.stderr.setEncoding('utf8');
  backend.stderr.on('data', chunk => console.error('[backend]', chunk));
  backend.on('error', error => console.error('[backend] Process error:', error));
  backend.on('exit', (code, signal) => {
    console.info('[backend] Exited:', { code, signal });
    backend = undefined;
  });
}

function sendBackend(message) {
  if (!backend || backend.killed || !backend.stdin.writable) {
    throw new Error('The local backend is not running.');
  }
  backend.stdin.write(JSON.stringify(message) + '\n');
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: '#111827',
    title: 'VaultOfKnownText',
    webPreferences: {
      preload: path.join(__dirname, '..', 'preload', 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true
    }
  });

  mainWindow.loadFile(path.join(__dirname, '..', 'renderer', 'index.html'));
}

app.whenReady().then(() => {
  ipcMain.handle('app:get-version', () => app.getVersion());
  ipcMain.handle('backend:status', () => ({
    running: Boolean(backend && !backend.killed)
  }));
  ipcMain.handle('backend:send', (_event, message) => {
    if (!message || typeof message !== 'object' || typeof message.type !== 'string') {
      throw new TypeError('Invalid backend message.');
    }
    sendBackend(message);
    return { accepted: true };
  });

  startBackend();
  createWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('before-quit', () => {
  if (backend && !backend.killed) {
    try { sendBackend({ type: 'shutdown' }); } catch { /* process may already be exiting */ }
    backend.kill();
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
