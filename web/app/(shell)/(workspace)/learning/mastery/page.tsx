"use client";

import {
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { CreateTopicWizard } from "@/components/space/learning/CreateTopicWizard";
import { TopicAtlas } from "@/components/space/learning/TopicAtlas";
import { learningLibrary } from "@/lib/learning-library";
import { useCreateRequest, requestedLearningCreation } from "@/components/learning/create-request";
import {
  fetchMasteryFolders,
  type MasteryFolder,
  type MasteryTopic,
} from "@/lib/learning-api";
import { notifySessionsChanged } from "@/lib/session-events";
import {
  masteryOpeningScope,
  masteryOpeningMessage,
  masterySessionRoute,
} from "@/lib/mastery-mode";
import { setPendingPrompt } from "@/lib/pending-prompt";
import { setPendingLLMSelection } from "@/lib/pending-llm-selection";

function MasteryPathRoute() {
  const router = useRouter();
  const { t } = useTranslation();
  const [topics, setTopics] = useState<MasteryTopic[]>([]);
  const [folders, setFolders] = useState<MasteryFolder[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(requestedLearningCreation);
  // The folder a new path is filed in by default: the one it was started from.
  const [wizardFolderId, setWizardFolderId] = useState("");
  const wizardTriggerRef = useRef<HTMLElement | null>(null);
  useCreateRequest(() => {
    setWizardFolderId("");
    setWizardOpen(true);
  });

  const loadTopics = useCallback(async () => {
    setError(null);
    try {
      const [result, folderRows] = await Promise.all([
        learningLibrary<MasteryTopic>("mastery"),
        fetchMasteryFolders({ cache: "no-store" }),
      ]);
      setTopics(result.items);
      setFolders(folderRows);
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : t("The atlas could not be loaded."),
      );
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    void loadTopics();
  }, [loadTopics]);


  return (
    <>
      <TopicAtlas
        topics={topics}
        onPinned={(topic, pinned) =>
          setTopics(previous => previous.map(item =>
            item.path_id === topic.path_id && item.content_workspace_id === topic.content_workspace_id
              ? { ...item, metadata: { ...item.metadata, pinned } }
              : item
          ))
        }
        folders={folders}
        loading={loading}
        error={error}
        onCreate={(trigger, folderId = "") => {
          wizardTriggerRef.current = trigger;
          setWizardFolderId(folderId);
          setWizardOpen(true);
        }}
        onFoldersChanged={() => {
          void loadTopics();
          // The learning-records sidebar groups and labels paths by folder.
          notifySessionsChanged();
        }}
        onRetry={() => {
          setLoading(true);
          void loadTopics();
        }}
      />
      {wizardOpen && (
        <CreateTopicWizard
          returnFocusRef={wizardTriggerRef}
          folders={folders}
          initialFolderId={wizardFolderId}
          onClose={() => setWizardOpen(false)}
          onCreated={async (topic, selection) => {
            setWizardOpen(false);
            // Straight into the goal's outline session: a goal is created
            // without an outline, and that kind of session is the one that
            // designs it — it cannot examine the learner, and it opens by
            // reading their materials rather than waiting to be prompted.
            // The button they pressed is the request; the conversation opens
            // by sending it rather than by asking them to phrase it again.
            setPendingPrompt(
              masteryOpeningMessage("outline", t),
              masteryOpeningScope(topic.path_id, "outline"),
            );
            setPendingLLMSelection(
              `mastery.outline.${topic.path_id}`,
              selection,
            );
            router.push(masterySessionRoute(topic.path_id, "outline"));
          }}
        />
      )}
    </>
  );
}

export default function MasteryPathPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-full items-center justify-center">
          <Loader2 className="h-5 w-5 animate-spin text-[var(--muted-foreground)]" />
        </div>
      }
    >
      <MasteryPathRoute />
    </Suspense>
  );
}
