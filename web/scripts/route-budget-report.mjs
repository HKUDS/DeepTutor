const LOW_HEADROOM_PERCENT = 2;

function kib(bytes) {
  return (bytes / 1024).toFixed(2);
}

export function budgetReport(rows, githubActions = false) {
  const lines = [];
  const annotations = [];
  let warnings = 0;
  let failures = 0;

  for (const { route, budgetKb, chunks } of rows) {
    const bytes = chunks.reduce((sum, chunk) => sum + chunk.bytes, 0);
    const budgetBytes = budgetKb * 1024;
    const remaining = budgetBytes - bytes;
    const percent = (remaining * 100) / budgetBytes;

    // Preserve the existing rounded-KiB gate. Only diagnostics use exact bytes.
    const failed = Math.round(bytes / 1024) > budgetKb;
    const status = failed ? "FAIL" : percent < LOW_HEADROOM_PERCENT ? "WARN" : "OK";
    const size = `${kib(bytes)} / ${budgetKb} KiB`;
    const delta = Math.abs(remaining);
    const amount = delta > 0 && delta < 1024 ? `${delta} B` : `${kib(delta)} KiB`;
    const direction = remaining >= 0 ? "left" : failed ? "over" : "over (passes after rounding)";
    const rounded = Math.abs(percent).toFixed(2);
    const share =
      percent >= 0 && percent < LOW_HEADROOM_PERCENT && Number(rounded) === LOW_HEADROOM_PERCENT
        ? `<${LOW_HEADROOM_PERCENT}`
        : rounded;
    const detail = `${amount} (${share}%) ${direction}`;
    lines.push(`${status.padEnd(4)} ${route.padEnd(52)} ${size.padStart(21)}   ${detail}`);

    if (failed) {
      failures++;
      lines.push("     Largest counted chunks");
      const largest = [...chunks].sort((a, b) => b.bytes - a.bytes).slice(0, 3);
      for (const chunk of largest) {
        lines.push(`       ${kib(chunk.bytes)} KiB  ${chunk.name}`);
      }
    } else if (status === "WARN") {
      warnings++;
    }

    if (githubActions && status !== "OK") {
      const level = failed ? "error" : "warning";
      const message = `${route} uses ${size}, ${detail}`;
      annotations.push(`::${level}::${message.replaceAll("%", "%25")}`);
    }
  }

  lines.push(
    `\nChecked ${rows.length} | WARN ${warnings} (<${LOW_HEADROOM_PERCENT}% headroom) | FAIL ${failures}`,
  );
  return { failed: failures > 0, output: [...lines, ...annotations].join("\n") };
}
