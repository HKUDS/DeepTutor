"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { notify } from "@/lib/notifications";
import {
  addEntryToCategory,
  bulkLinkEntriesToCategory,
  createCategory,
  deleteCategory,
  deleteNotebookEntry,
  getQuestionBankStats,
  listCategories,
  listQuestionBankMaterials,
  listNotebookEntries,
  removeEntryFromCategory,
  renameCategory,
  updateNotebookEntry,
  type NotebookCategory,
  type NotebookEntry,
  type QuestionBankStats,
  type QuestionBankMaterial,
} from "@/lib/notebook-api";
import {
  readBankList,
  writeBankList,
  type BankScope,
  type BankSort,
  type ReviewFilters,
} from "./bank-list-query";

export type { BankScope, BankSort, ReviewFilters };

/** Entries fetched per page. The bank is a review surface, not a feed. */
const PAGE_SIZE = 60;
const SEARCH_DEBOUNCE_MS = 250;

export const DEFAULT_SCOPE: BankScope = { kind: "all" };

/** Build the question filter for the selected view. */
export function questionBankScope(
  scope: BankScope,
  filters: ReviewFilters,
  search: string,
) {
  return {
    category_id: scope.kind === "category" ? scope.categoryId : undefined,
    uncategorized: scope.kind === "uncategorized" || undefined,
    bookmarked: scope.kind === "bookmarked" ? true : undefined,
    is_correct: scope.kind === "wrong" || scope.kind === "unresolved" ? false : undefined,
    source: filters.source || undefined,
    material_id: filters.materialId || undefined,
    resolved: scope.kind === "unresolved" ? false : undefined,
    score_trend: filters.scoreTrend || undefined,
    search: search || undefined,
  };
}

export function buildQuestionBankFilter(
  scope: BankScope,
  filters: ReviewFilters,
  search: string,
  sort: BankSort,
) {
  return {
    ...questionBankScope(scope, filters, search),
    sort,
    limit: PAGE_SIZE,
  };
}

export interface QuestionBankController {
  items: NotebookEntry[];
  total: number;
  categories: NotebookCategory[];
  stats: QuestionBankStats;
  materials: QuestionBankMaterial[];
  scope: BankScope;
  reviewFilters: ReviewFilters;
  sort: BankSort;
  searchInput: string;
  /** This list as query parameters, for links that lead back to it. */
  listQuery: string;
  loading: boolean;
  /** True while re-fetching an already-rendered list (keeps content visible). */
  refreshing: boolean;
  error: string | null;
  pendingIds: ReadonlySet<number>;
  selectedIds: ReadonlySet<number>;

  setScope: (scope: BankScope) => void;
  setReviewFilters: (filters: ReviewFilters) => void;
  setSort: (sort: BankSort) => void;
  setSearchInput: (value: string) => void;
  refresh: () => Promise<void>;
  page: number;
  setPage: (page: number) => void;

  toggleSelected: (id: number) => void;
  selectAll: () => void;
  clearSelection: () => void;

  // Mutations resolve to whether the write landed. Failures are reported
  // once, as a toast, from inside the hook — the boolean is for the caller's
  // own UI decisions (keep the menu open, keep the typed name).
  toggleBookmark: (entry: NotebookEntry) => Promise<boolean>;
  toggleResolved: (entry: NotebookEntry) => Promise<boolean>;
  removeEntry: (entry: NotebookEntry) => Promise<boolean>;
  fileEntries: (ids: number[], categoryId: number) => Promise<boolean>;
  unfileEntries: (ids: number[], categoryId: number) => Promise<boolean>;
  fileIntoNewCategory: (ids: number[], name: string) => Promise<boolean>;

  addCategory: (name: string) => Promise<boolean>;
  renameExistingCategory: (id: number, name: string) => Promise<boolean>;
  removeCategory: (id: number) => Promise<boolean>;
}

const EMPTY_STATS: QuestionBankStats = {
  total: 0,
  wrong: 0,
  unresolved: 0,
  bookmarked: 0,
  uncategorized: 0,
};

