// Window lifecycle tests do not install bundles or start Python/Next services.
export const installBundle = () => new Promise(() => {});
export const bundleConfig = () => { throw new Error('Unexpected runtime launch'); };
export const startupRuntime = () => { throw new Error('Unexpected installed runtime'); };
export const verifiedInstalledManifest = async () => null;
