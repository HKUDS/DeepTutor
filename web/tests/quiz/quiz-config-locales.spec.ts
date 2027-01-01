import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { expect, it } from "vitest";

const root = path.resolve(process.cwd(), "locales");
const KEYS = [
  "Enter a whole number from {{min}} to {{max}}.",
  "{{types}} types selected. Enter at least {{min}} so each type gets a question.",
  "Mimic Paper needs a source. Upload a PDF, enter the server folder of a parsed paper, or attach a document to your message.",
  "Using the document attached to your message as the paper.",
  "Using {{name}} as the paper.",
  "Using {{name}}, attached to your message, as the paper.",
  "Using {{name}}, attached to your message. The parsed folder is not used while a PDF is attached.",
  "Using {{name}}, chosen here. The PDF attached to your message is not the paper.",
  "Using the parsed folder as the paper.",
  "Drag a divider, or focus it and press the arrow keys.",
  "Enter a valid count to set the type mix.",
  "Adjust {{left}} and {{right}}",
];
const fields = (text: string) => (text.match(/{{\w+}}/g) ?? []).sort();

const languages = readdirSync(root, { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name);

it.each(languages)("%s has the quiz settings copy", (language) => {
  const copy = JSON.parse(
    readFileSync(path.join(root, language, "app.json"), "utf8"),
  ) as Record<string, string>;
  for (const key of KEYS) {
    expect(copy[key], key).toBeTruthy();
    expect(fields(copy[key])).toEqual(fields(key));
    if (language !== "en") expect(copy[key]).not.toBe(key);
  }
});
