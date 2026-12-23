import test from "node:test";
import assert from "node:assert/strict";
import {
  CATEGORY_PALETTE_DARK,
  CATEGORY_PALETTE_LIGHT,
  STRATA,
  hashString,
  clamp,
  nowMs,
  hexToRgba,
  getThemeColors,
} from "../../src/local_md_rag/ui_assets/graph-math.js";

test("palettes and strata constants are populated", () => {
  assert.ok(CATEGORY_PALETTE_DARK.length >= 8);
  assert.equal(CATEGORY_PALETTE_DARK.length, CATEGORY_PALETTE_LIGHT.length);
  assert.equal(STRATA.length, 4);
  assert.deepEqual(
    STRATA.map((s) => s.key),
    ["core", "project", "knowledge", "archive"]
  );
});

test("hashString is deterministic unsigned 32-bit FNV-1a", () => {
  assert.equal(hashString("abc"), hashString("abc"));
  assert.notEqual(hashString("abc"), hashString("abd"));
  assert.equal(hashString(""), hashString(null));
  assert.ok(hashString("test-note.md") >= 0);
  assert.ok(hashString("test-note.md") <= 0xffffffff);
});

test("clamp bounds values cleanly", () => {
  assert.equal(clamp(5, 0, 10), 5);
  assert.equal(clamp(-2, 0, 10), 0);
  assert.equal(clamp(42, 0, 10), 10);
});

test("nowMs returns finite positive number", () => {
  const t = nowMs();
  assert.equal(typeof t, "number");
  assert.ok(Number.isFinite(t) && t >= 0);
});

test("hexToRgba supports 6-hex, 3-hex, and invalid fallback", () => {
  assert.equal(hexToRgba("#4C9AFF", 0.5), "rgba(76, 154, 255, 0.5)");
  assert.equal(hexToRgba("#fff", 0.25), "rgba(255, 255, 255, 0.25)");
  assert.equal(hexToRgba("invalid", 0.8), "rgba(139, 155, 180, 0.8)");
});

test("getThemeColors returns matching light and dark themes", () => {
  const light = getThemeColors("light");
  const dark = getThemeColors("dark");
  assert.equal(light.isLight, true);
  assert.equal(dark.isLight, false);
  assert.equal(light.catPalette, CATEGORY_PALETTE_LIGHT);
  assert.equal(dark.catPalette, CATEGORY_PALETTE_DARK);
});
