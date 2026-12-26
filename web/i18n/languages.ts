/** UI locales that have a selectable bundle. The bundles may fall back to English per key. */
export const APP_LANGUAGES = [
  { code: "en", labelKey: "language.english" },
  { code: "zh", labelKey: "language.chinese" },
  { code: "zh-tw", labelKey: "language.chinese_traditional" },
  { code: "es", labelKey: "language.spanish" },
  { code: "fr", labelKey: "language.french" },
  { code: "de", labelKey: "language.german" },
  { code: "uk", labelKey: "language.ukrainian" },
  { code: "pl", labelKey: "language.polish" },
  { code: "pt", labelKey: "language.portuguese" },
  { code: "vi", labelKey: "language.vietnamese" },
  { code: "ja", labelKey: "language.japanese" },
  { code: "tr", labelKey: "language.turkish" },
  { code: "ko", labelKey: "language.korean" },
  { code: "it", labelKey: "language.italian" },
  { code: "hu", labelKey: "language.hungarian" },
  { code: "ru", labelKey: "language.russian" },
] as const;

export type AppLanguage = (typeof APP_LANGUAGES)[number]["code"];

const SUPPORTED_CODES: ReadonlySet<string> = new Set(
  APP_LANGUAGES.map(({ code }) => code),
);

export function isAppLanguage(value: unknown): value is AppLanguage {
  return typeof value === "string" && SUPPORTED_CODES.has(value);
}

export function normalizeLanguage(value: unknown): AppLanguage {
  if (typeof value !== "string") return "en";
  const code = value.trim().toLowerCase().replaceAll("_", "-");
  if (
    code === "zh-tw" ||
    code === "zh-hk" ||
    code === "zh-mo" ||
    code.startsWith("zh-hant") ||
    code === "traditional chinese" ||
    code === "繁體中文" ||
    code === "繁体中文"
  ) {
    return "zh-tw";
  }
  const base = code.split("-", 1)[0];
  if (base === "zh" || base === "cn" || code === "chinese" || code === "简体中文" || code === "中文") return "zh";
  if (base === "es" || code === "spanish" || code === "español" || code === "espanol") return "es";
  if (base === "fr" || code === "french") return "fr";
  if (base === "de" || code === "german" || code === "deutsch") return "de";
  if (base === "uk" || base === "ua" || code === "ukrainian") return "uk";
  if (base === "pl" || code === "polish" || code === "polski") return "pl";
  if (base === "pt" || code === "portuguese" || code === "português") return "pt";
  if (base === "vi" || code === "vietnamese" || code === "tiếng việt") return "vi";
  if (base === "ja" || base === "jp" || code === "japanese") return "ja";
  if (base === "tr" || code === "turkish" || code === "türkçe") return "tr";
  if (base === "ko" || code === "korean" || code === "한국어") return "ko";
  if (base === "it" || code === "italian" || code === "italiano") return "it";
  if (base === "hu" || code === "hungarian" || code === "magyar") return "hu";
  if (base === "ru" || code === "russian" || code === "русский") return "ru";
  return "en";
}

/** Model output can use more languages than the app UI locale supports. */
export type ResponseLanguage =
  | "en"
  | "zh"
  | "zh-tw"
  | "ja"
  | "ko"
  | "es"
  | "fr"
  | "de"
  | "ru"
  | "pt"
  | "it"
  | "ar"
  | "pl"
  | "uk"
  | "ms"
  | "vi"
  | "tr"
  | "hi"
  | "hu"
  | "fa";
