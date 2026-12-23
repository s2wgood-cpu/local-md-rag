// Palette, projection constants, color and 3D camera math.
export const CATEGORY_PALETTE_DARK = [
  "#4C9AFF",
  "#2EC4B6",
  "#A78BFA",
  "#E5A93B",
  "#E86A6A",
  "#38BDF8",
  "#34D399",
  "#F472B6",
  "#FB923C",
  "#818CF8"
];

export const CATEGORY_PALETTE_LIGHT = [
  "#1D63D8",
  "#0F8C80",
  "#6D4CC9",
  "#B7791F",
  "#C93B3B",
  "#0284C7",
  "#059669",
  "#DB2777",
  "#EA580C",
  "#4F46E5"
];

export const DEFAULT_YAW = 0.48;
export const DEFAULT_PITCH = 0.36;
export const DEFAULT_FOCAL = 1450;
export const DEFAULT_LAYER_DEPTH = 155;
export const PITCH_LIMIT = 1.25;
export const NEAR_PLANE = 65;
export const NEAR_FADE_END = 210;
export const Z_OFFSET_MIN = -1200;
export const Z_OFFSET_MAX = 1350;

export const STRATA = [
  { index: 0, key: "core", label: "Core / MOC", mult: -1.35 },
  { index: 1, key: "project", label: "Projects", mult: -0.35 },
  { index: 2, key: "knowledge", label: "Knowledge", mult: 0.55 },
  { index: 3, key: "archive", label: "Archive", mult: 1.45 }
];

export function hashString(str) {
  var h = 2166136261;
  var s = String(str || "");
  for (var i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function clamp(v, min, max) {
  return v < min ? min : v > max ? max : v;
}

export function nowMs() {
  var _g = typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : null);
  if (_g && _g.performance && typeof _g.performance.now === "function") {
    return _g.performance.now();
  }
  return Date.now();
}

export function hexToRgba(hex, alpha) {
  if (!hex || hex.charAt(0) !== "#") return "rgba(139, 155, 180, " + alpha + ")";
  var clean = hex.slice(1);
  if (clean.length === 3) {
    clean = clean[0] + clean[0] + clean[1] + clean[1] + clean[2] + clean[2];
  }
  var n = parseInt(clean, 16);
  var r = (n >> 16) & 255;
  var g = (n >> 8) & 255;
  var b = n & 255;
  return "rgba(" + r + ", " + g + ", " + b + ", " + alpha + ")";
}

export function getThemeColors(theme) {
  if (theme === "light") {
    return {
      isLight: true,
      canvas: "#F5F6F8",
      gridDot: "rgba(85, 101, 122, 0.19)",
      vignette: "rgba(29, 99, 216, 0.04)",
      ink: "#16202A",
      inkMuted: "#55657A",
      inkFaint: "rgba(85, 101, 122, 0.72)",
      labelBg: "rgba(255, 255, 255, 0.92)",
      labelBgPriority: "rgba(255, 255, 255, 0.96)",
      labelBorder: "rgba(60, 85, 120, 0.24)",
      edgeBase: "rgba(60, 85, 120, 0.15)",
      edgeActive: "rgba(29, 99, 216, 0.82)",
      bridge: "#0F8C80",
      bridgeBase: "rgba(15, 140, 128, 0.26)",
      bridgeActive: "rgba(15, 140, 128, 0.90)",
      ringStroke: "rgba(60, 85, 120, 0.14)",
      ringLabel: "rgba(60, 85, 120, 0.68)",
      cobalt: "#1D63D8",
      teal: "#0F8C80",
      violet: "#6D4CC9",
      amber: "#B7791F",
      coral: "#C93B3B",
      nodeStroke: "#FFFFFF",
      nodeHaloBorder: "rgba(22, 32, 42, 0.18)",
      catPalette: CATEGORY_PALETTE_LIGHT
    };
  }
  return {
    isLight: false,
    canvas: "#0D1117",
    gridDot: "rgba(139, 155, 180, 0.14)",
    vignette: "rgba(76, 154, 255, 0.05)",
    ink: "#E6EDF5",
    inkMuted: "#9BAAC2",
    inkFaint: "rgba(155, 170, 194, 0.62)",
    labelBg: "rgba(13, 17, 23, 0.84)",
    labelBgPriority: "rgba(13, 17, 23, 0.92)",
    labelBorder: "rgba(148, 178, 224, 0.28)",
    edgeBase: "rgba(148, 178, 224, 0.13)",
    edgeActive: "rgba(120, 182, 255, 0.82)",
    bridge: "#2EC4B6",
    bridgeBase: "rgba(46, 196, 182, 0.26)",
    bridgeActive: "rgba(46, 196, 182, 0.90)",
    ringStroke: "rgba(148, 178, 224, 0.13)",
    ringLabel: "rgba(148, 178, 224, 0.56)",
    cobalt: "#4C9AFF",
    teal: "#2EC4B6",
    violet: "#A78BFA",
    amber: "#E5A93B",
    coral: "#E86A6A",
    nodeStroke: "#0D1117",
    nodeHaloBorder: "rgba(230, 237, 245, 0.18)",
    catPalette: CATEGORY_PALETTE_DARK
  };
}

