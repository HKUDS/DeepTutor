/**
 * Solar-driven colour grade for the Nocturne theme.
 *
 * Nocturne is a single dark surface. Its tint, lift and dim follow the sun:
 * cool while it rises, neutral around solar noon, warm while it sets and
 * through the night. The grade never crosses into a light palette.
 *
 * The engine is deliberately pure so the same curve can drive the live app,
 * the login screen, and the still-frame/video exports.
 */

export type CircadianGrade = {
  /** OKLab-derived grade colour, consumed by the `color` blend layer. */
  color: string;
  /** Opacity of the grade tint. */
  opacity: number;
  /** Screen-blend lift, strongest around solar noon. */
  lift: number;
  /** Multiply-blend dim, strongest at night. */
  dim: number;
  /** Normalised solar intensity, 0 at night and 1 at the day's peak. */
  solar: number;
  /** Sun elevation in radians. */
  elevation: number;
};

export const DEFAULT_LATITUDE = 48.85;
export const TWILIGHT_START_DEGREES = -12;

const RAD = Math.PI / 180;

/**
 * Latitudes for the time zones the app is most likely to run in. The grade
 * only needs a plausible solar curve, not an ephemeris: a regional fallback
 * keeps the day/night rhythm sensible when the exact city is missing.
 */
const TIMEZONE_LATITUDE: Record<string, number> = {
  "Europe/Paris": 48.85,
  "Europe/London": 51.51,
  "Europe/Berlin": 52.52,
  "Europe/Stockholm": 59.33,
  "Europe/Madrid": 40.42,
  "Europe/Rome": 41.9,
  "Europe/Amsterdam": 52.37,
  "Europe/Zurich": 47.37,
  "Europe/Vienna": 48.21,
  "Europe/Warsaw": 52.23,
  "Europe/Lisbon": 38.72,
  "Europe/Dublin": 53.35,
  "Europe/Oslo": 59.91,
  "Europe/Helsinki": 60.17,
  "Europe/Athens": 37.98,
  "Europe/Moscow": 55.76,
  "Europe/Istanbul": 41.01,
  "America/New_York": 40.71,
  "America/Los_Angeles": 34.05,
  "America/Chicago": 41.88,
  "America/Denver": 39.74,
  "America/Toronto": 43.65,
  "America/Vancouver": 49.28,
  "America/Mexico_City": 19.43,
  "America/Sao_Paulo": -23.55,
  "America/Argentina/Buenos_Aires": -34.6,
  "Asia/Tokyo": 35.68,
  "Asia/Shanghai": 31.23,
  "Asia/Singapore": 1.35,
  "Asia/Seoul": 37.57,
  "Asia/Hong_Kong": 22.32,
  "Asia/Taipei": 25.03,
  "Asia/Bangkok": 13.76,
  "Asia/Jakarta": -6.21,
  "Asia/Kolkata": 22.57,
  "Asia/Dubai": 25.2,
  "Asia/Riyadh": 24.71,
  "Asia/Jerusalem": 31.77,
  "Asia/Karachi": 24.86,
  "Australia/Sydney": -33.87,
  "Australia/Melbourne": -37.81,
  "Australia/Brisbane": -27.47,
  "Australia/Perth": -31.95,
  "Pacific/Auckland": -36.85,
  "Pacific/Honolulu": 21.31,
  "Africa/Casablanca": 33.57,
  "Africa/Cairo": 30.04,
  "Africa/Lagos": 6.52,
  "Africa/Johannesburg": -26.2,
  "Africa/Nairobi": -1.29,
};

const REGION_LATITUDE: Record<string, number> = {
  Europe: 48.85,
  America: 40.71,
  Asia: 35.68,
  Australia: -33.87,
  Pacific: 21.31,
  Africa: 20,
  Atlantic: 40,
  Indian: -20,
  Antarctica: -70,
};

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function smoothstep(value: number): number {
  const t = clamp(value, 0, 1);
  return t * t * (3 - 2 * t);
}

export function latitudeForTimeZone(timeZone?: string | null): number {
  if (!timeZone) return DEFAULT_LATITUDE;
  const exact = TIMEZONE_LATITUDE[timeZone];
  if (exact !== undefined) return exact;
  const region = timeZone.split("/")[0];
  return REGION_LATITUDE[region] ?? DEFAULT_LATITUDE;
}

export function currentTimeZone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone ?? null;
  } catch {
    return null;
  }
}

function solarDeclinationAt(date: Date): number {
  const startOfYear = new Date(date.getFullYear(), 0, 0);
  const dayOfYear = (date.getTime() - startOfYear.getTime()) / 86_400_000;
  return -23.44 * Math.cos((2 * Math.PI / 365) * (dayOfYear + 10)) * RAD;
}

