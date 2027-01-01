"use client";

import dynamic from "next/dynamic";
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import {
  currentWorkspaceDraftLocation,
  saveWorkspaceDraft,
  readWorkspaceDraft,
  type WorkspaceDraft,
  type WorkspaceDraftLocation,
} from "@/lib/workspace-drafts";
import {
  ArrowUp,
  BookMarked,
  BookOpen,
  Bot,
  Bookmark,
  BookText,
  Brain,
  CalendarDays,
  Camera,
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Database,
  History,
  Loader2,
  MessageSquare,
  Mic,
  Paperclip,
  PencilRuler,
  PenLine,
  Plug,
  Route,
  Sparkles,
  Square,
  UserRound,
  Users,
  Wand2,
  X,
} from "lucide-react";
import { CHAT_ATTACHMENT_ACCEPT } from "@/lib/doc-attachments";
import { useTranslation } from "react-i18next";

import type { SelectedHistorySession } from "@/components/chat/HistorySessionPicker";
import type { SelectedQuestionEntry } from "@/components/chat/QuestionBankPicker";
import type { SelectedRecord } from "@/lib/notebook-selection-types";
import type { LLMSelection } from "@/features/chat/model/protocol";
import { sameLLMSelection, type LLMOption } from "@/lib/llm-options";
import { effectiveReasoningEffort } from "@/lib/reasoning-effort";
import type { SpaceMemoryFile } from "@/lib/space-items";
import { countSelectedBookPages, type SelectedBookReference } from "@/lib/book-references";
import type { SelectedReadingReference } from "@/lib/reading-references";
import { usePartnerRoster } from "@/hooks/usePartnerRoster";
import { usePartnerGroups } from "@/hooks/usePartnerGroups";
import ContextBudgetChip from "./ContextBudgetChip";
import { createBudgetDraft, estimateAttachments, type ContextBudget } from "@/features/chat/model/context-budget";
import type { ContextBranch } from "@/features/chat/transport/context-summary";
import ComposerResources, {
  type ComposerResourceItem,
} from "./ComposerResources";
import KnowledgeSelector from "./KnowledgeSelector";
import ModelSelector from "./ModelSelector";
import styles from "./ChatComposer.module.css";
import { ComposerTray, type TrayCreate, type TrayMode } from "./ComposerTray";
import { PartnerLinkList, type AnswerModeProps, type PartnerLinkProps } from "./AnswerModeMenu";
import { ConnectorList, SkillList } from "./ComposerExtensions";
import type { LeadToken } from "./ComposerLead";
import { modeIcon } from "./ComposerIcons";
import type { ComposerResourceCatalog } from "@/hooks/useComposerResources";
import type { ResourceSelection } from "@/features/chat/ChatStateAdapter";
import { CREATE_KINDS, isCreationKind } from "@/lib/creations";

import { useTaskBoard } from "@/lib/task-board-store";
import { sessionTaskLinks } from "@/lib/task-board-api";

const MasterySnapshots = dynamic(() => import("./SnapshotPickers").then((mod) => mod.MasterySnapshots), { ssr: false });
const NoteSnapshots = dynamic(() => import("./SnapshotPickers").then((mod) => mod.NoteSnapshots), { ssr: false });
const ScheduleSnapshots = dynamic(() => import("./SnapshotPickers").then((mod) => mod.ScheduleSnapshots), { ssr: false });
const TaskLinkSelector = dynamic(
  () => import("@/components/tasks/TaskLinkSelector"),
  { ssr: false },
);

import type { ContextTreeItem } from "./ContextReferenceTree";
import SelectedResources from "./SelectedResources";
import ComposerKnowledgeChip from "./ComposerKnowledgeChip";
import { knowledgeBaseRef, sameKnowledgeBase } from "@/lib/knowledge-helpers";
import { ComposerInput, type ComposerInputHandle } from "./ComposerInput";
import { useVoiceRecorder } from "@/hooks/useVoiceRecorder";
import {
  ROUTING_MODE_ORDER,
  supportsBackgroundCapability,
  type CapabilityDef,
} from "@/features/capabilities/presentation";
import AttachmentProcessingStatus from "./AttachmentProcessingStatus";
import { QuotedPassage } from "./QuotedPassage";
import { isQuoteAttachment, quoteText } from "@/lib/quote-attachments";
import {
  answerSnippet,
  isAnswerAttachment,
  readAnswerAttachment,
} from "@/features/chat/inline-answers/answer-attachment";
import {
  answerAnchorId,
  questionAnchorId,
  scrollToAnchor,
} from "@/features/chat/inline-answers/context";
import type { AttachmentProcessingItem } from "@/features/chat/selectors/attachment-processing";
import Tooltip from "@/shared/ui/Tooltip";
import { useCapabilityLabel, useComposerArrangement } from "@/features/ui-layout/tokens";
import { useAuthStatus } from "@/hooks/useAuthStatus";
import { navVisibleUnderPolicy } from "@/components/sidebar/nav-entries";
import { usePageCustomization } from "@/context/PageCustomizationContext";

interface PendingAttachment {
  type: string;
  filename: string;
  base64?: string;
  previewUrl?: string;
  size?: number;
  mimeType?: string;
  text?: string;
}

interface KnowledgeBase {
  name: string;
}

/** One row in the capability picker — shared by the built-in list and the
 *  "More" flyout so both render identically. */
function CapMenuItem({
  cap,
  selected,
  onSelect,
}: {
  cap: CapabilityDef;
  selected: boolean;
  onSelect: (value: string) => void;
}) {
  const { t } = useTranslation();
  const capabilityLabel = useCapabilityLabel();

  const Icon = cap.icon;
  return (
    <button
      type="button"
      onClick={() => onSelect(cap.value)}
      className={`flex w-full items-center gap-2.5 px-3 py-1.5 text-left transition-colors active:bg-[var(--muted)]/70 ${
        selected ? "bg-[var(--primary)]/[0.06]" : "hover:bg-[var(--muted)]/45"
      }`}
    >
      <Icon
        size={15}
        strokeWidth={1.7}
        className={`shrink-0 ${selected ? "text-[var(--primary)]" : "text-[var(--muted-foreground)]"}`}
      />
      <div className="min-w-0 flex-1">
        <div className="truncate text-[12.5px] font-medium leading-snug text-[var(--foreground)]">
          {capabilityLabel(cap)}
        </div>
        <div className="truncate text-[11px] leading-snug text-[var(--muted-foreground)]">
          {t(cap.description)}
        </div>
      </div>
      {selected && (
        <Check
          size={14}
          strokeWidth={2}
          className="shrink-0 text-[var(--primary)]"
        />
      )}
    </button>
  );
}

/**
 * The composer's primary action is a single control that spans the whole
 * turn — send, working, stop — rather than two buttons that swap places at
 * the moment of the click. These are its four states; only the skin changes.
 */
type SendState = "idle" | "blocked" | "ready" | "streaming";

/**
 * `idle` keeps a legible glyph on a hairline ring instead of fading the whole
 * button down: a translucent arrow on an equally translucent fill left the
 * arrow invisible in every theme. Readiness is carried by colour (neutral →
 * primary), not by opacity.
 *
 * Translucency goes through `color-mix` rather than Tailwind's `/NN` opacity
 * modifier. Tailwind 3 can only apply that modifier to colours it can split
 * into channels, so `bg-[var(--primary)]/90` — where the variable holds a hex
 * literal — compiles to nothing at all. `hover:ring-[5px]` and the lift carry
 * the hover state here; the fill deliberately doesn't shift, which also keeps
 * it from having to mix in a direction that reads right on all four themes.
 */
const SEND_STATE_CLASS: Record<SendState, string> = {
  idle: "cursor-default text-[var(--muted-foreground)] ring-1 ring-inset ring-[var(--border)]",
  // The glyph goes to `--foreground`, not `--primary-foreground`: this fill is
  // a wash of `--muted-foreground` and therefore sits near the background, so
  // only the foreground colour is guaranteed to read against it on all four
  // themes. (Inherited as `--primary-foreground`, which was white on pale grey
  // — invisible — but never showed because the old `/30` compiled to nothing.)
  blocked:
    "bg-[color-mix(in_srgb,var(--muted-foreground)_30%,transparent)] text-[var(--foreground)] hover:bg-[color-mix(in_srgb,var(--muted-foreground)_45%,transparent)]",
  ready:
    "bg-[var(--primary)] text-[var(--primary-foreground)] ring-[3px] ring-[color-mix(in_srgb,var(--primary)_18%,transparent)] hover:-translate-y-px hover:ring-[5px]",
  streaming: "bg-[var(--primary)] text-[var(--primary-foreground)]",
};

