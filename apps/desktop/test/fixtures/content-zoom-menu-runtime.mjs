import { EventEmitter } from 'node:events';

// Keep the real Electron shell and view; substitute only the installed core and its supervisor.
export async function installBundle() {
  return { destination: '', manifest: { runtimeId: 'zoom-fixture', coreVersion: '0.0.0' } };
}
export function bundleConfig() { return {}; }
export function startupRuntime() { throw new Error('Expected a fresh test home'); }
export const verifiedInstalledManifest = async () => null;
export function fork() {
  const child = new EventEmitter();
  child.stderr = new EventEmitter();
  child.exitCode = null;
  child.connected = true;
  child.send = ({ type }) => queueMicrotask(() => {
    if (type === 'start') {
      child.emit('message', { phase: 'ready', url: process.env.OPEN_DEEPTUTOR_ZOOM_TEST_URL });
    } else if (type === 'stop') {
      child.exitCode = 0;
      child.connected = false;
      child.emit('exit', 0);
    }
  });
  return child;
}
