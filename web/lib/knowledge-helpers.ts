import type { TFunction } from "i18next";

export interface KnowledgeUploadPolicy {
  extensions: string[];
  accept: string;
  max_file_size_bytes: number;
  allow_any_extension?: boolean;
  /** Containers expanded by the server on create and append. */
  archive_extensions?: string[];
  /** A loaded parser policy and the chosen provider share no document formats. */
  noCompatibleFormats?: boolean;
}

export const DEFAULT_UPLOAD_POLICY: KnowledgeUploadPolicy = {
  extensions: [],
  accept: "",
  max_file_size_bytes: 200 * 1024 * 1024,
  allow_any_extension: false,
};

const PAGEINDEX_UPLOAD_EXTENSIONS: Record<string, string[]> = {
  pageindex: [
    ".pdf",
    ".md",
    ".markdown",
    ".txt",
    ".docx",
    ".doc",
    ".pptx",
    ".ppt",
    ".xlsx",
    ".xls",
    ".csv",
  ],
  "pageindex-oss": [".pdf"],
};

function withArchiveUploads(
  policy: KnowledgeUploadPolicy,
): KnowledgeUploadPolicy {
  const archives = (policy.archive_extensions ?? []).filter(
    (ext) => !policy.extensions.includes(ext),
  );
  if (policy.allow_any_extension || archives.length === 0) return policy;
  return {
    ...policy,
    extensions: [...policy.extensions, ...archives],
    accept: [policy.accept, ...archives].filter(Boolean).join(","),
  };
}

export function uploadPolicyForProvider(
  policy: KnowledgeUploadPolicy,
  provider?: string,
): KnowledgeUploadPolicy {
  const formats = PAGEINDEX_UPLOAD_EXTENSIONS[provider || ""];
  if (!formats) return withArchiveUploads(policy);

  const extensions =
    policy.allow_any_extension || !policy.extensions.length
      ? formats
      : formats.filter((ext) => policy.extensions.includes(ext));
  if (!extensions.length) {
    return { ...policy, extensions, accept: "", noCompatibleFormats: true };
  }
  return withArchiveUploads({
    ...policy,
    extensions,
    accept: extensions.join(","),
    allow_any_extension: false,
  });
}

export interface ProgressInfo {
  results?: { source_id: string; source: string; ok: boolean; error?: string }[];
  task_id?: string;
  stage?: string;
  /** Rendered English. Prefer `progressMessage()`, which translates. */
  message?: string;
  /** English `{{name}}` template the backend formatted `message` from. */
  message_key?: string;
  message_params?: Record<string, string | number>;
  current?: number;
  total?: number;
  percent?: number;
  progress_percent?: number;
  indexed_count?: number;
  index_changed?: boolean;
  index_action?: string;
  error?: string;
  error_code?: string;
  retryable?: boolean;
}

/**
 * The progress line to show, translated when the backend named its template.
 *
 * Indexing runs detached from any request, so the backend has no viewer
 * language and sends the English template plus its values; `t()` is where the
 * language is actually known. Falls back to the rendered English for progress
 * emitted before a producer was converted.
 */
export function progressMessage(
  progress: Pick<ProgressInfo, "message" | "message_key" | "message_params">,
  t: (key: string, options?: Record<string, unknown>) => string,
): string | undefined {
  if (!progress.message_key) return progress.message;
  return t(progress.message_key, progress.message_params ?? {});
}

export interface KnowledgeIndexFailure {
  code?: string;
  message?: string;
  retryable?: boolean;
  requiresModelChange: boolean;
  settingsHref?: string;
}

export interface IndexVersion {
  version?: string;
  signature?: string;
  provider?: string;
  state?: string;
  model?: string;
  dimension?: number;
  binding?: string;
  created_at?: string;
  ready?: boolean;
  legacy?: boolean;
  failure_summary?: string;
  indexing_policy?: LightRagIndexingPolicy;
  embedding_model?: string;
  embedding_dim?: number;
}

