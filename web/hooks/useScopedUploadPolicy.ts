import { useEffect, useState } from "react";
import {
  getScopedUploadPolicy,
  type KnowledgeUploadPolicy,
} from "@/features/knowledge/api/files";

/**
 * The upload policy of a knowledge base with its own parser. Without a scope,
 * and until the answer arrives, this is the global policy; the server checks
 * every upload either way.
 */
export function useScopedUploadPolicy(
  fallback: KnowledgeUploadPolicy,
  scope: { parseEngine?: string; kbName?: string },
): KnowledgeUploadPolicy {
  const { parseEngine = "", kbName = "" } = scope;
  const key = kbName ? `kb:${kbName}` : parseEngine ? `engine:${parseEngine}` : "";
  const [loaded, setLoaded] = useState<{
    key: string;
    policy: KnowledgeUploadPolicy;
  } | null>(null);

  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    getScopedUploadPolicy(kbName ? { kbName } : { parseEngine })
      .then((policy) => {
        if (!cancelled) setLoaded({ key, policy });
      })
      .catch(() => {
        if (!cancelled) setLoaded(null);
      });
    return () => {
      cancelled = true;
    };
  }, [key, kbName, parseEngine]);

  return key && loaded?.key === key ? loaded.policy : fallback;
}
