"use client";

import { stageRegistryAction, type RegistryEdit } from "@/lib/provider-registry";
import { useTranslation } from "react-i18next";
import { useSettings } from "@/features/settings/store/SettingsStore";
import { CHATGPT_PLAN_PROVIDER } from "@/lib/chatgpt-plan";
import { flattenModels } from "@/lib/provider-registry";
import { DefaultModelRow, modelRowLabel } from "./DefaultModelRow";
import { FoldedSection, SettingGroup, SettingRow, SettingSection, selectClass } from "./shared";

/**
 * The model behind each kind of work: chat, the calls DeepTutor makes on its
 * own, and every other service.
 *
 * DeepTutor makes a dozen small calls nobody asked for: a conversation title,
 * the starter chips, a composer hint, a vocabulary lookup. One choice covers
 * them all; the fold below it lists them by name, so each can have its own.
 *
 * A task with no choice of its own follows the global one. That is the absence
 * of a row in `services.task.overrides`, not a fourth mode (see the backend's
 * `TaskKind` module), so the list has exactly one default and no way for two
 * records of it to drift apart.
 */

/** Follow the global task model — sent as a mode, stored as no override at all. */
const GLOBAL = "global";
/** Follow whatever model the conversation itself is running on. */
const INHERIT = "inherit";

/**
 * How each task reads on screen. Keyed by the backend's `TaskKind`; the backend
 * owns *which* tasks exist, this owns how to say them. A kind with no entry here
 * still gets a row (its id), because a task DeepTutor runs is worth configuring
 * before it is worth naming.
 */
const TASK_TEXT: Record<string, { label: string; detail: string }> = {
  session_title: {
    label: "Conversation titles",
    detail: "Names a conversation from its opening exchange.",
  },
  chat_starters: {
    label: "Starter suggestions",
    detail: "Writes the openings offered under an empty composer.",
  },
  chat_ask_hint: {
    label: "Composer hint",
    detail: "Predicts the line you are likely to type next.",
  },
  mastery_goal_name: {
    label: "Mastery goal names",
    detail: "Turns what you asked to learn into a short name.",
  },
  mastery_ask_hint: {
    label: "Study composer hint",
    detail: "Offers a question to ask about the current waypoint.",
  },
  reading_ask_hint: {
    label: "Reading composer hint",
    detail: "Offers a question grounded in the page you are on.",
  },
  reading_vocabulary: {
    label: "Vocabulary help",
    detail: "Explains a word or phrase you selected while reading.",
  },
  reading_translation: {
    label: "Translation",
    detail: "Translates a passage you selected while reading.",
  },
  reading_guidance: {
    label: "Study guidance",
    detail: "Suggests how to work through the section you are reading.",
  },
  reading_quiz: {
    label: "Reading questions",
    detail: "Writes practice questions from what you are reading.",
  },
};

/** Section heading per task group, in the order the backend returns them. */
const GROUP_TEXT: Record<string, string> = {
  chat: "Conversation",
  mastery: "Mastery path",
  reading: "Immersive reading",
};

const OTHER_SERVICES = ["embedding", "search", "tts", "stt", "imagegen", "videogen"] as const;

type TaskChoice = NonNullable<RegistryEdit["task"]>;

/**
 * The select value a stored choice corresponds to.
 *
 * A half-written record reads as the fallback rather than as a broken pointer,
 * which is what the backend does with one too: a record it cannot resolve means
 * the default, so the two agree about what an incomplete choice means.
 */
function choiceValue(
  choice: {
    mode?: string;
    selection?: { profile_id: string; model_id: string };
    active_profile_id?: string | null;
    active_model_id?: string | null;
  } | null,
  fallback: string,
): string {
  if (!choice) return fallback;
  if (choice.mode === INHERIT) return INHERIT;
  if (choice.mode === "reference")
    return choice.selection?.profile_id && choice.selection?.model_id
      ? `llm:${choice.selection.profile_id}:${choice.selection.model_id}`
      : fallback;
  if (choice.mode === "profiles")
    return choice.active_profile_id && choice.active_model_id
      ? `task:${choice.active_profile_id}:${choice.active_model_id}`
      : fallback;
  return fallback;
}

