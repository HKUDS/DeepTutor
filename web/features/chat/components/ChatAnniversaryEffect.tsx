"use client";

import {
  useCallback,
  useEffect,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type TransitionEvent,
} from "react";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import Tooltip from "@/shared/ui/Tooltip";
import {
  ANNIVERSARY_CONFETTI_PIECES,
  ANNIVERSARY_FADE_OUT_MS,
  type AnniversaryConfettiPiece,
  dismissAnniversary,
  isAnniversaryActive,
  readAnniversaryDismissed,
  subscribeAnniversaryDismissed,
} from "@/features/chat/model/anniversary";

export interface ChatAnniversaryEffectProps {
  /** Suppresses rendering once the conversation has messages. */
  hasMessages?: boolean;
  /** Optional clock override for deterministic tests. */
  now?: Date;
}

const subscribeToNothing = () => () => {};

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

// Each theme styles the same pieces differently, so sizes and timings are
// handed to CSS as variables rather than as final property values.
function pieceVars(piece: AnniversaryConfettiPiece): CSSProperties {
  return {
    left: `${piece.leftPct}%`,
    "--dt-a-w": `${piece.widthPx}px`,
    "--dt-a-h": `${piece.heightPx}px`,
    "--dt-a-drop": `${piece.dropSec}s`,
    "--dt-a-delay": `${piece.delaySec}s`,
    "--dt-a-sway": `${piece.swaySec}s`,
    "--dt-a-flip": `${piece.flipSec}s`,
    "--dt-a-flip-delay": `${piece.flipDelaySec}s`,
  } as CSSProperties;
}

export default function ChatAnniversaryEffect({
  hasMessages = false,
  now,
}: ChatAnniversaryEffectProps) {
  const { t } = useTranslation();
  const hydrated = useSyncExternalStore(
    subscribeToNothing,
    () => true,
    () => false,
  );
  const storedDismissed = useSyncExternalStore(
    subscribeAnniversaryDismissed,
    readAnniversaryDismissed,
    () => false,
  );
  const [fadeState, setFadeState] = useState<"idle" | "exiting" | "done">("idle");

  useEffect(() => {
    if (fadeState !== "exiting" || hasMessages) return;
    const timer = window.setTimeout(() => {
      setFadeState("done");
    }, ANNIVERSARY_FADE_OUT_MS);
    return () => window.clearTimeout(timer);
  }, [fadeState, hasMessages]);

  const handleDismiss = useCallback(() => {
    if (fadeState !== "idle") return;
    dismissAnniversary();
    if (prefersReducedMotion()) {
      setFadeState("done");
    } else {
      setFadeState("exiting");
    }
  }, [fadeState]);

  const handleTransitionEnd = useCallback(
    (event: TransitionEvent<HTMLDivElement>) => {
      if (fadeState === "exiting" && event.propertyName === "opacity") {
        setFadeState("done");
      }
    },
    [fadeState],
  );

  if (!hydrated || hasMessages) return null;
  if (!isAnniversaryActive(now)) return null;
  if (fadeState === "done") return null;
  if (fadeState === "idle" && storedDismissed) return null;

  const exiting = fadeState === "exiting";
  const exitingClass = exiting ? " dt-anniversary-exiting" : "";
  const hideLabel = t("Hide the anniversary effect");

  return (
    <>
      <div
        aria-hidden="true"
        data-anniversary-backdrop="true"
        data-anniversary-exiting={exiting ? "true" : "false"}
        onTransitionEnd={handleTransitionEnd}
        className={`dt-anniversary-backdrop${exitingClass}`}
      >
        <div className="dt-anniversary-mask">
          <div className="dt-anniversary-glow dt-anniversary-glow-brand" />
          <div className="dt-anniversary-glow dt-anniversary-glow-gold" />
          <div className="dt-anniversary-confetti">
            {ANNIVERSARY_CONFETTI_PIECES.map((piece) => (
              <span
                key={piece.id}
                className="dt-anniversary-piece-drop"
                style={pieceVars(piece)}
              >
                <span className="dt-anniversary-piece-sway">
                  <span
                    className={`dt-anniversary-piece-body dt-anniversary-piece-${piece.layer} dt-anniversary-shape-${piece.shape} dt-anniversary-tone-${piece.tone}`}
                  />
                </span>
              </span>
            ))}
          </div>
        </div>
      </div>
      <div
        data-anniversary-tagline="true"
        data-anniversary-exiting={exiting ? "true" : "false"}
        className={`dt-anniversary-tagline relative z-[1] flex max-w-full justify-center${exitingClass}`}
      >
        <div className="dt-anniversary-note">
          <svg
            className="dt-anniversary-sketch"
            viewBox="0 0 48 52"
            fill="none"
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth="1.95"
            aria-hidden="true"
          >
            <g transform="rotate(-7 24 26)">
              <path className="dt-anniversary-sketch-wash" d="M10 27Q24 20 39 27L36 45Q24 49 13 45Z" />
              <path
                className="dt-anniversary-sketch-ink"
                d="M9 28Q14 22 19 27Q24 21 29 27Q34 22 40 28M11 29L14 45Q24 48 35 45L38 29M24 22V12"
              />
              <path className="dt-anniversary-sketch-flame" d="M24 9Q20 5 24 1Q28 5 24 9Z" />
              <path className="dt-anniversary-sketch-soft" d="M7 14L4 11M41 14L44 11M6 20H2M42 20H46M17 35Q24 38 31 35" />
            </g>
          </svg>
          <p className="dt-anniversary-text m-0 min-w-0 text-center">
            {t("One year of DeepTutor. Thank you for learning with us.")}
          </p>
          <Tooltip label={hideLabel} side="top">
            <button
              type="button"
              aria-label={hideLabel}
              onClick={handleDismiss}
              disabled={exiting}
              className="dt-anniversary-dismiss inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[var(--muted-foreground)] opacity-40 transition-opacity duration-150 hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)] hover:opacity-100 focus-visible:text-[var(--foreground)] focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            >
              <X className="h-3 w-3" strokeWidth={1.8} aria-hidden="true" />
            </button>
          </Tooltip>
        </div>
      </div>
    </>
  );
}
