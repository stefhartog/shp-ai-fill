# Plan: a Photoshop connection for AI Fill

Status: steps 1–4 done and confirmed live in Photoshop (the .ccx installs through Creative Cloud Desktop). Next: step 5, release v0.3.0. Windows only, since Photoshop has no Linux version.

## Goal

Add **Photoshop** as a third connection next to PhotoCraft and Standalone in Settings & Info:

- **Get** takes the active Photoshop document.
- **Send** gives the result back as one undo step: Crop & Expand changes the canvas and adds one layer;
  Patch Fill only adds the layer.

This matches what the PhotoCraft connection does today (`photocraft_bridge.Bridge.send_expand`).

## Approach: AI Fill gets its own plugin, built from Portrait Tools' plugin

Portrait Tools' "Skin Tools Connector" (`shp-portrait-tools/plugins/photoshop`, version 0.1.14) can't be
used as it is:

- **Fixed address:** its manifest only allows `localhost:18765`.
- **Pairing:** it pairs with Skin Tools.
- **Send:** its only send job adds Skin Tools layer groups.

So AI Fill gets a separate plugin with its own ID. Both plugins can be installed at the same time, and
each app releases on its own.

What is copied, and what is new:

| Part | Source in Portrait Tools | In AI Fill |
|---|---|---|
| Pairing, token storage (DPAPI), job queue, chunked transfer, loopback checks | `shared/photoshop.py` (`Broker`, `handle_http`) | Copied to `src/shp_ai_fill/shared/photoshop.py`, like the other shared copies |
| Panel: connect, pair, poll, status, job replay guard, document checks (`marker`, `target`) | `plugins/photoshop/main.js`, `index.html`, `protocol.js` | Copied to `plugins/photoshop/`, renamed, with the Skin Tools jobs removed |
| Get | `capture` (raw tiles + an ICC file the user picks, or a PNG copy) | New, simpler capture (see "Colour" below) |
| Send | `apply` (layer groups, masks, Hue lookup) | New `expand` job: canvas change + one layer |
| Host-free plugin tests | `tests/photoshop_plugin.cjs` | Copied, reduced to the AI Fill jobs |

**Fixed values:**
- Plugin ID: `shp.ai-fill.connector`.
- Panel name: "AI Fill Connector".
- Address: `http://localhost:18768`, the worker port. It's fixed in the manifest, so a changed `ports.fill`
  in `launcher.json` won't work with Photoshop. The page will say so.

## Colour

AI Fill works in 8-bit sRGB: `expand.to_srgb` converts every picture on load. So the plugin can let
Photoshop do both colour conversions:

- **Get:** make a temporary flattened copy, convert it to sRGB 8-bit in Photoshop, read its pixels, then
  close it. There's no ICC file to pick in the panel, which Portrait Tools needs for its exact 16-bit
  capture. The PNG-copy ICC problem doesn't apply either.
- **Send:** put the result into a temporary sRGB 8-bit document, then duplicate that layer into the
  original. Photoshop converts it to the original's profile and bit depth, as PhotoCraft does with
  `layer.copyToDocument`.

The original document is never converted. A 16-bit document gets back a layer made from 8-bit pixels,
which is the same as with PhotoCraft today.

## Steps

One step at a time, each with its own commit and its own live check in Photoshop.

1. **Connection and pairing**
   - Copy the broker and add the `/api/photoshop/*` routes to `server.Handler`, outside `LOCK`.
   - Add `photoshop` to `CONNECTIONS`.
   - Settings & Info gets "Photoshop (Windows)" plus a pairing code and Revoke, copied from Portrait Tools'
     Settings & Info.
   - Copy the plugin with only `status`.
   - Live check: load the plugin with UXP Developer Tool, pair it, and see AI Fill report it connected.
2. **Get**
   - Add the `capture` job (sRGB 8-bit copy, raw tiles).
   - `server.api_fetch` loads it like a PhotoCraft picture, with `source_kind: "photoshop"`.
   - Live check: a disposable 8-bit and a 16-bit document, Adobe RGB and sRGB.
3. **Send**
   - Add the `expand` job with signed margins plus the RGBA layer, as one history step (`suspendHistory`,
     as Portrait Tools does).
   - The document must not have changed since Get: same size and history marker, as in `target()`.
   - Patch Fill sends with zero margins.
   - Live check: expand, crop, mixed, Patch Fill, and one Undo restoring the original.
4. **Package and install**
   - Build `shp.ai-fill.connector_PS.ccx` and keep it under `plugins/releases/<version>/` (outside the plugin folder, so a package never contains older packages); build it with UXP Developer Tool > Package.
   - Attach it to the GitHub release.
   - README: open the `.ccx` with Creative Cloud Desktop to install it.
   - The installer itself stays unchanged.
5. **Release** as v0.3.0, when you say so.

## Loading the plugin during development

1. Install **UXP Developer Tool** from Creative Cloud Desktop (All apps), and start Photoshop.
2. In UXP Developer Tool: **Add Plugin**, choose `plugins/photoshop/manifest.json` in this repository,
   then **Load** (Photoshop shows it under Plugins > AI Fill Connector).
3. In AI Fill: Settings & Info > Connection > **Photoshop**, **Create pairing code**, and enter the code in
   the panel within 2 minutes.
4. The panel says "Connected to AI Fill", and the setup check in Settings & Info shows Photoshop as ready.
   AI Fill must be the one from this branch, on its default port 18768.

## To check live (unknown until tried in Photoshop)

- **Crop beyond the canvas:** whether `document.crop` with bounds outside the canvas both enlarges and
  crops in one call. If not, use `resizeCanvas` followed by `crop`.
- **Layer position:** whether a layer duplicated into a document of the same size keeps its position.
- **Background layer:** how a document whose only layer is "Background" behaves when its canvas is
  enlarged. The new layer covers the added area either way.
- **Transparent documents:** planned to be refused with a clear message, as Portrait Tools does. The
  alternative is to flatten them first.

## Needed from you

- Photoshop 28.0 or later (the version Portrait Tools targets), and UXP Developer Tool for loading the
  plugin during steps 1–3.
- Disposable test documents only, until step 3 passes.
