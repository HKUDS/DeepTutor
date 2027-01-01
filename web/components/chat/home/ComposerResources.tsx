"use client";

import { AnimatePresence, m as motion, useReducedMotion } from "framer-motion";
import { setPickerOrigin } from "@/lib/picker-origin";
import { ResourceReuseControl } from "./ResourceReuse";
import type { ResourceKind } from "@/lib/resource-reuse";
import { createPortal } from "react-dom";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { CalendarDays, Check, ChevronLeft, ChevronRight, Plus, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { LearningShelfIcon, PartnersShelfIcon, ResourcesShelfIcon } from "@/components/sidebar/ShelfIcons";
import { useOutsideClick } from "@/hooks/use-outside-click";
import { isImeComposing } from "@/lib/composer-keyboard";

/** The sidebar's places, in its order. Each is one row, opening onto its own. */
const PLACES = [
  { id: "learning", title: "navigation.learning", icon: LearningShelfIcon },
  { id: "resources", title: "navigation.resources", icon: ResourcesShelfIcon },
  { id: "schedule", title: "layout.schedule", icon: CalendarDays },
  { id: "partners", title: "navigation.partners", icon: PartnersShelfIcon },
] as const;
type Place = (typeof PLACES)[number]["id"];

/** `files` and `apps` sit on the first level themselves, above the places. */
export type ResourceGroup = "files" | "apps" | Place;

/** One concrete thing — a skill, a knowledge base, a partner — found by name. */
export interface ComposerResourceMatch {
  id: string;
  label: string;
  selected: boolean;
  onToggle: () => void;
}

export interface ComposerResourceItem {
  key: string;
  label: string;
  icon: LucideIcon;
  count: number;
  summary?: string;
  group: ResourceGroup;
  /** Opens inside the card; given a way to close it when a pick ends the visit. */
  node?: ReactNode | ((close: () => void) => ReactNode);
  /** Or acts elsewhere: a file dialog, a full-screen picker. */
  onPick?: () => void;
  /** Only where there is a camera to use. */
  phoneOnly?: boolean;
  /** Offers "every turn / this turn only" above the list. */
  reuse?: ResourceKind;
  onClear?: () => void;
  resetLabel?: string;
  /** What typing a name after an @ can find directly. */
  matches?: ComposerResourceMatch[];
}

interface Row {
  key: string;
  label: string;
  icon: LucideIcon;
  /** Beside the label: how many are picked, or where a found thing lives. */
  note?: string;
  picked?: boolean;
  check?: boolean;
  /** Leads somewhere, so it carries a chevron. */
  opens?: boolean;
  phoneOnly?: boolean;
  /** A hairline above it: the start of the next group. */
  divided?: boolean;
  act: (element: HTMLElement) => void;
}

/** Found things shown per kind before its own list is the better way to look. */
const MATCHES = 4;
const GAP = 6;
const MARGIN = 12;
const MENU_WIDTH = 216;
const LIST_WIDTH = 316;
/** Below the box is preferred while at least this much fits there. */
const ROOMY = 320;

/**
 * The + button and its card, which an @ in the message opens too.
 *
 * The card stays small: one level at a time, a row for each place, and going
 * into one replaces the rows in the same card. It hangs from the message box
 * and never covers the words being typed.
 */
export default function ComposerResources({
  items,
  open,
  onOpenChange,
  requestedKey,
  onBack,
  triggerRef,
  panelRef,
  selectedCount = 0,
  mention = null,
  onLeaveMention,
  onDone,
  keysRef,
}: {
  items: ComposerResourceItem[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  requestedKey?: string;
  onBack: () => void;
  triggerRef: RefObject<HTMLButtonElement | null>;
  panelRef: RefObject<HTMLDivElement | null>;
  selectedCount?: number;
  /** What was typed after an @ in the message; the card lists what it finds. */
  mention?: string | null;
  /** Something was picked by @: its text leaves the message. */
  onLeaveMention?: () => void;
  /** A pick ended the visit, so typing can go on. */
  onDone?: () => void;
  /** Lets the message box hand its arrow keys, Enter and Escape to the card. */
  keysRef?: RefObject<((key: string) => boolean) | null>;
}) {
  const { t } = useTranslation();
  const reduceMotion = useReducedMotion();
  const id = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<Place | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [position, setPosition] = useState<{
    left: number;
    top: number | "auto";
    bottom: number | "auto";
    maxHeight: number;
  } | null>(null);
  const mentioning = mention !== null;
  // A new @ starts from the first level, wherever the card had been left.
  const [wasMentioning, setWasMentioning] = useState(mentioning);
  if (wasMentioning !== mentioning) {
    setWasMentioning(mentioning);
    if (mentioning) {
      setPlace(null);
      setSelectedKey(null);
      setActiveKey(null);
    }
  }
  const needle = (mention ?? "").trim().toLocaleLowerCase();
  const current = items.find((item) => item.key === (requestedKey || selectedKey));
  const configured = selectedCount > 0 || items.some((item) => item.count > 0);

  const close = () => {
    onOpenChange(false);
    setPlace(null);
    setSelectedKey(null);
    setActiveKey(null);
  };
  const finish = () => {
    close();
    onDone?.();
  };
  const back = () => {
    setActiveKey(null);
    if (current) {
      setSelectedKey(null);
      onBack();
    } else setPlace(null);
  };
  const itemRow = (item: ComposerResourceItem): Row => ({
    key: item.key,
    label: item.label,
    icon: item.icon,
    note: item.count > 0 ? String(item.count) : item.summary,
    picked: item.count > 0,
    opens: item.group !== "files",
    phoneOnly: item.phoneOnly,
    act: (element) => {
      if (mentioning) onLeaveMention?.();
      if (item.onPick) {
        // A full-screen picker grows out of the row it was opened from.
        setPickerOrigin(element.getBoundingClientRect());
        close();
        item.onPick();
        return;
      }
      setActiveKey(null);
      setSelectedKey(item.key);
    },
  });
  const placeRows = PLACES.flatMap((entry): Row[] => {
    const own = items.filter((item) => item.group === entry.id);
    if (!own.length) return [];
    const count = own.reduce((total, item) => total + item.count, 0);
    return [
      {
        key: `place:${entry.id}`,
        label: t(entry.title),
        icon: entry.icon,
        note: count ? String(count) : undefined,
        picked: count > 0,
        opens: true,
        act: () => {
          if (mentioning) onLeaveMention?.();
          setActiveKey(null);
          setPlace(entry.id);
        },
      },
    ];
  });
  const divide = (rows: Row[]) => rows.map((row, index) => (index ? row : { ...row, divided: true }));
  const placeTitle = (group: ResourceGroup) => {
    const entry = PLACES.find((candidate) => candidate.id === group);
    return entry && t(entry.title);
  };
  const found = (label: string) => label.toLocaleLowerCase().includes(needle);
  const rows: Row[] = needle
    ? [
        ...items.flatMap((item) =>
          (item.matches ?? [])
            .filter((match) => found(match.label))
            .slice(0, MATCHES)
            .map((match): Row => ({
              key: `${item.key}:${match.id}`,
              label: match.label,
              icon: item.icon,
              note: item.label,
              picked: match.selected,
              check: match.selected,
              act: () => {
                onLeaveMention?.();
                match.onToggle();
                finish();
              },
            })),
        ),
        ...placeRows.filter((row) => found(row.label)),
        ...items
          .filter((item) => found(item.label))
          .map((item) => ({ ...itemRow(item), note: placeTitle(item.group) })),
      ]
    : place
      ? items.filter((item) => item.group === place).map(itemRow)
      : [
          ...items.filter((item) => item.group === "files").map(itemRow),
          ...divide(items.filter((item) => item.group === "apps").map(itemRow)),
          ...divide(placeRows),
        ];
  const reachable = rows.filter((row) => !row.phoneOnly);
  const active = reachable.find((row) => row.key === activeKey) ?? (mentioning ? reachable[0] : undefined);
  // An @ that finds nothing is just text: the card steps aside and Enter sends.
  const shown = open && !(mentioning && !current && !reachable.length);
  const level = current?.key ?? place;

  /** Whether the key was the card's to answer. */
  const onListKey = (key: string): boolean => {
    if (!shown || current) return false;
    if (key === "ArrowDown" || key === "ArrowUp") {
      if (!reachable.length) return false;
      const index = active ? reachable.indexOf(active) : -1;
      const step = key === "ArrowDown" ? index + 1 : index < 0 ? reachable.length - 1 : index - 1;
      const next = reachable[(step + reachable.length) % reachable.length];
      setActiveKey(next.key);
      document.getElementById(`${id}-${next.key}`)?.scrollIntoView?.({ block: "nearest" });
      return true;
    }
    if (key === "Enter" || (key === "Tab" && mentioning)) {
      const element = active && document.getElementById(`${id}-${active.key}`);
      element?.click();
      return Boolean(element);
    }
    if (key === "Escape" && mentioning) {
      close();
      return true;
    }
    return false;
  };
  useEffect(() => {
    if (!keysRef) return;
    keysRef.current = onListKey;
    return () => {
      keysRef.current = null;
    };
  });
  useOutsideClick(rootRef, open, close, panelRef);

  useLayoutEffect(() => {
    if (!shown) return;
    const measure = () => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const box = (trigger.closest(".dt-composer-surface") ?? trigger).getBoundingClientRect();
      const width = Math.min(current ? LIST_WIDTH : MENU_WIDTH, window.innerWidth - 2 * MARGIN);
      const left = Math.max(MARGIN, Math.min(box.left, window.innerWidth - width - MARGIN));
      const above = Math.max(0, box.top - GAP - MARGIN);
      const below = Math.max(0, window.innerHeight - box.bottom - GAP - MARGIN);
      setPosition(
        below >= ROOMY || below >= above
          ? { left, top: box.bottom + GAP, bottom: "auto", maxHeight: below }
          : { left, top: "auto", bottom: window.innerHeight - box.top + GAP, maxHeight: above },
      );
    };
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    // The box grows a line, or gains a chip, under an open card.
    const box = triggerRef.current?.closest(".dt-composer-surface");
    const observer = box ? new ResizeObserver(measure) : null;
    if (box) observer?.observe(box);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
      observer?.disconnect();
    };
  }, [shown, level, current, triggerRef]);

  // By @ the caret stays in the message; otherwise the card takes the keys.
  const positioned = position !== null;
  useEffect(() => {
    if (!shown || !positioned || mentioning) return;
    const panel = panelRef.current;
    const search = panel?.querySelector<HTMLElement>("[data-tray-search]");
    (search ?? panel)?.focus({ preventScroll: true });
  }, [shown, level, positioned, mentioning, panelRef]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    // Half-typed pinyin: these keys belong to the input method's candidates.
    if (isImeComposing(event)) {
      event.stopPropagation();
      return;
    }
    const typing = event.target instanceof HTMLInputElement && event.target.type !== "checkbox";
    if (event.key === "Escape" || (event.key === "ArrowLeft" && level && !typing)) {
      event.preventDefault();
      event.stopPropagation();
      if (level) back();
      else {
        close();
        triggerRef.current?.focus();
      }
      return;
    }
    if (current) {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const options = Array.from(
        panelRef.current?.querySelectorAll<HTMLElement>("[data-tray-option]:not(:disabled)") ?? [],
      );
      if (!options.length) return;
      event.preventDefault();
      const index = options.indexOf(document.activeElement as HTMLElement);
      const step = event.key === "ArrowDown" ? index + 1 : index < 0 ? options.length - 1 : index - 1;
      options[(step + options.length) % options.length].focus();
      return;
    }
    // A row reached with Tab answers Enter by itself.
    if (event.key === "Enter" && event.target !== event.currentTarget) return;
    const key = event.key === "ArrowRight" && active?.opens ? "Enter" : event.key;
    if (onListKey(key)) event.preventDefault();
  };

  return (
    <div ref={rootRef} className="relative shrink-0">
      <button
        ref={triggerRef}
        aria-label={t("Resources")}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => (open ? close() : onOpenChange(true))}
        className={`inline-flex h-8 items-center rounded-lg px-2 transition-colors hover:bg-[var(--muted)] aria-expanded:bg-[var(--muted)] ${configured ? "text-[var(--primary)]" : "text-[var(--muted-foreground)]"}`}
      >
        <span className="relative shrink-0">
          <Plus size={17} strokeWidth={1.7} className={configured ? undefined : "dt-composer-add"} />
          {configured && (
            <span
              className="absolute -right-1 -top-0.5 h-1.5 w-1.5 rounded-full bg-[var(--primary)]"
              aria-label={t("Configured")}
            />
          )}
        </span>
      </button>
      {/* The composer surface is a container query. Firefox and Safari use that
          as the containing block for position:fixed, so the card is drawn from
          the body, which has no such ancestor (#2053). */}
      {typeof document !== "undefined" &&
        createPortal(
          <AnimatePresence>
            {shown && (
              <motion.div
                ref={panelRef}
                id={id}
                role="dialog"
                aria-label={t("Resources")}
                aria-activedescendant={active ? `${id}-${active.key}` : undefined}
                tabIndex={-1}
                className="dt-resource-card"
                style={{
                  ...position,
                  width: current ? LIST_WIDTH : MENU_WIDTH,
                  visibility: position ? "visible" : "hidden",
                }}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: reduceMotion ? 0 : 0.1 }}
                onKeyDown={onKeyDown}
              >
                {level && (
                  <button type="button" onClick={back} aria-label={t("Back")} className="dt-resource-back">
                    <ChevronLeft size={14} strokeWidth={1.8} />
                    <span>{current?.label ?? placeTitle(place!)}</span>
                  </button>
                )}
                {current ? (
                  <div key={current.key}>
                    {current.onClear && (
                      <div className="flex items-center justify-between gap-2 px-2 py-1 text-xs text-[var(--muted-foreground)]">
                        <span>{`${current.count} ${t("selected")}`}</span>
                        <button
                          type="button"
                          onClick={current.onClear}
                          className="rounded-md px-2 py-1 hover:bg-[var(--muted)]"
                        >
                          {current.resetLabel || t("Reset")}
                        </button>
                      </div>
                    )}
                    {current.reuse && (
                      <div className="px-1.5 py-1">
                        <ResourceReuseControl kind={current.reuse} />
                      </div>
                    )}
                    {typeof current.node === "function" ? current.node(finish) : current.node}
                  </div>
                ) : (
                  rows.map((row) => (
                    <button
                      key={row.key}
                      id={`${id}-${row.key}`}
                      type="button"
                      aria-pressed={row.picked ?? false}
                      data-active={row.key === active?.key || undefined}
                      data-divided={row.divided || undefined}
                      data-phone-only={row.phoneOnly || undefined}
                      onPointerMove={() => row.key !== active?.key && setActiveKey(row.key)}
                      onClick={(event) => row.act(event.currentTarget)}
                      className="dt-resource-row"
                    >
                      <row.icon size={15} strokeWidth={1.6} />
                      <span className="dt-resource-label">{row.label}</span>
                      {row.note && <span className="dt-resource-note">{row.note}</span>}
                      {row.check && <Check size={13} strokeWidth={2} />}
                      {row.opens && <ChevronRight size={13} strokeWidth={1.8} className="dt-resource-more" />}
                    </button>
                  ))
                )}
              </motion.div>
            )}
          </AnimatePresence>,
          document.body,
        )}
    </div>
  );
}
