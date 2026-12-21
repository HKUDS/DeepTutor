const { contextBridge, ipcRenderer } = require('electron');

let cachedBackendUrl = '';
try {
  cachedBackendUrl = String(ipcRenderer.sendSync('deeptutor:backend-url-sync') || '');
} catch {
  cachedBackendUrl = '';
}

contextBridge.exposeInMainWorld('deeptutorDesktop', {
  isDesktop: true,
  platform: process.platform,
  backendUrl: cachedBackendUrl,
  syncCompanion: state => ipcRenderer.invoke('deeptutor:companion-sync', state),
  setCompanionPinned: pinned => ipcRenderer.invoke('deeptutor:companion-pin', Boolean(pinned)),
  focusMainWindow: () => ipcRenderer.invoke('deeptutor:focus-main'),
  onCompanionAction: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, action) => callback(action);
    ipcRenderer.on('deeptutor:companion-action', listener);
    return () => ipcRenderer.removeListener('deeptutor:companion-action', listener);
  },
});
