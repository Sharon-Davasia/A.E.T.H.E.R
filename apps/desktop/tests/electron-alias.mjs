/**
 * Loader alias: resolve the 'electron' package to the inert test stub
 * (P5-N16, P0-4).  Registered via `node:module`'s `register()` in the test
 * entry BEFORE the production modules are imported.
 */
const stubUrl = new URL('./electron-stub.mjs', import.meta.url).href;

export async function resolve(specifier, context, next) {
  if (specifier === 'electron') {
    return { url: stubUrl, shortCircuit: true };
  }
  return next(specifier, context);
}