export default memo(function ChatComposer({
  taskSessionId,
  draftTaskIds = [],
  onDraftTaskIdsChange,
  onTasksLinked,
  composerRef,
  capMenuRef,
  capBtnRef,
  spaceMenuRef,
  spaceBtnRef,
  dragCounter,
  dragging,
  capMenuOpen,
  workspaceId = "",
  spaceMenuOpen,
  hasMessages,
  conversationShell = false,
  attachments,
  attachmentError,
  attachmentProcessing = [],
  activeCap,
  knowledgeBases,
  connectedAgents = [],
  selectedPartner = null,
  onSelectPartner,
  selectedPartnerGroup = null,
  onSelectPartnerGroup,
  answerBy = null,
  onAnswerByChange,
  selectedAgent = null,
  onSelectAgent,
  subagentBudget = null,
  onSubagentBudgetChange,
  llmOptions,
  activeLLMDefault,
  llmSelection,
  llmOptionsLoading,
  llmOptionsError,
  onRefreshLLMOptions,
  contextBudget = null,
  previewDraftBudget = false,
  contextBranch,
  selectedNotebookRecords,
  selectedBookReferences,
  selectedReadingReferences = [],
  selectedHistorySessions,
  selectedAgentSessions,
  selectedQuestionEntries,
  notebookReferenceGroups,
  selectedPersona,
  selectedMemoryFiles,
  selectedKnowledgeBases,
  isStreaming,
  awaitingUserReply = false,
  isVisualizeMode,
  capabilityNeedsConfig,
  capabilityConfigConfirmed,
  onRequestConfigConfirm,
  capabilities: allCapabilities,
  customizable = false,
  onSetCapMenuOpen,
  onSetSpaceMenuOpen,
  onToggleKB,
  onSelectLLM,
  onSelectNotebookPicker,
  onSelectBookPicker,
  onSelectReadingPicker,
  onSelectHistoryPicker,
  onSelectAgentsPicker,
  onSelectQuestionBankPicker,
  onSelectPersonaPicker,
  onClearPersona,
  personaSelection,
  onPersonaSelectionChange,
  personaSelectorOpen,
  onPersonaSelectorOpenChange,
  replyLanguageOverride,
  replyLanguageOptions,
  replyLanguageDefaultLabel,
  replyLanguageDisabled,
  onReplyLanguageChange,
  resourceCatalog,
  resourceSelection,
  onResourceSelectionChange,
  createTarget = null,
  onCreateTargetChange,
  agentsAvailable = true,
  onToggleMemoryFile,
  onSend,
  onRemoveAttachment,
  onPreviewAttachment,
  onRemoveHistory,
  onRemoveAgent,
  onRemoveBookReference,
  onRemoveReadingReference,
  onRemoveNotebook,
  onRemoveQuestion,
  onDragEnter,
  onDragLeave,
  onDragOver,
  onDrop,
  onPaste,
  onAddFiles,
  onSelectCapability,
  onCancelStreaming,
  prefillInputRef,
  focusInputRef,
  queueWhileStreaming = false,
  inputDisabled = false,
  inputFooter,
  inputPlaceholder,
  inputPlaceholderCompletion,
  inputHeader,
  showCapabilityChip = true,
  docked = false,
  draftPersistence = true,
  trayEnd,
  modelSelectorInTray = false,
  autoRouteEnabled = false,
  onAutoRouteChange,
  onRunInBackground,
  backgroundActiveCount = 0,
  backgroundLimit = 3,
}: {
  taskSessionId?: string | null;
  draftTaskIds?: string[];
  onDraftTaskIdsChange?: (ids: string[]) => void;
  onTasksLinked?: () => void;
  composerRef: RefObject<HTMLDivElement | null>;
  capMenuRef: RefObject<HTMLDivElement | null>;
  capBtnRef: RefObject<HTMLButtonElement | null>;
  spaceMenuRef: RefObject<HTMLDivElement | null>;
  spaceBtnRef: RefObject<HTMLButtonElement | null>;
  dragCounter: RefObject<number>;
  dragging: boolean;
  capMenuOpen: boolean;
  /* The conversation's workspace, for task links. Choosing it is the
     shell's job (the sidebar and the location chip), not the composer's. */
  workspaceId?: string;
  spaceMenuOpen: boolean;
  hasMessages: boolean;
  /**
   * A session URL owns the composer geometry from the first paint, even while
   * the transcript is still loading. Without this the composer starts at the
   * home width (768) and widens/moves once messages arrive.
   */
  conversationShell?: boolean;
  attachments: PendingAttachment[];
  attachmentError: string | null;
  attachmentProcessing?: AttachmentProcessingItem[];
  activeCap: CapabilityDef;
  knowledgeBases: KnowledgeBase[];
  /** Connected local subagents (Claude Code / Codex) selectable for this turn. */
  connectedAgents?: { name: string; kind?: string }[];
  /** The connected agent selected for this turn, if any (single-select). */
  selectedPartner?: string | null;
  onSelectPartner?: (id: string | null) => void;
  selectedPartnerGroup?: string | null;
  onSelectPartnerGroup?: (id: string | null) => void;
  /** Who answers instead of DeepTutor: `partner:<id>`, `subagent:<name>`, or null. */
  answerBy?: string | null;
  onAnswerByChange?: (value: string | null) => void;
  selectedAgent?: string | null;
  onSelectAgent?: (name: string | null) => void;
  /** Max times DeepTutor may consult the selected agent this turn. */
  subagentBudget?: number | null;
  onSubagentBudgetChange?: (budget: number) => void;
  llmOptions: LLMOption[];
  activeLLMDefault: LLMSelection | null;
  llmSelection: LLMSelection | null;
  llmOptionsLoading: boolean;
  llmOptionsError: boolean;
  onRefreshLLMOptions?: () => void;
  /** The last measured request, if one is available for this branch. */
  contextBudget?: ContextBudget | null;
  /** Only main chat opts into a draft-only preview before the first result. */
  previewDraftBudget?: boolean;
  contextBranch?: ContextBranch;
  selectedNotebookRecords: SelectedRecord[];
  selectedBookReferences: SelectedBookReference[];
  selectedReadingReferences?: SelectedReadingReference[];
  selectedHistorySessions: SelectedHistorySession[];
  selectedAgentSessions: SelectedHistorySession[];
  selectedQuestionEntries: SelectedQuestionEntry[];
  notebookReferenceGroups: Array<{
    notebookId: string;
    notebookName: string;
    count: number;
  }>;
  selectedPersona: string | null;
  selectedMemoryFiles: SpaceMemoryFile[];
  selectedKnowledgeBases: string[];
  isStreaming: boolean;
  /** The live turn is paused on an ask_user card and needs an answer. */
  awaitingUserReply?: boolean;
  isVisualizeMode: boolean;
  /**
   * True when the active capability (e.g. Quiz / Visualize / Research)
   * requires explicit configuration before sending. When true, `canSend`
   * is gated on `capabilityConfigConfirmed`.
   */
  capabilityNeedsConfig: boolean;
  capabilityConfigConfirmed: boolean;
  /**
   * Called when the user clicks the send button while config is required
   * but not yet confirmed. The page uses this to surface the config card
   * (open the Activity panel, scroll to it, etc.).
   */
  onRequestConfigConfirm: () => void;
  capabilities: CapabilityDef[];
  customizable?: boolean;
  onSetCapMenuOpen: (open: boolean | ((prev: boolean) => boolean)) => void;
  onSetSpaceMenuOpen: (open: boolean | ((prev: boolean) => boolean)) => void;
  onToggleKB: (name: string) => void;
  onSelectLLM: (selection: LLMSelection | null) => void;
  onSelectNotebookPicker: () => void;
  onSelectBookPicker: () => void;
  onSelectReadingPicker?: () => void;
  onSelectHistoryPicker: () => void;
  onSelectAgentsPicker: () => void;
  onSelectQuestionBankPicker: () => void;
  onSelectPersonaPicker: () => void;
  onClearPersona: () => void;
  /**
   * Session-persona wiring (main chat only). When `onPersonaSelectionChange`
   * is provided, the tray's answer list offers response styles. The quiz
   * follow-up surface omits these and keeps its per-turn persona picker flow.
   */
  personaSelection?: string;
  onPersonaSelectionChange?: (persona: string) => void;
  personaSelectorOpen?: boolean;
  onPersonaSelectorOpenChange?: (open: boolean) => void;
  /** Main chat's session-level reply language, chosen under Preferences. */
  replyLanguageOverride?: string | null;
  replyLanguageOptions?: readonly { value: string; label: string }[];
  replyLanguageDefaultLabel?: string;
  replyLanguageDisabled?: boolean;
  onReplyLanguageChange?: (value: string) => void;
  /**
   * Skill / MCP narrowing for this conversation. Supplied together: the
   * catalog is what may be picked (already clipped to what the workspace
   * allows) and the selection is what was picked, where empty means the
   * conversation inherits everything. Surfaces without a rail omit all three
   * and keep inheriting, exactly as before the pickers existed.
   */
  resourceCatalog?: ComposerResourceCatalog;
  resourceSelection?: ResourceSelection;
  onResourceSelectionChange?: (selection: ResourceSelection) => void;
  /** Create mode: the artifact kind this conversation is authoring, or null.
   *  Rendered (and its tray entry shown) only when a parent supplies both. */
  createTarget?: string | null;
  onCreateTargetChange?: (value: string | null) => void;
  /** Hide the My Agents reference entry (e.g. the quiz follow-up surface). */
  agentsAvailable?: boolean;
  onToggleMemoryFile: (file: SpaceMemoryFile) => void;
  /** Return false to refuse a submission without losing its draft. */
  onSend: (content: string) => void | boolean | Promise<unknown>;
  onRemoveAttachment: (index: number) => void;
  onPreviewAttachment?: (index: number) => void;
  onRemoveHistory: (sessionId: string) => void;
  onRemoveAgent: (sessionId: string) => void;
  onRemoveBookReference: (bookId: string) => void;
  onRemoveReadingReference?: (materialId: string) => void;
  onRemoveNotebook: (notebookId: string) => void;
  onRemoveQuestion: (entryId: number) => void;
  onDragEnter: (event: React.DragEvent) => void;
  onDragLeave: (event: React.DragEvent) => void;
  onDragOver: (event: React.DragEvent) => void;
  onDrop: (event: React.DragEvent) => void;
  onPaste: (event: React.ClipboardEvent) => void;
  onAddFiles: (files: File[]) => void;
  onSelectCapability: (value: string) => void;
  onCancelStreaming: () => void;
  /**
   * Optional ref the composer writes its ``prefillInput`` function into
   * once mounted, so the message-list side (specifically
   * ``AskUserOptions`` chips) can drop a string into the textarea
   * without owning the composer's imperative handle directly.
   */
  prefillInputRef?: React.MutableRefObject<((text: string) => void) | null>;
  /** Receives a function that puts the caret in the textarea. */
  focusInputRef?: React.MutableRefObject<(() => void) | null>;
  /** Let a message be sent while a turn runs; the surface queues it. */
  queueWhileStreaming?: boolean;
  /** Block admission while the target session is loading or failed to load. */
  inputDisabled?: boolean;
  /** Shown just above the input, under any attachments (the queue). */
  inputFooter?: ReactNode;
  /** Override the composer placeholder (e.g. quiz follow-up). */
  inputPlaceholder?: string;
  /** A line Tab accepts while the composer is empty. See ComposerInput. */
  inputPlaceholderCompletion?: string;
  /**
   * Surface-owned context shown inside the box, above the text — the reading
   * companion's quoted passage. Inside rather than above, so it reads as part
   * of the message being written instead of a card floating over it.
   */
  inputHeader?: ReactNode;
  /**
   * Hide the capability chip. A surface that only ever runs one capability
   * — and names it in its own chrome — gains nothing from a picker that
   * cannot pick anything.
   */
  showCapabilityChip?: boolean;
  /**
   * The composer sits at the foot of a narrow pane (a side chat) rather than
   * in the middle of an empty page: it stays one line tall from the start and
   * its lists always open upward, into the pane, never off its bottom edge.
   */
  docked?: boolean;
  /**
   * Whether the composer reads and writes the workspace's IndexedDB draft for
   * the current pathname. A route that hosts successive conversations under
   * one pathname (the mastery new-session route) turns this off: a draft left
   * on that pathname from an earlier, unrelated draft would otherwise be
   * restored into every new session opened there.
   */
  draftPersistence?: boolean;
  /** A surface's own control at the far end of the tray (who answers). */
  trayEnd?: ReactNode;
  /** Move the model and reasoning pickers into the tray bar. */
  modelSelectorInTray?: boolean;
  /** Conversation Auto toggle. Ordinary sends still omit auto_route. */
  autoRouteEnabled?: boolean;
  onAutoRouteChange?: (enabled: boolean) => void;
  /** Explicit learner action that starts a hidden background child session. */
  onRunInBackground?: (content: string) => void;
  backgroundActiveCount?: number;
  backgroundLimit?: number;
}) {
  const { t } = useTranslation();
  // A session surface owns the wide composer from its first paint; the home
  // screen keeps the narrower, centred one until the conversation starts.
  const conversationLayout = hasMessages || conversationShell;
  const capabilityLabel = useCapabilityLabel();
  const { learningPolicy } = useAuthStatus();
  const { value: pageCustomization } = usePageCustomization();
  const controls = customizable ? pageCustomization.chat.controls : undefined;
  const capabilities = customizable ? allCapabilities.filter(cap => !pageCustomization.chat.hidden_modes.includes(cap.value)) : allCapabilities;
  // Where the mode is picked is layout copy: in the tray, written at the start
  // of the message, or from a chip in the toolbar (classic).
  const arrangement = useComposerArrangement();
  const modeInTray = arrangement.modeInTray && showCapabilityChip;
  const homeComposer = !conversationLayout && !docked;
  const mergedModeMenu =
    Boolean(onAutoRouteChange) && showCapabilityChip && !modeInTray;
  const canSelectPartner = Boolean(onSelectPartner || onAnswerByChange);
  const canSelectGroup = Boolean(onSelectPartnerGroup);
  const {
    partners,
    loading: partnersLoading,
    error: partnerLoadError,
  } = usePartnerRoster(canSelectPartner);
  const partnerName = partners.find(partner => partner.partner_id === selectedPartner)?.name || selectedPartner;
  const {
    groups: partnerGroups,
    loading: groupsLoading,
    error: groupLoadError,
  } = usePartnerGroups(canSelectGroup);
  const partnerGroupName = partnerGroups.find(group => group.group_id === selectedPartnerGroup)?.name || selectedPartnerGroup;

  const CapIcon = activeCap.icon;

  const [hasContent, setHasContent] = useState(false);
  const [budgetDraft] = useState(createBudgetDraft);
  const [requestedResourceKey, setRequestedResourceKey] = useState<string | undefined>(undefined);
  const [focusRingArmed, setFocusRingArmed] = useState(false);
  const [moreCapsOpen, setMoreCapsOpen] = useState(false);
  const [lastCapMenuOpen, setLastCapMenuOpen] = useState(capMenuOpen);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const restoreFocusOnReturnRef = useRef(false);
  const inputHandleRef = useRef<ComposerInputHandle>(null);
  // Typing an @ opens the + panel's own list, filtered by what follows it.
  const [mention, setMention] = useState<string | null>(null);
  const mentioningRef = useRef(false);
  const mentionKeysRef = useRef<((key: string) => boolean) | null>(null);
  const handleMention = useCallback(
    (query: string | null) => {
      if (query === null && !mentioningRef.current) return;
      mentioningRef.current = query !== null;
      setMention(query);
      setRequestedResourceKey(undefined);
      onSetSpaceMenuOpen(query !== null);
    },
    [onSetSpaceMenuOpen],
  );
  const leaveMention = useCallback(() => {
    mentioningRef.current = false;
    setMention(null);
    inputHandleRef.current?.dropMention();
  }, []);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);
  const draftAttachmentsRef = useRef(attachments);
  const addDraftFilesRef = useRef(onAddFiles);
  useEffect(() => {
    draftAttachmentsRef.current = attachments;
  }, [attachments]);
  useEffect(() => {
    addDraftFilesRef.current = onAddFiles;
  }, [onAddFiles]);
  const restoredDraftRef = useRef(false);
  const restoreFailedRef = useRef(false);
  const draftSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const draftDirtyRef = useRef(false);
  const draftRevisionRef = useRef(0);
  const draftLocationRef = useRef<WorkspaceDraftLocation | null>(null);
  const draftTextRef = useRef("");
  const interactedBeforeRestoreRef = useRef(false);
  const restoreBaseRef = useRef<WorkspaceDraft | undefined | null>(null);
  const suppressDraftSaveRef = useRef(false);

  const draftWritesRef = useRef<Promise<void>>(Promise.resolve());
  const enqueueDraftWrite = useCallback((write: () => Promise<void>) => {
    const pending = draftWritesRef.current.catch(() => {}).then(write);
    draftWritesRef.current = pending;
    return pending;
  }, []);

  const collectDraft = useCallback(
    (): WorkspaceDraft => ({
      // Keep the last value in a ref: the imperative handle may already be
      // detached when the unmount cleanup runs.
      text: draftTextRef.current,
      attachments: draftAttachmentsRef.current.map(
        ({ filename, base64, mimeType }) => ({ filename, base64, mimeType }),
      ),
    }),
    [],
  );

  const cancelDraftSave = useCallback(() => {
    if (draftSaveTimerRef.current) {
      clearTimeout(draftSaveTimerRef.current);
      draftSaveTimerRef.current = null;
    }
    draftDirtyRef.current = false;
  }, []);

  const saveDraftInBackground = useCallback(async () => {
    if (!draftPersistence || !draftDirtyRef.current) return;
    const location = draftLocationRef.current;
    if (!location) return;
    const draft = collectDraft();
    draftDirtyRef.current = false;
    try {
      await enqueueDraftWrite(async () => {
      if (restoreFailedRef.current) {
        // The stored draft never reached the composer; merge instead of
        // overwriting it with only what was typed after the failure.
        if (restoreBaseRef.current === null) {
          restoreBaseRef.current = await readWorkspaceDraft(
            location.workspaceId,
            location.pathname,
          );
        }
        const base = restoreBaseRef.current;
        await saveWorkspaceDraft(
          {
            text: [base?.text, draft.text].filter(Boolean).join("\n"),
            attachments: [...(base?.attachments ?? []), ...draft.attachments],
          },
          location.workspaceId,
          location.pathname,
        );
      } else {
        await saveWorkspaceDraft(draft, location.workspaceId, location.pathname);
      }
      });
    } catch (error) {
      draftDirtyRef.current = true;
      console.warn("[ChatComposer] workspace draft autosave failed", error);
    }
  }, [collectDraft, draftPersistence, enqueueDraftWrite]);

  const scheduleDraftSave = useCallback(() => {
    if (!draftPersistence) return;
    if (!restoredDraftRef.current && !restoreFailedRef.current) return;
    draftDirtyRef.current = true;
    if (draftSaveTimerRef.current) clearTimeout(draftSaveTimerRef.current);
    draftSaveTimerRef.current = setTimeout(() => {
      draftSaveTimerRef.current = null;
      void saveDraftInBackground();
    }, 500);
  }, [draftPersistence, saveDraftInBackground]);
  useEffect(() => {
    if (!draftPersistence) return;
    let alive = true;
    const location = currentWorkspaceDraftLocation();
    draftLocationRef.current = location;
    const restore = readWorkspaceDraft(location.workspaceId, location.pathname);
    if (!restoredDraftRef.current) {
      void restore
        .then((draft) => {
          if (!alive || restoredDraftRef.current) return;
          restoredDraftRef.current = true;
          if (!draft) {
            if (interactedBeforeRestoreRef.current) scheduleDraftSave();
            return;
          }
          const current = inputHandleRef.current?.getValue() || "";
          const restoredText = current ? `${draft.text}\n${current}` : draft.text;
          draftTextRef.current = restoredText;
          // Restoring is not user input; don't queue a save that would write
          // the draft straight back to storage.
          suppressDraftSaveRef.current = true;
          inputHandleRef.current?.setValue(restoredText);
          queueMicrotask(() => {
            suppressDraftSaveRef.current = false;
          });
          if (interactedBeforeRestoreRef.current) scheduleDraftSave();
          const files = draft.attachments
            .filter((item) => item.base64)
            .map((item) => {
              const bytes = Uint8Array.from(atob(item.base64!), (char) =>
                char.charCodeAt(0),
              );
              return new File([bytes], item.filename, {
                type: item.mimeType || "application/octet-stream",
              });
            });
          if (files.length) addDraftFilesRef.current(files);
        })
        .catch((error) => {
          if (!alive) return;
          restoreFailedRef.current = true;
          console.warn(
            "[ChatComposer] workspace draft restore failed; keeping the stored draft untouched",
            error,
          );
        });
    }
    // The stored draft never made it into the composer, so saving the composer
    // as-is could clobber it. Skip when nothing new was typed; otherwise merge
    // the new input on top of the stored draft. If even the re-read fails,
    // reject the switch (as on main) instead of losing the new input.
    const saveAfterFailedRestore = () => {
      restoreFailedRef.current = true;
      const draft = collectDraft();
      if (!draft.text && !draft.attachments.length) return Promise.resolve();
      const merge = (stored?: WorkspaceDraft) =>
        saveWorkspaceDraft({
          text: [stored?.text, draft.text].filter(Boolean).join("\n"),
          attachments: [...(stored?.attachments ?? []), ...draft.attachments],
        }, location.workspaceId, location.pathname);
      // Re-read only once per mount so a retried switch merges the original
      // stored draft instead of re-appending the composer to itself. Autosave
      // shares the same cache: it may already have written base + typed text.
      if (restoreBaseRef.current !== null) return merge(restoreBaseRef.current);
      return readWorkspaceDraft(location.workspaceId, location.pathname).then((stored) => {
        restoreBaseRef.current = stored ?? { text: "", attachments: [] };
        return merge(restoreBaseRef.current);
      });
    };
    const save = (event: Event) => {
      (event as CustomEvent<Promise<void>[]>).detail.push(
        enqueueDraftWrite(async () => {
          // The switch (and any draft transfer before navigation) must wait
          // for older autosaves, including their asynchronous identity reads.
          await restore.catch(() => { restoreFailedRef.current = true; });
          const revision = draftRevisionRef.current;
          if (restoreFailedRef.current) {
            await saveAfterFailedRestore();
          } else {
            await saveWorkspaceDraft(collectDraft(), location.workspaceId, location.pathname);
          }
          // A successful switch already persisted this revision. Do not let
          // unmount restore a source draft that beforeNavigate just moved.
          // If the user typed while the save ran, keep that newer input dirty.
          if (draftRevisionRef.current === revision) cancelDraftSave();
        }),
      );
    };
    window.addEventListener("deeptutor:before-workspace-switch", save);
    return () => {
      alive = false;
      window.removeEventListener("deeptutor:before-workspace-switch", save);
      if (draftSaveTimerRef.current) {
        clearTimeout(draftSaveTimerRef.current);
        draftSaveTimerRef.current = null;
      }
      if (!draftDirtyRef.current) return;
      if (restoredDraftRef.current || restoreFailedRef.current) {
        void saveDraftInBackground();
        return;
      }
      // The composer unmounted before the stored draft arrived. Merge it with
      // whatever was typed so neither side is lost.
      void enqueueDraftWrite(async () => {
        let draft: WorkspaceDraft | undefined;
        try {
          draft = await restore;
        } catch {
          if (draftDirtyRef.current) await saveAfterFailedRestore();
          return;
        }
        if (!draftDirtyRef.current) return;
        const current = collectDraft();
        await saveWorkspaceDraft({
          text: [draft?.text, current.text].filter(Boolean).join("\n"),
          attachments: [...(draft?.attachments ?? []), ...current.attachments],
        }, location.workspaceId, location.pathname);
      }).catch((error) => {
        console.warn("[ChatComposer] could not preserve draft after unmount", error);
      });
    };
  }, [cancelDraftSave, collectDraft, draftPersistence, enqueueDraftWrite, saveDraftInBackground, scheduleDraftSave]);

  // Attachments are part of the same draft. Their signature is a cheap way to
  // react to add/remove without re-saving on every parent render.
  const attachmentSignature = attachments
    .map((item) => `${item.filename}:${item.base64?.length ?? 0}:${item.mimeType ?? ""}`)
    .join("|");
  const attachmentsInitializedRef = useRef(false);
  useEffect(() => {
    if (!attachmentsInitializedRef.current) {
      attachmentsInitializedRef.current = true;
      return;
    }
    if (!draftPersistence || suppressDraftSaveRef.current) return;
    draftRevisionRef.current += 1;
    if (!restoredDraftRef.current && !restoreFailedRef.current) {
      interactedBeforeRestoreRef.current = true;
      draftDirtyRef.current = true;
      return;
    }
    draftLocationRef.current = currentWorkspaceDraftLocation();
    scheduleDraftSave();
  }, [attachmentSignature, draftPersistence, scheduleDraftSave]);
  if (lastCapMenuOpen !== capMenuOpen) {
    setLastCapMenuOpen(capMenuOpen);
    if (!capMenuOpen) setMoreCapsOpen(false);
  }

  useEffect(() => {
    if (!prefillInputRef) return;
    prefillInputRef.current = (text: string) => {
      inputHandleRef.current?.setValue(text);
    };
    return () => {
      if (prefillInputRef) prefillInputRef.current = null;
    };
  }, [prefillInputRef]);

  // Microphone → speech-to-text. Appends the transcript to whatever is already
  // in the composer so a dictated phrase can be combined with typed text.
  const handleTranscript = useCallback((text: string) => {
    const current = inputHandleRef.current?.getValue() || "";
    const next = current.trim() ? `${current.trimEnd()} ${text}` : text;
    inputHandleRef.current?.setValue(next);
  }, []);
  const recorder = useVoiceRecorder(handleTranscript);

  const handlePickFiles = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleFileInputChange = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const picked = Array.from(event.target.files ?? []);
      if (picked.length) onAddFiles(picked);
      // Reset so picking the same file twice still triggers `change`.
      event.target.value = "";
    },
    [onAddFiles],
  );

  const focusTextarea = useCallback(() => {
    requestAnimationFrame(() => textareaRef.current?.focus());
  }, []);

  useEffect(() => {
    if (!focusInputRef) return;
    focusInputRef.current = focusTextarea;
    return () => {
      focusInputRef.current = null;
    };
  }, [focusInputRef, focusTextarea]);

  useEffect(() => {
    const rememberFocus = () => {
      restoreFocusOnReturnRef.current =
        document.activeElement === textareaRef.current;
    };
    const restoreFocus = () => {
      if (
        restoreFocusOnReturnRef.current &&
        document.visibilityState === "visible"
      ) {
        focusTextarea();
      }
    };

    window.addEventListener("blur", rememberFocus);
    window.addEventListener("focus", restoreFocus);
    document.addEventListener("visibilitychange", restoreFocus);
    return () => {
      window.removeEventListener("blur", rememberFocus);
      window.removeEventListener("focus", restoreFocus);
      document.removeEventListener("visibilitychange", restoreFocus);
    };
  }, [focusTextarea]);

  useEffect(() => {
    if (!conversationLayout) focusTextarea();
  }, [conversationLayout, focusTextarea]);

  // The ring is for keyboard navigation. A click or autofocus already shows
  // the caret, and browsers report :focus-visible for text inputs either way.
  useEffect(() => {
    const arm = () => setFocusRingArmed(true);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Tab") arm();
    };
    window.addEventListener("keydown", onKeyDown, true);
    const disarm = () => setFocusRingArmed(false);
    window.addEventListener("pointerdown", disarm, true);
    return () => {
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("pointerdown", disarm, true);
    };
  }, []);

  const handleSelectCapability = useCallback(
    (value: string) => {
      setMoreCapsOpen(false);
      onSelectCapability(value);
    },
    [onSelectCapability, setMoreCapsOpen],
  );

  // The model backing the effort selector: the conversation's selection,
  // falling back to the account default exactly like ModelSelector renders.
  const effortModelOption = useMemo(
    () =>
      llmOptions.find((option) =>
        sameLLMSelection(option, llmSelection ?? activeLLMDefault),
      ) ?? null,
    [llmOptions, llmSelection, activeLLMDefault],
  );

  // Switching models drops any reasoning-effort override: the new model may
  // not support the stored level, and #641's contract is that only values
  // the selected model supports are sent.
  const handleSelectLLM = useCallback(
    (selection: LLMSelection | null) => {
      onSelectLLM(
        selection
          ? { profile_id: selection.profile_id, model_id: selection.model_id }
          : null,
      );
    },
    [onSelectLLM],
  );

  const handleSelectReasoningEffort = useCallback(
    (effort: string | null) => {
      const base = llmSelection ?? activeLLMDefault;
      if (!base) return;
      onSelectLLM(
        effort
          ? {
              profile_id: base.profile_id,
              model_id: base.model_id,
              reasoning_effort: effort,
            }
          : { profile_id: base.profile_id, model_id: base.model_id },
      );
    },
    [llmSelection, activeLLMDefault, onSelectLLM],
  );

  const handleSelectModelReasoning = useCallback(
    (selection: LLMSelection, effort: string | null) => {
      onSelectLLM(
        effort
          ? {
              profile_id: selection.profile_id,
              model_id: selection.model_id,
              reasoning_effort: effort,
            }
          : {
              profile_id: selection.profile_id,
              model_id: selection.model_id,
            },
      );
    },
    [onSelectLLM],
  );

  // A persisted override the selected model no longer supports (#641 —
  // e.g. a saved `xhigh` after the catalog restricts the model to
  // low/high) is dropped from the conversation's selection once the model
  // options are loaded, reusing the selector's own onChange persist path.
  // While the option is still unresolved (loading, or the catalog no
  // longer lists the profile) nothing is cleared, so a legit value
  // survives startup; the send path instead omits an override it cannot
  // validate.
  useEffect(() => {
    const override = llmSelection?.reasoning_effort;
    if (!override || !effortModelOption) return;
    if (effectiveReasoningEffort(effortModelOption, override)) return;
    handleSelectReasoningEffort(null);
  }, [llmSelection, effortModelOption, handleSelectReasoningEffort]);

  // Functional-update form keeps `handleInputChange` identity stable across
  // every keystroke (no `hasContent` in deps), so the memoized ComposerInput
  // doesn't get re-rendered just because we observed a content-empty toggle.
  const handleInputChange = useCallback((val: string) => {
    draftTextRef.current = val;
    budgetDraft.update(val);
    const next = !!val.trim();
    setHasContent((prev) => (prev === next ? prev : next));
    if (!draftPersistence || suppressDraftSaveRef.current) return;
    draftRevisionRef.current += 1;
    if (!restoredDraftRef.current && !restoreFailedRef.current) {
      interactedBeforeRestoreRef.current = true;
      draftDirtyRef.current = true;
      return;
    }
    draftLocationRef.current = currentWorkspaceDraftLocation();
    scheduleDraftSave();
  }, [budgetDraft, draftPersistence, scheduleDraftSave]);

  const doSend = useCallback(
    async (content: string) => {
      // Keyboard and button submissions share the same admission checks.
      // A refused submission must leave the draft in the input.
      if (inputDisabled) return false;
      // A surface that queues accepts a message mid-turn.
      if (isStreaming && !awaitingUserReply && !queueWhileStreaming) return false;
      if (capabilityNeedsConfig && !capabilityConfigConfirmed) {
        onRequestConfigConfirm();
        return false;
      }
      const submittedText = draftTextRef.current;
      const submittedLocation = draftLocationRef.current;
      if ((await onSend(content)) === false) return false;
      // A slow admission must never clear the next draft or a new workspace.
      if (
        draftTextRef.current !== submittedText ||
        draftLocationRef.current?.workspaceId !== submittedLocation?.workspaceId ||
        draftLocationRef.current?.pathname !== submittedLocation?.pathname
      ) return true;
      if (draftPersistence && restoredDraftRef.current && !restoreFailedRef.current) {
        const location = draftLocationRef.current ?? currentWorkspaceDraftLocation();
        void enqueueDraftWrite(() => saveWorkspaceDraft(
          { text: "", attachments: [] },
          location.workspaceId,
          location.pathname,
        )).catch(() => {});
      }
      setHasContent(false);
      // Suppress the draft save that the clear below would otherwise queue:
      // the message is sent, so there is nothing left to restore.
      suppressDraftSaveRef.current = true;
      inputHandleRef.current?.clear();
      draftTextRef.current = "";
      queueMicrotask(() => {
        suppressDraftSaveRef.current = false;
      });
      cancelDraftSave();
      // Sending can move focus to the button or rerender the empty-state
      // composer into the conversation layout. Restore it after that update
      // so the user can keep typing, including after switching back to the tab.
      focusTextarea();
      return true;
    },
    [awaitingUserReply, capabilityConfigConfirmed, capabilityNeedsConfig,
      cancelDraftSave, draftPersistence, enqueueDraftWrite, focusTextarea, isStreaming, onRequestConfigConfirm, onSend,
      inputDisabled, queueWhileStreaming],
  );

  const { board: taskBoard } = useTaskBoard();
  const linkedTaskIds = taskSessionId
    ? sessionTaskLinks(taskBoard, taskSessionId, workspaceId ?? "")?.task_ids ?? []
    : draftTaskIds;
  const taskPanelPending = useRef(false);
  useEffect(() => {
    // Let users finish selecting tasks before the viewer changes the layout.
    if (taskPanelPending.current && !spaceMenuOpen && !personaSelectorOpen) {
      taskPanelPending.current = false;
      onTasksLinked?.();
    }
  }, [spaceMenuOpen, personaSelectorOpen, onTasksLinked]);

  const hasReferences =
    !!linkedTaskIds.length ||
    !!attachments.length ||
    !!selectedBookReferences.length ||
    !!selectedReadingReferences.length ||
    !!selectedNotebookRecords.length ||
    !!selectedHistorySessions.length ||
    !!selectedAgentSessions.length ||
    !!selectedQuestionEntries.length ||
    !!selectedPersona ||
    !!selectedMemoryFiles.length;

  // `capabilityNeedsConfig && !capabilityConfigConfirmed` blocks send so the
  // user has to click *Confirm* in the right-side Activity panel first.
  // Clicking the send button while in this state surfaces the config card
  // (via `onRequestConfigConfirm`) instead of silently doing nothing.
  const isConfigBlocked = capabilityNeedsConfig && !capabilityConfigConfirmed;
  const hasIntent = hasContent || hasReferences;
  // A turn paused on a question is technically still streaming, but the only
  // thing that can move it forward is the user's answer. Locking the composer
  // there made the interactive card the ONLY way to answer — and left the
  // learner with no way out at all if the card failed to render.
  // Where the surface can hold messages for a running turn, a message typed
  // mid-turn is sent (queued) and Stop moves to a button of its own.
  const queuing = Boolean(queueWhileStreaming) && isStreaming && !awaitingUserReply;
  const streamingBlocksSend = isStreaming && !awaitingUserReply && !(queuing && hasIntent);
  const canSend =
    hasIntent && !streamingBlocksSend && !isConfigBlocked && !inputDisabled;

  // `blocked` only exists once there is intent: without it the button stays
  // `idle` so an empty composer doesn't present a live send affordance. That
  // makes intent — not `canSend` — the thing that decides interactivity, so
  // the `blocked` state can stay clickable and surface the config card.
  const sendState: SendState = streamingBlocksSend
    ? "streaming"
    : !hasIntent || inputDisabled
      ? "idle"
      : isConfigBlocked
        ? "blocked"
        : "ready";

  // One selection summary for files, references, and conversation resources.
  const contextTreeItems: ContextTreeItem[] = [
    // Quotes are drawn as passages above the input, not listed as files.
    ...attachments.flatMap((file, index): ContextTreeItem[] => isQuoteAttachment(file) || isAnswerAttachment(file) ? [] : [{key:`file-${index}`, icon:Paperclip, kind:t("Attach files"),label:file.filename,thumbnailUrl:file.type === "image" ? file.previewUrl : undefined,onClick:()=>onPreviewAttachment?.(index),onRemove:()=>onRemoveAttachment(index)}]),
    ...selectedKnowledgeBases.map((id): ContextTreeItem => ({key:`kb-${id}`,icon:Database,kind:t("Knowledge"),label:knowledgeBases.find(kb=>sameKnowledgeBase(knowledgeBaseRef(kb),id))?.name || id,onRemove:()=>onToggleKB(id)})),
    ...selectedBookReferences.map((book): ContextTreeItem => ({
      key: `book-${book.bookId}`,
      icon: BookOpen,
      kind: t("Book"),
      label: `${book.bookTitle} (${countSelectedBookPages([book])})`,
      onRemove: () => onRemoveBookReference(book.bookId),
    })),
    ...selectedReadingReferences.map((material): ContextTreeItem => ({
      key: `reading-${material.materialId}-r${material.revision}`,
      icon: BookMarked,
      kind: t("Reading"),
      label: `${material.materialTitle} (${material.units.length})`,
      onRemove: onRemoveReadingReference
        ? () => onRemoveReadingReference(material.materialId)
        : undefined,
    })),
    ...notebookReferenceGroups.map((group): ContextTreeItem => ({
      key: `nb-${group.notebookId}`,
      icon: BookOpen,
      kind: t("Notebook"),
      label: `${group.notebookName} (${group.count})`,
      onRemove: () => onRemoveNotebook(group.notebookId),
    })),
    ...selectedHistorySessions.map((session): ContextTreeItem => ({
      key: `hist-${session.sessionId}`,
      icon: MessageSquare,
      kind: t("Chat History"),
      label: session.title,
      onRemove: () => onRemoveHistory(session.sessionId),
    })),
    ...selectedAgentSessions.map((session): ContextTreeItem => ({
      key: `agent-${session.sessionId}`,
      icon: Bot,
      kind: t("My Agents"),
      label: session.title,
      onRemove: () => onRemoveAgent(session.sessionId),
    })),
    ...selectedQuestionEntries.map((entry): ContextTreeItem => ({
      key: `q-${entry.id}`,
      icon: ClipboardList,
      kind: t("Question Bank"),
      label: entry.question,
      onRemove: () => onRemoveQuestion(entry.id),
    })),
    ...(selectedPersona
      ? [
          {
            key: "persona",
            icon: UserRound,
            kind: t("Persona"),
            label: selectedPersona,
            onRemove: onClearPersona,
          } satisfies ContextTreeItem,
        ]
      : []),
    ...selectedMemoryFiles.map((file): ContextTreeItem => ({
      key: `mem-${file}`,
      icon: Brain,
      kind: t("Memory"),
      label: file === "summary" ? t("Summary") : t("Profile"),
      onRemove: () => onToggleMemoryFile(file),
    })),
  ];

  const selectedKnowledgeNames = selectedKnowledgeBases.map(
    (id) => knowledgeBases.find((kb) => sameKnowledgeBase(knowledgeBaseRef(kb), id))?.name || id,
  );
  // The selected knowledge bases live beside the Resources trigger now, so
  // they no longer consume a row above the textarea.
  const contextChips = contextTreeItems.filter((item) => !item.key.startsWith("kb-"));
  // The mode, skills and connectors from the tray open the message itself
  // instead of joining the attachments: they say how to answer, not what to
  // read. The mode goes first, the way a command would.
  const modeToken: LeadToken[] =
    modeInTray && activeCap.value
      ? [
          {
            key: `mode:${activeCap.value}`,
            icon: modeIcon(activeCap),
            kind: t("Mode"),
            label: capabilityLabel(activeCap),
            onRemove: () => handleSelectCapability(""),
          },
        ]
      : [];
  const trayMode: TrayMode | undefined = modeInTray
    ? {
        capabilities,
        value: activeCap.value,
        onChange: handleSelectCapability,
        autoRouteEnabled,
        onAutoRouteChange,
      }
    : undefined;
  // Creating works on the plain chat loop, so picking a kind leaves the mode;
  // picking a mode leaves create in the parent's handler.
  const trayCreate: TrayCreate | undefined = onCreateTargetChange && {
    value: createTarget,
    onChange: (kind) => {
      if (kind && activeCap.value) handleSelectCapability("");
      onCreateTargetChange(kind);
    },
  };
  const createKindDef = isCreationKind(createTarget) ? CREATE_KINDS[createTarget] : null;
  const createToken: LeadToken[] =
    onCreateTargetChange && createKindDef
      ? [
          {
            key: `create:${createKindDef.kind}`,
            icon: PencilRuler,
            kind: t("Create"),
            prefix: t("Create"),
            label: t(createKindDef.labelKey),
            onRemove: () => onCreateTargetChange(null),
          },
        ]
      : [];
  const leadTokens: LeadToken[] = [
    ...createToken,
    ...modeToken,
    ...(resourceSelection && onResourceSelectionChange
      ? [
          ...resourceSelection.skills.map((id): LeadToken => ({
            key: `skill:${id}`,
            icon: Wand2,
            kind: t("Skills"),
            label: resourceCatalog?.skills.find((option) => option.id === id)?.name || id,
            onRemove: () =>
              onResourceSelectionChange({
                ...resourceSelection,
                skills: resourceSelection.skills.filter((value) => value !== id),
              }),
          })),
          ...resourceSelection.mcp.map((id): LeadToken => ({
            key: `mcp:${id}`,
            icon: Plug,
            kind: t("composer.tray.connectors"),
            label: resourceCatalog?.mcp.find((option) => option.id === id)?.name || id,
            onRemove: () =>
              onResourceSelectionChange({
                ...resourceSelection,
                mcp: resourceSelection.mcp.filter((value) => value !== id),
              }),
          })),
        ]
      : []),
    ...(selectedPartner
      ? [{ key: "partner", icon: MessageSquare, kind: t("Ask partner"), label: partnerName || selectedPartner, onRemove: () => onSelectPartner?.(null) }]
      : selectedPartnerGroup
        ? [{ key: "group", icon: Users, kind: t("Organize partner discussion"), label: partnerGroupName || selectedPartnerGroup, onRemove: () => onSelectPartnerGroup?.(null) }]
        : selectedAgent
          ? [{ key: "agent", icon: Bot, kind: t("Ask subagent"), label: selectedAgent, onRemove: () => onSelectAgent?.(null) }]
          : []),
  ];
  const answerMode: AnswerModeProps | undefined =
    onPersonaSelectionChange || onAnswerByChange || onReplyLanguageChange
      ? {
          persona: onPersonaSelectionChange
            ? { value: personaSelection ?? "", onChange: onPersonaSelectionChange }
            : undefined,
          answerers: onAnswerByChange
            ? {
                value: answerBy,
                onChange: onAnswerByChange,
                partners,
                agents: connectedAgents,
                loading: partnersLoading,
                error: partnerLoadError,
              }
            : undefined,
          language: onReplyLanguageChange
            ? {
                value: replyLanguageOverride ?? "",
                options: replyLanguageOptions ?? [],
                defaultLabel: replyLanguageDefaultLabel ?? "English",
                disabled: replyLanguageDisabled,
                onChange: onReplyLanguageChange,
              }
            : undefined,
          // The page may open this list, but only when it can hear it close.
          open: onPersonaSelectorOpenChange ? Boolean(personaSelectorOpen) : undefined,
          onOpenChange: onPersonaSelectorOpenChange,
        }
      : undefined;
  // Working with partners: DeepTutor still answers, having asked them first.
  const partnerLinks: PartnerLinkProps | undefined =
    onSelectAgent || onSelectPartner || onSelectPartnerGroup
      ? {
          agents:
            onSelectAgent && connectedAgents.length
              ? {
                  options: connectedAgents,
                  selected: selectedAgent,
                  onSelect: onSelectAgent,
                  budget: subagentBudget,
                  onBudgetChange: onSubagentBudgetChange,
                }
              : undefined,
          partners: onSelectPartner
            ? {
                options: partners,
                selected: selectedPartner,
                onSelect: onSelectPartner,
                budget: subagentBudget,
                onBudgetChange: onAnswerByChange ? onSubagentBudgetChange : undefined,
                loading: partnersLoading,
                error: partnerLoadError,
              }
            : undefined,
          groups: onSelectPartnerGroup
            ? {
                options: partnerGroups,
                selected: selectedPartnerGroup,
                onSelect: onSelectPartnerGroup,
                loading: groupsLoading,
                error: groupLoadError,
              }
            : undefined,
        }
      : undefined;

  const handleManualSend = useCallback(() => {
    if (isConfigBlocked) {
      // Don't silently fail — surface the config card so the user knows
      // they need to confirm settings first.
      onRequestConfigConfirm();
      return;
    }
    if (!canSend) return;
    const content = inputHandleRef.current?.getValue() || "";
    void doSend(content);
  }, [canSend, doSend, isConfigBlocked, onRequestConfigConfirm]);

  // One button, so one handler: mid-turn the same control cancels — except
  // while the turn is waiting on the user, where sending IS how it continues.
  const handleSendButtonClick = useCallback(() => {
    if (streamingBlocksSend) {
      onCancelStreaming();
      return;
    }
    handleManualSend();
  }, [handleManualSend, streamingBlocksSend, onCancelStreaming]);

  const sendLabel =
    sendState === "streaming"
      ? t("Stop generating")
      : awaitingUserReply
        ? t("Send answer")
        : queuing
          ? t("Queue message")
          : t("Send");
  const sendTitle =
    sendState === "blocked"
      ? t("Confirm settings on the right to send.")
      : sendLabel;

  // Everything a message can draw on, filed where the sidebar files it.
  const fileItems: ComposerResourceItem[] = [
    { key: "attach", group: "files", label: t("Attach files"), icon: Paperclip, count: attachments.length, onPick: handlePickFiles },
    { key: "camera", group: "files", label: t("Take photo"), icon: Camera, count: 0, phoneOnly: true, onPick: () => cameraInputRef.current?.click() },
  ];
  const resourceItems: ComposerResourceItem[] = [];
  const surfaces = learningPolicy?.allowedSurfaces ?? null;
  const reachable = (href: string) => navVisibleUnderPolicy(href, surfaces);
  const addSnapshot = (close: () => void) => (file: File) => {
    onAddFiles([file]);
    close();
  };
  if (resourceCatalog && resourceSelection && onResourceSelectionChange) {
    const listed = (kind: "skills" | "mcp") =>
      resourceCatalog[kind].map((option) => {
        const chosen = resourceSelection[kind];
        const selected = chosen.includes(option.id);
        return {
          id: option.id,
          label: option.name,
          selected,
          onToggle: () =>
            onResourceSelectionChange({
              ...resourceSelection,
              [kind]: selected ? chosen.filter((id) => id !== option.id) : [...chosen, option.id],
            }),
        };
      });
    if (controls?.skills !== false)
      resourceItems.push({
        key: "skills",
        group: "apps",
        label: t("Skills"),
        icon: Wand2,
        count: resourceSelection.skills.length,
        matches: listed("skills"),
        node: (close) => (
          <SkillList
            options={resourceCatalog.skills}
            selected={resourceSelection.skills}
            onChange={(skills) => onResourceSelectionChange({ ...resourceSelection, skills })}
            onNavigate={close}
          />
        ),
      });
    if (controls?.mcp !== false)
      resourceItems.push({
        key: "mcp",
        group: "apps",
        label: t("MCP Services"),
        icon: Plug,
        count: resourceSelection.mcp.length,
        matches: listed("mcp").filter((option) => resourceCatalog.mcp.find((row) => row.id === option.id)?.available !== false),
        node: (close) => (
          <ConnectorList
            options={resourceCatalog.mcp}
            selected={resourceSelection.mcp}
            onChange={(mcp) => onResourceSelectionChange({ ...resourceSelection, mcp })}
            onNavigate={close}
          />
        ),
      });
  }
  // The main chat keeps its persona under Preferences; other surfaces pick one here.
  if (!onPersonaSelectionChange)
    resourceItems.push({ key: "persona", group: "apps", label: t("Persona"), icon: UserRound, count: selectedPersona ? 1 : 0, onPick: onSelectPersonaPicker });
  if (!surfaces || surfaces.includes("chat"))
    resourceItems.push({ key: "mastery", group: "learning", label: t("Mastery Path"), icon: Route, count: 0, node: (close) => <MasterySnapshots onAdd={addSnapshot(close)} /> });
  resourceItems.push({ key: "books", group: "learning", label: t("Books"), icon: BookOpen, count: countSelectedBookPages(selectedBookReferences), onPick: onSelectBookPicker });
  if (onSelectReadingPicker)
    resourceItems.push({
      key: "reading",
      group: "learning",
      label: t("Reading"),
      icon: BookText,
      count: selectedReadingReferences.reduce((total, reference) => total + reference.units.length, 0),
      onPick: onSelectReadingPicker,
    });
  resourceItems.push({ key: "question_bank", group: "learning", label: t("Question Bank"), icon: ClipboardList, count: selectedQuestionEntries.length, onPick: onSelectQuestionBankPicker });
  if (onToggleKB) {
    resourceItems.push({
      key: "knowledge",
      group: "resources",
      label: t("Knowledge"),
      icon: Database,
      count: selectedKnowledgeBases.length,
      summary: knowledgeBases.length ? undefined : t("No KB"),
      reuse: "knowledge",
      onClear: selectedKnowledgeBases.length
        ? () => [...selectedKnowledgeBases].forEach(onToggleKB)
        : undefined,
      matches: knowledgeBases.map((kb) => {
        const ref = knowledgeBaseRef(kb);
        return {
          id: ref,
          label: kb.name,
          selected: selectedKnowledgeBases.some((saved) => sameKnowledgeBase(saved, ref)),
          onToggle: () => onToggleKB(ref),
        };
      }),
      node: (
        <KnowledgeSelector
          knowledgeBases={knowledgeBases}
          selected={selectedKnowledgeBases}
          onToggle={onToggleKB}
          embedded
        />
      ),
    });
  }
  if (reachable("/co-writer"))
    resourceItems.push({ key: "notes", group: "resources", label: t("Co-Writer"), icon: PenLine, count: 0, node: (close) => <NoteSnapshots onAdd={addSnapshot(close)} /> });
  resourceItems.push(
    { key: "notebooks", group: "resources", label: t("Favorites"), icon: Bookmark, count: selectedNotebookRecords.length, onPick: onSelectNotebookPicker },
    { key: "chat_history", group: "resources", label: t("Chat History"), icon: History, count: selectedHistorySessions.length, onPick: onSelectHistoryPicker },
  );
  if (agentsAvailable)
    resourceItems.push({ key: "my_agents", group: "resources", label: t("Agent conversations"), icon: Bot, count: selectedAgentSessions.length, onPick: onSelectAgentsPicker });
  if (reachable("/calendar"))
    resourceItems.push({ key: "calendar", group: "schedule", label: t("Calendar"), icon: CalendarDays, count: 0, node: (close) => <ScheduleSnapshots onAdd={addSnapshot(close)} /> });
  const taskItems: ComposerResourceItem[] =
    taskSessionId || onDraftTaskIdsChange
      ? [{
      key: "tasks",
      group: "schedule",
      label: t("tasks.linked"),
      icon: ClipboardList,
      count: linkedTaskIds.length,
      node: (
        <TaskLinkSelector
          sessionId={taskSessionId}
          workspaceId={workspaceId ?? ""}
          draftTaskIds={draftTaskIds}
          onDraftChange={onDraftTaskIdsChange}
          onLinked={() => {
            taskPanelPending.current = true;
          }}
        />
      ),
    }]
      : [];
  if (controls?.partners !== false) {
    if (partnerLinks?.partners)
      resourceItems.push({
        key: "partners",
        group: "partners",
        label: t("Partners"),
        icon: MessageSquare,
        count: selectedPartner ? 1 : 0,
        matches: partners.map((partner) => ({
          id: partner.partner_id,
          label: partner.name,
          selected: selectedPartner === partner.partner_id,
          onToggle: () => onSelectPartner?.(selectedPartner === partner.partner_id ? null : partner.partner_id),
        })),
        node: (close) => <PartnerLinkList partners={partnerLinks.partners} close={close} />,
      });
    if (partnerLinks?.groups)
      resourceItems.push({
        key: "groups",
        group: "partners",
        label: t("Partner groups"),
        icon: Users,
        count: selectedPartnerGroup ? 1 : 0,
        matches: partnerGroups.map((group) => ({
          id: group.group_id,
          label: group.name,
          selected: selectedPartnerGroup === group.group_id,
          onToggle: () => onSelectPartnerGroup?.(selectedPartnerGroup === group.group_id ? null : group.group_id),
        })),
        node: (close) => <PartnerLinkList groups={partnerLinks.groups} close={close} />,
      });
  }
  if (partnerLinks?.agents)
    resourceItems.push({
      key: "agents",
      group: "partners",
      label: t("My Agents"),
      icon: Bot,
      count: selectedAgent ? 1 : 0,
      matches: connectedAgents.map((agent) => ({
        id: agent.name,
        label: agent.name,
        selected: selectedAgent === agent.name,
        onToggle: () => onSelectAgent?.(selectedAgent === agent.name ? null : agent.name),
      })),
      node: (close) => <PartnerLinkList agents={partnerLinks.agents} close={close} />,
    });

  const trayEndContent = modelSelectorInTray ? (
    <div className="dt-tray-menu is-end flex min-w-0 items-center gap-0.5">
      {trayEnd}
      <ModelSelector
        compact
        options={llmOptions}
        activeDefault={activeLLMDefault}
        value={llmSelection}
        loading={llmOptionsLoading}
        error={llmOptionsError}
        onChange={handleSelectLLM}
        onSelectReasoning={handleSelectModelReasoning}
        onRefresh={onRefreshLLMOptions}
      />
    </div>
  ) : trayEnd;
  const composerAnswers = attachments.flatMap((file, index) => {
    const payload = readAnswerAttachment(file);
    return payload ? [{ payload, index }] : [];
  });

  return (
    <div
      ref={composerRef}
      className={`relative ${spaceMenuOpen || personaSelectorOpen ? "z-[61]" : "z-20"} mx-auto w-full shrink-0 ${
        // Docked in a pane: the pane is the frame, so the composer keeps a
        // narrow margin instead of the page's wide gutter.
        docked ? "px-3 pb-3 pt-1" : `px-6 pb-2 ${conversationLayout ? "pt-1 max-w-[960px]" : "max-w-[768px]"}`
      }`}
    >
      {hasMessages && !docked && (
        <div className="pointer-events-none absolute inset-x-0 top-0 h-6 bg-gradient-to-b from-transparent to-[var(--background)]/72" />
      )}

      <div className="relative">
        <div
          className={`${styles.surface} dt-composer-surface relative rounded-[26px] border bg-[var(--card)] shadow-[0_1px_2px_rgba(0,0,0,0.025),0_10px_28px_-10px_rgba(0,0,0,0.08)] transition-colors ${
            dragging
              ? "border-[var(--primary)] bg-[var(--primary)]/[0.03]"
              : "border-[var(--border)]/55"
          }`}
          onDragEnter={onDragEnter}
          onDragLeave={onDragLeave}
          onDragOver={onDragOver}
          onDrop={onDrop}
          data-drag-counter={dragCounter.current}
          data-home={homeComposer || undefined}
          data-focus-ring={focusRingArmed || undefined}
        >
          {dragging && (
            <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[inherit] border-2 border-dashed border-[var(--primary)]/50 bg-[var(--primary)]/[0.04]">
              <div className="flex flex-col items-center gap-1 text-[var(--primary)]">
                <Paperclip size={22} strokeWidth={1.6} />
                <span className="text-[13px] font-medium">
                  {t("Drop files here")}
                </span>
                <span className="text-[11px] text-[var(--primary)]/70">
                  {t("Images, Office docs, code & text")}
                </span>
              </div>
            </div>
          )}

          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept={CHAT_ATTACHMENT_ACCEPT}
            onChange={handleFileInputChange}
            className="hidden"
            aria-hidden="true"
            tabIndex={-1}
          />
          <input
            ref={cameraInputRef}
            type="file"
            accept="image/*"
            capture="environment"
            onChange={handleFileInputChange}
            className="hidden"
            aria-hidden="true"
            tabIndex={-1}
          />

          {inputHeader}
          {composerAnswers.length > 0 ? (
            <div className="flex flex-wrap gap-1.5 px-3 pt-2">
              {composerAnswers.map(({ payload, index }) => (
                <span
                  key={`answer-${index}`}
                  id={answerAnchorId(undefined, payload.question_id, payload.source_message_id)}
                  className="inline-flex max-w-full items-start gap-1 rounded-lg border border-[var(--border)]/70 bg-[var(--secondary)] px-2 py-1 text-[12px] text-[var(--foreground)]"
                >
                  <button
                    type="button"
                    onClick={() =>
                      scrollToAnchor(
                        questionAnchorId(
                          payload.source_message_id,
                          payload.question_id,
                        ),
                      )
                    }
                    className="min-w-0 text-left hover:underline"
                  >
                    <span className="block max-w-[280px] truncate text-[10.5px] leading-tight text-[var(--muted-foreground)]">
                      {payload.question || payload.question_id}
                    </span>
                    <span className="block max-w-[280px] truncate">
                      {answerSnippet(payload.answer)}
                    </span>
                  </button>
                  <button
                    type="button"
                    aria-label={t("Remove")}
                    onClick={() => onRemoveAttachment(index)}
                    className="shrink-0 rounded p-0.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                  >
                    <X size={12} strokeWidth={2} />
                  </button>
                </span>
              ))}
            </div>
          ) : null}
          {attachments.map((file, index) =>
            isQuoteAttachment(file) ? (
              <QuotedPassage
                key={`quote-${index}`}
                quote={quoteText(file)}
                onRemove={() => onRemoveAttachment(index)}
              />
            ) : null,
          )}
          <SelectedResources items={contextChips}/>
          <AttachmentProcessingStatus items={attachmentProcessing} />
          {inputFooter}
          <ComposerInput
            ref={inputHandleRef}
            textareaRef={textareaRef}
            disabled={inputDisabled}
            isVisualizeMode={isVisualizeMode}
            isStreaming={streamingBlocksSend}
            canSendEmpty={hasReferences}
            onSend={doSend}
            onInputChange={handleInputChange}
            onPaste={onPaste}
            onMention={handleMention}
            mentionKeysRef={mentionKeysRef}
            placeholder={inputPlaceholder ?? (createKindDef ? t(createKindDef.placeholderKey) : undefined)}
            placeholderCompletion={inputPlaceholderCompletion}
            minHeight={homeComposer ? (arrangement.homeInputHeight ?? 64) : 28}
            lead={leadTokens}
          />

          {attachmentError && (
            <div className="px-4 pb-2 text-[11px] text-red-600">
              {attachmentError}
            </div>
          )}

          {recorder.error && (
            <div role="alert" className="px-4 pb-2 text-[11px] text-red-600">
              {recorder.error}
            </div>
          )}

          {/* Claude-style chrome-free toolbar: no divider against the input
              area, no pill borders — quiet text/icon buttons that surface
              on hover. */}
          <div className="dt-composer-toolbar px-3 pb-2 pt-0.5">
            <div className={styles.toolbar}>
              <div className={styles.context}>
                {
                  <ComposerResources
                    selectedCount={contextTreeItems.length}
                    items={[...fileItems, ...resourceItems, ...taskItems]}
                    open={spaceMenuOpen}
                    requestedKey={requestedResourceKey}
                    onOpenChange={(open) => {
                      onSetSpaceMenuOpen(open);
                      if (open) return;
                      setRequestedResourceKey(undefined);
                      mentioningRef.current = false;
                      setMention(null);
                    }}
                    onBack={() => setRequestedResourceKey(undefined)}
                    triggerRef={spaceBtnRef}
                    panelRef={spaceMenuRef}
                    mention={mention}
                    onLeaveMention={leaveMention}
                    onDone={focusTextarea}
                    keysRef={mentionKeysRef}
                  />
                }

                {selectedKnowledgeNames.length > 0 ? (
                  <ComposerKnowledgeChip
                    names={selectedKnowledgeNames}
                    onOpen={() => {
                      setRequestedResourceKey("knowledge");
                      onSetSpaceMenuOpen(true);
                    }}
                    onRemove={
                      selectedKnowledgeBases.length === 1 && onToggleKB
                        ? () => onToggleKB(selectedKnowledgeBases[0])
                        : undefined
                    }
                  />
                ) : null}

                {onRunInBackground &&
                supportsBackgroundCapability(activeCap.value) ? (
                  (() => {
                    const bgLimitReached = backgroundActiveCount >= backgroundLimit;
                    const bgDisabled = !hasContent || bgLimitReached;
                    const bgHint = bgLimitReached
                      ? t("Background task limit reached ({{limit}}/{{limit}})", {
                          limit: backgroundLimit,
                        })
                      : !hasContent
                        ? t("Enter a prompt to run in background")
                        : undefined;
                    return (
                      <Tooltip label={bgHint ?? ""} suppressed={!bgHint}>
                        <button
                          type="button"
                          disabled={bgDisabled}
                          aria-label={t("Run in background")}
                          onClick={() => {
                            const text = draftTextRef.current;
                            if (!text.trim()) return;
                            onRunInBackground(text);
                            if (draftPersistence && restoredDraftRef.current && !restoreFailedRef.current) {
                              const location = draftLocationRef.current ?? currentWorkspaceDraftLocation();
                              void enqueueDraftWrite(() => saveWorkspaceDraft(
                                { text: "", attachments: [] },
                                location.workspaceId,
                                location.pathname,
                              )).catch(() => {});
                            }
                            setHasContent(false);
                            suppressDraftSaveRef.current = true;
                            inputHandleRef.current?.clear();
                            draftTextRef.current = "";
                            queueMicrotask(() => {
                              suppressDraftSaveRef.current = false;
                            });
                            cancelDraftSave();
                            focusTextarea();
                          }}
                          className="inline-flex h-8 items-center gap-1.5 rounded-[10px] px-2.5 text-[13px] font-medium text-[var(--muted-foreground)] hover:bg-[var(--secondary)] hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:bg-transparent disabled:hover:text-[var(--muted-foreground)]"
                        >
                          <Sparkles size={14} strokeWidth={1.8} />
                          {t("Run in background")}
                        </button>
                      </Tooltip>
                    );
                  })()
                ) : null}

                {mergedModeMenu ? (
                  <div className="relative min-w-0 max-w-full">
                    <button
                      ref={capBtnRef}
                      type="button"
                      aria-haspopup="menu"
                      aria-expanded={capMenuOpen}
                      aria-label={
                        activeCap.value
                          ? capabilityLabel(activeCap)
                          : autoRouteEnabled
                            ? t("Auto")
                            : t("Chat-only")
                      }
                      onClick={() => onSetCapMenuOpen((v) => !v)}
                      className={`inline-flex h-[30px] max-w-full items-center gap-1.5 rounded-full border px-3 text-[12px] font-medium ${
                        !activeCap.value && autoRouteEnabled
                          ? "border-[color-mix(in_srgb,var(--primary)_35%,var(--border))] bg-[color-mix(in_srgb,var(--primary)_10%,var(--card))] text-[var(--primary)]"
                          : "border-[var(--border)] bg-[var(--secondary)] text-[var(--muted-foreground)]"
                      }`}
                    >
                      {!activeCap.value && autoRouteEnabled ? (
                        <span className="h-[7px] w-[7px] shrink-0 rounded-full bg-[var(--primary)]" />
                      ) : null}
                      <span className="min-w-0 truncate">
                        {activeCap.value
                          ? capabilityLabel(activeCap)
                          : autoRouteEnabled
                            ? t("Auto")
                            : t("Chat-only")}
                      </span>
                      <ChevronDown
                        size={13}
                        strokeWidth={2}
                        className={`shrink-0 transition-transform duration-200 ${capMenuOpen ? "rotate-180" : ""}`}
                      />
                    </button>
                    {capMenuOpen ? (
                      <div
                        ref={capMenuRef}
                        role="menu"
                        aria-label={t("Mode")}
                        className="dt-popup-up absolute bottom-full left-0 z-50 mb-1.5 max-h-[min(350px,calc(100vh-220px))] w-[280px] overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--card)] p-1.5 shadow-lg"
                      >
                        <button
                          type="button"
                          role="menuitemradio"
                          aria-checked={!activeCap.value && autoRouteEnabled}
                          className={`flex w-full items-start justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left ${
                            !activeCap.value && autoRouteEnabled
                              ? "bg-[color-mix(in_srgb,var(--primary)_8%,var(--card))] text-[var(--primary)]"
                              : "text-[var(--foreground)] hover:bg-[var(--secondary)]"
                          }`}
                          onClick={() => {
                            handleSelectCapability("");
                            onAutoRouteChange?.(true);
                            onSetCapMenuOpen(false);
                          }}
                        >
                          <span className="flex items-start gap-2">
                            <Sparkles size={16} strokeWidth={1.7} className="mt-0.5 shrink-0" />
                            <span>
                              <span className="block text-[12.5px] font-medium">
                                {t("Auto (smart routing)")}
                              </span>
                              <span className="mt-0.5 block text-[11px] font-normal text-[var(--muted-foreground)]">
                                {t("Switches automatically when needed. The conversation stays Chat.")}
                              </span>
                            </span>
                          </span>
                          {!activeCap.value && autoRouteEnabled ? <span>✓</span> : null}
                        </button>
                        <div className="mx-1 my-1.5 border-t border-[color-mix(in_srgb,var(--border)_65%,transparent)]" />
                        <div className="px-2.5 pb-1 text-[11px] text-[var(--muted-foreground)]">
                          {t("Manual fixed modes")}
                        </div>
                        <button
                          type="button"
                          role="menuitemradio"
                          aria-checked={!activeCap.value && !autoRouteEnabled}
                          className={`flex w-full items-start justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left ${
                            !activeCap.value && !autoRouteEnabled
                              ? "bg-[color-mix(in_srgb,var(--primary)_8%,var(--card))] text-[var(--primary)]"
                              : "text-[var(--foreground)] hover:bg-[var(--secondary)]"
                          }`}
                          onClick={() => {
                            handleSelectCapability("");
                            onAutoRouteChange?.(false);
                            onSetCapMenuOpen(false);
                          }}
                        >
                          <span className="flex items-start gap-2">
                            <MessageSquare size={16} strokeWidth={1.7} className="mt-0.5 shrink-0" />
                            <span>
                              <span className="block text-[12.5px] font-medium">{t("Chat-only")}</span>
                              <span className="mt-0.5 block text-[11px] font-normal text-[var(--muted-foreground)]">
                                {t("Locks this conversation to Chat.")}
                              </span>
                            </span>
                          </span>
                          {!activeCap.value && !autoRouteEnabled ? <span>✓</span> : null}
                        </button>
                        {capabilities
                          .filter((cap) => cap.value && !cap.legacy)
                          .sort(
                            (a, b) =>
                              (ROUTING_MODE_ORDER[a.value] ?? 99) -
                              (ROUTING_MODE_ORDER[b.value] ?? 99),
                          )
                          .map((cap) => (
                            <button
                              key={cap.value}
                              type="button"
                              role="menuitemradio"
                              aria-checked={activeCap.value === cap.value}
                              className={`flex w-full items-start justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left ${
                                activeCap.value === cap.value
                                  ? "bg-[color-mix(in_srgb,var(--primary)_8%,var(--card))] font-medium text-[var(--primary)]"
                                  : "text-[var(--foreground)] hover:bg-[var(--secondary)]"
                              }`}
                              onClick={() => {
                                handleSelectCapability(cap.value);
                                onSetCapMenuOpen(false);
                              }}
                            >
                              <span className="flex items-start gap-2">
                                {(() => {
                                  const Icon = modeIcon(cap);
                                  return <Icon size={16} strokeWidth={1.7} className="mt-0.5 shrink-0" />;
                                })()}
                                <span>
                                  <span className="block text-[12.5px] font-medium">
                                    {capabilityLabel(cap)}
                                  </span>
                                  <span className="mt-0.5 block text-[11px] font-normal text-[var(--muted-foreground)]">
                                    {supportsBackgroundCapability(cap.value)
                                      ? `${t(cap.description)} · ${t("Supports background")}`
                                      : t(cap.description)}
                                  </span>
                                </span>
                              </span>
                              {activeCap.value === cap.value ? <span>✓</span> : null}
                            </button>
                          ))}
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {showCapabilityChip && !modeInTray && !mergedModeMenu && (
                  <div className="relative min-w-0 max-w-full">
                    <Tooltip label={capabilityLabel(activeCap)} suppressed={capMenuOpen} side="top">
                      <button
                        ref={capBtnRef}
                        aria-haspopup="menu"
                        aria-expanded={capMenuOpen}
                        onClick={() => onSetCapMenuOpen((v) => !v)}
                        aria-label={capabilityLabel(activeCap)}
                        className={`inline-flex h-8 max-w-full items-center rounded-lg px-2 text-[14px] font-medium transition-[background-color,color,transform] duration-150 active:scale-[0.97] ${
                          capMenuOpen
                            ? "bg-[var(--primary)]/10 text-[var(--primary)]"
                            : "text-[var(--foreground)] hover:bg-[var(--muted)]/55"
                        }`}
                      >
                        <CapIcon size={16} strokeWidth={1.7} className="shrink-0" />
                        <span className="ml-1.5 inline-flex min-w-0 items-center gap-1.5 whitespace-nowrap">
                          <span className="min-w-0 truncate">{capabilityLabel(activeCap)}</span>
                          <ChevronDown size={13} strokeWidth={2} className={`shrink-0 transition-transform duration-200 ${capMenuOpen ? "rotate-180" : ""}`} />
                        </span>
                      </button>
                    </Tooltip>

                    {capMenuOpen && (
                      <div
                        ref={capMenuRef}
                        className="dt-popup-up absolute bottom-full left-0 z-50 mb-1.5 w-[260px] overflow-visible rounded-xl border border-[var(--border)] bg-[var(--popover)] py-1 shadow-lg backdrop-blur-md"
                      >
                        {capabilities
                          .filter((cap) => !cap.secondary && !cap.legacy)
                          .map((cap) => (
                            <CapMenuItem
                              key={cap.value}
                              cap={cap}
                              selected={activeCap.value === cap.value}
                              onSelect={handleSelectCapability}
                            />
                          ))}
                        {(() => {
                          const loopCaps = capabilities.filter(
                            (cap) => cap.secondary && !cap.legacy,
                          );
                          if (loopCaps.length === 0) return null;
                          const loopSelected = loopCaps.some(
                            (cap) => cap.value === activeCap.value,
                          );
                          return (
                            <div
                              className="group/more relative"
                              onMouseEnter={() => setMoreCapsOpen(true)}
                              onMouseLeave={() => setMoreCapsOpen(false)}
                              onFocus={() => setMoreCapsOpen(true)}
                              onBlur={(event) => {
                                const next = event.relatedTarget;
                                if (
                                  !next ||
                                  !event.currentTarget.contains(next as Node)
                                ) {
                                  setMoreCapsOpen(false);
                                }
                              }}
                            >
                              <button
                                type="button"
                                aria-haspopup="menu"
                                aria-expanded={moreCapsOpen}
                                onClick={() => setMoreCapsOpen((open) => !open)}
                                className={`flex w-full items-center gap-2.5 px-3 py-1.5 text-left transition-colors ${
                                  moreCapsOpen
                                    ? "bg-[var(--muted)]/45"
                                    : "group-hover/more:bg-[var(--muted)]/45"
                                } ${
                                  loopSelected && !moreCapsOpen
                                    ? "bg-[var(--primary)]/[0.06]"
                                    : ""
                                }`}
                              >
                                <Sparkles
                                  size={15}
                                  strokeWidth={1.7}
                                  className={`shrink-0 ${loopSelected ? "text-[var(--primary)]" : "text-[var(--muted-foreground)]"}`}
                                />
                                <div className="min-w-0 flex-1">
                                  <div className="truncate text-[12.5px] font-medium leading-snug text-[var(--foreground)]">
                                    {t("More Capabilities")}
                                  </div>
                                  <div className="truncate text-[11px] leading-snug text-[var(--muted-foreground)]">
                                    {t("Agent-loop driven modes")}
                                  </div>
                                </div>
                                <ChevronRight
                                  size={14}
                                  strokeWidth={2}
                                  className="shrink-0 text-[var(--muted-foreground)]"
                                />
                              </button>
                              {/* Right flyout. ``pl-1.5`` is a pointer bridge so the
                                cursor can cross the gap without dropping hover;
                                click/focus also open it for touch and keyboard. */}
                              <div
                                className={`absolute bottom-0 left-full z-50 pl-1.5 transition-opacity duration-150 ${
                                  moreCapsOpen
                                    ? "visible opacity-100"
                                    : "invisible opacity-0"
                                }`}
                              >
                                <div className="w-[240px] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--popover)] py-1 shadow-lg backdrop-blur-md">
                                  {loopCaps.map((cap) => (
                                    <CapMenuItem
                                      key={cap.value}
                                      cap={cap}
                                      selected={activeCap.value === cap.value}
                                      onSelect={handleSelectCapability}
                                    />
                                  ))}
                                </div>
                              </div>
                            </div>
                          );
                        })()}
                      </div>
                    )}
                  </div>
                )}

              </div>

              <div className={styles.actions}>
                {!modelSelectorInTray ? (
                  <ModelSelector
                    options={llmOptions}
                    activeDefault={activeLLMDefault}
                    value={llmSelection}
                    loading={llmOptionsLoading}
                    error={llmOptionsError}
                    onChange={handleSelectLLM}
                    onSelectReasoning={handleSelectModelReasoning}
                    onRefresh={onRefreshLLMOptions}
                  />
                ) : null}

                {contextBudget || contextBranch || previewDraftBudget ? (
                  <ContextBudgetChip
                    key={JSON.stringify([contextBranch?.workspaceId, contextBranch?.sessionId, contextBranch?.leafMessageId])}
                    budget={contextBudget}
                    draft={budgetDraft}
                    attachmentTokens={estimateAttachments(attachments)}
                    model={effortModelOption}
                    selection={llmSelection}
                    branch={contextBranch}
                    busy={isStreaming || inputDisabled}
                  />
                ) : null}

                {(controls?.voice !== false || recorder.state !== "idle") && <Tooltip
                  label={recorder.state === "recording" ? t("Stop recording") : t("Record voice")}
                  description={recorder.error || undefined}
                  side="top"
                >
                  <button
                    type="button"
                    onClick={recorder.toggle}
                    disabled={recorder.state === "transcribing" || isStreaming}
                    className={`group relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] transition-[background-color,color,transform] duration-150 active:scale-90 disabled:opacity-40 ${
                      recorder.state === "recording"
                        ? "bg-red-500/15 text-red-500"
                        : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]"
                    }`}
                    aria-label={recorder.state === "recording" ? t("Stop recording") : t("Record voice")}
                  >
                    {recorder.state === "recording" && (
                      <span className="pointer-events-none absolute inset-0 rounded-[10px] border border-red-500/40 animate-pulse" />
                    )}
                    {recorder.state === "transcribing" ? (
                      <Loader2
                        size={16}
                        strokeWidth={1.9}
                        className="animate-spin"
                      />
                    ) : (
                      <Mic size={16} strokeWidth={1.9} className={recorder.state === "idle" ? "dt-composer-mic" : undefined} />
                    )}
                  </button>
                </Tooltip>}

                {/* The thing you press is the thing that's working is the
                    thing you press to stop — one element for the whole turn,
                    so the button never swaps out from under the cursor at the
                    moment of the click. The glyph crossfades arrow→square in
                    place (both stacked in the same grid cell) and the progress
                    ring moves to the perimeter, where it can spin without
                    fighting the square for the same space. */}
                {queuing && hasIntent ? (
                  <Tooltip label={t("Stop generating")} side="top">
                    <button
                      type="button"
                      onClick={onCancelStreaming}
                      aria-label={t("Stop generating")}
                      className="relative ml-1 inline-grid h-8 w-8 shrink-0 place-items-center rounded-full text-[var(--muted-foreground)] ring-1 ring-inset ring-[var(--border)] transition-colors hover:text-[var(--foreground)] active:scale-95"
                    >
                      <span className="pointer-events-none absolute -inset-[3px] rounded-full border-2 border-[color-mix(in_srgb,var(--primary)_15%,transparent)] border-t-[var(--primary)] animate-spin" />
                      <Square size={10} strokeWidth={2.6} className="fill-current" />
                    </button>
                  </Tooltip>
                ) : null}
                <Tooltip label={sendTitle} side="top">
                  <button
                    type="button"
                    onClick={handleSendButtonClick}
                    disabled={sendState === "idle"}
                    data-send-state={sendState}
                    className={`group relative ml-1 inline-grid h-8 w-8 shrink-0 place-items-center rounded-full transition-[background-color,box-shadow,transform] duration-200 active:scale-95 ${SEND_STATE_CLASS[sendState]}`}
                    aria-label={sendLabel}
                  >
                    {sendState === "streaming" && (
                      // Outside the fill, so "still working" reads at a glance
                      // and dims on hover to hand the control back as "stop".
                      <span className="pointer-events-none absolute -inset-[3px] rounded-full border-2 border-[color-mix(in_srgb,var(--primary)_15%,transparent)] border-t-[var(--primary)] animate-spin transition-opacity group-hover:opacity-30" />
                    )}
                    <ArrowUp
                      size={16}
                      strokeWidth={2.5}
                      className={`col-start-1 row-start-1 transition-[opacity,transform] duration-200 ${
                        sendState === "streaming"
                          ? "scale-50 opacity-0"
                          : "scale-100 opacity-100"
                      }`}
                    />
                    <Square
                      size={10}
                      strokeWidth={2.6}
                      className={`col-start-1 row-start-1 fill-current transition-[opacity,transform] duration-200 ${
                        sendState === "streaming"
                          ? "scale-100 opacity-100"
                          : "scale-50 opacity-0"
                      }`}
                    />
                  </button>
                </Tooltip>
              </div>
            </div>
          </div>
        </div>
        {trayMode || trayCreate || answerMode || trayEnd || modelSelectorInTray ? (
          <ComposerTray
            controls={controls}
            placement={conversationLayout || docked ? "up" : "down"}
            mode={trayMode}
            create={trayCreate}
            answer={answerMode}
            end={trayEndContent}
          />
        ) : null}
      </div>
    </div>
  );
});
