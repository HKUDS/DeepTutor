"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import {
  FileText,
  Loader2,
  MoreHorizontal,
  PenLine,
  Pin,
  PinOff,
  Plus,
  Search,
  Upload,
} from "lucide-react";
import {
  FeaturePage,
  PageHeader,
  pageActionClass,
} from "@/components/layout/FeaturePage";
import { useCreateRequest } from "@/components/learning/create-request";
import { deleteCoWriterDocument } from "@/lib/co-writer-api";
import { noteDocumentTypes, useNoteImport } from "@/features/notes/components/useNoteImport";
import { archivedRoots, visiblePages } from "@/features/notes/model/page-tree";
import { useNoteDestination } from "@/features/notes/components/useNoteNavigation";
import { notifyCoWriterChanged } from "@/lib/co-writer-events";
import {
  createNote,
  listNotes,
  NOTE_QUERY_MAX,
  saveNote,
  searchNotes,
  type NoteSummary,
} from "@/lib/notes-api";
import { formatRelativeTime } from "@/lib/relative-time";
import { useMenuPopover } from "@/shared/ui/useMenuPopover";
import "@/features/notes/components/note-library.css";

const NotePageActions = dynamic(() => import("@/features/notes/components/NotePageActions"), { ssr: false })

const NoteReview = dynamic(() => import("@/features/notes/components/NoteReview"), {
  ssr: false,
});

