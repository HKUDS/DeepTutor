// Ambient typing for the Prism language id list that `react-syntax-highlighter`
// ships. The package has no `exports` map, so the deep import works at runtime
// but `@types/react-syntax-highlighter` does not describe it. Used by
// `tests/note-prism-languages.spec.ts` to keep the notes grammar table a superset
// of what the chat renderer can highlight.

declare module "react-syntax-highlighter/dist/esm/languages/prism/supported-languages" {
  const languages: string[];
  export default languages;
}
