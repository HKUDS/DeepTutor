import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AddMaterialsDialog } from "@/components/reading/library/AddMaterialsDialog";

const mock = vi.hoisted(() => ({
  getSupportedFormats: vi.fn(),
  uploadMaterial: vi.fn(),
  createWorkspace: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("@/components/watching/WatchingBrowser", () => ({
  WatchingBrowser: () => null,
}));

vi.mock("@/lib/reading-api", () => ({
  getSupportedFormats: mock.getSupportedFormats,
  uploadMaterial: mock.uploadMaterial,
}));

vi.mock("@/lib/reading-workspace-api", () => ({
  addReadingWorkspaceMaterial: vi.fn(),
  checkReadingDuplicates: vi.fn().mockResolvedValue([]),
  createReadingWorkspace: mock.createWorkspace,
  importReadingUrls: vi.fn(),
  listReadingLibraryMaterials: vi.fn(),
  readingContentId: vi.fn().mockResolvedValue(""),
}));

const LIMIT_MESSAGE =
  "Larger than the {{limit}} limit for a single file. Remove it to continue.";

function chooseFiles(container: HTMLElement, files: File[]) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]');
  if (!input) throw new Error("file input missing");
  fireEvent.change(input, { target: { files } });
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.getSupportedFormats.mockResolvedValue({
    extensions: [".pdf"],
    max_bytes: 1024,
    raw_view_extensions: [],
  });
  mock.uploadMaterial.mockResolvedValue({ material_id: "small" });
  mock.createWorkspace.mockResolvedValue({ workspace_id: "workspace-1" });
});

describe("Reading Add Materials size limit (#3151)", () => {
  it("flags an oversized file on selection and never uploads it", async () => {
    const onDone = vi.fn();
    const { container } = render(
      <AddMaterialsDialog mode="create" onClose={vi.fn()} onDone={onDone} />,
    );
    await waitFor(() => expect(mock.getSupportedFormats).toHaveBeenCalled());

    chooseFiles(container, [
      new File(["x".repeat(2048)], "huge.pdf", { type: "application/pdf" }),
      new File(["tiny"], "small.pdf", { type: "application/pdf" }),
    ]);

    expect(await screen.findByText(LIMIT_MESSAGE)).toBeInTheDocument();
    const submit = screen.getByRole("button", {
      name: "Create and start reading",
    });
    expect(submit).toBeDisabled();
    fireEvent.click(submit);
    expect(mock.uploadMaterial).not.toHaveBeenCalled();

    // Removing the oversized file is enough to continue with the rest.
    fireEvent.click(screen.getAllByRole("button", { name: "Remove" })[0]);
    expect(screen.queryByText(LIMIT_MESSAGE)).toBeNull();
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);

    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(mock.uploadMaterial).toHaveBeenCalledTimes(1);
    expect(mock.uploadMaterial.mock.calls[0][0].name).toBe("small.pdf");
  });

  it("leaves uploads to the server when the limit cannot be loaded", async () => {
    mock.getSupportedFormats.mockRejectedValue(new Error("offline"));
    const { container } = render(
      <AddMaterialsDialog mode="create" onClose={vi.fn()} onDone={vi.fn()} />,
    );
    await waitFor(() => expect(mock.getSupportedFormats).toHaveBeenCalled());

    chooseFiles(container, [
      new File(["x".repeat(2048)], "huge.pdf", { type: "application/pdf" }),
    ]);

    expect(await screen.findByText("huge.pdf")).toBeInTheDocument();
    expect(screen.queryByText(LIMIT_MESSAGE)).toBeNull();
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Create and start reading" }),
      ).toBeEnabled(),
    );
  });
});
