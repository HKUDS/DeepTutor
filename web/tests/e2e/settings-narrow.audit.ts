import { expect, test } from "@playwright/test";

test("preferences fit a phone and expose navigation on demand", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/settings", { waitUntil: "domcontentloaded" });
  const shell = page.locator("[data-settings-shell]");
  await expect(shell).toBeVisible();
  const bounds = await shell.boundingBox();
  expect(bounds?.width).toBeLessThanOrEqual(390);
  expect(await shell.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  const toggle = shell.getByRole("button", { name: "Settings sections" });
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(page.getByRole("dialog").getByRole("navigation", { name: "Settings sections" })).toBeVisible();
});
