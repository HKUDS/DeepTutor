"use client";

import type { MasteryTopic } from "@/lib/learning-api";
import dynamic from "next/dynamic";
import { UsageFooter } from "./UsageFooter";
import { cumulativeMessageUsage, messageUsage } from "./usage-summary";
import {
  Component,
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  BookMarked,
  BookOpen,
  Bot,
  Brain,
  Check,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Copy,
  AlertCircle,
  Database,
  Link2,
  Loader2,
  MessageSquare,
  Pencil,
  RefreshCcw,
  RotateCcw,
  Sigma,
  Square,
  UserRound,
  UsersRound,
  X,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import type { SelectedHistorySession } from "@/components/chat/HistorySessionPicker";
import type { SelectedQuestionEntry } from "@/components/chat/QuestionBankPicker";
import { ActivityFold, FoldCaret } from "@/components/activity";
import { LearningText } from "@/components/common/LearningText";
import AssistantResponse from "@/components/common/AssistantResponse";
import {
  InlineFileCardProvider,
  mergeGeneratedFiles,
  unlinkedGeneratedFiles,
} from "@/components/common/InlineFileCard";
import Tooltip from "@/shared/ui/Tooltip";
import {
  knowledgeBaseMapGet,
  knowledgeBaseSetHas,
} from "@/lib/knowledge-helpers";
import type {
  MessageAttachment,
  MessageRequestSnapshot,
} from "@/features/chat/ChatStateAdapter";
import { apiFetch } from "@/lib/api";
import { notify } from "@/lib/notifications";
import { docIconFor } from "@/lib/doc-attachments";
import { imageSrcForAttachment } from "./attachment-media";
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
import { QUOTE_RULE_CLASS } from "@/components/chat/home/QuotedPassage";

import { PlayAudioButton } from "@/components/voice/SpeechButton";
export { PlayAudioButton } from "@/components/voice/SpeechButton";
import { activeWorkspaceId } from "@/lib/workspace-scope";
import {
  useVoicePlaybackRate,
  VOICE_PLAYBACK_RATES,
} from "@/hooks/useVoicePlaybackRate";
import { extractMathAnimatorResult } from "@/lib/math-animator-types";
import { extractVideoLessonResult } from "@/lib/video-lesson-types";
import {
  extractQuizQuestions,
  extractQuizTurnId,
  extractStreamingQuizQuestions,
} from "@/lib/quiz-types";
import { extractVisualizeResult } from "@/lib/visualize-types";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { hasVisibleMarkdownContent } from "@/lib/markdown-display";
import { hasMarkdownMath } from "@/lib/latex";
import {
  segmentFormulaOffsets,
  type FormulaOffsets,
} from "@/lib/math-verify-offsets";
import {
  MathVerifyProvider,
  useMathVerifyContext,
} from "@/components/common/MathVerifyBadge";
import type { MathVerifyRecord } from "@/lib/math-verify-types";
import { useMathVerify, type UseMathVerifyResult } from "./useMathVerify";
import type { SelectedBookReference } from "@/lib/book-references";
import type { SessionSummary } from "@/lib/session-api";
import MessageThreadMarker from "./MessageThreadMarker";
import {
  buildVisiblePath,
  type BranchSelections,
  type MessageId,
  type SiblingInfo,
} from "@/lib/message-branches";
import { hasMessageId, isPersistedMessageId } from "@/lib/optimistic-id";
import { getModeBadgeLabel } from "./mode-badge";
import { RoughActionButton } from "./RoughActionButton";
export { RoughActionButton } from "./RoughActionButton";
import { turnAnchorKey } from "@/lib/chat-outline";
import { readingPassageHref } from "@/lib/reading-citations";
import { shouldSubmitOnEnter } from "@/lib/composer-keyboard";
import { useImeComposing } from "@/lib/use-ime-composing";
import type { SpaceMemoryFile } from "@/lib/space-items";
import {
  AskUserOptions,
  extractAskUserPayload,
  extractMessageSegments,
  leadingTraceEvents,
  type MessageSegment,
} from "@/components/chat/home/AskUserOptions";
import {
  collectMasteryAnswerRejections,
  collectMasteryGrades,
  collectMasterySkips,
  extractMasteryQuestion,
  type MasteryGradeResult,
  type MasteryAnswerRejection,
  type MasteryQuestion,
} from "@/lib/mastery-question";
import { extractSetupCredential } from "@/lib/setup-signals";
import { extractPartnerDraft } from "@/lib/partner-draft";
import { extractCreationDraft } from "@/lib/creation-draft";
import { extractMasteryHandoffs } from "@/lib/mastery-handoff";
import ContextReferenceTree, {
  type ContextTreeItem,
} from "@/components/chat/home/ContextReferenceTree";
import {
  AssistantActivity,
  NestedTraceFlow,
  TraceFlow,
} from "@/features/chat/trace/TracePresentation";
import { hasSettledFinalRound } from "@/features/chat/trace/selectors";
import type { MessageTraceMetadata } from "@/features/chat/trace/memory";
import {
  supportsSubmissionReplacement,
  type OrphanedFailedTurn,
} from "@/lib/session-api";
import { agentGlyph } from "@/components/agents/agent-icons";
import { useConsultationReference } from "@/hooks/useConsultationReference";
import { useConnectedAgentKinds } from "@/hooks/useConnectedAgentKinds";
import { useUserMessageMath } from "@/context/user-message-math-context";
import { usePartner } from "@/hooks/usePartnerRoster";
import { AnswererMark } from "@/features/chat/trace/AnswererMark";
import { answererOf, parseAnswerBy } from "@/features/chat/trace/answerer";
import {
  authoritativeResearchReport,
  isConfirmedResearchFollowup,
  researchFollowupStatus,
} from "@/lib/deep-research-report";

type MasterySnapshot = Pick<MasteryTopic, "next" | "path_revision">;

const UserMathText = dynamic(() => import("./UserMathText"), { ssr: false });

/**
 * An optional renderer must never take the transcript down with it. If the
 * math chunk fails to load or a formula throws mid-render, the bubble falls
 * back to the literal message text.
 */
class UserMathBoundary extends Component<
  { fallback: ReactNode; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error("User message math rendering failed", error);
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

const PartnerDraftCard = dynamic(
  () =>
    import("@/components/chat/home/PartnerDraftCard").then(
      (module) => module.PartnerDraftCard,
    ),
  { ssr: false },
);
const CreationDraftCard = dynamic(
  () =>
    import("@/components/chat/home/CreationDraftCard").then(
      (module) => module.CreationDraftCard,
    ),
  { ssr: false },
);
const SetupCredentialCard = dynamic(
  () =>
    import("@/components/chat/home/SetupCredentialCard").then(
      (module) => module.SetupCredentialCard,
    ),
  { ssr: false },
);

const RagSourceFigures = dynamic(
  () =>
    import("@/components/chat/RagSourceFigures").then(
      (module) => module.RagSourceFigures,
    ),
  { ssr: false },
);

const GeneratedFileCardList = dynamic(() => import("./GeneratedFileCardList"), {
  ssr: false,
});

const MathAnimatorViewer = dynamic(
  () => import("@/components/math-animator/MathAnimatorViewer"),
  {
    ssr: false,
  },
);
const MasteryQuestionCard = dynamic(
  () => import("@/components/chat/home/MasteryQuestionCard"),
  {
    ssr: false,
  },
);
const MasterySourcePresentation = dynamic(
  () =>
    import("@/components/chat/home/MasterySourcePresentation").then(
      (module) => module.MasterySourcePresentation,
    ),
  { ssr: false },
);
const MasterySourcePages = dynamic(
  () =>
    import("@/components/chat/home/MasterySourcePresentation").then(
      (module) => module.MasterySourcePages,
    ),
  { ssr: false },
);
const MasteryHandoffCards = dynamic(
  () =>
    import("@/components/chat/home/MasteryHandoffCard").then(
      (module) => module.MasteryHandoffCards,
    ),
  { ssr: false },
);
const QuizViewer = dynamic(() => import("@/components/quiz/QuizViewer"), {
  ssr: false,
});

const ResearchOutlineEditor = dynamic(
  () => import("@/components/research/ResearchOutlineEditor"),
  {
    ssr: false,
  },
);
const VisualizationViewer = dynamic(
  () => import("@/components/visualize/VisualizationViewer"),
  {
    ssr: false,
  },
);
const VideoLessonViewer = dynamic(
  () => import("@/components/video-lesson/VideoLessonViewer"),
  {
    ssr: false,
  },
);

interface ChatMessageItem {
  id?: MessageId;
  role: "user" | "assistant" | "system";
  content: string;
  capability?: string;
  events?: StreamEvent[];
  trace?: MessageTraceMetadata;
  attachments?: MessageAttachment[];
  requestSnapshot?: MessageRequestSnapshot;
  parentMessageId?: MessageId | null;
  /** The server never accepted this submission (#1594) — rendered as an
   *  unsent message, not an ordinary sent one. */
  failedSubmission?: boolean;
  failedSubmissionNoLlmAccess?: boolean;
  failedSubmissionNeedsReview?: boolean;
  orphanedFailedTurn?: OrphanedFailedTurn;
  mathVerify?: MathVerifyRecord;
}

interface NotebookReferenceGroup {
  notebookId: string;
  notebookName: string;
  count: number;
}

/**
 * What a run of working-out actually contains, for the memo below.
 *
 * Prose is identified by its length rather than its text because a streamed
 * segment only ever grows; a run of steps by how many events it holds.
 *
 * ``settled`` says a turn has moved on to writing its answer, and then only
 * the shape matters. The region a turn is working in stays open in the event
 * stream and keeps absorbing everything that arrives, so a finished run of
 * steps went on counting the answer's own deltas — 3300 events for a trace
 * drawing two rows — and reported itself as changed on every one of them.
 * Nothing below the answer can alter the working-out above it: a new round
 * would take the answer back into the process, which moves the shape.
 */
/**
 * The width of an ActivityRow's mark column: the 15px dot cell, the 10px gap
 * after it, and the 2px the stack insets itself by. Pulling a row left by
 * this lands its text on the same edge as the prose around it.
 */
const ROW_GUTTER = 27;

function processContentKey(
  segments: MessageSegment[],
  settled: boolean,
): string {
  return segments
    .map((seg) =>
      seg.kind === "ask_user"
        ? `q${seg.key}:${JSON.stringify(seg.data)}`
        : settled
          ? seg.key
          : seg.kind === "text"
            ? `t${seg.key}:${seg.text.length}`
            : seg.kind === "trace"
              ? `r${seg.key}:${seg.events.length}`
              : seg.key,
    )
    .join("|");
}

/**
 * Prose and the steps it introduced, in the order they were written.
 *
 * Spacing is owned here rather than left to each piece. Markdown carries a
 * bottom margin and the trace rows carried only a top one, so a row sat 24px
 * below the sentence that introduced it and flush against the one that
 * followed — reading as a heading for the next paragraph instead of as the
 * step between them. Both margins are stripped and one gap governs the whole
 * column, so the rhythm is even whichever way you read it.
 *
 * Alignment is owned here too, for the same reason. A trace row carries its
 * own mark column, so its text started {@link ROW_GUTTER}px right of the
 * prose above it and the column had four left edges inside 42px — the rule,
 * the prose, the dots, the row text. Read down it, every other line stepped
 * sideways. The rows are pulled back by exactly that gutter instead, which
 * leaves two edges: one content edge that prose and steps share, and the
 * dots hanging in the margin beside it, which is what a bullet gutter is.
 *
 * Memoized on what it holds rather than on the props it is handed.
 * ``messageSegments`` is rebuilt from scratch on every streamed delta, so the
 * working-out — which stops changing the moment a turn starts writing its
 * answer — arrived as a brand-new element tree on every frame of that answer.
 * React cannot skip a subtree whose elements it has never seen, so the whole
 * trace re-rendered for the answer's full length: profiled over one 35s turn,
 * 2905 renders costing 10.3s, none of which changed a pixel.
 *
 * ``events`` is deliberately left out of the comparison. It is read only to
 * verify reading-material locators, and anything that could verify one is a
 * tool call — which lands in a run of steps and moves the key on its own.
 */
const ProcessBody = memo(
  function ProcessBody({
    segments,
    formulaOffsets,
    events,
    language,
    isStreaming,
    readingMaterialId,
    readingMaterialRevision,
  }: {
    segments: MessageSegment[];
    formulaOffsets?: ReadonlyMap<string, FormulaOffsets>;
    events: StreamEvent[];
    /** The turn has moved on to its answer, so this run is finished. */
    settled: boolean;
    language?: string;
    isStreaming?: boolean;
    readingMaterialId?: string;
    readingMaterialRevision?: number;
  }) {
    return (
      <div
        className="flex flex-col gap-3"
        // The padding is the content edge — where prose starts and where a
        // row's text is pulled back to. Wide enough to hold the dots.
        style={{ paddingLeft: ROW_GUTTER }}
      >
        {segments.map((seg) =>
          seg.kind === "text" ? (
            <div key={seg.key} className="[&_.md-renderer>*:last-child]:mb-0">
              <AssistantResponse
                content={seg.text}
                formulaOffsets={formulaOffsets?.get(seg.key)}
                language={language}
                isStreaming={isStreaming}
                readingMaterialId={readingMaterialId}
                readingMaterialRevision={readingMaterialRevision}
                events={events}
              />
            </div>
          ) : seg.kind === "trace" ? (
            <div
              key={seg.key}
              className="[&>div]:mb-0"
              style={{ marginLeft: -ROW_GUTTER }}
            >
              <TraceFlow events={seg.events} isStreaming={isStreaming} />
            </div>
          ) : seg.kind === "ask_user" && seg.data.resolved ? (
            <AskUserOptions
              key={seg.key}
              data={seg.data}
              onSubmit={() => false}
            />
          ) : null,
        )}
      </div>
    );
  },
  (a, b) =>
    a.formulaOffsets === b.formulaOffsets &&
    a.language === b.language &&
    a.isStreaming === b.isStreaming &&
    a.settled === b.settled &&
    a.readingMaterialId === b.readingMaterialId &&
    a.readingMaterialRevision === b.readingMaterialRevision &&
    processContentKey(a.segments, a.settled) ===
      processContentKey(b.segments, b.settled),
);

/**
 * A run of working-out that folds itself away.
 *
 * Used for the runs that follow a card — the leading run rides in the
 * message's activity header instead, which is already a disclosure and
 * already pinned at the top, so the common turn shows one line of chrome
 * rather than two.
 */
function ProcessFold({
  segments,
  settled,
  children,
}: {
  segments: MessageSegment[];
  /** The turn has moved on: fold by default, and say what is inside. */
  settled: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const [userOpen, setUserOpen] = useState<boolean | null>(null);
  const open = userOpen ?? !settled;
  const toolCalls = countProcessToolCalls(segments);

  return (
    <div className="mb-3">
      {/* Same shape as the activity header this fold echoes: the label first,
          the caret after it. The header has an orb holding the left column,
          so a leading caret here would make the two controls read as two
          different kinds of thing. */}
      <button
        type="button"
        onClick={() => setUserOpen(!open)}
        aria-expanded={open}
        className="group/act flex items-center gap-2 text-left text-[12px] font-medium text-[var(--muted-foreground)]/55 transition-colors hover:text-[var(--foreground)]"
      >
        {toolCalls > 0
          ? t("{{count}} tool calls", { count: toolCalls })
          : t("Working notes")}
        <FoldCaret open={open} />
      </button>
      <ActivityFold open={open}>
        <div className="pt-1">{children}</div>
      </ActivityFold>
    </div>
  );
}

/**
 * What the learner sent while this turn was working, where the turn read it.
 *
 * Drawn as the learner's own bubble, only smaller, so the reply reads as one
 * conversation: the work above was done before it arrived, and everything
 * below was written knowing it.
 */
function SentMidTurn({ messages }: { messages: string[] }) {
  const { t } = useTranslation();
  const renderMath = useUserMessageMath();
  return (
    <div
      data-sent-mid-turn="true"
      className="my-3 flex flex-col items-end gap-1"
    >
      <span className="pr-1 text-[11px] text-[var(--muted-foreground)]">
        {t("You, while it worked")}
      </span>
      {messages.map((text, index) => (
        <div
          key={index}
          dir="auto"
          className="max-w-[85%] whitespace-pre-wrap rounded-2xl bg-[var(--secondary)] px-3.5 py-2 text-[13.5px] leading-relaxed text-[var(--foreground)]"
        >
          {renderMath ? (
            <UserMathBoundary
              fallback={<LearningText size={13.5}>{text}</LearningText>}
            >
              <UserMathText content={text} size={13.5} />
            </UserMathBoundary>
          ) : (
            <LearningText size={13.5}>{text}</LearningText>
          )}
        </div>
      ))}
    </div>
  );
}

/**
 * One row of the assistant message: a run of working-out, a card, or answer
 * prose. Cards and the answer stand on their own; a process run is what the
 * turn did before either of them and folds away once the turn has settled.
 */
type MessageBlock =
  | { kind: "process"; key: string; segments: MessageSegment[] }
  | { kind: "card"; key: string; segment: MessageSegment }
  | { kind: "answer"; key: string; segment: MessageSegment };

/**
 * Split a message into its blocks.
 *
 * A mastery question ends its turn, so the prose introducing it is teaching,
 * not commentary awaiting a later answer. Keep learner-facing text since the
 * previous card outside the fold even when tool work separates its parts.
 * Reasoning and tool payloads are trace segments and still fold normally.
 * Answered clarifications belong to the same process as the
 * work before and after them; only pending cards stand outside the fold.
 */
function buildMessageBlocks(
  segments: MessageSegment[],
  answerStart: number,
  isMastery: boolean,
): MessageBlock[] {
  const teaching = new Set<number>();
  const preserveTeachingBefore = (index: number) => {
    let before = index - 1;
    while (before >= 0 && segments[before].kind === "trace") before -= 1;
    // Later tool work cannot demote an already-written lesson into working
    // notes in a Mastery turn. Ordinary chat preserves only the immediate
    // introduction to its question, keeping earlier exploration folded.
    while (before >= 0) {
      const preceding = segments[before];
      if (preceding.kind === "text") teaching.add(before);
      else if (!isMastery || preceding.kind !== "trace") break;
      before -= 1;
    }
  };
  segments.forEach((segment, index) => {
    if (segment.kind === "mastery_question") preserveTeachingBefore(index);
  });
  // Keep Mastery teaching/feedback visible before an assessment arrives and
  // when a turn ends with bookkeeping without posing an assessment at all.
  if (isMastery) preserveTeachingBefore(segments.length);
  const blocks: MessageBlock[] = [];
  let run: MessageSegment[] = [];
  const flush = () => {
    if (!run.length) return;
    blocks.push({ kind: "process", key: `p-${run[0].key}`, segments: run });
    run = [];
  };
  segments.slice(0, answerStart).forEach((segment, index) => {
    if (
      (segment.kind === "ask_user" && !segment.data.resolved) ||
      segment.kind === "mastery_question" ||
      // A presented lesson page is part of the lesson, not working-out.
      segment.kind === "source_view" ||
      // The learner's own words are conversation, not working-out to fold.
      segment.kind === "user_input"
    ) {
      flush();
      blocks.push({ kind: "card", key: segment.key, segment });
      return;
    }
    if (teaching.has(index)) {
      flush();
      blocks.push({ kind: "answer", key: segment.key, segment });
      return;
    }
    run.push(segment);
  });
  flush();
  segments.slice(answerStart).forEach((segment) => {
    blocks.push({ kind: "answer", key: segment.key, segment });
  });
  return blocks;
}

/**
 * How many steps a run of working-out took, for the line that names it.
 *
 * Steps only. Counting the paragraphs of commentary alongside them read as a
 * measure of how much was said rather than how much was done, which is the
 * thing a reader is deciding whether to open.
 */
function countProcessToolCalls(segments: MessageSegment[]): number {
  let toolCalls = 0;
  for (const segment of segments) {
    if (segment.kind !== "trace") continue;
    for (const event of segment.events) {
      if (event.type === "tool_call") toolCalls += 1;
    }
  }
  return toolCalls;
}

/**
 * Files the assistant produced this turn (exec/code/media artifacts),
 * rendered as openable cards under the message — click to open in the Viewer
 * side panel, same path as user uploads. Sources: persisted ``generated``
 * attachments on the message (durable) merged with artifacts from streamed
 * tool_result events (live, while the turn is still running), deduped by URL.
 *
 * An image the reply already embeds with ``![](...)`` is drawn there, so its
 * card is left out; showing both reads as the figure appearing twice.
 */
export function GeneratedFileCards({
  attachments,
  events,
  content,
  onOpen,
}: {
  attachments: MessageAttachment[];
  events?: StreamEvent[];
  /** The reply text, used to tell which images are already shown inline. */
  content?: string;
  onOpen?: (attachment: MessageAttachment) => void;
}) {
  const files = useMemo(() => {
    const merged = mergeGeneratedFiles(attachments, events);
    if (!content) return merged;
    const unlinked = new Set(
      unlinkedGeneratedFiles(content, merged, { imagesOnly: true }),
    );
    return merged.filter(
      (file) => !file.mime_type?.startsWith("image/") || unlinked.has(file),
    );
  }, [attachments, events, content]);
  if (!files.length) return null;
  return <GeneratedFileCardList files={files} onOpen={onOpen} />;
}

export const AssistantMessage = memo(function AssistantMessage({
  msg,
  isStreaming,
  outlineStatus,
  sessionId,
  language,
  onConfirmOutline,
  onSubmitUserReply,
  onAnswerMasteryQuestion,
  onSkipMasteryQuestion,
  onChallengeMasteryQuestion,
  researchRequestSnapshot,
  onTraceToggle,
  masteryGrades,
  masteryTopic,
  masteryTurnRunning,
  masterySkips,
  masteryAnswerRejections,
}: {
  msg: {
    id?: MessageId;
    content: string;
    capability?: string;
    events?: StreamEvent[];
    trace?: MessageTraceMetadata;
  };
  isStreaming?: boolean;
  /**
   * Every mastery verdict in the conversation, by question id. Collected once
   * for the whole list because a question answered in the composer is graded a
   * turn later than it was posed, and its card should still show the answer.
   */
  masteryGrades?: Map<string, MasteryGradeResult>;
  masteryTopic?: MasterySnapshot;
  masteryTurnRunning?: boolean;
  /** Every question the learner dropped, by id — collected the same way and
   *  for the same reason: the skip lands on a later turn than the card. */
  masterySkips?: Set<string>;
  masteryAnswerRejections?: Map<string, MasteryAnswerRejection>;
  outlineStatus?: "editing" | "researching" | "done" | "failed";
  sessionId?: string | null;
  language?: string;
  researchRequestSnapshot?: MessageRequestSnapshot | null;
  /** Notified when a persisted trace is opened or collapsed. Takes the id so
   *  the list can hand one callback to every row — see ``handleTraceToggle``. */
  onTraceToggle?: (messageId: MessageId, open: boolean) => void;
  onConfirmOutline?: (
    outline: Array<{ title: string; overview: string }>,
    topic: string,
    researchConfig?: Record<string, unknown> | null,
    requestSnapshot?: MessageRequestSnapshot | null,
  ) => void;
  /**
   * Submit a reply for a turn that is paused on ``ask_user``. Wired
   * through from the page so the card's option-buttons / free-text
   * input can deliver the user's selection back to the backend over
   * the unified WebSocket. Triggers a same-turn resume (no new user
   * bubble). Accepts either a flat string (legacy single-question) or
   * a structured object with per-question ``answers`` (v2 path).
   */
  onSubmitUserReply?: (
    reply:
      | string
      | {
          text?: string;
          answers?: Array<{ questionId: string; text: string }>;
        },
  ) => void | boolean | Promise<void | boolean>;
  /**
   * Answer a mastery question card. Unlike ``onSubmitUserReply`` this does
   * NOT resume a paused turn — posing a mastery question ends its turn, so
   * the answer starts the next one, exactly as typing it would. That is what
   * keeps the learner free to answer, ask something else, or come back later.
   */
  onAnswerMasteryQuestion?: (answer: {
    questionId: string;
    text: string;
    answers?: Array<{ questionId: string; text: string }>;
  }) => void | boolean | Promise<void | boolean>;
  /** Drop a question the learner does not want to answer. Same turn-starting
   *  shape as answering it, because the engine holds one open question per
   *  path: without this the tutor's next question is this same one again. */
  onSkipMasteryQuestion?: (
    questionId: string,
  ) => void | boolean | Promise<void | boolean>;
  onChallengeMasteryQuestion?: (
    questionId: string,
  ) => void | boolean | Promise<void | boolean>;
}) {
  const { t } = useTranslation();
  const events = useMemo(() => msg.events ?? [], [msg.events]);
  const readingMaterialId = researchRequestSnapshot?.readingMaterialId;
  const readingMaterialRevision =
    researchRequestSnapshot?.readingMaterialRevision;
  // The language this reply was generated in, as recorded on the turn's
  // request snapshot when it was sent. Prose is tagged with it rather than
  // the session's current language so changing the reply language never
  // re-tags past replies (a Chinese answer keeps zh fonts after the session
  // moves on to Japanese). Replies without a recorded language — legacy
  // rows from before snapshots carried it — fall back to the session
  // language, which is the best guess available for them.
  const turnLanguage = researchRequestSnapshot?.language || language;
  const resultEvent = useMemo(
    () => msg.events?.find((event) => event.type === "result") ?? null,
    [msg.events],
  );

  const outlinePreview = useMemo(() => {
    if (msg.capability !== "deep_research" || !resultEvent) return null;
    const meta = resultEvent.metadata as Record<string, unknown> | undefined;
    if (!meta?.outline_preview) return null;
    return {
      sub_topics: (meta.sub_topics ?? []) as Array<{
        title: string;
        overview: string;
      }>,
      topic: String(meta.topic ?? ""),
      research_config: (meta.research_config ?? null) as Record<
        string,
        unknown
      > | null,
    };
  }, [msg.capability, resultEvent]);

  const quizQuestions = useMemo(() => {
    if (msg.capability !== "deep_question") return null;
    // Once the final result event lands, it's authoritative — it carries
    // the canonical summary.results[]. Until then, accumulate questions
    // from the live ``quiz_question_emitted`` content events so the
    // QuizViewer can render each card the moment it's generated.
    if (resultEvent) return extractQuizQuestions(resultEvent.metadata);
    return extractStreamingQuizQuestions(msg.events ?? []);
  }, [msg.capability, msg.events, resultEvent]);

  // Turn identity for the quiz card. Derived from the streamed events, not
  // just the final result event — during generation the result hasn't landed
  // yet, and a null turn id would let the QuizViewer fall back to
  // session-wide notebook state from a previous quiz (issue #677).
  const quizTurnId = useMemo(() => {
    if (msg.capability !== "deep_question") return null;
    return extractQuizTurnId(msg.events);
  }, [msg.capability, msg.events]);

  const mathAnimatorResult = useMemo(() => {
    if (msg.capability !== "math_animator" || !resultEvent) return null;
    return extractMathAnimatorResult(resultEvent.metadata);
  }, [msg.capability, resultEvent]);

  const visualizeResult = useMemo(() => {
    if (msg.capability !== "visualize" || !resultEvent) return null;
    return extractVisualizeResult(resultEvent.metadata);
  }, [msg.capability, resultEvent]);

  const videoLessonResult = useMemo(() => {
    // A one-turn capability or a resumed turn may still have the composer's
    // chat label. The capability that emitted the result is authoritative.
    // Ignore earlier intermediate results that do not carry a playable page.
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index];
      if (
        event.type !== "result" ||
        (event.source !== "video_lesson" && msg.capability !== "video_lesson")
      )
        continue;
      const lesson = extractVideoLessonResult(event.metadata);
      if (lesson) return lesson;
    }
    return null;
  }, [msg.capability, events]);

  // Detect the ``ask_user`` terminator payload: when the assistant turn
  // ended via the ``ask_user`` tool, this is the question the user is
  // expected to answer next. Render option chips below the message.
  const askUserPayload = useMemo(
    () => extractAskUserPayload(msg.events, { streaming: isStreaming }),
    [msg.events, isStreaming],
  );
  // A graded mastery question travels on the same pause channel as a
  // clarifying one: the study card that renders it shows the objective, the
  // attempt and the verdict, none of which the generic card has anywhere to
  // put.
  //
  // Only the last one is read here, for the surfaces that pin a single card
  // below the body. The default surface renders a card per segment instead —
  // a turn resumes on this same message after every answer, so working one
  // objective leaves a run of questions, and each card must show the question
  // it actually asked.
  const latestMasteryQuestion = useMemo(
    () => extractMasteryQuestion(msg.events),
    [msg.events],
  );
  // ``false`` — never a silent no-op — so a card with nowhere to send its
  // answer reopens instead of spinning forever. See ``submitUserReply``.
  const submitReply = useCallback(
    (reply: {
      text?: string;
      answers?: Array<{ questionId: string; text: string }>;
    }) => (onSubmitUserReply ? onSubmitUserReply(reply) : false),
    [onSubmitUserReply],
  );
  // The card is answered by sending the next message, so "already answered"
  // cannot come from a resolved pause any more — the turn that posed it is
  // long over. The verdict is the durable signal, and it survives a reload.
  const renderMasteryCard = useCallback(
    (question: MasteryQuestion) => {
      const grade = masteryGrades?.get(question.questionId) ?? null;
      const next = masteryTopic?.next;
      const activeGroup = next?.session_id === sessionId ? next?.active_group : undefined;
      // The outline can close a group before its first grade. Only a topic
      // newer than the grade (or the question itself) can establish that.
      const revision = grade?.pathRevision ?? question.pathRevision;
      const released = question.questionType === "group" &&
        (!grade || grade.complete === false) &&
        masteryTopic !== undefined &&
        next?.pending_question !== undefined &&
        next.pending_question?.question_id !== question.questionId &&
        (revision === undefined ? !isStreaming : masteryTopic.path_revision > revision);
      return (
        <MasteryQuestionCard
          question={question}
          released={released}
          savedStates={activeGroup?.question_id === question.questionId ? activeGroup.states : undefined}
          canRetrySavedAnswers={Boolean(onAnswerMasteryQuestion)}
          masteryTurnRunning={masteryTurnRunning}
          grade={grade}
          answered={
            Boolean(grade) &&
            grade?.complete !== false &&
            grade?.final !== false
          }
          skipped={masterySkips?.has(question.questionId) ?? false}
          submittedAnswer={grade?.learnerAnswer ?? ""}
          rejectionKey={
            !grade || grade.complete === false || grade.final === false
              ? masteryAnswerRejections?.get(question.questionId)?.retryKey
              : undefined
          }
          onSubmit={({ text, answers }) =>
            onAnswerMasteryQuestion
              ? onAnswerMasteryQuestion({
                  questionId: question.questionId,
                  text: String(text ?? ""),
                  ...(question.questionType === "group" ? { answers } : {}),
                })
              : false
          }
          onSkip={onSkipMasteryQuestion}
          onChallenge={onChallengeMasteryQuestion}
        />
      );
    },
    [
      isStreaming,
      masteryTopic,
      sessionId,
      masteryGrades,
      masterySkips,
      masteryTurnRunning,
      masteryAnswerRejections,
      onAnswerMasteryQuestion,
      onSkipMasteryQuestion,
      onChallengeMasteryQuestion,
    ],
  );
  // Set by ``request_credential`` when a configuration step needs a secret the
  // assistant must not handle itself.
  const setupCredential = useMemo(
    () => extractSetupCredential(msg.events),
    [msg.events],
  );

  const partnerDraft = useMemo(
    () => extractPartnerDraft(msg.events),
    [msg.events],
  );

  const creationDraft = useMemo(
    () => extractCreationDraft(msg.events),
    [msg.events],
  );

  // Set by the mastery navigation tools when the learner asked to be taken
  // back to something they are studying. The offer carries a
  // destination, a reason, an editable opening line — for the surface that
  // actually teaches it.
  const masteryHandoffs = useMemo(
    () => extractMasteryHandoffs(msg.events),
    [msg.events],
  );

  const body = msg.content;

  // Interleaved segments for the default chat surface: the message is laid
  // out in the order it was written — what DeepTutor said it was about to do,
  // the work it then did, what it found, and so on down to the closing answer.
  // Only walked when this message will actually render through the default
  // branch (the research / quiz / animator / visualize branches have their own
  // layout and pin their cards elsewhere).
  const useInlineSegments =
    !outlinePreview &&
    !mathAnimatorResult &&
    !visualizeResult &&
    !videoLessonResult &&
    !(quizQuestions && quizQuestions.length > 0);
  const messageSegments = useMemo(
    () =>
      useInlineSegments
        ? extractMessageSegments(msg.events, msg.content, {
            streaming: isStreaming,
          })
        : [],
    [useInlineSegments, msg.events, msg.content, isStreaming],
  );
  // Pages already drawn at the tool call that presented them; the fallback
  // below only stacks the ones this layout had no place for.
  const placedSourcePages = useMemo(() => {
    const urls = new Set<string>();
    if (!useInlineSegments) return urls;
    for (const seg of messageSegments) {
      if (seg.kind === "source_view")
        seg.pages.forEach((page) => urls.add(page.preview_url));
    }
    return urls;
  }, [useInlineSegments, messageSegments]);
  // Either card kind: a clarifying ask_user, or a posed mastery question.
  const hasInlineCards =
    useInlineSegments &&
    messageSegments.some(
      (seg) => seg.kind === "ask_user" || seg.kind === "mastery_question",
    );
  // Lay the body out from the segments whenever there is more to place than
  // one run of prose. A message with nothing but text gets the plain body
  // branch below, which is the same thing with less machinery.
  const useSegmentLayout =
    useInlineSegments && messageSegments.some((seg) => seg.kind !== "text");
  const hasVerificationItems = Boolean(
    useMathVerifyContext()?.record?.items?.length,
  );
  const formulaOffsets = useMemo(
    () =>
      useSegmentLayout && hasVerificationItems
        ? segmentFormulaOffsets(messageSegments)
        : undefined,
    [useSegmentLayout, hasVerificationItems, messageSegments],
  );
  // Every trace row now renders inline, where the work happened. The header
  // block keeps its status line and nothing else — leaving rows up there too
  // would show each step twice.
  const headerTraceEvents = useMemo(
    () =>
      useSegmentLayout
        ? leadingTraceEvents(events, messageSegments)
        : undefined,
    [useSegmentLayout, messageSegments, events],
  );

  // Where the working-out stops and the answer starts.
  //
  // Everything a turn writes is worth watching while it works, and almost
  // none of it is worth re-reading afterwards. So the two are separate
  // layers: the process stays open and streams live, then folds itself into
  // one line the moment the turn settles into its closing answer.
  //
  // The boundary is the trailing run of prose — the text after the last step —
  // and it is structural, not timed: whatever is being written right now is
  // always placed as the answer, from its first character.
  // Teaching before a mastery question is also answer prose; the block
  // builder preserves it separately because that card ends the turn.
  //
  // Waiting for the terminal round before promoting it is what an earlier cut
  // did, and it meant the closing answer streamed INSIDE the collapsible
  // process and jumped out of it once finished. That leaks a question the
  // reader should never have been asked to hold — "is this the answer yet?" —
  // and it is a question we cannot answer at that point anyway: a round only
  // reveals whether it called tools after its prose is complete.
  //
  // Placing it optimistically inverts which case pays. Commentary is demoted
  // into the process when its round turns out to have called a tool, and that
  // costs one 14px slide at the exact moment the tool row appears below it —
  // motion that reads as the two being grouped. The answer, which is the text
  // the reader actually came for, never moves at all.
  const answerStart = useMemo(() => {
    let idx = messageSegments.length;
    while (idx > 0 && messageSegments[idx - 1].kind === "text") idx -= 1;
    return idx;
  }, [messageSegments]);
  // A turn that has started writing its answer is no longer changing the
  // working-out above it, which is what lets that whole subtree stop
  // re-deriving itself on every delta. Structural, like the boundary: if a new
  // round starts, the answer goes back into the process and this goes false.
  const processSettled = answerStart < messageSegments.length;
  // Separately again: whether the working-out folds itself away. This is the
  // one thing that does need the terminal-round signal, since it is the claim
  // that there is no more work coming at all.
  const settledIntoAnswer = !isStreaming || hasSettledFinalRound(events);
  // Pending questions stay outside the disclosure so they remain answerable.
  // Once answered, a clarification joins the surrounding process so resumed
  // work continues under the original activity header.
  const messageBlocks = useMemo(
    () =>
      buildMessageBlocks(
        messageSegments,
        answerStart,
        msg.capability === "mastery_path",
      ),
    [messageSegments, answerStart, msg.capability],
  );
  // The leading run rides in the activity header, which is already pinned at
  // the top and already is a disclosure — giving it the process keeps the
  // message to ONE line of chrome instead of a status line plus a fold.
  // Only the segment layout hands its process to the header; a message with
  // nothing but prose renders through the plain body branch below, which would
  // otherwise draw the same opening sentence a second time.
  const headerProcess =
    useSegmentLayout && messageBlocks[0]?.kind === "process"
      ? messageBlocks[0]
      : null;
  const bodyBlocks = headerProcess ? messageBlocks.slice(1) : messageBlocks;

  const renderSegments = useCallback(
    (segments: MessageSegment[]) => (
      <ProcessBody
        segments={segments}
        formulaOffsets={formulaOffsets}
        events={events}
        settled={processSettled}
        language={turnLanguage}
        isStreaming={isStreaming}
        readingMaterialId={readingMaterialId}
        readingMaterialRevision={readingMaterialRevision}
      />
    ),
    [
      turnLanguage,
      isStreaming,
      readingMaterialId,
      readingMaterialRevision,
      events,
      formulaOffsets,
      processSettled,
    ],
  );
  const headerProcessSummary = useMemo(() => {
    if (!headerProcess) return undefined;
    const toolCalls = countProcessToolCalls(headerProcess.segments);
    return toolCalls > 0
      ? t("{{count}} tool calls", { count: toolCalls })
      : undefined;
  }, [headerProcess, t]);

  // A turn handed to a partner or an agent is theirs: the header shows them.
  const answerer = useMemo(() => answererOf(events), [events]);

  const researchInProgress =
    outlineStatus === "researching" ||
    outlineStatus === "done" ||
    outlineStatus === "failed";
  const showResearchBody =
    Boolean(outlinePreview) && researchInProgress && Boolean(msg.content);

  return (
    <>
      {/* Activity block pinned to the TOP: the status header
          ("DeepTutor Exploring… · 8s" → "DeepTutor responded. · 10s") with
          the exploring trace nested beneath it — expanded while DeepTutor is
          still working, collapsed once it settles into the final answer. */}
      <AssistantActivity
        events={events}
        answerer={answerer}
        traceEvents={headerTraceEvents}
        isStreaming={isStreaming}
        content={msg.content}
        // ``events`` is a preview of a persisted turn — the events marking
        // where it began are not in it — so the header times the turn from
        // this span instead of from what survived the preview.
        traceBounds={msg.trace}
        // The settled preview drops ``thinking``, which for a round that
        // called no tools is the whole trace. Say that the server still holds
        // it, so the header stays openable and the click can fetch it.
        hasStoredTrace={Boolean(
          msg.trace?.turn_id &&
          (msg.trace?.truncated ||
            (msg.trace?.total ?? 0) > (msg.events?.length ?? 0)),
        )}
        className="mb-3"
        onTraceToggle={
          msg.id != null && msg.trace?.turn_id
            ? (open) => onTraceToggle?.(msg.id!, open)
            : undefined
        }
        // The turn's working-out, folded behind this same header. One line of
        // chrome does both jobs: it says what is happening while the turn runs
        // and, once it settles, what it did on the way to the answer.
        processContent={
          headerProcess ? renderSegments(headerProcess.segments) : undefined
        }
        processSummary={headerProcessSummary}
      />
      {outlinePreview && outlinePreview.sub_topics.length > 0 ? (
        <>
          {/* Layout for the merged research bubble:
                1. trace rows (above, via TraceFlow)
                2. ask_user Q&A summary (collapsible once research starts)
                3. Outline editor (auto-collapses once locked)
                4. Final report body (only after research is underway)
              The Q&A intentionally sits ABOVE the outline so the user
              sees the path that produced the outline before the outline
              itself. */}
          {askUserPayload ? (
            <AskUserOptions
              data={askUserPayload}
              onSubmit={submitReply}
              collapsible={researchInProgress}
              defaultCollapsed={researchInProgress}
            />
          ) : null}
          <ResearchOutlineEditor
            outline={outlinePreview.sub_topics}
            topic={outlinePreview.topic}
            onConfirm={(items) =>
              onConfirmOutline?.(
                items,
                outlinePreview.topic,
                outlinePreview.research_config,
                researchRequestSnapshot,
              )
            }
            status={outlineStatus}
          />
          {showResearchBody ? (
            <AssistantResponse
              content={msg.content}
              language={turnLanguage}
              messageId={msg.id}
              isStreaming={isStreaming}
              readingMaterialId={readingMaterialId}
              readingMaterialRevision={readingMaterialRevision}
              events={events}
            />
          ) : null}
        </>
      ) : mathAnimatorResult ? (
        <MathAnimatorViewer result={mathAnimatorResult} />
      ) : visualizeResult ? (
        <VisualizationViewer result={visualizeResult} />
      ) : videoLessonResult ? (
        <>
          <VideoLessonViewer result={videoLessonResult} />
          {msg.content ? (
            <AssistantResponse
              content={msg.content}
              language={turnLanguage}
              messageId={msg.id}
              isStreaming={isStreaming}
              readingMaterialId={readingMaterialId}
              readingMaterialRevision={readingMaterialRevision}
              events={events}
            />
          ) : null}
        </>
      ) : quizQuestions && quizQuestions.length > 0 ? (
        <>
          {/* The quiz preface (the "I researched X, now let me quiz you on Y"
              sentence the user watched stream in) rides along ABOVE the quiz
              card. Without this, the streamed text
              vanishes from the bubble the moment the first card appears
              because the branch above is mutually exclusive with
              <AssistantResponse>. The body is already free of the
              per-question markdown — the pipeline trims that out of
              ``msg.content`` since the QuizViewer renders the cards
              themselves. */}
          {msg.content ? (
            <AssistantResponse
              content={msg.content}
              language={turnLanguage}
              messageId={msg.id}
              isStreaming={isStreaming}
              readingMaterialId={readingMaterialId}
              readingMaterialRevision={readingMaterialRevision}
              events={events}
            />
          ) : null}
          <QuizViewer
            questions={quizQuestions}
            sessionId={sessionId}
            turnId={quizTurnId}
            language={language}
          />
        </>
      ) : useSegmentLayout ? (
        // Default chat surface. The working-out (prose interleaved with the
        // steps it introduced) is one layer, folded once the turn settles; the
        // closing answer is the other and always stands plain. Pending cards
        // stay outside the process until the user answers them.
        bodyBlocks.map((block) =>
          block.kind === "process" ? (
            <ProcessFold
              key={block.key}
              segments={block.segments}
              settled={settledIntoAnswer}
            >
              {renderSegments(block.segments)}
            </ProcessFold>
          ) : block.kind === "card" ? (
            block.segment.kind === "mastery_question" ? (
              <div key={block.key}>
                {renderMasteryCard(block.segment.question)}
              </div>
            ) : block.segment.kind === "source_view" ? (
              <MasterySourcePages key={block.key} pages={block.segment.pages} />
            ) : block.segment.kind === "ask_user" ? (
              <AskUserOptions
                key={block.key}
                data={block.segment.data}
                onSubmit={submitReply}
              />
            ) : block.segment.kind === "user_input" ? (
              <SentMidTurn key={block.key} messages={block.segment.messages} />
            ) : null
          ) : block.segment.kind === "text" ? (
            <AssistantResponse
              key={block.key}
              content={block.segment.text}
              formulaOffsets={formulaOffsets?.get(block.segment.key)}
              language={turnLanguage}
              messageId={msg.id}
              isStreaming={isStreaming}
              readingMaterialId={readingMaterialId}
              readingMaterialRevision={readingMaterialRevision}
              events={events}
            />
          ) : null,
        )
      ) : (
        <AssistantResponse
          content={body}
          language={turnLanguage}
          messageId={msg.id}
          isStreaming={isStreaming}
          readingMaterialId={readingMaterialId}
          readingMaterialRevision={readingMaterialRevision}
          events={events}
        />
      )}
      {events.some(
        (event) =>
          event.type === "sources" &&
          Array.isArray(event.metadata.sources) &&
          event.metadata.sources.some(
            (source) =>
              source &&
              typeof source === "object" &&
              (source.presentation === "teaching" ||
                source.presentation === "reveal"),
          ),
      ) && (
        <MasterySourcePresentation events={events} placed={placedSourcePages} />
      )}
      {/* Non-default branches (quiz, math animator, visualize) keep the
          card below the body. The default branch inlines it via
          ``messageSegments``; the research branch renders its own card
          above the outline editor — both skip this fallback. */}
      {!outlinePreview && !hasInlineCards && latestMasteryQuestion
        ? renderMasteryCard(latestMasteryQuestion)
        : null}
      {!outlinePreview &&
      !hasInlineCards &&
      !latestMasteryQuestion &&
      askUserPayload ? (
        <AskUserOptions data={askUserPayload} onSubmit={submitReply} />
      ) : null}
      {/* Credential hand-off sits below whichever body branch rendered: it
          supplements the answer ("here's where to paste the key") rather than
          replacing it, and applies to every branch. */}
      {setupCredential ? <SetupCredentialCard data={setupCredential} /> : null}
      {partnerDraft ? <PartnerDraftCard data={partnerDraft} /> : null}
      {creationDraft ? <CreationDraftCard data={creationDraft} /> : null}
      {masteryHandoffs.length > 0 && (
        <MasteryHandoffCards handoffs={masteryHandoffs} />
      )}
    </>
  );
});

AssistantMessage.displayName = "AssistantMessage";

// Claude-style icon-only message action: a quiet 15px glyph with the label
// in an instant tooltip, brightening on hover.

/**
 * ``Promise<void>`` and not ``void | Promise<void>``: this button reports
 * success to the user, so it needs a handler that can tell it about failure.
 * A synchronously-void handler has no way to, which is how a swallowed
 * clipboard error came to be rendered as 已复制.
 */
type CopyHandler = (content: string) => Promise<void>;

export function CopyActionButton({
  content,
  onCopy,
}: {
  content: string;
  onCopy: CopyHandler;
}) {
  const { t } = useTranslation();
  const [outcome, setOutcome] = useState<"idle" | "copied" | "failed">("idle");
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  const handleClick = useCallback(() => {
    const settle = (next: "copied" | "failed") => {
      setOutcome(next);
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => setOutcome("idle"), 1600);
    };
    // `Promise.resolve().then(() => onCopy(...))` rather than
    // `Promise.resolve(onCopy(...))`: the latter runs the handler outside the
    // chain, so a *synchronous* throw — which is exactly what reading
    // `navigator.clipboard.writeText` on an insecure origin does — escapes it.
    void Promise.resolve()
      .then(() => onCopy(content))
      .then(
        () => settle("copied"),
        () => settle("failed"),
      );
  }, [content, onCopy]);

  const label =
    outcome === "copied"
      ? t("Copied")
      : outcome === "failed"
        ? t("Could not copy")
        : t("Copy");

  return (
    <Tooltip label={label} side="top">
      <button
        type="button"
        onClick={handleClick}
        aria-live="polite"
        aria-label={label}
        className={`inline-flex min-h-6 min-w-6 items-center justify-center rounded-md p-1 transition-colors ${
          outcome === "copied"
            ? "text-[var(--primary)]"
            : outcome === "failed"
              ? "text-[var(--destructive)]"
              : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/50 hover:text-[var(--foreground)]"
        }`}
      >
        {outcome === "copied" ? (
          <Check size={15} strokeWidth={2} />
        ) : outcome === "failed" ? (
          <X size={15} strokeWidth={2} />
        ) : (
          <Copy size={15} strokeWidth={1.5} />
        )}
      </button>
    </Tooltip>
  );
}