export interface LightRagIndexingPolicy {
  schema_version?: number;
  extract?: LightRagIndexingPolicy;
  vlm?: { mode: "disabled" | "enabled"; snapshot?: LightRagIndexingPolicy };
  policy: "pending_pinned" | "pinned" | "legacy_unpinned" | string;
  selection?: {
    profile_id: string;
    model_id: string;
    reasoning_effort?: string;
  };
  descriptor?: {
    model?: string;
    binding?: string;
    provider_mode?: string;
    reasoning_effort?: string | null;
  };
  fingerprint?: string | null;
  vision_available?: boolean;
  vlm_used?: boolean;
}

export type LightRagVersionDisplayState =
  "published" | "building" | "failed" | "legacy" | "inactive";

export function currentLightRagBuildCandidate(
  versions: IndexVersion[],
  rebuildActive: boolean,
): IndexVersion | undefined {
  if (!rebuildActive) return undefined;
  return versions.find((version) => version.ready !== true);
}

export function lightRagVersionDisplayState(
  version: IndexVersion,
  options: {
    published: boolean;
    rebuildActive: boolean;
    kbError: boolean;
    legacy: boolean;
  },
): LightRagVersionDisplayState {
  if (options.published) return "published";
  if (options.legacy || version.legacy) return "legacy";
  if (version.ready) return "inactive";
  if (options.rebuildActive) return "building";
  if (options.kbError || version.failure_summary) return "failed";
  return "inactive";
}

export interface KnowledgeBase {
  id?: string;
  name: string;
  is_default?: boolean;
  status?: string;
  path?: string;
  metadata?: {
    description?: string;
    created_at?: string;
    last_updated?: string;
    last_indexed_at?: string;
    last_indexed_count?: number;
    last_indexed_action?: string;
    rag_provider?: string;
    needs_reindex?: boolean;
    embedding_model?: string;
    embedding_selection?: { profile_id: string; model_id: string };
    embedding_status?: "ready" | "missing" | "changed" | "unconfigured" | "legacy";
    embedding_dim?: number;
    indexed_version?: string;
    embedding_mismatch?: boolean;
    indexed_embedding_model?: string;
    indexed_embedding_dim?: number;
    current_embedding_model?: string;
    current_embedding_dim?: number;
    /** Connected-source kind (e.g. "obsidian", "subagent"); absent for ordinary indexed KBs. */
    type?: string;
    /** Absolute path of a connected Obsidian vault (when type === "obsidian"). */
    vault_path?: string;
    /** SQLite store of a connected MarginNote 4 library (when type === "marginnote4"). */
    db_path?: string;
    /** Connected Kiwix archive; article bytes remain on the configured server. */
    server_url?: string;
    zim_name?: string;
    zim_title?: string;
    /** Backend of a connected subagent (when type === "subagent"): "claude_code" | "codex" | "antigravity" | "kimi" | "mcode" | "opencode" | "mimo" | "hermes" | "openclaw" | "deepseek_harness" | "partner". */
    agent_kind?: string;
    /** Bound partner id when agent_kind === "partner". */
    partner_id?: string;
    indexing_policy?: LightRagIndexingPolicy;
    indexing_model_unavailable?: boolean;
  };
  progress?: ProgressInfo;
  statistics?: {
    raw_documents?: number;
    images?: number;
    content_lists?: number;
    rag_provider?: string;
    rag_initialized?: boolean;
    needs_reindex?: boolean;
    status?: string;
    progress?: ProgressInfo;
    index_versions?: IndexVersion[];
    active_signature?: string | null;
    active_match?: boolean;
  };
  source?: "admin" | "user";
  assigned?: boolean;
  read_only?: boolean;
  provenance_label?: string;
  available?: boolean;
}

export type ProviderConnectionStatus =
  "ready" | "needs_key" | "needs_setup" | "unavailable";

export const providerUsesEmbeddingMetadata = (provider?: string): boolean =>
  provider !== "pageindex" && provider !== "pageindex-oss";

