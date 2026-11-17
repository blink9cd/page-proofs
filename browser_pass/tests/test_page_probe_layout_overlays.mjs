// The in-page probe's small_target detector, over a target whose tap area is a pseudo-element
// laid over it: a `::before` or `::after` absolutely placed against the target, which takes the
// target's taps, so a target drawn smaller than 24px can still be one anyone can tap.
//
// What this suite covers. When such an overlay counts (generated, displayed, taking taps,
// absolutely positioned, and placed against the target itself, which is so only when the
// target is positioned), when it does not (each of those missing, or a size that is not a
// length), that the size measured is the larger of the two boxes on each side and is the size
// reported, and that the fault plant is still caught on a page that gives every button such an
// overlay.
//
// What is faked is page_probe_test_helpers.mjs's header: each test states the boxes and the
// pseudo-element styles it assumes, while the target's own `position` comes from jsdom's real
// cascade. That an engine reports an overlay's used size as these tests state it is the live
// suite's question: samples/site/clean.html holds such a target, and must report nothing.
import assert from "node:assert/strict";
import test from "node:test";

import {
  CONFIG,
  loadProbe,
  rect,
  VIEWPORT,
} from "./page_probe_test_helpers.mjs";

/** A rendered overlay of the given size, absolutely placed: the shape the detector counts. */
const overlay = (width, height) => ({
  content: '""',
  display: "block",
  position: "absolute",
  width,
  height,
});

/** The small targets of a page whose every `pseudo` computes to `style`. */
const smallTargetsWith = ({ head = "", body, pseudo = "::after", style }) =>
  loadProbe({
    head,
    body,
    pseudoOf: (element, asked) => (asked === pseudo ? style : null),
  }).run("layout").smallTargets;

const POSITIONED = "<style>button { position: relative }</style>";
const SMALL_BUTTON = `<button data-box="0 0 20 16">*</button>`;

test("a positioned target whose ::after overlay is 24px or more is not small", () => {
  assert.deepEqual(
    smallTargetsWith({
      head: POSITIONED,
      body: SMALL_BUTTON,
      style: overlay("24px", "30.5px"),
    }),
    [],
  );
});

test("a ::before overlay counts as an ::after one does", () => {
  assert.deepEqual(
    smallTargetsWith({
      head: POSITIONED,
      body: SMALL_BUTTON,
      pseudo: "::before",
      style: overlay("24px", "24px"),
    }),
    [],
  );
});

test("an overlay under 24px leaves the target small, reported at the larger size", () => {
  assert.deepEqual(
    smallTargetsWith({
      head: POSITIONED,
      body: SMALL_BUTTON,
      style: overlay("22px", "20px"),
    }),
    ["body>button:1 22x20"],
  );
});

test("each side is the larger of the target's and the overlay's", () => {
  // Wider than the button and shorter: the width is the overlay's, the height the button's.
  assert.deepEqual(
    smallTargetsWith({
      head: POSITIONED,
      body: SMALL_BUTTON,
      style: overlay("40px", "10px"),
    }),
    ["body>button:1 40x16"],
  );
  // An overlay smaller than the button on both sides changes nothing.
  assert.deepEqual(
    smallTargetsWith({
      head: POSITIONED,
      body: `<button data-box="0 0 30 16">*</button>`,
      style: overlay("12px", "12px"),
    }),
    ["body>button:1 30x16"],
  );
});

test("an overlay on a static target is placed against something else, and does not count", () => {
  for (const head of ["", "<style>button { position: static }</style>"]) {
    assert.deepEqual(
      smallTargetsWith({
        head,
        body: SMALL_BUTTON,
        style: overlay("44px", "44px"),
      }),
      ["body>button:1 20x16"],
      head || "the default position",
    );
  }
});

test("every target position but static anchors the overlay", () => {
  for (const position of ["relative", "absolute", "fixed", "sticky"]) {
    assert.deepEqual(
      smallTargetsWith({
        head: `<style>button { position: ${position} }</style>`,
        body: SMALL_BUTTON,
        style: overlay("44px", "44px"),
      }),
      [],
      position,
    );
  }
});

test("a pseudo-element that is not a placed, tappable box does not count", () => {
  const big = overlay("44px", "44px");
  const notCounted = {
    "content none": { ...big, content: "none" },
    "display none": { ...big, display: "none" },
    "in the flow": { ...big, position: "static" },
    "relatively placed": { ...big, position: "relative" },
    "fixed, so placed against the viewport": { ...big, position: "fixed" },
    "taking no taps": { ...big, pointerEvents: "none" },
    "unseen, so taking no taps": { ...big, visibility: "hidden" },
  };
  for (const [reason, style] of Object.entries(notCounted)) {
    assert.deepEqual(
      smallTargetsWith({ head: POSITIONED, body: SMALL_BUTTON, style }),
      ["body>button:1 20x16"],
      reason,
    );
  }
});

test("a size that is not a length in px is not read", () => {
  for (const [width, height] of [
    ["auto", "44px"],
    ["44px", "auto"],
    ["50%", "44px"],
    ["", "44px"],
  ]) {
    assert.deepEqual(
      smallTargetsWith({
        head: POSITIONED,
        body: SMALL_BUTTON,
        style: overlay(width, height),
      }),
      ["body>button:1 20x16"],
      `${width} by ${height}`,
    );
  }
});

test("the exemptions still hold for a target with an overlay", () => {
  // A visually-hidden box with a big overlay is still exempt, never measured at the overlay.
  assert.deepEqual(
    smallTargetsWith({
      head: POSITIONED,
      body: `<button data-box="0 0 1 1">*</button>`,
      style: overlay("44px", "10px"),
    }),
    [],
  );
});

test("the small_target plant is caught where every button carries an anchored overlay", () => {
  // The page tries to place every button and lay a big overlay over each; the plant forces
  // itself static, so its overlay is placed against something else and does not count.
  const page = loadProbe({
    head: "<style>button { position: relative !important }</style>",
    boxOf: (element) =>
      element.hasAttribute(CONFIG.plantAttribute)
        ? rect(0, VIEWPORT.height - 10, 10, 10)
        : null,
    pseudoOf: () => overlay("44px", "44px"),
  });
  assert.equal(page.run("plant").small_target, true);
  const planted = page.document.querySelector(
    `[${CONFIG.plantAttribute}="small_target"]`,
  );
  assert.equal(page.window.getComputedStyle(planted).position, "static");
  assert.deepEqual(page.run("layout").smallTargets, [
    `body>button:1${CONFIG.plantMark}small_target 10x10`,
  ]);
});
