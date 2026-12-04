import { GraduationCap } from "lucide-react";
import {
  kbSupportsLinkedFolders,
  type KbDetailSection,
  type KnowledgeBase,
} from "@/lib/knowledge-helpers";

/** The knowledge-base detail tabs plus CoCo's 「导入一讲」. */
export type CocoKbSection = KbDetailSection | "lessons";

export const LESSONS_CHROME = { label: "导入一讲", Icon: GraduationCap };

/** Ordinary indexed KBs get the lesson-import tab right after Files. */
export function withLessonSection(
  sections: KbDetailSection[],
  kb: KnowledgeBase,
): CocoKbSection[] {
  if (!kbSupportsLinkedFolders(kb) || kb.read_only) return sections;
  const at = sections.indexOf("files") + 1;
  return [...sections.slice(0, at), "lessons", ...sections.slice(at)];
}