/**
 * Owns every piece of question-bank state so the views stay presentational.
 *
 * Two rules keep the surface honest under mutation:
 *  - counts (`stats`, category `entry_count`) are re-read from the server
 *    after any write, never patched locally, because filing one entry moves
 *    several counters at once;
 *  - a re-fetch never blanks the list — `refreshing` dims it instead, so
 *    filing a question does not make the page jump.
 *
 * What the list shows is mirrored into the address (see ``bank-list-query``),
 * so it survives a remount, Back, a refresh and a trip through the editor.
 */
export function useQuestionBank(
  options: { mistakesOnly?: boolean } = {},
): QuestionBankController {
  const mistakesOnly = options.mistakesOnly ?? false;
  const address = useSearchParams();
  const [initial] = useState(() => readBankList(new URLSearchParams(address ?? undefined)));
  const [page, setPage] = useState(initial.page);
  const [items, setItems] = useState<NotebookEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [categories, setCategories] = useState<NotebookCategory[]>([]);
  const [stats, setStats] = useState<QuestionBankStats>(EMPTY_STATS);
  const [materials, setMaterials] = useState<QuestionBankMaterial[]>([]);
  const [scope, setScopeState] = useState<BankScope>(initial.scope);
  const [reviewFilters, setReviewFiltersState] = useState<ReviewFilters>(initial.filters);
  const [sort, setSort] = useState<BankSort>(initial.sort);
  const [searchInput, setSearchInput] = useState(initial.search);
  const [search, setSearch] = useState(initial.search.trim());
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<ReadonlySet<number>>(new Set());
  const [selectedIds, setSelectedIds] = useState<ReadonlySet<number>>(new Set());

  const loadedOnce = useRef(false);
  // Guards against an older in-flight list response overwriting a newer one
  // when the learner clicks through filters faster than the network answers.
  const requestSeq = useRef(0);

  useEffect(() => {
    // Only a changed search starts over at page one; a restored one must not.
    if (searchInput.trim() === search) return;
    const timer = setTimeout(() => {
      setSearch(searchInput.trim());
      setPage(0);
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [searchInput, search]);

  const listQuery = useMemo(
    () =>
      writeBankList(new URLSearchParams(), {
        scope,
        filters: reviewFilters,
        search,
        sort,
        page,
      }).toString(),
    [scope, reviewFilters, search, sort, page],
  );
  const addressQuery = useRef(listQuery);
  useEffect(() => {
    if (addressQuery.current === listQuery) return;
    addressQuery.current = listQuery;
    const url = new URL(window.location.href);
    url.search = writeBankList(url.searchParams, readBankList(new URLSearchParams(listQuery))).toString();
    window.history.replaceState(null, "", url);
  }, [listQuery]);
  // A link or Back can change the address under a mounted list; follow it. The
  // window is read because `address` may still be catching up with our writes.
  useEffect(() => {
    const next = readBankList(new URLSearchParams(window.location.search));
    const query = writeBankList(new URLSearchParams(), next).toString();
    if (addressQuery.current === query) return;
    addressQuery.current = query;
    setSelectedIds(new Set());
    setScopeState(next.scope);
    setReviewFiltersState(next.filters);
    setSearchInput(next.search);
    setSearch(next.search.trim());
    setSort(next.sort);
    setPage(next.page);
  }, [address]);

  const loadEntries = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (loadedOnce.current) setRefreshing(true);
    setError(null);
    try {
      const response = await listNotebookEntries({
        ...buildQuestionBankFilter(scope, reviewFilters, search, sort),
        mistakes_only: mistakesOnly,
        offset: page * PAGE_SIZE,
      });
      if (seq !== requestSeq.current) return;
      if (response.items.length === 0 && page > 0) {
        // Rows were removed, or the address names a page that never existed.
        const last = Math.max(0, Math.ceil(response.total / PAGE_SIZE) - 1);
        setPage(Math.min(last, page - 1));
        return;
      }
      setItems(response.items);
      setTotal(response.total);
      // Converge the selection onto the new rows: searching, re-sorting or a
      // refresh after a write can all drop a selected row out of view, and a
      // bulk action must never reach something off screen.
      const visible = new Set(response.items.map(item => item.id));
      setSelectedIds(prev => {
        if (prev.size === 0) return prev;
        const next = new Set([...prev].filter(id => visible.has(id)));
        return next.size === prev.size ? prev : next;
      });
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === requestSeq.current) {
        loadedOnce.current = true;
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [scope, reviewFilters, search, sort, mistakesOnly, page]);

  const loadMeta = useCallback(async () => {
    const [nextCategories, nextStats, nextMaterials] = await Promise.allSettled([
      listCategories(),
      getQuestionBankStats(),
      listQuestionBankMaterials(),
    ]);
    // A tag or material the address remembers may be gone by now. Left in
    // place it would empty the list with nothing on screen to explain why.
    if (nextCategories.status === "fulfilled") {
      const known = nextCategories.value;
      setCategories(known);
      setScopeState(prev =>
        prev.kind === "category" && !known.some(item => item.id === prev.categoryId)
          ? DEFAULT_SCOPE
          : prev,
      );
    }
    if (nextStats.status === "fulfilled") setStats(nextStats.value);
    if (nextMaterials.status === "fulfilled") {
      const known = nextMaterials.value;
      setMaterials(known);
      setReviewFiltersState(prev =>
        prev.materialId && !known.some(item => item.material_id === prev.materialId)
          ? { ...prev, materialId: "" }
          : prev,
      );
    }
  }, []);

  useEffect(() => {
    void loadEntries();
  }, [loadEntries]);

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

  // Selection is scoped to what is on screen: switching filters must not
  // leave invisible rows staged for a bulk action.
  const setScope = useCallback((next: BankScope) => {
    setSelectedIds(new Set());
    setPage(0);
    setScopeState(next);
  }, []);

  const setReviewFilters = useCallback((next: ReviewFilters) => {
    setPage(0);
    setReviewFiltersState(next);
  }, []);

  const refresh = useCallback(async () => {
    await Promise.all([loadEntries(), loadMeta()]);
  }, [loadEntries, loadMeta]);

  /**
   * Run a write and report it if it fails.
   *
   * Every mutation here used to swallow its error, so a rejected rename or
   * a duplicate category name looked exactly like a no-op click. The server
   * sends a reason; the learner should get it.
   */
  const attempt = useCallback(async (action: () => Promise<void>) => {
    try {
      await action();
      return true;
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), {
        tone: "error",
      });
      return false;
    }
  }, []);

  const withPending = useCallback(
    async (ids: number[], action: () => Promise<void>) => {
      setPendingIds(prev => new Set([...prev, ...ids]));
      try {
        return await attempt(action);
      } finally {
        setPendingIds(prev => {
          const next = new Set(prev);
          ids.forEach(id => next.delete(id));
          return next;
        });
      }
    },
    [attempt],
  );

  const toggleSelected = useCallback((id: number) => {
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const selectAll = useCallback(() => {
    setSelectedIds(new Set(items.map(item => item.id)));
  }, [items]);

  const clearSelection = useCallback(() => setSelectedIds(new Set()), []);

  const toggleBookmark = useCallback(
    async (entry: NotebookEntry) => {
      const next = !entry.bookmarked;
      return withPending([entry.id], async () => {
        await updateNotebookEntry(entry.id, { bookmarked: next });
        // Optimistic on the row itself; the counters come back from refresh.
        setItems(prev =>
          prev.map(item => (item.id === entry.id ? { ...item, bookmarked: next } : item)),
        );
        await refresh();
      });
    },
    [refresh, withPending],
  );

  const toggleResolved = useCallback(
    async (entry: NotebookEntry) => {
      const next = !entry.resolved;
      return withPending([entry.id], async () => {
        await updateNotebookEntry(entry.id, { resolved: next });
        setItems(prev =>
          prev.map(item => (item.id === entry.id ? { ...item, resolved: next } : item)),
        );
        await refresh();
      });
    },
    [refresh, withPending],
  );

  const removeEntry = useCallback(
    async (entry: NotebookEntry) => {
      return withPending([entry.id], async () => {
        await deleteNotebookEntry(entry.id);
        setSelectedIds(prev => {
          const next = new Set(prev);
          next.delete(entry.id);
          return next;
        });
        await refresh();
      });
    },
    [refresh, withPending],
  );

  const fileEntries = useCallback(
    async (ids: number[], categoryId: number) => {
      if (!ids.length) return false;
      return withPending(ids, async () => {
        // The single-entry endpoint 404s on a stale id; the bulk one reports
        // 0 changed. For a one-row action the sharper error is worth the
        // separate call.
        if (ids.length === 1) await addEntryToCategory(ids[0], categoryId);
        else await bulkLinkEntriesToCategory(ids, categoryId, true);
        await refresh();
      });
    },
    [refresh, withPending],
  );

  const unfileEntries = useCallback(
    async (ids: number[], categoryId: number) => {
      if (!ids.length) return false;
      return withPending(ids, async () => {
        if (ids.length === 1) await removeEntryFromCategory(ids[0], categoryId);
        else await bulkLinkEntriesToCategory(ids, categoryId, false);
        await refresh();
      });
    },
    [refresh, withPending],
  );

  const fileIntoNewCategory = useCallback(
    async (ids: number[], name: string) => {
      const trimmed = name.trim();
      if (!trimmed) return false;
      let categoryId = categories.find(category => category.name === trimmed)?.id;
      if (categoryId === undefined) {
        const created = await attempt(async () => {
          categoryId = (await createCategory(trimmed)).id;
          await loadMeta();
        });
        if (!created || categoryId === undefined) return false;
      }
      return ids.length ? fileEntries(ids, categoryId) : true;
    },
    [attempt, categories, fileEntries, loadMeta],
  );

  const addCategory = useCallback(
    async (name: string) => {
      const trimmed = name.trim();
      if (!trimmed) return false;
      return attempt(async () => {
        await createCategory(trimmed);
        await loadMeta();
      });
    },
    [attempt, loadMeta],
  );

  const renameExistingCategory = useCallback(
    async (id: number, name: string) => {
      const trimmed = name.trim();
      if (!trimmed) return false;
      return attempt(async () => {
        await renameCategory(id, trimmed);
        await refresh();
      });
    },
    [attempt, refresh],
  );

  const removeCategory = useCallback(
    async (id: number) => {
      return attempt(async () => {
        await deleteCategory(id);
        // Deleting the category being viewed would otherwise leave the list
        // filtered by an id the server no longer knows.
        setScopeState(prev =>
          prev.kind === "category" && prev.categoryId === id ? DEFAULT_SCOPE : prev,
        );
        await refresh();
      });
    },
    [attempt, refresh],
  );

  return useMemo(
    () => ({
      page,
      setPage,
      items,
      total,
      categories,
      stats,
      materials,
      scope,
      reviewFilters,
      sort,
      searchInput,
      listQuery,
      loading,
      refreshing: refreshing || searchInput.trim() !== search,
      error,
      pendingIds,
      selectedIds,
      setScope,
      setReviewFilters,
      setSort,
      setSearchInput,
      refresh,
      toggleSelected,
      selectAll,
      clearSelection,
      toggleBookmark,
      toggleResolved,
      removeEntry,
      fileEntries,
      unfileEntries,
      fileIntoNewCategory,
      addCategory,
      renameExistingCategory,
      removeCategory,
    }),
    [
      page,
      setPage,
      items,
      total,
      categories,
      stats,
      materials,
      scope,
      reviewFilters,
      sort,
      searchInput,
      search,
      listQuery,
      loading,
      refreshing,
      error,
      pendingIds,
      selectedIds,
      setScope,
      setReviewFilters,
      refresh,
      toggleSelected,
      selectAll,
      clearSelection,
      toggleBookmark,
      toggleResolved,
      removeEntry,
      fileEntries,
      unfileEntries,
      fileIntoNewCategory,
      addCategory,
      renameExistingCategory,
      removeCategory,
    ],
  );
}
