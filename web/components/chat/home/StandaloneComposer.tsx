"use client";

/**
 * StandaloneComposer — the main chat composer, wired up for a surface that
 * is not the main chat page.
 *
 * ``ChatComposer`` is deliberately stateless: the chat page owns every one
 * of its ~70 props. That is right for the page, but it means any *other*
 * surface that wants the same composer has to reproduce the whole state
 * pool — attachments, drag-and-drop, paste, the six reference pickers, the
 * KB and LLM lists, the menu click-outside handlers. This component owns
 * that pool once, mounts the pickers, and hands the caller a single
 * ``onSubmit`` carrying everything the user attached.
 *
 * The caller supplies only what is specific to its surface: which
 * capability is active, whether a turn is streaming, and where a send
 * should go.
 */

import { ResourceReuseContext, useResourceReusePolicy } from "./ResourceReuse";
import { retainedKnowledgeBases } from "@/lib/resource-reuse";
import {
  connectedAgents,
  knowledgeBaseIdentity,
  knowledgeBaseRef,
  knowledgeBaseSetHas,
  sameKnowledgeBase,
} from "@/lib/knowledge-helpers";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { MessageSquare } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useCapabilityLabel } from "@/features/ui-layout/tokens";

import ChatComposer from "@/components/chat/home/ChatComposer";
import type { ContextBudget } from "@/components/chat/home/ContextBudgetChip";
import type { ResourceSelection } from "@/features/chat/ChatStateAdapter";
import type { CapabilityDef } from "@/features/capabilities/presentation";
import type { ComposerResourceCatalog } from "@/hooks/useComposerResources";
import type { SelectedHistorySession } from "@/components/chat/HistorySessionPicker";
import type { SelectedQuestionEntry } from "@/components/chat/QuestionBankPicker";
import { useAttachmentLimits } from "@/lib/attachment-limits";
import {
  selectedBooksToPayload,
  type BookReferencePayload,
  type SelectedBookReference,
} from "@/lib/book-references";
import {
  extractBase64FromDataUrl,
  readFileAsDataUrl,
} from "@/lib/file-attachments";
import {
  fileToPendingAttachment,
  selectAttachmentFiles,
  toOutgoingAttachment,
  type PendingAttachment,
} from "@/features/chat/controllers/pending-attachments";
import { readDroppedFiles } from "@/lib/dropped-files";
import { isQuoteAttachment } from "@/lib/quote-attachments";
import {
  listKnowledgeBases,
  type KnowledgeBaseSummary,
} from "@/features/knowledge/api/catalog";
import { listLLMOptions, type LLMOption } from "@/lib/llm-options";
import type { SelectedRecord } from "@/lib/notebook-selection-types";
import type { SpaceMemoryFile } from "@/lib/space-items";
import { getSubagentSettings } from "@/lib/subagents-api";
import type { LLMSelection } from "@/features/chat/model/protocol";
import {
  DEFAULT_QUIZ_CONFIG,
  buildQuizWSConfig,
  type DeepQuestionFormConfig,
} from "@/lib/quiz-types";
import {
  hasPaperAttachment,
  isPdfAttachment,
  quizConfigIssues,
} from "@/lib/quiz-config-validation";
import { currentWorkspaceDraftLocation } from "@/lib/workspace-drafts";
import {
  DEFAULT_VISUALIZE_CONFIG,
  buildVisualizeWSConfig,
  type VisualizeFormConfig,
} from "@/lib/visualize-types";
import {
  buildResearchWSConfig,
  createEmptyResearchConfig,
  validateResearchConfig,
  type DeepResearchFormConfig,
} from "@/lib/research-types";
import { workspaceActionNeedsConfiguration } from "@/lib/workspace-mode";

const NotebookRecordPicker = dynamic(
  () => import("@/components/notebook/NotebookRecordPicker"),
  { ssr: false },
);
const HistorySessionPicker = dynamic(
  () => import("@/components/chat/HistorySessionPicker"),
  { ssr: false },
);
const QuestionBankPicker = dynamic(
  () => import("@/components/chat/QuestionBankPicker"),
  { ssr: false },
);
const PersonaPicker = dynamic(() => import("@/components/chat/PersonaPicker"), {
  ssr: false,
});
const BookReferencePicker = dynamic(
  () => import("@/components/chat/BookReferencePicker"),
  { ssr: false },
);
const CapabilityConfigCard = dynamic(
  () => import("@/components/chat/home/CapabilityConfigCard"),
  { ssr: false },
);
const QuizConfigPanel = dynamic(
  () => import("@/components/quiz/QuizConfigPanel"),
  { ssr: false },
);
const VisualizeConfigPanel = dynamic(
  () => import("@/components/visualize/VisualizeConfigPanel"),
  { ssr: false },
);
const ResearchConfigPanel = dynamic(
  () => import("@/components/research/ResearchConfigPanel"),
  { ssr: false },
);

/** Everything the user attached to this send, already in wire shape. */
export interface StandaloneComposerSubmission {
  content: string;
  /** Configuration for Quiz, Visualize, or Research. */
  config?: Record<string, unknown>;
  attachments: Array<{
    type: string;
    filename?: string;
    base64?: string;
    mime_type?: string;
  }>;
  knowledgeBases: string[];
  notebookReferences: Array<{ notebook_id: string; record_ids: string[] }>;
  historyReferences: string[];
  bookReferences: BookReferencePayload[];
  questionNotebookReferences: number[];
  memoryReferences: SpaceMemoryFile[];
  persona: string | null;
  llmSelection: LLMSelection | null;
  /**
   * How many times DeepTutor may consult the selected agent this turn, or
   * null when no agent is selected. Travels on the submission rather than in
   * `knowledgeBases` because it is a per-turn budget, and the caller is the
   * one that owns the request config it belongs in.
   */
  subagentBudget: number | null;
}

