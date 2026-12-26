"use client";

import { useMemo, useState } from "react";

import ModeSuggestionBar, {
  shouldShowModeSuggestion,
} from "@/components/chat/home/ModeSuggestionBar";
import ResearchConfirmCard from "@/components/chat/home/ResearchConfirmCard";
import {
  readCapabilityRouteFromEvents,
  type CapabilityRouteDecision,
} from "@/features/chat/routing/capability-route";

type SuggestionMessage = {
  role?: string;
  content?: string;
  attachments?: unknown;
  capabilityRoute?: CapabilityRouteDecision;
  events?: Array<{ type?: string; metadata?: Record<string, unknown> }>;
};

export default function ModeSuggestionHost({
  messages,
  sessionId,
  onAccept,
  onAcceptResearch,
}: {
  messages: SuggestionMessage[];
  sessionId?: string | null;
  onAccept: () => void;
  onAcceptResearch: (
    content: string,
    attachments?: unknown,
    options?: { backgroundTask?: boolean },
  ) => void;
}) {
  const latestRoute = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const message = messages[index];
      if (message.role !== "assistant") continue;
      return (
        message.capabilityRoute ??
        readCapabilityRouteFromEvents(message.events) ??
        null
      );
    }
    return null;
  }, [messages]);
  const [dismissedSuggestion, setDismissedSuggestion] = useState<string | null>(null);
  const [pendingResearchSuggestion, setPendingResearchSuggestion] = useState(false);
  const suggestionKey = latestRoute
    ? `${latestRoute.suggested_capability}:${latestRoute.reason ?? ""}`
    : "";

  return (
    <>
      {shouldShowModeSuggestion(latestRoute) &&
      latestRoute &&
      dismissedSuggestion !== suggestionKey ? (
        <ModeSuggestionBar
          route={latestRoute}
          onAccept={() => {
            if (latestRoute.suggested_capability === "deep_research") {
              setPendingResearchSuggestion(true);
              return;
            }
            onAccept();
          }}
          onDismiss={() => {
            setPendingResearchSuggestion(false);
            setDismissedSuggestion(suggestionKey);
          }}
        />
      ) : null}
      {pendingResearchSuggestion ? (
        <ResearchConfirmCard
          confirmation={{
            turn_id: sessionId || "suggestion",
            status: "waiting_input",
            choices: ["background", "foreground", "chat"],
          }}
          onChoose={(choice) => {
            setPendingResearchSuggestion(false);
            if (choice === "chat") return;
            const lastUser = [...messages]
              .reverse()
              .find((message) => message.role === "user");
            if (!lastUser?.content) return;
            onAcceptResearch(lastUser.content, lastUser.attachments, {
              backgroundTask: choice === "background",
            });
          }}
        />
      ) : null}
    </>
  );
}
