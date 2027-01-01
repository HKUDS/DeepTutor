import { describe, expect, it } from "vitest";

import { formatBytes as formatLibraryBytes } from "@/components/reading/library/shared";
import { formatBytes as formatAttachmentBytes } from "@/lib/doc-attachments";
import { formatBytes as formatMemoryBytes } from "@/components/settings/MemoryUsageItem";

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

  it("uses the displayed precision at the GB boundary", () => {
    const gib = 1024 ** 3;
    expect(formatAttachmentBytes(gib - 1)).toBe("1.0 GB");
    expect(formatAttachmentBytes(gib - 1024 ** 2 / 4)).toBe("1023.8 MB");
    expect(formatLibraryBytes(gib - 1024 ** 2 / 4)).toBe("1.0 GB");
  });

  it("settings memory usage", () => {
    const mib = 1024 * 1024;
    expect(formatMemoryBytes(512 * mib)).toBe("512 MB");
    expect(formatMemoryBytes(1023.4 * mib)).toBe("1023 MB");
    expect(formatMemoryBytes(1023.5 * mib)).toBe("1.0 GB");
    expect(formatMemoryBytes(1024 * mib - 1)).toBe("1.0 GB");
    expect(formatMemoryBytes(1.5 * 1024 * mib)).toBe("1.5 GB");
  });
});
