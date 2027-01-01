"use client";

import { useParams, useSearchParams } from "next/navigation";

import { MasteryStudy } from "@/components/space/learning/MasteryStudy";

export default function MasteryStudySessionPage() {
  const search = useSearchParams();
  const params = useParams<{ pathId: string; sessionId: string }>();

  return (
    <MasteryStudy
      pathId={String(params.pathId || "")}
      routeSessionId={String(params.sessionId || "")}
      reviewFolder={search.get("review_folder") ?? undefined}
    />
  );
}
