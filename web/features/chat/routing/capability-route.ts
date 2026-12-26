export type CapabilityRouteDecision = {
  auto_routed: boolean;
  outcome: string;
  capability: string;
  reason?: string;
  requested_capability?: string;
  suggested_capability?: string;
  requires_confirm?: boolean;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function parseCapabilityRoute(
  value: unknown,
): CapabilityRouteDecision | null {
  const record = asRecord(value);
  if (!record) return null;
  if (typeof record.auto_routed !== "boolean") return null;
  if (typeof record.outcome !== "string" || !record.outcome) return null;
  if (typeof record.capability !== "string" || !record.capability) return null;
  return {
    auto_routed: record.auto_routed,
    outcome: record.outcome,
    capability: record.capability,
    reason: typeof record.reason === "string" ? record.reason : "",
    ...(typeof record.requested_capability === "string"
      ? { requested_capability: record.requested_capability }
      : {}),
    ...(typeof record.suggested_capability === "string"
      ? { suggested_capability: record.suggested_capability }
      : {}),
    ...(typeof record.requires_confirm === "boolean"
      ? { requires_confirm: record.requires_confirm }
      : {}),
  };
}

export function shouldShowModeSuggestion(
  route: CapabilityRouteDecision | null | undefined,
): boolean {
  return Boolean(route?.outcome === "suggest" && route.suggested_capability);
}

export function shouldShowRoutingNotice(
  route: CapabilityRouteDecision | null | undefined,
): boolean {
  return Boolean(route?.auto_routed && route.outcome === "route");
}

export function readCapabilityRouteFromEvents(
  events: Array<{ type?: string; metadata?: Record<string, unknown> }> | undefined,
): CapabilityRouteDecision | null {
  if (!events?.length) return null;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const metadata = events[index]?.metadata;
    const route = parseCapabilityRoute(
      metadata?.capability_route ?? metadata?.capabilityRoute,
    );
    if (route) return route;
  }
  return null;
}
