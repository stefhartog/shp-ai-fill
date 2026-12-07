/* Pure checks shared by the connector and its host-free tests. Copied from shp-portrait-tools'
   plugins/photoshop/protocol.js; packTile is its padTile, reduced to the 8-bit copy AI Fill reads. */
"use strict";
const AiFillProtocol = (() => {
    const VERSION = 1, CHUNK = 2 * 1024 * 1024, MAX_PIXELS = 40000000;
    const identifier = /^[a-zA-Z0-9_-]{1,80}$/;
    function check(condition, message) { if (!condition) throw new Error(message); }
    function dimensions(width, height) {
        check(Number.isInteger(width) && Number.isInteger(height) && width > 0 && height > 0 &&
            width * height <= MAX_PIXELS, "Invalid canvas; maximum 40 megapixels.");
    }
    function rows(width, components, depth) {
        const row = width * components * depth / 8;
        check(Number.isInteger(row) && row > 0 && row <= CHUNK, "Canvas row exceeds transfer limit.");
        return Math.max(1, Math.floor(CHUNK / row));
    }
    /* One 8-bit tile of the converted copy as packed RGB. Opaque only: transparent areas are refused, never
       filled with white (as in Portrait Tools). */
    function packTile(image, data, bounds, width, top, height) {
        check(image.componentSize === 8 && image.colorSpace === "RGB" && [3, 4].includes(image.components),
            "Unexpected Photoshop pixel format.");
        check(Number.isInteger(bounds.left) && Number.isInteger(bounds.top) &&
            Number.isInteger(bounds.right) && Number.isInteger(bounds.bottom) &&
            bounds.right - bounds.left === image.width && bounds.bottom - bounds.top === image.height &&
            data.length === image.width * image.height * image.components, "Invalid pixel bounds.");
        check(bounds.left === 0 && bounds.right === width && bounds.top === top && bounds.bottom === top + height,
            "The document has transparent areas; AI Fill needs an opaque picture. Fill or flatten a copy first.");
        const output = new Uint8Array(width * height * 3);
        if (image.components === 3) { output.set(data); return output; }
        for (let p = 0, q = 0; p < data.length; p += 4, q += 3) {
            check(data[p + 3] === 255,
                "The document has transparent areas; AI Fill needs an opaque picture. Fill or flatten a copy first.");
            output[q] = data[p]; output[q + 1] = data[p + 1]; output[q + 2] = data[p + 2];
        }
        return output;
    }
    return {VERSION, CHUNK, MAX_PIXELS, check, dimensions, identifier, rows, packTile};
})();
if (typeof module !== "undefined") module.exports = AiFillProtocol;