/** Single-entry capability list for surfaces locked to plain chat. */
const CHAT_ONLY_CAPABILITY = {
  value: "",
  label: "Chat",
  description: "Flexible conversation with any tool",
  icon: MessageSquare,
  allowedTools: [],
} satisfies CapabilityDef;

/**
 * What the server will mimic, in its order: the panel's PDF, the first PDF on
 * the message, the parsed folder, then every other readable document. Files
 * are compared by identity, so the same file added again is a new paper.
 */
function mimicPaper(
  config: DeepQuestionFormConfig,
  panelPdf: File | null,
  attachments: ReadonlyArray<PendingAttachment>,
): ReadonlyArray<unknown> {
  if (config.mode !== "mimic") return [];
  const pdf = panelPdf ?? attachments.find(isPdfAttachment);
  if (pdf) return [pdf];
  const folder = config.paper_path.trim();
  if (folder) return [folder];
  return attachments.filter((item) => hasPaperAttachment([item]));
}

interface StandaloneComposerProps {
  /** Route a send. The composer clears its own transient selections after. */
  onSubmit: (submission: StandaloneComposerSubmission) => void;
  onCancelStreaming: () => void;
  isStreaming: boolean;
  /** Drives the composer's empty-state → conversation layout transition. */
  hasMessages: boolean;
  /** The live turn is paused on an ask_user card and needs an answer. */
  awaitingUserReply?: boolean;
  inputPlaceholder?: string;
  /** A line Tab accepts while the composer is empty. See ComposerInput. */
  inputPlaceholderCompletion?: string;
  /** Context shown inside the box above the text. See ChatComposer. */
  inputHeader?: React.ReactNode;
  /**
   * Capability chip contents. Defaults to a locked "Chat" entry — pass a
   * one-entry list to relabel it, or several to make the chip a picker.
   */
  capabilities?: CapabilityDef[];
  activeCapValue?: string;
  onSelectCapability?: (value: string) => void;
  /** Drop the capability chip — for a surface that names its mode elsewhere. */
  showCapabilityChip?: boolean;
  /**
   * Knowledge-base scope and pinned model are session-level state on some
   * surfaces (mastery study) and composer-local on others (quiz follow-up).
   * Passing a value makes that control controlled; omitting it leaves the
   * composer owning it.
   */
  selectedKnowledgeBases?: string[];
  onKnowledgeBasesChange?: (names: string[]) => void;
  llmSelection?: LLMSelection | null;
  onLLMSelectionChange?: (selection: LLMSelection | null) => void;
  /**
   * The persona pinned for this conversation. Session-level like the KB scope
   * above: passing the pair mounts the toolbar's persona chip (and with it the
   * persona selector), omitting it leaves persona as the one-shot the
   * "+" menu offers. `ChatComposer` gates the chip on the setter's presence.
   */
  personaSelection?: string;
  onPersonaSelectionChange?: (persona: string) => void;
  /**
   * Which of the workspace's skills and MCP servers this conversation narrows
   * itself to, and what there is to narrow. Session-level like the persona
   * above: pass the trio and the "+" menu grows the Skills and MCP entries,
   * omit it and the conversation keeps inheriting its workspace untouched.
   * `ChatComposer` needs both halves — it hides an entry whose catalog is
   * empty — which is why a surface that passed neither showed no picker at all
   * while the chat page showed one for the same account (#1534).
   */
  resourceCatalog?: ComposerResourceCatalog;
  resourceSelection?: ResourceSelection;
  onResourceSelectionChange?: (selection: ResourceSelection) => void;
  /** Hide the My Agents reference entry. */
  agentsAvailable?: boolean;
  /** Receives a function that drops text into the textarea (ask_user chips). */
  prefillInputRef?: React.MutableRefObject<((text: string) => void) | null>;
  /** One-shot answers controlled by the surrounding thread. */
  answerDraft?: {
    attachments: PendingAttachment[];
    remove: (index: number) => void;
  };
  /** Attachments handed in from outside (a quoted selection), added once per
   *  ``id`` — the composer then owns them like any it picked itself. */
  seedAttachments?: { id: number; attachments: PendingAttachment[] } | null;
  /**
   * How full the model's context window was at the end of the last measured
   * turn. Omitted, the chip does not render — which is also what happens on a
   * transcript no backend has measured.
   */
  contextBudget?: ContextBudget | null;
  /** At the foot of a narrow pane — see ``ChatComposer``'s ``docked``. */
  docked?: boolean;
  /** Whether to restore/autosave the workspace draft — see ``ChatComposer``'s ``draftPersistence``. */
  draftPersistence?: boolean;
  /** A surface's own control at the far end of the tray (who answers). */
  trayEnd?: React.ReactNode;
  /**
   * Offer the partner controls (ask a partner, convene a group, consult an
   * agent). Off where who answers is already the surface's own choice.
   */
  partnerControls?: boolean;
}

