'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('vault', {
  startSetup: () => ipcRenderer.invoke('setup:start'),
  onSetupEvent: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, message) => callback(message);
    ipcRenderer.on('setup:event', listener);
    return () => ipcRenderer.removeListener('setup:event', listener);
  },
  getBackendStatus: () => ipcRenderer.invoke('backend:status'),
  sendBackendMessage: message => ipcRenderer.invoke('backend:send', message),
  pickFolder: () => ipcRenderer.invoke('dialog:pick-folder'),
  pickDocuments: () => ipcRenderer.invoke('dialog:pick-documents'),
  showFileInFolder: filePath => ipcRenderer.invoke('file:show-in-folder', filePath),
  onBackendEvent: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, message) => callback(message);
    ipcRenderer.on('backend:event', listener);
    return () => ipcRenderer.removeListener('backend:event', listener);
  }
});
