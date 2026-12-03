export type AssetSource = string | { src: string };

/**
 * Resolve imported static image/asset values across bundlers:
 * Vite/Vitest yields a string URL while Next.js yields StaticImageData ({ src }).
 */
export function resolveAssetUrl(asset: AssetSource): string {
    return typeof asset === 'string' ? asset : asset.src;
}
