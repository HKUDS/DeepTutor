import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AddMaterialsDialog } from "@/components/reading/library/AddMaterialsDialog";

const mock = vi.hoisted(() => ({
  uploadMaterial: vi.fn(),
  createWorkspace: vi.fn(),
  addMaterial: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/watching/WatchingBrowser", () => ({
  WatchingBrowser: () => null,
}));
vi.mock("@/lib/reading-api", () => ({
  getSupportedFormats: vi.fn().mockResolvedValue({ extensions: [], max_bytes: 0 }),
  uploadMaterial: mock.uploadMaterial,
}));
vi.mock("@/lib/reading-workspace-api", () => ({
  addReadingWorkspaceMaterial: mock.addMaterial,
  checkReadingDuplicates: vi.fn().mockResolvedValue([]),
  createReadingWorkspace: mock.createWorkspace,
  importReadingUrls: vi.fn(),
  listReadingLibraryMaterials: vi.fn(),
  readingContentId: vi.fn().mockResolvedValue(""),
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

async function choose(container: HTMLElement, ...names: string[]) {
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: names.map((name) => new File(["x"], name)) },
  });
  await screen.findByText(names[0]);
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.createWorkspace.mockResolvedValue({ workspace_id: "w1" });
  mock.addMaterial.mockResolvedValue({ workspace_id: "w1" });
});

describe("importing while the server hangs or fails", () => {
  it("sends one upload however often the button is pressed", async () => {
    const upload = deferred<{ material_id: string }>();
    mock.uploadMaterial.mockReturnValue(upload.promise);
    const onDone = vi.fn();
    const { container } = render(
      <AddMaterialsDialog mode="create" onClose={vi.fn()} onDone={onDone} />,
    );
    await choose(container, "a.pdf");
    const submit = screen.getByRole("button", { name: "Create and start reading" });
    fireEvent.click(submit);
    fireEvent.click(submit);

    expect(submit).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(mock.uploadMaterial).toHaveBeenCalledTimes(1);

    await act(async () => upload.resolve({ material_id: "m1" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(mock.createWorkspace).toHaveBeenCalledTimes(1);
  });

  it("keeps the files and allows a retry after a failure", async () => {
    mock.uploadMaterial
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ material_id: "m1" });
    const onDone = vi.fn();
    const { container } = render(
      <AddMaterialsDialog mode="create" onClose={vi.fn()} onDone={onDone} />,
    );
    await choose(container, "a.pdf");
    const submit = screen.getByRole("button", { name: "Create and start reading" });
    fireEvent.click(submit);

    expect(await screen.findByText("offline")).toBeInTheDocument();
    expect(screen.getByText("a.pdf")).toBeInTheDocument();
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(mock.createWorkspace).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["create", undefined],
    ["add", "w1"],
  ] as const)("stops the %s flow once the dialog is cancelled", async (mode, workspaceId) => {
    const upload = deferred<{ material_id: string }>();
    mock.uploadMaterial.mockReturnValue(upload.promise);
    const onDone = vi.fn();
    const { container, unmount } = render(
      <AddMaterialsDialog
        mode={mode}
        workspaceId={workspaceId}
        // Every host unmounts the dialog when it is cancelled.
        onClose={() => unmount()}
        onDone={onDone}
      />,
    );
    await choose(container, "a.pdf", "b.pdf");
    fireEvent.click(
      screen.getByRole("button", {
        name: mode === "create" ? "Create and start reading" : "Add to a collection",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await act(async () => {
      upload.resolve({ material_id: "m1" });
      await new Promise((done) => setTimeout(done, 0));
    });
    expect(mock.uploadMaterial).toHaveBeenCalledTimes(1);
    expect(mock.createWorkspace).not.toHaveBeenCalled();
    expect(mock.addMaterial).not.toHaveBeenCalled();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("does not open a collection whose creation outlived the dialog", async () => {
    const create = deferred<{ workspace_id: string }>();
    mock.uploadMaterial.mockResolvedValue({ material_id: "m1" });
    mock.createWorkspace.mockReturnValue(create.promise);
    const onDone = vi.fn();
    const { container, unmount } = render(
      <AddMaterialsDialog mode="create" onClose={vi.fn()} onDone={onDone} />,
    );
    await choose(container, "a.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Create and start reading" }));
    await waitFor(() => expect(mock.createWorkspace).toHaveBeenCalled());
    unmount();

    await act(async () => create.resolve({ workspace_id: "w1" }));
    expect(onDone).not.toHaveBeenCalled();
  });
});
