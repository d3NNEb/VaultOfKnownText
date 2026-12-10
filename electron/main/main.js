'use strict';

const { app, BrowserWindow, dialog, ipcMain, Menu } = require('electron');
const { spawn, execFile } = require('node:child_process');
const path = require('node:path');

let mainWindow;
let backend;
let backendBuffer = '';
let quitting = false;

function backendPaths() {
  if (app.isPackaged) {
    const python = process.platform === 'win32' ? 'python.exe' : 'python';
    return {
      command: path.join(process.resourcesPath, 'runtime', 'python', python),
      args: ['-m', 'backend.main'],
      cwd: process.resourcesPath
    };
  }

  const python = process.env.VOKT_PYTHON || (process.platform === 'win32' ? 'py' : 'python3');
  return {
    command: python,
    args: python === 'py'
      ? ['-3.12', '-m', 'backend.main']
      : ['-m', 'backend.main'],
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
    autoHideMenuBar: true,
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
  Menu.setApplicationMenu(null);
  ipcMain.handle('backend:status', () => ({
    running: Boolean(backend && !backend.killed)
  }));
  ipcMain.handle('dialog:pick-folder', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
      title: 'Choose a folder to watch',
      properties: ['openDirectory', 'createDirectory']
    });
    return result.canceled ? null : result.filePaths[0];
  });
  ipcMain.handle('dialog:pick-documents', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
      title: 'Add documents to your library',
      properties: ['openFile', 'multiSelections'],
      filters: [{ name: 'Supported documents', extensions: ['txt', 'md', 'markdown', 'html', 'htm', 'epub', 'pdf', 'docx', 'rtf'] }]
    });
    return result.canceled ? [] : result.filePaths;
  });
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

app.on('before-quit', event => {
  if (quitting) return;
  if (!backend || backend.killed || backend.exitCode !== null) {
    quitting = true;
    return;
  }

  // Let the backend stop its watcher and terminate its llama-server children.
  event.preventDefault();
  quitting = true;
  const child = backend;
  let finished = false;
  const finish = () => {
    if (finished) return;
    finished = true;
    app.quit();
  };
  const forceStop = () => {
    if (finished) return;
    if (process.platform === 'win32' && child.pid) {
      // Kill only this backend's process tree, not unrelated llama-server instances.
      execFile('taskkill', ['/PID', String(child.pid), '/T', '/F'], error => {
        if (error) {
          try { child.kill(); } catch { /* already exited */ }
        }
        finish();
      });
    } else {
      try { child.kill('SIGTERM'); } catch { /* already exited */ }
      finish();
    }
  };
  const timeout = setTimeout(forceStop, 12000);
  child.once('exit', () => {
    clearTimeout(timeout);
    finish();
  });
  try {
    sendBackend({ type: 'shutdown' });
  } catch {
    clearTimeout(timeout);
    forceStop();
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
