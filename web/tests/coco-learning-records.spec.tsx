import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { LearningDashboard } from "@/components/learning/LearningDashboard";
vi.mock("next/navigation", () => ({
  usePathname: () => "/learning",
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en" } }),
}));
vi.mock("@/components/learning/LearningCreateMenu", () => ({
  LearningCreateMenu: () => null,
}));
vi.mock("@/components/learning/LearningWays", () => ({
  LearningWays: () => null,
}));
vi.mock("@/hooks/useLearningIndex", () => ({
  useLearningIndex: () => ({
    loading: false,
    failed: [],
    retry: vi.fn(),
    sources: {
      books: [],
      mastery: [],
      watching: [],
      reading: [
        {
          workspace_id: "w1",
          title: "Q10 videos",
          created_at: 1,
          updated_at: 5,
          content_workspace_id: "",
        },
      ],
      practice: [
        {
          id: 1,
          question: "A bank question",
          created_at: 1,
          updated_at: 9,
          content_workspace_id: "",
        },
      ],
    },
  }),
}));
it("hides questions in the full list", () => {
  render(<LearningDashboard />);
  expect(screen.getByText("Q10 videos")).toBeTruthy();
  expect(screen.queryByText("A bank question")).toBeNull();
});

it("sends the 练习 filter to the practice page instead of listing questions", () => {
  render(<LearningDashboard />);
  fireEvent.click(screen.getByRole("button", { name: "Practice" }));
  expect(screen.queryByText("A bank question")).toBeNull();
  expect(screen.queryByText("navigation.noResults")).toBeNull();
  expect(
    screen.getByRole("link", { name: /Open/ }).getAttribute("href"),
  ).toContain("/learning/practice");
});
