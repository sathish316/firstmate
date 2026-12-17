// Gives the Jacksparrow page a small, explicit bridge to its desktop window.
// Nothing else from Electron or Node reaches the page.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('jacksparrowDesktop', {
  getWindowMode: () => ipcRenderer.invoke('window-mode:get'),
  setWindowMode: (mode) => ipcRenderer.invoke('window-mode:set', mode),
  platform: process.platform,
});
