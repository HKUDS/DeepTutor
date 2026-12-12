import { APP_LANGUAGES } from "@/i18n/languages";

/** Paint the stored public UI preference before hydration, like ThemeScript. */
export default function LanguageScript() {
  const supported = JSON.stringify(APP_LANGUAGES.map(({ code }) => code));
  const languageScript = `
    (function() {
      var lang = 'en';
      try {
        var stored = localStorage.getItem('deeptutor-language');
        var code = typeof stored === 'string' ? stored.trim().toLowerCase().replace(/_/g, '-') : '';
        var aliases = {
          'arabic': 'ar', 'العربية': 'ar',
          'chinese': 'zh', '简体中文': 'zh', '中文': 'zh',
          'traditional chinese': 'zh-tw', '繁體中文': 'zh-tw', '繁体中文': 'zh-tw',
          'french': 'fr', 'german': 'de', 'deutsch': 'de', 'ukrainian': 'uk',
          'polish': 'pl', 'polski': 'pl', 'portuguese': 'pt', 'português': 'pt',
          'vietnamese': 'vi', 'tiếng việt': 'vi', 'japanese': 'ja',
          'turkish': 'tr', 'türkçe': 'tr', 'korean': 'ko', '한국어': 'ko',
          'italian': 'it', 'italiano': 'it', 'hungarian': 'hu', 'magyar': 'hu'
        };
        var base = code.split('-', 1)[0];
        if (code === 'zh-tw' || code === 'zh-hk' || code === 'zh-mo' || code.indexOf('zh-hant') === 0) {
          lang = 'zh-tw';
        } else if (Object.prototype.hasOwnProperty.call(aliases, code)) {
          lang = aliases[code];
        } else {
          lang = ({cn: 'zh', ua: 'uk', jp: 'ja'})[base] || base;
        }
      } catch (e) { /* Storage can be disabled; retain the server default. */ }
      if (${supported}.indexOf(lang) === -1) lang = 'en';
      document.documentElement.lang = lang;
      document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr';
    })();
  `;
  return <script dangerouslySetInnerHTML={{ __html: languageScript }} suppressHydrationWarning />;
}
