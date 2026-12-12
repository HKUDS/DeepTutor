import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import LanguageScript from "@/components/LanguageScript";
import { APP_LANGUAGES, normalizeLanguage } from "@/i18n/languages";
function paint() {
  const html = renderToStaticMarkup(<LanguageScript />);
  const script = html.match(/<script[^>]*>([\s\S]*)<\/script>/)?.[1];
  expect(script).toBeTruthy();
  new Function(script!)();
}
it.each([...APP_LANGUAGES.map(({ code }) => code), "ar-SA", "AR_eg", "Arabic", "العربية", "zh_Hant_TW", "zh-HK", "zh_TW", "unknown", "__proto__", "<script>"])(
  "paints the normalized locale for %s", value => {
    localStorage.setItem("deeptutor-language", value);
    paint();
    const language = normalizeLanguage(value);
    expect(document.documentElement.lang).toBe(language);
    expect(document.documentElement.dir).toBe(language === "ar" ? "rtl" : "ltr");
    expect(localStorage.getItem("deeptutor-language")).toBe(value);
  },
);
it("restores LTR after Arabic and handles missing or blocked storage", () => {
  localStorage.setItem("deeptutor-language", "ar"); paint();
  localStorage.setItem("deeptutor-language", "zh"); paint();
  expect(document.documentElement.dir).toBe("ltr");
  localStorage.clear(); paint();
  expect(document.documentElement.lang).toBe("en");
  vi.spyOn(localStorage, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  paint(); expect(document.documentElement.lang).toBe("en");
});
it("does not access authentication cookies or the URL", () => {
  expect(renderToStaticMarkup(<LanguageScript />)).not.toMatch(/cookie|location|history|dt_token/);
});

it("only reads the exact public language key and never changes browser storage", () => {
  const read = vi.spyOn(localStorage, "getItem").mockReturnValue("ar");
  const writes = [
    vi.spyOn(localStorage, "setItem"),
    vi.spyOn(localStorage, "removeItem"),
    vi.spyOn(localStorage, "clear"),
    vi.spyOn(sessionStorage, "getItem"),
    vi.spyOn(sessionStorage, "setItem"),
    vi.spyOn(sessionStorage, "removeItem"),
    vi.spyOn(sessionStorage, "clear"),
    vi.spyOn(document, "cookie", "get"),
    vi.spyOn(document, "cookie", "set"),
    vi.spyOn(window.history, "replaceState"),
    vi.spyOn(window.history, "pushState"),
  ];
  paint();
  expect(read.mock.calls).toEqual([["deeptutor-language"]]);
  for (const access of writes) expect(access).not.toHaveBeenCalled();
  expect(document.documentElement.lang).toBe("ar");
  expect(document.documentElement.dir).toBe("rtl");
});