function BranchNavigator({
  info,
  onSwitch,
}: {
  info: SiblingInfo;
  onSwitch: (childId: MessageId) => void;
}) {
  const { t } = useTranslation();
  const prevIdx = info.index - 2; // 0-based prev index
  const nextIdx = info.index; // 0-based next index
  const prevId = prevIdx >= 0 ? info.siblingIds[prevIdx] : null;
  const nextId =
    nextIdx < info.siblingIds.length ? info.siblingIds[nextIdx] : null;
  return (
    <div className="inline-flex items-center gap-0.5 text-[10.5px] text-[var(--muted-foreground)]">
      <button
        type="button"
        onClick={() => prevId !== null && onSwitch(prevId)}
        disabled={prevId === null}
        aria-label={t("Previous branch")}
        className="rounded p-0.5 transition-colors hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-30"
      >
        <ChevronLeft size={12} strokeWidth={1.8} />
      </button>
      <span className="select-none tabular-nums">
        {info.index} / {info.total}
      </span>
      <button
        type="button"
        onClick={() => nextId !== null && onSwitch(nextId)}
        disabled={nextId === null}
        aria-label={t("Next branch")}
        className="rounded p-0.5 transition-colors hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-30"
      >
        <ChevronRight size={12} strokeWidth={1.8} />
      </button>
    </div>
  );
}

