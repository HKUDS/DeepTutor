/** How a partner turn failed, as the server classified it (never raw text). */
export interface PartnerTurnFailure {
  kind: string;
  /** Sending the same question again can help. A refusal is never retryable. */
  retryable: boolean;
}

export function readPartnerTurnFailure(
  value: unknown,
): PartnerTurnFailure | undefined {
  if (!value || typeof value !== "object") return undefined;
  const { kind, retryable } = value as Record<string, unknown>;
  return typeof kind === "string"
    ? { kind, retryable: retryable === true }
    : undefined;
}

/** The reason in the reader's language, or *fallback* for a kind that needs
 *  the server's own words (a missing model setup names what is missing). */
export function partnerFailureText(
  failure: PartnerTurnFailure,
  fallback: string,
  t: (key: string) => string,
): string {
  switch (failure.kind) {
    case "auth":
      return t("The model service rejected the credentials. Check the model settings, then try again.");
    case "forbidden":
      return t("The model service refused this request, and sending it again won't help. Choose another model or check the account's access.");
    case "rate_limited":
      return t("The model service is limiting requests or out of quota. Wait a moment or check the model settings, then try again.");
    case "model_missing":
      return t("The selected model isn't available to this account. Choose another model.");
    case "rejected":
      return t("The model service did not accept the request. Check the model settings, then try again.");
    case "unavailable":
      return t("The service could not be reached or timed out. Try again in a moment.");
    case "unknown":
      return t("Something went wrong and this reply didn't finish.");
    default:
      return fallback;
  }
}
