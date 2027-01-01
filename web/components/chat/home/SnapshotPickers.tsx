"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { CalendarClock, CalendarDays, CalendarRange, FileText, Route } from "lucide-react";
import { useTranslation } from "react-i18next";
import { addDays, dateKey, startOfDay } from "@/features/calendar/model/dates";
import {
  buildItems,
  DEFAULT_LAYERS,
  itemDays,
  touchesDay,
  type CalendarItem,
} from "@/features/calendar/model/items";
import { getLayers, listCalendars, listOccurrences } from "@/features/calendar/transport/api";
import { getCoWriterDocument, listCoWriterDocuments } from "@/lib/co-writer-api";
import { markdownFile, masteryOutline } from "@/lib/composer-snapshots";
import { fetchMasteryMap, fetchMasteryTopicIndex } from "@/lib/learning-api";
import { DEFAULT_TASK_COLORS } from "@/lib/task-board-api";
import { useTaskBoard } from "@/lib/task-board-store";
import { TrayList, TrayOption, TraySearch } from "./ComposerTrayMenu";

/**
 * Things that have no reference format of their own — a learning path, a note,
 * the days ahead — join the message as a Markdown copy taken when picked, so
 * they show, open and come off exactly like any other attachment.
 */
interface SnapshotRow {
  id: string;
  title: string;
  meta?: string;
  icon: ReactNode;
  /** `null` when there turned out to be nothing in it. */
  file: () => Promise<File | null>;
}

export interface SnapshotPickerProps {
  onAdd: (file: File) => void;
}

const SEARCH_FROM = 7;

