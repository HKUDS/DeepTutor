"use client";

import {
  forwardRef,
  memo,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useTranslation } from "react-i18next";
import { mentionAt, withoutMention } from "@/lib/composer-mention";
import { shouldSubmitOnEnter } from "@/lib/composer-keyboard";
import { useAutoSizedTextarea } from "@/lib/use-auto-sized-textarea";
import { useImeComposing } from "@/lib/use-ime-composing";
import { ComposerLead, type LeadToken } from "./ComposerLead";

/** The lead strip overhangs by its tokens' own padding; text starts a gap after it. */
const LEAD_BLEED = 6;
const LEAD_GAP = 4;

interface ComposerInputProps {
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  isVisualizeMode: boolean;
  isStreaming?: boolean;
  disabled?: boolean;
  // When true, parent has attachments/references queued and will accept a
  // send even if the text body is empty. Without this, Enter would silently
  // do nothing for an attachment-only message.
  canSendEmpty: boolean;
  onSend: (content: string) => boolean | void | Promise<boolean | void>;
  onInputChange: (content: string) => void;
  onPaste: (e: React.ClipboardEvent) => void;
  /**
   * What is typed after an `@`, or null once the caret is out of it. The
   * composer lists what it finds; the caret stays here.
   */
  onMention?: (query: string | null) => void;
  /** The open list's keys: arrows, Enter, Tab and Escape go there first. */
  mentionKeysRef?: RefObject<((key: string) => boolean) | null>;
  /**
   * Override the default placeholder. When unset, falls back to the
   * main chat ("How can I help you today?") / visualize defaults.
   */
  placeholder?: string;
  /**
   * A line Tab accepts into the empty composer.
   *
   * The mastery study screen offers a question the learner could ask; reading
   * it and then retyping it is exactly the work the offer was meant to save,
   * so Tab takes it. Only while the composer is empty — past the first
   * character the learner is writing their own question, and stealing Tab
   * there would break moving focus out of the box.
   */
  placeholderCompletion?: string;
  /**
   * Minimum textarea height in pixels. The auto-sized hook grows the
   * textarea past this as the user types. Bumped on the empty-state
   * composer so the resting box looks inviting rather than crammed.
   */
  minHeight?: number;
  /**
   * What this message uses — skills and connectors from the tray — written
   * at the start of the text. Backspace at the very start marks the last
   * one, and a second Backspace removes it.
   */
  lead?: LeadToken[];
}

export interface ComposerInputHandle {
  clear: () => void;
  getValue: () => string;
  /** Take the `@…` being typed out of the text: what it found was picked. */
  dropMention: () => void;
  /**
   * Programmatically replace the textarea contents (used by the
   * ``AskUserOptions`` chip click handler — picks an option, prefills
   * the composer, leaves it to the user to edit/send rather than
   * auto-firing the message).
   */
  setValue: (value: string) => void;
}

