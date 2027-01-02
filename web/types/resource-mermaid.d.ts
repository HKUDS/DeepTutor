// This bundled entry keeps resource preview configuration isolated from chat.
declare module "mermaid/dist/mermaid.esm.mjs" {
  const mermaid: typeof import("mermaid").default;
  export default mermaid;
}