function SnapshotList({
  label,
  rows,
  failed,
  empty,
  onAdd,
}: SnapshotPickerProps & {
  label: string;
  rows: SnapshotRow[] | null;
  failed: boolean;
  empty: string;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const needle = query.trim().toLocaleLowerCase();
  const shown = rows?.filter((row) => row.title.toLocaleLowerCase().includes(needle)) ?? [];
  const add = async (row: SnapshotRow) => {
    setBusy(true);
    setProblem("");
    try {
      const file = await row.file();
      if (file) onAdd(file);
      else setProblem(t("composer.add.nothingInside"));
    } catch {
      setProblem(t("composer.add.loadFailed"));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      {(rows?.length ?? 0) >= SEARCH_FROM && (
        <TraySearch value={query} onChange={setQuery} placeholder={t("Search")} />
      )}
      <TrayList label={label}>
        {shown.map((row) => (
          <TrayOption
            key={row.id}
            selected={false}
            disabled={busy}
            onSelect={() => void add(row)}
            leading={row.icon}
            title={row.title}
            meta={row.meta}
          />
        ))}
      </TrayList>
      {!rows && !failed && <p className="dt-tray-empty">{t("Loading...")}</p>}
      {rows && !shown.length && (
        <p className="dt-tray-empty">{rows.length ? t("navigation.noResults") : empty}</p>
      )}
      {(failed || problem) && (
        <p role="alert" className="dt-tray-empty">
          {problem || t("composer.add.loadFailed")}
        </p>
      )}
    </div>
  );
}

/** Loads once per opening; the panel mounts the list each time it is opened. */
function useLoaded<T>(load: () => Promise<T>): { data: T | null; failed: boolean } {
  const [state, setState] = useState<{ data: T | null; failed: boolean }>({ data: null, failed: false });
  const [start] = useState(() => load);
  useEffect(() => {
    let alive = true;
    start()
      .then((data) => alive && setState({ data, failed: false }))
      .catch(() => alive && setState({ data: null, failed: true }));
    return () => {
      alive = false;
    };
  }, [start]);
  return state;
}

export function MasterySnapshots({ onAdd }: SnapshotPickerProps) {
  const { t } = useTranslation();
  const { data, failed } = useLoaded(() => fetchMasteryTopicIndex());
  const rows = data?.map((topic): SnapshotRow => ({
    id: topic.path_id,
    title: topic.name,
    icon: topic.emoji ? <span className="text-[13px]">{topic.emoji}</span> : <Route size={14} strokeWidth={1.7} />,
    file: async () => {
      const { map } = await fetchMasteryMap(topic.path_id);
      return map.modules.length ? markdownFile(topic.name, masteryOutline(topic.name, map, t)) : null;
    },
  }));
  return (
    <SnapshotList
      label={t("Mastery Path")}
      rows={rows ?? null}
      failed={failed}
      empty={t("composer.add.noPaths")}
      onAdd={onAdd}
    />
  );
}

export function NoteSnapshots({ onAdd }: SnapshotPickerProps) {
  const { t } = useTranslation();
  const { data, failed } = useLoaded(() => listCoWriterDocuments());
  const rows = data?.map((doc): SnapshotRow => ({
    id: doc.id,
    title: doc.title || t("Untitled"),
    meta: doc.preview || undefined,
    icon: <FileText size={14} strokeWidth={1.7} />,
    file: async () => {
      const { title, content } = await getCoWriterDocument(doc.id);
      return content.trim() ? markdownFile(title || t("Untitled"), content) : null;
    },
  }));
  return (
    <SnapshotList
      label={t("Co-Writer")}
      rows={rows ?? null}
      failed={failed}
      empty={t("composer.add.noNotes")}
      onAdd={onAdd}
    />
  );
}

const DAYS = 7;

export function ScheduleSnapshots({ onAdd }: SnapshotPickerProps) {
  const { t, i18n } = useTranslation();
  const { board } = useTaskBoard();
  const [today] = useState(() => startOfDay(new Date()));
  const { data, failed } = useLoaded(async () => {
    const range = {
      start: today.toISOString(),
      end: addDays(today, DAYS).toISOString(),
      tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
    };
    const [events, calendars, layers] = await Promise.all([
      listOccurrences(range),
      listCalendars(),
      // Reviews are an extra on top of the events, not a reason to show none.
      getLayers(range).catch(() => null),
    ]);
    return { occurrences: events.occurrences, calendars: calendars.calendars, layers };
  });
  const items = useMemo(
    () =>
      data &&
      buildItems({
        ...data,
        tasks: board?.cards.filter((card) => card.status !== "done") ?? [],
        taskColors: board?.colors ?? DEFAULT_TASK_COLORS,
        toggles: { ...DEFAULT_LAYERS, automations: false, footprints: false },
      }).sort((a, b) => a.start.getTime() - b.start.getTime()),
    [data, board],
  );

  const date = new Intl.DateTimeFormat(i18n?.language, { month: "short", day: "numeric", weekday: "short" });
  const time = new Intl.DateTimeFormat(i18n?.language, { hour: "2-digit", minute: "2-digit" });
  const when = (item: CalendarItem) => {
    const [first, last] = itemDays(item);
    const days = first === last ? first : `${first} – ${last}`;
    return item.allDay ? `${days} ${t("All day")}` : `${days} ${time.format(item.start)}–${time.format(item.end)}`;
  };
  const line = (item: CalendarItem) => {
    if (item.kind === "task") return `- ${itemDays(item)[0]} ${t("composer.add.taskDue")}: ${item.title}`;
    if (item.kind === "review") return `- ${itemDays(item)[0]} ${t("composer.add.reviewsDue")}: ${item.count}`;
    const { location, notes } = item.kind === "event" ? item.occurrence : { location: "", notes: "" };
    return [`- ${when(item)} ${item.title || t("Untitled")}`, location && ` @ ${location}`, notes && `\n  ${notes.replace(/\n/g, "\n  ")}`]
      .filter(Boolean)
      .join("");
  };
  const period = (id: string, title: string, from: number, length: number): SnapshotRow => {
    const keys = Array.from({ length }, (_, index) => dateKey(addDays(today, from + index)));
    const inside = items?.filter((item) => keys.some((key) => touchesDay(item, key))) ?? [];
    const first = date.format(addDays(today, from));
    const span = length === 1 ? first : `${first} – ${date.format(addDays(today, from + length - 1))}`;
    const heading = `${t("layout.schedule")} ${keys[0]}${length === 1 ? "" : ` – ${keys[length - 1]}`}`;
    return {
      id,
      title,
      meta: `${span} · ${t("composer.add.items")}: ${inside.length}`,
      icon: length === 1 ? <CalendarDays size={14} strokeWidth={1.7} /> : <CalendarRange size={14} strokeWidth={1.7} />,
      // An empty day is an answer too: "nothing planned" is what the plan needs to know.
      file: async () =>
        markdownFile(
          heading,
          [`# ${heading}`, "", ...(inside.length ? inside.map(line) : [t("composer.add.nothingPlanned")])].join("\n"),
        ),
    };
  };
  const rows = items && [
    period("today", t("Today"), 0, 1),
    period("tomorrow", t("composer.add.tomorrow"), 1, 1),
    period("week", t("composer.add.nextDays"), 0, DAYS),
    ...items
      .filter((item) => item.kind === "event")
      .slice(0, 20)
      .map((item): SnapshotRow => ({
        id: item.key,
        title: item.title || t("Untitled"),
        meta: when(item),
        icon: <CalendarClock size={14} strokeWidth={1.7} />,
        file: async () => markdownFile(item.title || t("Untitled"), line(item)),
      })),
  ];
  return (
    <SnapshotList label={t("Calendar")} rows={rows} failed={failed} empty="" onAdd={onAdd} />
  );
}
