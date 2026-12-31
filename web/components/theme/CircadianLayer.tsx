"use client";

import { useEffect, useState } from "react";

import { applyCircadianGrade, readCircadianGrade } from "@/lib/circadian";
import { subscribeToThemeChanges, type Theme } from "@/lib/theme";

function nocturneIsActive(): boolean {
  return document.documentElement.classList.contains("theme-nocturne");
}

/**
 * Global solar grade for the Nocturne theme. Mounted once at the app root so
 * every route — login, chat, settings, reading — shares the same curve.
 *
 * The layer is purely decorative: pointer-events stay off, and it only exists
 * while Nocturne is the resolved theme. Other palettes pay no compositing cost.
 */
export default function CircadianLayer() {
  const [active, setActive] = useState(false);

  useEffect(() => {
    const sync = (theme?: Theme) => {
      setActive(theme ? theme === "nocturne" : nocturneIsActive());
    };
    sync();
    return subscribeToThemeChanges((theme) => sync(theme));
  }, []);

  useEffect(() => {
    if (!active) return;

    let timer: number | undefined;
    const apply = () => {
      applyCircadianGrade(document.documentElement, readCircadianGrade());
    };
    const schedule = () => {
      // Repaint on the next five-minute boundary, matching the validated mock.
      const delay = 5 * 60_000 - (Date.now() % (5 * 60_000)) + 50;
      timer = window.setTimeout(() => {
        apply();
        schedule();
      }, delay);
    };

    apply();
    schedule();

    const onVisibility = () => {
      if (!document.hidden) apply();
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [active]);

  if (!active) return null;

  return (
    <div className="circadian-layer" aria-hidden="true">
      <div className="circadian-lift" />
      <div className="circadian-tint" />
      <div className="circadian-dim" />
    </div>
  );
}
