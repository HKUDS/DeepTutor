/**
 * Transform prose and fenced blocks separately, including a streaming block
 * that hasn't closed yet. A shorter run, a different marker or a line with
 * an info string inside a fence is part of the example.
 */
export function mapMarkdownProse(
  content: string,
  prose: (value: string) => string,
  code: (value: string) => string = (value) => value,
): string {
  if (!content.includes("```") && !content.includes("~~~")) return prose(content);

  const lines = content.split("\n");
  const result: string[] = [];
  let start = 0;
  let fence = "";
  for (let i = 0; i < lines.length; i++) {
    const match = /^ {0,3}(`{3,}|~{3,})([^\n]*)$/.exec(lines[i]);
    if (!match) continue;
    const [, marker, info] = match;
    if (fence) {
      if (marker.startsWith(fence) && !info.trim()) {
        result.push(code(lines.slice(start, i + 1).join("\n")));
        start = i + 1;
        fence = "";
      }
    } else if (marker[0] !== "`" || !info.includes("`")) {
      if (i > start) result.push(prose(lines.slice(start, i).join("\n")));
      start = i;
      fence = marker;
    }
  }
  if (start < lines.length) {
    result.push((fence ? code : prose)(lines.slice(start).join("\n")));
  }
  return result.join("\n");
}
