"use client";

let sharedRealtimeAudioCtx: AudioContext | null = null;

/**
 * Synchronously create & resume the shared Web AudioContext inside a user click gesture
 * so browser / Electron / Safari autoplay policies never silently mute the first AI reply.
 */
export function unlockRealtimeAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const Ctor =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctor) return null;
  try {
    if (!sharedRealtimeAudioCtx || sharedRealtimeAudioCtx.state === "closed") {
      sharedRealtimeAudioCtx = new Ctor();
    }
    if (sharedRealtimeAudioCtx.state === "suspended") {
      void sharedRealtimeAudioCtx.resume().catch(() => {});
    }
    return sharedRealtimeAudioCtx;
  } catch {
    return null;
  }
}