export function TaskModelsWorkspace() {
  const { t } = useTranslation();
  const { draft: catalog, taskKinds, catalogEditable, mutateCatalog, applying, providers } =
    useSettings();

  if (!catalogEditable)
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        {t("Only administrators can manage models.")}
      </p>
    );

  const task = catalog.services.task;
  const rows = flattenModels(catalog, ["llm", "task"]).filter(
    (row) => row.model?.model && row.profile.binding !== CHATGPT_PLAN_PROVIDER,
  );
  // Catalogs written before the task service had a `mode` say which model to use
  // by holding a task profile at all, so an absent mode means "profiles" there.
  const globalValue = choiceValue(
    { ...task, mode: task.mode ?? (task.profiles.length ? "profiles" : INHERIT) },
    INHERIT,
  );

  /** Turn a select value back into the edit that stores it. */
  const choiceFor = (value: string): TaskChoice | null => {
    if (value === GLOBAL) return { mode: GLOBAL };
    if (value === INHERIT) return { mode: INHERIT };
    const row = rows.find((item) => item.key === value);
    if (!row?.model) return null;
    return row.service === "llm"
      ? {
          mode: "reference",
          selection: { profile_id: row.profile.id, model_id: row.model.id },
        }
      : {
          mode: "profiles",
          active_profile_id: row.profile.id,
          active_model_id: row.model.id,
        };
  };

  const save = (value: string, taskKind?: string) => {
    const choice = choiceFor(value);
    if (!choice) return;
    mutateCatalog((next) =>
      stageRegistryAction(next, {
        kind: "task_choice",
        task: taskKind ? { ...choice, task_kind: taskKind } : choice,
      }),
    );
  };

  const modelLabel = (row: (typeof rows)[number]) => modelRowLabel(catalog, row, t);
  // A choice whose model is no longer in the catalog runs on the chat model (see
  // the backend's `task_service_configured`). Only its internal ids are stored,
  // so the removed model cannot be named. A model that still exists but is not
  // listed, such as one with a blank ID, is not covered: what it runs on is not
  // known here.
  const stored = new Set(
    (["llm", "task"] as const).flatMap((service) =>
      catalog.services[service].profiles.flatMap((profile) =>
        profile.models.map((model) => `${service}:${profile.id}:${model.id}`),
      ),
    ),
  );
  const removed = (value: string) =>
    value !== GLOBAL && value !== INHERIT && !stored.has(value);
  // What "follow the global task model" means right now. An inheriting global
  // choice stops at the chat model rather than naming one: a title runs on its
  // own conversation's model, which this page cannot know.
  const globalRow = rows.find((row) => row.key === globalValue);
  const globalText =
    globalValue === INHERIT || removed(globalValue)
      ? t("Follow the chat model")
      : globalRow
        ? modelLabel(globalRow)
        : t("Selected model is unavailable — choose another");

  /** The line under a select: what the task runs on when the select cannot say. */
  const runsOn = (id: string, text: string) => (
    <p
      id={id}
      className="mt-1.5 break-words px-1 text-[12px] leading-relaxed text-[var(--muted-foreground)] sm:max-w-[16rem]"
    >
      {text}
    </p>
  );

  /**
   * One model select. `leading` is the option that heads the list — the global
   * choice offers the chat model, a task offers the global model. A pointer to
   * a model that is gone stays selected as unavailable: a task holding one runs
   * on the chat model, so showing it as following the global one would be wrong.
   */
  const modelSelect = (
    label: string,
    value: string,
    leading: { value: string; label: string },
    onPick: (value: string) => void,
    describedBy?: string,
  ) => {
    const known = value === leading.value || rows.some((r) => r.key === value);
    return (
      <select
        aria-label={label}
        aria-describedby={describedBy}
        className={`${selectClass} min-w-[16rem] max-w-full py-1.5 text-[13px]`}
        disabled={applying}
        value={value}
        onChange={(event) => onPick(event.target.value)}
      >
        <option value={leading.value}>{leading.label}</option>
        {!known &&
          (value === INHERIT ? (
            // A task can be stored as following the chat model even though this
            // list does not offer it. That is a valid choice, not a lost model.
            <option value={value}>{t("Follow the chat model")}</option>
          ) : (
            <option value={value} disabled>
              {t("Selected model is unavailable — choose another")}
            </option>
          ))}
        {rows.map((row) => (
          <option key={row.key} value={row.key}>
            {modelLabel(row)}
          </option>
        ))}
      </select>
    );
  };

  // Group order follows the payload, so a new group appears where the backend
  // put it rather than wherever a hardcoded list happened to leave room.
  const groups: { group: string; kinds: string[] }[] = [];
  for (const kind of taskKinds) {
    const existing = groups.find((entry) => entry.group === kind.group);
    if (existing) existing.kinds.push(kind.id);
    else groups.push({ group: kind.group, kinds: [kind.id] });
  }

  const pinned = taskKinds.filter((kind) => task.overrides?.[kind.id]).length;

  return (
    <>
      <SettingSection
        title={t("settings.modelConfig.defaults")}
        description={t("settings.modelConfig.defaultsHint")}
      >
        <DefaultModelRow
          service="llm"
          title={t("quickSetup.service.llm")}
          description={t("quickSetup.service.llmHint")}
        />
        {providers.llm.some((provider) => provider.value === CHATGPT_PLAN_PROVIDER) && (
          <p className="pb-3 text-[13px] text-[var(--muted-foreground)]">
            {t("ChatGPT Plan is available for chat and manual language-model tests. Choose a different model for background tasks.")}
          </p>
        )}
        <SettingRow
          title={t("Background task model")}
          description={t(
            "A smaller, cheaper model is usually the right choice: these calls are short, frequent, and never the answer a learner is reading.",
          )}
          control={
            <>
              {modelSelect(
                t("Background task model"),
                globalValue,
                { value: INHERIT, label: t("Follow the chat model") },
                (value) => save(value),
                removed(globalValue) ? "task-model-runs-on-global" : undefined,
              )}
              {removed(globalValue) &&
                runsOn("task-model-runs-on-global", globalText)}
            </>
          }
        />
        {OTHER_SERVICES.map((service) => (
          <DefaultModelRow
            key={service}
            service={service}
            title={t(`quickSetup.service.${service}`)}
            description={t(`quickSetup.service.${service}Hint`)}
          />
        ))}
      </SettingSection>

      {groups.length > 0 && (
        <FoldedSection
          title={t("settings.modelConfig.perTask")}
          description={
            pinned
              ? t("settings.modelConfig.perTaskSet", { count: pinned })
              : t("settings.modelConfig.perTaskHint")
          }
        >
          {groups.map((entry) => (
            <SettingGroup
              key={entry.group}
              title={t(GROUP_TEXT[entry.group] ?? entry.group)}
            >
              {entry.kinds.map((kind) => {
                const text = TASK_TEXT[kind];
                const label = text ? t(text.label) : kind;
                const value = choiceValue(task.overrides?.[kind] ?? null, GLOBAL);
                const runsOnText =
                  value === GLOBAL
                    ? globalText
                    : removed(value)
                      ? t("Follow the chat model")
                      : undefined;
                const runsOnId = `task-model-runs-on-${kind}`;
                return (
                  <SettingRow
                    key={kind}
                    title={label}
                    description={text ? t(text.detail) : undefined}
                    control={
                      <>
                        {modelSelect(
                          label,
                          value,
                          { value: GLOBAL, label: t("Follow the global task model") },
                          (next) => save(next, kind),
                          runsOnText ? runsOnId : undefined,
                        )}
                        {runsOnText && runsOn(runsOnId, runsOnText)}
                      </>
                    }
                  />
                );
              })}
            </SettingGroup>
          ))}
        </FoldedSection>
      )}
    </>
  );
}

export default TaskModelsWorkspace;
