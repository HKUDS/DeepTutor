import { describe, expect, it } from "vitest";

import { formatBytes as formatLibraryBytes } from "@/components/reading/library/shared";
import { formatBytes as formatAttachmentBytes } from "@/lib/doc-attachments";

// 1048575 bytes is 1023.999 KB: picking the unit before rounding printed it as 1024 KB.
describe("formatBytes moves to MB when the KB value rounds to 1024", () => {
  it("doc attachments", () => {
    expect(formatAttachmentBytes(1536)).toBe("1.5 KB");
    expect(formatAttachmentBytes(1024 * 1024 - 52)).toBe("1023.9 KB");
    expect(formatAttachmentBytes(1024 * 1024 - 1)).toBe("1.0 MB");
  });

  it("reading library", () => {
    expect(formatLibraryBytes(1024 * 1024 - 513)).toBe("1023 KB");
    expect(formatLibraryBytes(1024 * 1024 - 512)).toBe("1.0 MB");
    expect(formatLibraryBytes(1024 * 1024 - 1)).toBe("1.0 MB");
  });
});