function PageCard({
  page,
  parent,
  childCount,
  locale,
  busy,
  onPin,
  onArchive,
  onDelete,
}: {
  page: NoteSummary;
  parent?: NoteSummary;
  childCount: number;
  locale: string;
  busy: boolean;
  onPin: () => void;
  onArchive: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const menu = useMenuPopover<HTMLDivElement>(open, setOpen);
  const title = page.title || t("Untitled");
  return (
    <article className={`dt-notes-card ${page.cover ? "has-cover" : ""} ${open ? "is-menu-open" : ""}`}>
      <Link href={`/co-writer/${page.id}`} className="dt-notes-card-link" aria-label={title}>
        {page.cover ? <div className="dt-notes-card-cover" style={{ background: page.cover }} /> : null}
        <div className="dt-notes-card-body">
          <span className="dt-notes-card-icon" aria-hidden>
            {page.icon || <FileText size={18} strokeWidth={1.6} />}
          </span>
          <h3>{title}</h3>
          <p className={page.preview ? "" : "is-empty"}>{page.preview || t("Empty page")}</p>
          <footer>
            {page.pinned && <Pin size={11} aria-label={t("Pinned page")} />}
            {parent && <span className="truncate">{parent.title || t("Untitled")}</span>}
            {parent && <span aria-hidden>·</span>}
            <span>{formatRelativeTime(page.updated_at, locale)}</span>
            {childCount > 0 && (
              <>
                <span aria-hidden>·</span>
                <span>{t("{{count}} subpages", { count: childCount })}</span>
              </>
            )}
          </footer>
        </div>
      </Link>
      <div ref={menu} className="dt-notes-card-menu">
        <button
          className="dt-note-icon-button"
          aria-label={t("Page actions for {{page}}", { page: title })}
          aria-haspopup="menu"
          aria-expanded={open}
          disabled={busy}
          onClick={() => setOpen(!open)}
        >
          <MoreHorizontal size={16} strokeWidth={1.7} />
        </button>
        {open && (
          <div className="dt-popover dt-notes-card-popover" role="menu">
            <button
              role="menuitem"
              className="dt-menu-item"
              onClick={() => {
                setOpen(false);
                onPin();
              }}
            >
              {page.pinned ? <PinOff size={14} /> : <Pin size={14} />}
              {t(page.pinned ? "Unpin" : "Pin to top")}
            </button>
            <div className="dt-menu-divider" />
            <NotePageActions compact page={page} archived={page.archived} hasChildren={childCount > 0} onArchive={() => {
              setOpen(false);
              onArchive();
            }} onDelete={() => {
              setOpen(false);
              onDelete();
            }} />
          </div>
        )}
      </div>
    </article>
  );
}

export default function CoWriterHomePage() {
  return (
    <Suspense>
      <CoWriterHome />
    </Suspense>
  );
}

function CoWriterHome() {
  const router = useRouter();
  const { t, i18n } = useTranslation();
  const initial = useNoteDestination();
  const [pages, setPages] = useState<NoteSummary[]>(initial?.pages ?? []);
  const [loading, setLoading] = useState(!initial);
  const [creating, setCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState<{
    query: string;
    pages: NoteSummary[];
    error: string;
  } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const { openFile, importing, dialog } = useNoteImport(pages, setError);
  const importInputRef = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    setError("");
    try {
      setPages((await listNotes()).documents);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // The list carries only the opening lines of each page, so the server searches
  // the rest. Runs again when the list changes (a page pinned or deleted here).
  const trimmed = query.trim();
  useEffect(() => {
    if (!trimmed) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      let next = { query: trimmed, pages: [] as NoteSummary[], error: "" };
      try {
        next = { ...next, pages: (await searchNotes(trimmed, controller.signal)).documents };
      } catch (err) {
        next = { ...next, error: err instanceof Error ? err.message : String(err) };
      }
      if (!controller.signal.aborted) setSearch(next);
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [trimmed, pages, attempt]);

  const handleCreate = useCallback(async () => {
    if (creating) return;
    setCreating(true);
    setError("");
    try {
      const page = await createNote("");
      notifyCoWriterChanged();
      router.push(`/co-writer/${page.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setCreating(false);
    }
  }, [creating, router]);

  useCreateRequest(() => void handleCreate());

  const handlePin = async (page: NoteSummary) => {
    setBusyId(page.id);
    try {
      await saveNote(page.id, { pinned: !page.pinned, expected_revision: page.revision });
      notifyCoWriterChanged();
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyId(null);
    }
  };

  const handleArchive = async (page: NoteSummary) => {
    setBusyId(page.id);
    try {
      await saveNote(page.id, { archived: !page.archived, expected_revision: page.revision });
      notifyCoWriterChanged();
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (page: NoteSummary) => {
    setBusyId(page.id);
    try {
      await deleteCoWriterDocument(page.id);
      setSearch((found) =>
        found && { ...found, pages: found.pages.filter((item) => item.id !== page.id) },
      );
      notifyCoWriterChanged();
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyId(null);
    }
  };

  const byId = useMemo(() => new Map(pages.map((page) => [page.id, page])), [pages]);
  const childCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const page of pages)
      if (page.parent_id) counts.set(page.parent_id, (counts.get(page.parent_id) ?? 0) + 1);
    return counts;
  }, [pages]);
  const needle = trimmed.toLocaleLowerCase();
  // An answer to an earlier query is never shown for this one.
  const answer = needle && search?.query === trimmed ? search : null;
  const active = visiblePages(pages);
  const archived = archivedRoots(pages);
  // Browsing shows the notebook's top level; a search reaches every page. Until
  // the server answers, or if it cannot, titles and openings still match here.
  const visible = answer && !answer.error
    ? answer.pages.map((page) => byId.get(page.id) ?? page).filter((page) => !page.archived)
    : needle
    ? active.filter((page) =>
        `${page.title} ${page.preview}`.toLocaleLowerCase().includes(needle),
      )
    : active.filter((page) => !page.parent_id || !byId.has(page.parent_id));
  const pinned = visible.filter((page) => page.pinned);
  const rest = visible.filter((page) => !page.pinned);

  const card = (page: NoteSummary) => (
    <PageCard
      key={page.id}
      page={page}
      parent={needle && page.parent_id ? byId.get(page.parent_id) : undefined}
      childCount={childCounts.get(page.id) ?? 0}
      locale={i18n.language}
      busy={busyId === page.id}
      onPin={() => void handlePin(page)}
      onArchive={() => void handleArchive(page)}
      onDelete={() => void handleDelete(page)}
    />
  );

  return (
    <FeaturePage>
      {dialog}
      <input
        ref={importInputRef}
        type="file"
        accept={noteDocumentTypes}
        className="hidden"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file && !creating && !importing) void openFile(file);
        }}
      />
      <PageHeader
        icon={PenLine}
        title={t("Learning notebook")}
        description={t("Pages for what you are learning — write, link, and study them with Dito.")}
        action={
          <div className="flex shrink-0 items-center gap-2">
            <NoteReview />
            <button
              type="button"
              onClick={() => importInputRef.current?.click()}
              disabled={creating || importing}
              className={pageActionClass("secondary")}
            >
              {importing ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />}
              {t("Import document")}
            </button>
            <button
              type="button"
              onClick={() => void handleCreate()}
              disabled={creating || importing}
              className={pageActionClass()}
            >
              {creating ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
              {t("New page")}
            </button>
          </div>
        }
      />

      {error ? <div className="dt-notes-error" role="alert">{error}</div> : null}

      {loading ? (
        <div className="dt-notes-skeleton" aria-busy="true" aria-label={t("Loading pages…")}>
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} />
          ))}
        </div>
      ) : pages.length === 0 ? (
        <div className="dt-notes-empty">
          <span aria-hidden>📓</span>
          <h2>{t("Your notebook is empty")}</h2>
          <p>{t("Start a page for a topic, a lecture or a paper. Dito can help you write and turn it into practice.")}</p>
          <div>
            <button
              type="button"
              onClick={() => void handleCreate()}
              disabled={creating || importing}
              className={pageActionClass()}
            >
              <Plus size={14} />
              {t("New page")}
            </button>
            <button
              type="button"
              onClick={() => importInputRef.current?.click()}
              disabled={creating || importing}
              className={pageActionClass("secondary")}
            >
              <Upload size={14} />
              {t("Import document")}
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="dt-notes-toolbar">
            <label className="dt-notes-search">
              <Search size={14} strokeWidth={1.8} aria-hidden />
              <input
                type="search"
                value={query}
                maxLength={NOTE_QUERY_MAX}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={t("Search pages…")}
                aria-label={t("Search pages")}
              />
            </label>
            <span className="dt-notes-count">
              {t("{{count}} pages", { count: active.length })}
            </span>
          </div>
          {answer?.error && (
            <div className="dt-notes-error" role="alert">
              {answer.error}{" "}
              <button
                type="button"
                className="underline"
                onClick={() => {
                  setSearch(null);
                  setAttempt((count) => count + 1);
                }}
              >
                {t("Retry")}
              </button>
            </div>
          )}
          {needle && !answer && !visible.length && (
            <p className="dt-notes-none" role="status">{t("Searching…")}</p>
          )}
          {!visible.length && (!needle || (answer && !answer.error)) && (
            <p className="dt-notes-none">{t("No pages match “{{query}}”.", { query: trimmed })}</p>
          )}
          {!!pinned.length && (
            <section className="dt-notes-section" aria-label={t("Pinned pages")}>
              <h2>{t("Pinned pages")}</h2>
              <div className="dt-notes-grid">{pinned.map(card)}</div>
            </section>
          )}
          {!!rest.length && (
            <section className="dt-notes-section" aria-label={t(needle ? "Results" : "Recently edited")}>
              {(pinned.length > 0 || needle) && <h2>{t(needle ? "Results" : "Recently edited")}</h2>}
              <div className="dt-notes-grid">{rest.map(card)}</div>
            </section>
          )}
          {!needle && !!archived.length && (
            <section className="dt-notes-section" aria-label={t("Archived pages")}>
              <h2>{t("Archived pages")}</h2>
              <div className="dt-notes-grid">{archived.map(card)}</div>
            </section>
          )}
        </>
      )}
    </FeaturePage>
  );
}
