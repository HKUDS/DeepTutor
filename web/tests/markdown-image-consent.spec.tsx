import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import MarkdownImage, { isExternalImageSource } from "@/components/common/MarkdownImage";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it("asks again when the source changes", () => {
  const view = render(<MarkdownImage src="https://one.example/img" alt="chart" />);
  fireEvent.click(screen.getByRole("button"));
  expect(screen.getByRole("img")).toBeInTheDocument();
  view.rerender(<MarkdownImage src="https://two.example/img" alt="chart" />);
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByRole("button")).toBeInTheDocument();
  expect(isExternalImageSource("/local/chart.png")).toBe(false);
});