function DeleteTurnButton({ onDelete }: { onDelete: () => void }) {
  const { t } = useTranslation();
  const [confirm, setConfirm] = useState(false);
  if (!confirm) {
    return (
      <RoughActionButton
        icon={Trash2}
        label={t("Delete")}
        onClick={() => setConfirm(true)}
      />
    );
  }
  return (
    <div className="inline-flex items-center gap-1.5 text-[11px]">
      <span className="text-[var(--muted-foreground)]">
        {t("Delete this turn?")}
      </span>
      <button
        type="button"
        onClick={() => {
          onDelete();
          setConfirm(false);
        }}
        className="rounded-md px-1.5 py-0.5 font-medium text-[var(--destructive)] hover:bg-[var(--destructive)]/10"
      >
        {t("Delete")}
      </button>
      <button
        type="button"
        onClick={() => setConfirm(false)}
        className="rounded-md px-1.5 py-0.5 font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)]/40"
      >
        {t("Cancel")}
      </button>
    </div>
  );
}

function AssistantMathVerifyScope({
  sessionId,
  messageId,
  initialRecord,
  isStreaming,
  children,
}: {
  sessionId?: string | null;
  messageId: MessageId | undefined;
  initialRecord?: MathVerifyRecord | null;
  isStreaming: boolean;
  children: (state: UseMathVerifyResult) => ReactNode;
}) {
  const mv = useMathVerify(
    isStreaming ? null : sessionId,
    messageId,
    initialRecord,
  );
  const ctxValue = useMemo(
    () =>
      !isStreaming && mv.record
        ? { record: mv.record, showUndecidable: mv.showUndecidable }
        : null,
    [isStreaming, mv.record, mv.showUndecidable],
  );
  return (
    <MathVerifyProvider value={ctxValue}>{children(mv)}</MathVerifyProvider>
  );
}