export const ComposerInput = memo(
  forwardRef<ComposerInputHandle, ComposerInputProps>(function ComposerInput(
    {
      textareaRef,
      disabled = false,
      isVisualizeMode,
      isStreaming = false,
      canSendEmpty,
      onSend,
      onInputChange,
      onPaste,
      onMention,
      mentionKeysRef,
      placeholder,
      placeholderCompletion,
      minHeight = 28,
      lead = [],
    },
    ref,
  ) {
    const { t } = useTranslation();
    const [input, setInput] = useState("");
    const [leadWidth, setLeadWidth] = useState(0);
    const [armed, setArmed] = useState(false);
    const [scrolled, setScrolled] = useState(false);
    // On a phone there is no Tab key to accept the offered follow-up, so the
    // hint keeps the suggestion but drops the desktop-only key instruction.
    const [showTabHint, setShowTabHint] = useState(true);
    useEffect(() => {
      const query = window.matchMedia("(hover: hover) and (pointer: fine)");
      const sync = () => setShowTabHint(query.matches);
      sync();
      query.addEventListener?.("change", sync);
      return () => query.removeEventListener?.("change", sync);
    }, []);
    const indent = lead.length && leadWidth ? leadWidth - LEAD_BLEED + LEAD_GAP : 0;
    // Latest text mirrored into a ref by the change handlers (never updated
    // during render), so the imperative handle keeps its identity across
    // keystrokes.
    const inputRef = useRef("");
    const { isComposingRef, onCompositionStart, onCompositionEnd } =
      useImeComposing();
    // Where the `@` that Escape closed is: it stays closed until left.
    const dismissedRef = useRef<number | null>(null);
    const reportMention = useCallback(
      (value: string, caret: number) => {
        const mention = mentionAt(value, caret);
        if (!mention) dismissedRef.current = null;
        onMention?.(mention && mention.start !== dismissedRef.current ? mention.query : null);
      },
      [onMention],
    );
    // Helper that always updates state and ref together so they can't drift.
    const setInputBoth = useCallback((value: string) => {
      inputRef.current = value;
      setInput(value);
    }, []);

    useImperativeHandle(
      ref,
      () => ({
        clear: () => {
          setInputBoth("");
          onInputChange("");
          reportMention("", 0);
        },
        getValue: () => inputRef.current,
        dropMention: () => {
          const el = textareaRef.current;
          const next = withoutMention(inputRef.current, el?.selectionStart ?? inputRef.current.length);
          if (next.value === inputRef.current) return;
          setInputBoth(next.value);
          onInputChange(next.value);
          requestAnimationFrame(() => el?.setSelectionRange(next.caret, next.caret));
        },
        setValue: (value: string) => {
          const text = value ?? "";
          setInputBoth(text);
          onInputChange(text);
          // Focus + move caret to the end so the user can immediately
          // edit or press Enter to send.
          const el = textareaRef.current;
          if (el) {
            requestAnimationFrame(() => {
              el.focus();
              el.setSelectionRange(text.length, text.length);
            });
          }
        },
      }),
      [setInputBoth, onInputChange, reportMention, textareaRef],
    );

    useAutoSizedTextarea(textareaRef, input, { min: minHeight, max: 200 });

    const handleInputChange = useCallback(
      (e: React.ChangeEvent<HTMLTextAreaElement>) => {
        const value = e.target.value;
        setArmed(false);
        setInputBoth(value);
        onInputChange(value);
        // Half-typed pinyin is not a query yet; the commit below reports it.
        if (!isComposingRef.current) reportMention(value, e.target.selectionStart ?? value.length);
      },
      [setInputBoth, onInputChange, isComposingRef, reportMention],
    );

    const reportCaret = useCallback(
      (el: HTMLTextAreaElement) => reportMention(el.value, el.selectionStart ?? el.value.length),
      [reportMention],
    );

    const doSend = useCallback(async () => {
      if (disabled) return;
      const content = inputRef.current.trim();
      // Allow sending when text is empty but the parent has attachments or
      // references queued (canSendEmpty). This matches the send-button's
      // own enablement logic in ChatComposer (`canSend`).
      if (!content && !canSendEmpty) return;
      // The parent owns draft cleanup for both keyboard and button sends.
      await onSend(content);
    }, [canSendEmpty, disabled, onSend]);

    const handleKeyDown = useCallback(
      (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        // Backspace before the first character reaches back into the lead:
        // once to mark the last token, again to remove it, so holding the
        // key down to clear a draft never takes the skills with it.
        if (lead.length && !isComposingRef.current) {
          const target = e.currentTarget;
          if (e.key === "Backspace" && target.selectionStart === 0 && target.selectionEnd === 0) {
            e.preventDefault();
            if (!e.repeat && armed) {
              lead[lead.length - 1].onRemove();
              setArmed(false);
            } else if (!e.repeat) setArmed(true);
            return;
          }
          if (armed && e.key !== "Shift") setArmed(false);
        }
        if (!isComposingRef.current && !e.shiftKey && mentionKeysRef?.current?.(e.key)) {
          e.preventDefault();
          if (e.key === "Escape") {
            const { value, selectionStart } = e.currentTarget;
            dismissedRef.current = mentionAt(value, selectionStart)?.start ?? null;
          }
          return;
        }
        // Tab takes the offered question — but only into an empty composer, so
        // Tab keeps meaning "leave this box" the moment there is a draft in it.
        if (
          e.key === "Tab" &&
          !e.shiftKey &&
          placeholderCompletion &&
          !inputRef.current.trim()
        ) {
          e.preventDefault();
          setInputBoth(placeholderCompletion);
          onInputChange(placeholderCompletion);
          return;
        }
        if (shouldSubmitOnEnter(e, isComposingRef.current)) {
          e.preventDefault();
          if (!isStreaming && !disabled) void doSend();
        }
      },
      [
        doSend,
        disabled,
        isStreaming,
        mentionKeysRef,
        isComposingRef,
        onInputChange,
        placeholderCompletion,
        setInputBoth,
        lead,
        armed,
      ],
    );

    const basePlaceholder =
      placeholder ??
      (isVisualizeMode
        ? t(
            "Describe the chart, diagram, or animation you want to visualize...",
          )
        : t("How can I help you today?"));
    // The Tab hint used to be a separate pill under the textarea — its own
    // block that appeared and disappeared as the offer came and went,
    // nudging the composer's height around it. Rendered as an overlay over
    // the (now empty) native placeholder instead: same muted tone, same
    // line, no layout of its own. Two spans rather than one concatenated
    // string — a hint long enough to fill the line would otherwise wrap the
    // textarea onto a second line and silently clip the very text that
    // explains how to accept it; the hint span truncates with an ellipsis
    // instead, while "→ Tab to complete" stays pinned and fully visible.
    const showHintOverlay = Boolean(placeholderCompletion) && !input.trim();

    return (
      <div className="dt-composer-input px-4 pt-3.5 pb-2">
        <div className="relative">
          <textarea
            ref={textareaRef}
            // Each message takes the direction of what is typed, so Arabic and
            // Hebrew lines start on the right without a setting.
            dir="auto"
            value={input}
            readOnly={disabled}
            onChange={handleInputChange}
            onKeyDown={handleKeyDown}
            onCompositionStart={onCompositionStart}
            onCompositionEnd={(event) => {
              onCompositionEnd();
              reportCaret(event.currentTarget);
            }}
            onClick={(event) => reportCaret(event.currentTarget)}
            onBlur={() => setArmed(false)}
            onScroll={(event) => setScrolled(event.currentTarget.scrollTop > 0)}
            onPaste={onPaste}
            rows={1}
            // Cap input at 32k chars. A bigger paste (e.g. an entire textbook
            // dumped via Cmd+V) would force a layout reflow on every keystroke
            // and lock the page; the cap is a defensive guard, not a real
            // product limit. Users hit by this cap should be using the
            // attachment path, not the composer body.
            maxLength={32000}
            suppressHydrationWarning
            placeholder={placeholderCompletion ? "" : basePlaceholder}
            // The overlay below replaces the native placeholder visually
            // (so a long hint can truncate instead of wrapping), but an
            // empty placeholder would otherwise leave the field with no
            // accessible name — this restores one that reads the same as
            // what's on screen.
            aria-label={
              placeholderCompletion
                ? showTabHint
                  ? `${placeholderCompletion} — ${t("Tab to complete")}`
                  : placeholderCompletion
                : undefined
            }
            className="w-full resize-none overflow-hidden bg-transparent text-[16px] leading-relaxed text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]"
            style={{
              textIndent: indent || undefined,
              transition: "height 0.15s ease-out, text-indent 0.18s cubic-bezier(0.16, 1, 0.3, 1)",
            }}
          />
          {showHintOverlay ? (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 flex items-start gap-1 overflow-hidden text-[16px] leading-relaxed text-[var(--muted-foreground)]"
              style={{ paddingLeft: indent || undefined }}
            >
              <span className="min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap">
                {placeholderCompletion}
              </span>
              {showTabHint ? (
                <span className="dt-tab-hint shrink-0 whitespace-nowrap">
                  → {t("Tab to complete")}
                </span>
              ) : null}
            </div>
          ) : null}
          {lead.length > 0 && (
            <ComposerLead tokens={lead} armed={armed} hidden={scrolled} onWidth={setLeadWidth} />
          )}
        </div>
      </div>
    );
  }),
);