// Older indexes can record zero when the embedding width was not specified.
export const hasEmbeddingDimension = (value?: number): boolean =>
  typeof value === "number" && Number.isInteger(value) && value > 0;

export function kbEmbeddingLabel(kb: KnowledgeBase, t: TFunction): string {
  const { embedding_model: model, embedding_dim: dimension } = kb.metadata ?? {};
  if (!model) return t("Default embedding");
  return hasEmbeddingDimension(dimension) ? `${model} · ${dimension}${t("d")}` : model;
}

export const providerConnectionStatus = (provider: {
  id: string;
  configured?: boolean;
  requires_api_key?: boolean;
  setup_required?: boolean;
}): ProviderConnectionStatus => {
  if (provider.setup_required) return "needs_setup";
  if (provider.requires_api_key && provider.configured === false)
    return "needs_key";
  if (provider.configured === false) return "unavailable";
  return "ready";
};

export interface ValidatedSelectionFile {
  id: string;
  file: File;
  extension: string;
  sizeLabel: string;
  valid: boolean;
  error: string | null;
}

export interface ValidatedFileSelection {
  items: ValidatedSelectionFile[];
  validFiles: File[];
  invalidFiles: ValidatedSelectionFile[];
  totalBytes: number;
}

export const formatFileSize = (bytes: number): string => {
  if (bytes >= 1024 * 1024 * 1024)
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
};

export const getFileExtension = (
  filename: string,
  allowedExtensions: Iterable<string> = [],
): string => {
  const lowerName = filename.toLowerCase();
  const matches = Array.from(allowedExtensions, (extension) =>
    extension.toLowerCase(),
  ).filter((extension) => lowerName.endsWith(extension));
  if (matches.length > 0) {
    return matches.reduce((longest, extension) =>
      extension.length > longest.length ? extension : longest,
    );
  }
  const index = filename.lastIndexOf(".");
  return index >= 0 ? filename.slice(index).toLowerCase() : "";
};

export const selectionFileId = (file: File): string =>
  `${file.name}:${file.size}:${file.lastModified}`;

export const mergeSelectedFiles = (
  existing: File[],
  incoming: File[],
): File[] => {
  const merged = new Map<string, File>();
  [...existing, ...incoming].forEach((file) => {
    merged.set(selectionFileId(file), file);
  });
  return Array.from(merged.values());
};

const parseKnowledgeTimestamp = (value?: string): Date | null => {
  if (!value) return null;
  const normalized = value.includes("T") ? value : value.replace(" ", "T");
  const parsed = new Date(normalized);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
};

export const formatKnowledgeTimestamp = (value?: string): string | null => {
  const parsed = parseKnowledgeTimestamp(value);
  return parsed ? parsed.toLocaleString() : value || null;
};

export const MARGINNOTE4_KB_TYPE = "marginnote4";

/**
 * A connected subagent (partner or local CLI), reachable live via
 * `consult_subagent`. It owns no documents and nothing to retrieve, so any
 * picker that feeds static context into a generation step (Mastery topic
 * sources, Book sources) must exclude it — unlike the chat composer's
 * "attach knowledge" picker, where surfacing it is the point.
 */
export const SUBAGENT_KB_TYPE = "subagent";

export const isSubagentKb = (kb: KnowledgeBase): boolean =>
  kb.metadata?.type === SUBAGENT_KB_TYPE;

/**
 * A connected MarginNote 4 library.
 *
 * It owns no documents and no index: the Add-on pushes objects into its own
 * store and the MarginNote tools read them, so the file, add-documents and
 * index-version surfaces have nothing to act on.
 */
export const isMarginNoteKb = (kb: KnowledgeBase): boolean =>
  kb.metadata?.type === MARGINNOTE4_KB_TYPE;

export const KB_DETAIL_SECTIONS = [
  "files",
  "add",
  "folders",
  "github",
  "web",
  "zotero",
  "versions",
  "devices",
  "kiwix",
  "settings",
] as const;

export type KbDetailSection = (typeof KB_DETAIL_SECTIONS)[number];

