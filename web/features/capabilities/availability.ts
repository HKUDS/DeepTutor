export function capabilityAvailability(
  filter: ((name: string) => boolean) | null,
  name: string,
): "loading" | "available" | "unavailable" {
  if (!filter) return "loading";
  return filter(name) ? "available" : "unavailable";
}