function MathVerifyActionButton({ state }: { state: UseMathVerifyResult }) {
  const { t } = useTranslation();
  const busy = state.isPolling || state.isTriggering;
  const hasPrevious =
    state.record?.status === "done" || state.record?.status === "failed";
  const label = busy
    ? t("mathVerify.verifying")
    : hasPrevious
      ? t("mathVerify.reverifyButton")
      : t("mathVerify.verifyButton");

  if (busy) {
    return (
      <Tooltip label={label} side="top">
        <button
          type="button"
          disabled
          aria-label={label}
          className="inline-flex items-center justify-center rounded-md p-1 text-[var(--muted-foreground)] opacity-60"
        >
          <Loader2 size={15} strokeWidth={1.5} className="animate-spin" />
        </button>
      </Tooltip>
    );
  }

  return (
    <RoughActionButton
      icon={Sigma}
      label={label}
      onClick={() => void state.triggerVerify()}
    />
  );
}

function MathVerifySummaryPill({ state }: { state: UseMathVerifyResult }) {
  const { t } = useTranslation();
  const { record } = state;
  if (!record) return null;

  if (record.status === "pending" || record.status === "running") {
    return (
      <span
        data-mv-summary="running"
        className="ml-1.5 inline-flex items-center gap-1 rounded-full bg-[var(--muted)]/60 px-2 py-0.5 text-[11px] text-[var(--muted-foreground)]"
      >
        <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
        <span>{t("mathVerify.verifying")}</span>
      </span>
    );
  }

  if (record.status === "failed") {
    return (
      <button
        type="button"
        data-mv-summary="failed"
        onClick={() => void state.triggerVerify()}
        className="ml-1.5 inline-flex items-center gap-1 rounded-full bg-[var(--destructive)]/10 px-2 py-0.5 text-[11px] text-[var(--destructive)] transition-colors hover:bg-[var(--destructive)]/15"
      >
        <span>{t("mathVerify.failedRetry")}</span>
      </button>
    );
  }

  if (record.status !== "done") return null;
  const valid = record.summary?.valid ?? 0;
  const invalid = record.summary?.invalid ?? 0;
  const undecidable = record.summary?.undecidable ?? 0;
  const total = valid + invalid + undecidable;
  if (total === 0) return null;

  const tooltipDesc = t("mathVerify.summaryTooltip", {
    total,
    valid,
    invalid,
    undecidable,
  });

  return (
    <Tooltip
      label={t("mathVerify.summaryTitle")}
      description={tooltipDesc}
      side="top"
      as="span"
    >
      <span
        tabIndex={0}
        data-mv-summary="done"
        className="ml-1.5 inline-flex cursor-help select-none items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)] px-2 py-0.5 text-[11px] tabular-nums text-[var(--muted-foreground)]"
      >
        <span className="text-emerald-600 dark:text-emerald-400">
          {valid} ✓
        </span>
        {invalid > 0 && (
          <>
            <span aria-hidden="true">·</span>
            <span className="font-medium text-[var(--destructive)]">
              {invalid} ✗
            </span>
          </>
        )}
        {undecidable > 0 && (
          <>
            <span aria-hidden="true">·</span>
            <span>{undecidable} ?</span>
          </>
        )}
      </span>
    </Tooltip>
  );
}

