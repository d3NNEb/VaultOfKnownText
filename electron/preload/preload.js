'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('vault', {
  getVersion: () => ipcRenderer.invoke('app:get-version'),
  getBackendStatus: () => ipcRenderer.invoke('backend:status'),
  sendBackendMessage: message => ipcRenderer.invoke('backend:send', message),
  pickFolder: () => ipcRenderer.invoke('dialog:pick-folder'),
  pickDocuments: () => ipcRenderer.invoke('dialog:pick-documents'),
  onBackendEvent: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, message) => callback(message);
    ipcRenderer.on('backend:event', listener);
    return () => ipcRenderer.removeListener('backend:event', listener);
  }
});
