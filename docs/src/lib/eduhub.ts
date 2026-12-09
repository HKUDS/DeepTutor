import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

export interface EduHubSkill {
  slug: string;
  owner: string;
  owner_id: number;
  collaborators: string[];
  name: string;
  name_zh?: string;
  summary: string;
  summary_zh?: string;
  category: string;
  tags: string[];
  version: string;
  license: string;
  repo_url?: string;
  install_hint?: string;
  skill_markdown: string;
  source_path: string;
}

export function loadEduHubSkills(): EduHubSkill[] {
  const skillsRoot = path.resolve(process.cwd(), "../eduhub/skills");
  const skills: EduHubSkill[] = [];

  let owners: string[] = [];
  try {
    owners = readdirSync(skillsRoot, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name)
      .sort();
  } catch {
    return skills;
  }

  for (const ownerDir of owners) {
    const dirPath = path.join(skillsRoot, ownerDir);
    const files = readdirSync(dirPath, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith(".json"))
      .map((entry) => entry.name)
      .sort();

    for (const file of files) {
      const fullPath = path.join(dirPath, file);
      const raw = JSON.parse(readFileSync(fullPath, "utf8"));
      skills.push({
        slug: String(raw.slug || file.replace(/\.json$/, "")),
        owner: String(raw.owner || ownerDir),
        owner_id: Number(raw.owner_id || 0),
        collaborators: Array.isArray(raw.collaborators) ? raw.collaborators.map(String) : [],
        name: String(raw.name || raw.slug),
        name_zh: raw.name_zh ? String(raw.name_zh) : undefined,
        summary: String(raw.summary || ""),
        summary_zh: raw.summary_zh ? String(raw.summary_zh) : undefined,
        category: String(raw.category || "other"),
        tags: Array.isArray(raw.tags) ? raw.tags.map(String) : [],
        version: String(raw.version || "1.0.0"),
        license: String(raw.license || "Apache-2.0"),
        repo_url: raw.repo_url ? String(raw.repo_url) : undefined,
        install_hint: raw.install_hint ? String(raw.install_hint) : undefined,
        skill_markdown: String(raw.skill_markdown || ""),
        source_path: `eduhub/skills/${ownerDir}/${file}`,
      });
    }
  }

  return skills;
}
