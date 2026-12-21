const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('companionBridge', {
  onState: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, state) => callback(state);
    ipcRenderer.on('companion:state', listener);
    return () => ipcRenderer.removeListener('companion:state', listener);
  },
  sendAction: type => ipcRenderer.send('companion:action', String(type || '')),
});
