"use client";

import { pageActionClass, pageGridClass } from '@/components/layout/FeaturePage'
import Tooltip from "@/shared/ui/Tooltip";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Cpu, Loader2, Plug, Plus, Trash2, X, Bot } from "lucide-react";

import { agentGlyph, agentKindLabel } from "@/components/agents/agent-icons";
import SpaceSectionHeader from "@/components/space/SpaceSectionHeader";
import {
  connectSubagent,
  detectSubagents,
  disconnectSubagent,
  listSubagentConnections,
  type SubagentBackendInfo,
  type SubagentConnection,
} from "@/lib/subagents-api";

/** Live local and remote agents, separate from imported histories. */

const REMOTE_HERMES_KIND = "hermes_remote";

type Lang = { zh: string; en: string };

const backendLabel = agentKindLabel;

export default function ConnectedAgents() {
  const { t } = useTranslation();
  const tr = useCallback((l: Lang) => t(l.en), [t]);

  const [backends, setBackends] = useState<SubagentBackendInfo[]>([]);
  const [connections, setConnections] = useState<SubagentConnection[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadErrors, setLoadErrors] = useState({
    detection: false,
    connections: false,
  });
  const [disconnectError, setDisconnectError] = useState(false);
  const loadSequence = useRef(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [busyName, setBusyName] = useState<string | null>(null);

  const load = useCallback(async () => {
    const request = ++loadSequence.current;
    setLoading(true);
    setModalOpen(false);
    const [detected, conns] = await Promise.allSettled([
      detectSubagents(),
      listSubagentConnections(),
    ]);
    if (request !== loadSequence.current) return;
    // Runtime detection and persisted connections are independent responses.
    // A failed probe cannot erase an existing connection or prove it offline.
    setBackends(detected.status === "fulfilled" ? detected.value : []);
    setConnections(conns.status === "fulfilled" ? conns.value : []);
    setLoadErrors({
      detection: detected.status === "rejected",
      connections: conns.status === "rejected",
    });
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
    return () => {
      loadSequence.current += 1;
    };
  }, [load]);

  const available = useMemo(
    () => backends.filter((b) => b.available),
    [backends],
  );
  const canConnect = !loading && !loadErrors.connections && available.length > 0;

  const handleDisconnect = useCallback(
    async (name: string) => {
      if (busyName !== null) return;
      if (
        !window.confirm(
          t(
            "Disconnect “{{name}}”? This only removes the connection; your local agent is untouched.",
            { name },
          ),
        )
      )
        return;
      setBusyName(name);
      setModalOpen(false);
      setDisconnectError(false);
      try {
        await disconnectSubagent(name);
        await load();
      } catch {
        setDisconnectError(true);
      } finally {
        setBusyName(null);
      }
    },
    [busyName, load, t],
  );

  return (
    <section className="space-y-4">
      <SpaceSectionHeader
        icon={Bot}
        title={tr({ zh: "连接的智能体", en: "Connected agents" })}
        description={tr({
          zh: "把本机智能体或已配置的远程 Hermes 网关接进来，在对话中选中后直接向它提问——运行过程会实时展示。",
          en: "Bring in a supported local agent or a configured remote Hermes gateway. Select it in chat to consult it directly and see its run live.",
        })}
        action={
          canConnect ? (
            <button
              type="button"
              onClick={() => setModalOpen(true)}
              disabled={busyName !== null}
              className={pageActionClass()}
            >
              <Plus className="h-3.5 w-3.5" />
              {tr({ zh: "连接智能体", en: "Connect agent" })}
            </button>
          ) : null
        }
      />

      {!loading && (loadErrors.detection || loadErrors.connections) && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-2 rounded-xl border border-[var(--border)] px-4 py-3 text-[12.5px] text-[var(--muted-foreground)]"
        >
          {t("Could not load the list")}
          <button
            type="button"
            className="font-medium underline"
            onClick={() => void load()}
          >
            {t("Retry")}
          </button>
        </div>
      )}
      {disconnectError && (
        <p role="alert" className="text-[12.5px] text-red-600">{t("Action failed")}</p>
      )}
      {loading ? (
        <div className="flex items-center gap-2 px-1 text-[12px] text-[var(--muted-foreground)]">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          {tr({ zh: "检测可用智能体…", en: "Detecting available agents…" })}
        </div>
      ) : loadErrors.connections || (connections.length === 0 && loadErrors.detection) ? null : connections.length === 0 && !canConnect ? (
        <div className="rounded-xl border border-dashed border-[var(--border)] bg-[var(--card)]/40 px-4 py-5 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
          {tr({
            zh: "未检测到可用的本机智能体或已配置的远程 Hermes 网关。安装并登录受支持的 CLI 或配置远程网关，即可连接。",
            en: "No supported local agent or configured remote Hermes gateway is available. Set up a local CLI or configure the gateway to connect one.",
          })}
        </div>
      ) : connections.length === 0 ? (
        <div className="rounded-xl border border-dashed border-[var(--border)] bg-[var(--card)]/40 px-4 py-5 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
          {tr({
            zh: "尚未连接任何智能体。点击「连接智能体」接入本机智能体或远程 Hermes 网关。",
            en: "No agents connected yet. Click “Connect agent” to add a local agent or remote Hermes gateway.",
          })}
        </div>
      ) : (
        <div className={pageGridClass(2)}>
          {connections.map((conn) => {
            const Glyph = agentGlyph(conn.agent_kind);
            const status = loadErrors.detection
              ? t("Unknown")
              : available.some((backend) => backend.kind === conn.agent_kind)
                ? null
                : t("Unavailable");
            return (
              <div
                key={conn.name}
                className="group flex items-center gap-3 rounded-2xl border border-[var(--border)] bg-[var(--card)] px-4 py-3"
              >
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[var(--border)]/60 bg-[var(--background)] text-[var(--foreground)]">
                    {Glyph ? (
                      <Glyph size={20} />
                    ) : (
                      <Cpu size={18} strokeWidth={1.6} />
                    )}
                  </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <div className="min-w-0 truncate text-[13.5px] font-semibold tracking-tight text-[var(--foreground)]">
                      {conn.name}
                    </div>
                    {status && (
                      <span className="text-[11px] font-medium text-[var(--muted-foreground)]">
                        {status}
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 truncate text-[11.5px] text-[var(--muted-foreground)]">
                    {backendLabel(conn.agent_kind)}
                    {conn.cwd ? ` · ${conn.cwd}` : ""}
                  </div>
                </div>
                <Tooltip label={tr({ zh: "断开", en: "Disconnect" })} side="top">
                  <button
                    type="button"
                    onClick={() => void handleDisconnect(conn.name)}
                    disabled={busyName !== null}
                    aria-label={tr({ zh: "断开", en: "Disconnect" })}
                    className="rounded-lg border border-[var(--border)]/50 p-2 text-[var(--muted-foreground)] transition-colors hover:border-red-300 hover:text-red-600 disabled:opacity-50 dark:hover:border-red-900 dark:hover:text-red-400"
                  >
                    {busyName === conn.name ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Trash2 className="h-3.5 w-3.5" />
                    )}
                  </button>
                </Tooltip>
              </div>
            );
          })}
        </div>
      )}

      {modalOpen && canConnect && (
        <ConnectModal
          backends={available}
          existingNames={connections.map((c) => c.name)}
          tr={tr}
          onClose={() => setModalOpen(false)}
          onConnected={() => {
            setModalOpen(false);
            void load();
          }}
        />
      )}
    </section>
  );
}

function ConnectModal({
  backends,
  existingNames,
  tr,
  onClose,
  onConnected,
}: {
  backends: SubagentBackendInfo[];
  existingNames: string[];
  tr: (l: Lang) => string;
  onClose: () => void;
  onConnected: () => void;
}) {
  const options = useMemo(
    () => backends.map((b) => ({ kind: b.kind, label: b.display_name })),
    [backends],
  );

  const [kind, setKind] = useState(options[0]?.kind ?? "");
  const [name, setName] = useState("");
  const [cwd, setCwd] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const isRemote = kind === REMOTE_HERMES_KIND;
  const selectedAvailable = options.some((option) => option.kind === kind);

  const submit = useCallback(async () => {
    if (!selectedAvailable) return;
    const trimmed = name.trim();
    if (!trimmed) {
      setError(tr({ zh: "请填写名称。", en: "Please enter a name." }));
      return;
    }
    if (existingNames.includes(trimmed)) {
      setError(
        tr({
          zh: "已存在同名连接。",
          en: "A connection with this name already exists.",
        }),
      );
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      await connectSubagent(
        isRemote
            ? { name: trimmed, agent_kind: kind }
            : { name: trimmed, agent_kind: kind, cwd: cwd.trim() },
      );
      onConnected();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }, [name, kind, cwd, isRemote, selectedAvailable, existingNames, onConnected, tr]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 className="font-serif text-[16px] font-semibold tracking-tight text-[var(--foreground)]">
            {tr({ zh: "连接智能体", en: "Connect an agent" })}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
            aria-label={tr({ zh: "关闭", en: "Close" })}
          >
            <X size={16} />
          </button>
        </div>

        <div className="space-y-3.5">
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[var(--foreground)]">
              {tr({ zh: "智能体", en: "Agent" })}
            </label>
            {/* Two per row; the detected backend list is registry-driven. */}
            <div className="grid grid-cols-2 gap-2">
              {options.map((opt) => {
                const Glyph = agentGlyph(opt.kind);
                return (
                  <button
                    key={opt.kind}
                    type="button"
                    onClick={() => setKind(opt.kind)}
                    className={`flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-[12.5px] font-medium transition-colors ${
                      kind === opt.kind
                        ? "border-[var(--primary)] bg-[var(--primary)]/[0.07] text-[var(--foreground)]"
                        : "border-[var(--border)] text-[var(--muted-foreground)] hover:border-[var(--border)] hover:text-[var(--foreground)]"
                    }`}
                  >
                    {Glyph ? <Glyph size={15} /> : null}
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>


          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[var(--foreground)]">
              {tr({ zh: "名称", en: "Name" })}
            </label>
            <input
              autoFocus
              value={name}
              onChange={(e) => {
                setName(e.target.value);
              }}
              placeholder={tr({
                zh: "例如：我的代码助手",
                en: "e.g. My coding agent",
              })}
              className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[13px] text-[var(--foreground)] outline-none focus:border-[var(--ring)]"
            />
          </div>

          {!isRemote && (
            <div>
              <label className="mb-1.5 block text-[12px] font-medium text-[var(--foreground)]">
                {tr({
                  zh: "工作目录（可选）",
                  en: "Working directory (optional)",
                })}
              </label>
              <input
                value={cwd}
                onChange={(e) => setCwd(e.target.value)}
                placeholder={tr({
                  zh: "例如：/Users/you/project —— 智能体将在此目录运行",
                  en: "e.g. /Users/you/project — the agent runs here",
                })}
                className="w-full rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2 font-mono text-[12px] text-[var(--foreground)] outline-none focus:border-[var(--ring)]"
              />
              <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--muted-foreground)]">
                {tr({
                  zh: "留空则智能体在本对话的固定目录运行，文件会跨轮保留并出现在对话中。",
                  en: "Leave empty and the agent runs in a stable folder for this chat, so its files persist across turns and appear in the chat.",
                })}
              </p>
            </div>
          )}

          {error && (
            <p className="text-[12px] text-red-600 dark:text-red-400">
              {error}
            </p>
          )}
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-3 py-1.5 text-[12.5px] font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
          >
            {tr({ zh: "取消", en: "Cancel" })}
          </button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={submitting || !selectedAvailable}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--foreground)] px-3.5 py-1.5 text-[12.5px] font-medium text-[var(--background)] shadow-sm transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Plug className="h-3.5 w-3.5" />
            )}
            {tr({ zh: "连接", en: "Connect" })}
          </button>
        </div>
      </div>
    </div>
  );
}
