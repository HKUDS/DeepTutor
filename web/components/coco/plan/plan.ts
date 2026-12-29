/**
 * The tutor's hidden solution plan.
 *
 * For every new problem the tutor persona opens its reply with a ```coco-plan
 * block: the answer, the shortest grade-4 path and the hint order. Writing it
 * first makes the model finish the problem before its first hint. The child
 * must never see, hear or copy it, so the copy and read-aloud buttons and the
 * think card use `stripCocoPlan`. The server has the same rule in
 * `deeptutor/coco/plan.py`.
 */

export const COCO_PLAN_LANG = "coco-plan";

// A closed block, or an unfinished one at the end of a streaming reply.
const PLAN_RE =
  /^[ \t]*```coco-plan[^\n]*(?:\n[\s\S]*?^[ \t]*```[ \t]*(?:\n|$(?![\s\S]))|[\s\S]*$(?![\s\S]))/gm;

/** `text` without its ```coco-plan blocks. */
export function stripCocoPlan(text: string): string {
  if (!text.includes("```coco-plan")) return text;
  return text.replace(PLAN_RE, "").trim();
}

/**
 * True for a fence language that is, or is still streaming towards,
 * `coco-plan`; "coco-p" shows nothing rather than a flash of code.
 */
export function isCocoPlanLang(lang: string): boolean {
  return lang.length >= "coco-p".length && COCO_PLAN_LANG.startsWith(lang);
}