function StandaloneComposerImpl({
  onSubmit,
  onCancelStreaming,
  isStreaming,
  hasMessages,
  awaitingUserReply = false,
  inputPlaceholder,
  inputPlaceholderCompletion,
  inputHeader,
  capabilities,
  activeCapValue,
  onSelectCapability,
  showCapabilityChip = true,
  selectedKnowledgeBases: controlledKnowledgeBases,
  onKnowledgeBasesChange,
  llmSelection: controlledLLMSelection,
  onLLMSelectionChange,
  personaSelection,
  onPersonaSelectionChange,
  resourceCatalog,
  resourceSelection,
  onResourceSelectionChange,
  agentsAvailable = false,
  prefillInputRef,
  seedAttachments = null,
  answerDraft,
  contextBudget = null,
  docked = false,
  draftPersistence = true,
  trayEnd,
  partnerControls = true,
}: StandaloneComposerProps) {
  const { t } = useTranslation();

  // ── Composer DOM refs ─────────────────────────────────────────
  const composerRef = useRef<HTMLDivElement>(null);
  const capMenuRef = useRef<HTMLDivElement>(null);
  const capBtnRef = useRef<HTMLButtonElement>(null);
  const spaceMenuRef = useRef<HTMLDivElement>(null);
  const spaceBtnRef = useRef<HTMLButtonElement>(null);
  const dragCounter = useRef(0);

  // ── Composer local state ──────────────────────────────────────
  const [localAttachments, setAttachments] = useState<PendingAttachment[]>([]);
  // Inline answers belong to the thread. They never enter the reusable file pool.
  const attachments = useMemo(
    () => answerDraft?.attachments.length
      ? [...localAttachments, ...answerDraft.attachments]
      : localAttachments,
    [localAttachments, answerDraft],
  );
  const focusInputRef = useRef<(() => void) | null>(null);
  const [seededId, setSeededId] = useState<number | null>(null);
  if (seedAttachments && seedAttachments.id !== seededId) {
    setSeededId(seedAttachments.id);
    setAttachments((prev) => [...prev, ...seedAttachments.attachments]);
  }
  useEffect(() => {
    if (seededId !== null) focusInputRef.current?.();
  }, [seededId]);
  const attachmentLimits = useAttachmentLimits();
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const attachmentErrorTimer = useRef<ReturnType<typeof setTimeout> | null>(
    null,
  );
  const [dragging, setDragging] = useState(false);
  const [capMenuOpen, setCapMenuOpen] = useState(false);
  const resourceReuse = useResourceReusePolicy("standalone");
  const [spaceMenuOpen, setSpaceMenuOpen] = useState(false);
  const [quizConfig, setQuizConfig] = useState<DeepQuestionFormConfig>({
    ...DEFAULT_QUIZ_CONFIG,
  });
  const [quizPdf, setQuizPdf] = useState<File | null>(null);
  const [visualizeConfig, setVisualizeConfig] = useState<VisualizeFormConfig>({
    ...DEFAULT_VISUALIZE_CONFIG,
  });
  const [researchConfig, setResearchConfig] = useState<DeepResearchFormConfig>(
    createEmptyResearchConfig(),
  );
  const [capabilityConfigConfirmed, setCapabilityConfigConfirmed] =
    useState(false);
  // The mode and paper the learner had in front of them when they confirmed.
  const [confirmedFor, setConfirmedFor] = useState<ReadonlyArray<unknown>>([]);

  const [ownKnowledgeBases, setOwnKnowledgeBases] = useState<string[]>([]);
  const selectedKnowledgeBases = controlledKnowledgeBases ?? ownKnowledgeBases;
  const [selectedBookReferences, setSelectedBookReferences] = useState<
    SelectedBookReference[]
  >([]);
  const [selectedNotebookRecords, setSelectedNotebookRecords] = useState<
    SelectedRecord[]
  >([]);
  const [selectedHistorySessions, setSelectedHistorySessions] = useState<
    SelectedHistorySession[]
  >([]);
  const [selectedQuestionEntries, setSelectedQuestionEntries] = useState<
    SelectedQuestionEntry[]
  >([]);
  const [selectedPersona, setSelectedPersona] = useState<string | null>(null);
  const [selectedMemoryFiles, setSelectedMemoryFiles] = useState<
    SpaceMemoryFile[]
  >([]);

  // ── Picker dialog visibility ──────────────────────────────────
  const [showNotebookPicker, setShowNotebookPicker] = useState(false);
  const [showBookPicker, setShowBookPicker] = useState(false);
  const [showHistoryPicker, setShowHistoryPicker] = useState(false);
  const [showQuestionBankPicker, setShowQuestionBankPicker] = useState(false);
  const [showPersonaPicker, setShowPersonaPicker] = useState(false);
  // Chrome for the toolbar's persona chip. Local even when the value itself is
  // the caller's: whether a dropdown is open is nobody else's business.
  const [personaSelectorOpen, setPersonaSelectorOpen] = useState(false);

  // ── Shared data (KBs + LLMs) ──────────────────────────────────
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseSummary[]>(
    [],
  );
  const [knowledgeBasesState, setKnowledgeBasesState] = useState<
    "idle" | "refreshing" | "cached" | "fresh" | "failed"
  >("idle");
  const knowledgeBasesRequest = useRef(0);
  const knowledgeBasesSettledRequest = useRef(0);
  const mountedRef = useRef(true);
  const [llmOptions, setLLMOptions] = useState<LLMOption[]>([]);
  const [activeLLMDefault, setActiveLLMDefault] = useState<LLMSelection | null>(
    null,
  );
  const [ownLLMSelection, setOwnLLMSelection] = useState<LLMSelection | null>(
    null,
  );
  const llmSelection = controlledLLMSelection ?? ownLLMSelection;
  const [llmOptionsLoading, setLLMOptionsLoading] = useState(true);
  const [llmOptionsError, setLLMOptionsError] = useState(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const refreshKnowledgeBases = useCallback(
    async (options?: { force?: boolean }) => {
      const force = options?.force ?? false;
      const request = ++knowledgeBasesRequest.current;
      setKnowledgeBasesState("refreshing");
      try {
        const list = await listKnowledgeBases({ force });
        if (!mountedRef.current || request !== knowledgeBasesRequest.current) {
          return;
        }
        knowledgeBasesSettledRequest.current = request;
        setKnowledgeBases(list);
        setKnowledgeBasesState(force ? "fresh" : "cached");
      } catch {
        if (!mountedRef.current || request !== knowledgeBasesRequest.current) {
          return;
        }
        knowledgeBasesSettledRequest.current = request;
        setKnowledgeBasesState("failed");
      }
    },
    [],
  );

  useEffect(() => {
    void refreshKnowledgeBases();
  }, [refreshKnowledgeBases]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const refresh = () => {
      void refreshKnowledgeBases({ force: true });
    };
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") refresh();
    };
    window.addEventListener("focus", refresh);
    window.addEventListener("pageshow", refresh);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pageshow", refresh);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [refreshKnowledgeBases]);

  const availableKbNames = useMemo(
    () =>
      new Set(
        knowledgeBases.map((kb) => knowledgeBaseIdentity(knowledgeBaseRef(kb))),
      ),
    [knowledgeBases],
  );

  // Connected subagents arrive as `type: subagent` knowledge bases and travel
  // the same request path, but they are a different question — "who else
  // should DeepTutor ask" rather than "what should it read" — so they get
  // their own chip and never appear in the knowledge picker. The selection
  // holds each agent's KB ref (``account:kb:<name>`` inside a workspace); the
  // chip shows its name.
  const agents = useMemo(() => connectedAgents(knowledgeBases), [knowledgeBases]);
  // A saved selection may spell an agent's base differently from the library
  // row (`account:kb:name` vs `user:kb:name`); compare by identity.
  const agentRefSet = useMemo(
    () => new Set(agents.map((agent) => knowledgeBaseIdentity(agent.ref))),
    [agents],
  );
  const kbOptions = useMemo(
    () => knowledgeBases.filter((kb) => kb.metadata?.type !== "subagent"),
    [knowledgeBases],
  );
  const agentOptions = useMemo(
    () => agents.map(({ name, kind }) => ({ name, kind })),
    [agents],
  );

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      setLLMOptionsLoading(true);
      try {
        const payload = await listLLMOptions();
        if (cancelled) return;
        setLLMOptions(payload.options);
        setActiveLLMDefault(payload.active);
        setLLMOptionsError(false);
      } catch {
        if (cancelled) return;
        setLLMOptionsError(true);
        setLLMOptions([]);
        setActiveLLMDefault(null);
      } finally {
        if (!cancelled) setLLMOptionsLoading(false);
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, []);

  // Default to the server-side active LLM until the user picks one. A
  // controlled surface owns that decision itself.
  useEffect(() => {
    if (controlledLLMSelection !== undefined) return;
    if (ownLLMSelection || !activeLLMDefault) return;
    setOwnLLMSelection(activeLLMDefault);
  }, [activeLLMDefault, controlledLLMSelection, ownLLMSelection]);

  const applyLLMSelection = useCallback(
    (selection: LLMSelection | null) => {
      if (controlledLLMSelection === undefined) setOwnLLMSelection(selection);
      onLLMSelectionChange?.(selection);
    },
    [controlledLLMSelection, onLLMSelectionChange],
  );

  const applyKnowledgeBases = useCallback(
    (names: string[]) => {
      if (controlledKnowledgeBases === undefined) setOwnKnowledgeBases(names);
      onKnowledgeBasesChange?.(names);
    },
    [controlledKnowledgeBases, onKnowledgeBasesChange],
  );

  // A physical KB delete does not cascade into persisted session preferences.
  // Never prune while any catalog refresh is pending or against a non-forced
  // (possibly cached) response: a KB created in another tab/client may be
  // absent from the previous snapshot or this tab's still-valid cache.
  // Revalidate with `{ force: true }` first and prune only once the latest
  // fresh server response settles and confirms the KB is gone; a failed
  // request keeps the existing selection untouched.
  useEffect(() => {
    if (
      knowledgeBasesState === "idle" ||
      knowledgeBasesState === "refreshing" ||
      knowledgeBasesState === "failed" ||
      knowledgeBasesSettledRequest.current !== knowledgeBasesRequest.current
    ) {
      return;
    }
    const pruned = selectedKnowledgeBases.filter((name) =>
      knowledgeBaseSetHas(availableKbNames, name),
    );
    if (pruned.length === selectedKnowledgeBases.length) return;
    if (knowledgeBasesState !== "fresh") {
      void refreshKnowledgeBases({ force: true });
      return;
    }
    applyKnowledgeBases(pruned);
  }, [
    applyKnowledgeBases,
    availableKbNames,
    knowledgeBasesState,
    refreshKnowledgeBases,
    selectedKnowledgeBases,
  ]);

  // Click-outside handlers for menu chrome (cap / space).
  useEffect(() => {
    if (!capMenuOpen && !spaceMenuOpen) return;
    const handler = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (
        capMenuOpen &&
        capMenuRef.current &&
        !capMenuRef.current.contains(target) &&
        capBtnRef.current &&
        !capBtnRef.current.contains(target)
      ) {
        setCapMenuOpen(false);
      }
      if (
        spaceMenuOpen &&
        spaceMenuRef.current &&
        !spaceMenuRef.current.contains(target) &&
        spaceBtnRef.current &&
        !spaceBtnRef.current.contains(target)
      ) {
        setSpaceMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [capMenuOpen, spaceMenuOpen]);

  // ── Attachment helpers ────────────────────────────────────────
  const showAttachmentError = useCallback((message: string) => {
    setAttachmentError(message);
    if (attachmentErrorTimer.current) {
      clearTimeout(attachmentErrorTimer.current);
    }
    attachmentErrorTimer.current = setTimeout(() => {
      setAttachmentError(null);
      attachmentErrorTimer.current = null;
    }, 4000);
  }, []);

  const fileToAttachment = fileToPendingAttachment;

  const filterAndReportFiles = useCallback(
    (files: File[]): File[] => {
      const { accepted, rejected } = selectAttachmentFiles(
        files,
        attachments.reduce((total, item) => total + (item.size ?? 0), 0),
        attachmentLimits,
      );
      if (rejected.length) {
        const first = rejected[0];
        let msg: string;
        if (first.reason === "too_large") {
          msg = t("File too large: {{name}}", { name: first.name });
        } else if (first.reason === "quota") {
          msg = t("Too many files, skipped some");
        } else {
          msg = t("Unsupported file type: {{name}}", { name: first.name });
        }
        showAttachmentError(msg);
      }
      return accepted;
    },
    [attachments, attachmentLimits, showAttachmentError, t],
  );

  const handleAddFiles = useCallback(
    async (files: File[]) => {
      const accepted = filterAndReportFiles(files);
      if (!accepted.length) return;
      const next = await Promise.all(accepted.map(fileToAttachment));
      setAttachments((prev) => [...prev, ...next]);
    },
    [fileToAttachment, filterAndReportFiles],
  );

  const removeAttachment = useCallback((index: number) => {
    if (answerDraft && index >= localAttachments.length) {
      answerDraft.remove(index - localAttachments.length);
      return;
    }
    setAttachments((prev) => prev.filter((_, i) => i !== index));
  }, [answerDraft, localAttachments.length]);

  const handlePaste = useCallback(
    async (event: React.ClipboardEvent) => {
      const items = Array.from(event.clipboardData.items);
      const files = items
        .filter((item) => item.kind === "file")
        .map((item) => item.getAsFile())
        .filter((f): f is File => f !== null);
      const accepted = filterAndReportFiles(files);
      if (!accepted.length) return;
      event.preventDefault();
      const next = await Promise.all(accepted.map(fileToAttachment));
      setAttachments((prev) => [...prev, ...next]);
    },
    [fileToAttachment, filterAndReportFiles],
  );

  // ── Drag-and-drop on the composer surface ─────────────────────
  const handleDragEnter = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounter.current += 1;
    if (e.dataTransfer.types.includes("Files")) setDragging(true);
  }, []);
  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounter.current -= 1;
    if (dragCounter.current <= 0) {
      dragCounter.current = 0;
      setDragging(false);
    }
  }, []);
  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);
  const handleDrop = useCallback(
    async (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      dragCounter.current = 0;
      setDragging(false);
      const { files, unreadable } = await readDroppedFiles(e.dataTransfer);
      if (unreadable.length)
        showAttachmentError(
          t("This folder is empty or too large: {{name}}", {
            name: unreadable[0],
          }),
        );
      await handleAddFiles(files);
    },
    [handleAddFiles, showAttachmentError, t],
  );

  // ── Picker handlers ───────────────────────────────────────────
  // PageIndex-OSS bases are mutually exclusive — the engine answers from one
  // index at a time, so picking a second silently dropped the first.
  const handleToggleKB = useCallback(
    (name: string) => {
      const providerOf = (kbName: string) => {
        const kb = knowledgeBases.find((item) =>
          sameKnowledgeBase(knowledgeBaseRef(item), kbName),
        );
        return (
          (kb?.metadata?.rag_provider as string | undefined) ||
          (kb?.statistics?.rag_provider as string | undefined) ||
          ""
        );
      };
      // The saved selection may hold the same base under another spelling
      // (`account:kb:x` from a topic vs `user:kb:x`/`x` from this library).
      const saved = selectedKnowledgeBases.find((kb) =>
        sameKnowledgeBase(kb, name),
      );
      if (saved !== undefined) {
        applyKnowledgeBases(selectedKnowledgeBases.filter((kb) => kb !== saved));
        return;
      }
      const kept =
        providerOf(name) === "pageindex-oss"
          ? selectedKnowledgeBases.filter(
              (kb) => providerOf(kb) !== "pageindex-oss",
            )
          : selectedKnowledgeBases;
      applyKnowledgeBases([...kept, name]);
    },
    [applyKnowledgeBases, knowledgeBases, selectedKnowledgeBases],
  );

  // The selected agent lives *in* `selectedKnowledgeBases` — one list reaches
  // the backend, and an agent is a member of it — so there is no second piece
  // of state to keep in step. What the pickers see is the split view of it.
  const selectedAgent = useMemo(
    () =>
      agents.find((agent) =>
        selectedKnowledgeBases.some((ref) => sameKnowledgeBase(ref, agent.ref)),
      )?.name ?? null,
    [agents, selectedKnowledgeBases],
  );
  const selectedKbOnly = useMemo(
    () => selectedKnowledgeBases.filter((name) => !knowledgeBaseSetHas(agentRefSet, name)),
    [agentRefSet, selectedKnowledgeBases],
  );
  const handleSelectAgent = useCallback(
    (name: string | null) => {
      // Single-select: drop whichever agent was there, then add the new one.
      const withoutAgents = selectedKnowledgeBases.filter(
        (item) => !knowledgeBaseSetHas(agentRefSet, item),
      );
      const ref = agents.find((agent) => agent.name === name)?.ref ?? name;
      applyKnowledgeBases(ref ? [...withoutAgents, ref] : withoutAgents);
    },
    [agentRefSet, agents, applyKnowledgeBases, selectedKnowledgeBases],
  );
  const handleSelectPartnerGroup = useCallback((id: string | null) => {
    setSelectedPartnerGroup(id);
    if (id) { setSelectedPartner(null); handleSelectAgent(null); }
  }, [handleSelectAgent]);
  const handleSelectPartner = useCallback((id: string | null) => {
    setSelectedPartner(id);
    if (id) { setSelectedPartnerGroup(null); handleSelectAgent(null); }
  }, [handleSelectAgent]);

  // Seeded from the configured default; the chip's stepper overrides it for
  // the next turn. Null until the setting loads, which is also what "no agent
  // selected" looks like — neither case has a budget to send.
  const [subagentBudget, setSubagentBudget] = useState<number | null>(null);
  const [selectedPartner, setSelectedPartner] = useState<string | null>(null);
  const [selectedPartnerGroup, setSelectedPartnerGroup] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void getSubagentSettings()
      .then((settings) => {
        if (!cancelled) setSubagentBudget(settings.consult_budget);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const handleClearPersona = useCallback(() => setSelectedPersona(null), []);
  const handleToggleMemoryFile = useCallback((file: SpaceMemoryFile) => {
    setSelectedMemoryFiles((prev) =>
      prev.includes(file) ? prev.filter((f) => f !== file) : [...prev, file],
    );
  }, []);
  const handleRemoveHistory = useCallback((sessionId: string) => {
    setSelectedHistorySessions((prev) =>
      prev.filter((s) => s.sessionId !== sessionId),
    );
  }, []);
  const handleRemoveBookReference = useCallback((bookId: string) => {
    setSelectedBookReferences((prev) =>
      prev.filter((b) => b.bookId !== bookId),
    );
  }, []);
  const handleRemoveNotebook = useCallback((notebookId: string) => {
    setSelectedNotebookRecords((prev) =>
      prev.filter((r) => r.notebookId !== notebookId),
    );
  }, []);
  const handleRemoveQuestion = useCallback((entryId: number) => {
    setSelectedQuestionEntries((prev) => prev.filter((e) => e.id !== entryId));
  }, []);

  // ── References payloads ───────────────────────────────────────
  const notebookReferencesPayload = useMemo(() => {
    const grouped = new Map<string, string[]>();
    selectedNotebookRecords.forEach((record) => {
      const current = grouped.get(record.notebookId) || [];
      current.push(record.id);
      grouped.set(record.notebookId, current);
    });
    return Array.from(grouped.entries()).map(([notebook_id, record_ids]) => ({
      notebook_id,
      record_ids,
    }));
  }, [selectedNotebookRecords]);

  const notebookReferenceGroups = useMemo(
    () =>
      notebookReferencesPayload.map((ref) => {
        const sample = selectedNotebookRecords.find(
          (r) => r.notebookId === ref.notebook_id,
        );
        return {
          notebookId: ref.notebook_id,
          notebookName: sample?.notebookName ?? ref.notebook_id,
          count: ref.record_ids.length,
        };
      }),
    [notebookReferencesPayload, selectedNotebookRecords],
  );

  const capabilityLabel = useCapabilityLabel();
  const resolvedCapabilities = useMemo(() => {
    const list = capabilities?.length ? capabilities : [CHAT_ONLY_CAPABILITY];
    return list.map((capability) => ({
      ...capability,
      label: capabilityLabel(capability),
      description: t(capability.description),
    }));
  }, [capabilities, capabilityLabel, t]);
  const activeCap =
    resolvedCapabilities.find(
      (capability) => capability.value === activeCapValue,
    ) ?? resolvedCapabilities[0];
  const isQuizMode = activeCap.value === "deep_question";
  const isVisualizeMode = activeCap.value === "visualize";
  const isResearchMode = activeCap.value === "deep_research";
  const capabilityNeedsConfig = workspaceActionNeedsConfiguration(
    activeCap.value,
  );
  const researchValidation = useMemo(
    () => validateResearchConfig(researchConfig),
    [researchConfig],
  );
  const quizPaperAttached = hasPaperAttachment(attachments);
  const confirmable = [
    activeCap.value,
    ...(isQuizMode ? mimicPaper(quizConfig, quizPdf, attachments) : []),
  ];
  // Another paper was never confirmed. Dropping the flag, rather than only
  // comparing, keeps it dropped if the first paper takes its place again.
  const confirmedSomethingElse =
    capabilityConfigConfirmed &&
    (confirmable.length !== confirmedFor.length ||
      confirmable.some((item, index) => item !== confirmedFor[index]));
  if (confirmedSomethingElse) setCapabilityConfigConfirmed(false);
  const confirmConfig = () => {
    setConfirmedFor(confirmable);
    setCapabilityConfigConfirmed(true);
  };
  const configConfirmed =
    capabilityConfigConfirmed &&
    !confirmedSomethingElse &&
    (!isQuizMode ||
      quizConfigIssues(quizConfig, Boolean(quizPdf) || quizPaperAttached)
        .length === 0);

  const selectCapability = useCallback(
    (value: string) => {
      setCapabilityConfigConfirmed(false);
      setCapMenuOpen(false);
      onSelectCapability?.(value);
    },
    [onSelectCapability],
  );

  const handleSend = useCallback(
    async (content: string) => {
      if (isStreaming && !awaitingUserReply) return;
      const hasReferences =
        attachments.length > 0 ||
        selectedBookReferences.length > 0 ||
        selectedNotebookRecords.length > 0 ||
        selectedHistorySessions.length > 0 ||
        selectedQuestionEntries.length > 0 ||
        !!selectedPersona ||
        selectedMemoryFiles.length > 0;
      if (!content.trim() && !hasReferences) return;

      let config: Record<string, unknown> | undefined;
      let outgoingAttachments = attachments.map(toOutgoingAttachment);
      if (isQuizMode) {
        config = buildQuizWSConfig(quizConfig);
        if (quizConfig.mode === "mimic" && quizPdf) {
          const sentFrom = currentWorkspaceDraftLocation();
          const raw = await readFileAsDataUrl(quizPdf);
          // Reading takes a moment, and the host submits to whichever
          // conversation is open by then. Keep the draft instead.
          const now = currentWorkspaceDraftLocation();
          if (
            !mountedRef.current ||
            now.workspaceId !== sentFrom.workspaceId ||
            now.pathname !== sentFrom.pathname
          ) {
            return false;
          }
          // The server mimics the first PDF it finds, so the paper chosen in
          // the form goes ahead of any PDF attached to the message.
          outgoingAttachments = [
            {
              type: "pdf",
              filename: quizPdf.name,
              base64: extractBase64FromDataUrl(raw),
              mime_type: "application/pdf",
            },
            ...outgoingAttachments,
          ];
        }
      } else if (isVisualizeMode) {
        config = buildVisualizeWSConfig(visualizeConfig);
      } else if (isResearchMode) {
        if (!researchValidation.valid) return;
        config = buildResearchWSConfig(researchConfig);
      }

      if (selectedPartner) config = { ...(config ?? {}), consult_partner_id: selectedPartner };
      if (selectedPartnerGroup) config = { ...(config ?? {}), partner_discussion_group_id: selectedPartnerGroup };
      config = { ...(config ?? {}), _resource_reuse: resourceReuse.policy,
        _persistent_knowledge_bases: retainedKnowledgeBases(selectedKnowledgeBases, agentRefSet, resourceReuse.policy) };
      onSubmit({
        content,
        config,
        attachments: outgoingAttachments,
        knowledgeBases: selectedKnowledgeBases,
        notebookReferences: notebookReferencesPayload,
        historyReferences: selectedHistorySessions.map((s) => s.sessionId),
        bookReferences: selectedBooksToPayload(selectedBookReferences),
        questionNotebookReferences: selectedQuestionEntries.map((e) => e.id),
        memoryReferences: [...selectedMemoryFiles],
        persona: selectedPersona,
        llmSelection,
        subagentBudget: selectedAgent ? subagentBudget : null,
      });

      // One-shot references are consumed by the send; the knowledge-base
      // scope is sticky and deliberately survives it.
      if (!resourceReuse.policy.partner) setSelectedPartner(null);
      if (!resourceReuse.policy.partner_group) setSelectedPartnerGroup(null);
      // A quote belongs to the message it was sent with, whatever the policy.
      setAttachments((prev) =>
        resourceReuse.policy.attachments ? prev.filter((a) => !isQuoteAttachment(a)) : [],
      );
      if (!resourceReuse.policy.books) setSelectedBookReferences([]);
      if (!resourceReuse.policy.notebooks) setSelectedNotebookRecords([]);
      if (!resourceReuse.policy.chat_history) setSelectedHistorySessions([]);
      if (!resourceReuse.policy.question_bank) setSelectedQuestionEntries([]);
      if (!resourceReuse.policy.persona) setSelectedPersona(null);
      applyKnowledgeBases(retainedKnowledgeBases(selectedKnowledgeBases, agentRefSet, resourceReuse.policy));
      if (!resourceReuse.policy.memory) setSelectedMemoryFiles([]);
      if (onResourceSelectionChange) {
        const current = resourceSelection ?? { skills: [], mcp: [] };
        onResourceSelectionChange({
          skills: resourceReuse.policy.skills ? current.skills : [],
          mcp: resourceReuse.policy.mcp ? current.mcp : [],
        });
      }
    },
    [
      resourceReuse, applyKnowledgeBases, agentRefSet, onResourceSelectionChange, resourceSelection,
      attachments,
      awaitingUserReply,
      isStreaming,
      isQuizMode,
      isResearchMode,
      isVisualizeMode,
      llmSelection,
      notebookReferencesPayload,
      onSubmit,
      quizConfig,
      quizPdf,
      researchConfig,
      researchValidation.valid,
      selectedAgent,
      selectedBookReferences,
      selectedHistorySessions,
      selectedKnowledgeBases,
      selectedMemoryFiles,
      selectedNotebookRecords,
      selectedPersona,
      selectedQuestionEntries,
      subagentBudget,
      selectedPartnerGroup,
      selectedPartner,
      visualizeConfig,
    ],
  );

  const capabilityConfigSection = capabilityNeedsConfig ? (
    <div className="mx-auto mb-2 w-full max-w-[720px] px-3">
      {isQuizMode ? (
        <CapabilityConfigCard
          capability="deep_question"
          confirmed={configConfirmed}
          canConfirm
          onConfirm={confirmConfig}
        >
          <QuizConfigPanel
            value={quizConfig}
            onChange={(next) => {
              setQuizConfig(next);
              setCapabilityConfigConfirmed(false);
            }}
            uploadedPdf={quizPdf}
            onUploadPdf={(file) => {
              setQuizPdf(file);
              setCapabilityConfigConfirmed(false);
            }}
            paperAttached={quizPaperAttached}
            attachedPdfName={attachments.find(isPdfAttachment)?.filename ?? null}
          />
        </CapabilityConfigCard>
      ) : isVisualizeMode ? (
        <CapabilityConfigCard
          capability="visualize"
          confirmed={configConfirmed}
          canConfirm
          onConfirm={confirmConfig}
        >
          <VisualizeConfigPanel
            value={visualizeConfig}
            onChange={(next) => {
              setVisualizeConfig(next);
              setCapabilityConfigConfirmed(false);
            }}
          />
        </CapabilityConfigCard>
      ) : (
        <CapabilityConfigCard
          capability="deep_research"
          confirmed={configConfirmed}
          canConfirm={researchValidation.valid}
          validationErrors={Object.values(researchValidation.errors)}
          onConfirm={confirmConfig}
        >
          <ResearchConfigPanel
            value={researchConfig}
            errors={researchValidation.errors}
            onChange={(next) => {
              setResearchConfig(next);
              setCapabilityConfigConfirmed(false);
            }}
          />
        </CapabilityConfigCard>
      )}
    </div>
  ) : null;

  return (
    <ResourceReuseContext.Provider value={resourceReuse}>
      {capabilityConfigSection}
      <ChatComposer
        composerRef={composerRef}
        capMenuRef={capMenuRef}
        capBtnRef={capBtnRef}
        spaceMenuRef={spaceMenuRef}
        spaceBtnRef={spaceBtnRef}
        dragCounter={dragCounter}
        dragging={dragging}
        capMenuOpen={capMenuOpen}
        spaceMenuOpen={spaceMenuOpen}
        hasMessages={hasMessages}
        contextBudget={contextBudget ?? null}
        attachments={attachments}
        attachmentError={attachmentError}
        activeCap={activeCap}
        knowledgeBases={kbOptions}
        connectedAgents={agentOptions}
        selectedAgent={selectedPartnerGroup || selectedPartner ? null : selectedAgent}
        onSelectAgent={partnerControls ? (name) => { if (name) { setSelectedPartnerGroup(null); setSelectedPartner(null); } handleSelectAgent(name); } : undefined}
        selectedPartnerGroup={selectedPartnerGroup}
        onSelectPartnerGroup={partnerControls ? handleSelectPartnerGroup : undefined}
        selectedPartner={selectedPartner}
        onSelectPartner={partnerControls ? handleSelectPartner : undefined}
        subagentBudget={subagentBudget}
        onSubagentBudgetChange={setSubagentBudget}
        personaSelection={personaSelection}
        onPersonaSelectionChange={onPersonaSelectionChange}
        resourceCatalog={resourceCatalog}
        resourceSelection={resourceSelection}
        onResourceSelectionChange={onResourceSelectionChange}
        personaSelectorOpen={personaSelectorOpen}
        onPersonaSelectorOpenChange={setPersonaSelectorOpen}
        llmOptions={llmOptions}
        activeLLMDefault={activeLLMDefault}
        llmSelection={llmSelection}
        llmOptionsLoading={llmOptionsLoading}
        llmOptionsError={llmOptionsError}
        selectedBookReferences={selectedBookReferences}
        selectedNotebookRecords={selectedNotebookRecords}
        selectedHistorySessions={selectedHistorySessions}
        selectedAgentSessions={[]}
        selectedQuestionEntries={selectedQuestionEntries}
        notebookReferenceGroups={notebookReferenceGroups}
        selectedPersona={selectedPersona}
        selectedMemoryFiles={selectedMemoryFiles}
        selectedKnowledgeBases={selectedKbOnly}
        isStreaming={isStreaming}
        awaitingUserReply={awaitingUserReply}
        isVisualizeMode={isVisualizeMode}
        capabilityNeedsConfig={capabilityNeedsConfig}
        capabilityConfigConfirmed={configConfirmed}
        onRequestConfigConfirm={() => setCapabilityConfigConfirmed(false)}
        capabilities={resolvedCapabilities}
        onSetCapMenuOpen={setCapMenuOpen}
        onSetSpaceMenuOpen={setSpaceMenuOpen}
        onToggleKB={handleToggleKB}
        onSelectLLM={applyLLMSelection}
        onSelectNotebookPicker={() => setShowNotebookPicker(true)}
        onSelectBookPicker={() => setShowBookPicker(true)}
        onSelectHistoryPicker={() => setShowHistoryPicker(true)}
        agentsAvailable={agentsAvailable}
        onSelectAgentsPicker={() => {}}
        onSelectQuestionBankPicker={() => setShowQuestionBankPicker(true)}
        onSelectPersonaPicker={() => setShowPersonaPicker(true)}
        onClearPersona={handleClearPersona}
        onToggleMemoryFile={handleToggleMemoryFile}
        onSend={handleSend}
        onRemoveAttachment={removeAttachment}
        onRemoveHistory={handleRemoveHistory}
        onRemoveAgent={() => {}}
        onRemoveBookReference={handleRemoveBookReference}
        onRemoveNotebook={handleRemoveNotebook}
        onRemoveQuestion={handleRemoveQuestion}
        onDragEnter={handleDragEnter}
        onDragLeave={handleDragLeave}
        onDragOver={handleDragOver}
        onDrop={handleDrop}
        onPaste={handlePaste}
        onAddFiles={handleAddFiles}
        onSelectCapability={selectCapability}
        showCapabilityChip={showCapabilityChip}
        docked={docked}
        draftPersistence={draftPersistence}
        trayEnd={trayEnd}
        onCancelStreaming={onCancelStreaming}
        prefillInputRef={prefillInputRef}
        focusInputRef={focusInputRef}
        inputPlaceholder={inputPlaceholder}
        inputPlaceholderCompletion={inputPlaceholderCompletion}
        inputHeader={inputHeader}
      />

      <NotebookRecordPicker
        open={showNotebookPicker}
        onClose={() => {
          setShowNotebookPicker(false);
          setSpaceMenuOpen(true);
        }}
        onApply={(records: SelectedRecord[]) => {
          setSelectedNotebookRecords(records);
          setShowNotebookPicker(false);
        }}
      />
      <BookReferencePicker
        open={showBookPicker}
        initialReferences={selectedBookReferences}
        onClose={() => {
          setShowBookPicker(false);
          setSpaceMenuOpen(true);
        }}
        onApply={(refs: SelectedBookReference[]) => {
          setSelectedBookReferences(refs);
          setShowBookPicker(false);
        }}
      />
      <HistorySessionPicker
        open={showHistoryPicker}
        onClose={() => {
          setShowHistoryPicker(false);
          setSpaceMenuOpen(true);
        }}
        onApply={(sessions: SelectedHistorySession[]) => {
          setSelectedHistorySessions(sessions);
          setShowHistoryPicker(false);
        }}
      />
      <QuestionBankPicker
        open={showQuestionBankPicker}
        initialSelected={selectedQuestionEntries}
        onClose={() => {
          setShowQuestionBankPicker(false);
          setSpaceMenuOpen(true);
        }}
        onApply={(entries: SelectedQuestionEntry[]) => {
          setSelectedQuestionEntries(entries);
          setShowQuestionBankPicker(false);
        }}
      />
      <PersonaPicker
        open={showPersonaPicker}
        initialPersona={selectedPersona}
        onClose={() => {
          setShowPersonaPicker(false);
          setSpaceMenuOpen(true);
        }}
        onApply={(persona: string | null) => {
          setSelectedPersona(persona);
          setShowPersonaPicker(false);
        }}
      />
    </ResourceReuseContext.Provider>
  );
}

const StandaloneComposer = memo(StandaloneComposerImpl);
export default StandaloneComposer;
export type { StandaloneComposerProps };
