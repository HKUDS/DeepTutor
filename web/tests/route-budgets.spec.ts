import { expect, it } from "vitest";
import { budgetReport } from "../scripts/route-budget-report.mjs";

const budget = 100 * 1024;

function row(bytes: number, route = "/chat") {
  return { route, budgetKb: 100, chunks: [{ name: "chat.js", bytes }] };
}

it("warns only below 2% headroom and does not fail the gate", () => {
  const { output, failed } = budgetReport([row(98 * 1024), row(98 * 1024 + 1, "/co-writer")]);
  expect(failed).toBe(false);
  expect(output).toMatch(/OK +\/chat +98\.00 \/ 100 KiB +2\.00 KiB \(2\.00%\) left/);
  expect(output).toMatch(/WARN +\/co-writer .*\(<2%\) left/);
  expect(output).not.toContain("::");
});

it("preserves the rounded KiB boundary even when the raw size exceeds the limit", () => {
  const atLimit = budgetReport([row(budget)]);
  expect(atLimit.failed).toBe(false);
  expect(atLimit.output).toContain("WARN");
  const below = budgetReport([row(budget + 511)]);
  expect(below.failed).toBe(false);
  expect(below.output).toContain("511 B");
  expect(below.output).toContain("passes after rounding");
  const above = budgetReport([row(budget + 512)]);
  expect(above.failed).toBe(true);
  expect(above.output).toMatch(/FAIL +\/chat .*512 B .* over/);
});

it("lists only the three largest counted chunks on failure and continues reporting", () => {
  const chunks = [5, 30, 20, 50].map((size) => ({ name: `part-${size}.js`, bytes: size * 1024 }));
  const { output, failed } = budgetReport(
    [{ ...row(0, "root-app-shell"), chunks }, row(99 * 1024), row(75 * 1024, "/settings")],
    true,
  );
  expect(failed).toBe(true);
  expect(output.match(/part-\d+\.js/g)).toEqual(["part-50.js", "part-30.js", "part-20.js"]);
  expect(output).not.toContain("chat.js");
  expect(output).toContain("Checked 3 | WARN 1 (<2% headroom) | FAIL 1");
  expect(output).toContain(
    "::error::root-app-shell uses 105.00 / 100 KiB, 5.00 KiB (5.00%25) over",
  );
  expect(output).toContain("::warning::/chat uses 99.00 / 100 KiB, 1.00 KiB (1.00%25) left");
  expect(output).not.toContain("::warning::/settings");
});
