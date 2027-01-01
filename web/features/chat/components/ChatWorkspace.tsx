"use client";

import "@/app/fonts/noto-serif-sc/noto-serif-sc.css";
import { isPageCovered } from "@/lib/page-cover";
import { buildVisiblePath, type MessageId, tipMessageId } from "@/lib/message-branches";
import { isPersistedMessageId } from "@/lib/optimistic-id";
import { COMMAND_CONFIRMATION_FAILED } from "@/features/chat/transport/command-delivery";

import { useChatPartnerChoice } from "@/features/chat/controllers/useChatPartnerChoice";
import { ResourceReuseContext, useResourceReusePolicy } from "@/components/chat/home/ResourceReuse";
import { retainedKnowledgeBases } from "@/lib/resource-reuse";
import {
  connectedAgents,
  knowledgeBaseIdentity,
  knowledgeBaseRef,
  knowledgeBaseSetHas,
  sameKnowledgeBase,
} from "@/lib/knowledge-helpers";
import { navigateTask, scopedUrl } from "@/lib/workspace-scope";
import { watchingRoute } from "@/lib/learning-routes";

import { useChatWorkspaces } from "@/hooks/useChatWorkspaces";
import { useComposerResources } from "@/hooks/useComposerResources";
import { useActiveWorkspaceId } from "@/hooks/useActiveWorkspaceId";
import dynamic from "next/dynamic";
import Image from "next/image";
import { useSearchParams } from "next/navigation";
import { useResourceMessageNavigation } from "@/features/chat/controllers/useResourceMessageNavigation";
import {
  Suspense,
  lazy,
  type KeyboardEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useChatRouteSession } from "@/features/chat/controllers/useChatRouteSession";
import { waitForReplyLanguageSave } from "@/features/chat/controllers/reply-language-save";

import {
  AlertCircle,
  NotebookPen,
  PenLine,
  Reply,
  RotateCcw,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import type { SelectedRecord } from "@/lib/notebook-selection-types";
import type { SelectedHistorySession } from "@/components/chat/HistorySessionPicker";
import type { SelectedQuestionEntry } from "@/components/chat/QuestionBankPicker";
import ChatComposer from "@/components/chat/home/ChatComposer";
import {
  readCapabilityRouteFromEvents,
  shouldShowModeSuggestion,
  shouldShowRoutingNotice,
} from "@/features/chat/routing/capability-route";
import { apiFetch, apiUrl } from "@/lib/api";
import { QuotedPassage } from "@/components/chat/home/QuotedPassage";
import ChatMessageListSkeleton from "@/features/chat/messages/ChatMessageListSkeleton";
import { RoughActionButton } from "@/features/chat/messages/RoughActionButton";
import { preloadRichMarkdownRenderer } from "@/components/common/rich-markdown-loader";
import { getMarkdownMathPlugins, preloadMarkdownMath } from "@/components/common/markdown-math-loader";
import SessionLoadingView from "@/components/chat/home/SessionLoadingView";
import {
  SESSION_LOAD_TIMEOUT_MS,
  shouldSurfaceLoadFailure,
} from "@/lib/session-load";
import { PageCustomizeButton } from "@/components/customization/PageCustomizeButton";
import { LayoutChatGreeting, LayoutChatResume } from "@/features/ui-layout/slots";
import StarterSuggestions from "@/components/chat/home/StarterSuggestions";
import { buildSessionActivity } from "@/lib/session-activity";
import Tooltip from "@/shared/ui/Tooltip";
import SessionViewerPanel, {
  type SessionViewerPanelHandle,
} from "@/components/chat/home/LazySessionViewerPanel";
import {
  QuizFollowupProvider,
  useQuizFollowupController,
} from "@/context/QuizFollowupContext";
import {
  GeogebraTabProvider,
  useGeogebraTabOpener,
} from "@/context/GeogebraTabContext";
import { Archive, PanelRight } from "lucide-react";
import ChatSessionMenu from "@/features/chat/components/ChatSessionMenu";
import ChatAnniversaryEffect from "@/features/chat/components/ChatAnniversaryEffect";
import HeaderActionButton from "@/features/chat/components/HeaderActionButton";
import { ChatLocation } from "@/features/chat/components/ChatLocation";
import { CrumbRename } from "@/components/layout/LocationCrumbs";
import { PageBarSlot, usePageBarOffers } from "@/components/layout/PageChrome";
import { useSessionOrganization } from "@/hooks/useSessionOrganization";
import { SHORTCUTS, matchesShortcut } from "@/lib/shortcuts";
import { sessionRoute } from "@/lib/mastery-session";
import {
  useChatStateAdapter,
  type MessageAttachment,
  type MessageRequestSnapshot,
} from "@/features/chat/ChatStateAdapter";
import { useAppShell } from "@/context/AppShellContext";
import {
  readStoredResponseLanguage,
  subscribeResponseLanguage,
} from "@/context/app-shell-storage";
import { RESPONSE_LANGUAGE_OPTIONS } from "@/features/settings/store/response-language-options";

import type { FilePreviewSource } from "@/components/chat/preview/previewerFor";
import type { LLMSelection, StreamEvent } from "@/features/chat/model/protocol";
import { selectAttachmentProcessing } from "@/features/chat/selectors/attachment-processing";
import { readDroppedFiles } from "@/lib/dropped-files";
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
import { readChatLaunchIntent } from "@/lib/chat-launch-intent";
import { useAttachmentLimits } from "@/lib/attachment-limits";
import {
  hasPendingAskUser,
  hasPendingResearchConfirm,
  hasPendingUserCard,
  REPLY_SENT_AS_NEW_MESSAGE,
} from "@/lib/ask-user-state";
import { notify } from "@/lib/notifications";
import { copyText } from "@/lib/clipboard";
import { CAPABILITY_LABEL } from "@/lib/capability-routes";
import { useChatAutoScroll } from "@/hooks/useChatAutoScroll";
import { useContextBudget } from "@/hooks/useContextBudget";
import { useMeasuredHeight } from "@/hooks/useMeasuredHeight";
import { useSessionThreads } from "@/hooks/useSessionThreads";
import { useSetupSync } from "@/hooks/useSetupSync";
import { consumePendingPrompt } from "@/lib/pending-prompt";
import {
  deleteSession,
  fetchSessionAskHint,
  updateSessionOrganization,
  type SessionDetail,
  type SessionSummary,
} from "@/lib/session-api";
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
  type OutlineItem,
} from "@/lib/research-types";
import { listKnowledgeBases } from "@/features/knowledge/api/catalog";
import { getChatConsult, unavailableConsult, type ConsultOptions } from "@/lib/chat-consult";
import { useLLMOptions } from "@/hooks/useLLMOptions";
import { subscribeLLMOptionsInvalidation } from "@/lib/llm-options";
import {
  getEnabledOptionalTools,
  invalidateEnabledOptionalToolsCache,
} from "@/lib/tools-settings";
import {
  ALL_TOOLS,
  getChatCapability,
  type ToolName,
  supportsBackgroundCapability,
} from "@/features/capabilities/presentation";
import { useCapabilityCatalog } from "@/features/capabilities/useCapabilityCatalog";
import { browserStorage } from "@/shared/storage";
import { downloadChatMarkdown } from "@/lib/chat-export";
import { buildVisibleChatOutline, scrollToChatTurn } from "@/lib/chat-outline";
import { hasMarkdownMath } from "@/lib/latex";
import { buildConversationNotebookSave } from "@/lib/conversation-notebook-save";
import { onScreenMessages } from "@/lib/message-branches";
import { isPlaceholderSessionTitle } from "@/lib/session-title";
import { isImeComposing } from "@/lib/composer-keyboard";
import type { SpaceMemoryFile } from "@/lib/space-items";
import {
  selectedBooksToPayload,
  type SelectedBookReference,
} from "@/lib/book-references";
import {
  selectedReadingsToPayload,
  type SelectedReadingReference,
} from "@/lib/reading-references";
import {
  CHAT_MATH_CLIPBOARD_TYPE,
  encodeChatMathSelection,
} from "@/lib/chat-math-clipboard";
import { normalizeSelectedText, textFromDomSelection } from "@/lib/selection-text";
import {
  isQuoteAttachment,
  quoteAttachment,
  quoteText,
  type QuotePendingAttachment,
} from "@/lib/quote-attachments";
import {
  InlineAnswersProvider,
  inlineAnswerKey,
  type InlineAnswer,
} from "@/features/chat/inline-answers/context";
import {
  answerAttachment,
  readAnswerAttachment,
  type AnswerAttachmentPayload,
} from "@/features/chat/inline-answers/answer-attachment";
import "@/features/chat/inline-answers/inline-answers.css";
import type { SideChatResponder } from "@/lib/side-chat";
import type { SelectionAnchor } from "@/features/chat/components/SelectionActions";
import { shouldReturnToChatAfterResearch } from "@/lib/deep-research-report";

const QueuedMessages = dynamic(
  () => import("@/features/chat/components/QueuedMessages"),
  { ssr: false },
);
const SelectionActions = dynamic(
  () => import("@/features/chat/components/SelectionActions"),
  { ssr: false },
);

const TurnNavigator = dynamic(
  () => import("@/components/chat/home/TurnNavigator").then((mod) => mod.TurnNavigator),
  { ssr: false },
);

const FilePreviewDrawer = dynamic(
  () => import("@/components/chat/preview/FilePreviewDrawer"),
  { ssr: false },
);

const NotebookRecordPicker = dynamic(
  () => import("@/components/notebook/NotebookRecordPicker"),
  {
    ssr: false,
  },
);
const HistorySessionPicker = dynamic(
  () => import("@/components/chat/HistorySessionPicker"),
  {
    ssr: false,
  },
);
const MyAgentsPicker = dynamic(
  () => import("@/components/chat/MyAgentsPicker"),
  {
    ssr: false,
  },
);
const QuestionBankPicker = dynamic(
  () => import("@/components/chat/QuestionBankPicker"),
  {
    ssr: false,
  },
);
const BookReferencePicker = dynamic(
  () => import("@/components/chat/BookReferencePicker"),
  {
    ssr: false,
  },
);
const ReadingReferencePicker = dynamic(
  () => import("@/components/chat/ReadingReferencePicker"),
  {
    ssr: false,
  },
);
const SaveToNotebookModal = dynamic(
  () => import("@/components/notebook/SaveToNotebookModal"),
  {
    ssr: false,
  },
);
// Activity-panel config card hosts the capability-specific form (Quiz /
// Animator / Visualize / Research). Lazy-loaded so capabilities that
// don't need a form (Chat / Solve) don't ship the form JS.
const CapabilityConfigCard = dynamic(
  () => import("@/components/chat/home/CapabilityConfigCard"),
  {
    ssr: false,
  },
);
const QuizConfigPanel = dynamic(
  () => import("@/components/quiz/QuizConfigPanel"),
  { ssr: false },
);
const VisualizeConfigPanel = dynamic(
  () => import("@/components/visualize/VisualizeConfigPanel"),
  {
    ssr: false,
  },
);
const ResearchConfigPanel = dynamic(
  () => import("@/components/research/ResearchConfigPanel"),
  {
    ssr: false,
  },
);

// The transcript and its markdown stack are only needed once a session has
// messages. Keeping this dynamic removes ~211 KB raw / 63 KB gzip from the
// empty `/chat` route; a session starts the import while its fetch is in
// flight, behind the loading shell.
const ChatMessageList = lazy(() =>
  import("@/features/chat/messages").then((module) => ({
    default: module.ChatMessageList,
  })),
);
const RoutingNotice = lazy(() => import("@/components/chat/home/RoutingNotice"));
const ModeSuggestionBar = lazy(
  () => import("@/components/chat/home/ModeSuggestionBar"),
);
const ParallelTaskDrawer = lazy(
  () => import("@/components/chat/home/ParallelTaskDrawer"),
);
const ResearchConfirmCard = lazy(
  () => import("@/components/chat/home/ResearchConfirmCard"),
);

/* ------------------------------------------------------------------ */
/*  Type & data definitions                                           */
/* ------------------------------------------------------------------ */

interface KnowledgeBase {
  id?: string;
  name: string;
  is_default?: boolean;
  available?: boolean;
  status?: string;
  metadata?: {
    /** Connected-source kind, e.g. "obsidian" | "subagent". */
    type?: string;
    /** Backend of a connected subagent: "claude_code" | "codex" | "partner". */
    agent_kind?: string;
    rag_provider?: string;
  };
  statistics?: {
    rag_provider?: string;
  };
}

/* ------------------------------------------------------------------ */
/*  Helpers                                                           */
/* ------------------------------------------------------------------ */

/** Capabilities whose config card must be confirmed before sending. */
const CONFIG_REQUIRED_CAPABILITIES = new Set([
  "deep_question",
  "visualize",
  "deep_research",
]);

function capabilityRequiresConfig(value: string | null | undefined): boolean {
  return CONFIG_REQUIRED_CAPABILITIES.has(value || "");
}

/* ------------------------------------------------------------------ */
/*  Chat page                                                         */
/* ------------------------------------------------------------------ */

/** One paper the server could mimic: a file as picked, or a folder's name. */
type QuizPaper = File | PendingAttachment | string;

/** What Mimic would read, in the server's order: the first PDF, then the
 *  parsed folder, then every attached document. */
function mimicPaper(
  pdf: File | null,
  attachments: PendingAttachment[],
  folder: string,
): QuizPaper[] {
  const first = pdf ?? attachments.find(isPdfAttachment);
  if (first) return [first];
  return folder.trim()
    ? [folder.trim()]
    : attachments.filter((item) => hasPaperAttachment([item]));
}