/**
 * The detail sections a KB has something to show in.
 *
 * A MarginNote library owns no raw files and builds no index, so files /
 * add-documents / index-versions would all render empty against it; what it
 * does have is the devices that feed it. Every other KB has the reverse.
 */
export const kbDetailSections = (kb: KnowledgeBase): KbDetailSection[] =>
  isMarginNoteKb(kb)
    ? ["devices", "settings"]
    : kb.metadata?.type === "mcp" ? ["settings"]
    : kb.metadata?.type === "kiwix"
      ? ["kiwix", "settings"]
    : KB_DETAIL_SECTIONS.filter(
        (section) => section !== "devices" && section !== "kiwix" && (section !== "folders" || !kb.metadata?.type),
      );

/** Local source folders belong to ordinary, DeepTutor-managed indexed KBs. */
export const kbSupportsLinkedFolders = (kb: KnowledgeBase): boolean =>
  !isMarginNoteKb(kb) && !kb.metadata?.type;

/** The retrieval engine a KB is bound to. Connected vaults badge by source. */
export const kbProvider = (kb: KnowledgeBase): string => {
  if (kb.metadata?.type === "obsidian") return "obsidian";
  if (isMarginNoteKb(kb)) return MARGINNOTE4_KB_TYPE;
  if (kb.metadata?.type === "kiwix") return "kiwix";
  return (
    (kb.statistics?.rag_provider as string | undefined) ||
    (kb.metadata?.rag_provider as string | undefined) ||
    "llamaindex"
  );
};

/** Source-document count for a KB, or null when unknown. */
export const kbDocCount = (kb: KnowledgeBase): number | null => {
  if (kb.metadata?.type === "kiwix" || kb.metadata?.type === "mcp") return null;
  const raw = kb.statistics?.raw_documents;
  if (typeof raw === "number") return raw;
  const indexed = kb.metadata?.last_indexed_count;
  return typeof indexed === "number" ? indexed : null;
};

export const resolveKbStatus = (kb: KnowledgeBase): string =>
  kb.status ?? kb.statistics?.status ?? "unknown";

export const resolveKnowledgeIndexFailure = (
  kb: KnowledgeBase,
): KnowledgeIndexFailure | null => {
  if (resolveKbStatus(kb) !== "error") return null;

  const progress = kb.progress;
  const storedProgress = kb.statistics?.progress;
  const code =
    progress?.error_code?.trim() ||
    storedProgress?.error_code?.trim() ||
    undefined;
  const message =
    progress?.error?.trim() ||
    storedProgress?.error?.trim() ||
    progress?.message?.trim() ||
    storedProgress?.message?.trim() ||
    undefined;

  const embeddingConfigurationCodes = new Set([
    "graphrag_embedding_authentication_failed",
    "graphrag_embedding_dimension_mismatch",
    "graphrag_embedding_endpoint_failed",
    "graphrag_embedding_incompatible",
    "graphrag_embedding_provider_unsupported",
  ]);
  const completionConfigurationCodes = new Set([
    "graphrag_model_incompatible",
    "indexing_model_unavailable",
    "reindex_required",
    "graphrag_provider_unsupported",
    "graphrag_model_authentication_failed",
    "graphrag_model_endpoint_failed",
  ]);
  const requiresEmbeddingChange = embeddingConfigurationCodes.has(code ?? "");
  const requiresCompletionChange = completionConfigurationCodes.has(code ?? "");

  return {
    code,
    message,
    retryable: progress?.retryable ?? storedProgress?.retryable,
    requiresModelChange: requiresEmbeddingChange || requiresCompletionChange,
    settingsHref: requiresEmbeddingChange
      ? "/settings#embedding"
      : requiresCompletionChange
        ? "/settings#models"
        : undefined,
  };
};

export const taskFailureMessage = (payload: {
  detail?: string;
  details?: string;
}): string => payload.detail?.trim() || "Task failed";

export const kbNeedsReindex = (kb: KnowledgeBase): boolean =>
  Boolean(kb.statistics?.needs_reindex) ||
  resolveKbStatus(kb) === "needs_reindex";

