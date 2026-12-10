'use strict';

const { app, BrowserWindow, dialog, ipcMain, Menu, shell } = require('electron');
const { spawn, execFile } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');

let mainWindow;
let backend;
let backendBuffer = '';
let setupProcess;
let setupCommandProcess;
let setupPromise;
let quitting = false;

function dataRoot() {
  const localAppData = process.env.LOCALAPPDATA || path.join(app.getPath('home'), 'AppData', 'Local');
  return path.join(localAppData, 'VaultOfKnownText');
}

function backendPaths() {
  if (app.isPackaged) {
    return {
      command: path.join(dataRoot(), 'runtime', 'python', 'python.exe'),
      args: ['-m', 'backend.main'],
      cwd: process.resourcesPath
    };
  }
  const python = process.env.VOKT_PYTHON || (process.platform === 'win32' ? 'py' : 'python3');
  return {
    command: python,
    args: python === 'py' ? ['-3.12', '-m', 'backend.main'] : ['-m', 'backend.main'],
    cwd: path.join(__dirname, '..', '..')
  };
}

function sendSetupEvent(event) {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('setup:event', event);
}

function runCommand(command, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = execFile(command, args, {
      windowsHide: true,
      maxBuffer: 10 * 1024 * 1024,
      ...options
    }, (error, stdout, stderr) => {
      if (setupCommandProcess === child) setupCommandProcess = undefined;
      if (error) reject(new Error((stderr || stdout || error.message).trim()));
      else resolve({ stdout, stderr });
    });
    setupCommandProcess = child;
  });
}

async function sha256File(filePath) {
  const bytes = await fs.readFile(filePath);
  return crypto.createHash('sha256').update(bytes).digest('hex');
}

async function bootstrapPython() {
  const root = dataRoot();
  const runtimeRoot = path.join(root, 'runtime');
  const pythonRoot = path.join(runtimeRoot, 'python');
  const pythonExe = path.join(pythonRoot, 'python.exe');
  const bootstrapRoot = path.join(process.resourcesPath, 'bootstrap');
  const lockPath = path.join(bootstrapRoot, 'bootstrap-lock.json');
  await fs.mkdir(runtimeRoot, { recursive: true });

  const lockBytes = await fs.readFile(lockPath);
  const lock = JSON.parse(lockBytes.toString('utf8'));
  if (lock.schemaVersion !== 1 ||
      lock.archive !== 'vokt-python-runtime-3.14.11-win-x64.zip' ||
      !Number.isSafeInteger(lock.sizeBytes) || lock.sizeBytes <= 0 ||
      !/^[a-f0-9]{64}$/i.test(lock.sha256 || '')) {
    throw new Error('The bundled Python runtime integrity manifest is invalid.');
  }

  let runtimeMatchesBootstrap = false;
  try {
    await fs.access(pythonExe);
    const installedLock = await fs.readFile(path.join(pythonRoot, '.bootstrap-lock.json'));
    runtimeMatchesBootstrap = installedLock.equals(lockBytes);
  } catch {
    runtimeMatchesBootstrap = false;
  }

  if (!runtimeMatchesBootstrap) {
    sendSetupEvent({ phase: 'python', message: 'Installing the private Python runtime…' });
    const archive = path.join(bootstrapRoot, lock.archive);
    const stat = await fs.stat(archive);
    if (stat.size !== lock.sizeBytes || await sha256File(archive) !== lock.sha256.toLowerCase()) {
      throw new Error('The bundled Python runtime failed its SHA-256 integrity check.');
    }

    const extractionRoot = path.join(runtimeRoot, '.python-bootstrap');
    await fs.rm(extractionRoot, { recursive: true, force: true });
    await fs.mkdir(extractionRoot, { recursive: true });
    const command = 'Expand-Archive -LiteralPath $env:VOKT_BOOTSTRAP_ARCHIVE -DestinationPath $env:VOKT_BOOTSTRAP_DESTINATION -Force';
    await runCommand('powershell.exe', [
      '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command
    ], {
      env: {
        ...process.env,
        VOKT_BOOTSTRAP_ARCHIVE: archive,
        VOKT_BOOTSTRAP_DESTINATION: extractionRoot
      }
    });

    const extractedPython = path.join(extractionRoot, 'python');
    const extractedExe = path.join(extractedPython, 'python.exe');
    const entries = (await fs.readdir(extractedPython)).filter(name => /^python.*\._pth$/i.test(name));
    if (entries.length !== 1) {
      await fs.rm(extractionRoot, { recursive: true, force: true });
      throw new Error('The Python bootstrap archive is missing its expected runtime path configuration.');
    }
    const pth = [
      'python314.zip',
      '.',
      'Lib',
      'Lib\\site-packages',
      process.resourcesPath,
      'import site',
      ''
    ].join('\n');
    await fs.writeFile(path.join(extractedPython, entries[0]), pth, 'utf8');
    await fs.access(extractedExe);
    await fs.rm(pythonRoot, { recursive: true, force: true });
    await fs.rename(extractedPython, pythonRoot);
    await fs.writeFile(path.join(pythonRoot, '.bootstrap-lock.json'), lockBytes);
    await fs.rm(extractionRoot, { recursive: true, force: true });
  }

  const smoke = 'import backend.main, pypdf, docx, fontTools, striprtf; print("private runtime ready")';
  try {
    await runCommand(pythonExe, ['-c', smoke], { cwd: process.resourcesPath });
  } catch (error) {
    await fs.rm(pythonRoot, { recursive: true, force: true });
    throw new Error('The private Python runtime failed its startup check and will be rebuilt on retry: ' + error.message);
  }
  return pythonExe;
}

