"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, Plug, Plus, Wand2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { SPACE_MCP_SURFACE, loadMcpSurface } from "@/components/mcp/surface";
import { mcpRowStatus, type McpServerStatus, type McpStoreState } from "@/lib/mcp-api";
import type { WorkspaceResourceOption } from "@/lib/workspaces-api";
import { TrayFoot, TrayList, TrayOption, TrayReuse, TraySearch } from "./ComposerTrayMenu";
import { ConnectorHubIcon, SkillDeckIcon } from "./ComposerIcons";

/*
 * Skills and connectors are both narrowing, never granting: the first row of
 * each list is "everything this workspace allows", and picking some limits
 * the conversation to those. What is picked shows at the start of the message.
 */

const STATUS_DOT: Record<McpServerStatus, string> = {
  connected: "bg-emerald-500",
  connecting: "bg-amber-400",
  error: "bg-red-500",
  needs_auth: "bg-amber-400",
  disabled: "bg-[var(--border)]",
};

const STATUS_LABEL: Record<McpServerStatus, string> = {
  connected: "Connected",
  connecting: "Connecting",
  error: "Error",
  needs_auth: "Needs authorization",
  disabled: "Disabled",
};

/** Long lists get a search box; short ones are faster to scan. */
const SEARCH_FROM = 7;

interface Connector {
  option: WorkspaceResourceOption;
  status: McpServerStatus;
  tools: number;
  error: string;
}

/** Each catalog server's live state, read from the account's MCP store. */
function useConnectors(options: WorkspaceResourceOption[]): Connector[] {
  const [state, setState] = useState<McpStoreState | null>(null);
  useEffect(() => {
    let alive = true;
    void loadMcpSurface(SPACE_MCP_SURFACE)
      .then((next) => {
        if (alive) setState(next);
      })
      // Without the store the tray still lists the servers, just without state.
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);
  return useMemo(
    () =>
      options.map((option) => {
        const [origin, ...rest] = option.id.split(":");
        const name = rest.join(":") || option.name;
        const rows = origin === "deployment" ? state?.user?.deployment.status : state?.status;
        const row = rows?.find((entry) => entry.name === name);
        const config = origin === "account" ? state?.servers[name] : undefined;
        const status: McpServerStatus =
          option.available === false
            ? "disabled"
            : config
              ? mcpRowStatus(config, row)
              : (row?.status ?? "connecting");
        return { option, status, tools: row?.tools.length ?? 0, error: row?.error ?? "" };
      }),
    [options, state],
  );
}

export function SkillList({
  options,
  selected,
  onChange,
  onNavigate,
}: {
  options: WorkspaceResourceOption[];
  selected: string[];
  onChange: (skills: string[]) => void;
  onNavigate: () => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const needle = query.trim().toLocaleLowerCase();
  const rows = options.filter((option) =>
    `${option.name} ${option.description ?? ""}`.toLocaleLowerCase().includes(needle),
  );
  return (
    <>
      {options.length >= SEARCH_FROM && (
        <TraySearch value={query} onChange={setQuery} placeholder={t("composer.tray.searchSkills")} />
      )}
      <TrayList label={t("Skills")} multi>
        {!needle && (
          <TrayOption
            selected={!selected.length}
            onSelect={() => onChange([])}
            leading={<SkillDeckIcon size={16} strokeWidth={1.6} />}
            title={t("composer.tray.allSkills")}
            meta={t("composer.tray.allSkillsHint")}
          />
        )}
        {rows.map((option) => {
          const checked = selected.includes(option.id);
          return (
            <TrayOption
              key={option.id}
              selected={checked}
              onSelect={() =>
                onChange(checked ? selected.filter((id) => id !== option.id) : [...selected, option.id])
              }
              leading={<Wand2 size={14} strokeWidth={1.7} />}
              title={option.name}
              meta={option.description}
            />
          );
        })}
        {!rows.length && (
          <p className="dt-tray-empty">{t(options.length ? "navigation.noResults" : "composer.tray.noSkills")}</p>
        )}
      </TrayList>
      <TrayFoot>
        <TrayReuse kinds={["skills"]} />
        <Link href="/space/skills" prefetch={false} onClick={onNavigate}>
          {t("composer.tray.manageSkills")}
          <ArrowUpRight size={13} strokeWidth={1.9} />
        </Link>
      </TrayFoot>
    </>
  );
}

export function ConnectorList({
  options,
  selected,
  onChange,
  onNavigate,
}: {
  options: WorkspaceResourceOption[];
  selected: string[];
  onChange: (mcp: string[]) => void;
  onNavigate: () => void;
}) {
  const { t } = useTranslation();
  const connectors = useConnectors(options);
  return (
    <>
      <TrayList label={t("composer.tray.connectors")} multi>
        {connectors.length > 0 && (
          <TrayOption
            selected={!selected.length}
            onSelect={() => onChange([])}
            leading={<ConnectorHubIcon size={16} strokeWidth={1.6} />}
            title={t("composer.tray.allConnectors")}
            meta={t("composer.tray.allConnectorsHint")}
          />
        )}
        {connectors.map((item) => {
          const checked = selected.includes(item.option.id);
          return (
            <TrayOption
              key={item.option.id}
              selected={checked}
              disabled={item.status === "disabled"}
              onSelect={() =>
                onChange(checked ? selected.filter((id) => id !== item.option.id) : [...selected, item.option.id])
              }
              leading={
                <>
                  <Plug size={14} strokeWidth={1.7} />
                  <span className={`dt-tray-lead-status ${STATUS_DOT[item.status]}`} />
                </>
              }
              title={item.option.name}
              meta={
                item.status === "connected"
                  ? t("composer.tray.tools", { count: item.tools })
                  : item.status === "error" && item.error
                    ? item.error
                    : t(STATUS_LABEL[item.status])
              }
            />
          );
        })}
        {!connectors.length && <p className="dt-tray-empty">{t("composer.tray.noConnectors")}</p>}
      </TrayList>
      <TrayFoot>
        <TrayReuse kinds={["mcp"]} />
        <Link href="/space/mcp" prefetch={false} onClick={onNavigate}>
          <Plus size={13} strokeWidth={1.9} />
          {t("composer.tray.addConnector")}
        </Link>
      </TrayFoot>
    </>
  );
}
