import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import i18next from "i18next";

function findSpanishCatalog(): string {
  let dir = __dirname;
  for (let i = 0; i < 8; i++) {
    const candidate = path.join(dir, "locales", "es", "app.json");
    if (fs.existsSync(candidate) && fs.existsSync(path.join(path.dirname(candidate), "common.json"))) return candidate;
    dir = path.dirname(dir);
  }
  throw new Error("could not locate locales/es/app.json");
}

const catalog = JSON.parse(
  fs.readFileSync(findSpanishCatalog(), "utf8"),
) as Record<string, string>;

test("Spanish app catalog covers English keys and preserves interpolation variables", () => {
  const english = JSON.parse(
    fs.readFileSync(path.join(path.dirname(findSpanishCatalog()), "../en/app.json"), "utf8"),
  ) as Record<string, string>;
  const variables = (text: string) =>
    [...text.matchAll(/\{\{\s*([^}]+?)\s*\}\}/g)].map((match) => match[1]).sort();
  for (const [key, source] of Object.entries(english)) {
    assert.ok(catalog[key]?.trim(), `Missing Spanish translation: ${key}`);
    assert.deepEqual(variables(catalog[key]), variables(source), `Interpolation mismatch: ${key}`);
  }
  for (const key of Object.keys(catalog)) {
    if (key in english) continue;
    // Spanish has a CLDR "many" category that English does not have.
    assert.ok(key.endsWith("_many"), `Unexpected Spanish key: ${key}`);
    const source = english[key.replace(/_many$/, "_other")];
    assert.equal(typeof source, "string", `Missing plural source: ${key}`);
    assert.deepEqual(variables(catalog[key]), variables(source), `Plural interpolation mismatch: ${key}`);
  }
});

test("Spanish activity labels describe actions in progress", () => {
  assert.equal(catalog["Reading skill"], "Consultando una habilidad");
  assert.equal(catalog["Reading source"], "Consultando una fuente");
  assert.equal(catalog["Writing file"], "Escribiendo un archivo");
  assert.equal(catalog["Listing files"], "Listando archivos");
  assert.equal(catalog["Writing note"], "Escribiendo una nota");
  assert.equal(catalog["Saving memory"], "Guardando en memoria");
  assert.equal(catalog["Brainstorming"], "Lluvia de ideas");
});

test("Spanish catalog rejects known context-free machine translations", () => {
  const text = Object.values(catalog).join("\n");
  const forbidden = [
    "TRAPO",
    "Máster en Derecho",
    "Maestría en Derecho",
    "computadora portátil",
    "fogonadura",
    "rebaja",
    "Códice",
    "punto final",
    "incrustación",
    "próxima sucursal",
  ];
  for (const fragment of forbidden) {
    assert.equal(
      text.toLocaleLowerCase("es").includes(fragment.toLocaleLowerCase("es")),
      false,
      `Found rejected machine translation: ${fragment}`,
    );
  }
});

test("Spanish UI uses the informal second person consistently", () => {
  const text = Object.values(catalog).join("\n");
  for (const formal of [
    "usted",
    "haga clic",
    "seleccione",
    "ingrese",
    "compruebe",
    "espere",
    "libere",
    "empiece",
    "inténtelo",
    "siga",
  ]) {
    assert.equal(
      new RegExp(`\\b${formal}\\b`, "iu").test(text),
      false,
      `Found formal-address copy: ${formal}`,
    );
  }
});

test('Spanish technical labels keep their domain meaning', () => {
  assert.equal(catalog['Uncached input'], 'Entrada sin caché')
  assert.equal(catalog['Cache read'], 'Lectura de caché')
  assert.equal(catalog['Cache write'], 'Escritura en caché')
  assert.equal(catalog['Cache hit rate'], 'Tasa de aciertos de caché')
  assert.equal(catalog['Retry'], 'Reintentar')
  assert.equal(catalog['Play'], 'Reproducir')
  assert.equal(catalog['Open'], 'Abrir')
  assert.equal(catalog['Partners & Agents'], 'Compañeros y agentes')
  assert.equal(catalog['Partners and groups'], 'Compañeros y grupos')
  assert.equal(
    catalog['Mastery-based tutoring with a hard gate'],
    'Tutoría basada en el dominio con un umbral obligatorio'
  )
})

test('Spanish common catalog preserves keys and renders plural counts', async () => {
  const locales = path.dirname(path.dirname(findSpanishCatalog()))
  const common = JSON.parse(fs.readFileSync(path.join(locales, 'es/common.json'), 'utf8'))
  const english = JSON.parse(fs.readFileSync(path.join(locales, 'en/common.json'), 'utf8'))
  for (const [key, value] of Object.entries(common)) {
    if (key in catalog) assert.equal(catalog[key], value, `Namespace mismatch: ${key}`)
  }
  for (const [key, source] of Object.entries(english)) {
    assert.equal(typeof common[key], 'string', `Missing common translation: ${key}`)
    const variables = (text: string) =>
      [...text.matchAll(/\{\{\s*([^}]+?)\s*\}\}/g)].map(m => m[1]).sort()
    assert.deepEqual(variables(common[key]), variables(source as string), key)
  }
  const instance = i18next.createInstance()
  await instance.init({
    lng: 'es',
    fallbackLng: false,
    keySeparator: false,
    resources: { es: { translation: common } },
  })
  assert.equal(instance.t('{{count}} resources selected', { count: 1 }), '1 recurso seleccionado')
  assert.equal(instance.t('{{count}} resources selected', { count: 2 }), '2 recursos seleccionados')
  assert.equal(
    instance.t('{{count}} resources selected', { count: 1000000 }),
    '1000000 recursos seleccionados'
  )
})