export const UserMessage = memo(function UserMessage({
  msg,
  index,
  onPreviewAttachment,
  onCopy,
  onEdit,
  onDiscardFailedSubmission,
  onRetryFailedSubmission,
  editDisabled,
  siblingInfo,
  onSwitchBranch,
  availableKbNames,
  kbDisplayNames,
  showModeBadge,
  onOpenConsultation,
}: {
  msg: ChatMessageItem;
  index: number;
  onPreviewAttachment?: (attachment: MessageAttachment) => void;
  onCopy?: CopyHandler;
  onEdit?: (
    messageId: number | string,
    newContent: string,
  ) => void | boolean | Promise<void | boolean>;
  onDiscardFailedSubmission?: (messageId: number) => boolean | Promise<boolean>;
  onRetryFailedSubmission?: (messageId: number) => boolean | Promise<boolean>;
  editDisabled?: boolean;
  siblingInfo?: SiblingInfo;
  onSwitchBranch?: (
    parentMessageId: MessageId | null,
    childId: MessageId,
  ) => void;
  /** Names of KBs confirmed to exist. Omitted when the KB list is unavailable. */
  availableKbNames?: Set<string>;
  /** Qualified KB ref -> display name from the selection catalog; the chip
   *  label falls back to the raw ref when no entry matches. */
  kbDisplayNames?: Record<string, string>;
  /** Label the bubble with its capability. A single-capability surface
   *  already names the mode in its own chrome. */
  showModeBadge?: boolean;
  onOpenConsultation?: () => void;
}) {
  const { t } = useTranslation();
  const renderMath = useUserMessageMath();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(msg.content);
  const [discarding, setDiscarding] = useState(false);
  const [discardFailed, setDiscardFailed] = useState(false);
  const [submittingEdit, setSubmittingEdit] = useState(false);
  const [editFailed, setEditFailed] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const { isComposingRef, onCompositionStart, onCompositionEnd } =
    useImeComposing();
  // Connected subagents ride in knowledge_bases (same selection path) but are
  // agents, not KBs — this maps a selected name to its backend kind so the
  // reference chip can badge it with the agent's brand icon.
  const agentKinds = useConnectedAgentKinds();
  const consultation = useConsultationReference(msg.requestSnapshot?.config);
  // ``msg.id`` can be a negative client-side sentinel for optimistic
  // (just-sent, not yet reconciled with the server) rows. We still allow
  // the Edit button to surface — ``editMessage`` in the context handles
  // the optimistic case by triggering a session reload to resolve the
  // real id before submitting the branch.
  const [replacementAvailable, setReplacementAvailable] = useState(false);
  const needsReplacement = Boolean(msg.failedSubmission && onEdit);
  useEffect(() => {
    if (!needsReplacement) return;
    let active = true;
    void supportsSubmissionReplacement().then((value) => {
      if (active) setReplacementAvailable(value);
    });
    return () => {
      active = false;
    };
  }, [needsReplacement]);
  if (msg.content.startsWith("[Quiz Performance]")) return null;
  const canEdit =
    Boolean(onEdit) &&
    hasMessageId(msg.id) &&
    !editDisabled &&
    (!msg.failedSubmission || replacementAvailable);
  const discardDraft = async () => {
    if (
      !onDiscardFailedSubmission ||
      typeof msg.id !== "number" ||
      editDisabled ||
      discarding
    )
      return;
    setDiscarding(true);
    setDiscardFailed(false);
    try {
      if (!(await onDiscardFailedSubmission(msg.id))) setDiscardFailed(true);
    } catch {
      setDiscardFailed(true);
    } finally {
      setDiscarding(false);
    }
  };
  const startEdit = () => {
    if (!canEdit) return;
    setDraft(msg.content);
    setEditing(true);
  };
  const cancelEdit = () => {
    setEditing(false);
    setDraft(msg.content);
  };
  const submitEdit = async () => {
    if (submittingEdit) return;
    const trimmed = draft.trim();
    if (!trimmed || trimmed === msg.content) {
      cancelEdit();
      return;
    }
    if (!hasMessageId(msg.id)) return;
    setSubmittingEdit(true);
    setEditFailed(false);
    try {
      if ((await onEdit?.(msg.id, trimmed)) === false) setEditFailed(true);
      else setEditing(false);
    } catch {
      setEditFailed(true);
    } finally {
      setSubmittingEdit(false);
    }
  };

  // Everything this turn carried — file attachments plus the request
  // snapshot's Space references — rendered as one collapsed tree under
  // the bubble (the sent-message mirror of the composer's tree).
  const snap = msg.requestSnapshot;
  const handedTo = parseAnswerBy(snap?.config?.answer_by);
  const answerChips = (msg.attachments ?? []).flatMap((attachment) => {
    const payload = readAnswerAttachment(attachment);
    return payload ? [payload] : [];
  });
  const refTreeItems: ContextTreeItem[] = [
    ...(consultation
      ? [
          {
            key: `${consultation.kind}-${consultation.id}`,
            icon:
              consultation.kind === "partner_group" ? UsersRound : UserRound,
            kind: t(
              consultation.kind === "partner_group"
                ? "Organize partner discussion"
                : "Ask partner",
            ),
            label: consultation.name,
            onClick: onOpenConsultation,
          },
        ]
      : []),
    ...(msg.attachments ?? [])
      .filter((a) => !isQuoteAttachment(a) && !isAnswerAttachment(a))
      .map((a, ai): ContextTreeItem => {
        const filename = a.filename || t("Attachment");
        const spec = docIconFor(filename);
        const src = a.type === "image" ? imageSrcForAttachment(a) : null;
        return {
          key: `att-${ai}`,
          icon: spec.Icon,
          kind: spec.label,
          label: filename,
          thumbnailUrl: src ?? undefined,
          attachment: a,
          onClick: onPreviewAttachment
            ? () => onPreviewAttachment(a)
            : undefined,
        };
      }),
    ...(snap?.knowledgeBases ?? [])
      .filter(
        (name) =>
          !availableKbNames ||
          knowledgeBaseSetHas(availableKbNames, name) ||
          knowledgeBaseMapGet(agentKinds, name),
      )
      .map((name): ContextTreeItem => {
        const agentKind = knowledgeBaseMapGet(agentKinds, name);
        if (agentKind) {
          return {
            key: `agent-${name}`,
            // Brand SVG marks share the lucide call signature (size/strokeWidth/
            // className); cast bridges the structural-variance gap.
            icon: (agentGlyph(agentKind) ?? Bot) as unknown as LucideIcon,
            kind: t("Ask subagent"),
            label: name,
            onClick: onOpenConsultation,
          };
        }
        return {
          key: `kb-${name}`,
          icon: Database,
          kind: t("Knowledge"),
          label: knowledgeBaseMapGet(kbDisplayNames, name) ?? name,
        };
      }),
    ...(snap?.bookReferences ?? []).map((ref): ContextTreeItem => ({
      key: `book-${ref.book_id}`,
      icon: BookOpen,
      kind: t("Book"),
      label: `${ref.page_ids.length} ${t("chapters")}`,
    })),
    ...(snap?.readingReferences ?? []).map((ref): ContextTreeItem => ({
      key: `reading-${ref.material_id}-r${ref.revision}`,
      icon: BookMarked,
      kind: t("Reading"),
      label: `${ref.locators.length} ${t("reading sections")}`,
    })),
    ...(snap?.notebookReferences ?? []).map((ref): ContextTreeItem => ({
      key: `nb-${ref.notebook_id}`,
      icon: BookOpen,
      kind: t("Notebook"),
      label: `${ref.record_ids.length} ${t("records")}`,
    })),
    // Imported agent conversations are folded into the same history_references
    // payload but carry the `imported_` id prefix — split them back out so they
    // read as "My Agents" rather than "Chat History" (mirrors the composer).
    ...(snap?.historyReferences ?? [])
      .filter((sid) => !sid.startsWith("imported_"))
      .map((sid): ContextTreeItem => ({
        key: `hist-${sid}`,
        icon: MessageSquare,
        kind: t("Chat History"),
        label: "",
      })),
    ...(snap?.historyReferences ?? [])
      .filter((sid) => sid.startsWith("imported_"))
      .map((sid): ContextTreeItem => ({
        key: `agent-${sid}`,
        icon: Bot,
        kind: t("My Agents"),
        label: "",
      })),
    ...(snap?.questionNotebookReferences?.length
      ? [
          {
            key: "qb",
            icon: ClipboardList,
            kind: t("Question Bank"),
            label: `${snap.questionNotebookReferences.length} ${t("items")}`,
          } satisfies ContextTreeItem,
        ]
      : []),
    ...(snap?.persona
      ? [
          {
            key: "persona",
            icon: UserRound,
            kind: t("Persona"),
            label: snap.persona,
          } satisfies ContextTreeItem,
        ]
      : []),
    ...(snap?.memoryReferences ?? []).map((file): ContextTreeItem => ({
      key: `mem-${file}`,
      icon: Brain,
      kind: t("Memory"),
      label: file === "summary" ? t("Summary") : t("Profile"),
    })),
  ];

  return (
    <div key={`${msg.role}-${index}`} className="group flex justify-end">
      {/* ``data-turn-key`` is the scroll target the turn navigator jumps
          to; ``data-turn-bubble`` is what it flashes on arrival. Both keys
          come from ``turnAnchorKey`` so the rail and the transcript can
          never disagree about which bubble a tick means. */}
      <div
        data-turn-key={turnAnchorKey(msg, index)}
        className="flex max-w-[75%] flex-col items-end gap-1.5"
      >
        {handedTo ? (
          <HandedToBadge
            kind={handedTo.kind}
            id={handedTo.id}
            agentKind={agentKinds[handedTo.id]}
          />
        ) : showModeBadge ? (
          <div className="flex justify-end pr-1">
            <span className="text-[10px] tracking-wide text-[var(--muted-foreground)]">
              {t(getModeBadgeLabel(msg.capability))}
            </span>
          </div>
        ) : null}
        {editing ? (
          <div className="w-[min(620px,75vw)] rounded-2xl border border-[var(--primary)]/40 bg-[var(--secondary)] px-3 py-2.5 text-[14px] leading-relaxed text-[var(--foreground)] shadow-sm">
            <textarea
              autoFocus
              value={draft}
              disabled={submittingEdit}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  e.preventDefault();
                  cancelEdit();
                } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  submitEdit();
                } else if (shouldSubmitOnEnter(e, isComposingRef.current)) {
                  e.preventDefault();
                  submitEdit();
                }
              }}
              onCompositionStart={onCompositionStart}
              onCompositionEnd={onCompositionEnd}
              rows={Math.min(8, Math.max(2, draft.split("\n").length))}
              className="w-full resize-none border-0 bg-transparent text-[14px] leading-relaxed text-[var(--foreground)] outline-none focus:outline-none"
            />
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="text-[10.5px] text-[var(--muted-foreground)]/80">
                {t("Use the arrows below to switch between branches.")}
              </span>
              <div className="flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  onClick={cancelEdit}
                  disabled={submittingEdit}
                  className="rounded-md px-2 py-0.5 text-[11px] font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)]/40"
                >
                  {t("Cancel")}
                </button>
                <button
                  type="button"
                  onClick={submitEdit}
                  disabled={
                    submittingEdit ||
                    !draft.trim() ||
                    draft.trim() === msg.content
                  }
                  className="rounded-md bg-[var(--primary)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {t("Send")}
                </button>
              </div>
            </div>
            {editFailed && (
              <p role="alert" className="text-xs text-[var(--destructive)]">
                {t(
                  "The edit could not be sent. Your draft is still here; please retry.",
                )}
              </p>
            )}
          </div>
        ) : (
          <div
            data-turn-bubble="true"
            className="rounded-2xl bg-[var(--secondary)] px-4 py-2.5 text-[14px] leading-relaxed text-[var(--foreground)] shadow-sm"
          >
            {snap?.readingSelection ? (
              <ReadingPassageQuote
                quote={snap.readingSelection.quote}
                href={
                  snap.readingMaterialId && snap.readingSelection.locator
                    ? readingPassageHref(
                        snap.readingMaterialId,
                        snap.readingSelection.locator,
                        snap.readingMaterialRevision,
                      )
                    : undefined
                }
              />
            ) : null}
            {(msg.attachments ?? []).filter(isQuoteAttachment).map((a, qi) => (
              <div
                key={`quote-${qi}`}
                className={`mb-1.5 line-clamp-3 whitespace-pre-line ${QUOTE_RULE_CLASS}`}
              >
                {quoteText(a)}
              </div>
            ))}
            {answerChips.length > 0 ? (
              <div className="mb-1.5 flex flex-wrap justify-end gap-1.5">
                {answerChips.map((payload) => (
                  <button
                    key={`answer-${payload.question_id}`}
                    id={answerAnchorId(msg.id, payload.question_id)}
                    type="button"
                    onClick={() =>
                      scrollToAnchor(
                        questionAnchorId(
                          payload.source_message_id,
                          payload.question_id,
                        ),
                      )
                    }
                    className="inline-flex max-w-full items-start gap-1 rounded-lg border border-[var(--border)]/60 bg-[var(--card)]/70 px-2 py-1 text-left text-[11.5px] text-[var(--foreground)] shadow-sm transition-colors hover:border-[var(--foreground)]/25"
                  >
                    <Link2
                      size={12}
                      strokeWidth={1.8}
                      className="mt-0.5 shrink-0 text-[var(--muted-foreground)]"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block max-w-[280px] truncate text-[10.5px] leading-tight text-[var(--muted-foreground)]">
                        {payload.question || payload.question_id}
                      </span>
                      <span className="block max-w-[280px] truncate">
                        {answerSnippet(payload.answer)}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            ) : null}
            <div dir="auto" className={renderMath ? undefined : "whitespace-pre-wrap"}>
              {renderMath ? (
                <UserMathBoundary
                  fallback={<LearningText size={14}>{msg.content}</LearningText>}
                >
                  <UserMathText content={msg.content} />
                </UserMathBoundary>
              ) : (
                <LearningText size={14}>{msg.content}</LearningText>
              )}
            </div>
          </div>
        )}
        {/* Recovery records are local to this browser. Keep their actions
            visible so an old pending submission can be resolved in place. */}
        {!editing && msg.failedSubmission ? (
          <div
            data-unsent="true"
            className="flex items-center gap-1 pr-1 text-[11px] font-medium text-[var(--destructive)]"
          >
            <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
            {t("Not sent")}
            {onRetryFailedSubmission &&
              !msg.failedSubmissionNeedsReview &&
              typeof msg.id === "number" && (
                <button
                  type="button"
                  disabled={editDisabled || retrying}
                  onClick={async () => {
                    if (retrying || typeof msg.id !== "number") return;
                    setRetrying(true);
                    try {
                      await onRetryFailedSubmission(msg.id);
                    } finally {
                      setRetrying(false);
                    }
                  }}
                  className="ml-2 rounded-md px-2 py-1 disabled:opacity-40"
                >
                  {t("Retry")}
                </button>
              )}
            {onDiscardFailedSubmission &&
              typeof msg.id === "number" &&
              msg.id < 0 && (
                <button
                  type="button"
                  onClick={() => void discardDraft()}
                  disabled={editDisabled || discarding}
                  className="ml-2 rounded-md px-2 py-1 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/50 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {discarding ? t("Discarding…") : t("Discard unsent draft")}
                </button>
              )}
          </div>
        ) : null}
        {discardFailed && (
          <p
            role="alert"
            className="max-w-full text-right text-xs text-[var(--destructive)]"
          >
            {t(
              "This draft could not be discarded. Please retry or copy it before leaving.",
            )}
          </p>
        )}
        {!editing && refTreeItems.length > 0 && (
          <div className="pr-1">
            <ContextReferenceTree
              items={refTreeItems}
              direction="down"
              align="right"
              summaryNoun={t("attachments")}
            />
          </div>
        )}
        {/* Branch navigation is the only way back to the pre-edit branch
            after an edit forks the transcript (#1410): it stays on this
            action row, outside the hover reveal that gates Copy/Edit, so
            the way back to history is visible without hovering. */}
        {!editing && (onCopy || canEdit || siblingInfo) && msg.content && (
          <div className="flex h-7 items-center justify-end gap-1">
            {siblingInfo && siblingInfo.total > 1 && (
              <BranchNavigator
                info={siblingInfo}
                onSwitch={(childId) =>
                  onSwitchBranch?.(siblingInfo.parentId, childId)
                }
              />
            )}
            {(onCopy || canEdit) && (
              <div className="flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
                {onCopy && (
                  <CopyActionButton content={msg.content} onCopy={onCopy} />
                )}
                {canEdit && (
                  <RoughActionButton
                    icon={Pencil}
                    label={t("Edit")}
                    onClick={startEdit}
                  />
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
});

UserMessage.displayName = "UserMessage";

/**
 * The passage a reading question was asked about, at the top of its bubble.
 *
 * A link, not a label: it is written in the reader's citation form, so the
 * reader's own capture-phase handler scrolls the document back to it.
 */
function ReadingPassageQuote({
  quote,
  href,
}: {
  quote: string;
  href?: string;
}) {
  const { t } = useTranslation();
  const className = `mb-1.5 block ${QUOTE_RULE_CLASS}`;
  const text = <span className="line-clamp-3">{quote}</span>;
  return href ? (
    <a
      href={href}
      aria-label={`${t("Go to this passage")}: ${quote}`}
      className={`${className} transition-colors hover:text-[var(--foreground)]`}
    >
      {text}
    </a>
  ) : (
    <div className={className}>{text}</div>
  );
}

export const ChatMessageList = memo(function ChatMessageList({
  masteryTopic,
  messages,
  isStreaming,
  sessionId,
  language,
  onCopyAssistantMessage,
  onRegenerateMessage,
  canResendLastTurn = false,
  onResendLastTurn,
  onRetryTurn,
  onConfirmOutline,
  onPreviewAttachment,
  onOpenConsultation,
  onDeleteTurn,
  onDiscardFailedSubmission,
  onRetryFailedSubmission,
  selectedBranches,
  onEditMessage,
  onSwitchBranch,
  availableKbNames,
  kbDisplayNames,
  onSubmitUserReply,
  onAnswerMasteryQuestion,
  onSkipMasteryQuestion,
  onChallengeMasteryQuestion,
  showModeBadge = true,
  onLoadMessageTrace,
  onReleaseMessageTrace,
  assistantActions,
  compactActions = false,
  threadsByMessageId,
  onOpenThread,
  onDeleteThread,
  onDetachThread,
}: {
  masteryTopic?: MasterySnapshot;
  messages: ChatMessageItem[];
  isStreaming: boolean;
  sessionId?: string | null;
  language?: string;
  onCopyAssistantMessage: CopyHandler;
  onRegenerateMessage: () => void;
  /** True when the last turn failed (not cancelled) and streaming has
   *  stopped. Drives the Resend affordance on the trailing assistant. */
  canResendLastTurn?: boolean;
  onResendLastTurn?: () => void;
  /** Take a finished turn back into the composer to edit and send again. */
  onRetryTurn?: (userMessage: ChatMessageItem) => void;
  onConfirmOutline?: (
    outline: Array<{ title: string; overview: string }>,
    topic: string,
    researchConfig?: Record<string, unknown> | null,
    requestSnapshot?: MessageRequestSnapshot | null,
  ) => void;
  onPreviewAttachment?: (attachment: MessageAttachment) => void;
  onOpenConsultation?: (events: StreamEvent[]) => void;
  onDeleteTurn?: (messageId: number | string) => void;
  onDiscardFailedSubmission?: (messageId: number) => boolean | Promise<boolean>;
  onRetryFailedSubmission?: (messageId: number) => boolean | Promise<boolean>;
  /** Edit-branching: selected sibling at each branch point. */
  selectedBranches?: BranchSelections;
  onEditMessage?: (
    messageId: number | string,
    newContent: string,
  ) => void | boolean | Promise<void | boolean>;
  onSwitchBranch?: (
    parentMessageId: MessageId | null,
    childId: MessageId,
  ) => void;
  /**
   * Deliver an ``ask_user`` reply back to the backend so the agentic
   * loop resumes on the same turn. Forwarded into each
   * ``AssistantMessage`` so the card UI rendered alongside the paused
   * assistant bubble can submit selections / free-form text. Accepts
   * either a string (legacy) or a structured object with per-question
   * ``answers`` (v2).
   */
  onSubmitUserReply?: (
    reply:
      | string
      | {
          text?: string;
          answers?: Array<{ questionId: string; text: string }>;
        },
  ) => void | boolean | Promise<void | boolean>;
  /**
   * Answer a mastery question card by starting the next turn (see
   * ``AssistantMessage``). Separate from ``onSubmitUserReply`` because these
   * cards outlive their turn by design.
   */
  onAnswerMasteryQuestion?: (answer: {
    questionId: string;
    text: string;
    answers?: Array<{ questionId: string; text: string }>;
  }) => void | boolean | Promise<void | boolean>;
  /** Drop a question instead of answering it; also starts a turn. */
  onSkipMasteryQuestion?: (
    questionId: string,
  ) => void | boolean | Promise<void | boolean>;
  onChallengeMasteryQuestion?: (
    questionId: string,
  ) => void | boolean | Promise<void | boolean>;
  /** Names of KBs confirmed to exist. Omitted when the KB list is unavailable. */
  availableKbNames?: Set<string>;
  /** Qualified KB ref -> display name, from the same catalog the composer
   *  resolves against. Snapshots store the ref; only the chip label should
   *  show the human-readable name (falls back to the ref when unmapped). */
  kbDisplayNames?: Record<string, string>;
  /** Label each user bubble with its capability. Off on surfaces that run a
   *  single capability and already name it in its own chrome. */
  showModeBadge?: boolean;
  onLoadMessageTrace?: (messageId: number | string) => Promise<void>;
  onReleaseMessageTrace?: (messageId: number | string) => void;
  /** A surface's own actions on a finished reply, before destructive actions. */
  assistantActions?: (message: ChatMessageItem) => ReactNode;
  /** A narrow side surface keeps only copy, regenerate and its own actions:
   *  read-aloud, delete and the usage line belong to the full chat. */
  compactActions?: boolean;
  /** Little Tutor threads opened from a message, keyed by that message id
   *  (``String(message.id)`` so SQLite and PocketBase ids group alike).
   *  Omitted where the surface has no message-level thread entry point. */
  threadsByMessageId?: ReadonlyMap<string, SessionSummary[]>;
  onOpenThread?: (thread: SessionSummary) => void;
  onDeleteThread?: (thread: SessionSummary) => Promise<void>;
  /** Detach a thread from this message without deleting its conversation. */
  onDetachThread?: (thread: SessionSummary) => Promise<void>;
}) {
  const { t } = useTranslation();
  // One lookup for both bubbles; the map is memoized by the chat page, so a
  // message without threads costs a miss and no render branch.
  const threadsForMessage = (messageId?: MessageId) =>
    messageId != null && threadsByMessageId
      ? threadsByMessageId.get(String(messageId))
      : undefined;
  // Visible path: when no branching has happened the result is identical
  // to the input. After an edit, sibling branches are filtered out so the
  // UI shows exactly one continuous thread, with arrow nav exposed on the
  // user message where branching diverges.
  const { messages: visibleMessages, siblingsByMessageId } = useMemo(
    () => buildVisiblePath(messages, selectedBranches),
    [messages, selectedBranches],
  );

  // Deep-research two-turn merge.
  //
  // The capability runs in two BE turns: turn-1 emits rephrase +
  // decompose + an outline-preview result; turn-2 (after the user
  // confirms the outline) emits the research blocks + the final
  // report. The user wants both turns to live in ONE assistant
  // bubble so the rephrase trace, the Q&A summary, the (collapsed)
  // outline editor, and the research / reporting traces are all
  // visually contiguous instead of split across two bubbles.
  //
  // For each parent (outline-preview) msg with a followup
  // deep_research msg, we synthesise a merged msg with:
  //
  // * events  — parent.events ++ followup.events (preserving order
  //   so TraceFlow's call_id grouping keeps working).
  // * content — followup.content (the report). The parent's
  //   rephrase preface is already represented inside the trace card,
  //   so concatenating again would duplicate it above the report.
  //
  // The followup is dropped from the visible row list so only the
  // merged bubble renders.
  // One callback for every row rather than a closure per row per render.
  // ``AssistantMessage`` is memoized, and a fresh function defeats that
  // outright: every message in the conversation re-rendered on every streamed
  // delta of the turn at the bottom.
  const handleTraceToggle = useCallback(
    (messageId: MessageId, open: boolean) => {
      if (open) {
        void onLoadMessageTrace?.(messageId);
      } else {
        onReleaseMessageTrace?.(messageId);
      }
    },
    [onLoadMessageTrace, onReleaseMessageTrace],
  );

  const deepResearchMergeMap = useMemo(() => {
    const map = new Map<
      number,
      {
        mergedEvents: StreamEvent[];
        mergedContent: string;
        followup: ChatMessageItem;
      }
    >();
    const followupIndices = new Set<number>();
    for (let i = 0; i < visibleMessages.length; i++) {
      const msg = visibleMessages[i];
      if (msg.role !== "assistant" || msg.capability !== "deep_research")
        continue;
      const resultEv = msg.events?.find((e) => e.type === "result");
      const meta = resultEv?.metadata as Record<string, unknown> | undefined;
      if (!meta?.outline_preview) continue;
      const nextResearchAssistantIdx = visibleMessages
        .slice(i + 1)
        .findIndex(
          (m) => m.role === "assistant" && m.capability === "deep_research",
        );
      if (nextResearchAssistantIdx === -1) continue;
      const absoluteFollowupIdx = i + 1 + nextResearchAssistantIdx;
      const followup = visibleMessages[absoluteFollowupIdx];
      if (!isConfirmedResearchFollowup(followup.events)) continue;
      const mergedEvents = [...(msg.events ?? []), ...(followup.events ?? [])];
      const mergedContent = authoritativeResearchReport(
        followup.events,
        followup.content || msg.content,
      );
      map.set(i, { mergedEvents, mergedContent, followup });
      followupIndices.add(absoluteFollowupIdx);
    }
    return { mergedByParent: map, followupIndices };
  }, [visibleMessages]);

  // One pass for the whole conversation: a question posed in one turn can be
  // graded in a later one, and the card that asked it shows the verdict.
  const masteryGrades = useMemo(
    () => collectMasteryGrades(visibleMessages),
    [visibleMessages],
  );
  const masterySkips = useMemo(
    () => collectMasterySkips(visibleMessages),
    [visibleMessages],
  );
  const masteryAnswerRejections = useMemo(
    () => collectMasteryAnswerRejections(visibleMessages),
    [visibleMessages],
  );

  const outlineStatusByIndex = useMemo(() => {
    const map = new Map<
      number,
      "editing" | "researching" | "done" | "failed"
    >();
    for (let i = 0; i < visibleMessages.length; i++) {
      const msg = visibleMessages[i];
      if (msg.role !== "assistant" || msg.capability !== "deep_research")
        continue;
      const resultEv = msg.events?.find((e) => e.type === "result");
      const meta = resultEv?.metadata as Record<string, unknown> | undefined;
      if (!meta?.outline_preview) continue;
      const followup = visibleMessages
        .slice(i + 1)
        .find(
          (m) => m.role === "assistant" && m.capability === "deep_research",
        );
      if (followup && isConfirmedResearchFollowup(followup.events)) {
        map.set(i, researchFollowupStatus(followup.events));
      } else {
        // The first deep_research turn only plans/rephrases/decomposes and
        // returns an outline preview. While that turn is still flushing
        // post-result events, the outline must already be editable; only the
        // hidden follow-up turn created by "Start Research" means research is
        // actually underway.
        map.set(i, "editing");
      }
    }
    return map;
  }, [visibleMessages]);

  const messageRows = useMemo(() => {
    const rows = [];
    let previousUser: ChatMessageItem | null = null;
    for (const [originalIndex, msg] of visibleMessages.entries()) {
      // Grounding stays hidden, and a research follow-up renders in its outline row.
      if (
        msg.role === "system" ||
        deepResearchMergeMap.followupIndices.has(originalIndex)
      ) {
        continue;
      }
      const merged = deepResearchMergeMap.mergedByParent.get(originalIndex);
      rows.push({
        msg: merged
          ? {
              ...msg,
              events: merged.mergedEvents,
              content: merged.mergedContent,
            }
          : msg,
        originalIndex,
        pairedUserMessage: msg.role === "user" ? null : previousUser,
      });
      if (msg.role === "user") previousUser = msg;
    }
    return rows;
  }, [visibleMessages, deepResearchMergeMap]);

  const usageByRow = useMemo(() => {
    const totals = cumulativeMessageUsage(messageRows.map((row) => row.msg));
    return new Map(
      messageRows.map((row, index) => [row.originalIndex, totals[index]]),
    );
  }, [messageRows]);

  const lastRenderedAssistantIndex = useMemo(() => {
    for (let idx = messageRows.length - 1; idx >= 0; idx -= 1) {
      if (messageRows[idx].msg.role === "assistant")
        return messageRows[idx].originalIndex;
    }
    return -1;
  }, [messageRows]);

  // Auto-play (when enabled) must fire only for a reply that JUST finished
  // generating — never when loading history. We capture the last-assistant
  // index at the moment streaming flips off; the matching speaker button
  // plays once. Switching sessions clears the marker. Uses the "adjust state
  // during render" pattern (state-vs-prop comparison, like the API-key reset
  // in ServiceConfigEditor) — both branches are conditional and bounded.
  const [prevStreaming, setPrevStreaming] = useState(isStreaming);
  const [prevSession, setPrevSession] = useState(sessionId);
  const [freshlyCompletedIndex, setFreshlyCompletedIndex] = useState<
    number | null
  >(null);
  if (prevSession !== sessionId) {
    setPrevSession(sessionId);
    setPrevStreaming(false);
    setFreshlyCompletedIndex(null);
  } else if (prevStreaming !== isStreaming) {
    setPrevStreaming(isStreaming);
    if (!isStreaming && lastRenderedAssistantIndex >= 0) {
      setFreshlyCompletedIndex(lastRenderedAssistantIndex);
    }
  }

  const { rate: voiceRate, setRate: setVoiceRate } = useVoicePlaybackRate(
    sessionId ? JSON.stringify([activeWorkspaceId(), sessionId]) : undefined,
  );

  return (
    <>
      {messageRows.map(
        ({ msg, originalIndex, pairedUserMessage }, rowIndex) => {
          const i = originalIndex;
          if (msg.role === "user") {
            const sib =
              msg.id !== undefined
                ? siblingsByMessageId.get(msg.id)
                : undefined;
            const reply = messageRows[rowIndex + 1]?.msg;
            const orphanedFailure =
              reply?.role === "assistant" && reply.parentMessageId === msg.id
                ? null
                : msg.orphanedFailedTurn;
            const consultationEvents =
              reply?.role === "assistant"
                ? (reply.events ?? []).filter(
                    (event) => event.metadata?.trace_kind === "subagent_event",
                  )
                : [];
            return (
              <div
                key={`${msg.role}-${i}`}
                className="w-full"
                data-chat-message-id={msg.id}
                data-chat-message-role={msg.role}
              >
                <UserMessage
                  msg={msg}
                  index={i}
                  onPreviewAttachment={onPreviewAttachment}
                  onCopy={onCopyAssistantMessage}
                  onEdit={onEditMessage}
                  onDiscardFailedSubmission={onDiscardFailedSubmission}
                  onRetryFailedSubmission={onRetryFailedSubmission}
                  editDisabled={isStreaming}
                  siblingInfo={sib}
                  onSwitchBranch={onSwitchBranch}
                  availableKbNames={availableKbNames}
                  kbDisplayNames={kbDisplayNames}
                  showModeBadge={showModeBadge}
                  onOpenConsultation={
                    consultationEvents.length && onOpenConsultation
                      ? () => onOpenConsultation(consultationEvents)
                      : undefined
                  }
                />
                {orphanedFailure ? (
                  <div
                    role="alert"
                    data-orphaned-failed-turn={orphanedFailure.turn_id}
                    className="mt-3 flex w-full max-w-[min(520px,90%)] items-center gap-2 rounded-xl border border-[var(--destructive)]/30 bg-[var(--destructive)]/5 px-3 py-2"
                  >
                    <AlertCircle className="h-4 w-4 shrink-0 text-[var(--destructive)]" />
                    <span className="min-w-0 flex-1 text-[12px] leading-[1.5] text-[var(--foreground)]">
                      {orphanedFailure.error || t("The turn was interrupted.")}
                    </span>
                    {!isStreaming &&
                    rowIndex === messageRows.length - 1 &&
                    canResendLastTurn &&
                    orphanedFailure.retryable &&
                    onResendLastTurn ? (
                      <button
                        type="button"
                        onClick={onResendLastTurn}
                        className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--destructive)] hover:bg-[var(--destructive)]/10"
                      >
                        {t("Retry")}
                      </button>
                    ) : null}
                  </div>
                ) : null}
                {(() => {
                  const threads = threadsForMessage(msg.id);
                  return threads?.length && onOpenThread && onDeleteThread ? (
                    <MessageThreadMarker
                      threads={threads}
                      align="right"
                      onOpen={onOpenThread}
                      onDelete={onDeleteThread}
                      onDetach={onDetachThread}
                    />
                  ) : null;
                })()}
              </div>
            );
          }

          const isActiveAssistant =
            isStreaming && i === lastRenderedAssistantIndex;
          const msgDone = !isActiveAssistant;
          const showActions = msgDone && hasVisibleMarkdownContent(msg.content);
          const events = msg.events ?? [];
          const terminalError =
            [...events]
              .reverse()
              .find(
                (event) =>
                  event.type === "error" &&
                  Boolean(event.metadata?.turn_terminal),
              ) ??
            (!hasVisibleMarkdownContent(msg.content)
              ? [...events].reverse().find((event) => event.type === "error")
              : undefined);
          const stopped =
            terminalError?.metadata?.status === "cancelled" ||
            events.some(
              (event) =>
                event.type === "done" && event.metadata?.status === "cancelled",
            );
          const emptyResponse =
            !hasVisibleMarkdownContent(msg.content) &&
            !msg.attachments?.length &&
            !events.some((event) =>
              ["result", "tool_call", "tool_result", "wait_for_input"].includes(
                event.type,
              ),
            );
          const terminalErrorRetryable = Boolean(
            (terminalError?.metadata as { retryable?: boolean } | undefined)
              ?.retryable,
          );
          const isLastAssistant = i === lastRenderedAssistantIndex;
          // A research row combines the outline and report into a new object.
          // Only the underlying reply can identify the actual session tail.
          const sourceReply =
            deepResearchMergeMap.mergedByParent.get(i)?.followup ?? msg;
          const showRegenerate =
            !isStreaming &&
            isLastAssistant &&
            sourceReply === messages.at(-1) &&
            Boolean(pairedUserMessage) &&
            (!pairedUserMessage?.capability ||
              pairedUserMessage?.capability === "chat") &&
            !pairedUserMessage?.failedSubmission &&
            !pairedUserMessage?.orphanedFailedTurn &&
            (showActions || terminalErrorRetryable);
          const showResend =
            !isStreaming &&
            isLastAssistant &&
            canResendLastTurn &&
            Boolean(pairedUserMessage?.requestSnapshot) &&
            Boolean(onResendLastTurn);
          // Retry takes a turn the server has saved: its new attempt is a
          // sibling of this one, under the same parent.
          const retryTarget =
            onRetryTurn &&
            (showRegenerate || showResend) &&
            isPersistedMessageId(pairedUserMessage?.id) &&
            !pairedUserMessage.failedSubmission
              ? pairedUserMessage
              : null;
          const deletableTurnUserId =
            msgDone && pairedUserMessage?.id != null && onDeleteTurn
              ? pairedUserMessage.id
              : null;
          const showDelete = deletableTurnUserId != null;

          const costSummary = msgDone ? messageUsage(msg.events) : null;
          const canOfferMathVerify =
            msgDone &&
            isPersistedMessageId(msg.id) &&
            (hasMarkdownMath(msg.content) || Boolean(msg.mathVerify));

          return (
            <div
              key={`${msg.role}-${i}`}
              className="w-full"
              data-chat-message-id={msg.id}
              data-chat-message-role={msg.role}
            >
              <AssistantMathVerifyScope
                sessionId={sessionId}
                messageId={msg.id}
                initialRecord={msg.mathVerify}
                isStreaming={isActiveAssistant}
              >
                {(mathVerifyState) => (
                  <>
                    <InlineFileCardProvider
                      attachments={msg.attachments ?? []}
                      events={msg.events}
                      onOpen={onPreviewAttachment}
                    >
                      <AssistantMessage
                        msg={msg}
                        isStreaming={isActiveAssistant}
                        outlineStatus={outlineStatusByIndex.get(i)}
                        sessionId={sessionId}
                        language={language}
                        onConfirmOutline={onConfirmOutline}
                        onSubmitUserReply={onSubmitUserReply}
                        onAnswerMasteryQuestion={onAnswerMasteryQuestion}
                        onSkipMasteryQuestion={onSkipMasteryQuestion}
                        onChallengeMasteryQuestion={onChallengeMasteryQuestion}
                        researchRequestSnapshot={
                          pairedUserMessage?.requestSnapshot ?? null
                        }
                        onTraceToggle={handleTraceToggle}
                        masteryTopic={masteryTopic}
                        masteryTurnRunning={isStreaming}
                        masteryGrades={masteryGrades}
                        masterySkips={masterySkips}
                        masteryAnswerRejections={masteryAnswerRejections}
                      />
                    </InlineFileCardProvider>
                    {msg.events?.some((event) => event.type === "sources") && (
                      <RagSourceFigures
                        events={msg.events}
                        onOpen={onPreviewAttachment}
                      />
                    )}
                    <GeneratedFileCards
                      attachments={msg.attachments ?? []}
                      events={msg.events}
                      content={msg.content}
                      onOpen={onPreviewAttachment}
                    />
                    {(() => {
                      // A turn that died (LLM/provider failure, interruption) ends
                      // with a turn_terminal error event. Surface it as an error
                      // card with an inline retry instead of leaving a bare trace.
                      if (isActiveAssistant) return null;
                      if (stopped)
                        return (
                          <div
                            role="status"
                            className="mt-3 flex items-center gap-2 text-sm text-[var(--muted-foreground)]"
                          >
                            <Square
                              className="h-3.5 w-3.5"
                              aria-hidden="true"
                            />
                            <span>{t("Stopped")}</span>
                          </div>
                        );
                      if (!terminalError && !emptyResponse) return null;
                      return (
                        <div
                          role="alert"
                          className="mt-3 flex w-full max-w-[min(520px,90%)] items-center gap-2 rounded-xl border border-[var(--destructive)]/30 bg-[var(--destructive)]/5 px-3 py-2"
                        >
                          <AlertCircle className="h-4 w-4 shrink-0 text-[var(--destructive)]" />
                          <span className="min-w-0 flex-1 text-[12px] leading-[1.5] text-[var(--foreground)]">
                            {terminalError?.content ||
                              (terminalError
                                ? t("The turn was interrupted.")
                                : t(
                                    "No response was generated. Please try again.",
                                  ))}
                          </span>
                          {showRegenerate ? (
                            <button
                              type="button"
                              onClick={() => onRegenerateMessage()}
                              className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--destructive)] hover:bg-[var(--destructive)]/10"
                            >
                              {t("Retry")}
                            </button>
                          ) : null}
                          {showResend && !showRegenerate ? (
                            <button
                              type="button"
                              onClick={() => onResendLastTurn?.()}
                              className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                            >
                              {t("Resend")}
                            </button>
                          ) : null}
                        </div>
                      );
                    })()}
                    {(showActions || costSummary || showDelete) && (
                      <div className="mt-3 flex flex-wrap items-center gap-y-1">
                        {(showActions || showDelete) && (
                          <div className="flex shrink-0 items-center gap-1">
                            {showActions && (
                              <CopyActionButton
                                content={msg.content}
                                onCopy={onCopyAssistantMessage}
                              />
                            )}
                            {showActions &&
                              canOfferMathVerify &&
                              !mathVerifyState.moduleUnavailable && (
                                <MathVerifyActionButton
                                  state={mathVerifyState}
                                />
                              )}
                            {showActions && !compactActions && (
                              <>
                                <PlayAudioButton
                                  playbackRate={voiceRate}
                                  content={msg.content}
                                  conversationKey={sessionId ?? undefined}
                                  autoPlayFresh={
                                    isLastAssistant &&
                                    freshlyCompletedIndex === i
                                  }
                                />
                                {i === lastRenderedAssistantIndex && (
                                  <select
                                    aria-label={t("Playback speed")}
                                    className="rounded bg-transparent px-1 text-xs text-[var(--muted-foreground)]"
                                    value={voiceRate}
                                    onChange={(event) =>
                                      setVoiceRate(Number(event.target.value))
                                    }
                                  >
                                    {VOICE_PLAYBACK_RATES.map((rate) => (
                                      <option key={rate} value={rate}>
                                        {rate}×
                                      </option>
                                    ))}
                                  </select>
                                )}
                              </>
                            )}
                            {/* One way to try a turn again. Where the surface can
                              take the turn back into its composer, Retry does that
                              and the learner edits before sending; elsewhere it
                              reruns the turn as it was. Regenerate and Resend were
                              two identical icons offered side by side. */}
                            {retryTarget ? (
                              <RoughActionButton
                                icon={RotateCcw}
                                label={t("Retry")}
                                onClick={() => onRetryTurn?.(retryTarget)}
                              />
                            ) : showActions && showRegenerate ? (
                              <RoughActionButton
                                icon={RefreshCcw}
                                label={t("Regenerate")}
                                onClick={() => onRegenerateMessage()}
                              />
                            ) : showResend ? (
                              <RoughActionButton
                                icon={RefreshCcw}
                                label={t("Resend")}
                                onClick={() => onResendLastTurn?.()}
                              />
                            ) : null}
                            {showActions && assistantActions?.(msg)}
                            {showDelete && !compactActions && (
                              <DeleteTurnButton
                                onDelete={() =>
                                  onDeleteTurn?.(deletableTurnUserId)
                                }
                              />
                            )}
                            {msgDone && (
                              <MathVerifySummaryPill state={mathVerifyState} />
                            )}
                          </div>
                        )}
                        {costSummary && !compactActions && (
                          // Reserve space for the compact usage pill. On narrow rows
                          // let it wrap rather than cover the reply or delete button.
                          <div className="flex min-w-0 grow basis-40 justify-end pl-2 [container-type:inline-size]">
                            <UsageFooter
                              turn={costSummary}
                              session={usageByRow.get(i) ?? costSummary}
                            />
                          </div>
                        )}
                      </div>
                    )}
                  </>
                )}
              </AssistantMathVerifyScope>
              {(() => {
                const threads = threadsForMessage(msg.id);
                return threads?.length && onOpenThread && onDeleteThread ? (
                  <MessageThreadMarker
                    threads={threads}
                    align="left"
                    onOpen={onOpenThread}
                    onDelete={onDeleteThread}
                    onDetach={onDetachThread}
                  />
                ) : null;
              })()}
            </div>
          );
        },
      )}
    </>
  );
});

ChatMessageList.displayName = "ChatMessageList";

/** Above a message handed to someone: their mark and "Handed to <name>". */
function HandedToBadge({
  kind,
  id,
  agentKind,
}: {
  kind: "partner" | "subagent";
  id: string;
  agentKind?: string;
}) {
  const { t } = useTranslation();
  const partner = usePartner(kind === "partner" ? id : null);
  const name = partner?.name ?? id;
  return (
    <div className="flex items-center justify-end gap-1.5 pr-1 text-[11px] text-[var(--muted-foreground)]">
      <AnswererMark answerer={{ kind, id, name, agent: agentKind }} size={14} />
      <span>{t("trace.answerer.handedTo", { name })}</span>
    </div>
  );
}