export const kbRequiresLightRagRebuildBeforeAppend = (
  kb: KnowledgeBase,
): boolean =>
  kbProvider(kb) === "lightrag" &&
  (kb.metadata?.indexing_policy?.policy === "legacy_unpinned" ||
    Boolean(kb.metadata?.embedding_mismatch));

export const kbIsUploadable = (kb: KnowledgeBase): boolean =>
  kb.metadata?.type !== "mcp" &&
  resolveKbStatus(kb) === "ready" &&
  !kbEmbeddingUnavailable(kb) &&
  !kbNeedsReindex(kb) &&
  !kb.metadata?.indexing_model_unavailable &&
  !kbRequiresLightRagRebuildBeforeAppend(kb);

export const kbCanUploadDocuments = (
  kb: KnowledgeBase,
  indexingActive: boolean,
): boolean =>
  kbIsUploadable(kb) ||
  (kb.metadata?.type !== "mcp" &&
    resolveKbStatus(kb) === "error" &&
    !kbEmbeddingUnavailable(kb) &&
    !indexingActive &&
    !kb.metadata?.indexing_model_unavailable &&
    !kbRequiresLightRagRebuildBeforeAppend(kb));

export const kbCanReindex = (kb: KnowledgeBase): boolean => {
  if (kb.read_only || kb.metadata?.type === "mcp") return false;
  const status = resolveKbStatus(kb);
  const hasSourceFiles =
    typeof kb.statistics?.raw_documents === "number"
      ? kb.statistics.raw_documents > 0
      : true;
  if (!hasSourceFiles) return false;
  if (status === "error") return true;
  if (["llamaindex", "lightrag", "graphrag"].includes(kbProvider(kb))) return !kbHasLiveProgress(kb);
  return (
    Boolean(kb.statistics?.needs_reindex) ||
    kb.statistics?.active_match === false
  );
};

export const kbEmbeddingUnavailable = (kb: KnowledgeBase): boolean =>
  ["missing", "changed", "unconfigured"].includes(kb.metadata?.embedding_status || "");

const LIVE_PROGRESS_STAGES = new Set([
  "initializing",
  "starting",
  "processing_documents",
  "processing_file",
]);

export const kbHasLiveProgress = (kb: KnowledgeBase): boolean => {
  const status = resolveKbStatus(kb);
  if (status === "ready" || status === "error" || status === "needs_reindex") {
    return false;
  }
  const stage = kb.progress?.stage;
  if (!stage) return false;
  if (stage === "completed" || stage === "error") return false;
  return LIVE_PROGRESS_STAGES.has(stage);
};

export const resolveProgressPercent = (progress?: ProgressInfo): number => {
  const directPercent = progress?.progress_percent ?? progress?.percent;
  if (typeof directPercent === "number") return directPercent;

  const current = progress?.current ?? 0;
  const total = progress?.total ?? 0;
  if (!current || !total) return 0;
  return Math.round((current / total) * 100);
};

export function validateFiles(
  files: File[],
  uploadPolicy: KnowledgeUploadPolicy,
  t: TFunction,
): ValidatedFileSelection {
  const allowedExtensions = new Set(
    uploadPolicy.extensions.map((ext) => ext.toLowerCase()),
  );

  const items = files.map((file) => {
    const extension = getFileExtension(file.name, allowedExtensions);
    let error: string | null = null;

    if (
      uploadPolicy.noCompatibleFormats ||
      (!uploadPolicy.allow_any_extension &&
        allowedExtensions.size > 0 &&
        !allowedExtensions.has(extension))
    ) {
      error = t("Unsupported file type");
    } else if (file.size > uploadPolicy.max_file_size_bytes) {
      error = t("This file exceeds the maximum size of {{size}}.", {
        size: formatFileSize(uploadPolicy.max_file_size_bytes),
      });
    }

    return {
      id: selectionFileId(file),
      file,
      extension: extension || t("No extension"),
      sizeLabel: formatFileSize(file.size),
      valid: !error,
      error,
    };
  });

  return {
    items,
    validFiles: items.filter((item) => item.valid).map((item) => item.file),
    invalidFiles: items.filter((item) => !item.valid),
    totalBytes: files.reduce((total, file) => total + file.size, 0),
  };
}

