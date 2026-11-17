// The in-page probe's tap size: the size small_target measures a target at. It is a bare
// function expression, as the probe's other files are; the driver (pass_probe.py) and the JS
// suites' helper hand it to page_probe.js.
//
// A target's tap size is, on each side, the larger of its own box and the box of any
// `::before` / `::after` overlay anchored to it: one that is generated (content not none),
// displayed and seen, taking pointer events, and absolutely placed against the target itself,
// which is so only when the target is positioned (its `position` is not static). An overlay
// placed against anything else (an ancestor, the viewport) is not the target's hit area, so it
// does not count. Its size is the `width` and `height` an engine resolves for a generated,
// absolutely placed box, which is its used size in px; a value that is not a px length (`auto`,
// a percentage) is not read. A transform on the overlay is not read either: its layout size is
// what counts, so a scaled overlay is measured unscaled.
/**
 * @param {Element} element
 * @param {{width: number, height: number}} box
 * @returns {{width: number, height: number}}
 */
(element, box) => {
  const PSEUDO_ELEMENTS = ["::before", "::after"];
  const PX_LENGTH = /^\d+(?:\.\d+)?px$/;

  /**
   * The overlay `pseudo` lays over `element`, or null when it is not a placed, tappable box.
   * @param {string} pseudo
   * @returns {{width: number, height: number} | null}
   */
  const overlayOf = (pseudo) => {
    const style = getComputedStyle(element, pseudo);
    const placed =
      style.content !== "none" &&
      style.display !== "none" &&
      style.visibility === "visible" &&
      style.pointerEvents !== "none" &&
      style.position === "absolute";
    if (
      !placed ||
      !PX_LENGTH.test(style.width) ||
      !PX_LENGTH.test(style.height)
    )
      return null;
    return { width: parseFloat(style.width), height: parseFloat(style.height) };
  };

  let { width, height } = box;
  // A static target is no overlay's containing block, so nothing laid over it is its own.
  if (getComputedStyle(element).position === "static") return { width, height };
  for (const pseudo of PSEUDO_ELEMENTS) {
    const overlay = overlayOf(pseudo);
    if (!overlay) continue;
    width = Math.max(width, overlay.width);
    height = Math.max(height, overlay.height);
  }
  return { width, height };
};
