import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { useMasteryStudySession } from "@/hooks/useMasteryStudySession";
import { MasteryRequestError, fetchMasteryTopic } from "@/lib/learning-api";
import { getSessionOrganization, type SessionSummary } from "@/lib/session-api";
import { initI18n } from "@/i18n/init";

const { replace } = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => {
  const router = { replace };
  return { useRouter: () => router };
});
vi.mock("@/hooks/useMasteryPathActivity", () => ({
  useMasteryPathActivity: () => ({ revision: 0, signal: 0, refresh: () => {} }),
}));
vi.mock("@/features/chat/ChatStateAdapter", () => ({
  useChatStateAdapter: () => ({ state: {} }),
}));
vi.mock("@/lib/learning-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/learning-api")>()),
  fetchMasteryTopic: vi.fn(),
}));
vi.mock("@/lib/session-api", () => ({ getSessionOrganization: vi.fn() }));

initI18n("en");

beforeEach(() => {
  vi.clearAllMocks();
});

it("opens an authorized former mastery conversation in ordinary chat", async () => {
  vi.mocked(fetchMasteryTopic).mockRejectedValue(new MasteryRequestError("Missing", 404));
  vi.mocked(getSessionOrganization).mockResolvedValue({
    preferences: { former_mastery_path_id: "topic-deleted" },
  } as SessionSummary);
  renderHook(() => useMasteryStudySession("topic-deleted", "saved-chat"));
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/chat/saved-chat?dt_workspace="));
});

it("keeps a temporary topic failure in the learning view", async () => {
  vi.mocked(fetchMasteryTopic).mockRejectedValue(new MasteryRequestError("Retry later", 503));
  const { result } = renderHook(() => useMasteryStudySession("topic-deleted", "saved-chat"));
  await waitFor(() => expect(result.current.topicError).toBe("Retry later"));
  expect(getSessionOrganization).not.toHaveBeenCalled();
  expect(replace).not.toHaveBeenCalled();
});
