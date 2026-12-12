import { expect, it } from "vitest";
import { ensureLanguage, initI18n } from "@/i18n/init";
import arabic from "@/locales/ar/app.json";

it("loads actual Arabic copy and selects every Arabic plural category", async () => {
  const i18n = initI18n();
  await ensureLanguage("ar");
  await i18n.changeLanguage("ar");
  expect(i18n.t("common.save")).toBe("حفظ");
  const rules = new Intl.PluralRules("ar");
  for (const count of [0, 1, 2, 3, 11, 100]) {
    const key = `{{count}} books_${rules.select(count)}` as keyof typeof arabic;
    expect(i18n.t("{{count}} books", { count })).toBe(
      arabic[key].replaceAll("{{count}}", String(count)),
    );
  }
  await ensureLanguage("zh");
  await i18n.changeLanguage("zh");
  expect(i18n.t("common.save")).toBe("保存");
  await ensureLanguage("zh-tw");
  await i18n.changeLanguage("zh-tw");
  expect(i18n.resolvedLanguage).toBe("zh-tw");
  expect(i18n.t("Apply changes")).toBe("應用更改");
  await i18n.changeLanguage("en");
  expect(i18n.t("common.save")).toBe("Save");
  await i18n.changeLanguage("ar");
  expect(i18n.t("common.save")).toBe("حفظ");
});
