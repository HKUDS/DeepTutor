const BASE_DELAY_MS = 250;
const MAX_DELAY_MS = 8_000;
const IDLE_ATTEMPT_LIMIT = 5;
// An active turn normally reconnects indefinitely so a long tool call is not
// lost. A handshake rejected before accept (expired cookie, revoked token,
// server down) never produces events though, so cap the streak instead of
// retrying every ~8 s forever.
const ACTIVE_TURN_ATTEMPT_LIMIT = 8;

export function reconnectDelay(
  attempt: number,
  random: () => number = Math.random,
): number {
  const exponential = Math.min(
    MAX_DELAY_MS,
    BASE_DELAY_MS * 2 ** Math.max(0, attempt),
  );
  const jitter = 0.8 + Math.min(1, Math.max(0, random())) * 0.4;
  return Math.round(exponential * jitter);
}

export function shouldReconnect(input: {
  attempt: number;
  activeTurnId: string | null;
  pageVisible: boolean;
}): boolean {
  if (!input.pageVisible && !input.activeTurnId) return false;
  if (input.activeTurnId) {
    // ``attempt`` is the number of reconnects already scheduled. The eighth
    // consecutive failed handshake (attempt 7) must become idle, not arm a
    // ninth socket.
    return input.attempt < ACTIVE_TURN_ATTEMPT_LIMIT - 1;
  }
  return input.attempt < IDLE_ATTEMPT_LIMIT;
}
