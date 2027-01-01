"use client";

import {
  memo,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal, flushSync } from "react-dom";
import { Check, ChevronDown, FileText, Upload, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  minQuizCount,
  quizTypeCounts,
  summarizeQuizConfig,
  QUIZ_COUNT_MAX,
  QUIZ_PAPER_QUESTIONS_MAX,
  QUIZ_TYPE_LABEL_KEYS,
  type DeepQuestionFormConfig,
  type DeepQuestionMode,
} from "@/lib/quiz-types";
import {
  parseCountText,
  quizConfigIssues,
  type QuizConfigIssue,
} from "@/lib/quiz-config-validation";
import { useBlockConfigConfirm } from "@/components/chat/home/config-confirm-gate";
import {
  QUIZ_QUESTION_TYPES,
  type NormalizedQuizQuestionType,
} from "@/lib/quiz-question-type";
import {
  CollapsibleConfigSection,
  Field,
  INPUT_CLS,
} from "@/components/chat/home/composer-field";
import Tooltip from "@/shared/ui/Tooltip";

interface QuizConfigPanelProps {
  value: DeepQuestionFormConfig;
  onChange: (next: DeepQuestionFormConfig) => void;
  uploadedPdf: File | null;
  onUploadPdf: (file: File | null) => void;
  /**
   * Whether the message itself carries a document to mimic. Leave it out when
   * the host cannot tell: a missing paper is then explained but not refused.
   */
  paperAttached?: boolean;
  /**
   * Name of the first PDF on the message, or null when there is none. The
   * server prefers that PDF to the parsed folder; leave it out when the host
   * cannot tell and the panel says nothing about which one wins.
   */
  attachedPdfName?: string | null;
  /**
   * When provided, the panel is wrapped in a `CollapsibleConfigSection`.
   * Omit both to render the bare form inside a parent card that supplies its
   * own header.
   */
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
}

// Per-type accent colors. Used both for the filled segment background and
// for the legend dot. Kept inline so Tailwind's JIT picks each class up —
// do NOT compose at runtime.
const TYPE_ACCENT: Record<
  NormalizedQuizQuestionType,
  { fill: string; dot: string }
> = {
  choice: { fill: "bg-orange-500", dot: "bg-orange-500" },
  multiple_select: { fill: "bg-amber-500", dot: "bg-amber-500" },
  concept: { fill: "bg-emerald-500", dot: "bg-emerald-500" },
  fill_in_blank: { fill: "bg-sky-500", dot: "bg-sky-500" },
  short_answer: { fill: "bg-violet-500", dot: "bg-violet-500" },
  written: { fill: "bg-rose-500", dot: "bg-rose-500" },
  coding: { fill: "bg-slate-500", dot: "bg-slate-500" },
};

function PanelNote({
  id,
  tone,
  children,
}: {
  id: string;
  tone: "error" | "info";
  children: ReactNode;
}) {
  return (
    <p
      id={id}
      role={tone === "error" ? "alert" : undefined}
      className={`w-full text-[11px] ${
        tone === "error"
          ? "text-[var(--destructive)]"
          : "text-[var(--muted-foreground)]"
      }`}
    >
      {children}
    </p>
  );
}

/**
 * A titled field whose content is a button or carries its own label. `Field`
 * is a `<label>`: a click anywhere in it activates the first control inside,
 * which here would remove the paper or reopen the type menu.
 */
function FieldGroup({
  label,
  labelId,
  width,
  children,
}: {
  label: string;
  labelId: string;
  width: string;
  children: ReactNode;
}) {
  return (
    <div
      role="group"
      aria-labelledby={labelId}
      className={`flex min-w-0 flex-col ${width}`}
    >
      <span
        id={labelId}
        className="mb-0.5 text-[10px] font-medium text-[var(--muted-foreground)]/60"
      >
        {label}
      </span>
      {children}
    </div>
  );
}

interface CountFieldProps {
  label: string;
  value: number;
  min: number;
  max: number;
  invalid: boolean;
  describedBy?: string;
  onChange: (next: number) => void;
}

/**
 * A whole-number field that never rewrites what is being typed: "1" on the way
 * to "10" stays "1", and an unusable value stays visible and is reported as
 * such instead of being replaced. It is a text input because number inputs
 * drop the full-width digits an input method produces; the arrow keys step the
 * value as they do in a number input.
 */
