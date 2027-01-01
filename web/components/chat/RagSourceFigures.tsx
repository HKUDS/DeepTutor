"use client";

import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useBinarySource } from "@/components/chat/preview/previewers/useBinarySource";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import type { StreamEvent } from "@/features/chat/model/protocol";

type Figure = { url: string; label: string };

export function ragSourceFigures(events: StreamEvent[]): Figure[] {
  const figures = new Map<string, Figure>();
  for (const event of events) {
    if (event.type !== "sources" || !Array.isArray(event.metadata.sources)) continue;
    for (const row of event.metadata.sources) {
      if (row?.type !== "rag" || typeof row.kb_name !== "string" ||
          typeof row.visual_asset_id !== "string" || !/^[a-f0-9]{64}$/.test(row.visual_asset_id) ||
          typeof row.visual_asset_url !== "string") continue;
      const path = `/api/knowledge-bases/${encodeURIComponent(row.kb_name)}/visual-assets/${row.visual_asset_id}`;
      const url = row.visual_asset_url;
      if (url !== path && !url.startsWith(path + "?dt_workspace=")) continue;
      const label = [row.caption, row.title, row.source].find(v => typeof v === "string" && v.trim()) || "";
      if (!figures.has(url)) figures.set(url, { url, label });
    }
  }
  return [...figures.values()];
}

type OnOpen = (attachment: MessageAttachment) => void;

function FigureCard({ figure, onOpen }: { figure: Figure; onOpen?: OnOpen }) {
  const { t } = useTranslation();
  const state = useBinarySource(figure.url, "image/png");
  if (state.kind !== "ready" || !state.objectUrl) return null;
  const label = figure.label || t("Retrieved figure");
  const content = <>
    {/* eslint-disable-next-line @next/next/no-img-element */}
    <img src={state.objectUrl} alt={label} className="h-28 w-full object-contain" />
    <span className="block truncate px-2 py-1 text-xs">{label}</span>
  </>;
  const className = "max-w-48 overflow-hidden rounded-lg border border-[var(--border)] text-left";
  return onOpen
    ? <button type="button" className={className} onClick={() => onOpen({
        type: "image", title: label, filename: label, url: figure.url,
      })}>{content}</button>
    : <figure className={className}>{content}</figure>;
}

export function RagSourceFigures({ events, onOpen }: { events?: StreamEvent[]; onOpen?: OnOpen }) {
  const figures = useMemo(() => ragSourceFigures(events || []), [events]);
  if (!figures.length) return null;
  return <div className="mt-2 flex flex-wrap gap-2">
    {figures.map(figure => <FigureCard key={figure.url} figure={figure} onOpen={onOpen} />)}
  </div>;
}
