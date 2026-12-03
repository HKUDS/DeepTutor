"use client";

import { knowledgeBaseRef } from "@/lib/knowledge-helpers";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  ActivityDetailGrid,
  ActivityRow,
  ActivityStack,
  argumentRows,
  type DetailRow,
} from "@/components/activity";
import {
  ArrowRight,
  ArrowUpRight,
  Bold,
  Braces,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Code2,
  Download,
  Eraser,
  FileDown,
  FileText,
  Heading1,
  Heading2,
  Heading3,
  Heading4,
  Heading5,
  Heading6,
  Highlighter,
  Image as ImageIcon,
  Italic,
  Link as LinkIcon,
  List,
  ListOrdered,
  ListTodo,
  Loader2,
  Minus,
  NotebookPen,
  PenLine,
  Quote,
  Redo2,
  Strikethrough,
  Table2,
  Undo2,
  WandSparkles,
  Workflow,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { apiFetch, apiUrl } from "@/lib/api";
import { listKnowledgeBases } from "@/features/knowledge/api/catalog";
import {
  exportCoWriterDocx,
  getCoWriterDocument,
  updateCoWriterDocument,
} from "@/lib/co-writer-api";
import { notifyCoWriterChanged } from "@/lib/co-writer-events";
import {
  clampPanelRatio,
  interpolateScrollMarker,
  replaceSelectedText as replaceTextInSnapshot,
  shouldCommitAutosave,
} from "@/features/co-writer/model/editor-state";
import {
  clearDraft,
  loadDraft,
  saveDraft,
} from "@/features/co-writer/storage/drafts";
import { useSelectionEdit } from "@/features/co-writer/hooks/useSelectionEdit";
import type { LLMSelection } from "@/features/chat/model/protocol";
import type {
  MarkTextBlockAction,
  MarkTextEditorHandle,
  MarkTextFormatType,
  MarkTextSelectionInfo,
} from "@/features/marktext/components/MarkTextEditor";
import { useSplitPane } from "@/features/co-writer/hooks/useSplitPane";
import { useSynchronizedScroll } from "@/features/co-writer/hooks/useSynchronizedScroll";
import { useDocumentLifecycle } from "@/features/co-writer/hooks/useDocumentLifecycle";
import type { NotebookSavePayload } from "@/components/notebook/SaveToNotebookModal";
import { CO_WRITER_SAMPLE_TEMPLATE } from "@/app/(workspace)/co-writer/sampleTemplate";
import ModelSelector from "@/components/chat/home/ModelSelector";
import { useLLMOptions } from "@/hooks/useLLMOptions";
import Tooltip from "@/shared/ui/Tooltip";

const MarkTextEditor = dynamic(
  () => import("@/features/marktext/components/MarkTextEditor"),
  { ssr: false },
);

const MarkdownRenderer = dynamic(
  () => import("@/components/common/MarkdownRenderer"),
  {
    ssr: false,
  },
);

const SaveToNotebookModal = dynamic(
  () => import("@/components/notebook/SaveToNotebookModal"),
  { ssr: false },
);

type EditAction = "rewrite" | "shorten" | "expand";
type SelectionMode = EditAction | "none";
type SourceOption = "none" | "rag" | "web";
type ConfirmAction = "clear" | "template";
// Only retrieval tools the backend actually wires into the selection edit.
type ToolName = "rag" | "web";

interface KnowledgeBase {
  name: string;
  is_default?: boolean;
}

const AUTOSAVE_DEBOUNCE_MS = 1500;

const ACTION_LABELS: Record<EditAction, string> = {
  rewrite: "Rewrite",
  shorten: "Shorten",
  expand: "Expand",
};

const TOOL_OPTIONS: Array<{ name: ToolName; label: string }> = [
  { name: "rag", label: "Knowledge Base" },
  { name: "web", label: "Web Search" },
];

const MODE_OPTIONS: Array<{ value: SelectionMode; label: string }> = [
  { value: "none", label: "None" },
  { value: "shorten", label: "Shorten" },
  { value: "expand", label: "Expand" },
  { value: "rewrite", label: "Rewrite" },
];

interface ToolbarItem {
  id: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  title: string;
  snippet?: string;
  format?: MarkTextFormatType;
  blockAction?: MarkTextBlockAction;
  type?: "separator";
  action?: () => void;
}

function findMarkdownSpan(
  markdown: string,
  selectedText: string,
): { start: number; end: number } | null {
  if (!selectedText) return null;
  const directIdx = markdown.indexOf(selectedText);
  if (directIdx >= 0) {
    return { start: directIdx, end: directIdx + selectedText.length };
  }
  // Map stripped inline formatting back to source indices when a Muya selection
  // spans bold/italic/strike/code/inline-tag markers.
  let stripped = "";
  const indexMap: number[] = [];
  for (let i = 0; i < markdown.length; ) {
    if (
      markdown.startsWith("**", i) ||
      markdown.startsWith("__", i) ||
      markdown.startsWith("~~", i)
    ) {
      i += 2;
      continue;
    }
    const ch = markdown[i];
    if (ch === "*" || ch === "_" || ch === "`") {
      i += 1;
      continue;
    }
    if (ch === "<") {
      const tagMatch = /^<\/?(?:u|mark)>/i.exec(markdown.slice(i));
      if (tagMatch) {
        i += tagMatch[0].length;
        continue;
      }
    }
    stripped += ch;
    indexMap.push(i);
    i += 1;
  }
  const strippedIdx = stripped.indexOf(selectedText);
  if (strippedIdx < 0) return null;
  const start = indexMap[strippedIdx];
  const lastCharOriginal = indexMap[strippedIdx + selectedText.length - 1];
  if (start === undefined || lastCharOriginal === undefined) return null;
  return { start, end: lastCharOriginal + 1 };
}

function computeMarkdownBlockStartLines(markdown: string): number[] {
  const lines = markdown.split("\n");
  const starts: number[] = [];
  let inFence = false;
  let expectBlock = true;
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (/^(```|~~~|\$\$)/.test(trimmed)) {
      if (expectBlock) {
        starts.push(i + 1);
        expectBlock = false;
      }
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    if (!trimmed) {
      expectBlock = true;
      continue;
    }
    if (expectBlock) {
      starts.push(i + 1);
      expectBlock = false;
    }
  }
  return starts;
}

interface SelectedRange {
  start: number;
  end: number;
  text: string;
  snapshot: string;
}

interface SelectionPopoverState {
  visible: boolean;
  top: number;
  left: number;
}

interface SelectionToolTrace {
  kind?: "tool_call" | "tool_result";
  name: string;
  arguments: Record<string, unknown>;
  result: string;
  success: boolean;
  sources: Array<Record<string, unknown>>;
  metadata: Record<string, unknown>;
}

interface SelectionTraceData {
  toolTraces: SelectionToolTrace[];
  response: string;
}

interface StreamTraceEvent {
  type: string;
  stage?: string;
  content?: string;
  metadata?: Record<string, unknown>;
}

interface StreamEditResult {
  edited_text?: string;
}

export interface CoWriterWorkspaceProps {
  docId: string;
  /** Let embedded workspaces return to their own library. */
  onBack?: () => void;
}

export default function CoWriterWorkspace({ docId, onBack }: CoWriterWorkspaceProps) {
  const { t, i18n } = useTranslation();
  const router = useRouter();
  const draftRevisionRef = useRef(0);
  const lastSavedContentRef = useRef<string>("");
  const autosaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const { isUnmountedRef } = useDocumentLifecycle();
  const [docTitle, setDocTitle] = useState<string>("");
  const [isEditingTitle, setIsEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState<string>("");
  const titleInputRef = useRef<HTMLInputElement>(null);
  const [docNotFound, setDocNotFound] = useState(false);
  const [isLoadingDoc, setIsLoadingDoc] = useState(true);
  const [isSavingDoc, setIsSavingDoc] = useState(false);
  const [isExportingDocx, setIsExportingDocx] = useState(false);
  const [lastSavedAt, setLastSavedAt] = useState<number | null>(null);
  const editorRef = useRef<MarkTextEditorHandle>(null);
  const editorScrollRef = useRef<HTMLDivElement>(null);
  const previewScrollRef = useRef<HTMLDivElement>(null);
  const splitContainerRef = useRef<HTMLDivElement>(null);
  const {
    editorCollapsed,
    editorRatio,
    handleSplitterPointerDown,
    isResizingSplit,
    previewCollapsed,
    setEditorCollapsed,
    setEditorRatio,
    setPreviewCollapsed,
    showEditor,
    showPreview,
  } = useSplitPane(splitContainerRef);
  const {
    releaseScrollSyncSource,
    scrollSyncEnabled: syncScrollEnabled,
    scrollSyncSourceRef,
    setSyncScrollEnabled,
  } = useSynchronizedScroll();
  const {
    cancelSelectionRequest,
    finishSelectionRequest,
    startSelectionRequest,
  } = useSelectionEdit();
  const selectionPopoverRef = useRef<HTMLDivElement>(null);
  const preserveSelectionTraceRef = useRef(false);
  const selectionDragStateRef = useRef<{
    offsetX: number;
    offsetY: number;
  } | null>(null);
  const [markdown, setMarkdown] = useState("");
  // Async edits (full-draft edit, auto-mark, selection edit) must verify the
  // draft hasn't changed while the request was in flight before replacing
  // content. State captured in their closures is stale by then; this ref
  // always holds the latest value.
  const markdownRef = useRef("");
  const [instruction, setInstruction] = useState("");
  const [action, setAction] = useState<EditAction>("rewrite");
  const [source, setSource] = useState<SourceOption>("none");
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [kbName, setKbName] = useState("");
  const [isEditing, setIsEditing] = useState(false);
  const [isAutoMarking, setIsAutoMarking] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [isEditModalOpen, setIsEditModalOpen] = useState(false);
  const [pendingConfirmAction, setPendingConfirmAction] =
    useState<ConfirmAction | null>(null);
  const [notebookSavePayload, setNotebookSavePayload] =
    useState<NotebookSavePayload | null>(null);
  const [selectedRange, setSelectedRange] = useState<SelectedRange | null>(
    null,
  );
  const [selectionPopover, setSelectionPopover] =
    useState<SelectionPopoverState>({
      visible: false,
      top: 0,
      left: 0,
    });
  const [selectionInstruction, setSelectionInstruction] = useState("");
  const [selectionMode, setSelectionMode] = useState<SelectionMode>("rewrite");
  const [selectionTools, setSelectionTools] = useState<ToolName[]>([]);
  const [llmSelection, setLLMSelection] = useState<LLMSelection | null>(null);
  const [isToolMenuOpen, setIsToolMenuOpen] = useState(false);
  const [isModeMenuOpen, setIsModeMenuOpen] = useState(false);
  const [selectionTrace, setSelectionTrace] =
    useState<SelectionTraceData | null>(null);
  const [selectionPopoverPinned, setSelectionPopoverPinned] = useState(false);
  const [isDraggingSelectionPopover, setIsDraggingSelectionPopover] =
    useState(false);

  const [undoStack, setUndoStack] = useState<string[]>([]);
  const [redoStack, setRedoStack] = useState<string[]>([]);
  const undoTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingUndoSnapshotRef = useRef<string | null>(null);
  const [hasLoadedDraft, setHasLoadedDraft] = useState(false);
  const {
    options: llmOptions,
    activeDefault: activeLLMDefault,
    loading: llmOptionsLoading,
    error: llmOptionsError,
    refresh: refreshLLMOptions,
  } = useLLMOptions();

  useEffect(() => {
    if (llmSelection || !activeLLMDefault) return;
    setLLMSelection(activeLLMDefault);
  }, [activeLLMDefault, llmSelection]);

  useEffect(() => {
    markdownRef.current = markdown;
  }, [markdown]);

  // Load document content from server when docId is available.
  useEffect(() => {
    if (!docId) return;
    let cancelled = false;
    setIsLoadingDoc(true);
    setDocNotFound(false);
    setHasLoadedDraft(false);
    (async () => {
      try {
        const document = await getCoWriterDocument(docId);
        if (cancelled) return;
        // Prefer server content; fall back to local draft buffer if newer (rare:
        // page reloaded before debounced autosave completed).
        let content = document.content ?? "";
        const localDraft = loadDraft(window.localStorage, docId);
        if (localDraft && localDraft.content !== content) {
          content = localDraft.content;
          draftRevisionRef.current = localDraft.revision;
        }
        setMarkdown(content);
        setDocTitle(document.title || "");
        lastSavedContentRef.current = document.content ?? "";
        setLastSavedAt(
          document.updated_at ? document.updated_at * 1000 : Date.now(),
        );
        setHasLoadedDraft(true);
      } catch (err) {
        if (cancelled) return;
        const msg = err instanceof Error ? err.message : String(err);
        if (msg.includes("404")) {
          setDocNotFound(true);
        } else {
          setError(msg);
        }
      } finally {
        if (!cancelled) {
          setIsLoadingDoc(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [docId]);

  // Mirror the in-flight content to versioned storage so an accidental reload
  // doesn't lose unsaved characters before autosave fires.
  useEffect(() => {
    if (!hasLoadedDraft || !docId) return;
    draftRevisionRef.current += 1;
    saveDraft(window.localStorage, docId, markdown, draftRevisionRef.current);
  }, [docId, hasLoadedDraft, isUnmountedRef, markdown]);

  // Debounced autosave to the server.
  useEffect(() => {
    if (!hasLoadedDraft || !docId) return;
    if (markdown === lastSavedContentRef.current) return;
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current);
    const requestRevision = draftRevisionRef.current;
    const submittedContent = markdown;
    autosaveTimerRef.current = setTimeout(async () => {
      try {
        setIsSavingDoc(true);
        const updated = await updateCoWriterDocument(docId, {
          content: submittedContent,
        });
        if (isUnmountedRef.current) return;
        if (!shouldCommitAutosave(requestRevision, draftRevisionRef.current)) {
          return;
        }
        lastSavedContentRef.current = submittedContent;
        setDocTitle(updated.title || "");
        setLastSavedAt(
          updated.updated_at ? updated.updated_at * 1000 : Date.now(),
        );
        clearDraft(window.localStorage, docId);
        notifyCoWriterChanged();
      } catch (err) {
        if (isUnmountedRef.current) return;
        const msg = err instanceof Error ? err.message : String(err);
        setError(msg);
      } finally {
        if (!isUnmountedRef.current) {
          setIsSavingDoc(false);
        }
      }
    }, AUTOSAVE_DEBOUNCE_MS);
    return () => {
      if (autosaveTimerRef.current) {
        clearTimeout(autosaveTimerRef.current);
        autosaveTimerRef.current = null;
      }
    };
  }, [docId, hasLoadedDraft, markdown]);

  useEffect(() => {
    // Drop the cached editor line positions when the viewport changes width;
    // wrapping behavior depends on it.
    const handleResize = () => {
      editorYCacheRef.current = null;
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  // Editor inner width can change without a window resize (collapsing the
  // preview pane, dragging the splitter, etc). Invalidate the y cache so the
  // mirror remeasures with the new wrap width.
  useEffect(() => {
    editorYCacheRef.current = null;
  }, [editorRatio, editorCollapsed, previewCollapsed]);

  useEffect(() => {
    (async () => {
      try {
        const list = await listKnowledgeBases();
        setKnowledgeBases(list);
        const defaultKb =
          list.find((k: KnowledgeBase) => k.is_default)?.name ||
          list[0]?.name ||
          "";
        setKbName((prev) => prev || defaultKb);
      } catch {
        setKnowledgeBases([]);
      }
    })();
  }, []);

  const pushUndo = useCallback((prev: string) => {
    setUndoStack((s) => [...s.slice(-50), prev]);
    setRedoStack([]);
  }, []);

  const commitPendingTypingUndo = useCallback(() => {
    if (undoTimerRef.current) {
      clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
    const snapshot = pendingUndoSnapshotRef.current;
    pendingUndoSnapshotRef.current = null;
    if (snapshot !== null && snapshot !== markdown) {
      pushUndo(snapshot);
    }
  }, [markdown, pushUndo]);

  const handleMarkdownChange = useCallback(
    (value: string) => {
      if (undoTimerRef.current) clearTimeout(undoTimerRef.current);
      if (pendingUndoSnapshotRef.current === null) {
        pendingUndoSnapshotRef.current = markdown;
      }
      const snapshot = pendingUndoSnapshotRef.current;
      undoTimerRef.current = setTimeout(() => {
        pendingUndoSnapshotRef.current = null;
        undoTimerRef.current = null;
        if (snapshot !== null && snapshot !== value) {
          pushUndo(snapshot);
        }
      }, 400);
      setMarkdown(value);
    },
    [markdown, pushUndo],
  );

  const handleUndo = useCallback(() => {
    if (undoTimerRef.current) {
      clearTimeout(undoTimerRef.current);
      undoTimerRef.current = null;
    }
    const pendingSnapshot = pendingUndoSnapshotRef.current;
    pendingUndoSnapshotRef.current = null;
    if (pendingSnapshot !== null && pendingSnapshot !== markdown) {
      setRedoStack((s) => [...s, markdown]);
      setMarkdown(pendingSnapshot);
      return;
    }

    if (undoStack.length === 0) {
      editorRef.current?.undo();
      return;
    }
    const prev = undoStack[undoStack.length - 1];
    setRedoStack((s) => [...s, markdown]);
    setUndoStack((s) => s.slice(0, -1));
    setMarkdown(prev);
  }, [undoStack, markdown]);

  const handleRedo = useCallback(() => {
    if (redoStack.length === 0) {
      editorRef.current?.redo();
      return;
    }
    const next = redoStack[redoStack.length - 1];
    setUndoStack((s) => [...s, markdown]);
    setRedoStack((s) => s.slice(0, -1));
    setMarkdown(next);
  }, [redoStack, markdown]);

  const startEditingTitle = useCallback(() => {
    if (isLoadingDoc) return;
    setTitleDraft(docTitle);
    setIsEditingTitle(true);
  }, [docTitle, isLoadingDoc]);

  const cancelEditingTitle = useCallback(() => {
    setIsEditingTitle(false);
    setTitleDraft("");
  }, []);

  const commitTitle = useCallback(async () => {
    if (!docId) {
      setIsEditingTitle(false);
      return;
    }
    const next = titleDraft.trim();
    const current = (docTitle || "").trim();
    setIsEditingTitle(false);
    if (next === current) return;
    try {
      setError("");
      setIsSavingDoc(true);
      const updated = await updateCoWriterDocument(docId, { title: next });
      if (isUnmountedRef.current) return;
      setDocTitle(updated.title || "");
      setLastSavedAt(
        updated.updated_at ? updated.updated_at * 1000 : Date.now(),
      );
      notifyCoWriterChanged();
    } catch (err) {
      if (isUnmountedRef.current) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (!isUnmountedRef.current) setIsSavingDoc(false);
    }
  }, [docId, docTitle, isUnmountedRef, titleDraft]);

  useEffect(() => {
    if (!isEditingTitle) return;
    const input = titleInputRef.current;
    if (!input) return;
    input.focus();
    input.select();
  }, [isEditingTitle]);

  const wordCount = useMemo(() => {
    const trimmed = markdown.trim();
    if (!trimmed) return 0;
    // CJK has no word-delimiting spaces: count each CJK char as one word,
    // then whitespace-split whatever remains.
    const cjkPattern = /[一-鿿㐀-䶿぀-ヿ가-힯]/g;
    const cjkCount = trimmed.match(cjkPattern)?.length ?? 0;
    const latinWords = trimmed
      .replace(cjkPattern, " ")
      .split(/\s+/)
      .filter(Boolean).length;
    return cjkCount + latinWords;
  }, [markdown]);

  const charCount = markdown.length;

  const hideSelectionPopover = useCallback(() => {
    cancelSelectionRequest();
    selectionDragStateRef.current = null;
    setSelectionPopoverPinned(false);
    setIsDraggingSelectionPopover(false);
    setSelectionPopover((prev) => ({ ...prev, visible: false }));
    setSelectedRange(null);
    setSelectionInstruction("");
    setIsToolMenuOpen(false);
    setIsModeMenuOpen(false);
    setSelectionTrace(null);
  }, [cancelSelectionRequest]);

  const handleMarkTextSelectionChange = useCallback(
    (info: MarkTextSelectionInfo | null) => {
      if (!info || !info.text.trim()) {
        const activeEl = document.activeElement;
        if (
          (activeEl && selectionPopoverRef.current?.contains(activeEl)) ||
          isEditing
        ) {
          return;
        }
        hideSelectionPopover();
        return;
      }

      const currentMd = markdownRef.current;
      const span = findMarkdownSpan(currentMd, info.text);
      const start = span?.start ?? -1;
      const end = span?.end ?? -1;
      const text =
        span && start >= 0 ? currentMd.slice(start, end) : info.text;

      const width = 360;
      const left = Math.min(
        Math.max(info.rect.right - width / 2, 12),
        window.innerWidth - width - 12,
      );
      const top = Math.max(info.rect.top - 98, 12);

      setSelectedRange((prev) => {
        const changed =
          !prev ||
          prev.start !== start ||
          prev.end !== end ||
          prev.text !== text ||
          prev.snapshot !== currentMd;
        if (changed) {
          setSelectionPopoverPinned(false);
          if (preserveSelectionTraceRef.current) {
            preserveSelectionTraceRef.current = false;
          } else {
            setSelectionTrace(null);
          }
        }
        return { start, end, text, snapshot: currentMd };
      });
      setSelectionPopover((prev) => ({
        visible: true,
        top: selectionPopoverPinned ? prev.top : top,
        left: selectionPopoverPinned ? prev.left : left,
      }));
    },
    [hideSelectionPopover, isEditing, selectionPopoverPinned],
  );

  const insertSnippet = useCallback(
    (snippet: string) => {
      commitPendingTypingUndo();
      pushUndo(markdown);
      const sourceTextarea =
        editorScrollRef.current?.querySelector<HTMLTextAreaElement>(
          ".dt-marktext-source-textarea",
        );
      if (sourceTextarea) {
        const start = sourceTextarea.selectionStart;
        const end = sourceTextarea.selectionEnd;
        const next = `${markdown.slice(0, start)}${snippet}${markdown.slice(end)}`;
        setMarkdown(next);
        requestAnimationFrame(() => {
          sourceTextarea.focus();
          const cursor = start + snippet.length;
          sourceTextarea.setSelectionRange(cursor, cursor);
        });
        return;
      }

      const cleanSnippet = snippet.replace(/^\n+/, "");
      const hasActiveBlock = Boolean(
        editorRef.current
          ?.getMuya()
          ?.editor?.selection?.getSelection?.()?.anchorBlock,
      );
      if (hasActiveBlock && !cleanSnippet.includes("\n")) {
        editorRef.current?.insertInlineText(cleanSnippet);
        return;
      }
      const next = markdown
        ? `${markdown.replace(/\n+$/, "")}\n\n${cleanSnippet}`
        : cleanSnippet;
      setMarkdown(next);
      requestAnimationFrame(() => {
        editorRef.current?.focus("end");
      });
    },
    [commitPendingTypingUndo, markdown, pushUndo],
  );

  const clearDocument = useCallback(() => {
    if (!markdown) {
      setStatus(t("Draft is already empty."));
      setError("");
      return;
    }
    commitPendingTypingUndo();
    pushUndo(markdown);
    setMarkdown("");
    setStatus(t("Draft cleared. Press Ctrl/Cmd+Z or use Undo to restore it."));
    setError("");
  }, [commitPendingTypingUndo, markdown, pushUndo, t]);

  const loadExampleTemplate = useCallback(() => {
    if (markdown === CO_WRITER_SAMPLE_TEMPLATE) {
      setStatus(t("Example template is already loaded."));
      setError("");
      return;
    }

    commitPendingTypingUndo();
    pushUndo(markdown);
    setMarkdown(CO_WRITER_SAMPLE_TEMPLATE);
    setStatus(
      t("Loaded example template. Press Ctrl/Cmd+Z or use Undo to restore it."),
    );
    setError("");
  }, [commitPendingTypingUndo, markdown, pushUndo, t]);

  const requestClearDocument = useCallback(() => {
    if (!markdown) {
      clearDocument();
      return;
    }
    setPendingConfirmAction("clear");
  }, [clearDocument, markdown]);

  const requestLoadExampleTemplate = useCallback(() => {
    if (markdown === CO_WRITER_SAMPLE_TEMPLATE) {
      loadExampleTemplate();
      return;
    }
    setPendingConfirmAction("template");
  }, [loadExampleTemplate, markdown]);

  const confirmActionCopy = useMemo(() => {
    if (pendingConfirmAction === "clear") {
      return {
        title: t("Clear this draft?"),
        description: t(
          "This will empty the editor. The previous content is kept in Undo until you leave this draft.",
        ),
        confirmLabel: t("Clear draft"),
        tone: "danger" as const,
        onConfirm: clearDocument,
      };
    }

    if (pendingConfirmAction === "template") {
      return {
        title: t("Replace with the example template?"),
        description: t(
          "This will replace the current editor content. The previous content is kept in Undo until you leave this draft.",
        ),
        confirmLabel: t("Load template"),
        tone: "warning" as const,
        onConfirm: loadExampleTemplate,
      };
    }

    return null;
  }, [clearDocument, loadExampleTemplate, pendingConfirmAction, t]);

  const handleDownload = () => {
    const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    const safeTitle = (docTitle || "co-writer")
      .trim()
      .replace(/[\\/:*?"<>|]/g, "-")
      .slice(0, 80);
    anchor.download = `${safeTitle || "co-writer"}.md`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const handleExportDocx = useCallback(async () => {
    if (isExportingDocx) return;
    setIsExportingDocx(true);
    setError("");
    try {
      const blob = await exportCoWriterDocx({
        title: docTitle || "co-writer",
        content: markdown,
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      const safeTitle = (docTitle || "co-writer")
        .trim()
        .replace(/[\\/:*?"<>|]/g, "-")
        .slice(0, 80);
      anchor.download = `${safeTitle || "co-writer"}.docx`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("Failed to export Word document."),
      );
    } finally {
      setIsExportingDocx(false);
    }
  }, [docTitle, isExportingDocx, markdown, t]);

  const handleOpenSaveToNotebook = useCallback(() => {
    if (!markdown.trim()) {
      setError(t("Add some content before saving to a notebook."));
      return;
    }
    const fallbackTitle = t("Untitled Co-Writer Document");
    const titleForRecord = (docTitle || fallbackTitle).trim() || fallbackTitle;
    setNotebookSavePayload({
      recordType: "co_writer",
      title: titleForRecord,
      userQuery: titleForRecord,
      output: markdown,
      metadata: {
        source: "co_writer",
        doc_id: docId,
      },
      kbName: kbName || null,
    });
  }, [docId, docTitle, kbName, markdown, t]);

  const replaceSelectedText = useCallback(
    (range: SelectedRange, replacement: string) => {
      const resolvedSpan =
        range.start >= 0 && range.end >= range.start
          ? range
          : findMarkdownSpan(range.snapshot, range.text);
      const effectiveRange = resolvedSpan
        ? {
            ...range,
            start: resolvedSpan.start,
            end: resolvedSpan.end,
            text: range.snapshot.slice(resolvedSpan.start, resolvedSpan.end),
          }
        : null;
      const next = effectiveRange
        ? replaceTextInSnapshot(range.snapshot, effectiveRange, replacement)
        : null;
      if (next === null || !effectiveRange) return;
      pushUndo(range.snapshot);
      preserveSelectionTraceRef.current = true;
      setMarkdown(next);
      setSelectedRange({
        start: effectiveRange.start,
        end: effectiveRange.start + replacement.length,
        text: replacement,
        snapshot: next,
      });

      requestAnimationFrame(() => {
        editorRef.current?.focus();
      });
    },
    [pushUndo],
  );

  const toggleSelectionTool = useCallback((tool: ToolName) => {
    setSelectionTools((prev) =>
      prev.includes(tool)
        ? prev.filter((item) => item !== tool)
        : [...prev, tool],
    );
  }, []);

  const handleSelectionPopoverDragStart = useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement;
      if (
        target.closest(
          "input, textarea, button, select, option, a, [data-no-drag='true']",
        )
      ) {
        return;
      }
      event.preventDefault();
      selectionDragStateRef.current = {
        offsetX: event.clientX - selectionPopover.left,
        offsetY: event.clientY - selectionPopover.top,
      };
      setSelectionPopoverPinned(true);
      setIsDraggingSelectionPopover(true);
      setIsToolMenuOpen(false);
      setIsModeMenuOpen(false);
    },
    [selectionPopover.left, selectionPopover.top],
  );

  const updateSelectionTraceFromEvent = useCallback(
    (event: StreamTraceEvent) => {
      setSelectionTrace((prev) => {
        const current = prev ?? { toolTraces: [], response: "" };
        if (event.type === "tool_call") {
          return {
            ...current,
            toolTraces: [
              ...current.toolTraces,
              {
                kind: "tool_call",
                name: String(event.content || ""),
                arguments:
                  event.metadata && typeof event.metadata.args === "object"
                    ? (event.metadata.args as Record<string, unknown>)
                    : {},
                result: "",
                success: true,
                sources: [],
                metadata: event.metadata || {},
              },
            ],
          };
        }
        if (event.type === "tool_result") {
          return {
            ...current,
            toolTraces: [
              ...current.toolTraces,
              {
                kind: "tool_result",
                name: String(event.metadata?.tool || "result"),
                arguments: {},
                result: String(event.content || ""),
                success: true,
                sources: [],
                metadata: event.metadata || {},
              },
            ],
          };
        }
        if (event.type === "content" && event.stage === "responding") {
          return {
            ...current,
            response: `${current.response}${event.content || ""}`,
          };
        }
        return current;
      });
    },
    [],
  );

  const applyReactSelectionEdit = useCallback(async () => {
    if (!selectedRange) {
      setError(t("Please select a text passage first."));
      return;
    }

    if (selectionMode === "none" && !selectionInstruction.trim()) {
      setError(t("Please enter an instruction or choose a mode."));
      return;
    }

    setIsEditing(true);
    setError("");
    setStatus("");
    setSelectionTrace({ toolTraces: [], response: "" });
    const controller = startSelectionRequest();

    try {
      const response = await apiFetch(
        apiUrl("/api/documents/actions/edit-react/stream"),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: controller.signal,
          body: JSON.stringify({
            selected_text: selectedRange.text,
            instruction: selectionInstruction.trim(),
            mode: selectionMode,
            tools: selectionTools,
            kb_name: selectionTools.includes("rag") ? kbName || null : null,
            llm_selection: llmSelection,
          }),
        },
      );
      if (!response.ok) {
        throw new Error(
          (await response.text()) || t("Failed to edit selected text."),
        );
      }
      if (!response.body) {
        throw new Error(t("Streaming response body is missing."));
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalResult: StreamEditResult | undefined;

      const processSseChunk = (chunk: string) => {
        const lines = chunk.split(/\r?\n/);
        let eventName = "message";
        const dataLines: string[] = [];
        for (const line of lines) {
          if (line.startsWith("event:")) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
          }
        }
        if (dataLines.length === 0) return;
        const payload = JSON.parse(dataLines.join("\n"));
        if (eventName === "stream") {
          updateSelectionTraceFromEvent(payload as StreamTraceEvent);
          return;
        }
        if (eventName === "result") {
          finalResult = payload as StreamEditResult;
          return;
        }
        if (eventName === "error") {
          throw new Error(
            String(payload?.detail || t("Failed to edit selected text.")),
          );
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        while (true) {
          const delimiterIndex = buffer.indexOf("\n\n");
          if (delimiterIndex === -1) break;
          const rawEvent = buffer.slice(0, delimiterIndex);
          buffer = buffer.slice(delimiterIndex + 2);
          processSseChunk(rawEvent);
        }
      }
      buffer += decoder.decode();
      if (buffer.trim()) {
        processSseChunk(buffer.trim());
      }
      if (finalResult === undefined) {
        throw new Error(t("Did not receive a final edit result."));
      }
      const editedText = finalResult.edited_text ?? "";

      if (markdownRef.current !== selectedRange.snapshot) {
        throw new Error(
          t(
            "The draft changed before AI edit finished. Please reselect the text and try again.",
          ),
        );
      }

      replaceSelectedText(selectedRange, editedText);
      setStatus(t("Applied AI edit to the selection."));
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(
        err instanceof Error ? err.message : t("Failed to edit selected text."),
      );
    } finally {
      finishSelectionRequest(controller);
      setIsEditing(false);
    }
  }, [
    kbName,
    finishSelectionRequest,
    replaceSelectedText,
    selectedRange,
    selectionInstruction,
    selectionMode,
    selectionTools,
    llmSelection,
    startSelectionRequest,
    t,
    updateSelectionTraceFromEvent,
  ]);

  const applyEdit = async () => {
    if (!instruction.trim()) {
      setError(t("Please enter an editing instruction first."));
      return;
    }
    const snapshot = markdown;
    setIsEditing(true);
    setError("");
    setStatus("");
    try {
      const response = await apiFetch(apiUrl("/api/documents/actions/edit"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: snapshot,
          instruction: instruction.trim(),
          action,
          source: source === "none" ? null : source,
          kb_name: source === "rag" ? kbName || null : null,
          llm_selection: llmSelection,
        }),
      });
      const data = await response.json();
      if (!response.ok)
        throw new Error(data?.detail || t("Failed to edit document."));
      if (markdownRef.current !== snapshot) {
        throw new Error(
          t("The draft changed while AI edit was running. Please try again."),
        );
      }
      pushUndo(snapshot);
      setMarkdown(data.edited_text || "");
      setStatus(
        t("Applied {{action}} to the full draft.", {
          action: t(ACTION_LABELS[action]).toLowerCase(),
        }),
      );
      setIsEditModalOpen(false);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to edit document."),
      );
    } finally {
      setIsEditing(false);
    }
  };

  const applyAutoMark = async () => {
    if (!markdown.trim()) {
      setError(t("Add some content before running auto-mark."));
      return;
    }
    const snapshot = markdown;
    setIsAutoMarking(true);
    setError("");
    setStatus("");
    try {
      const response = await apiFetch(
        apiUrl("/api/documents/actions/automark"),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text: snapshot,
            llm_selection: llmSelection,
          }),
        },
      );
      const data = await response.json();
      if (!response.ok)
        throw new Error(data?.detail || t("Failed to auto-mark document."));
      if (markdownRef.current !== snapshot) {
        throw new Error(
          t("The draft changed while AI edit was running. Please try again."),
        );
      }
      pushUndo(snapshot);
      setMarkdown(data.marked_text || "");
      setStatus(t("Applied auto-mark annotations."));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : t("Failed to auto-mark document."),
      );
    } finally {
      setIsAutoMarking(false);
    }
  };

  const TOOLBAR: ToolbarItem[] = useMemo(
    () => [
      { id: "undo", icon: Undo2, title: "Undo", action: handleUndo },
      { id: "redo", icon: Redo2, title: "Redo", action: handleRedo },
      { id: "sep-1", icon: Minus, title: "", type: "separator" },
      {
        id: "h1",
        icon: Heading1,
        title: "Heading 1",
        blockAction: "heading-1",
        snippet: "\n# ",
      },
      {
        id: "h2",
        icon: Heading2,
        title: "Heading 2",
        blockAction: "heading-2",
        snippet: "\n## ",
      },
      {
        id: "h3",
        icon: Heading3,
        title: "Heading 3",
        blockAction: "heading-3",
        snippet: "\n### ",
      },
      { id: "h4", icon: Heading4, title: "Heading 4", snippet: "\n#### " },
      { id: "h5", icon: Heading5, title: "Heading 5", snippet: "\n##### " },
      { id: "h6", icon: Heading6, title: "Heading 6", snippet: "\n###### " },
      { id: "sep-2", icon: Minus, title: "", type: "separator" },
      {
        id: "bold",
        icon: Bold,
        title: "Bold",
        format: "strong",
        snippet: "**bold**",
      },
      {
        id: "italic",
        icon: Italic,
        title: "Italic",
        format: "em",
        snippet: "*italic*",
      },
      {
        id: "strikethrough",
        icon: Strikethrough,
        title: "Strikethrough",
        format: "del",
        snippet: "~~text~~",
      },
      {
        id: "code",
        icon: Braces,
        title: "Inline Code",
        format: "inline_code",
        snippet: "`code`",
      },
      { id: "sep-3", icon: Minus, title: "", type: "separator" },
      {
        id: "quote",
        icon: Quote,
        title: "Blockquote",
        blockAction: "block-quote",
        snippet: "\n> ",
      },
      {
        id: "ul",
        icon: List,
        title: "Bullet List",
        blockAction: "bullet-list",
        snippet: "\n- Item\n- Item\n",
      },
      {
        id: "ol",
        icon: ListOrdered,
        title: "Numbered List",
        blockAction: "order-list",
        snippet: "\n1. Item\n2. Item\n",
      },
      {
        id: "task",
        icon: ListTodo,
        title: "Task List",
        blockAction: "task-list",
        snippet: "\n- [ ] Task\n- [x] Done\n",
      },
      { id: "sep-4", icon: Minus, title: "", type: "separator" },
      {
        id: "hr",
        icon: Minus,
        title: "Horizontal Rule",
        blockAction: "thematic-break",
        snippet: "\n---\n",
      },
      {
        id: "table",
        icon: Table2,
        title: "Table",
        blockAction: "table",
        snippet:
          "\n| Column | Column |\n| ------ | ------ |\n| Cell   | Cell   |\n",
      },
      {
        id: "link",
        icon: LinkIcon,
        title: "Link",
        format: "link",
        snippet: "[text](https://)",
      },
      {
        id: "image",
        icon: ImageIcon,
        title: "Image",
        snippet: "![alt](https://)",
      },
      { id: "sep-5", icon: Minus, title: "", type: "separator" },
      {
        id: "codeblock",
        icon: Code2,
        title: "Code Block",
        blockAction: "code-block",
        snippet: '\n```python\nprint("hello")\n```\n',
      },
      {
        id: "mermaid",
        icon: Workflow,
        title: "Mermaid Diagram",
        blockAction: "mermaid",
        snippet: "\n```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```\n",
      },
      {
        id: "math",
        icon: () => (
          <span className="text-[11px] font-semibold leading-none">
            &Sigma;
          </span>
        ),
        title: "Math Block",
        blockAction: "math-block",
        snippet: "\n$$\na^2 + b^2 = c^2\n$$\n",
      },
    ],
    [handleUndo, handleRedo],
  );

  const handleToolbarItemClick = useCallback(
    (item: ToolbarItem) => {
      if (item.action) {
        item.action();
        return;
      }
      const inSourceMode = Boolean(
        editorScrollRef.current?.querySelector(".dt-marktext-source-textarea"),
      );
      const hasActiveBlock = Boolean(
        !inSourceMode &&
          editorRef.current
            ?.getMuya()
            ?.editor?.selection?.getSelection?.()?.anchorBlock,
      );
      if (item.format && hasActiveBlock) {
        commitPendingTypingUndo();
        pushUndo(markdown);
        if (item.format === "link") {
          editorRef.current?.setLink("https://");
        } else {
          editorRef.current?.format(item.format);
        }
        return;
      }
      if (item.blockAction && hasActiveBlock) {
        commitPendingTypingUndo();
        pushUndo(markdown);
        editorRef.current?.transformBlock(item.blockAction);
        return;
      }
      insertSnippet(item.snippet || "");
    },
    [commitPendingTypingUndo, insertSnippet, markdown, pushUndo],
  );

  useEffect(() => {
    if (!selectionPopover.visible) return;
    const handleViewportChange = () => {
      setSelectionPopover((prev) => ({
        ...prev,
        left: Math.min(Math.max(prev.left, 12), window.innerWidth - 372),
        top: Math.max(prev.top, 12),
      }));
    };
    window.addEventListener("resize", handleViewportChange);
    return () => window.removeEventListener("resize", handleViewportChange);
  }, [selectionPopover.visible]);

  useEffect(() => {
    if (!selectionPopover.visible) return;
    const handlePointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (selectionPopoverRef.current?.contains(target)) return;
      if (editorScrollRef.current?.contains(target)) return;
      if (
        target instanceof Element &&
        target.closest(".mu-float-wrapper, .mu-front-button-wrapper")
      ) {
        return;
      }
      hideSelectionPopover();
    };
    document.addEventListener("mousedown", handlePointerDown);
    return () => document.removeEventListener("mousedown", handlePointerDown);
  }, [hideSelectionPopover, selectionPopover.visible]);

  useEffect(() => {
    if (!isDraggingSelectionPopover) return;
    const handleMouseMove = (event: MouseEvent) => {
      const dragState = selectionDragStateRef.current;
      const popover = selectionPopoverRef.current;
      if (!dragState || !popover) return;
      const width = popover.offsetWidth || 360;
      const height = popover.offsetHeight || 200;
      const nextLeft = Math.min(
        Math.max(event.clientX - dragState.offsetX, 12),
        window.innerWidth - width - 12,
      );
      const nextTop = Math.min(
        Math.max(event.clientY - dragState.offsetY, 12),
        window.innerHeight - height - 12,
      );
      setSelectionPopover((prev) => ({
        ...prev,
        visible: true,
        top: nextTop,
        left: nextLeft,
      }));
    };
    const handleMouseUp = () => {
      selectionDragStateRef.current = null;
      setIsDraggingSelectionPopover(false);
    };
    window.addEventListener("mousemove", handleMouseMove);
    window.addEventListener("mouseup", handleMouseUp);
    return () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseup", handleMouseUp);
    };
  }, [isDraggingSelectionPopover]);

  // ── Line-anchored scroll synchronization ──
  //
  // Each block element rendered in the preview carries a `data-source-line`
  // attribute that points back at its starting line in the markdown source
  // (provided by remark's AST position info). For the editor side we cannot
  // assume `scrollTop / lineHeight = source line` because long lines wrap
  // visually. Instead we build a hidden mirror that mimics the textarea's
  // wrapping and read the real pixel y of every source line. With both sides
  // expressed as pixel coordinates we can interpolate either direction with
  // a single piecewise-linear map.

  // Cache: rebuilding the mirror is moderately expensive, so cache by
  // (markdown content, textarea inner width). Both invalidate the cache.
  const editorYCacheRef = useRef<{
    signature: string;
    ys: Map<number, number>;
  } | null>(null);

  const measureEditorLineYs = useCallback((): Map<number, number> => {
    const editor = editorScrollRef.current;
    if (!editor) return new Map();

    const sourceTextarea = editor.querySelector<HTMLTextAreaElement>(
      ".dt-marktext-source-textarea",
    );
    if (sourceTextarea) {
      const value = sourceTextarea.value;
      const sourceLines = value.split("\n");
      if (sourceLines.length === 0) return new Map();

      const computed = window.getComputedStyle(sourceTextarea);
      const rect = sourceTextarea.getBoundingClientRect();
      const mirror = document.createElement("div");

      const properties = [
        "box-sizing",
        "width",
        "border-top-width",
        "border-right-width",
        "border-bottom-width",
        "border-left-width",
        "padding-top",
        "padding-right",
        "padding-bottom",
        "padding-left",
        "font-style",
        "font-variant",
        "font-weight",
        "font-stretch",
        "font-size",
        "font-size-adjust",
        "line-height",
        "font-family",
        "letter-spacing",
        "text-align",
        "text-transform",
        "text-indent",
        "tab-size",
      ];
      for (const property of properties) {
        mirror.style.setProperty(property, computed.getPropertyValue(property));
      }

      mirror.style.position = "fixed";
      mirror.style.top = `${rect.top}px`;
      mirror.style.left = `${rect.left}px`;
      mirror.style.height = "auto";
      mirror.style.maxHeight = "none";
      mirror.style.minHeight = "0";
      mirror.style.whiteSpace = "pre-wrap";
      mirror.style.overflowWrap = "break-word";
      mirror.style.wordBreak = "normal";
      mirror.style.visibility = "hidden";
      mirror.style.pointerEvents = "none";
      mirror.style.zIndex = "-1";

      const spans: HTMLSpanElement[] = [];
      for (let i = 0; i < sourceLines.length; i += 1) {
        if (i > 0) mirror.appendChild(document.createTextNode("\n"));
        const span = document.createElement("span");
        span.textContent = sourceLines[i].length > 0 ? sourceLines[i] : "\u200B";
        mirror.appendChild(span);
        spans.push(span);
      }

      document.body.appendChild(mirror);
      const result = new Map<number, number>();
      for (let i = 0; i < spans.length; i += 1) {
        result.set(i + 1, spans[i].offsetTop);
      }
      document.body.removeChild(mirror);
      return result;
    }

    const blockEls = Array.from(
      editor.querySelectorAll<HTMLElement>(".mu-container > *"),
    );
    if (blockEls.length === 0) return new Map();

    const startLines = computeMarkdownBlockStartLines(markdown);
    const editorRect = editor.getBoundingClientRect();
    const baseTop = editorRect.top - editor.scrollTop;
    const result = new Map<number, number>();
    const count = Math.min(blockEls.length, startLines.length);
    for (let i = 0; i < count; i += 1) {
      const line = startLines[i];
      if (!result.has(line)) {
        result.set(line, blockEls[i].getBoundingClientRect().top - baseTop);
      }
    }
    return result;
  }, [markdown]);

  const getEditorLineYs = useCallback((): Map<number, number> => {
    const editor = editorScrollRef.current;
    if (!editor) return new Map();
    const signature = `${editor.clientWidth}|${markdown}`;
    const cached = editorYCacheRef.current;
    if (cached && cached.signature === signature) return cached.ys;
    const ys = measureEditorLineYs();
    editorYCacheRef.current = { signature, ys };
    return ys;
  }, [markdown, measureEditorLineYs]);

  const collectPreviewLineYs = useCallback((): Map<number, number> => {
    const preview = previewScrollRef.current;
    if (!preview) return new Map();
    const nodes = preview.querySelectorAll<HTMLElement>("[data-source-line]");
    if (nodes.length === 0) return new Map();
    const previewRect = preview.getBoundingClientRect();
    const baseTop = previewRect.top - preview.scrollTop;
    const result = new Map<number, number>();
    for (const el of Array.from(nodes)) {
      const raw = el.getAttribute("data-source-line");
      const line = raw ? Number.parseInt(raw, 10) : NaN;
      if (!Number.isFinite(line)) continue;
      // Keep the first occurrence; nested wrappers often repeat the same line.
      if (result.has(line)) continue;
      const rect = el.getBoundingClientRect();
      result.set(line, rect.top - baseTop);
    }
    return result;
  }, []);

  const buildJointMarkers = useCallback((): Array<{
    line: number;
    editorY: number;
    previewY: number;
  }> => {
    const editorYs = getEditorLineYs();
    const previewYs = collectPreviewLineYs();
    if (editorYs.size === 0 || previewYs.size === 0) return [];

    const lines = Array.from(previewYs.keys())
      .filter((line) => editorYs.has(line))
      .sort((a, b) => a - b);

    const editor = editorScrollRef.current;
    const preview = previewScrollRef.current;
    const markers: Array<{ line: number; editorY: number; previewY: number }> =
      [];
    for (const line of lines) {
      const editorY = editorYs.get(line);
      const previewY = previewYs.get(line);
      if (typeof editorY !== "number" || typeof previewY !== "number") continue;
      markers.push({ line, editorY, previewY });
    }

    // Anchor the very top so we don't snap to the first heading when the user
    // is still above it.
    if (
      markers.length === 0 ||
      markers[0].editorY > 0 ||
      markers[0].previewY > 0
    ) {
      markers.unshift({ line: 0, editorY: 0, previewY: 0 });
    }

    // Anchor the bottom so the bottom of the document matches.
    if (editor && preview) {
      const editorMax = Math.max(0, editor.scrollHeight - editor.clientHeight);
      const previewMax = Math.max(
        0,
        preview.scrollHeight - preview.clientHeight,
      );
      const last = markers[markers.length - 1];
      if (editorMax > last.editorY + 1 || previewMax > last.previewY + 1) {
        markers.push({
          line: last.line + 1,
          editorY: editorMax,
          previewY: previewMax,
        });
      }
    }

    return markers;
  }, [collectPreviewLineYs, getEditorLineYs]);

  const interpolate = (
    value: number,
    fromA: number,
    fromB: number,
    toA: number,
    toB: number,
  ): number => {
    return interpolateScrollMarker(
      [
        { source: fromA, target: toA },
        { source: fromB, target: toB },
      ],
      value,
    );
  };

  const handleEditorScrollSync = useCallback(() => {
    if (!syncScrollEnabled) return;
    if (scrollSyncSourceRef.current === "preview") return;
    const editor = editorScrollRef.current;
    const preview = previewScrollRef.current;
    if (!editor || !preview) return;
    const markers = buildJointMarkers();
    if (markers.length === 0) return;

    const editorScroll = editor.scrollTop;
    let lower = markers[0];
    let upper = markers[markers.length - 1];
    for (const marker of markers) {
      if (marker.editorY <= editorScroll) lower = marker;
      if (marker.editorY >= editorScroll) {
        upper = marker;
        break;
      }
    }

    const target = interpolate(
      editorScroll,
      lower.editorY,
      upper.editorY,
      lower.previewY,
      upper.previewY,
    );

    const max = preview.scrollHeight - preview.clientHeight;
    const next = Math.max(0, Math.min(max, target));
    if (Math.abs(next - preview.scrollTop) < 0.5) return;
    scrollSyncSourceRef.current = "editor";
    preview.scrollTop = next;
    releaseScrollSyncSource();
  }, [
    buildJointMarkers,
    releaseScrollSyncSource,
    scrollSyncSourceRef,
    syncScrollEnabled,
  ]);

  const handlePreviewScrollSync = useCallback(() => {
    if (!syncScrollEnabled) return;
    if (scrollSyncSourceRef.current === "editor") return;
    const editor = editorScrollRef.current;
    const preview = previewScrollRef.current;
    if (!editor || !preview) return;
    const markers = buildJointMarkers();
    if (markers.length === 0) return;

    const previewScroll = preview.scrollTop;
    let lower = markers[0];
    let upper = markers[markers.length - 1];
    for (const marker of markers) {
      if (marker.previewY <= previewScroll) lower = marker;
      if (marker.previewY >= previewScroll) {
        upper = marker;
        break;
      }
    }

    const target = interpolate(
      previewScroll,
      lower.previewY,
      upper.previewY,
      lower.editorY,
      upper.editorY,
    );

    const max = editor.scrollHeight - editor.clientHeight;
    const next = Math.max(0, Math.min(max, target));
    if (Math.abs(next - editor.scrollTop) < 0.5) return;
    scrollSyncSourceRef.current = "preview";
    editor.scrollTop = next;
    releaseScrollSyncSource();
  }, [
    buildJointMarkers,
    releaseScrollSyncSource,
    syncScrollEnabled,
    scrollSyncSourceRef,
  ]);

  // Mermaid diagrams, images, and KaTeX render asynchronously, so the preview's
  // scrollHeight (and the y position of every marker after them) shifts well
  // after the initial render. Without intervention, the user's last alignment
  // becomes stale and the next scroll feels "jumpy" because all the markers
  // moved underneath them. Whenever the preview's intrinsic height changes we
  // re-run the editor→preview sync to put the preview back in lock-step with
  // the editor's current scroll position.
  const handleEditorScrollSyncRef = useRef(handleEditorScrollSync);
  useEffect(() => {
    handleEditorScrollSyncRef.current = handleEditorScrollSync;
  }, [handleEditorScrollSync]);

  useEffect(() => {
    const preview = previewScrollRef.current;
    if (!preview) return;
    const inner = preview.firstElementChild as HTMLElement | null;
    if (!inner) return;

    let raf = 0;
    const schedule = () => {
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        raf = 0;
        // Treat this as an editor-driven update; we want preview to follow
        // wherever the editor cursor currently anchors us, not the other way
        // around (which would feed back into editor scroll).
        if (scrollSyncSourceRef.current) return;
        handleEditorScrollSyncRef.current();
      });
    };

    const observer = new ResizeObserver(schedule);
    observer.observe(inner);

    // Images load asynchronously and don't always trigger a ResizeObserver
    // update on the parent, so we listen to load events directly too.
    const onLoad = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (target.tagName === "IMG" || target.tagName === "IFRAME") schedule();
    };
    inner.addEventListener("load", onLoad, true);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      observer.disconnect();
      inner.removeEventListener("load", onLoad, true);
    };
  }, [scrollSyncSourceRef, showPreview]);

  if (docNotFound) {
    return (
      <div className="flex h-full min-h-full flex-col items-center justify-center gap-4 bg-[var(--background)] p-10 text-center">
        <p className="text-lg font-medium text-[var(--foreground)]">
          {t("Document not found")}
        </p>
        <p className="text-sm text-[var(--muted-foreground)]">
          {t("This document may have been deleted, or the link is incorrect.")}
        </p>
        <button
          type="button"
          onClick={() => onBack ? onBack() : router.push("/co-writer")}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 py-2 text-[12.5px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
        >
          <ChevronLeft size={14} />
          {t("Back to Co-Writer")}
        </button>
      </div>
    );
  }

  if (isLoadingDoc && !hasLoadedDraft) {
    return (
      <div className="flex h-full min-h-full flex-col items-center justify-center gap-3 bg-[var(--background)] p-10 text-center text-[var(--muted-foreground)]">
        <Loader2 size={20} className="animate-spin" />
        <span className="text-sm">{t("Loading document…")}</span>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-full flex-col overflow-hidden bg-[var(--background)]">
      {/* ── Top bar ── */}
      {/* One quiet band: the bar, then the formatting tools as a soft strip
          under it, then the two panes told apart by tone — no rules between. */}
      <header className="flex shrink-0 items-center justify-between px-4 py-2">
        <div className="flex min-w-0 items-center gap-3 text-sm text-[var(--muted-foreground)]">
          <Tooltip label={t("Back to documents")}>
            <button
              type="button"
              onClick={() => onBack ? onBack() : router.push("/co-writer")}
              className="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              aria-label={t("Back to documents")}
            >
              <ChevronLeft size={14} strokeWidth={1.7} />
              <span>{t("Co-Writer")}</span>
            </button>
          </Tooltip>
          <span className="text-[var(--muted-foreground)]/40">/</span>
          {isEditingTitle ? (
            <input
              ref={titleInputRef}
              value={titleDraft}
              onChange={(event) => setTitleDraft(event.target.value)}
              onBlur={() => {
                void commitTitle();
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  void commitTitle();
                } else if (event.key === "Escape") {
                  event.preventDefault();
                  cancelEditingTitle();
                }
              }}
              maxLength={120}
              spellCheck={false}
              placeholder={t("Untitled draft")}
              aria-label={t("Document title")}
              className="min-w-0 flex-1 max-w-[24rem] rounded-md border border-[var(--primary)]/40 bg-[var(--background)] px-2 py-0.5 font-medium text-[var(--foreground)] outline-none focus:border-[var(--primary)] focus:ring-1 focus:ring-[var(--primary)]/30"
            />
          ) : (
            <>
              <span
                onDoubleClick={startEditingTitle}
                className="min-w-0 truncate cursor-text rounded-md border border-transparent px-2 py-0.5 font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]/60"
              >
                {docTitle || t("Untitled draft")}
              </span>
              <Tooltip label={t("Rename")}>
                <button
                  type="button"
                  onClick={startEditingTitle}
                  aria-label={t("Rename")}
                  className="shrink-0 rounded-md p-1 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
                >
                  <PenLine size={12} strokeWidth={1.7} />
                </button>
              </Tooltip>
            </>
          )}
          <span className="hidden text-xs sm:inline">
            {wordCount} {t("words")} &middot; {charCount} {t("chars")}
          </span>
          {isSavingDoc ? (
            <span className="hidden items-center gap-1 text-[10px] text-[var(--muted-foreground)]/70 sm:inline-flex">
              <Loader2 size={10} className="animate-spin" />
              {t("Saving…")}
            </span>
          ) : lastSavedAt ? (
            <span className="hidden text-[10px] text-[var(--muted-foreground)]/60 sm:inline">
              {t("Saved")}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <ToolbarIconBtn
            title={t("Clear")}
            onClick={requestClearDocument}
            tone="danger"
          >
            <Eraser size={17} strokeWidth={1.7} />
          </ToolbarIconBtn>
          <ToolbarIconBtn title={t("Export Markdown")} onClick={handleDownload}>
            <Download size={17} strokeWidth={1.7} />
          </ToolbarIconBtn>
          <ToolbarIconBtn
            title={t("Export Word")}
            onClick={() => {
              void handleExportDocx();
            }}
            disabled={isExportingDocx}
          >
            {isExportingDocx ? (
              <Loader2 size={17} strokeWidth={1.7} className="animate-spin" />
            ) : (
              <FileDown size={17} strokeWidth={1.7} />
            )}
          </ToolbarIconBtn>
          <ToolbarIconBtn
            title={t("Save to Notebook")}
            onClick={handleOpenSaveToNotebook}
          >
            <NotebookPen size={17} strokeWidth={1.7} />
          </ToolbarIconBtn>
          <ToolbarIconBtn
            title={t("Load Example Template")}
            onClick={requestLoadExampleTemplate}
            tone="warning"
          >
            <FileText size={17} strokeWidth={1.7} />
          </ToolbarIconBtn>
          <a
            href="https://litewrite.ai/"
            target="_blank"
            rel="noreferrer"
            className="dt-quiet-button h-7 rounded-full px-2.5 text-[11.5px] font-medium"
          >
            <span>{t("Pro Vide Writing")}</span>
            <ArrowUpRight size={12} strokeWidth={1.8} aria-hidden="true" />
          </a>
          <button
            onClick={() => setIsEditModalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--primary-foreground)] transition-[opacity,transform] duration-150 hover:opacity-90 active:scale-[0.97]"
          >
            <WandSparkles size={13} />
            {t("Full Draft")}
          </button>
        </div>
      </header>

      {/* ── Toolbar ── */}
      <div className="mx-3 mb-1 flex shrink-0 items-center gap-0.5 overflow-x-auto rounded-xl bg-[rgb(var(--dt-ink,55_53_47)/0.035)] px-2 py-1">
        {TOOLBAR.map((item) => {
          if (item.type === "separator") {
            return (
              <div
                key={item.id}
                className="mx-1 h-4 w-px shrink-0 bg-[var(--border)]"
              />
            );
          }
          const Icon = item.icon;
          return (
            <Tooltip key={item.id} label={t(item.title)}>
              <button
                type="button"
                aria-label={t(item.title)}
                onClick={() => handleToolbarItemClick(item)}
                className="shrink-0 rounded-md p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)] active:scale-[0.97]"
              >
                <Icon size={16} />
              </button>
            </Tooltip>
          );
        })}

        <div className="ml-auto flex shrink-0 items-center gap-1.5 pl-3 text-[10.5px] text-[var(--muted-foreground)]">
          <Tooltip
            label={
              syncScrollEnabled
                ? t("Scroll sync is on. Click to disable.")
                : t("Scroll sync is off. Click to enable.")
            }
          >
            <button
              type="button"
              onClick={() => setSyncScrollEnabled((prev) => !prev)}
              disabled={!showEditor || !showPreview}
              aria-pressed={syncScrollEnabled}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[10.5px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                syncScrollEnabled
                  ? "bg-[var(--primary)]/10 text-[var(--primary)]"
                  : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/55"
              }`}
            >
              <span
                aria-hidden="true"
                className={`inline-block h-1.5 w-1.5 rounded-full ${
                  syncScrollEnabled
                    ? "bg-[var(--primary)]"
                    : "bg-[var(--muted-foreground)]/60"
                }`}
              />
              {t("Sync Scroll")}
            </button>
          </Tooltip>
          <span
            className="mx-0.5 h-3 w-px bg-[var(--border)]"
            aria-hidden="true"
          />
          <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5">
            {"GFM"}
          </span>
          <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5">
            {"KaTeX"}
          </span>
          <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5">
            {"Mermaid"}
          </span>
        </div>
      </div>

      {/* ── Editor + Preview ── */}
      <div
        ref={splitContainerRef}
        className={`relative flex min-h-0 flex-1 ${
          isResizingSplit ? "select-none" : ""
        }`}
      >
        {/* Editor panel */}
        {showEditor && (
          <div
            className="flex min-h-0 flex-col"
            style={{
              width: showPreview ? `${editorRatio * 100}%` : "100%",
            }}
          >
            <div className="flex shrink-0 items-center justify-between px-4 pb-0.5 pt-2">
              <span className="text-xs font-medium text-[var(--muted-foreground)]">
                {t("Editor")}
              </span>
              <Tooltip label={t("Collapse editor")}>
                <button
                  type="button"
                  aria-label={t("Collapse editor")}
                  onClick={() => setEditorCollapsed(true)}
                  className="rounded p-0.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                >
                  <ChevronLeft size={14} />
                </button>
              </Tooltip>
            </div>
            <div
              ref={editorScrollRef}
              onScroll={handleEditorScrollSync}
              className="min-h-0 flex-1 overflow-y-auto"
            >
              <MarkTextEditor
                ref={editorRef}
                mode="document"
                value={markdown}
                language={i18n?.language}
                placeholder={t("Start writing in Markdown...")}
                ariaLabel={t("Editor")}
                minHeight="100%"
                className="min-h-full"
                onChange={(nextMarkdown) => handleMarkdownChange(nextMarkdown)}
                onSelectionChange={handleMarkTextSelectionChange}
              />
            </div>
          </div>
        )}

        {/* Draggable splitter (only when both panes are visible) */}
        {showEditor && showPreview && (
          <Tooltip label={t("Drag to resize, double-click to reset")}>
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label={t("Resize editor and preview")}
              aria-valuemin={18}
              aria-valuemax={82}
              aria-valuenow={Math.round(editorRatio * 100)}
              tabIndex={0}
              onPointerDown={handleSplitterPointerDown}
              onDoubleClick={() => setEditorRatio(0.5)}
              onKeyDown={(event) => {
                if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                  event.preventDefault();
                  setEditorRatio((ratio) =>
                    clampPanelRatio(ratio + (event.key === "ArrowLeft" ? -0.05 : 0.05)),
                  );
                } else if (event.key === "Home") {
                  event.preventDefault();
                  setEditorRatio(0.5);
                }
              }}
              className="group relative z-10 flex h-full w-1 shrink-0 cursor-col-resize items-stretch bg-transparent focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--primary)]"
            >
              {/* Wider invisible hit-area so the handle is easy to grab */}
              <div className="absolute inset-y-0 -left-1.5 -right-1.5" />
              <div
                className={`pointer-events-none absolute left-1/2 top-1/2 h-10 w-[3px] -translate-x-1/2 -translate-y-1/2 rounded-full transition-opacity ${
                  isResizingSplit
                    ? "bg-[var(--primary)] opacity-100"
                    : "bg-[var(--muted-foreground)]/40 opacity-0 group-hover:opacity-100"
                }`}
              />
            </div>
          </Tooltip>
        )}

        {/* Collapse gutter / expand buttons */}
        {editorCollapsed && (
          <Tooltip label={t("Expand editor")}>
            <button
              type="button"
              onClick={() => setEditorCollapsed(false)}
              aria-label={t("Expand editor")}
              className="flex h-full w-7 shrink-0 items-center justify-center text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            >
              <ChevronRight size={14} />
            </button>
          </Tooltip>
        )}

        {previewCollapsed && (
          <Tooltip label={t("Expand preview")}>
            <button
              type="button"
              onClick={() => setPreviewCollapsed(false)}
              aria-label={t("Expand preview")}
              className="flex h-full w-7 shrink-0 items-center justify-center text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            >
              <ChevronLeft size={14} />
            </button>
          </Tooltip>
        )}

        {/* Preview panel — set on a faint tone, which is what separates it
            from the editor now that the rule between them is gone. */}
        {showPreview && (
          <div
            className="flex min-h-0 flex-col bg-[rgb(var(--dt-ink,55_53_47)/0.022)]"
            style={{
              width: showEditor ? `${(1 - editorRatio) * 100}%` : "100%",
            }}
          >
            <div className="flex shrink-0 items-center justify-between px-4 pb-0.5 pt-2">
              <span className="text-xs font-medium text-[var(--muted-foreground)]">
                {t("Preview")}
              </span>
              <Tooltip label={t("Collapse preview")}>
                <button
                  type="button"
                  aria-label={t("Collapse preview")}
                  onClick={() => setPreviewCollapsed(true)}
                  className="rounded p-0.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                >
                  <ChevronRight size={14} />
                </button>
              </Tooltip>
            </div>
            <div
              ref={previewScrollRef}
              onScroll={handlePreviewScrollSync}
              className="min-h-0 flex-1 overflow-y-auto p-5"
            >
              <MarkdownRenderer
                content={markdown || `_${t("Nothing to preview yet.")}_`}
                variant="prose"
                trackSourceLines
              />
            </div>
          </div>
        )}
      </div>

      {selectionPopover.visible && selectedRange && (
        <div
          ref={selectionPopoverRef}
          onMouseDown={handleSelectionPopoverDragStart}
          className={`dt-popup-up fixed z-50 rounded-2xl bg-[var(--popover)] p-2.5 shadow-[0_0_0_1px_rgb(15_15_15/0.05),0_12px_32px_-10px_rgb(15_15_15/0.22),0_3px_8px_-3px_rgb(15_15_15/0.08)] ${
            isDraggingSelectionPopover ? "cursor-grabbing" : "cursor-grab"
          }`}
          style={{
            top: selectionPopover.top,
            left: selectionPopover.left,
            width: 360,
          }}
        >
          <div className="mb-2 flex justify-center" aria-hidden="true">
            <div className="h-1 w-10 rounded-full bg-[var(--border)]/80" />
          </div>

          <div className="relative">
            <input
              value={selectionInstruction}
              onChange={(e) => setSelectionInstruction(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void applyReactSelectionEdit();
                }
              }}
              className="h-10 w-full rounded-xl bg-transparent pl-3 pr-10 text-[13px] text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]"
              placeholder={t("Tell AI what to do with the selection...")}
            />
            <span className="absolute right-1.5 top-1.5">
              <Tooltip label={t("Apply AI edit")}>
                <button
                  type="button"
                  onClick={() => void applyReactSelectionEdit()}
                  disabled={isEditing || isAutoMarking}
                  aria-label={t("Apply AI edit")}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-[10px] bg-[var(--primary)] text-[var(--primary-foreground)] transition-[background-color,transform,opacity] duration-150 hover:bg-[var(--primary)]/90 active:scale-95 disabled:opacity-25"
                >
                  {isEditing ? (
                    <Loader2 size={13} className="animate-spin" />
                  ) : (
                    <ArrowRight size={13} />
                  )}
                </button>
              </Tooltip>
            </span>
          </div>

          <div className="mt-2 grid grid-cols-2 gap-2">
            <div className="relative">
              <button
                onClick={() => {
                  setIsToolMenuOpen((prev) => !prev);
                  setIsModeMenuOpen(false);
                }}
                className="flex h-8 w-full items-center justify-between rounded-lg bg-[rgb(var(--dt-ink,55_53_47)/0.045)] px-2.5 text-[12.5px] text-[var(--foreground)] transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.075)]"
              >
                <span className="truncate">
                  {selectionTools.length === 0
                    ? t("Tools")
                    : selectionTools.length === 1
                      ? t(
                          TOOL_OPTIONS.find(
                            (item) => item.name === selectionTools[0],
                          )?.label || "Tools",
                        )
                      : t("{{count}} tools", { count: selectionTools.length })}
                </span>
                <ChevronDown
                  size={13}
                  className={`shrink-0 transition-transform ${isToolMenuOpen ? "rotate-180" : ""}`}
                />
              </button>
              {isToolMenuOpen && (
                <div className="dt-popup-up absolute left-0 top-full z-20 mt-1 w-full rounded-xl bg-[var(--popover)] p-1 shadow-[0_0_0_1px_rgb(15_15_15/0.05),0_12px_32px_-10px_rgb(15_15_15/0.22),0_3px_8px_-3px_rgb(15_15_15/0.08)]">
                  {TOOL_OPTIONS.map((tool) => {
                    const active = selectionTools.includes(tool.name);
                    return (
                      <button
                        key={tool.name}
                        onClick={() => toggleSelectionTool(tool.name)}
                        className="flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[12.5px] text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]/45"
                      >
                        <span>{t(tool.label)}</span>
                        {active ? (
                          <Check size={12} />
                        ) : (
                          <span className="w-3" />
                        )}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="relative">
              <button
                onClick={() => {
                  setIsModeMenuOpen((prev) => !prev);
                  setIsToolMenuOpen(false);
                }}
                className="flex h-8 w-full items-center justify-between rounded-lg bg-[rgb(var(--dt-ink,55_53_47)/0.045)] px-2.5 text-[12.5px] text-[var(--foreground)] transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.075)]"
              >
                <span>
                  {t(
                    MODE_OPTIONS.find((item) => item.value === selectionMode)
                      ?.label || "Mode",
                  )}
                </span>
                <ChevronDown
                  size={13}
                  className={`shrink-0 transition-transform ${isModeMenuOpen ? "rotate-180" : ""}`}
                />
              </button>
              {isModeMenuOpen && (
                <div className="dt-popup-up absolute left-0 top-full z-20 mt-1 w-full rounded-xl bg-[var(--popover)] p-1 shadow-[0_0_0_1px_rgb(15_15_15/0.05),0_12px_32px_-10px_rgb(15_15_15/0.22),0_3px_8px_-3px_rgb(15_15_15/0.08)]">
                  {MODE_OPTIONS.map((mode) => (
                    <button
                      key={mode.value}
                      onClick={() => {
                        setSelectionMode(mode.value);
                        setIsModeMenuOpen(false);
                      }}
                      className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-[12px] text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
                    >
                      <span>{t(mode.label)}</span>
                      {selectionMode === mode.value ? (
                        <Check size={12} />
                      ) : (
                        <span className="w-3" />
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="mt-2 flex justify-end">
            <ModelSelector
              options={llmOptions}
              activeDefault={activeLLMDefault}
              value={llmSelection}
              loading={llmOptionsLoading}
              error={llmOptionsError}
              onChange={setLLMSelection}
              onRefresh={() => void refreshLLMOptions({ force: true })}
              placement="top"
            />
          </div>

          {selectionTools.includes("rag") && (
            <select
              value={kbName}
              onChange={(e) => setKbName(e.target.value)}
              aria-label={t("Knowledge Base")}
              className="dt-soft-input mt-2 h-8 w-full rounded-lg bg-[var(--background)] px-2.5 text-[12.5px] text-[var(--foreground)] outline-none"
            >
              <option value="">{t("Select a knowledge base...")}</option>
              {knowledgeBases.map((k) => (
                <option key={knowledgeBaseRef(k)} value={knowledgeBaseRef(k)}>
                  {k.name}
                </option>
              ))}
            </select>
          )}

          {(isEditing || selectionTrace) && (
            // The co-writer used to render its own trace: a hand-rolled fold
            // with a spinner in the header, `→`/`✓` prefixes, and arguments
            // as a `JSON.stringify` block. That was a second, drifting
            // implementation of chat's reasoning trace. It now composes the
            // same activity primitives, so one tool call looks the same
            // wherever the reader meets it.
            <div className="mt-2 rounded-xl bg-[rgb(var(--dt-ink,55_53_47)/0.035)] px-3 py-2">
              <ActivityStack alignUnderOrb={false}>
                {(selectionTrace?.toolTraces ?? []).map((trace, index) => {
                  const label = t(
                    TOOL_OPTIONS.find((item) => item.name === trace.name)
                      ?.label || trace.name,
                  );
                  const rows: DetailRow[] = argumentRows(trace.arguments);
                  // The leading argument is this row's content. A tool row
                  // showing only its own name told the reader nothing they
                  // could not get from the tool list — what it was called
                  // *with* is the part worth a line.
                  const lead = rows[0]?.value;
                  const detail = typeof lead === "string" ? lead : undefined;
                  if (trace.result) {
                    rows.push({
                      key: "result",
                      value: (
                        <MarkdownRenderer
                          content={trace.result}
                          variant="trace"
                        />
                      ),
                    });
                  }
                  return (
                    <ActivityRow
                      key={`${trace.name}-${index}`}
                      state={
                        trace.kind === "tool_result"
                          ? trace.success === false
                            ? "error"
                            : "done"
                          : "running"
                      }
                      title={label}
                      detail={detail}
                      detailMono={Boolean(detail)}
                      breathing={trace.kind !== "tool_result"}
                    >
                      {rows.length ? <ActivityDetailGrid rows={rows} /> : null}
                    </ActivityRow>
                  );
                })}

                {selectionTrace?.response ? (
                  <ActivityRow
                    state="done"
                    title={t("Response")}
                    detail={selectionTrace.response}
                  >
                    <MarkdownRenderer
                      content={selectionTrace.response}
                      variant="trace"
                    />
                  </ActivityRow>
                ) : null}

                {/* Nothing has come back yet — one live row rather than a
                    sentence that would be replaced a moment later. */}
                {isEditing &&
                !selectionTrace?.toolTraces.length &&
                !selectionTrace?.response ? (
                  <ActivityRow
                    state="running"
                    title={t("Running tools and preparing the final edit...")}
                    breathing
                  />
                ) : null}
              </ActivityStack>
            </div>
          )}
        </div>
      )}

      {/* ── Status bar ── */}
      {(error || status) && (
        <div
          className={`shrink-0 border-t px-4 py-1.5 text-xs ${
            error
              ? "border-red-200 bg-red-50 text-red-600 dark:border-red-900 dark:bg-red-950/30 dark:text-red-400"
              : "border-emerald-200 bg-emerald-50 text-emerald-600 dark:border-emerald-900 dark:bg-emerald-950/30 dark:text-emerald-400"
          }`}
        >
          {error || status}
        </div>
      )}

      {/* ── AI Edit modal ── */}
      {isEditModalOpen && (
        <div
          className="animate-in fade-in fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay)] backdrop-blur-sm"
          onClick={(e) => {
            if (e.target === e.currentTarget) setIsEditModalOpen(false);
          }}
        >
          <div className="animate-in zoom-in-95 w-full max-w-md rounded-2xl bg-[var(--card)] shadow-[0_0_0_1px_rgb(15_15_15/0.05),0_12px_32px_-10px_rgb(15_15_15/0.22),0_3px_8px_-3px_rgb(15_15_15/0.08)]">
            <div className="flex items-center justify-between px-5 pb-2 pt-4">
              <h2 className="text-sm font-semibold text-[var(--foreground)]">
                {t("Full Draft AI Edit")}
              </h2>
              <button
                onClick={() => setIsEditModalOpen(false)}
                className="text-xs text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              >
                {t("Close")}
              </button>
            </div>

            <div className="space-y-3 px-4 py-4">
              <div className="flex gap-1.5">
                {(Object.keys(ACTION_LABELS) as EditAction[]).map((a) => (
                  <button
                    key={a}
                    onClick={() => setAction(a)}
                    className={`rounded-lg px-3 py-1.5 text-[12.5px] font-medium transition-colors ${
                      action === a
                        ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                        : "bg-[rgb(var(--dt-ink,55_53_47)/0.045)] text-[var(--foreground)] hover:bg-[rgb(var(--dt-ink,55_53_47)/0.075)]"
                    }`}
                  >
                    {t(ACTION_LABELS[a])}
                  </button>
                ))}
              </div>

              <textarea
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                rows={4}
                className="dt-soft-input w-full rounded-lg bg-[var(--background)] px-3 py-2 text-sm text-[var(--foreground)] outline-none"
                placeholder={t("Describe how you want the text edited...")}
              />

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-[10px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                    {t("Source")}
                  </label>
                  <select
                    value={source}
                    onChange={(e) => setSource(e.target.value as SourceOption)}
                    className="dt-soft-input w-full rounded-lg bg-[var(--background)] px-2 py-1.5 text-[12px] text-[var(--foreground)] outline-none"
                  >
                    <option value="none">{t("None")}</option>
                    <option value="rag">{t("Knowledge Base")}</option>
                    <option value="web">{t("Web Search")}</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[10px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                    {t("Knowledge Base")}
                  </label>
                  <select
                    value={kbName}
                    onChange={(e) => setKbName(e.target.value)}
                    disabled={source !== "rag"}
                    className="dt-soft-input w-full rounded-lg bg-[var(--background)] px-2 py-1.5 text-[12px] text-[var(--foreground)] outline-none disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <option value="">{t("Select...")}</option>
                    {knowledgeBases.map((k) => (
                      <option key={knowledgeBaseRef(k)} value={knowledgeBaseRef(k)}>
                        {k.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[10px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                  {t("Model")}
                </label>
                <ModelSelector
                  options={llmOptions}
                  activeDefault={activeLLMDefault}
                  value={llmSelection}
                  loading={llmOptionsLoading}
                  error={llmOptionsError}
                  onChange={setLLMSelection}
                  onRefresh={() => void refreshLLMOptions({ force: true })}
                  placement="bottom"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 px-5 pb-4 pt-2">
              <button
                onClick={applyAutoMark}
                disabled={isEditing || isAutoMarking}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[rgb(var(--dt-ink,55_53_47)/0.05)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--foreground)] transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.085)] disabled:opacity-50"
              >
                {isAutoMarking ? (
                  <Loader2 size={13} className="animate-spin" />
                ) : (
                  <Highlighter size={13} />
                )}
                {t("Auto Mark")}
              </button>
              <button
                onClick={applyEdit}
                disabled={isEditing || isAutoMarking}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                {isEditing ? (
                  <Loader2 size={13} className="animate-spin" />
                ) : (
                  <ArrowRight size={13} />
                )}
                {t("Apply")}
              </button>
            </div>
          </div>
        </div>
      )}

      {confirmActionCopy && (
        <div
          className="animate-in fade-in fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay)] px-4 backdrop-blur-sm"
          onClick={(e) => {
            if (e.target === e.currentTarget) setPendingConfirmAction(null);
          }}
        >
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="co-writer-confirm-title"
            aria-describedby="co-writer-confirm-description"
            className="animate-in zoom-in-95 w-full max-w-sm rounded-2xl bg-[var(--card)] shadow-[0_0_0_1px_rgb(15_15_15/0.05),0_12px_32px_-10px_rgb(15_15_15/0.22),0_3px_8px_-3px_rgb(15_15_15/0.08)]"
          >
            <div className="px-5 pb-2 pt-4">
              <h2
                id="co-writer-confirm-title"
                className="text-sm font-semibold text-[var(--foreground)]"
              >
                {confirmActionCopy.title}
              </h2>
              <p
                id="co-writer-confirm-description"
                className="mt-1 text-xs leading-relaxed text-[var(--muted-foreground)]"
              >
                {confirmActionCopy.description}
              </p>
            </div>

            <div className="px-4 py-3">
              <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-relaxed text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
                {t(
                  "Undo is available with Ctrl/Cmd+Z or the toolbar Undo button.",
                )}
              </div>
            </div>

            <div className="flex justify-end gap-2 px-5 pb-4 pt-2">
              <button
                type="button"
                onClick={() => setPendingConfirmAction(null)}
                className="rounded-lg bg-[rgb(var(--dt-ink,55_53_47)/0.05)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--foreground)] transition-colors hover:bg-[rgb(var(--dt-ink,55_53_47)/0.085)]"
              >
                {t("Cancel")}
              </button>
              <button
                type="button"
                onClick={() => {
                  const onConfirm = confirmActionCopy.onConfirm;
                  setPendingConfirmAction(null);
                  onConfirm();
                }}
                className={`rounded-lg px-3 py-1.5 text-[12.5px] font-medium text-white transition-opacity hover:opacity-90 ${
                  confirmActionCopy.tone === "danger"
                    ? "bg-rose-600"
                    : "bg-amber-600"
                }`}
              >
                {confirmActionCopy.confirmLabel}
              </button>
            </div>
          </div>
        </div>
      )}

      <SaveToNotebookModal
        open={notebookSavePayload !== null}
        payload={notebookSavePayload}
        onClose={() => setNotebookSavePayload(null)}
        onSaved={() => {
          setStatus(t("Saved to notebook."));
          setError("");
        }}
      />
    </div>
  );
}

function ToolbarIconBtn({
  title,
  onClick,
  children,
  tone = "default",
  disabled = false,
}: {
  title: string;
  onClick: () => void;
  children: React.ReactNode;
  tone?: "default" | "danger" | "warning";
  disabled?: boolean;
}) {
  const toneClass =
    tone === "danger"
      ? "hover:bg-rose-500/10 hover:text-rose-600 dark:hover:text-rose-400"
      : tone === "warning"
        ? "hover:bg-amber-500/10 hover:text-amber-700 dark:hover:text-amber-300"
        : "hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]";

  return (
    <Tooltip label={title} side="bottom">
      <button
        type="button"
        aria-label={title}
        onClick={onClick}
        disabled={disabled}
        className={`inline-flex h-8 w-8 items-center justify-center rounded-lg text-[var(--muted-foreground)] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--primary)]/35 disabled:opacity-50 ${toneClass}`}
      >
        {children}
      </button>
    </Tooltip>
  );
}