async function setupIsReady() {
  const root = dataRoot();
  const python = path.join(root, 'runtime', 'python', 'python.exe');
  const markerPath = path.join(root, 'setup.json');
  try {
    await fs.access(python);
    const marker = JSON.parse(await fs.readFile(markerPath, 'utf8'));
    if (marker.schemaVersion !== 1 || marker.status !== 'ready' ||
        !Array.isArray(marker.models) ||
        marker.lockSha256 !== await sha256File(path.join(process.resourcesPath, 'runtime', 'lock.json')) ||
        marker.manifestSha256 !== await sha256File(path.join(process.resourcesPath, 'models', 'manifest.json'))) {
      return false;
    }
    const required = [
      path.join(root, 'runtime', 'cuda', 'llama-server.exe'),
      path.join(root, 'runtime', 'cpu', 'llama-server.exe')
    ];
    for (const relative of marker.models) {
      const candidate = path.resolve(root, relative);
      if (!candidate.startsWith(root + path.sep)) return false;
      required.push(candidate);
    }
    for (const file of required) await fs.access(file);
    return true;
  } catch {
    return false;
  }
}

function runSetupScript(pythonExe) {
  return new Promise((resolve, reject) => {
    const child = spawn(pythonExe, [
      '-u',
      path.join(process.resourcesPath, 'scripts', 'first_run_setup.py'),
      '--resources', process.resourcesPath,
      '--data-root', dataRoot()
    ], {
      cwd: process.resourcesPath,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' }
    });
    setupProcess = child;
    let stdoutBuffer = '';
    let stderrBuffer = '';
    let setupError = '';

    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => {
      stdoutBuffer += chunk;
      const lines = stdoutBuffer.split(/\r?\n/);
      stdoutBuffer = lines.pop() || '';
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          const event = JSON.parse(line);
          if (event.type === 'setup_progress') {
            if (event.phase === 'error') setupError = event.message || 'First-run setup failed.';
            else sendSetupEvent(event);
          } else {
            sendSetupEvent({ phase: 'setup', message: line });
          }
        } catch {
          sendSetupEvent({ phase: 'setup', message: line });
        }
      }
    });
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', chunk => {
      stderrBuffer += chunk;
      if (stderrBuffer.length > 12000) stderrBuffer = stderrBuffer.slice(-12000);
    });
    child.once('error', error => {
      setupProcess = undefined;
      reject(error);
    });
    child.once('close', code => {
      setupProcess = undefined;
      if (stdoutBuffer.trim()) sendSetupEvent({ phase: 'setup', message: stdoutBuffer.trim() });
      if (code === 0) resolve();
      else reject(new Error(setupError || stderrBuffer.trim() || ('First-run setup exited with code ' + code + '.')));
    });
  });
}

async function runFirstLaunchSetup() {
  if (setupPromise) return setupPromise;
  setupPromise = (async () => {
    if (!app.isPackaged) {
      if (!backend || backend.killed || backend.exitCode !== null) startBackend();
      return;
    }
    const pythonExe = await bootstrapPython();
    if (!(await setupIsReady())) {
      sendSetupEvent({ phase: 'starting', message: 'Downloading and verifying local inference components…' });
      await runSetupScript(pythonExe);
      if (!(await setupIsReady())) {
        throw new Error('Setup completed without producing a valid ready marker. Please retry.');
      }
    }
    startBackend();
  })();
  try {
    await setupPromise;
    return { ready: true };
  } catch (error) {
    sendSetupEvent({ phase: 'error', message: error.message || 'First-run setup failed.' });
    throw error;
  } finally {
    setupPromise = undefined;
  }
}

function startBackend() {
  if (backend && !backend.killed && backend.exitCode === null) return;
  const config = backendPaths();
  backend = spawn(config.command, config.args, {
    cwd: config.cwd,
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' }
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
        if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('backend:event', event);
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
  ipcMain.handle('setup:start', () => runFirstLaunchSetup());
  ipcMain.handle('backend:status', () => ({ running: Boolean(backend && !backend.killed) }));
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

  ipcMain.handle('file:show-in-folder', async (_event, filePath) => {
    if (typeof filePath !== 'string' || !path.isAbsolute(filePath)) {
      throw new TypeError('Invalid source file path.');
    }
    const resolvedPath = path.resolve(filePath);
    const stats = await fs.stat(resolvedPath);
    if (!stats.isFile()) {
      throw new Error('The source path is not a file.');
    }
    shell.showItemInFolder(resolvedPath);
    return { opened: true };
  });
  ipcMain.handle('backend:send', (_event, message) => {
    if (!message || typeof message !== 'object' || typeof message.type !== 'string') {
      throw new TypeError('Invalid backend message.');
    }
    sendBackend(message);
    return { accepted: true };
  });
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('before-quit', event => {
  if (quitting) return;
  if (setupProcess && !setupProcess.killed) {
    try { setupProcess.kill(); } catch { /* already exited */ }
  }
  if (setupCommandProcess && !setupCommandProcess.killed) {
    try { setupCommandProcess.kill(); } catch { /* already exited */ }
  }
  if (!backend || backend.killed || backend.exitCode !== null) {
    quitting = true;
    return;
  }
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
