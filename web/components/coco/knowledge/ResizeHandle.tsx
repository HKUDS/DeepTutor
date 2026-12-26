"use client";

import { useCallback, useSyncExternalStore } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import { browserStorage } from "@/shared/storage";

export const MIN_WIDTH = 180;
export const MAX_WIDTH = 640;
export const DEFAULT_WIDTH = 220;
const STORAGE_KEY = "coco.kbFileListWidth";

export function clampWidth(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_WIDTH;
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(value)));
}

function readSaved(): number {
  const saved = Number(browserStorage.readRaw("local", STORAGE_KEY));
  return saved ? clampWidth(saved) : DEFAULT_WIDTH;
}

const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Width of the knowledge-base file list, remembered across visits. */
export function useFileListWidth(): [number, (width: number) => void] {
  const width = useSyncExternalStore(subscribe, readSaved, () => DEFAULT_WIDTH);
  const update = useCallback((next: number) => {
    browserStorage.writeRaw("local", STORAGE_KEY, String(clampWidth(next)));
    listeners.forEach((listener) => listener());
  }, []);
  return [width, update];
}

interface ResizeHandleProps {
  width: number;
  onResize: (width: number) => void;
}

/** Drag strip on the right edge of a panel; double-click restores the default. */
export function ResizeHandle({ width, onResize }: ResizeHandleProps) {
  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = width;
    const move = (e: PointerEvent) => onResize(startWidth + e.clientX - startX);
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      document.body.style.cursor = "";
    };
    document.body.style.cursor = "col-resize";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
  };
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-valuenow={width}
      aria-valuemin={MIN_WIDTH}
      aria-valuemax={MAX_WIDTH}
      aria-label="拖动调整宽度，双击恢复"
      data-testid="coco-kb-resize"
      onPointerDown={onPointerDown}
      onDoubleClick={() => onResize(DEFAULT_WIDTH)}
      className="absolute inset-y-0 hidden md:block -right-1 z-10 w-2 cursor-col-resize hover:bg-[var(--primary)]/30"
    />
  );
}