function CountField({
  label,
  value,
  min,
  max,
  invalid,
  describedBy,
  onChange,
}: CountFieldProps) {
  const [text, setText] = useState(String(value));
  // The draft holds for as long as it means the current value.
  const shown = parseCountText(text) === value ? text : String(value);
  return (
    <Field label={`${label} (${min}–${max})`} width="w-[84px] shrink-0">
      <input
        type="text"
        inputMode="numeric"
        autoComplete="off"
        role="spinbutton"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-valuetext={shown || undefined}
        aria-invalid={invalid}
        aria-describedby={describedBy}
        value={shown}
        onChange={(e) => {
          setText(e.target.value);
          onChange(parseCountText(e.target.value));
        }}
        onBlur={() => {
          if (!invalid) setText(String(value));
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          const step =
            e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0;
          if (!step) return;
          e.preventDefault();
          const next = Math.min(max, Math.max(min, value + step));
          if (next === value) return;
          setText(String(next));
          onChange(next);
        }}
        className={`${INPUT_CLS} w-full tabular-nums ${
          invalid ? "!border-[var(--destructive)]" : ""
        }`}
      />
    </Field>
  );
}

export default memo(function QuizConfigPanel({
  value,
  onChange,
  uploadedPdf,
  onUploadPdf,
  paperAttached,
  attachedPdfName,
  collapsed,
  onToggleCollapsed,
}: QuizConfigPanelProps) {
  const { t } = useTranslation();
  const fileRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);

  const update = <K extends keyof DeepQuestionFormConfig>(
    key: K,
    val: DeepQuestionFormConfig[K],
  ) => onChange({ ...value, [key]: val });

  // The pressed button goes away with the file, so focus moves to the upload
  // control that takes its place. Done inside the click, so a paper cleared
  // from anywhere else never moves focus.
  const removePdf = () => {
    flushSync(() => onUploadPdf(null));
    fileRef.current?.focus({ preventScroll: true });
  };

  const setMode = (m: DeepQuestionMode) => {
    if (m !== value.mode) update("mode", m);
  };

  const messageId = useId();
  const issues = quizConfigIssues(
    value,
    Boolean(uploadedPdf) || paperAttached === true,
  );
  const issueFor = (field: QuizConfigIssue["field"]) =>
    issues.find((issue) => issue.field === field);
  const countIssue = issueFor("count");
  const maxIssue = issueFor("max");
  const paperIssue = issueFor("paper");
  useBlockConfigConfirm(
    issues.some(
      (issue) => issue.field !== "paper" || paperAttached !== undefined,
    ),
  );
  const describe = (issue: QuizConfigIssue) => {
    if (issue.reason === "missing") {
      return t(
        "Mimic Paper needs a source. Upload a PDF, enter the server folder of a parsed paper, or attach a document to your message.",
      );
    }
    if (issue.reason === "types") {
      return t(
        "{{types}} types selected. Enter at least {{min}} so each type gets a question.",
        { types: value.question_types.length, min: issue.min },
      );
    }
    return t("Enter a whole number from {{min}} to {{max}}.", {
      min: issue.min,
      max: issue.max,
    });
  };

  const hasFolder = Boolean(value.paper_path.trim());
  // Which paper the server will use, in its order. The folder is not named:
  // the text is announced when it changes, and must not follow the typing.
  const describePaper = () => {
    if (uploadedPdf) {
      return attachedPdfName
        ? t(
            "Using {{name}}, chosen here. The PDF attached to your message is not the paper.",
            { name: uploadedPdf.name },
          )
        : t("Using {{name}} as the paper.", { name: uploadedPdf.name });
    }
    if (attachedPdfName) {
      return hasFolder
        ? t(
            "Using {{name}}, attached to your message. The parsed folder is not used while a PDF is attached.",
            { name: attachedPdfName },
          )
        : t("Using {{name}}, attached to your message, as the paper.", {
            name: attachedPdfName,
          });
    }
    if (hasFolder) {
      const mayBeOverridden =
        attachedPdfName === undefined && paperAttached !== false;
      return mayBeOverridden ? "" : t("Using the parsed folder as the paper.");
    }
    if (paperAttached) {
      return t("Using the document attached to your message as the paper.");
    }
    return "";
  };

  const handleTypesChange = (next: NormalizedQuizQuestionType[]) =>
    update("question_types", next);

  const handleCountsChange = (
    next: Partial<Record<NormalizedQuizQuestionType, number>>,
  ) => update("per_type_counts", next);

  const showRatioBar =
    value.mode === "custom" && value.question_types.length >= 2;
  const typeCounts = quizTypeCounts(value);

  const body = (
    <>
      <div className="grid w-full grid-cols-2 gap-1 rounded-lg border border-[var(--border)]/25 p-0.5">
        {(["custom", "mimic"] as const).map((m) => (
          <button
            key={m}
            type="button"
            onClick={() => setMode(m)}
            className={`flex h-[26px] items-center justify-center rounded-md text-[11px] font-medium transition-all ${
              value.mode === m
                ? "bg-[var(--muted)] text-[var(--foreground)] shadow-sm"
                : "text-[var(--muted-foreground)]/50 hover:text-[var(--muted-foreground)]"
            }`}
          >
            {m === "custom" ? t("Custom") : t("Mimic Paper")}
          </button>
        ))}
      </div>

      {value.mode === "custom" ? (
        <div className="space-y-2.5">
          <div className="flex items-end gap-x-2">
            <CountField
              label={t("Count")}
              value={value.num_questions}
              min={minQuizCount(value)}
              max={QUIZ_COUNT_MAX}
              invalid={Boolean(countIssue)}
              describedBy={countIssue ? messageId : undefined}
              onChange={(next) => update("num_questions", next)}
            />

            <Field label={t("Difficulty")} width="flex-1">
              <select
                value={value.difficulty}
                onChange={(e) => update("difficulty", e.target.value)}
                className={`${INPUT_CLS} w-full`}
              >
                <option value="auto">{t("Auto")}</option>
                <option value="easy">{t("Easy")}</option>
                <option value="medium">{t("Medium")}</option>
                <option value="hard">{t("Hard")}</option>
              </select>
            </Field>

            <FieldGroup
              label={t("Type")}
              labelId={`${messageId}-type`}
              width="flex-1"
            >
              <TypeMultiSelect
                labelId={`${messageId}-type`}
                value={value.question_types}
                onChange={handleTypesChange}
              />
            </FieldGroup>
          </div>

          {countIssue && (
            <PanelNote id={messageId} tone="error">
              {describe(countIssue)}
            </PanelNote>
          )}

          {showRatioBar && (
            <div className="rounded-lg border border-[var(--border)]/30 bg-[var(--background)]/40 p-2.5">
              <div className="mb-1.5 flex items-center justify-between text-[10px] font-medium text-[var(--muted-foreground)]/60">
                <span>{t("Type Mix")}</span>
                {countIssue ? null : (
                  <span className="tabular-nums">{value.num_questions}</span>
                )}
              </div>
              {countIssue ? (
                <p className="text-[11px] text-[var(--muted-foreground)]">
                  {t("Enter a valid count to set the type mix.")}
                </p>
              ) : (
                <>
                  <DraggableRatioBar
                    types={value.question_types}
                    counts={typeCounts}
                    total={value.num_questions}
                    onChange={handleCountsChange}
                  />
                  <p className="mt-1.5 text-[10px] text-[var(--muted-foreground)]">
                    {t("Drag a divider, or focus it and press the arrow keys.")}
                  </p>
                </>
              )}
              <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--muted-foreground)]">
                {value.question_types.map((qt) => {
                  const count = typeCounts[qt] ?? "–";
                  return (
                    <span key={qt} className="inline-flex items-center gap-1.5">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${TYPE_ACCENT[qt].dot}`}
                      />
                      <span className="text-[var(--foreground)]">
                        {t(QUIZ_TYPE_LABEL_KEYS[qt])}
                      </span>
                      <span className="font-semibold tabular-nums text-[var(--foreground)]">
                        {count}
                      </span>
                    </span>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
          <FieldGroup
            label={t("Paper")}
            labelId={`${messageId}-paper`}
            width="min-w-[180px] flex-[1.3]"
          >
            {uploadedPdf ? (
              <div className="flex h-[30px] items-center gap-2 rounded-lg border border-[var(--border)]/30 bg-[var(--background)]/50 px-2.5 text-[12px]">
                <FileText
                  size={12}
                  className="shrink-0 text-[var(--primary)]/60"
                />
                <span
                  title={uploadedPdf.name}
                  className="min-w-0 truncate text-[var(--foreground)]"
                >
                  {uploadedPdf.name}
                </span>
                <button
                  type="button"
                  onClick={removePdf}
                  className="-mr-1.5 ml-auto shrink-0 p-1.5 text-[var(--muted-foreground)]/40 transition-colors hover:text-[var(--foreground)]"
                  aria-label={t("Remove PDF")}
                >
                  <X size={11} />
                </button>
              </div>
            ) : (
              <label
                className={`relative flex h-[30px] cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-dashed px-2.5 text-[12px] transition-colors has-[:focus-visible]:border-[var(--primary)] has-[:focus-visible]:text-[var(--foreground)] ${
                  dragOver
                    ? "border-[var(--primary)]/35 text-[var(--primary)]"
                    : "border-[var(--border)]/35 text-[var(--muted-foreground)]/50 hover:border-[var(--border)]/55 hover:text-[var(--foreground)]"
                }`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragOver(false);
                  const f = e.dataTransfer.files[0];
                  if (f?.type === "application/pdf") {
                    onUploadPdf(f);
                    update("paper_path", "");
                  }
                }}
              >
                <Upload size={11} />
                <span>{t("Upload PDF")}</span>
                <input
                  ref={fileRef}
                  type="file"
                  accept=".pdf,application/pdf"
                  aria-describedby={paperIssue ? messageId : undefined}
                  className="sr-only"
                  onChange={(e) => {
                    const f = e.target.files?.[0] ?? null;
                    if (f) {
                      onUploadPdf(f);
                      update("paper_path", "");
                    }
                    e.target.value = "";
                  }}
                />
              </label>
            )}
          </FieldGroup>

          <Field label={t("Parsed Dir")} width="min-w-[120px] flex-1">
            <input
              type="text"
              value={value.paper_path}
              onChange={(e) => {
                onUploadPdf(null);
                update("paper_path", e.target.value);
              }}
              placeholder={t("e.g. 2211asm1")}
              aria-describedby={paperIssue ? messageId : `${messageId}-source`}
              className={`${INPUT_CLS} w-full`}
            />
          </Field>

          <CountField
            label={t("Max")}
            value={value.max_questions}
            min={1}
            max={QUIZ_PAPER_QUESTIONS_MAX}
            invalid={Boolean(maxIssue)}
            describedBy={maxIssue ? `${messageId}-max` : undefined}
            onChange={(next) => update("max_questions", next)}
          />

          {maxIssue && (
            <PanelNote id={`${messageId}-max`} tone="error">
              {describe(maxIssue)}
            </PanelNote>
          )}
          {paperIssue && (
            <PanelNote
              id={messageId}
              tone={paperAttached === undefined ? "info" : "error"}
            >
              {describe(paperIssue)}
            </PanelNote>
          )}
          {/* Always mounted, so a change of paper is announced politely. */}
          <p
            id={`${messageId}-source`}
            role="status"
            className="w-full text-[11px] text-[var(--muted-foreground)] [overflow-wrap:anywhere] empty:sr-only"
          >
            {describePaper()}
          </p>
        </div>
      )}
    </>
  );

  if (collapsed === undefined) {
    return <div className="space-y-2.5 px-3.5 py-2.5">{body}</div>;
  }

  return (
    <CollapsibleConfigSection
      collapsed={collapsed}
      summary={summarizeQuizConfig(value, t)}
      onToggleCollapsed={onToggleCollapsed ?? (() => undefined)}
      bodyClassName="px-3.5 pb-2.5 space-y-2.5"
    >
      {body}
    </CollapsibleConfigSection>
  );
});

// ---------------------------------------------------------------------------
// Type multi-select dropdown
// ---------------------------------------------------------------------------

interface TypeMultiSelectProps {
  /** Id of the field title; the trigger is named by it plus its own summary. */
  labelId: string;
  value: NormalizedQuizQuestionType[];
  onChange: (next: NormalizedQuizQuestionType[]) => void;
}

function TypeMultiSelect({ labelId, value, onChange }: TypeMultiSelectProps) {
  const { t } = useTranslation();
  const summaryId = useId();
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  // Position of the portal-rendered menu. Computed from the trigger's
  // bounding rect — the menu is rendered into document.body via portal
  // so the parent card's ``overflow-hidden`` doesn't clip it.
  // Position of the portal-rendered menu. We anchor the menu to the
  // trigger's **right** edge (so a wider menu grows leftward into the
  // panel rather than off the viewport) and flip the vertical anchor
  // up vs. down based on remaining space.
  const [menuPos, setMenuPos] = useState<{
    rightCss: number;
    triggerWidth: number;
    triggerRightX: number;
    direction: "down" | "up";
    anchorOffset: number;
  } | null>(null);

  const recomputePosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const viewportH = window.innerHeight;
    const viewportW = window.innerWidth;
    const menuMaxH = 260;
    const spacing = 4;
    const spaceBelow = viewportH - rect.bottom - spacing;
    const spaceAbove = rect.top - spacing;
    // Flip up only when there's clearly not enough room below AND there
    // is more room above. Otherwise stay anchored down.
    const direction: "down" | "up" =
      spaceBelow >= menuMaxH || spaceBelow >= spaceAbove ? "down" : "up";
    setMenuPos({
      rightCss: Math.max(0, viewportW - rect.right),
      triggerWidth: rect.width,
      triggerRightX: rect.right,
      direction,
      anchorOffset:
        direction === "down"
          ? rect.bottom + spacing
          : viewportH - rect.top + spacing,
    });
  }, []);

  const closeMenu = useCallback(() => {
    setOpen(false);
    setMenuPos(null);
  }, []);

  const toggleMenu = useCallback(() => {
    if (open) {
      closeMenu();
      return;
    }
    setOpen(true);
  }, [closeMenu, open]);

  // Open/close: when the menu is open, listen for outside clicks
  // (mousedown on something outside both the trigger and the menu) and
  // for viewport changes that would move the trigger relative to the
  // page, so the portal-rendered menu follows.
  useLayoutEffect(() => {
    if (open) recomputePosition();
  }, [open, recomputePosition]);

  useEffect(() => {
    if (!open) return;
    function onPointer(e: MouseEvent) {
      const target = e.target as Node | null;
      if (!target) return;
      if (
        triggerRef.current?.contains(target) ||
        menuRef.current?.contains(target)
      ) {
        return;
      }
      closeMenu();
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") closeMenu();
    }
    function onReflow() {
      recomputePosition();
    }
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onReflow, true);
    window.addEventListener("resize", onReflow);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onReflow, true);
      window.removeEventListener("resize", onReflow);
    };
  }, [closeMenu, open, recomputePosition]);

  const summary = useMemo(() => {
    if (value.length === 0) return t("Auto");
    if (value.length === 1) return t(QUIZ_TYPE_LABEL_KEYS[value[0]]);
    return `${value.length} ${t("types")}`;
  }, [value, t]);

  // Full list of selected types — surfaced through the shared tooltip so
  // the user can see exactly which types are picked when
  // the summary collapses to "N types" (or even just truncates a single
  // long label).
  const triggerTooltip = useMemo(() => {
    if (value.length === 0) return t("Auto");
    return value.map((qt) => t(QUIZ_TYPE_LABEL_KEYS[qt])).join(", ");
  }, [value, t]);

  const toggle = (qt: NormalizedQuizQuestionType | null) => {
    // null = the "Auto" entry — clears the selection.
    if (qt === null) {
      if (value.length === 0) return;
      onChange([]);
      return;
    }
    const has = value.includes(qt);
    onChange(has ? value.filter((x) => x !== qt) : [...value, qt]);
  };

  const menu =
    open && menuPos && typeof document !== "undefined"
      ? createPortal(
          <div
            ref={menuRef}
            style={{
              position: "fixed",
              top:
                menuPos.direction === "down" ? menuPos.anchorOffset : undefined,
              bottom:
                menuPos.direction === "up" ? menuPos.anchorOffset : undefined,
              // Anchor to the trigger's right edge — the menu grows
              // leftward into the panel so long English labels never
              // push it off the viewport.
              right: menuPos.rightCss,
              // Let the menu grow past the (narrow) trigger button so
              // long English labels like "Fill in the Blank" don't get
              // ellipsized. The leftward growth is capped to whatever
              // viewport space exists to the left of the trigger's
              // right edge (minus a small breathing margin).
              minWidth: menuPos.triggerWidth,
              maxWidth: Math.min(
                240,
                Math.max(menuPos.triggerWidth, menuPos.triggerRightX - 8),
              ),
              maxHeight: 260,
              zIndex: 1000,
            }}
            className="overflow-y-auto rounded-lg border border-[var(--border)] bg-[var(--card)] py-1 shadow-lg"
          >
            <DropdownRow
              label={t("Auto")}
              active={value.length === 0}
              onClick={() => toggle(null)}
            />
            <div className="my-1 h-px bg-[var(--border)]/40" />
            {QUIZ_QUESTION_TYPES.map((qt) => (
              <DropdownRow
                key={qt}
                label={t(QUIZ_TYPE_LABEL_KEYS[qt])}
                active={value.includes(qt)}
                dotClass={TYPE_ACCENT[qt].dot}
                onClick={() => toggle(qt)}
              />
            ))}
          </div>,
          document.body,
        )
      : null;

  return (
    <>
      <span className="block w-full [&>span]:w-full">
        <Tooltip label={triggerTooltip} suppressed={open}>
          <button
            ref={triggerRef}
            type="button"
            onClick={toggleMenu}
            aria-expanded={open}
            aria-labelledby={`${labelId} ${summaryId}`}
            className={`${INPUT_CLS} flex w-full items-center justify-between gap-1`}
          >
            <span id={summaryId} className="min-w-0 truncate text-left">
              {summary}
            </span>
            <ChevronDown
              size={12}
              className={`shrink-0 text-[var(--muted-foreground)]/60 transition-transform ${
                open ? "rotate-180" : ""
              }`}
            />
          </button>
        </Tooltip>
      </span>
      {menu}
    </>
  );
}

function DropdownRow({
  label,
  active,
  dotClass,
  onClick,
}: {
  label: string;
  active: boolean;
  dotClass?: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left text-[12px] text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
    >
      <span
        className={`flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-sm border ${
          active
            ? "border-[var(--primary)] bg-[var(--primary)] text-white"
            : "border-[var(--border)] bg-transparent"
        }`}
      >
        {active ? <Check size={9} strokeWidth={3} /> : null}
      </span>
      {dotClass ? (
        <span className={`h-2 w-2 shrink-0 rounded-full ${dotClass}`} />
      ) : null}
      <span className="min-w-0 flex-1 truncate">{label}</span>
    </button>
  );
}

// ---------------------------------------------------------------------------
// Draggable ratio bar
// ---------------------------------------------------------------------------

interface DraggableRatioBarProps {
  types: NormalizedQuizQuestionType[];
  counts: Partial<Record<NormalizedQuizQuestionType, number>>;
  total: number;
  onChange: (next: Partial<Record<NormalizedQuizQuestionType, number>>) => void;
}

function DraggableRatioBar({
  types,
  counts,
  total,
  onChange,
}: DraggableRatioBarProps) {
  const { t } = useTranslation();
  const barRef = useRef<HTMLDivElement>(null);
  // Snapshot of the drag start: which boundary, the pointer x at start,
  // and the counts at start. We compute deltas off the snapshot rather
  // than the live counts so a drag is one atomic gesture.
  const dragRef = useRef<{
    boundaryIdx: number;
    startX: number;
    startCounts: Record<NormalizedQuizQuestionType, number>;
  } | null>(null);

  const safeTotal = Math.max(total, types.length);

  // Cumulative percentage at the right edge of each segment, used to
  // position the drag handles and segment widths.
  const widthsPct = useMemo(
    () => types.map((qt) => ((counts[qt] ?? 0) / safeTotal) * 100),
    [types, counts, safeTotal],
  );
  const cumulativePct = useMemo(() => {
    const out: number[] = [];
    let running = 0;
    for (const w of widthsPct) {
      running += w;
      out.push(running);
    }
    return out;
  }, [widthsPct]);

  const handleBoundaryPointerDown = useCallback(
    (boundaryIdx: number) => (e: React.PointerEvent) => {
      if (!barRef.current) return;
      e.preventDefault();
      e.stopPropagation();
      const handle = e.currentTarget as HTMLElement;
      handle.setPointerCapture(e.pointerId);
      // Lets the arrow keys fine-tune right after a drag.
      handle.focus({ preventScroll: true });
      const snapshot: Record<NormalizedQuizQuestionType, number> = {} as Record<
        NormalizedQuizQuestionType,
        number
      >;
      for (const qt of types) {
        snapshot[qt] = counts[qt] ?? 0;
      }
      dragRef.current = {
        boundaryIdx,
        startX: e.clientX,
        startCounts: snapshot,
      };
    },
    [counts, types],
  );

  // Moves questions between the two types beside a divider; the total and the
  // other types stay as they are, and neither side drops below 1.
  const moveBoundary = useCallback(
    (boundaryIdx: number, leftTarget: number) => {
      const leftType = types[boundaryIdx];
      const rightType = types[boundaryIdx + 1];
      const pair = (counts[leftType] ?? 1) + (counts[rightType] ?? 1);
      const left = Math.min(pair - 1, Math.max(1, leftTarget));
      if (left === counts[leftType]) return;
      onChange({ ...counts, [leftType]: left, [rightType]: pair - left });
    },
    [counts, onChange, types],
  );

  const handlePointerMove = useCallback(
    (e: React.PointerEvent) => {
      const drag = dragRef.current;
      if (!drag || !barRef.current) return;
      const rect = barRef.current.getBoundingClientRect();
      if (rect.width <= 0) return;
      const pxPerUnit = rect.width / safeTotal;
      const rawDelta = e.clientX - drag.startX;
      const deltaUnits = Math.round(rawDelta / pxPerUnit);
      const leftType = types[drag.boundaryIdx];
      moveBoundary(
        drag.boundaryIdx,
        (drag.startCounts[leftType] ?? 1) + deltaUnits,
      );
    },
    [moveBoundary, safeTotal, types],
  );

  const handleKeyDown = (boundaryIdx: number) => (e: React.KeyboardEvent) => {
    // Alt+Arrow and the like belong to the browser.
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const left = counts[types[boundaryIdx]] ?? 1;
    const right = counts[types[boundaryIdx + 1]] ?? 1;
    const target: Record<string, number> = {
      ArrowLeft: left - 1,
      ArrowDown: left - 1,
      ArrowRight: left + 1,
      ArrowUp: left + 1,
      PageDown: left - 5,
      PageUp: left + 5,
      Home: 1,
      End: left + right - 1,
    };
    if (!(e.key in target)) return;
    e.preventDefault();
    moveBoundary(boundaryIdx, target[e.key]);
  };

  const handlePointerUp = useCallback((e: React.PointerEvent) => {
    dragRef.current = null;
    try {
      (e.currentTarget as Element).releasePointerCapture(e.pointerId);
    } catch {
      /* pointer may already be released */
    }
  }, []);

  return (
    <div
      ref={barRef}
      className="relative flex h-9 w-full select-none overflow-hidden rounded-md bg-[var(--muted)]/30"
    >
      {types.map((qt) => {
        const count = counts[qt] ?? 0;
        const widthPct = (count / safeTotal) * 100;
        // Hide the inline count label once the segment is too narrow to
        // fit it cleanly — the legend below the bar still has it.
        const showCount = widthPct >= 12;
        return (
          <div
            key={qt}
            style={{ width: `${widthPct}%` }}
            className={`flex h-full items-center justify-center ${TYPE_ACCENT[qt].fill} text-[12px] font-semibold text-white tabular-nums transition-[width] duration-150`}
          >
            {showCount ? count : null}
          </div>
        );
      })}
      {/* Drag handles for each interior boundary. Wider hit area than
          the visible line so the cursor doesn't fall off easily. */}
      {types.slice(0, -1).map((qt, i) => {
        const leftPct = cumulativePct[i];
        const leftCount = counts[qt] ?? 1;
        const rightCount = counts[types[i + 1]] ?? 1;
        const leftLabel = t(QUIZ_TYPE_LABEL_KEYS[qt]);
        const rightLabel = t(QUIZ_TYPE_LABEL_KEYS[types[i + 1]]);
        return (
          <div
            key={`boundary-${qt}`}
            role="slider"
            tabIndex={0}
            aria-label={t("Adjust {{left}} and {{right}}", {
              left: leftLabel,
              right: rightLabel,
            })}
            aria-valuemin={1}
            aria-valuemax={leftCount + rightCount - 1}
            aria-valuenow={leftCount}
            aria-valuetext={`${leftLabel}: ${leftCount}, ${rightLabel}: ${rightCount}`}
            onKeyDown={handleKeyDown(i)}
            style={{ left: `${leftPct}%` }}
            onPointerDown={handleBoundaryPointerDown(i)}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
            className="group absolute top-0 z-10 flex h-full w-3 -translate-x-1/2 cursor-ew-resize touch-none items-center justify-center outline-none"
          >
            <span className="h-4 w-[3px] rounded-full bg-white/85 shadow-[0_0_0_1px_rgba(0,0,0,0.08)] group-focus-visible:h-7 group-focus-visible:w-[5px] group-focus-visible:bg-white group-focus-visible:shadow-[0_0_0_2px_var(--foreground)]" />
          </div>
        );
      })}
    </div>
  );
}
