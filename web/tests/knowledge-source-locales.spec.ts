import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";

const root = path.resolve(process.cwd(), "locales");
const KEYS = [
  "Remove this source?",
  "Future syncs stop. Files already imported stay in this knowledge base but no longer update. You can delete them from the Files tab.",
  "Enter a repository as owner/name, such as HKUDS/DeepTutor, or its GitHub URL.",
  "{{min}} to {{max}}. Higher values follow links further from the start page.",
  "Enter a whole number from {{min}} to {{max}}.",
  "The Library ID can only contain digits. A username or group name does not work here.",
];
const fields = (text: string) => (text.match(/{{\w+}}/g) ?? []).sort();

const languages = readdirSync(root, { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name);

it.each(languages)("%s has the knowledge source copy", (language) => {
  const copy = JSON.parse(
    readFileSync(path.join(root, language, "app.json"), "utf8"),
  ) as Record<string, string>;
  for (const key of KEYS) {
    expect(copy[key], key).toBeTruthy();
    expect(fields(copy[key])).toEqual(fields(key));
    if (language !== "en") expect(copy[key]).not.toBe(key);
  }
});
