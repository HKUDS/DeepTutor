import test from "node:test";
import assert from "node:assert/strict";

import { filenameFromDisposition } from "../lib/content-disposition";

test("a quoted filename may contain a semicolon", () => {
  assert.equal(
    filenameFromDisposition('attachment; filename="report;v2.pdf"'),
    "report;v2.pdf",
  );
  assert.equal(
    filenameFromDisposition(
      'attachment; filename="quarterly report; final.xlsx"; filename*=UTF-8\'\'final.xlsx',
    ),
    "final.xlsx",
  );
});

test("quoted-pair escapes survive", () => {
  assert.equal(
    filenameFromDisposition('attachment; filename="say \\"hi\\".txt"'),
    'say "hi".txt',
  );
  assert.equal(
    filenameFromDisposition('attachment; filename="back\\\\slash.txt"'),
    "back\\slash.txt",
  );
});

test("RFC 5987 spelling wins over the plain fallback", () => {
  assert.equal(
    filenameFromDisposition(
      'attachment; filename="fallback.txt"; filename*=UTF-8\'\'%E4%B8%AD%E6%96%87.txt',
    ),
    "中文.txt",
  );
});

test("RFC 5987 language tags are accepted", () => {
  assert.equal(
    filenameFromDisposition(
      "attachment; filename*=UTF-8'en'%E4%B8%AD%E6%96%87.txt",
    ),
    "中文.txt",
  );
  assert.equal(
    filenameFromDisposition(
      'attachment; filename="fallback.txt"; filename*=utf-8\'fr\'rapport%20final.pdf',
    ),
    "rapport final.pdf",
  );
  // A non-UTF-8 charset still falls back to the quoted plain name.
  assert.equal(
    filenameFromDisposition(
      'attachment; filename="ok.txt"; filename*=ISO-8859-1\'\'caf%E9.txt',
    ),
    "ok.txt",
  );
});

test("a malformed RFC 5987 name falls back to the quoted filename", () => {
  assert.equal(
    filenameFromDisposition('attachment; filename="ok.txt"; filename*=UTF-8\'\'bad%ZZ'),
    "ok.txt",
  );
});

test("an unquoted filename is still accepted", () => {
  assert.equal(
    filenameFromDisposition("attachment; filename=plain.txt"),
    "plain.txt",
  );
  assert.equal(
    filenameFromDisposition("attachment; filename = spaced.txt"),
    "spaced.txt",
  );
});

test("a missing or unusable filename uses the fallback", () => {
  assert.equal(filenameFromDisposition(null), "export");
  assert.equal(filenameFromDisposition("attachment"), "export");
  assert.equal(filenameFromDisposition('attachment; filename=""'), "export");
  assert.equal(filenameFromDisposition("attachment; filename="), "export");
  assert.equal(filenameFromDisposition(null, "chat"), "chat");
});

test("only complete parameters outside quoted values can supply filenames", () => {
  const nested = "one; filename*=UTF-8'en'report.pdf";
  assert.equal(filenameFromDisposition(`attachment; filename="${nested}"`), nested);
  assert.equal(
    filenameFromDisposition('attachment; x-filename="wrong"; filename="right"'),
    "right",
  );
  assert.equal(filenameFromDisposition('attachment; filename="broken'), "export");
});
