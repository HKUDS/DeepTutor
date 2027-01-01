import assert from "node:assert/strict";
import test from "node:test";

import { previewKindFor } from "../components/chat/preview/previewerFor";

test("video attachments use the native video preview", () => {
  assert.equal(previewKindFor({ filename: "lesson.mp4" }), "video");
  assert.equal(
    previewKindFor({
      filename: "generated-file",
      mimeType: "video/webm",
    }),
    "video",
  );
  assert.equal(previewKindFor({ filename: "clip.MOV" }), "video");
});

test("audio attachments use the native audio preview", () => {
  assert.equal(previewKindFor({ filename: "lesson.mp3" }), "audio");
  assert.equal(previewKindFor({ filename: "clip.WAV" }), "audio");
  assert.equal(
    previewKindFor({
      filename: "generated-file",
      mimeType: "audio/mpeg",
    }),
    "audio",
  );
  assert.equal(
    previewKindFor({ filename: "recording.webm", mimeType: "audio/webm" }),
    "audio",
  );
  assert.equal(
    previewKindFor({ filename: "clip.ogg", mimeType: "video/ogg" }),
    "video",
  );
});

test("Office attachments retain their format-specific fallback renderers", () => {
  assert.equal(previewKindFor({ filename: "report.DOCX" }), "docx");
  assert.equal(previewKindFor({ filename: "report.docm" }), "docx");
  assert.equal(
    previewKindFor({
      filename: "attachment",
      mimeType:
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }),
    "docx",
  );

  assert.equal(previewKindFor({ filename: "slides.pptx" }), "office-text");
  assert.equal(previewKindFor({ filename: "slides.ppt" }), "office-text");
  assert.equal(previewKindFor({ filename: "legacy.doc" }), "office-text");

  assert.equal(previewKindFor({ filename: "budget.XLSX" }), "xlsx");
  assert.equal(previewKindFor({ filename: "budget.xlsm" }), "xlsx");
  assert.equal(previewKindFor({ filename: "legacy.xls" }), "office-text");
});

test("HTML files use the sandboxed HTML preview instead of the code view", () => {
  assert.equal(previewKindFor({ filename: "lesson.html" }), "html");
  assert.equal(previewKindFor({ filename: "lesson.HTM" }), "html");
  assert.equal(
    previewKindFor({ filename: "generated-file", mimeType: "text/html" }),
    "html",
  );
});