/** Resource identity is distinct from its display name across workspace catalogs. */
export function knowledgeBaseRef(kb: { id?: string; name: string; assigned?: boolean }): string {
  return kb.assigned && kb.id ? kb.id : kb.id?.startsWith('account:kb:') || kb.id?.startsWith('workspace:') ? kb.id : kb.name;
}

/**
 * The base a saved reference denotes, independent of the spelling that saved
 * it: `name`, `user:kb:name`, `admin:kb:name` and `account:kb:name` are the
 * same account-level base; `workspace:<id>:kb:name` keeps its workspace.
 *
 * A mastery topic stores its sources as `account:kb:<name>`, while the
 * composer's library lists a user's own base as `user:kb:<name>` (and
 * `knowledgeBaseRef` reduces that to the bare name for legacy callers).
 * Comparing those strings directly made a selected base render as though
 * nothing was selected. This identity is only used for matching; the saved
 * reference keeps its original spelling so access resolution is unchanged.
 */
export function knowledgeBaseIdentity(ref?: string): string {
  const value = String(ref || '').trim();
  if (!value) return '';
  const marker = ':kb:';
  const index = value.lastIndexOf(marker);
  if (index >= 0) {
    const prefix = value.slice(0, index);
    const name = value.slice(index + marker.length);
    return prefix.startsWith('workspace:') ? `${prefix}:kb:${name}` : `account:kb:${name}`;
  }
  return `account:kb:${value}`;
}

/** Do two saved references name the same knowledge base? */
export function sameKnowledgeBase(a?: string, b?: string): boolean {
  return knowledgeBaseIdentity(a) === knowledgeBaseIdentity(b);
}

/** Every spelling a reference may be compared against in a Set/Map lookup. */
export function knowledgeBaseRefKeys(ref?: string): string[] {
  const value = String(ref || '').trim();
  const identity = knowledgeBaseIdentity(value);
  return value && value !== identity ? [value, identity] : [value];
}

/**
 * Set membership by knowledge-base identity on both sides.
 *
 * A library entry may be keyed as `Math`/`account:kb:Math` while a restored
 * selection is saved as `user:kb:Math`; comparing raw strings drops it.
 */
export function knowledgeBaseSetHas(
  keys: ReadonlySet<string>,
  ref?: string,
): boolean {
  const target = knowledgeBaseIdentity(ref);
  if (!target) return false;
  for (const key of keys) {
    if (knowledgeBaseIdentity(key) === target) return true;
  }
  return false;
}

/** Map lookup by knowledge-base identity on both sides. */
export function knowledgeBaseMapGet<T>(
  values: Record<string, T> | undefined,
  ref?: string,
): T | undefined {
  if (!values) return undefined;
  const target = knowledgeBaseIdentity(ref);
  if (!target) return undefined;
  for (const [key, value] of Object.entries(values)) {
    if (knowledgeBaseIdentity(key) === target) return value;
  }
  return undefined;
}

/**
 * Connected agents the chat can consult (partners excluded), as the composer
 * shows them (`name`) and as the knowledge-base selection must store them
 * (`ref`). Inside a workspace an agent lives in the account library, so its
 * ref is `account:kb:<name>` rather than the bare name.
 */
export function connectedAgents(
  kbs: {
    id?: string;
    name: string;
    assigned?: boolean;
    metadata?: { type?: string; agent_kind?: string };
  }[],
): { name: string; kind?: string; ref: string }[] {
  return kbs
    .filter((kb) => kb.metadata?.type === SUBAGENT_KB_TYPE && kb.metadata?.agent_kind !== 'partner')
    .map((kb) => ({ name: kb.name, kind: kb.metadata?.agent_kind, ref: knowledgeBaseRef(kb) }));
}
