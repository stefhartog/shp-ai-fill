/* Pure checks shared by the connector and its host-free tests. Copied from shp-portrait-tools'
   plugins/photoshop/protocol.js; Get and Send (later steps) add their own checks here. */
"use strict";
const AiFillProtocol = (() => {
    const VERSION = 1, CHUNK = 2 * 1024 * 1024, MAX_PIXELS = 40000000;
    const identifier = /^[a-zA-Z0-9_-]{1,80}$/;
    function check(condition, message) { if (!condition) throw new Error(message); }
    function dimensions(width, height) {
        check(Number.isInteger(width) && Number.isInteger(height) && width > 0 && height > 0 &&
            width * height <= MAX_PIXELS, "Invalid canvas; maximum 40 megapixels.");
    }
    return {VERSION, CHUNK, MAX_PIXELS, check, dimensions, identifier};
})();
if (typeof module !== "undefined") module.exports = AiFillProtocol;
