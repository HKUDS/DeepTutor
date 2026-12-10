import { act, render, screen, waitFor, fireEvent } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import i18n from "i18next";
import { useTranslation } from "react-i18next";
import * as loader from "@/i18n/init";
import { formatDate, getLocale } from "@/lib/datetime";
import { readStoredLanguage, writeStoredLanguage } from "@/context/app-shell-storage";
import { I18nProvider } from "@/i18n/I18nProvider";
function Content() {
  const { t } = useTranslation();
  return <span data-testid="copy">{t("Retry")}</span>;
}
function tree(language: string, enabled = true) {
  return <I18nProvider language={language} enabled={enabled}><Content /></I18nProvider>;
}
beforeEach(async () => {
  await i18n.changeLanguage("en");
  document.documentElement.lang = "en";
  document.documentElement.dir = "ltr";
});
it("loads Arabic and restores English/Chinese direction repeatedly", async () => {
  const view = render(tree("ar"));
  for (const language of ["ar", "en", "zh", "ar", "zh-tw", "en"]) {
    view.rerender(tree(language));
    await waitFor(() => {
      expect(document.documentElement.lang).toBe(language);
      expect(document.documentElement.dir).toBe(language === "ar" ? "rtl" : "ltr");
      expect(screen.getByTestId("copy")).toHaveTextContent(i18n.t("Retry"));
    });
    expect(i18n.hasResourceBundle(language, "app")).toBe(true);
    if (language === "ar") expect(screen.getByTestId("copy").textContent).toMatch(/[\u0600-\u06ff]/);
  }
});
it("ignores an Arabic load that finishes after a newer Chinese selection", async () => {
  const original = loader.ensureLanguage;
  let release!: () => void;
  vi.spyOn(loader, "ensureLanguage").mockImplementation(language => language === "ar"
    ? new Promise<void>(resolve => { release = resolve; }) : original(language));
  const view = render(tree("ar"));
  expect(screen.queryByTestId("copy")).not.toBeInTheDocument();
  view.rerender(tree("zh"));
  await waitFor(() => expect(document.documentElement.lang).toBe("zh"));
  await act(async () => release());
  expect(document.documentElement.lang).toBe("zh");
  expect(document.documentElement.dir).toBe("ltr");
  expect(i18n.language).toBe("zh");
});
it("waits for preference hydration and offers retry after a failed load", async () => {
  const original = loader.ensureLanguage;
  const ensure = vi.spyOn(loader, "ensureLanguage").mockRejectedValueOnce(new Error("offline")).mockImplementation(original);
  const view = render(tree("ar", false));
  expect(ensure).not.toHaveBeenCalled();
  view.rerender(tree("ar"));
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button"));
  await waitFor(() => expect(document.documentElement.lang).toBe("ar"));
  expect(screen.getByTestId("copy")).toBeInTheDocument();
});

it("persists Arabic, English and Chinese and formats Arabic Gregorian dates", () => {
  for (const language of ["ar", "en", "zh", "ar"] as const) {
    writeStoredLanguage(language);
    expect(readStoredLanguage()).toBe(language);
    expect(localStorage.getItem("deeptutor-language")).toBe(language);
  }
  const date = new Date("2026-12-10T12:00:00Z");
  expect(new Intl.DateTimeFormat(getLocale("ar")).resolvedOptions().calendar).toBe("gregory");
  expect(formatDate(date, "ar", { year: "numeric", timeZone: "UTC" })).toBe("٢٠٢٦");
});