export default function ChatWorkspace() {
  const { router, sessionId: sessionIdParam } = useChatRouteSession();
  const targetMessageId = useSearchParams().get("message_id");
  const targetMessageIdRef = useRef(targetMessageId);
  useLayoutEffect(() => {
    targetMessageIdRef.current = targetMessageId;
  }, [targetMessageId]);
  const requestedWorkspaceId = useActiveWorkspaceId() || null;
  const { t } = useTranslation();
  const storedResponseLanguage = useSyncExternalStore(
    subscribeResponseLanguage,
    readStoredResponseLanguage,
    () => "en" as const,
  );
  useEffect(() => {
    function showDesktopFileNotice(event: Event) {
      if (!(event instanceof CustomEvent)) return;
      const message: unknown = event.detail?.message;
      const tone: unknown = event.detail?.tone;
      if (typeof message === "string" && (tone === "success" || tone === "error")) {
        notify(message, { tone });
      }
    }
    window.addEventListener("deeptutor:desktop-file-notice", showDesktopFileNotice);
    return () => window.removeEventListener("deeptutor:desktop-file-notice", showDesktopFileNotice);
  }, []);
  const {
    capabilities,
    visibleCapabilities,
    isLoading: isCapabilityCatalogLoading,
    error: capabilityCatalogError,
  } = useCapabilityCatalog();
  const { setActiveSessionId, language: appLanguage } = useAppShell();

  const {
    state,
    setTools,
    setCapability,
    setKBs,
    initializeKBs,
    setLLMSelection,
    setPersonaSelection,
    setAnswerBy,
    setResourceSelection,
    setCreateTarget,
    setReplyLanguageOverride,
    setAutoRoute,
    returnToChatOnly,
    acceptModeSuggestion,
    cancelBackgroundTask,
    retryBackgroundTask,
    referenceBackgroundResult,
    clearComposerReference,
    sendMessage,
    queueMessage,
    withdrawQueuedMessage,
    cancelStreamingTurn,
    cancelSessionTurn,
    submitUserReply,
    regenerateLastMessage,
    resendLastMessage,
    deleteTurn,
    discardFailedSubmission,
    retryFailedSubmission,
    editMessage,
    switchBranch,
    setNavigationBranches,
    newSession,
    loadSession,
    showCachedSession,
    loadMessageTrace,
    releaseMessageTrace,
    renameSessionTitle,
    configureSession,
  } = useChatStateAdapter();

  const entrySessionId = useRef(state.sessionId);
  const [replyLanguageSavingKey, setReplyLanguageSavingKey] = useState<string | null>(null);
  const replyLanguageSaveRef = useRef<{ key: string; pending: Promise<void> } | null>(null);
  const handleReplyLanguageChange = useCallback((value: string) => {
    const language = value || null;
    const key = state.sessionKey;
    const pending = setReplyLanguageOverride(language);
    replyLanguageSaveRef.current = { key, pending };
    setReplyLanguageSavingKey(key);
    void pending
      .catch((error: unknown) => {
        notify(error instanceof Error ? error.message : t("Action failed"));
      })
      .finally(() => {
        if (replyLanguageSaveRef.current?.pending === pending) {
          replyLanguageSaveRef.current = null;
          setReplyLanguageSavingKey(null);
        }
      });
  }, [setReplyLanguageOverride, state.sessionKey, t]);

  const resourceReuse = useResourceReusePolicy(state.sessionKey || "draft", state.messages[0]?.id);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [knowledgeBasesLoaded, setKnowledgeBasesLoaded] = useState(false);
  const [knowledgeBasesFailed, setKnowledgeBasesFailed] = useState(false);
  const [knowledgeBasesWorkspace, setKnowledgeBasesWorkspace] = useState<string | null>(null);
  const knowledgeBasesRequest = useRef(0);
  // A saved selection may spell the same base as `account:kb:x` while this
  // library lists it as `user:kb:x`/bare. Store and look up by canonical
  // identity so pruning, activity chips and the selector agree.
  const availableKbNames = useMemo(
    () =>
      new Set(
        knowledgeBases.map((kb) => knowledgeBaseIdentity(knowledgeBaseRef(kb))),
      ),
    [knowledgeBases],
  );
  // Sent-message reference chips show the readable KB name; the snapshot
  // stores the qualified ref, so the label is resolved through this map.
  const kbDisplayNames = useMemo(
    () =>
      Object.fromEntries(
        knowledgeBases.map((kb) => [
          knowledgeBaseIdentity(knowledgeBaseRef(kb)),
          kb.name,
        ]),
      ),
    [knowledgeBases],
  );
  // A connected agent to preselect once it loads, from `?agent=<name>` on the
  // URL (the partner list page links here to drop straight into a chat with a
  // partner). Captured once at first client render — the URL is rewritten to
  // `/chat/<sessionId>` as soon as the new session is created, dropping the
  // query — so we can't read it later from the live search params.
  const pendingAgentRef = useRef<string | null | undefined>(undefined);
  if (pendingAgentRef.current === undefined) {
    pendingAgentRef.current =
      typeof window === "undefined"
        ? null
        : new URLSearchParams(window.location.search).get("agent");
  }
  // Which workspace's files this conversation shares. The list is shared with
  // the sidebar groups and the settings page through one hook, so a workspace
  // created or renamed elsewhere shows up here without a reload.
  const { workspaces } = useChatWorkspaces();
  // What the composer's skill / MCP pickers may offer, clipped to what this
  // conversation's workspace already allows.
  const resourceCatalog = useComposerResources(state.workspaceId, workspaces);
  const [draftTaskSelections, setDraftTaskSelections] = useState<Record<string, string[]>>({});
  const draftTaskIds = useMemo(
    () => draftTaskSelections[state.sessionKey] ?? [],
    [draftTaskSelections, state.sessionKey],
  );
  const launchIntentAppliedRef = useRef(false);
  const agentPreselectDoneRef = useRef(false);
  const {
    options: llmOptions,
    activeDefault: activeLLMDefault,
    loading: llmOptionsLoading,
    error: llmOptionsError,
    refresh: refreshLLMOptions,
  } = useLLMOptions();
  // User-toggleable tools the user has enabled in /settings#tools. This is
  // the single source of truth for which optional tools the chat agent may
  // use; the chat composer no longer exposes a picker.
  const [userEnabledTools, setUserEnabledTools] = useState<string[] | null>(
    null,
  );
  const [attachments, setAttachments] = useState<PendingAttachment[]>([]);
  const attachmentLimits = useAttachmentLimits();
  const [dragging, setDragging] = useState(false);
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const [previewSource, setPreviewSource] = useState<FilePreviewSource | null>(
    null,
  );
  const [previewDrawerOpened, setPreviewDrawerOpened] = useState(false);
  // Right-side panels — Activity (floating cards) and Viewer (full sidebar
  // with tabs for file previews + web pages). Each independently togglable
  // and persisted across reloads.
  //
  // We initialise both to `false` so the SSR-rendered HTML matches the
  // first client render exactly (no hydration mismatch). The persisted
  // preference is then applied in a post-mount effect below.
  // Single right-side panel: the Activity/Viewer. Its home view is the
  // session activity; files and web pages open as tabs alongside it.
  const [viewerPanelOpen, setViewerPanelOpen] = useState(false);
  // A passage selected in a reply, and where its actions float. The message
  // it came from rides along: it is what files a Little Tutor thread under
  // the message that prompted it.
  const [selectedPassage, setSelectedPassage] = useState<{
    text: string;
    anchor: SelectionAnchor;
    messageId: number | string | null;
  } | null>(null);
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (browserStorage.readRaw("local", "dt:chat:viewer-panel") === "1") {
      setViewerPanelOpen(true);
    }
  }, []);
  const setViewerOpen = useCallback((next: boolean) => {
    setViewerPanelOpen(next);
    if (typeof window !== "undefined") {
      browserStorage.writeRaw(
        "local",
        "dt:chat:viewer-panel",
        next ? "1" : "0",
      );
    }
  }, []);
  const toggleViewerPanel = useCallback(() => {
    setViewerPanelOpen((prev) => {
      const next = !prev;
      if (typeof window !== "undefined") {
        browserStorage.writeRaw(
          "local",
          "dt:chat:viewer-panel",
          next ? "1" : "0",
        );
      }
      return next;
    });
  }, []);
  /**
   * Force the panel open on its Activity home. Used by the send-gate when the
   * user tries to send while the active capability still needs its config
   * confirmed — the config card lives on the Activity home, so we open the
   * panel and switch to it. Also used when the user picks a capability that
   * needs configuration (see `handleSelectCapability`).
   */
  const viewerPanelRef = useRef<SessionViewerPanelHandle | null>(null);
  const ensureActivityPanelOpen = useCallback(() => {
    setViewerOpen(true);
    viewerPanelRef.current?.focusActivityHome();
  }, [setViewerOpen]);
  const attachmentErrorTimer = useRef<ReturnType<typeof setTimeout> | null>(
    null,
  );
  const [capMenuOpen, setCapMenuOpen] = useState(false);
  const [quizConfig, setQuizConfig] = useState<DeepQuestionFormConfig>({
    ...DEFAULT_QUIZ_CONFIG,
  });
  const [quizValidationErrors, setQuizValidationErrors] = useState<string[]>(
    [],
  );
  const [quizPdf, setQuizPdf] = useState<File | null>(null);
  const [visualizeConfig, setVisualizeConfig] = useState<VisualizeFormConfig>({
    ...DEFAULT_VISUALIZE_CONFIG,
  });
  const [researchConfig, setResearchConfig] = useState<DeepResearchFormConfig>(
    createEmptyResearchConfig(),
  );
  // Capability-config confirmation gate.
  //
  // For capabilities that need explicit configuration (Quiz, Visualize,
  // Research), the user must click *Confirm* in the right-side Activity
  // panel before sending. Any subsequent edit to the underlying config
  // invalidates the confirmation, so the user re-confirms once they've
  // adjusted settings. Capability switches also reset this flag.
  const [capabilityConfigConfirmed, setCapabilityConfigConfirmed] =
    useState(false);
  // What Confirm was pressed on. Null when the flag came from storage.
  const [confirmedQuiz, setConfirmedQuiz] = useState<{
    sessionKey: string;
    paper: QuizPaper[];
  } | null>(null);
  // Per-session persistence of the capability-config form. The form lives
  // in local React state, so anything that remounts the page (browser
  // back/forward to /chat/<id>, URL-driven session swap, etc.) would
  // otherwise wipe a confirmed-and-already-sent setup back to defaults.
  // Storing the form by sessionId in localStorage keeps the selections —
  // and the Confirmed badge — stable for the rest of the session.
  const capabilityConfigStorageKey = useMemo(() => {
    // The route first: until its session loads, the adapter still shows the
    // one before, whose form and confirmation belong to it alone.
    const sid = sessionIdParam || state.sessionId || "";
    return sid ? `dt:chat:capability-config:${sid}` : null;
  }, [state.sessionId, sessionIdParam]);
  const lastHydratedConfigKeyRef = useRef<string | null>(null);
  // Hydrate the form configs on first encounter of each session id, so
  // the user's prior selections come back when they return to a session.
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!capabilityConfigStorageKey) return;
    if (lastHydratedConfigKeyRef.current === capabilityConfigStorageKey) return;
    lastHydratedConfigKeyRef.current = capabilityConfigStorageKey;
    const raw = browserStorage.readRaw("local", capabilityConfigStorageKey);
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw) as {
        quizConfig?: DeepQuestionFormConfig;
        visualizeConfig?: VisualizeFormConfig;
        researchConfig?: DeepResearchFormConfig;
        capabilityConfigConfirmed?: boolean;
      };
      if (parsed.quizConfig) setQuizConfig(parsed.quizConfig);
      if (parsed.visualizeConfig) setVisualizeConfig(parsed.visualizeConfig);
      if (parsed.researchConfig) setResearchConfig(parsed.researchConfig);
      if (typeof parsed.capabilityConfigConfirmed === "boolean") {
        setCapabilityConfigConfirmed(parsed.capabilityConfigConfirmed);
        setConfirmedQuiz(null);
      }
    } catch {
      /* corrupted entry — ignore */
    }
  }, [capabilityConfigStorageKey]);
  const [showSaveModal, setShowSaveModal] = useState(false);
  const [showNotebookPicker, setShowNotebookPicker] = useState(false);
  const [showBookPicker, setShowBookPicker] = useState(false);
  const [showReadingPicker, setShowReadingPicker] = useState(false);
  const [showHistoryPicker, setShowHistoryPicker] = useState(false);
  const [showAgentsPicker, setShowAgentsPicker] = useState(false);
  const [showQuestionBankPicker, setShowQuestionBankPicker] = useState(false);
  // Session persona selector (toolbar chip / `/persona` / @space entry all
  // open the same dropdown). The selection itself lives in the unified chat
  // context (state.personaSelection) so it follows the session.
  const [personaSelectorOpen, setPersonaSelectorOpen] = useState(false);
  const [spaceMenuOpen, setSpaceMenuOpen] = useState(false);
  const [selectedNotebookRecords, setSelectedNotebookRecords] = useState<
    SelectedRecord[]
  >([]);
  const [selectedBookReferences, setSelectedBookReferences] = useState<
    SelectedBookReference[]
  >([]);
  const [selectedReadingReferences, setSelectedReadingReferences] = useState<
    SelectedReadingReference[]
  >([]);
  const [selectedHistorySessions, setSelectedHistorySessions] = useState<
    SelectedHistorySession[]
  >([]);
  // Imported-agent conversation references. Same shape as history sessions —
  // they fold into the same history_references payload (see below), so the
  // backend treats them identically; the separate state only keeps the
  // composer's "My Agents" group distinct from "Chat History".
  const [selectedAgentSessions, setSelectedAgentSessions] = useState<
    SelectedHistorySession[]
  >([]);
  const [selectedQuestionEntries, setSelectedQuestionEntries] = useState<
    SelectedQuestionEntry[]
  >([]);
  const [selectedMemoryFiles, setSelectedMemoryFiles] = useState<
    SpaceMemoryFile[]
  >([]);
  const dragCounter = useRef(0);
  const capMenuRef = useRef<HTMLDivElement>(null);
  const capBtnRef = useRef<HTMLButtonElement>(null);
  const spaceMenuRef = useRef<HTMLDivElement>(null);
  const spaceBtnRef = useRef<HTMLButtonElement>(null);
  const initialLoadRef = useRef(false);
  // Session-loading overlay: shown while navigating from chat-history →
  // session detail. Holds an AbortController so the user can cancel. A
  // session URL starts in this state so the first client paint is the session
  // shell, not the empty-chat home screen (that swap was the CLS source).
  const [sessionLoading, setSessionLoading] = useState(Boolean(sessionIdParam));
  const [loadedSessionId, setLoadedSessionId] = useState<string | null>(null);
  // The transcript and rich-markdown chunks start loading with the session
  // fetch. Keep the loading shell up until both are resident so the message
  // list paints once at full height, instead of growing after the shell drops.
  const [transcriptReady, setTranscriptReady] = useState(!sessionIdParam);
  // Fonts change line metrics. Wait for them before the transcript's first
  // mount so the initial paint and the first auto-scroll pin happen together.
  const [transcriptSettled, setTranscriptSettled] = useState(!sessionIdParam);
  // Give KaTeX a brief head start to avoid a layout shift on fast loads.
  const [mathReady, setMathReady] = useState(false);
  // A load that ended without a session: terminal, and retryable. Kept
  // separate from `sessionLoading` so the overlay can tell "still
  // arriving" apart from "never arrived".
  const [sessionLoadFailed, setSessionLoadFailed] = useState(false);
  const [sendPreflight, setSendPreflight] = useState(false);
  const sendInFlightRef = useRef(false);
  const loadAbortRef = useRef<AbortController | null>(null);
  // Bridge ref: ``ChatComposer`` writes a prefill function into this on
  // mount; ``ChatMessageList`` reads it via ``handlePrefillComposer`` so an
  // ``AskUserOptions`` chip click can drop text into the composer textarea.
  const prefillInputRef = useRef<((text: string) => void) | null>(null);
  const focusComposerRef = useRef<(() => void) | null>(null);
  const handlePrefillComposer = useCallback((text: string) => {
    prefillInputRef.current?.(text);
  }, []);
  useEffect(() => {
    const onReference = (event: Event) => {
      const summary = (event as CustomEvent<string>).detail;
      if (summary) handlePrefillComposer(summary);
    };
    window.addEventListener("deeptutor:reference-background", onReference);
    return () => window.removeEventListener("deeptutor:reference-background", onReference);
  }, [handlePrefillComposer]);
  useEffect(() => {
    if (!state.composerReference) return;
    handlePrefillComposer(state.composerReference);
    clearComposerReference();
  }, [clearComposerReference, handlePrefillComposer, state.composerReference]);

  // A message handed over by another page (Settings' "set up with DeepTutor"
  // button). Prefilled rather than sent: the user reads what will be asked and
  // presses enter themselves. Consumed once, so a refresh does not retype it.
  //
  // Retried on a short bounded schedule rather than fired once: the composer
  // installs its prefill bridge from its own effect, and it is not mounted at
  // all while a session is still loading. A single attempt would land on a null
  // ref and drop the message silently — the user arrives from Settings at an
  // empty box with no idea the button did anything.
  useEffect(() => {
    const pending = consumePendingPrompt();
    if (!pending) return;
    let attempts = 0;
    let timer: ReturnType<typeof setTimeout>;
    const attempt = () => {
      if (prefillInputRef.current) {
        handlePrefillComposer(pending);
        return;
      }
      if (attempts++ >= 20) return; // ~2s, then give up quietly
      timer = setTimeout(attempt, 100);
    };
    timer = setTimeout(attempt, 0);
    return () => clearTimeout(timer);
  }, [handlePrefillComposer]);

  // A clickable node inside an inlined visualization SVG (data-prompt) — and the
  // html widget's sendPrompt bridge — dispatch this window event; mirror it into
  // the composer as a prefilled follow-up (user confirms before sending).
  useEffect(() => {
    const onVizPrompt = (e: Event) => {
      const text = (e as CustomEvent<string>).detail;
      if (typeof text === "string" && text) handlePrefillComposer(text);
    };
    window.addEventListener("dt:visualize-prompt", onVizPrompt);
    return () => window.removeEventListener("dt:visualize-prompt", onVizPrompt);
  }, [handlePrefillComposer]);

  const activeCap = useMemo(
    () =>
      capabilities.find(
        (capability) => capability.value === (state.activeCapability || ""),
      ) ?? getChatCapability(state.activeCapability),
    [capabilities, state.activeCapability],
  );
  // Saved conversations can outlive the capability that created them. Once
  // the catalog is available, resume those conversations with ordinary chat.
  useEffect(() => {
    if (
      !sessionIdParam ||
      state.sessionId !== sessionIdParam ||
      state.isStreaming ||
      isCapabilityCatalogLoading ||
      capabilityCatalogError ||
      !state.activeCapability
    ) return;
    if (!capabilities.some((capability) => capability.value === state.activeCapability)) {
      setCapability(null);
    }
  }, [
    capabilities,
    capabilityCatalogError,
    isCapabilityCatalogLoading,
    sessionIdParam,
    setCapability,
    state.activeCapability,
    state.isStreaming,
    state.sessionId,
  ]);
  const isQuizMode = activeCap.value === "deep_question";
  const isVisualizeMode = activeCap.value === "visualize";
  const isResearchMode = activeCap.value === "deep_research";
  useEffect(() => {
    if (sessionIdParam && state.sessionId === sessionIdParam && state.activeCapability === "immersive_watching") {
      router.replace(watchingRoute(sessionIdParam, state.workspaceId || ""), { scroll: false });
    }
  }, [state.activeCapability, state.sessionId, state.workspaceId, sessionIdParam, router]);
  const capabilityNeedsConfig = capabilityRequiresConfig(activeCap.value);
  const quizPaperAttached = hasPaperAttachment(attachments);
  const attachedPdfName = attachments.find(isPdfAttachment)?.filename ?? null;
  const quizConfigValid =
    quizConfigIssues(quizConfig, Boolean(quizPdf) || quizPaperAttached)
      .length === 0;
  const quizPaper = useMemo(
    () =>
      isQuizMode && quizConfig.mode === "mimic"
        ? mimicPaper(quizPdf, attachments, quizConfig.paper_path)
        : [],
    [attachments, isQuizMode, quizConfig.mode, quizConfig.paper_path, quizPdf],
  );
  // Confirm covers one paper. Files are compared as picked, not by name: a
  // replacement can share it. A reload restores the folder but no file, so a
  // stored confirmation speaks only for a folder.
  const quizPaperRestorable = quizPaper.every((item) => typeof item === "string");
  const quizPaperConfirmed = confirmedQuiz
    ? confirmedQuiz.paper.length === quizPaper.length &&
      confirmedQuiz.paper.every((item, index) => item === quizPaper[index])
    : quizPaperRestorable;
  // A new draft replaces another without a remount. The first send does too,
  // but gives the same conversation its session id.
  const quizConversationConfirmed =
    Boolean(sessionIdParam || state.sessionId) ||
    confirmedQuiz?.sessionKey === state.sessionKey;
  // Dropped, not only hidden: the first paper coming back is a change too.
  const confirmedAnotherQuiz =
    capabilityConfigConfirmed &&
    isQuizMode &&
    !(quizPaperConfirmed && quizConversationConfirmed);
  if (confirmedAnotherQuiz) setCapabilityConfigConfirmed(false);
  const configConfirmed =
    capabilityConfigConfirmed &&
    !confirmedAnotherQuiz &&
    (!isQuizMode || quizConfigValid);
  const restorableConfirmation =
    configConfirmed && (!isQuizMode || quizPaperRestorable);
  // Persist on every change. Write is synchronous and small, and
  // localStorage already de-dupes identical writes at the browser level.
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!capabilityConfigStorageKey) return;
    browserStorage.writeRaw(
      "local",
      capabilityConfigStorageKey,
      JSON.stringify({
        quizConfig,
        visualizeConfig,
        researchConfig,
        capabilityConfigConfirmed: restorableConfirmation,
      }),
    );
  }, [
    capabilityConfigStorageKey,
    quizConfig,
    visualizeConfig,
    researchConfig,
    restorableConfirmation,
  ]);
  const returnedResearchTurnRef = useRef<string | null>(null);

  // Deep Research is a one-shot workflow: once its confirmed-outline turn
  // reaches a terminal event, ordinary composer messages should discuss the
  // report in chat context. Keeping the mode selected caused follow-ups such
  // as "why did this stop?" to become brand-new research outlines. The Retry
  // button still submits the preserved outline explicitly as deep_research.
  useEffect(() => {
    if (state.isStreaming || state.activeCapability !== "deep_research") return;
    const latestAssistant = [...state.messages]
      .reverse()
      .find((message) => message.role === "assistant");
    if (
      !latestAssistant ||
      !shouldReturnToChatAfterResearch(latestAssistant.events)
    ) {
      return;
    }
    const terminal = [...(latestAssistant.events ?? [])]
      .reverse()
      .find((event) => event.type === "done");
    const turnKey = String(terminal?.turn_id || latestAssistant.id || "");
    if (!turnKey || returnedResearchTurnRef.current === turnKey) return;
    returnedResearchTurnRef.current = turnKey;
    setCapability(null);
    setCapabilityConfigConfirmed(false);
  }, [
    setCapability,
    state.activeCapability,
    state.isStreaming,
    state.messages,
  ]);

  // Edit-invalidates-confirm wrappers — flipping any field after the user
  // hit *Confirm* should restore the gate so they re-confirm intentionally.
  // `useCallback` keeps identities stable so the memoized ChatComposer /
  // CapabilityConfigCard don't churn on every keystroke.
  const handleChangeQuizConfig = useCallback((next: DeepQuestionFormConfig) => {
    setQuizConfig(next);
    setQuizValidationErrors([]);
    setCapabilityConfigConfirmed(false);
  }, []);
  const handleUploadQuizPdf = useCallback((file: File | null) => {
    setQuizPdf(file);
    setCapabilityConfigConfirmed(false);
  }, []);
  const handleChangeVisualizeConfig = useCallback(
    (next: VisualizeFormConfig) => {
      setVisualizeConfig(next);
      setCapabilityConfigConfirmed(false);
    },
    [],
  );
  const handleChangeResearchConfig = useCallback(
    (next: DeepResearchFormConfig) => {
      setResearchConfig(next);
      setCapabilityConfigConfirmed(false);
    },
    [],
  );
  const handleConfirmCapabilityConfig = useCallback(() => {
    setCapabilityConfigConfirmed(true);
    setConfirmedQuiz({ sessionKey: state.sessionKey, paper: quizPaper });
  }, [quizPaper, state.sessionKey]);

  // Adopt UI preferences the assistant changed mid-conversation: the browser
  // otherwise keeps serving its own cached language/theme and the user is told
  // "done" while nothing visibly changes.
  useSetupSync(state.messages);
  const hasMessages = state.messages.length > 0;
  const [globalAutoEnabled, setGlobalAutoEnabled] = useState(false);
  useEffect(() => {
    let cancelled = false;
    void apiFetch(apiUrl("/api/settings/chat-auto"))
      .then(async (response) => {
        if (!response.ok) return;
        const data = (await response.json().catch(() => ({}))) as {
          settings?: { capability_routing_enabled?: boolean };
        };
        if (!cancelled) {
          setGlobalAutoEnabled(Boolean(data.settings?.capability_routing_enabled));
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);
  const latestRoute = useMemo(() => {
    for (let index = state.messages.length - 1; index >= 0; index -= 1) {
      const message = state.messages[index];
      if (message.role === "assistant") {
        const fromAssistant =
          message.capabilityRoute ??
          readCapabilityRouteFromEvents(message.events);
        if (fromAssistant) return fromAssistant;
        continue;
      }
      if (message.role === "user") {
        return message.requestSnapshot?.capabilityRoute ?? null;
      }
    }
    return null;
  }, [state.messages]);
  const [dismissedSuggestion, setDismissedSuggestion] = useState<string | null>(null);
  const conversationAutoEnabled = state.autoRoute ?? globalAutoEnabled;
  const [pendingResearchSuggestion, setPendingResearchSuggestion] = useState(false);
  const hasMathContent = useMemo(
    () => state.messages.some((message) => hasMarkdownMath(message.content || "")),
    [state.messages],
  );
  // The scrollport and its auto-scroll pin must appear in the same commit.
  // Otherwise the message count changes while the transcript chunk is still
  // loading, the hook runs with no container, and the first paint is at the
  // top until a later ResizeObserver frame snaps to the bottom.
  const transcriptVisible =
    hasMessages && transcriptReady && (!hasMathContent || mathReady) && transcriptSettled;
  // Read from the conversation, not the URL. Starting a new chat empties the
  // conversation before the route leaves the old session, and a layout keyed on
  // the route paints that gap with the composer at the bottom, then jumps.
  const emptyHome = !hasMessages && !sessionLoading && !sessionLoadFailed;
  const attachmentProcessing = useMemo(
    () => selectAttachmentProcessing(state.messages, state.isStreaming),
    [state.isStreaming, state.messages],
  );
  // A line the user might type next, written by the task model against the
  // conversation's own tail — general prediction, not a question to ask,
  // unlike the mastery/reading composers' hint. Empty conversations already
  // get their own richer suggestions from StarterSuggestions below, so this
  // only ever runs once there is something to continue. Cleared on session
  // switch so a prior chat's guess never lingers as this one's placeholder.
  const [askHint, setAskHint] = useState("");
  useEffect(() => {
    setAskHint("");
  }, [state.sessionId]);
  useEffect(() => {
    if (state.isStreaming || !hasMessages || !state.sessionId) return;
    let cancelled = false;
    void fetchSessionAskHint(state.sessionId).then((hint) => {
      if (!cancelled) setAskHint(hint);
    });
    return () => {
      cancelled = true;
    };
  }, [state.isStreaming, hasMessages, state.sessionId, state.messages.length]);
  // Time-of-day greeting: seeded once on mount from the user's local clock so
  // the heading stays stable while they're on the page. State (not useMemo)
  // because the random pick would otherwise mismatch SSR ↔ client hydration.
  const [welcomeGreeting, setWelcomeGreeting] = useState<string>(
    "What would you like to learn?",
  );
  useEffect(() => {
    const hour = new Date().getHours();
    let bucket: string[];
    if (hour >= 5 && hour < 12) {
      bucket = [
        "Good morning.",
        "Morning — let's learn something.",
        "What would you like to learn?",
      ];
    } else if (hour >= 12 && hour < 17) {
      bucket = [
        "Good afternoon.",
        "Afternoon — what's on your mind?",
        "What would you like to learn?",
      ];
    } else if (hour >= 17 && hour < 22) {
      bucket = [
        "Good evening.",
        "Evening — what shall we explore?",
        "What would you like to learn?",
      ];
    } else {
      bucket = [
        "It's late today.",
        "Burning the midnight oil?",
        "What would you like to learn?",
      ];
    }
    setWelcomeGreeting(bucket[Math.floor(Math.random() * bucket.length)]);
  }, []);
  const screenMessages = useMemo(
    () => onScreenMessages(state.messages, state.selectedBranches),
    [state.messages, state.selectedBranches],
  );
  const firstUserTitle = useMemo(
    () =>
      screenMessages
        .find((msg) => msg.role === "user")
        ?.content.trim()
        .replace(/\s+/g, " ")
        .slice(0, 80) || "",
    [screenMessages],
  );
  const persistedSessionTitle = state.sessionTitle.trim();
  const displaySessionTitle = isPlaceholderSessionTitle(persistedSessionTitle)
    ? firstUserTitle || t("New chat")
    : persistedSessionTitle;
  const canRenameSession = Boolean(state.sessionId);
  const titleInputRef = useRef<HTMLInputElement | null>(null);
  const skipTitleCommitRef = useRef(false);
  const [sessionTitleDraft, setSessionTitleDraft] =
    useState(displaySessionTitle);
  const [sessionTitleEditing, setSessionTitleEditing] = useState(false);
  // In the page bar the title is the conversation crumb (it switches); in
  // place it is the old click-to-rename heading.
  const titleInBar = usePageBarOffers("instance");
  const [sessionTitleSaving, setSessionTitleSaving] = useState(false);
  const [sessionTitleError, setSessionTitleError] = useState<string | null>(
    null,
  );
  useEffect(() => {
    if (sessionTitleEditing) return;
    setSessionTitleDraft(displaySessionTitle);
  }, [displaySessionTitle, sessionTitleEditing]);
  useEffect(() => {
    if (!sessionTitleEditing) return;
    window.requestAnimationFrame(() => {
      titleInputRef.current?.focus();
      titleInputRef.current?.select();
    });
  }, [sessionTitleEditing]);
  const startSessionTitleEdit = useCallback(() => {
    if (!canRenameSession) return;
    skipTitleCommitRef.current = false;
    setSessionTitleError(null);
    setSessionTitleDraft(displaySessionTitle);
    setSessionTitleEditing(true);
  }, [canRenameSession, displaySessionTitle]);

  // The header's "⋯" acts on the open conversation the way its sidebar row
  // does; both read and write the same organization and hear each other
  // through the session-change event.
  const sessionStoreId = state.workspaceId ?? "";
  const { row: sessionOrganization, apply: applySessionOrganization } =
    useSessionOrganization(state.sessionId, sessionStoreId);
  const sessionArchived = Boolean(sessionOrganization?.preferences?.archived);
  const restoreArchivedSession = useCallback(() => {
    const sid = state.sessionId;
    if (!sid) return;
    void updateSessionOrganization(sid, { archived: false }, sessionStoreId)
      .then(applySessionOrganization)
      .catch(() => notify(t("Couldn't update this chat"), { tone: "error" }));
  }, [applySessionOrganization, sessionStoreId, state.sessionId, t]);
  const handleSessionMoved = useCallback(
    (row: SessionDetail) => {
      const destination = row.preferences?.workspace_id || null;
      applySessionOrganization({ ...row, content_workspace_id: destination || "" });
      configureSession({ workspaceId: destination }, state.sessionKey);
      navigateTask(
        sessionRoute({
          ...row,
          message_count: row.messages?.length ?? 0,
          last_message: "",
          content_workspace_id: destination || "",
        }),
        router.push,
      );
    },
    [applySessionOrganization, configureSession, router, state.sessionKey],
  );
  const startNewChat = useCallback(() => {
    newSession({ workspaceId: state.workspaceId });
    navigateTask("/chat", router.push);
  }, [newSession, router, state.workspaceId]);
  const sessionKeyRef = useRef<string | null>(null);
  useLayoutEffect(() => {
    sessionKeyRef.current = state.sessionKey;
    return () => { sessionKeyRef.current = null; };
  }, [state.sessionKey]);
  const handleSessionDeleted = useCallback((deletedSessionId: string) => {
    // The DELETE can resolve after the learner opened another conversation.
    if (sessionKeyRef.current !== deletedSessionId) return;
    cancelSessionTurn(deletedSessionId);
    newSession({ workspaceId: state.workspaceId });
    navigateTask("/chat", router.push);
  }, [cancelSessionTurn, newSession, router, state.workspaceId]);

  // What a side chat opened from the viewer is about: this
  // conversation up to the tip of the branch on screen. Optimistic rows have
  // negative ids and are not on the server yet, so the tip is the last
  // persisted one; none yet means nothing to talk about.
  const viewerConversation = useMemo(() => {
    if (!state.sessionId) return null;
    for (let index = screenMessages.length - 1; index >= 0; index -= 1) {
      const id = screenMessages[index]?.id;
      if (typeof id === "number" && id > 0) {
        return { title: displaySessionTitle, leafMessageId: id, language: state.language };
      }
    }
    return null;
  }, [displaySessionTitle, screenMessages, state.language, state.sessionId]);

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (isPageCovered()) return;
      if (!matchesShortcut(event, SHORTCUTS.sideChat)) return;
      event.preventDefault();
      viewerPanelRef.current?.openSideChatTab();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Little Tutor threads filed under this conversation's messages. The hook
  // refreshes on session-list changes, so a thread's first turn shows up under
  // its message without a reload.
  const { threads, byMessageId: threadsByMessageId } = useSessionThreads(
    state.sessionId,
    state.workspaceId,
  );

  const openMessageThread = useCallback((thread: SessionSummary) => {
    viewerPanelRef.current?.openSideChatThread(thread);
  }, []);

  const deleteMessageThread = useCallback(
    async (thread: SessionSummary) => {
      try {
        await deleteSession(thread.session_id, state.workspaceId || undefined);
        viewerPanelRef.current?.closeSideChatThread(thread.session_id);
      } catch (error) {
        notify(
          error instanceof Error
            ? error.message
            : t("The tutor thread could not be deleted."),
          { tone: "error" },
        );
        throw error;
      }
    },
    [state.workspaceId, t],
  );

  /** Remove a thread from this message without deleting the conversation. */
  const detachMessageThread = useCallback(
    async (thread: SessionSummary) => {
      try {
        await updateSessionOrganization(
          thread.session_id,
          { tutor_source_message_id: null },
          state.workspaceId || undefined,
        );
        // The tab showing this thread may still hold the old anchor; left
        // alone, its next send would file the thread back under the message
        // the learner just detached. A tab already moved by a newer selection
        // keeps that anchor.
        viewerPanelRef.current?.clearSideChatSource(
          thread.session_id,
          thread.preferences?.tutor_source_message_id ?? null,
        );
      } catch (error) {
        notify(
          error instanceof Error
            ? error.message
            : t("The tutor thread could not be detached."),
          { tone: "error" },
        );
        throw error;
      }
    },
    [state.workspaceId, t],
  );
  /** Delete a turn and release any side-chat tab the server detached from it. */
  const handleDeleteTurn = useCallback(
    async (messageId: number | string) => {
      const { detachedThreadIds, deletedMessageIds } = await deleteTurn(messageId);
      for (const threadSessionId of detachedThreadIds) {
        // A turn delete removes a user row and its assistant row. Only forget
        // a tab still filed under one of those rows: a learner may already
        // have selected a newer passage, and that pending anchor must survive.
        for (const deletedMessageId of deletedMessageIds) {
          viewerPanelRef.current?.clearSideChatSource(
            threadSessionId,
            deletedMessageId,
          );
        }
      }
    },
    [deleteTurn],
  );

  const cancelSessionTitleEdit = useCallback(() => {
    skipTitleCommitRef.current = true;
    setSessionTitleDraft(displaySessionTitle);
    setSessionTitleError(null);
    setSessionTitleEditing(false);
  }, [displaySessionTitle]);
  const commitSessionTitleEdit = useCallback(async () => {
    if (skipTitleCommitRef.current) {
      skipTitleCommitRef.current = false;
      return;
    }
    const next = sessionTitleDraft.trim();
    if (!next) {
      setSessionTitleDraft(displaySessionTitle);
      setSessionTitleEditing(false);
      return;
    }
    if (!canRenameSession || next === persistedSessionTitle) {
      setSessionTitleDraft(next || displaySessionTitle);
      setSessionTitleEditing(false);
      return;
    }
    setSessionTitleSaving(true);
    setSessionTitleError(null);
    try {
      await renameSessionTitle(next);
      setSessionTitleEditing(false);
    } catch (error) {
      console.error("Failed to rename session:", error);
      setSessionTitleError(t("Rename failed"));
      titleInputRef.current?.focus();
    } finally {
      setSessionTitleSaving(false);
    }
  }, [
    canRenameSession,
    displaySessionTitle,
    persistedSessionTitle,
    renameSessionTitle,
    sessionTitleDraft,
    t,
  ]);
  const handleSessionTitleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLInputElement>) => {
      // Half-typed pinyin: Enter and Escape belong to the input method. Drawn
      // in place, this input has React's root, the document, as its first
      // listener; the viewer panel's Escape is another one on the same node.
      if (isImeComposing(event)) {
        event.stopPropagation();
        event.nativeEvent.stopImmediatePropagation();
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        void commitSessionTitleEdit();
      } else if (event.key === "Escape") {
        event.preventDefault();
        cancelSessionTitleEdit();
      }
    },
    [cancelSessionTitleEdit, commitSessionTitleEdit],
  );
  const { ref: composerRef, height: composerHeight } =
    useMeasuredHeight<HTMLDivElement>();
  const researchValidation = useMemo(
    () => validateResearchConfig(researchConfig),
    [researchConfig],
  );
  const notebookReferenceGroups = useMemo(() => {
    const groups = new Map<string, { notebookName: string; count: number }>();
    selectedNotebookRecords.forEach((record) => {
      const existing = groups.get(record.notebookId);
      if (existing) {
        existing.count += 1;
      } else {
        groups.set(record.notebookId, {
          notebookName: record.notebookName,
          count: 1,
        });
      }
    });
    return Array.from(groups.entries()).map(([notebookId, value]) => ({
      notebookId,
      ...value,
    }));
  }, [selectedNotebookRecords]);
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
  const bookReferencesPayload = useMemo(
    () => selectedBooksToPayload(selectedBookReferences),
    [selectedBookReferences],
  );
  const readingReferencesPayload = useMemo(
    () => selectedReadingsToPayload(selectedReadingReferences),
    [selectedReadingReferences],
  );
  // Chat-history and imported-agent references are both just session ids and
  // share one backend field. Merge + de-dupe them here.
  const historyReferencesPayload = useMemo(
    () =>
      Array.from(
        new Set([
          ...selectedHistorySessions.map((session) => session.sessionId),
          ...selectedAgentSessions.map((session) => session.sessionId),
        ]),
      ),
    [selectedHistorySessions, selectedAgentSessions],
  );
  const questionNotebookReferencesPayload = useMemo(
    () => selectedQuestionEntries.map((entry) => entry.id),
    [selectedQuestionEntries],
  );
  const memoryReferencesPayload = useMemo(
    () => [...selectedMemoryFiles],
    [selectedMemoryFiles],
  );
  const { modalMessages: chatSaveMessages, payload: chatSavePayload } =
    useMemo(
      () =>
        buildConversationNotebookSave(state.messages, {
          source: "chat",
          fallbackTitle: "Chat Session",
          activeCapability: state.activeCapability,
          language: state.language,
          sessionId: state.sessionId,
          selectedBranches: state.selectedBranches,
          isStreaming: state.isStreaming,
        }),
      [
        state.activeCapability,
        state.isStreaming,
        state.language,
        state.messages,
        state.selectedBranches,
        state.sessionId,
      ],
    );
  const lastMessage = state.messages[state.messages.length - 1];
  const {
    containerRef: messagesContainerRef,
    endRef: messagesEndRef,
    shouldAutoScrollRef,
    scrollToBottom,
    handleScroll: handleMessagesScroll,
  } = useChatAutoScroll({
    hasMessages: transcriptVisible,
    isStreaming: state.isStreaming,
    composerHeight,
    messageCount: state.messages.length,
    lastMessageContent: lastMessage?.content,
    lastEventCount: lastMessage?.events?.length,
  });

  const onResourceMessageUnavailable = useCallback(() => {
    notify(t("The original message could not be found."), { tone: "error" });
  }, [t]);
  useResourceMessageNavigation({
    targetId: targetMessageId,
    routeSessionId: sessionIdParam,
    loadedSessionId: loadedSessionId === "" ? null :
      sessionIdParam === state.sessionId && !sessionLoading && !sessionLoadFailed
        ? sessionIdParam : loadedSessionId,
    sessionId: state.sessionId,
    sessionKey: state.sessionKey,
    messages: state.messages,
    selectedBranches: state.selectedBranches,
    mounted: transcriptVisible && !sessionLoading && !sessionLoadFailed,
    containerRef: messagesContainerRef,
    shouldAutoScrollRef,
    setNavigationBranches,
    onUnavailable: onResourceMessageUnavailable,
  });

  // ─── Turn navigator ───
  // One tick per question the user asked, rendered in the transcript's
  // left gutter (see ``TurnNavigator``). The outline is derived from the
  // same visible-path walk the message list uses, so switching an edit
  // branch reshapes both together.
  const visiblePath = useMemo(
    () => buildVisiblePath(state.messages, state.selectedBranches).messages,
    [state.messages, state.selectedBranches],
  );
  const chatOutline = useMemo(() => buildVisibleChatOutline(visiblePath), [visiblePath]);
  /** Bring a question back on screen and mark where the user landed. */
  const jumpToTurn = useCallback(
    (key: string) => {
      const container = messagesContainerRef.current;
      // 56 px clears the scrollport's top fade so the bubble lands fully
      // opaque rather than half-dissolved under the mask.
      if (scrollToChatTurn(container, key, { topOffset: 56, flash: true })) {
        // Release the streaming pin: otherwise the next content delta snaps
        // the reader straight back to the bottom they just left.
        shouldAutoScrollRef.current = false;
      }
    },
    [messagesContainerRef, shouldAutoScrollRef],
  );
  /** Leave history and start following the live end of the turn again. */
  const resumeFollowingLatest = useCallback(() => {
    shouldAutoScrollRef.current = true;
    scrollToBottom("instant");
  }, [scrollToBottom, shouldAutoScrollRef]);

  /* A card waiting on the user is the one thing that MUST be on screen: the
     turn cannot continue until they act on it. Reading the question that
     precedes it normally scrolls up, which releases the streaming pin — so a
     quiz card would appear below the fold, under the composer, and the
     conversation looked stalled. Re-arm the pin and land on the card. */
  /* Two questions, and a mastery card answers them differently. It must be on
     screen — it is the learner's move — but it did not pause its turn, so
     their next message is a new turn, not a reply into a finished one. Hence
     the wider predicate for the pin and the pause-only one for routing. */
  const awaitingUserCard = hasPendingUserCard(lastMessage?.events);
  const awaitingUserReply =
    hasPendingAskUser(lastMessage?.events) ||
    hasPendingResearchConfirm(lastMessage?.events);
  const displayedKeyRef = useRef<string | null>(state.sessionKey);
  useEffect(() => {
    displayedKeyRef.current = state.sessionKey;
    return () => { displayedKeyRef.current = null; };
  }, [state.sessionKey]);
  useEffect(() => {
    if (!awaitingUserCard) return;
    shouldAutoScrollRef.current = true;
    // One frame later: the card has to be laid out before the bottom it
    // defines exists.
    const frame = requestAnimationFrame(() => scrollToBottom("instant"));
    return () => cancelAnimationFrame(frame);
  }, [awaitingUserCard, scrollToBottom, shouldAutoScrollRef]);

  // Deliberately does not catch. `CopyActionButton` renders 已复制 off this
  // promise resolving, so swallowing the failure here is what made the button
  // announce a success that never happened — to screen readers included.
  const copyAssistantMessage = useCallback(
    (content: string) => copyText(content),
    [],
  );
  /* ---- URL-driven session loading ---- */

  const navigateToHome = useCallback(() => {
    router.replace(scopedUrl("/chat"), { scroll: false });
  }, [router]);

  /** Abort in-flight load + navigate home. */
  const cancelSessionLoad = useCallback(() => {
    loadAbortRef.current?.abort();
    loadAbortRef.current = null;
    setSessionLoading(false);
    setSessionLoadFailed(false);
    navigateToHome();
  }, [navigateToHome]);

  /**
   * Shared helper: kick off a load. The user can cancel via the ✕ button.
   *
   * A session we already hold in memory is painted right away and refreshed
   * in the background — switching back to a conversation read earlier in this
   * visit costs nothing, and the overlay is reserved for the case where we
   * genuinely have nothing to show.
   *
   * The wait is bounded. A fetch that never settles used to leave the overlay
   * spinning forever with no way out but abandoning the conversation, and a
   * fetch that *failed* used to replace the URL with /chat — dropping the
   * session id, so a transient error read as "my history is gone". Both now
   * end in the same terminal, retryable state with the id still in the URL.
   */
  const startSessionLoad = useCallback(
    (sid: string) => {
      loadAbortRef.current?.abort();
      const ctrl = new AbortController();
      loadAbortRef.current = ctrl;
      const cached = showCachedSession(sid);
      // An empty id marks an in-flight revalidation, including cached sessions.
      setLoadedSessionId("");
      setSessionLoading(!cached);
      setSessionLoadFailed(false);

      // Aborting is how the timeout stops waiting, so it has to be
      // distinguishable from the user's ✕ and from a newer load taking over:
      // those two own the resulting state, a timeout does not.
      let timedOut = false;
      const timeout = setTimeout(() => {
        timedOut = true;
        ctrl.abort();
      }, SESSION_LOAD_TIMEOUT_MS);

      void loadSession(sid, { signal: ctrl.signal, revalidate: cached })
        .then(() => {
          clearTimeout(timeout);
          if (!ctrl.signal.aborted) {
            loadAbortRef.current = null;
            setLoadedSessionId(sid);
            setSessionLoading(false);
            // Settle at the bottom once the transcript is really laid out.
            // The layout-effect pin runs as the messages first render, when
            // lazily-loaded images (ChatMessages `loading="lazy"`) and the
            // `next/dynamic` capability viewers have not contributed their
            // heights yet, so its `scrollHeight` is short and the viewport
            // stops above the true bottom. One frame later those are in.
            //
            // Only on a cold open. A cached session is already painted at
            // the bottom and this resolves after a background revalidate —
            // re-arming there would yank a reader who had scrolled up.
            if (!cached && targetMessageIdRef.current === null) {
              shouldAutoScrollRef.current = true;
              requestAnimationFrame(() => {
                requestAnimationFrame(() => {
                  // A newer session may have superseded this one while the
                  // two frames elapsed; that load owns the viewport now.
                  if (!ctrl.signal.aborted) scrollToBottom("instant");
                });
              });
            }
          }
        })
        .catch(() => {
          clearTimeout(timeout);
          const surface = shouldSurfaceLoadFailure({
            aborted: ctrl.signal.aborted,
            timedOut,
            cached,
          });
          // A newer load (or the user's ✕) owns the state from here, and a
          // failed background refresh leaves the cached copy on screen.
          if (!surface) {
            if (cached && (!ctrl.signal.aborted || timedOut)) setLoadedSessionId(sid);
            return;
          }
          loadAbortRef.current = null;
          setSessionLoading(false);
          setSessionLoadFailed(true);
        });
    },
    [loadSession, showCachedSession, scrollToBottom, shouldAutoScrollRef],
  );

  const retrySessionLoad = useCallback(() => {
    if (sessionIdParam) startSessionLoad(sessionIdParam);
  }, [sessionIdParam, startSessionLoad]);

  // Initial mount — load the session from the URL.
  // Uses a ref-based flag so Strict Mode double-mount doesn't break the flow:
  // when React tears down + re-mounts in dev, we reset initialLoadRef in
  // cleanup so the second mount restarts the load cleanly. The shared
  // adapter outlives this page, so discard any late result on unmount.
  useEffect(() => {
    if (!sessionIdParam) {
      setTranscriptReady(true);
      return;
    }
    let alive = true;
    setTranscriptReady(false);
    // Start both chunks with the fetch, not after it. The loading shell stays
    // up until they resolve, so the transcript cannot paint empty rows and
    // grow its code/markdown blocks into the viewport afterwards.
    void Promise.all([
      import("@/features/chat/messages"),
      preloadRichMarkdownRenderer(),
    ])
      .then(() => {
        if (alive) setTranscriptReady(true);
      })
      .catch(() => {
        // A failed chunk falls through to the Suspense fallback; never leave
        // the session shell spinning forever.
        if (alive) setTranscriptReady(true);
      });
    return () => {
      alive = false;
    };
  }, [sessionIdParam]);

  useEffect(() => {
    if (!hasMathContent) {
      setMathReady(true);
      return;
    }
    setMathReady(false);
    let alive = true;
    const reveal = () => {
      if (alive) setMathReady(true);
    };
    // RichMarkdownRenderer can show the source while KaTeX keeps loading.
    const deadline = window.setTimeout(reveal, 250);
    const mathSettled = () => {
      window.clearTimeout(deadline);
      reveal();
    };
    void preloadMarkdownMath().then(mathSettled, mathSettled);
    return () => {
      alive = false;
      window.clearTimeout(deadline);
    };
  }, [hasMathContent]);

  useEffect(() => {
    if (!hasMessages || !transcriptReady) return;
    let alive = true;
    setTranscriptSettled(false);
    const settle = async () => {
      try {
        await document.fonts?.ready;
      } catch {
        // Font loading failed; still show the transcript.
      }
      await new Promise((resolve) => requestAnimationFrame(resolve));
      await new Promise((resolve) => requestAnimationFrame(resolve));
      if (alive) setTranscriptSettled(true);
    };
    void settle();
    return () => {
      alive = false;
    };
  }, [hasMessages, transcriptReady]);

  useEffect(() => {
    if (initialLoadRef.current) return;
    initialLoadRef.current = true;
    if (sessionIdParam) {
      startSessionLoad(sessionIdParam);
    } else {
      newSession({ workspaceId: requestedWorkspaceId });
    }
    return () => {
      initialLoadRef.current = false;
      loadAbortRef.current?.abort();
      loadAbortRef.current = null;
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // When URL param changes (sidebar navigation), load the corresponding session
  const prevWorkspaceParam = useRef(requestedWorkspaceId);
  useEffect(() => {
    if (prevWorkspaceParam.current === requestedWorkspaceId) return;
    prevWorkspaceParam.current = requestedWorkspaceId;
    if (!sessionIdParam && state.workspaceId !== requestedWorkspaceId) {
      newSession({ workspaceId: requestedWorkspaceId });
    }
  }, [requestedWorkspaceId, sessionIdParam, newSession, state.workspaceId]);

  const prevSessionIdParam = useRef(sessionIdParam);
  useEffect(() => {
    if (sessionIdParam === prevSessionIdParam.current) return;
    prevSessionIdParam.current = sessionIdParam;
    // Abort any in-flight session load from the previous param
    loadAbortRef.current?.abort();
    loadAbortRef.current = null;
    if (sessionIdParam) {
      if (sessionIdParam === state.sessionId) {
        setSessionLoading(false);
        setSessionLoadFailed(false);
        return;
      }
      startSessionLoad(sessionIdParam);
    } else {
      newSession({ workspaceId: requestedWorkspaceId });
      setSessionLoading(false);
      setSessionLoadFailed(false);
    }
  }, [sessionIdParam, startSessionLoad, newSession, state.sessionId, requestedWorkspaceId]);

  // When a new session_id is assigned by the server, update the URL
  useEffect(() => {
    if (
      state.sessionId &&
      !sessionIdParam &&
      state.sessionId !== entrySessionId.current
    ) {
      router.replace(scopedUrl(`/chat/${encodeURIComponent(state.sessionId)}`, state.workspaceId || ""), {
        scroll: false,
      });
    }
  }, [state.sessionId, state.workspaceId, sessionIdParam, router]);

  useEffect(() => {
    setActiveSessionId(state.sessionId || sessionIdParam || null);
  }, [state.sessionId, sessionIdParam, setActiveSessionId]);

  const refreshKnowledgeBases = useCallback(
    async (options?: { force?: boolean }) => {
      const request = ++knowledgeBasesRequest.current;
      setKnowledgeBasesLoaded(false);
      setKnowledgeBasesFailed(false);
      try {
        const list = await listKnowledgeBases({ force: options?.force });
        if (request !== knowledgeBasesRequest.current) return;
        setKnowledgeBases(list);
        setKnowledgeBasesWorkspace(requestedWorkspaceId);
        setKnowledgeBasesLoaded(true);
      } catch {
        if (request !== knowledgeBasesRequest.current) return;
        setKnowledgeBasesLoaded(false);
        setKnowledgeBasesFailed(true);
        setKnowledgeBases([]);
      }
    },
    [requestedWorkspaceId],
  );

  /* Load KBs.
   *
   * Switching sessions remounts this page (the session id is a route
   * segment), so these mount-time loads run again on every switch. They read
   * through the shared client cache rather than forcing a refetch: forcing
   * would put a handful of session-independent requests on the wire in
   * parallel with the session fetch itself, and they'd compete for the same
   * six connections — that, not the conversation's length, is what used to
   * make opening a chat feel slow. The focus/visibility listener below is
   * what keeps these values fresh. */
  useEffect(() => {
    void refreshKnowledgeBases();
  }, [refreshKnowledgeBases]);

  useEffect(() => {
    if (!knowledgeBasesLoaded || sessionIdParam || state.sessionId ||
        state.knowledgeBasesInitialized || state.workspaceId !== requestedWorkspaceId ||
        knowledgeBasesWorkspace !== requestedWorkspaceId) return;
    const candidates = knowledgeBases.filter((kb) => kb.available !== false &&
      kb.metadata?.type !== "subagent");
    const selected = candidates.length === 1 && candidates[0].is_default &&
      candidates[0].status === "ready" ? [knowledgeBaseRef(candidates[0])] : [];
    initializeKBs(state.sessionKey, state.workspaceId, selected);
  }, [knowledgeBases, knowledgeBasesLoaded, knowledgeBasesWorkspace, requestedWorkspaceId,
    sessionIdParam, state.sessionId, state.sessionKey, state.workspaceId,
    state.knowledgeBasesInitialized, initializeKBs]);

  // A physical KB delete does not cascade into persisted session preferences.
  // Reconcile only after a successful fetch: an empty result then means every
  // KB was deleted, while a failed request must keep the existing selection.
  useEffect(() => {
    if (!knowledgeBasesLoaded || knowledgeBasesWorkspace !== requestedWorkspaceId ||
        state.workspaceId !== requestedWorkspaceId) return;
    const selected = state.knowledgeBases;
    const pruned = selected.filter((name) => knowledgeBaseSetHas(availableKbNames, name));
    if (pruned.length !== selected.length) setKBs(pruned);
  }, [availableKbNames, knowledgeBasesLoaded, knowledgeBasesWorkspace, requestedWorkspaceId,
    state.workspaceId, state.knowledgeBases, setKBs]);

  const refreshUserEnabledTools = useCallback(
    async (options?: { force?: boolean }) => {
      try {
        const list = await getEnabledOptionalTools({ force: options?.force });
        setUserEnabledTools(list);
      } catch {
        setUserEnabledTools([]);
      }
    },
    [],
  );

  /* Load user tool prefs */
  useEffect(() => {
    void refreshUserEnabledTools();
  }, [refreshUserEnabledTools]);

  useEffect(() => {
    if (state.llmSelection || !activeLLMDefault) return;
    setLLMSelection(activeLLMDefault);
  }, [activeLLMDefault, setLLMSelection, state.llmSelection]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const refresh = () => {
      void refreshKnowledgeBases({ force: true });
      void refreshLLMOptions({ force: true, background: true });
      // Picks up toggles the user changed in another tab (/settings#tools).
      invalidateEnabledOptionalToolsCache();
      void refreshUserEnabledTools({ force: true });
    };
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") refresh();
    };
    const unsubscribe = subscribeLLMOptionsInvalidation(() => {
      void refreshLLMOptions({ background: true });
    });
    window.addEventListener("focus", refresh);
    window.addEventListener("pageshow", refresh);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      unsubscribe();
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pageshow", refresh);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [refreshKnowledgeBases, refreshLLMOptions, refreshUserEnabledTools]);

  /* Composer setup requested by the URL that opened this page. Runs once:
     from here on the composer is the user's to change. */
  useEffect(() => {
    if (typeof window === "undefined" || launchIntentAppliedRef.current) return;
    const intent = readChatLaunchIntent(window.location.search);
    // Capability identity is backend-owned. Do not resolve a deep link against
    // the temporary chat-only fallback while the catalog request is in flight.
    if (intent.capability !== null && isCapabilityCatalogLoading) return;
    launchIntentAppliedRef.current = true;
    if (intent.capability !== null) handleSelectCapability(intent.capability);
    else if (intent.tools.length) {
      const valid = intent.tools.filter((t): t is ToolName =>
        ALL_TOOLS.some((d) => d.name === t),
      );
      if (valid.length) setTools(Array.from(new Set(valid)));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isCapabilityCatalogLoading]);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      const t = e.target as Node;
      if (
        capMenuRef.current &&
        !capMenuRef.current.contains(t) &&
        capBtnRef.current &&
        !capBtnRef.current.contains(t)
      )
        setCapMenuOpen(false);
      if (
        spaceMenuRef.current &&
        !spaceMenuRef.current.contains(t) &&
        spaceBtnRef.current &&
        !spaceBtnRef.current.contains(t)
      )
        setSpaceMenuOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  // Keep state.enabledTools = (user's toggleable set) ∩ (capability's allowed
  // set). Re-runs when the user flips a toggle in /settings#tools or when
  // the active capability changes. The composer no longer owns this — the
  // /settings#tools page is the single switchboard.
  useEffect(() => {
    if (userEnabledTools === null) return;
    const allowed = new Set(activeCap.allowedTools);
    const next = userEnabledTools.filter((tool) =>
      allowed.has(tool as ToolName),
    );
    const current = state.enabledTools;
    const same =
      current.length === next.length &&
      current.every((tool, idx) => tool === next[idx]);
    if (!same) setTools(next);
  }, [activeCap.allowedTools, setTools, state.enabledTools, userEnabledTools]);

  /* ---- handlers ---- */

  const handleSelectCapability = useCallback(
    (value: string) => {
      const cap =
        capabilities.find((capability) => capability.value === value) ??
        capabilities[0] ??
        getChatCapability("");
      setCapability(cap.value || null);
      // Picking a capability that needs configuration (Quiz / Visualize /
      // Research) brings up its config card. Only this explicit switch does
      // it: a session that loads or reloads already in such a mode keeps the
      // panel as the user left it instead of covering the conversation.
      if (capabilityRequiresConfig(cap.value) && !capabilityNeedsConfig) {
        ensureActivityPanelOpen();
      }
      // Per-capability tool selection now derives from the user's saved
      // settings (/settings#tools) intersected with the capability's
      // allow-list.
      const baseline =
        userEnabledTools === null ? cap.allowedTools : userEnabledTools;
      const enabledToolsForCap = baseline.filter((tool) =>
        cap.allowedTools.includes(tool as ToolName),
      );
      setTools(enabledToolsForCap);
      // Switching capability invalidates any prior config confirmation —
      // the new capability has its own form that needs explicit confirm.
      setCapabilityConfigConfirmed(false);
      setCapMenuOpen(false);
      // A saved create mode only works on the plain chat loop (`cap.value`
      // empty); any other mode drops it.
      if (cap.value) setCreateTarget(null);
    },
    [
      capabilities,
      capabilityNeedsConfig,
      ensureActivityPanelOpen,
      setCapability,
      setTools,
      setCreateTarget,
      userEnabledTools,
    ],
  );

  const fileToAttachment = fileToPendingAttachment;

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

  const removeAttachment = useCallback((index: number) => {
    setAttachments((prev) => prev.filter((_, i) => i !== index));
  }, []);

  // Answers attached from an inline card. Sent messages win until the learner
  // attaches a fresher answer to the next draft.
  const inlineAnswers = useMemo(() => {
    const attached = new Map<string, InlineAnswer>();
    for (const message of state.messages) {
      for (const attachment of message.attachments ?? []) {
        const payload = readAnswerAttachment(attachment);
        if (!payload) continue;
        attached.set(inlineAnswerKey(payload.question_id, payload.source_message_id), {
          ...payload,
          messageId: message.id,
        });
      }
    }
    for (const attachment of attachments) {
      const payload = readAnswerAttachment(attachment);
      if (!payload) continue;
      attached.set(inlineAnswerKey(payload.question_id, payload.source_message_id), {
        ...payload,
        messageId: undefined,
      });
    }
    return attached;
  }, [state.messages, attachments]);

  const attachInlineAnswer = useCallback((payload: AnswerAttachmentPayload) => {
    setAttachments((prev) => {
      const key = inlineAnswerKey(payload.question_id, payload.source_message_id);
      const kept = prev.filter((attachment) => {
        const existing = readAnswerAttachment(attachment);
        return (
          !existing ||
          inlineAnswerKey(existing.question_id, existing.source_message_id) !== key
        );
      });
      return [...kept, answerAttachment(payload)];
    });
  }, []);

  const inlineAnswersValue = useMemo(
    () => ({ attached: inlineAnswers, attach: attachInlineAnswer }),
    [inlineAnswers, attachInlineAnswer],
  );

  const handlePreviewPendingAttachment = useCallback(
    (index: number) => {
      const a = attachments[index];
      if (!a) return;
      setPreviewDrawerOpened(true);
      setPreviewSource({
        filename: a.filename,
        mimeType: a.mimeType,
        type: a.type,
        base64: a.base64,
        size: a.size,
      });
    },
    [attachments],
  );

  // Fold all messages once per state.messages change to power the
  // SessionActivityPanel on the right (tools, KBs, space refs, attachments).
  const sessionActivity = useMemo(
    () =>
      buildSessionActivity(state.messages, {
        availableKbNames: knowledgeBasesLoaded ? availableKbNames : undefined,
      }),
    [state.messages, availableKbNames, knowledgeBasesLoaded],
  );

  // Context-window readout for the composer chip: the newest turn that was
  // actually measured. Walking newest-first is what keeps the number steady
  // while a new turn streams — the in-flight assistant message has no result
  // event yet, so the walk falls through to the last completed turn and the
  // chip flips exactly once, when the new measurement lands.
  const contextBudget = useContextBudget(visiblePath);
  const budgetLeaf = tipMessageId(visiblePath);

  /**
   * Capability-config card rendered at the bottom of the Activity panel.
   *
   * Returns null for capabilities that don't need explicit configuration
   * (Chat / Solve) — the Activity panel falls back to its standard
   * sections (tools, KBs, space, attachments) plus the empty-state card.
   *
   * For Quiz / Animator / Visualize / Research, we wrap the matching bare
   * ConfigPanel in a `CapabilityConfigCard` that provides the header,
   * Confirm button, and validation-error display. The Confirm gate is
   * wired through `capabilityConfigConfirmed` / `handleConfirmCapabilityConfig`.
   */
  const capabilityConfigSection = useMemo(() => {
    if (!capabilityNeedsConfig) return null;
    if (isQuizMode) {
      return (
        <CapabilityConfigCard
          capability="deep_question"
          confirmed={configConfirmed}
          canConfirm={quizConfigValid && quizValidationErrors.length === 0}
          validationErrors={quizValidationErrors}
          onConfirm={handleConfirmCapabilityConfig}
        >
          <QuizConfigPanel
            value={quizConfig}
            onChange={handleChangeQuizConfig}
            uploadedPdf={quizPdf}
            onUploadPdf={handleUploadQuizPdf}
            paperAttached={quizPaperAttached}
            attachedPdfName={attachedPdfName}
          />
        </CapabilityConfigCard>
      );
    }
    if (isVisualizeMode) {
      return (
        <CapabilityConfigCard
          capability="visualize"
          confirmed={capabilityConfigConfirmed}
          canConfirm
          onConfirm={handleConfirmCapabilityConfig}
        >
          <VisualizeConfigPanel
            value={visualizeConfig}
            onChange={handleChangeVisualizeConfig}
          />
        </CapabilityConfigCard>
      );
    }
    // Research: forward validation errors so the user sees what's missing
    // before they hit Confirm. `canConfirm` only flips false when there's
    // an actual error (e.g. mode/depth not selected).
    const researchErrorMessages = Object.values(researchValidation.errors);
    return (
      <CapabilityConfigCard
        capability="deep_research"
        confirmed={capabilityConfigConfirmed}
        canConfirm={researchErrorMessages.length === 0}
        validationErrors={researchErrorMessages}
        onConfirm={handleConfirmCapabilityConfig}
      >
        <ResearchConfigPanel
          value={researchConfig}
          errors={researchValidation.errors}
          onChange={handleChangeResearchConfig}
        />
      </CapabilityConfigCard>
    );
  }, [
    capabilityNeedsConfig,
    isQuizMode,
    isVisualizeMode,
    capabilityConfigConfirmed,
    configConfirmed,
    handleConfirmCapabilityConfig,
    quizConfig,
    quizConfigValid,
    quizPaperAttached,
    attachedPdfName,
    quizValidationErrors,
    quizPdf,
    handleChangeQuizConfig,
    handleUploadQuizPdf,
    visualizeConfig,
    handleChangeVisualizeConfig,
    researchConfig,
    researchValidation.errors,
    handleChangeResearchConfig,
  ]);

  // Clicking an attachment (from the Activity home or from a chat message)
  // routes into the panel as a new file tab. It auto-opens and the
  // preference is persisted so a follow-up click feels instant.
  const handlePreviewMessageAttachment = useCallback((a: MessageAttachment) => {
    viewerPanelRef.current?.openFileTab(a);
  }, []);

  // Event-delegated link interception inside the messages container. When
  // the user clicks an http(s) link in an assistant message, we open it as
  // a Viewer tab instead of letting the browser navigate / open a new tab.
  // Cmd/ctrl/shift + click keep their standard meaning (open in browser).
  const handleMessagesClick = useCallback((event: React.MouseEvent) => {
    if (event.defaultPrevented) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
      return;
    if (event.button !== 0) return;
    const target = event.target as HTMLElement | null;
    if (!target) return;
    const anchor = target.closest<HTMLAnchorElement>("a[href]");
    if (!anchor) return;
    const href = anchor.getAttribute("href");
    if (!href) return;
    if (!/^https?:\/\//i.test(href)) return;
    event.preventDefault();
    viewerPanelRef.current?.openWebTab(href);
  }, []);

  const handleMessagesSelection = useCallback(() => {
    const container = messagesContainerRef.current;
    const selection = window.getSelection();
    if (
      !container ||
      !selection ||
      selection.isCollapsed ||
      !selection.rangeCount
    ) {
      setSelectedPassage(null);
      return;
    }
    const range = selection.getRangeAt(0);
    if (!container.contains(range.commonAncestorContainer)) {
      setSelectedPassage(null);
      return;
    }
    const text = textFromDomSelection(selection);
    // Only text inside a message: not the trace chrome around it.
    const inMessage = (node: Node | null) =>
      Boolean(
        (node instanceof HTMLElement ? node : node?.parentElement)?.closest(
          "[data-chat-message-id]",
        ),
      );
    if (text.length < 2 || !inMessage(selection.anchorNode) || !inMessage(selection.focusNode)) {
      setSelectedPassage(null);
      return;
    }
    const rects = range.getClientRects();
    const rect =
      rects.length > 0
        ? rects[rects.length - 1]
        : range.getBoundingClientRect();
    // The selection may span messages; the anchor is where the learner
    // started, so that is the message the follow-up is filed under.
    const anchorElement =
      selection.anchorNode instanceof HTMLElement
        ? selection.anchorNode
        : selection.anchorNode?.parentElement;
    const rawMessageId =
      anchorElement
        ?.closest("[data-chat-message-id]")
        ?.getAttribute("data-chat-message-id") ?? "";
    const messageId = /^-?\d+$/.test(rawMessageId)
      ? Number(rawMessageId) > 0
        ? Number(rawMessageId)
        : null
      : rawMessageId || null;
    setSelectedPassage({
      text,
      anchor: { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom },
      messageId,
    });
  }, [messagesContainerRef]);

  const dismissSelectedPassage = useCallback(() => {
    setSelectedPassage(null);
    window.getSelection()?.removeAllRanges();
  }, []);

  // The actions follow the selection: they go when it is cleared from
  // anywhere (a click outside the transcript never reaches the handler
  // above), and move with it when the transcript scrolls.
  const passageShown = selectedPassage !== null;
  useEffect(() => {
    if (!passageShown) return;
    const onSelectionChange = () => {
      if (window.getSelection()?.isCollapsed ?? true) setSelectedPassage(null);
    };
    document.addEventListener("selectionchange", onSelectionChange);
    window.addEventListener("scroll", handleMessagesSelection, true);
    return () => {
      document.removeEventListener("selectionchange", onSelectionChange);
      window.removeEventListener("scroll", handleMessagesSelection, true);
    };
  }, [passageShown, handleMessagesSelection]);

  // "Add to chat": the passage rides the next message as a quote.
  const addSelectedPassageToChat = useCallback(() => {
    const quote = selectedPassage ? quoteAttachment(selectedPassage.text) : null;
    if (quote) {
      setAttachments((prev) =>
        prev.some((item) => isQuoteAttachment(item) && item.text === quote.text)
          ? prev
          : [...prev, quote],
      );
      focusComposerRef.current?.();
    }
    dismissSelectedPassage();
  }, [dismissSelectedPassage, selectedPassage]);

  const askAboutSelectedPassage = useCallback(
    (responder: SideChatResponder) => {
      if (selectedPassage) {
        viewerPanelRef.current?.openSideChatTab({
          responder,
          quote: selectedPassage.text,
          sourceMessageId: selectedPassage.messageId,
        });
      }
      dismissSelectedPassage();
    },
    [dismissSelectedPassage, selectedPassage],
  );

  const handleMessagesCopy = useCallback(
    (event: React.ClipboardEvent<HTMLDivElement>) => {
      const selection = window.getSelection();
      const container = messagesContainerRef.current;
      if (!selection || !container || selection.isCollapsed) return;
      if (
        !selection.rangeCount ||
        !container.contains(selection.getRangeAt(0).commonAncestorContainer)
      ) {
        return;
      }
      // Clipboard data must be written synchronously. The Markdown loader
      // already has KaTeX available once the transcript displays formulas.
      const math = encodeChatMathSelection(
        selection.getRangeAt(0),
        getMarkdownMathPlugins()?.renderToString,
      );
      if (math) {
        event.clipboardData.setData("text/plain", math.plain);
        event.clipboardData.setData(CHAT_MATH_CLIPBOARD_TYPE, math.custom);
        event.preventDefault();
        return;
      }
      const remapped = textFromDomSelection(selection);
      const raw = normalizeSelectedText(selection.toString());
      if (!remapped || remapped === raw) return;
      event.clipboardData.setData("text/plain", remapped);
      event.preventDefault();
    },
    [messagesContainerRef],
  );

  const handleClosePreview = useCallback(() => {
    setPreviewSource(null);
  }, []);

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
    if (dragCounter.current === 0) setDragging(false);
  }, []);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  const handleAddFiles = useCallback(
    async (files: File[]) => {
      const accepted = filterAndReportFiles(files);
      if (!accepted.length) return;
      const next = await Promise.all(accepted.map(fileToAttachment));
      setAttachments((prev) => [...prev, ...next]);
    },
    [fileToAttachment, filterAndReportFiles],
  );

  const handleDrop = useCallback(
    async (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragging(false);
      dragCounter.current = 0;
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

  // Connected subagents are stored as ``type: subagent`` KBs. Derive the
  // selected one before the send callback so the callback can depend on the
  // current selection instead of capturing an undeclared-later value. The
  // selection holds each agent's KB ref (``account:kb:<name>`` inside a
  // workspace); the composer shows its name.
  const agents = useMemo(() => connectedAgents(knowledgeBases), [knowledgeBases]);
  const agentRefSet = useMemo(
    () => new Set(agents.map((agent) => knowledgeBaseIdentity(agent.ref))),
    [agents],
  );
  const selectedAgent = useMemo(
    () =>
      agents.find((agent) =>
        state.knowledgeBases.some((ref) => sameKnowledgeBase(ref, agent.ref)),
      )?.name ?? null,
    [state.knowledgeBases, agents],
  );
  // How many times DeepTutor may consult the selected agent this turn. Seeded
  // from the configured default; the composer's stepper overrides it per turn.
  const [roundOverride, setRoundOverride] = useState<{ key: string; value: number } | null>(null);
  const { selectedPartner, selectedPartnerGroup, setChoice: setPartnerChoice } =
    useChatPartnerChoice(state, resourceReuse.policy);
  // Who answers instead of DeepTutor. The conversation holds it, so a
  // hand-over lasts until the learner takes it back, survives the draft
  // becoming a session, and never follows them to another chat.
  const answerBy = selectedPartner || selectedPartnerGroup ? null : state.answerBy;

  // Apply once after the draft's workspace sources have loaded. Never let a
  // late settings response replace a manual choice or a different chat.
  const consultTouched = useRef<string | null>(null);
  const [consultWarning, setConsultWarning] = useState(false);
  const consultKey = state.boundFromKey || state.sessionKey;
  const [consultLoad, setConsultLoad] = useState<{ key: string; options: ConsultOptions | null } | null>(null);
  const consultOptions = consultLoad?.key === consultKey ? consultLoad.options : null;
  const consultLoadFailed = consultLoad?.key === consultKey && !consultOptions;
  const newChat = !state.sessionId && !sessionIdParam && !state.createTarget &&
    !state.workspaceMode && !state.noteDocumentId && !state.masteryPathId;
  const subagentBudget = roundOverride?.key === consultKey ? roundOverride.value :
    state.subagentConsultBudget ?? (newChat ? consultOptions?.settings.subagent_consult_budget : null) ??
    consultOptions?.system_budget ?? null;
  useEffect(() => {
    let cancelled = false;
    setConsultWarning(false);
    void getChatConsult().then((options) => {
      if (!cancelled) setConsultLoad({ key: consultKey, options });
    }).catch(() => { if (!cancelled) setConsultLoad({ key: consultKey, options: null }); });
    return () => { cancelled = true; };
  }, [consultKey]);

  useEffect(() => {
    if (!newChat || !consultOptions || !knowledgeBasesLoaded ||
        knowledgeBasesWorkspace !== state.workspaceId || !state.knowledgeBasesInitialized ||
        consultTouched.current === consultKey) return;
    consultTouched.current = consultKey;
    if (selectedAgent || selectedPartner || selectedPartnerGroup || answerBy ||
        (pendingAgentRef.current && !agentPreselectDoneRef.current)) return;
    const choice = consultOptions.settings;
    const ref = choice.knowledge_bases[0];
    const agent = ref && agents.find((item) => sameKnowledgeBase(item.ref, ref));
    if (unavailableConsult(consultOptions) || (ref && !agent)) {
      setConsultWarning(true);
    } else if (choice.consult_partner_id) {
      setPartnerChoice(`partner:${choice.consult_partner_id}`);
    } else if (agent) {
      setKBs([...state.knowledgeBases, agent.ref]);
    }
  }, [newChat, consultOptions, knowledgeBasesLoaded, knowledgeBasesWorkspace, state.workspaceId,
    state.knowledgeBasesInitialized, state.knowledgeBases, consultKey, selectedAgent, selectedPartner,
    selectedPartnerGroup, answerBy, agents, setKBs, setPartnerChoice]);

  // Retry creates a sibling turn. Reply quotes an answer on the current
  // branch instead, so the two actions must never be active together.
  const [composerTarget, setComposerTarget] = useState<
    | { kind: "retry"; sessionKey: string; parentMessageId: MessageId | null }
    | { kind: "reply"; sessionKey: string; quote: QuotePendingAttachment }
    | null
  >(null);
  const target =
    composerTarget?.sessionKey === state.sessionKey ? composerTarget : null;
  const retrying = target?.kind === "retry" ? target : null;
  const replyQuote =
    !awaitingUserReply && target?.kind === "reply" ? target.quote : null;
  const replyAction = useCallback(
    ({ content }: { content: string }) => (
      <RoughActionButton
        icon={Reply}
        label={t("Reply to this answer")}
        onClick={() => {
          const quote = quoteAttachment(content);
          if (!quote) return;
          if (quote.text.length < content.trim().length) {
            notify(
              t("Only the first {{limit}} characters of this answer are quoted.", {
                limit: Array.from(quote.text).length,
              }),
            );
          }
          setComposerTarget({
            kind: "reply",
            sessionKey: state.sessionKey,
            quote,
          });
          dismissSelectedPassage();
          focusComposerRef.current?.();
        }}
      />
    ),
    [dismissSelectedPassage, state.sessionKey, t],
  );
  const handleRetryTurn = useCallback(
    (user: {
      content: string;
      parentMessageId?: MessageId | null;
      attachments?: { type?: string; base64?: string; extracted_text?: string }[];
    }) => {
      setComposerTarget({
        kind: "retry",
        sessionKey: state.sessionKey,
        parentMessageId: user.parentMessageId ?? null,
      });
      // Quotes are text and come back with it; files have to be added again.
      const quotes = (user.attachments ?? [])
        .filter(isQuoteAttachment)
        .map((item) => quoteAttachment(quoteText(item)))
        .filter((item): item is QuotePendingAttachment => item !== null);
      setAttachments((prev) => [
        ...prev.filter((item) => !isQuoteAttachment(item)),
        ...quotes,
      ]);
      prefillInputRef.current?.(user.content);
      focusComposerRef.current?.();
    },
    [state.sessionKey],
  );

  const prepareSend = useCallback(
    async (content: string) => {
      const targetKey = state.sessionKey;
      // An existing session saves its selector before the next turn starts.
      // The composer may be used immediately after changing the dropdown.
      const pendingReplyLanguageSave =
        replyLanguageSaveRef.current?.key === state.sessionKey
          ? replyLanguageSaveRef.current.pending
          : null;
      if (
        pendingReplyLanguageSave &&
        !(await waitForReplyLanguageSave(pendingReplyLanguageSave))
      ) {
        return false;
      }
      if (newChat && !consultOptions && !consultLoadFailed) {
        notify(t("Loading..."));
        return false;
      }
      if (!state.sessionId && !state.knowledgeBasesInitialized) {
        if (knowledgeBasesFailed) void refreshKnowledgeBases();
        notify(t(knowledgeBasesFailed ? "guidedLearning.loadKbFailed" : "Loading..."), { tone: "error" });
        return false;
      }
      // A turn paused on a question: what the user typed is their answer, not
      // a new message. Routing it here means the card is one way to answer,
      // not the only one — and a card that never rendered no longer strands
      // the learner with a turn they can only cancel.
      if (awaitingUserReply) {
        if (!content.trim()) return false;
        try {
          if (await submitUserReply({ text: content }, targetKey)) return true;
        } catch {
          notify(t(COMMAND_CONFIRMATION_FAILED), { tone: "error" });
          return false;
        }
        // The question is gone. Route this reply as a new message in the same session.
        notify(t(REPLY_SENT_AS_NEW_MESSAGE));
      }
      if (
        (!content &&
          !attachments.length &&
          !selectedBookReferences.length &&
          !selectedReadingReferences.length &&
          !selectedNotebookRecords.length &&
          !selectedHistorySessions.length &&
          !selectedQuestionEntries.length &&
          !selectedMemoryFiles.length)
      )
        return false;

      // A reply to a question that has since closed skips the composer's gate.
      if (isQuizMode && !configConfirmed) {
        ensureActivityPanelOpen();
        return false;
      }

      const quizPrompt = content.trim().toLowerCase();
      const isPlaceholderQuizPrompt = new Set([
        "开始",
        "开始生成",
        "生成",
        "生成题目",
        "start",
        "generate",
      ]).has(quizPrompt);
      const hasQuizSource = Boolean(content.trim()) && !isPlaceholderQuizPrompt;
      if (
        isQuizMode &&
        quizConfig.mode === "custom" &&
        !hasQuizSource &&
        !attachments.length &&
        !selectedBookReferences.length &&
        !selectedNotebookRecords.length &&
        !selectedHistorySessions.length &&
        !selectedQuestionEntries.length &&
        !selectedMemoryFiles.length
      ) {
        setQuizValidationErrors([
          t(
            "Please provide a topic, for example: generate questions about limits.",
          ),
        ]);
        ensureActivityPanelOpen();
        return false;
      }

      let extraAttachments = attachments.map(toOutgoingAttachment);
      // A manually selected passage may already quote this entire answer.
      if (
        replyQuote &&
        !attachments.some((a) => isQuoteAttachment(a) && a.text === replyQuote.text)
      ) {
        extraAttachments.unshift(toOutgoingAttachment(replyQuote));
      }
      let config: Record<string, unknown> | undefined;

      if (isQuizMode) {
        config = buildQuizWSConfig(quizConfig);
        if (quizConfig.mode === "mimic" && quizPdf) {
          const b64 = extractBase64FromDataUrl(
            await readFileAsDataUrl(quizPdf),
          );
          // The server mimics the first PDF it finds, so the paper chosen in
          // the form goes ahead of any PDF attached to the message.
          extraAttachments = [
            {
              type: "pdf",
              filename: quizPdf.name,
              base64: b64,
              mime_type: "application/pdf",
            },
            ...extraAttachments,
          ];
        }
      }
      if (isVisualizeMode) config = buildVisualizeWSConfig(visualizeConfig);
      if (isResearchMode) {
        if (!researchValidation.valid) return false;
        config = buildResearchWSConfig(researchConfig);
      }
      // When a connected agent is selected, carry the per-turn consult budget
      // (how many times DeepTutor may ask it) so the subagent capability uses it.
      if ((selectedAgent || selectedPartner || (newChat && consultOptions?.settings.subagent_consult_budget)) && subagentBudget) {
        config = { ...(config ?? {}), subagent_consult_budget: subagentBudget };
      }
      if (selectedPartner) config = { ...(config ?? {}), answer_by: "" };
      if (selectedPartnerGroup) config = { ...(config ?? {}), partner_discussion_group_id: selectedPartnerGroup, answer_by: "" };
      config = { ...(config ?? {}),
        // Explicit empty means the composer has no Partner, including when a
        // suggested target was cleared. Never re-apply it behind the user's back.
        consult_partner_id: selectedPartner ?? "",
        _resource_reuse: resourceReuse.policy,
        _persistent_knowledge_bases: retainedKnowledgeBases(state.knowledgeBases, agentRefSet, resourceReuse.policy),
      };

      if (!state.sessionId && draftTaskIds.length) {
        config = { ...(config ?? {}), linked_task_ids: draftTaskIds };
      }
      const memoryPayload = [...memoryReferencesPayload];
      const messageContent =
        content ||
        (selectedNotebookRecords.length ||
        selectedBookReferences.length ||
        selectedReadingReferences.length ||
        selectedHistorySessions.length ||
        selectedAgentSessions.length ||
        selectedQuestionEntries.length ||
        memoryPayload.length
          ? t("Please use the selected context to help with this request.")
          : "") ||
        (attachments.some((a) => a.type === "image")
          ? t("Please analyze the attached image(s).")
          : "");
      // Persona is NOT passed per-call here: it is a session-level
      // preference (state.personaSelection) that sendMessage resolves and
      // sends with every turn.
      const send: Parameters<typeof sendMessage> = [
        messageContent,
        extraAttachments,
        config,
        notebookReferencesPayload,
        historyReferencesPayload,
        {
          targetKey,
          bookReferences: bookReferencesPayload,
          readingReferences: readingReferencesPayload,
          ...(retrying && !state.isStreaming
            ? { parentMessageId: retrying.parentMessageId }
            : {}),
        },
        questionNotebookReferencesPayload,
        undefined,
        memoryPayload,
      ];
      if (state.isStreaming) {
        // Sent while a turn runs: it waits its turn. Plain words can steer
        // the running turn at its next step; anything carrying attachments,
        // references or another mode is a turn of its own.
        const plainWords =
          Boolean(content.trim()) &&
          extraAttachments.length === 0 &&
          !selectedBookReferences.length &&
          !selectedReadingReferences.length &&
          !selectedNotebookRecords.length &&
          !selectedHistorySessions.length &&
          !selectedAgentSessions.length &&
          !selectedQuestionEntries.length &&
          !selectedMemoryFiles.length &&
          !isQuizMode &&
          !isVisualizeMode &&
          !isResearchMode &&
          !selectedPartner &&
          !selectedPartnerGroup;
        if (queueMessage(messageContent, send, plainWords, targetKey) === false) return false;
      } else {
        if (await sendMessage(...send) === false) return false;
      }
      // A different conversation may own the composer after an async save.
      if (displayedKeyRef.current !== targetKey) return true;
      if (replyQuote || (retrying && !state.isStreaming)) {
        setComposerTarget((current) => (current === target ? null : current));
      }
      setKBs(retainedKnowledgeBases(state.knowledgeBases, agentRefSet, resourceReuse.policy));
      if (!resourceReuse.policy.persona) setPersonaSelection("");
      setResourceSelection({skills: resourceReuse.policy.skills ? state.resourceSelection.skills : [], mcp: resourceReuse.policy.mcp ? state.resourceSelection.mcp : []});
      shouldAutoScrollRef.current = true;
      if ((selectedPartner && !resourceReuse.policy.partner) ||
          (selectedPartnerGroup && !resourceReuse.policy.partner_group)) setPartnerChoice(null);
      // A quote belongs to the message it was sent with, whatever the policy.
      setAttachments((prev) =>
        resourceReuse.policy.attachments ? prev.filter((a) => !isQuoteAttachment(a)) : [],
      );
      if (!resourceReuse.policy.books) setSelectedBookReferences([]);
      if (!resourceReuse.policy.reading) setSelectedReadingReferences([]);
      if (!resourceReuse.policy.notebooks) setSelectedNotebookRecords([]);
      if (!resourceReuse.policy.chat_history) setSelectedHistorySessions([]);
      if (!resourceReuse.policy.my_agents) setSelectedAgentSessions([]);
      if (!resourceReuse.policy.question_bank) setSelectedQuestionEntries([]);
      if (!resourceReuse.policy.memory) setSelectedMemoryFiles([]);
      return true;
    },
    [
      awaitingUserReply,
      draftTaskIds, state.sessionId, resourceReuse, state.knowledgeBases, state.resourceSelection, agentRefSet, setKBs, setPersonaSelection, setResourceSelection,
      attachments,
      bookReferencesPayload,
      readingReferencesPayload,
      historyReferencesPayload,
      isQuizMode,
      isResearchMode,
      isVisualizeMode,
      memoryReferencesPayload,
      notebookReferencesPayload,
      questionNotebookReferencesPayload,
      quizConfig,
      configConfirmed,
      quizPdf,
      researchConfig,
      researchValidation,
      ensureActivityPanelOpen,
      selectedAgent,
      selectedHistorySessions.length,
      selectedAgentSessions.length,
      selectedMemoryFiles.length,
      selectedBookReferences.length,
      selectedReadingReferences.length,
      selectedNotebookRecords.length,
      selectedQuestionEntries.length,
      sendMessage,
      queueMessage,
      replyQuote,
      retrying,
      target,
      shouldAutoScrollRef,
      state.isStreaming,
      state.sessionKey,
      state.knowledgeBasesInitialized,
      knowledgeBasesFailed,
      refreshKnowledgeBases,
      subagentBudget,
      newChat,
      consultOptions,
      consultLoadFailed,
      selectedPartnerGroup,
      selectedPartner,
      setPartnerChoice,
      submitUserReply,
      t,
      visualizeConfig,
    ],
  );

  const handleSend = useCallback((content: string) => {
    if (sessionLoading || sessionLoadFailed || sendInFlightRef.current) return false;
    sendInFlightRef.current = true;
    setSendPreflight(true);
    return prepareSend(content).finally(() => {
      sendInFlightRef.current = false;
      setSendPreflight(false);
    });
  }, [prepareSend, sessionLoading, sessionLoadFailed]);

  const handleConfirmOutline = useCallback(
    (
      outline: OutlineItem[],
      _topic: string,
      originalConfig?: Record<string, unknown> | null,
      originalSnapshot?: MessageRequestSnapshot | null,
      researchOutlineId?: MessageId,
    ) => {
      const config: Record<string, unknown> = {
        ...(originalConfig ?? {
          mode: researchConfig.mode,
          depth: researchConfig.depth,
        }),
        confirmed_outline: outline,
      };
      const requestSnapshotOverride: MessageRequestSnapshot | undefined =
        originalSnapshot
          ? {
              ...originalSnapshot,
              content: _topic,
              capability: "deep_research",
              config,
            }
          : undefined;
      sendMessage(
        _topic,
        originalSnapshot?.attachments ?? [],
        config,
        originalSnapshot?.notebookReferences,
        originalSnapshot?.historyReferences,
        {
          displayUserMessage: false,
          persistUserMessage: false,
          requestSnapshotOverride,
          researchOutlineId,
          bookReferences: originalSnapshot?.bookReferences,
          readingReferences: originalSnapshot?.readingReferences,
        },
        originalSnapshot?.questionNotebookReferences,
        originalSnapshot?.persona,
        originalSnapshot?.memoryReferences,
      );
      shouldAutoScrollRef.current = true;
    },
    [researchConfig, sendMessage, shouldAutoScrollRef],
  );

  // Answering a mastery card starts the next turn rather than resuming a
  // paused one: posing the question ended its turn. The learner's pick is the
  // message (a bare "C" reads fine directly under the card that offered it),
  // and ``masteryAnswer`` tells the backend which question it settles so the
  // engine has the answer committed before the tutor reads anything.
  const answerMasteryQuestion = useCallback(
    (answer: { questionId: string; text: string; answers?: Array<{ questionId: string; text: string }> }) => {
      const text = answer.text.trim();
      // One live turn per path: submitting into a running one is refused, and
      // ``false`` reopens the card rather than surfacing that refusal.
      if (!text || state.isStreaming) return false;
      sendMessage(
        text,
        undefined,
        undefined,
        undefined,
        undefined,
        {
          masteryAnswer: {
            question_id: answer.questionId,
            text,
            ...(answer.answers ? { answers: Object.fromEntries(answer.answers.map((item) => [item.questionId, item.text])) } : {}),
          },
        },
      );
      shouldAutoScrollRef.current = true;
      return true;
    },
    [sendMessage, shouldAutoScrollRef, state.isStreaming],
  );

  // Declining one is the same kind of move, and has to be a turn for the same
  // reason: the engine holds one open question per path, so a question left
  // open is the one the tutor's next ``mastery_quiz`` re-presents. The message
  // says out loud what the learner did, so the transcript still reads.
  const skipMasteryQuestion = useCallback(
    (questionId: string) => {
      if (!questionId || state.isStreaming) return false;
      sendMessage(
        t("Let's skip this question."),
        undefined,
        undefined,
        undefined,
        undefined,
        { masterySkip: { question_id: questionId } },
      );
      shouldAutoScrollRef.current = true;
      return true;
    },
    [sendMessage, shouldAutoScrollRef, state.isStreaming, t],
  );

  const handleRegenerateMessage = useCallback(() => {
    regenerateLastMessage();
  }, [regenerateLastMessage]);

  const handleResendMessage = useCallback(() => {
    resendLastMessage();
  }, [resendLastMessage]);

  // After a provider refuses a request the way out is another model, and Resend
  // sends with whichever one is selected.
  const handleChangeModel = useCallback(() => {
    const trigger = composerRef.current?.querySelector<HTMLButtonElement>(
      "button[data-model-selector]",
    );
    if (trigger && !trigger.disabled) {
      trigger.focus();
      trigger.click();
    } else {
      router.push("/settings/llm");
    }
  }, [router]);

  const handleToggleKB = useCallback(
    (name: string) => {
      const current = state.knowledgeBases;
      const providerOf = (kbName: string) => {
        const kb = knowledgeBases.find((item) =>
          sameKnowledgeBase(knowledgeBaseRef(item), kbName),
        );
        return kb?.metadata?.rag_provider || kb?.statistics?.rag_provider || "";
      };
      const selectingOss = providerOf(name) === "pageindex-oss";
      const saved = current.find((kb) => sameKnowledgeBase(kb, name));
      setKBs(
        saved !== undefined
          ? current.filter((kb) => kb !== saved)
          : [
              ...(selectingOss
                ? current.filter((kb) => providerOf(kb) !== "pageindex-oss")
                : current),
              name,
            ],
      );
    },
    [knowledgeBases, setKBs, state.knowledgeBases],
  );

  // Real knowledge bases and connected subagents render as separate composer
  // controls even though both travel through the knowledge_bases request path.
  const kbOptions = useMemo(
    () => knowledgeBases.filter((kb) => kb.metadata?.type !== "subagent"),
    [knowledgeBases],
  );
  const agentOptions = useMemo(
    () => agents.map(({ name, kind }) => ({ name, kind })),
    [agents],
  );
  const selectedKbOnly = useMemo(
    () => state.knowledgeBases.filter((n) => !knowledgeBaseSetHas(agentRefSet, n)),
    [state.knowledgeBases, agentRefSet],
  );
  const handleSelectAgent = useCallback(
    (name: string | null) => {
      consultTouched.current = consultKey;
      setConsultWarning(false);
      // Single-select: clear any selected agent, then set the new one (if any).
      const withoutAgents = state.knowledgeBases.filter(
        (n) => !knowledgeBaseSetHas(agentRefSet, n),
      );
      const ref = agents.find((agent) => agent.name === name)?.ref ?? name;
      setKBs(ref ? [...withoutAgents, ref] : withoutAgents);
    },
    [setKBs, state.knowledgeBases, agentRefSet, agents, consultKey],
  );
  // Asking someone and handing the turn to someone exclude each other, and
  // so do the three ways of asking: one helper per turn.
  const handleSelectPartnerGroup = useCallback((id: string | null) => {
    setPartnerChoice(id ? `group:${id}` : null);
    if (id) { handleSelectAgent(null); setAnswerBy(null); }
  }, [handleSelectAgent, setAnswerBy, setPartnerChoice]);
  const handleSelectPartner = useCallback((id: string | null) => {
    setPartnerChoice(id ? `partner:${id}` : null);
    if (id) { handleSelectAgent(null); setAnswerBy(null); }
  }, [handleSelectAgent, setAnswerBy, setPartnerChoice]);
  const handleAnswerBy = useCallback((value: string | null) => {
    setAnswerBy(value);
    if (value) { setPartnerChoice(null); handleSelectAgent(null); }
  }, [handleSelectAgent, setAnswerBy, setPartnerChoice]);

  // Honor `?agent=<name>` once its connection KB has loaded: preselect it so a
  // partner opened from the partner list starts the chat already targeting it.
  useEffect(() => {
    if (agentPreselectDoneRef.current) return;
    const name = pendingAgentRef.current;
    if (!name || !agents.some((agent) => agent.name === name)) return;
    agentPreselectDoneRef.current = true;
    handleSelectAgent(name);
  }, [agents, handleSelectAgent]);
  const handleSelectNotebookPicker = useCallback(() => {
    setShowNotebookPicker(true);
  }, []);
  const handleSelectBookPicker = useCallback(() => {
    setShowBookPicker(true);
  }, []);
  const handleSelectReadingPicker = useCallback(() => {
    setShowReadingPicker(true);
  }, []);
  const handleSelectHistoryPicker = useCallback(() => {
    setShowHistoryPicker(true);
  }, []);
  const handleSelectAgentsPicker = useCallback(() => {
    setShowAgentsPicker(true);
  }, []);
  const handleSelectQuestionBankPicker = useCallback(() => {
    setShowQuestionBankPicker(true);
  }, []);
  const handleSelectPersonaPicker = useCallback(() => {
    // The @space "Persona" entry now opens the session persona selector.
    setPersonaSelectorOpen(true);
  }, []);
  const handleRemoveHistory = useCallback((sessionId: string) => {
    setSelectedHistorySessions((prev) =>
      prev.filter((item) => item.sessionId !== sessionId),
    );
  }, []);
  const handleRemoveAgent = useCallback((sessionId: string) => {
    setSelectedAgentSessions((prev) =>
      prev.filter((item) => item.sessionId !== sessionId),
    );
  }, []);
  const handleRemoveNotebook = useCallback((notebookId: string) => {
    setSelectedNotebookRecords((prev) =>
      prev.filter((record) => record.notebookId !== notebookId),
    );
  }, []);
  const handleRemoveBookReference = useCallback((bookId: string) => {
    setSelectedBookReferences((prev) =>
      prev.filter((record) => record.bookId !== bookId),
    );
  }, []);
  const handleRemoveReadingReference = useCallback((materialId: string) => {
    setSelectedReadingReferences((previous) =>
      previous.filter((record) => record.materialId !== materialId),
    );
  }, []);
  const handleRemoveQuestion = useCallback((entryId: number) => {
    setSelectedQuestionEntries((prev) =>
      prev.filter((entry) => entry.id !== entryId),
    );
  }, []);
  const handleClearPersona = useCallback(() => {
    setPersonaSelection("");
  }, [setPersonaSelection]);

  const handleToggleMemoryFile = useCallback((file: SpaceMemoryFile) => {
    setSelectedMemoryFiles((prev) =>
      prev.includes(file)
        ? prev.filter((item) => item !== file)
        : [...prev, file],
    );
  }, []);

  const handleCloseNotebookPicker = useCallback(() => {
    setShowNotebookPicker(false);
    setSpaceMenuOpen(true);
  }, []);
  const handleCloseBookPicker = useCallback(() => {
    setShowBookPicker(false);
    setSpaceMenuOpen(true);
  }, []);
  const handleCloseReadingPicker = useCallback(() => {
    setShowReadingPicker(false);
    setSpaceMenuOpen(true);
  }, []);
  const handleApplyBookReferences = useCallback(
    (references: SelectedBookReference[]) => {
      setSelectedBookReferences(references);
    },
    [],
  );
  const handleApplyReadingReferences = useCallback(
    (references: SelectedReadingReference[]) => {
      setSelectedReadingReferences(references);
    },
    [],
  );
  const handleApplyNotebookRecords = useCallback(
    (records: SelectedRecord[]) => {
      setSelectedNotebookRecords(records);
    },
    [],
  );
  const handleCloseHistoryPicker = useCallback(() => {
    setShowHistoryPicker(false);
    setSpaceMenuOpen(true);
  }, []);
  const handleApplyHistorySessions = useCallback(
    (sessions: SelectedHistorySession[]) => {
      setSelectedHistorySessions(sessions);
    },
    [],
  );
  const handleCloseAgentsPicker = useCallback(() => {
    setShowAgentsPicker(false);
    setSpaceMenuOpen(true);
  }, []);
  const handleApplyAgentSessions = useCallback(
    (sessions: SelectedHistorySession[]) => {
      setSelectedAgentSessions(sessions);
    },
    [],
  );
  const handleCloseQuestionBankPicker = useCallback(() => {
    setShowQuestionBankPicker(false);
    setSpaceMenuOpen(true);
  }, []);
  const handleApplyQuestionEntries = useCallback(
    (entries: SelectedQuestionEntry[]) => {
      setSelectedQuestionEntries(entries);
    },
    [],
  );
  const handleCloseSaveModal = useCallback(() => {
    setShowSaveModal(false);
  }, []);

  const handleDownloadMarkdown = useCallback(() => {
    if (!screenMessages.length) return;
    const title =
      screenMessages
        .find((msg) => msg.role === "user")
        ?.content.trim()
        .slice(0, 80) || "Chat Session";
    downloadChatMarkdown(screenMessages, { title });
  }, [screenMessages]);

  return (
    <ResourceReuseContext.Provider value={resourceReuse}>
    <QuizFollowupProvider>
      <GeogebraTabProvider>
        <QuizFollowupBridge viewerPanelRef={viewerPanelRef} />
        <GeogebraTabBridge viewerPanelRef={viewerPanelRef} />
        <SubagentTabWatcher
          messages={state.messages}
          viewerPanelRef={viewerPanelRef}
        />
        <div className="relative h-full overflow-hidden">
          <div
            // When the preview drawer is open AND the viewport is wide enough,
            // push the chat content to the left by the drawer's width so the two
            // panels live side-by-side (matches Claude desktop). On smaller
            // screens the drawer overlays — squeezing a phone-width chat into
            // the remaining ~30 px would be useless. The actual padding +
            // transition lives in `chat-preview-shell` (globals.css) so we can
            // hand-tune it without fighting Tailwind's arbitrary-value parser.
            data-preview-open={previewSource ? "true" : "false"}
            data-viewer-open={viewerPanelOpen ? "true" : "false"}
            className="chat-preview-shell flex h-full flex-col overflow-hidden bg-[var(--background)]"
          >
            {/* 「聊天 / this conversation」 and the conversation's actions go
                up into the page bar; without one (phones, the classic layout)
                they stay in this row, which is then all that is left of it. */}
            <div className="dt-chat-head mx-auto flex w-full max-w-[960px] flex-wrap items-center justify-between gap-x-3 gap-y-1.5 px-6 pt-3 pb-0">
              <PageBarSlot name="instance" className="group/title min-w-0 flex flex-1 items-center gap-2">
                {titleInBar ? (
                  sessionTitleEditing ? (
                    <CrumbRename
                      value={sessionTitleDraft}
                      onChange={setSessionTitleDraft}
                      onCommit={() => void commitSessionTitleEdit()}
                      onCancel={cancelSessionTitleEdit}
                      disabled={sessionTitleSaving}
                      label={t("Session title")}
                    />
                  ) : (
                    <ChatLocation
                      sessionId={state.sessionId}
                      title={displaySessionTitle}
                      placeholder={!canRenameSession}
                      onRename={canRenameSession ? startSessionTitleEdit : undefined}
                      onNewChat={startNewChat}
                    />
                  )
                ) : (
                  <>
                    {sessionTitleEditing ? (
                      <input
                        ref={titleInputRef}
                        value={sessionTitleDraft}
                        onChange={(event) =>
                          setSessionTitleDraft(event.target.value)
                        }
                        onBlur={() => void commitSessionTitleEdit()}
                        onKeyDown={handleSessionTitleKeyDown}
                        disabled={sessionTitleSaving}
                        aria-label={t("Session title")}
                        className="dt-chat-title min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--background)] px-3 py-1.5 font-serif text-[17px] font-semibold tracking-[-0.01em] text-[var(--foreground)] shadow-sm outline-none transition focus:border-[var(--ring)] focus:ring-2 focus:ring-[var(--ring)]/20 disabled:opacity-60"
                        maxLength={100}
                      />
                    ) : (
                      <Tooltip
                        className="min-w-0 max-w-full"
                        label={canRenameSession
                          ? t("Click to rename session")
                          : t("Start a conversation to rename")}
                        side="bottom"
                      >
                        <button
                          type="button"
                          onClick={startSessionTitleEdit}
                          disabled={!canRenameSession}
                          className="dt-chat-title inline-flex min-w-0 max-w-full items-center gap-2 rounded-xl px-2 py-1 text-left font-serif text-[17px] font-semibold tracking-[-0.01em] text-[var(--foreground)] transition hover:bg-[var(--muted)]/55 disabled:cursor-default disabled:hover:bg-transparent"
                        >
                          <span className="truncate">{displaySessionTitle}</span>
                          {canRenameSession ? (
                            <PenLine className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)] opacity-0 transition-opacity group-hover/title:opacity-100" />
                          ) : null}
                        </button>
                      </Tooltip>
                    )}
                  </>
                )}
                {sessionTitleSaving ? (
                  <span className="shrink-0 text-xs text-[var(--muted-foreground)]">
                    {t("Saving...")}
                  </span>
                ) : null}
                {sessionTitleError ? (
                  <span className="shrink-0 text-xs text-[var(--destructive)]">
                    {sessionTitleError}
                  </span>
                ) : null}
                {sessionArchived ? (
                  // Archiving from the header leaves the conversation open;
                  // this is where it says so, and the way back.
                  <span className="inline-flex shrink-0 items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
                    <Archive size={12} strokeWidth={1.8} aria-hidden="true" />
                    {t("Archived")}
                    <span aria-hidden="true">·</span>
                    <button
                      type="button"
                      onClick={restoreArchivedSession}
                      className="rounded font-medium text-[var(--foreground)] underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                    >
                      {t("Restore")}
                    </button>
                  </span>
                ) : null}
              </PageBarSlot>
              <PageBarSlot name="actions" className="flex shrink-0 items-center gap-0.5">
                <PageCustomizeButton page="chat" capabilities={visibleCapabilities} compact />
                <HeaderActionButton
                  onClick={() => viewerPanelRef.current?.openMarkdownNoteTab()}
                  icon={NotebookPen}
                  label={t("Markdown note")}
                  title={t("Write Markdown in chat")}
                />
                <HeaderActionButton
                  onClick={toggleViewerPanel}
                  active={viewerPanelOpen}
                  icon={PanelRight}
                  label={t("Activity")}
                  title={t("Session activity, attachments & previews")}
                />
                <ChatSessionMenu
                  sessionId={state.sessionId}
                  workspaceId={sessionStoreId}
                  row={sessionOrganization}
                  title={displaySessionTitle}
                  workspaces={workspaces}
                  live={state.isStreaming}
                  canSave={Boolean(chatSavePayload)}
                  onSave={() => setShowSaveModal(true)}
                  canExport={state.messages.length > 0}
                  onExport={handleDownloadMarkdown}
                  onRename={startSessionTitleEdit}
                  onOrganized={applySessionOrganization}
                  onMoved={handleSessionMoved}
                  onDeleted={handleSessionDeleted}
                />
              </PageBarSlot>
            </div>
            <div className="flex w-full flex-1 min-h-0 flex-col">
              {sessionLoading || sessionLoadFailed || (hasMessages && !transcriptVisible) ? (
                <div className="flex w-full flex-1 min-h-0 justify-center px-6">
                  <div className="h-full w-full max-w-[960px]">
                    <SessionLoadingView
                      onCancel={cancelSessionLoad}
                      failed={sessionLoadFailed}
                      onRetry={retrySessionLoad}
                    />
                  </div>
                </div>
              ) : !hasMessages ? (
                // The greeting is bottom-aligned inside the space above the
                // composer. Its mobile padding/type lives in modern.css so
                // the composer and starters keep their original placement.
                <div
                  data-chat-empty-state="true"
                  className="dt-chat-empty-state flex w-full flex-1 min-h-0 items-end justify-center overflow-hidden pb-14 px-6"
                >
                  <div className="dt-chat-empty-greeting flex w-full max-w-[960px] flex-col items-center justify-center gap-2.5">
                    <div className="dt-chat-empty-heading relative z-[1] flex w-full items-center justify-center gap-4">
                      <Image
                        src="/brand/black-logo.png"
                        alt="DeepTutor"
                        width={40}
                        height={40}
                        sizes="40px"
                        className="h-10 w-10 select-none dark:invert"
                        draggable={false}
                      />
                      <h1 className="dt-chat-empty-title font-serif text-[40px] font-medium leading-[1.1] tracking-[-0.015em] text-[var(--foreground)]">
                        <LayoutChatGreeting fallback={t(welcomeGreeting)} />
                      </h1>
                    </div>
                    <ChatAnniversaryEffect hasMessages={hasMessages} />
                  </div>
                </div>
              ) : (
                // Positioned wrapper spanning exactly the scrollport, so the
                // turn navigator can overlay the left gutter without living
                // inside the masked scroll container (its top/bottom fade
                // would clip the rail's ends).
                <div className="relative flex w-full flex-1 min-h-0 flex-col">
                  <div
                    ref={messagesContainerRef}
                    data-chat-scroll-root="true"
                    onScroll={handleMessagesScroll}
                    onClick={handleMessagesClick}
                    onCopy={handleMessagesCopy}
                    onMouseUp={handleMessagesSelection}
                    onKeyUp={handleMessagesSelection}
                    // Keep absolutely positioned KaTeX MathML inside the scrollport.
                    // Otherwise following an answer can scroll the whole chat shell.
                    // `both-edges` reserves the scrollbar gutter on both sides so
                    // the inner mx-auto column centers on the same axis as the
                    // header and composer (siblings outside this scrollport) on
                    // classic-scrollbar platforms; plain `stable` would shift it
                    // ~half a scrollbar-width left of them.
                    className={`relative w-full flex-1 min-h-0 overflow-y-auto [scrollbar-gutter:stable_both-edges] ${hasMessages ? "pt-6" : "pt-2 pb-6"}`}
                    style={
                      hasMessages
                        ? (() => {
                            // The bottom 40 px of the messages area fades to
                            // transparent so content "dissolves" into the composer
                            // gutter. Without enough bottom padding, the fade
                            // overlaps the last assistant paragraph and looks like
                            // a stuck scroll — the user reaches scrollHeight but
                            // can still see only a faded sliver of text. paddingBottom
                            // is sized so the fade falls over empty space.
                            const maskImage =
                              "linear-gradient(to bottom, transparent 0px, #000 32px, #000 calc(100% - 40px), transparent 100%)";
                            return {
                              paddingBottom: "48px",
                              WebkitMaskImage: maskImage,
                              maskImage,
                            };
                          })()
                        : undefined
                    }
                  >
                    <div
                      data-chat-column="true"
                      className="mx-auto w-full max-w-[960px] space-y-9 px-6"
                    >
                      <InlineAnswersProvider value={inlineAnswersValue}>
                      <Suspense fallback={<ChatMessageListSkeleton />}>
                        <ChatMessageList
                        messages={state.messages}
                        isStreaming={state.isStreaming}
                        sessionId={state.sessionId}
                        language={state.language}
                        onCopyAssistantMessage={copyAssistantMessage}
                        assistantActions={awaitingUserReply ? undefined : replyAction}
                        onRegenerateMessage={handleRegenerateMessage}
                        canResendLastTurn={state.lastTurnFailed}
                        onResendLastTurn={handleResendMessage}
                        onRetryTurn={handleRetryTurn}
                        onChangeModel={handleChangeModel}
                        onConfirmOutline={handleConfirmOutline}
                        onPreviewAttachment={handlePreviewMessageAttachment}
                        onOpenConsultation={(events) => {
                          const meta = events[0]?.metadata ?? {};
                          const key = String(meta.turn_id || meta.call_id || meta.trace_id || "");
                          if (key) viewerPanelRef.current?.openSubagentTab(
                            key, String(meta.subagent_name || t("Subagent")), events, true,
                          );
                        }}
                        onDeleteTurn={handleDeleteTurn}
                        onDiscardFailedSubmission={discardFailedSubmission}
                        onRetryFailedSubmission={retryFailedSubmission}
                        selectedBranches={state.selectedBranches}
                        onEditMessage={editMessage}
                        onSwitchBranch={switchBranch}
                        onSubmitUserReply={submitUserReply}
                        backgroundOverview={state.backgroundTasks}
                        onCancelBackgroundTask={(sessionId) => {
                          void cancelBackgroundTask(sessionId);
                        }}
                        onRetryBackgroundTask={(sessionId) => {
                          void retryBackgroundTask(sessionId);
                        }}
                        onAnswerMasteryQuestion={answerMasteryQuestion}
                        onSkipMasteryQuestion={skipMasteryQuestion}
                        onChallengeMasteryQuestion={(questionId) => handleSend(t('Please review assessment {{questionId}} against its original source evidence. If it is unsupported, invalidate it and recompute learning state. Do not grant mastery merely because I challenged it.', { questionId }))}
                        onLoadMessageTrace={(messageId) =>
                          state.sessionId
                            ? loadMessageTrace(state.sessionId, messageId)
                            : Promise.resolve()
                        }
                        onReleaseMessageTrace={(messageId) => {
                          if (state.sessionId) {
                            releaseMessageTrace(state.sessionId, messageId);
                          }
                        }}
                        availableKbNames={
                          knowledgeBasesLoaded ? availableKbNames : undefined
                        }
                        kbDisplayNames={
                          knowledgeBasesLoaded ? kbDisplayNames : undefined
                        }
                        threadsByMessageId={threadsByMessageId}
                        onOpenThread={openMessageThread}
                        onDeleteThread={deleteMessageThread}
                        onDetachThread={detachMessageThread}
                        />
                      </Suspense>
                      </InlineAnswersProvider>
                      <div
                        ref={messagesEndRef}
                        className="h-px w-full shrink-0"
                      />
                    </div>
                  </div>
                  {selectedPassage ? (
                    <SelectionActions
                      text={selectedPassage.text}
                      anchor={selectedPassage.anchor}
                      agents={agentOptions}
                      onAddToChat={addSelectedPassageToChat}
                      onAsk={askAboutSelectedPassage}
                      onDismiss={dismissSelectedPassage}
                    />
                  ) : null}
                  <TurnNavigator
                    entries={chatOutline}
                    scrollRootRef={messagesContainerRef}
                    onJump={jumpToTurn}
                    onJumpToBottom={resumeFollowingLatest}
                  />
                </div>
              )}

              {/* Submission failure banner (#1594): the server never received
                 the message, so the error belongs next to the composer — not
                 rendered as an assistant reply — with the message's text kept
                 above, marked unsent, and retryable. */}
              {/* Until the session in the URL loads, the adapter still
                 selects a draft: its failure, and its Resend, are not this
                 conversation's. */}
              {state.submissionFailed && !sessionLoading && !sessionLoadFailed ? (
                <div
                  role="alert"
                  data-submission-error="true"
                  className="mx-auto w-full max-w-[960px] px-6 pb-1"
                >
                  <div className="flex w-full items-center gap-2 rounded-xl border border-[var(--destructive)]/30 bg-[var(--destructive)]/5 px-3 py-2">
                    <AlertCircle
                      className="h-4 w-4 shrink-0 text-[var(--destructive)]"
                      aria-hidden="true"
                    />
                    <span className="min-w-0 flex-1 text-[12px] leading-[1.5] text-[var(--foreground)]">
                      {state.submissionNoLlmAccess
                        ? t(
                            "Your account doesn't have {{model}} assigned yet. Please contact your administrator to get access.",
                            { model: t(CAPABILITY_LABEL.llm) },
                          )
                        : null}
                      {state.submissionNoLlmAccess &&
                        (state.submissionNotSaved || state.submissionNeedsReview) ? " " : null}
                      {state.submissionNotSaved
                        ? t("This unsent message could not be saved in your browser. Copy it before leaving this page.")
                        : state.submissionNeedsReview
                        ? t("Message text was saved, but its attachments or settings could not be restored. Copy it and send again.")
                        : state.submissionNoLlmAccess
                        ? null
                        : state.submissionUnconfirmed
                        // No promise here: not every server recognises a repeat,
                        // and none reruns a failed turn for free.
                        ? t("It isn't known whether the server received this message. It may still be working on it. Resending may repeat the message or be billed again.")
                        // An admission rejection carries the server's own
                        // reason (#2637): show it rather than claiming a
                        // network failure the server never reported.
                        : state.submissionErrorMessage ||
                          t("Couldn't reach the server. Please check your connection and retry.")}
                    </span>
                    {!state.submissionNeedsReview ? (
                      <button
                        type="button"
                        onClick={handleResendMessage}
                        className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                      >
                        {t("Resend")}
                      </button>
                    ) : null}
                  </div>
                </div>
              ) : null}
              {consultLoadFailed && newChat && (
                <p role="alert" className="mx-auto max-w-[960px] px-6 text-sm text-[var(--destructive)]">
                  {t("Failed to load settings")}
                </p>
              )}
              {(consultWarning || (selectedPartner && consultOptions && !Object.hasOwn(consultOptions.partners, selectedPartner))) && (
                <p role="alert" className="mx-auto max-w-[960px] px-6 pb-1 text-sm text-[var(--destructive)]">
                  {t("consult.unavailable")}{" "}
                  <button type="button" className="underline" onClick={() => {
                    consultTouched.current = consultKey;
                    setConsultWarning(false);
                    setPartnerChoice(null);
                  }}>{t("Clear")}</button>
                </p>
              )}
              {state.parentSessionId ? (
                <div className="mx-auto mb-1.5 flex min-h-[28px] w-full max-w-[960px] items-center justify-between gap-2.5 px-6">
                  <div className="flex min-w-0 flex-1 items-center justify-between gap-2.5 rounded-lg border border-[color-mix(in_srgb,var(--border)_65%,transparent)] bg-[color-mix(in_srgb,var(--muted)_32%,transparent)] px-3 py-1 text-[11.5px] text-[var(--muted-foreground)]">
                    <span className="truncate">{t("Viewing a background subtask")}</span>
                    <button
                      type="button"
                      className="shrink-0 whitespace-nowrap font-medium text-[var(--foreground)] underline-offset-2 hover:underline"
                      onClick={() => {
                        window.location.assign(`/chat/${state.parentSessionId}`);
                      }}
                    >
                      {t("Back to parent conversation")}
                    </button>
                  </div>
                </div>
              ) : null}
              {state.backgroundTasks?.tasks.length ? (
                <div className="mx-auto w-full max-w-[960px] px-6">
                  <Suspense fallback={null}>
                    <ParallelTaskDrawer
                      overview={state.backgroundTasks}
                      onInspect={(sessionId) => {
                        window.location.assign(`/chat/${sessionId}`);
                      }}
                      onCancel={(sessionId) => {
                        void cancelBackgroundTask(sessionId);
                      }}
                      onRetry={(sessionId) => {
                        void retryBackgroundTask(sessionId);
                      }}
                      onOpenArtifact={(sessionId) => {
                        window.location.assign(`/chat/${sessionId}`);
                      }}
                      onReference={(summary) => {
                        referenceBackgroundResult(summary);
                        handlePrefillComposer(summary);
                      }}
                    />
                  </Suspense>
                </div>
              ) : null}
              {shouldShowRoutingNotice(latestRoute) && latestRoute ? (
                <div className="mx-auto w-full max-w-[960px] px-6">
                  <Suspense fallback={null}>
                    <RoutingNotice
                      route={latestRoute}
                      onReturnToChatOnly={() => {
                        void returnToChatOnly();
                      }}
                    />
                  </Suspense>
                </div>
              ) : null}
              {shouldShowModeSuggestion(latestRoute) &&
              latestRoute &&
              dismissedSuggestion !==
                `${latestRoute.suggested_capability}:${latestRoute.reason ?? ""}` ? (
                <div className="mx-auto w-full max-w-[960px] px-6">
                  <Suspense fallback={null}>
                    <ModeSuggestionBar
                      route={latestRoute}
                      onAccept={() => {
                        if (
                          latestRoute.requires_confirm ||
                          latestRoute.suggested_capability === "deep_research"
                        ) {
                          setPendingResearchSuggestion(true);
                          return;
                        }
                        void acceptModeSuggestion();
                      }}
                      onDismiss={() => {
                        setPendingResearchSuggestion(false);
                        setDismissedSuggestion(
                          `${latestRoute.suggested_capability}:${latestRoute.reason ?? ""}`,
                        );
                      }}
                    />
                  </Suspense>
                </div>
              ) : null}
              {pendingResearchSuggestion && latestRoute?.suggested_capability ? (
                <div className="mx-auto w-full max-w-[960px] px-6">
                  <Suspense fallback={null}>
                    <ResearchConfirmCard
                      confirmation={{
                        turn_id: state.sessionId || "suggestion",
                        status: "waiting_input",
                        capability: latestRoute.suggested_capability,
                        choices: supportsBackgroundCapability(
                          latestRoute.suggested_capability,
                        )
                          ? ["background", "foreground", "chat"]
                          : ["foreground", "chat"],
                      }}
                      backgroundDisabled={
                        (state.backgroundTasks?.active_count ?? 0) >=
                        (state.backgroundTasks?.limit ?? 3)
                      }
                      backgroundLimit={state.backgroundTasks?.limit ?? 3}
                      onChoose={(choice) => {
                        setPendingResearchSuggestion(false);
                        if (choice === "chat") return;
                        const lastUser = [...state.messages]
                          .reverse()
                          .find((message) => message.role === "user");
                        if (!lastUser?.content) return;
                        void sendMessage(
                          lastUser.content,
                          lastUser.attachments,
                          undefined,
                          undefined,
                          undefined,
                          {
                            capability: latestRoute.suggested_capability,
                            backgroundTask: choice === "background",
                          },
                        );
                      }}
                    />
                  </Suspense>
                </div>
              ) : null}
              <ChatComposer
                customizable
                autoRouteEnabled={conversationAutoEnabled}
                onAutoRouteChange={(enabled) => {
                  void setAutoRoute(enabled);
                }}
                inputDisabled={sessionLoading || sessionLoadFailed || sendPreflight || (newChat && !consultOptions && !consultLoadFailed)}
                composerRef={composerRef}
                capMenuRef={capMenuRef}
                capBtnRef={capBtnRef}
                spaceMenuRef={spaceMenuRef}
                spaceBtnRef={spaceBtnRef}
                dragCounter={dragCounter}
                dragging={dragging}
                capMenuOpen={capMenuOpen}
                workspaceId={state.workspaceId || ""}
                spaceMenuOpen={spaceMenuOpen}
                hasMessages={hasMessages}
                conversationShell={Boolean(sessionIdParam) && !emptyHome}
                attachments={attachments}
                attachmentError={attachmentError}
                attachmentProcessing={attachmentProcessing}
                activeCap={activeCap}
                knowledgeBases={kbOptions}
                connectedAgents={agentOptions}
                selectedAgent={selectedPartnerGroup || selectedPartner ? null : selectedAgent}
                onSelectAgent={(name) => { if (name) { setPartnerChoice(null); setAnswerBy(null); } handleSelectAgent(name); }}
        selectedPartnerGroup={selectedPartnerGroup}
        onSelectPartnerGroup={handleSelectPartnerGroup}
        answerBy={answerBy}
        onAnswerByChange={handleAnswerBy}
        selectedPartner={selectedPartner}
        onSelectPartner={handleSelectPartner}
                subagentBudget={subagentBudget}
                onSubagentBudgetChange={(value) => setRoundOverride({ key: consultKey, value })}
                llmOptions={llmOptions}
                activeLLMDefault={activeLLMDefault}
                llmSelection={state.llmSelection}
                llmOptionsLoading={llmOptionsLoading}
                llmOptionsError={llmOptionsError}
                onRefreshLLMOptions={() =>
                  void refreshLLMOptions({ force: true })
                }
                contextBudget={contextBudget}
                previewDraftBudget
                contextBranch={state.sessionId && isPersistedMessageId(budgetLeaf) && !sessionLoading && !sessionLoadFailed
                  ? { sessionId: state.sessionId, leafMessageId: budgetLeaf, language: state.language, workspaceId: sessionStoreId }
                  : undefined}
                selectedBookReferences={selectedBookReferences}
                selectedReadingReferences={selectedReadingReferences}
                selectedNotebookRecords={selectedNotebookRecords}
                selectedHistorySessions={selectedHistorySessions}
                selectedAgentSessions={selectedAgentSessions}
                selectedQuestionEntries={selectedQuestionEntries}
                notebookReferenceGroups={notebookReferenceGroups}
                selectedPersona={null}
                selectedMemoryFiles={selectedMemoryFiles}
                selectedKnowledgeBases={selectedKbOnly}
                isStreaming={state.isStreaming}
                isVisualizeMode={isVisualizeMode}
                capabilityNeedsConfig={capabilityNeedsConfig}
                capabilityConfigConfirmed={configConfirmed}
                onRequestConfigConfirm={ensureActivityPanelOpen}
                capabilities={visibleCapabilities}
                onSetCapMenuOpen={setCapMenuOpen}
                onSetSpaceMenuOpen={setSpaceMenuOpen}
                onToggleKB={handleToggleKB}
                onSelectLLM={setLLMSelection}
                taskSessionId={state.sessionId}
                draftTaskIds={draftTaskIds}
                onDraftTaskIdsChange={ids => setDraftTaskSelections(value => ({ ...value, [state.sessionKey]: ids }))}
                onTasksLinked={ensureActivityPanelOpen}
                onSelectNotebookPicker={handleSelectNotebookPicker}
                onSelectBookPicker={handleSelectBookPicker}
                onSelectReadingPicker={handleSelectReadingPicker}
                onSelectHistoryPicker={handleSelectHistoryPicker}
                onSelectAgentsPicker={handleSelectAgentsPicker}
                onSelectQuestionBankPicker={handleSelectQuestionBankPicker}
                onSelectPersonaPicker={handleSelectPersonaPicker}
                onClearPersona={handleClearPersona}
                personaSelection={state.personaSelection}
                onPersonaSelectionChange={setPersonaSelection}
                personaSelectorOpen={personaSelectorOpen}
                onPersonaSelectorOpenChange={setPersonaSelectorOpen}
                replyLanguageOverride={state.replyLanguageOverride}
                replyLanguageOptions={RESPONSE_LANGUAGE_OPTIONS}
                replyLanguageDefaultLabel={RESPONSE_LANGUAGE_OPTIONS.find(
                  (option) => option.value === storedResponseLanguage,
                )?.label ?? "English"}
                replyLanguageDisabled={replyLanguageSavingKey === state.sessionKey || state.isStreaming}
                onReplyLanguageChange={handleReplyLanguageChange}
                resourceCatalog={resourceCatalog}
                resourceSelection={state.resourceSelection}
                onResourceSelectionChange={setResourceSelection}
                createTarget={state.createTarget}
                onCreateTargetChange={setCreateTarget}
                onToggleMemoryFile={handleToggleMemoryFile}
                onSend={handleSend}
                backgroundActiveCount={state.backgroundTasks?.active_count ?? 0}
                backgroundLimit={state.backgroundTasks?.limit ?? 3}
                onRunInBackground={(content) => {
                  if (!content.trim()) return;
                  void sendMessage(content, attachments, undefined, undefined, undefined, {
                    capability: activeCap.value,
                    backgroundTask: true,
                  });
                }}
                awaitingUserReply={awaitingUserReply}
                onRemoveAttachment={removeAttachment}
                onPreviewAttachment={handlePreviewPendingAttachment}
                onRemoveHistory={handleRemoveHistory}
                onRemoveAgent={handleRemoveAgent}
                onRemoveBookReference={handleRemoveBookReference}
                onRemoveReadingReference={handleRemoveReadingReference}
                onRemoveNotebook={handleRemoveNotebook}
                onRemoveQuestion={handleRemoveQuestion}
                onDragEnter={handleDragEnter}
                onDragLeave={handleDragLeave}
                onDragOver={handleDragOver}
                onDrop={handleDrop}
                onPaste={handlePaste}
                onAddFiles={handleAddFiles}
                onSelectCapability={handleSelectCapability}
                onCancelStreaming={cancelStreamingTurn}
                prefillInputRef={prefillInputRef}
                focusInputRef={focusComposerRef}
                queueWhileStreaming
                inputHeader={
                  replyQuote ? (
                    <QuotedPassage
                      quote={replyQuote.text}
                      onRemove={() => setComposerTarget(null)}
                    />
                  ) : retrying ? (
                    <div className="flex items-center gap-2 px-4 pt-3 text-[12.5px]">
                      <RotateCcw
                        size={13}
                        strokeWidth={1.8}
                        aria-hidden="true"
                        className="shrink-0 text-[var(--muted-foreground)]"
                      />
                      <span className="shrink-0 font-medium text-[var(--foreground)]">
                        {t("Retrying this turn")}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-[var(--muted-foreground)]">
                        {t("The earlier attempt stays as a version you can switch back to.")}
                      </span>
                      <button
                        type="button"
                        aria-label={t("Cancel retry")}
                        onClick={() => setComposerTarget(null)}
                        className="-mr-1 inline-flex size-5 shrink-0 items-center justify-center rounded-md text-[var(--muted-foreground)] transition hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                      >
                        <X size={12} />
                      </button>
                    </div>
                  ) : undefined
                }
                inputFooter={
                  state.queuedMessages.length ? (
                    <QueuedMessages
                      messages={state.queuedMessages}
                      isStreaming={state.isStreaming}
                      onWithdraw={withdrawQueuedMessage}
                    />
                  ) : undefined
                }
                inputPlaceholder={askHint || undefined}
                inputPlaceholderCompletion={askHint}
              />
              {/* The ways in disappear the moment the conversation has a first
                message. Picking one only writes it into the composer: sending
                stays the learner's. Their box takes a fixed share of the page
                (basis 0), so cards that arrive late fill it instead of pushing
                the composer out from under the pointer. */}
              {emptyHome ? (
                <div className="dt-chat-home-ways w-full" style={{ flex: "2.2 0 0px" }}>
                  <StarterSuggestions
                    workspaceId={state.workspaceId || ""}
                    onPick={handlePrefillComposer}
                    disabled={state.isStreaming}
                  />
                  <LayoutChatResume />
                </div>
              ) : null}
            </div>
            <NotebookRecordPicker
              open={showNotebookPicker}
              onClose={handleCloseNotebookPicker}
              onApply={handleApplyNotebookRecords}
            />
            <BookReferencePicker
              open={showBookPicker}
              initialReferences={selectedBookReferences}
              onClose={handleCloseBookPicker}
              onApply={handleApplyBookReferences}
            />
            <ReadingReferencePicker
              open={showReadingPicker}
              initialReferences={selectedReadingReferences}
              onClose={handleCloseReadingPicker}
              onApply={handleApplyReadingReferences}
            />
            <HistorySessionPicker
              open={showHistoryPicker}
              onClose={handleCloseHistoryPicker}
              onApply={handleApplyHistorySessions}
            />
            <MyAgentsPicker
              open={showAgentsPicker}
              onClose={handleCloseAgentsPicker}
              onApply={handleApplyAgentSessions}
            />
            <QuestionBankPicker
              open={showQuestionBankPicker}
              initialSelected={selectedQuestionEntries}
              onClose={handleCloseQuestionBankPicker}
              onApply={handleApplyQuestionEntries}
            />
            <SaveToNotebookModal
              open={showSaveModal}
              payload={chatSavePayload}
              messages={chatSaveMessages}
              onClose={handleCloseSaveModal}
            />
            {/* Mount off-screen once a pending file can be previewed. Keep the
                shell mounted after first use so it can slide out on close. */}
            {attachments.length > 0 || previewDrawerOpened ? (
              <FilePreviewDrawer
                open={previewSource !== null}
                source={previewSource}
                onClose={handleClosePreview}
              />
            ) : null}
            <SessionViewerPanel
              taskDraftIds={draftTaskIds}
              onTaskDraftChange={ids => setDraftTaskSelections(value => ({ ...value, [state.sessionKey]: ids }))}
              ref={viewerPanelRef}
              open={viewerPanelOpen && previewSource === null}
              sessionId={state.sessionId}
              sessionKey={state.sessionKey}
              reboundFromKey={state.boundFromKey ?? null}
              conversation={viewerConversation}
              workspaceId={sessionStoreId}
              threads={threads}
              resourceCatalog={resourceCatalog}
              agents={agentOptions}
              activity={sessionActivity}
              configSection={capabilityConfigSection}
              onClose={() => setViewerOpen(false)}
              onAutoOpen={() => setViewerOpen(true)}
            />
          </div>
        </div>
      </GeogebraTabProvider>
    </QuizFollowupProvider>
    </ResourceReuseContext.Provider>
  );
}

/**
 * Bridges the SessionViewerPanel's imperative ``openQuizFollowupTab`` into
 * the QuizFollowupController so descendants (QuizViewer) can call
 * ``controller.openFollowupTab(...)`` without prop-drilling the panel ref
 * through several layers of components.
 */
function QuizFollowupBridge({
  viewerPanelRef,
}: {
  viewerPanelRef: React.MutableRefObject<SessionViewerPanelHandle | null>;
}) {
  const controller = useQuizFollowupController();
  useEffect(() => {
    controller.setOpenTabHandler((ctx) => {
      viewerPanelRef.current?.openQuizFollowupTab(ctx);
    });
    return () => controller.setOpenTabHandler(null);
  }, [controller, viewerPanelRef]);
  return null;
}

/**
 * Same shape as QuizFollowupBridge, for the GeoGebra-tab opener exposed
 * to in-message CTAs (the ``ggbscript`` markdown fence becomes a card
 * that calls ``controller.openTab(...)`` here).
 */
function GeogebraTabBridge({
  viewerPanelRef,
}: {
  viewerPanelRef: React.MutableRefObject<SessionViewerPanelHandle | null>;
}) {
  const controller = useGeogebraTabOpener();
  useEffect(() => {
    if (!controller) return;
    controller.setOpenHandler((payload) => {
      viewerPanelRef.current?.openGeogebraTab(payload);
    });
    return () => controller.setOpenHandler(null);
  }, [controller, viewerPanelRef]);
  return null;
}

/**
 * Watches the turn's messages for connected-subagent runs and mirrors each
 * (grouped by the consult's call id) into its own side-viewer tab — opening +
 * focusing the panel when a consult starts, then live-refreshing as the
 * agent's native events stream in. Keeps the chat trace compact while the full
 * run shows in the sidebar.
 */
function SubagentTabWatcher({
  messages,
  viewerPanelRef,
}: {
  messages: { events?: StreamEvent[] }[];
  viewerPanelRef: React.MutableRefObject<SessionViewerPanelHandle | null>;
}) {
  useEffect(() => {
    // Group by turn so all of one turn's consults (DeepTutor may ask the agent
    // several questions in a row, each its own tool call) land in one tab as a
    // single running dialogue; fall back to the call id when no turn is set.
    const groups = new Map<string, { label: string; events: StreamEvent[] }>();
    for (const msg of messages) {
      for (const ev of msg.events ?? []) {
        const meta = (ev.metadata ?? {}) as Record<string, unknown>;
        if (meta.trace_kind !== "subagent_event") continue;
        const key = String(meta.turn_id || meta.call_id || meta.trace_id || "");
        if (!key) continue;
        const existing = groups.get(key);
        const label = String(
          meta.subagent_name || existing?.label || "Subagent",
        );
        if (existing) {
          existing.label = label;
          existing.events.push(ev);
        } else {
          groups.set(key, { label, events: [ev] });
        }
      }
    }
    for (const [key, group] of groups) {
      viewerPanelRef.current?.openSubagentTab(key, group.label, group.events);
    }
  }, [messages, viewerPanelRef]);
  return null;
}
