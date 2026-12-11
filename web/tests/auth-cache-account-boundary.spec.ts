import { beforeEach, expect, it } from "vitest";

import { invalidateAuthStatusCache } from "@/lib/auth";
import { clearClientCache, withClientCache } from "@/lib/client-cache";

beforeEach(() => {
  clearClientCache();
});

it("an auth boundary drops account-scoped cached lists", async () => {
  let loads = 0;
  const load = async () => ++loads;
  const key = "sessions:auth-boundary-test";

  await withClientCache(key, load, { ttlMs: 60_000 });
  await withClientCache(key, load, { ttlMs: 60_000 });
  expect(loads).toBe(1);

  // A logout/login boundary must not let the next account read the previous
  // account's cached session titles and ids.
  invalidateAuthStatusCache();

  await withClientCache(key, load, { ttlMs: 60_000 });
  expect(loads).toBe(2);
});
