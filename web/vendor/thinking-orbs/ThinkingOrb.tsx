// The ThinkingOrb component. One shared clock (performance.now) keeps
// every mounted orb in phase; each instance schedules its own redraws and
// pauses automatically while offscreen (IntersectionObserver) or when
// the tab is hidden (visibilitychange). Reduced-motion users get a
// static representative frame that still follows the live theme.

import { useEffect, useRef } from 'react';
import { MODE_DRAWS } from './engine/registry';
import { resolvePreset } from './presets';
import { parseTint, useReducedMotion, useResolvedDark, useResolvedInk } from './theme';
import type { ThinkingOrbProps } from './types';

const FRAME_INTERVAL_MS = 50; // DeepTutor local addition: target 20 FPS.

const LABELS: Record<string, string> = {
  working: 'Working…',
  searching: 'Searching…',
  solving: 'Solving…',
  listening: 'Listening…',
  connecting: 'Connecting…',
  weaving: 'Weaving…',
  composing: 'Composing…',
  breathing: 'Thinking…',
  shaping: 'Shaping…'
};

export function ThinkingOrb({
  state = 'working',
  size = 64,
  theme = 'auto',
  speed = 1,
  paused = false,
  superSample = 1,
  style,
  'aria-label': ariaLabel,
  ...rest
}: ThinkingOrbProps) {
  const ref = useRef<HTMLCanvasElement | null>(null);
  const dark = useResolvedDark(theme, ref);
  const ink = useResolvedInk(ref);
  const reduced = useReducedMotion();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const dpr =
      Math.min(2, (typeof devicePixelRatio !== 'undefined' && devicePixelRatio) || 1) *
      superSample;
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const { mode, speed: baseSpeed, opts } = resolvePreset(state, size);
    const draw = MODE_DRAWS[mode];
    const effSpeed = baseSpeed * speed;
    const tint = parseTint(ink);

    const frame = (tSec: number) => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, size, size);
      draw(ctx, size, tSec, dark, opts, tint);
    };

    // reduced motion → one static, deterministic frame
    if (reduced) {
      frame(0.6);
      return;
    }

    // draw at least one frame even when paused/offscreen
    const initialTime = performance.now();
    frame((initialTime / 1000) * effSpeed);

    // DeepTutor local change: wait between paints without waking on every rAF.
    let nextFrame = initialTime + FRAME_INTERVAL_MS;
    let raf: number | null = null;
    let timer: number | null = null;
    const loop = () => {
      raf = null;
      const now = performance.now();
      if (now >= nextFrame) {
        frame((now / 1000) * effSpeed);
        // Keep the original cadence and skip missed intervals after a stall.
        nextFrame += (Math.floor((now - nextFrame) / FRAME_INTERVAL_MS) + 1) * FRAME_INTERVAL_MS;
      }
      timer = window.setTimeout(() => {
        timer = null;
        raf = requestAnimationFrame(loop);
      }, Math.max(0, Math.ceil(nextFrame - performance.now())));
    };
    const start = () => {
      if (raf !== null || timer !== null || paused || document.visibilityState === 'hidden') return;
      raf = requestAnimationFrame(loop);
    };
    const stop = () => {
      if (raf !== null) cancelAnimationFrame(raf);
      if (timer !== null) window.clearTimeout(timer);
      raf = timer = null;
    };

    // pause offscreen + on hidden tabs — free when not visible
    let visible = true;
    const io =
      typeof IntersectionObserver !== 'undefined'
        ? new IntersectionObserver(([entry]) => {
            visible = entry.isIntersecting;
            if (visible && document.visibilityState !== 'hidden') start();
            else stop();
          })
        : null;
    io?.observe(canvas);
    const onVis = () => {
      if (document.visibilityState === 'hidden') stop();
      else if (visible) start();
    };
    document.addEventListener('visibilitychange', onVis);
    if (!io) start();

    return () => {
      stop();
      io?.disconnect();
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [state, size, dark, ink, speed, paused, reduced, superSample]);

  return (
    <canvas
      ref={ref}
      role="img"
      aria-label={ariaLabel ?? LABELS[state]}
      style={{ width: size, height: size, display: 'block', ...style }}
      {...rest}
    />
  );
}