export function solarElevationAt(
  date: Date,
  latitude = DEFAULT_LATITUDE,
): number {
  const declination = solarDeclinationAt(date);
  const lat = latitude * RAD;
  const hours =
    date.getHours() + date.getMinutes() / 60 + date.getSeconds() / 3600;
  // The mock's solar noon sits at 12:30, which keeps the curve centred for
  // the Central European time zone the design was validated in.
  const hourAngle = (hours - 12.5) * 15 * RAD;
  const sinElevation =
    Math.sin(lat) * Math.sin(declination) +
    Math.cos(lat) * Math.cos(declination) * Math.cos(hourAngle);
  return Math.asin(clamp(sinElevation, -1, 1));
}

function maxSolarElevationAt(date: Date, latitude: number): number {
  const declination = solarDeclinationAt(date);
  const maxElevation = Math.cos(
    Math.abs(latitude * RAD - declination),
  );
  return Math.asin(clamp(maxElevation, -1, 1));
}

/**
 * Normalised solar intensity: 0 at or below -12° elevation, 1 at the day's
 * maximum. Twilight is stretched across the whole ramp so sunrise is never a
 * hard step at 06:00.
 */
export function solarIntensityAt(
  date: Date,
  latitude = DEFAULT_LATITUDE,
): number {
  const elevation = solarElevationAt(date, latitude);
  const start = TWILIGHT_START_DEGREES * RAD;
  const peak = maxSolarElevationAt(date, latitude);
  const span = Math.max(0.01, peak - start);
  return smoothstep((elevation - start) / span);
}

// OKLab -> sRGB, without the green/magenta detour a naive HSL mix produces.
function oklabToRgb(L: number, a: number, b: number): [number, number, number] {
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
  const s_ = L - 0.0894841775 * a - 1.291485548 * b;
  const l = l_ ** 3;
  const m = m_ ** 3;
  const s = s_ ** 3;
  const r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
  const g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
  const bl = -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s;
  const gamma = (c: number) =>
    c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055;
  return [r, g, bl].map((c) =>
    clamp(Math.round(gamma(c) * 255), 0, 255),
  ) as [number, number, number];
}

function hexChannel(value: number): string {
  return clamp(value, 0, 255).toString(16).padStart(2, "0");
}

function oklabToHex(L: number, a: number, b: number): string {
  const [r, g, bl] = oklabToRgb(L, a, b);
  return `#${hexChannel(r)}${hexChannel(g)}${hexChannel(bl)}`;
}

function mixOklab(
  from: { L: number; a: number; b: number },
  to: { L: number; a: number; b: number },
  t: number,
) {
  return {
    L: from.L + (to.L - from.L) * t,
    a: from.a + (to.a - from.a) * t,
    b: from.b + (to.b - from.b) * t,
  };
}

const COOL = { L: 0.2, a: -0.055, b: -0.07 };
const NEUTRAL = { L: 0.2, a: 0, b: 0 };
const WARM = { L: 0.2, a: 0.055, b: 0.07 };

export function gradeColorForWarmth(warmth: number): string {
  const w = clamp(warmth, -1, 1);
  const colour =
    w < 0 ? mixOklab(NEUTRAL, COOL, -w) : mixOklab(NEUTRAL, WARM, w);
  return oklabToHex(colour.L, colour.a, colour.b);
}

export function circadianGradeAt(
  date: Date = new Date(),
  latitude = DEFAULT_LATITUDE,
): CircadianGrade {
  const solar = solarIntensityAt(date, latitude);
  const before = solarIntensityAt(
    new Date(date.getTime() - 10 * 60_000),
    latitude,
  );
  const after = solarIntensityAt(
    new Date(date.getTime() + 10 * 60_000),
    latitude,
  );
  const slope = after - before;
  const s = smoothstep(solar);
  const morning = clamp(slope * 120, 0, 1);
  // Warm when the sun is down or setting, cool while it climbs, neutral at
  // the top of the day.
  const warmth = clamp((1 - s) * (1 - 1.6 * morning), -1, 1);
  return {
    color: gradeColorForWarmth(warmth),
    opacity: 0.04 + 0.14 * (1 - s),
    lift: 0.08 * s,
    dim: 0.08 * (1 - s),
    solar,
    elevation: solarElevationAt(date, latitude),
  };
}

export function readCircadianGrade(date: Date = new Date()): CircadianGrade {
  return circadianGradeAt(date, latitudeForTimeZone(currentTimeZone()));
}

/**
 * Publish the grade as CSS custom properties. The layer itself is plain CSS,
 * so a theme switch can unmount it without leaving a stale blend on screen.
 */
export function applyCircadianGrade(
  root: HTMLElement,
  grade: CircadianGrade,
): void {
  root.style.setProperty("--circadian-color", grade.color);
  root.style.setProperty("--circadian-opacity", grade.opacity.toFixed(3));
  root.style.setProperty("--circadian-lift", grade.lift.toFixed(3));
  root.style.setProperty("--circadian-dim", grade.dim.toFixed(3));
}
