"use strict";
/* AI Fill Connector: pairs with the local AI Fill server and runs its jobs in Photoshop.
   Copied from shp-portrait-tools' Skin Tools Connector (connection, pairing, polling and the no-replay guard);
   the Skin Tools capture/apply jobs are replaced by AI Fill's own: "status" and "capture" (Get Image). */
const ps = require("photoshop"), uxp = require("uxp");
const P = require("./protocol.js");
const BASE = "http://localhost:18768/api/photoshop/";
const session = `ps-${Date.now()}-${Math.random().toString(36).slice(2)}`;
let token = null, connected = false, running = false, connecting = false;
let autoConnectEnabled = true, panelUnloaded = false;
let reconnectTimer = null, retryDelay = 1000, pollTimer = null, pollWake = null;
const MAX_RETRY_DELAY = 30000;
const handled = new Map(), captures = new Map();
const SRGB = "sRGB IEC61966-2.1";
const $ = id => document.getElementById(id);
function status(text) { if (!panelUnloaded) $("status").textContent = text; }

async function request(route, value, bytes) {
    const headers = {"X-SHP-Session": session};
    if (token) headers.Authorization = `Bearer ${token}`;
    const options = {method: value === undefined && bytes === undefined ? "GET" : "POST", headers};
    if (bytes !== undefined) {
        headers["Content-Type"] = "application/octet-stream";
        options.body = bytes;
    } else if (value !== undefined) {
        headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(value);
    }
    const response = await fetch(BASE + route, options);
    if (!response.ok) {
        const text = await response.text();
        throw new Error(`AI Fill HTTP ${response.status}: ${text.slice(0, 1000)}`);
    }
    return response.json();
}

/* What AI Fill shows about the active document; no checks, since status must work for any document. */
function describe(doc) {
    const depth = doc.bitsPerChannel === ps.constants.BitsPerChannelType.EIGHT ? 8 :
        doc.bitsPerChannel === ps.constants.BitsPerChannelType.SIXTEEN ? 16 :
        doc.bitsPerChannel === ps.constants.BitsPerChannelType.THIRTYTWO ? 32 : 0;
    return {index: doc.id, name: doc.name, width: doc.width, height: doc.height,
        mode: String(doc.mode), depth, profile: doc.colorProfileName || null};
}

/* Changes to the document since Get: the same check Portrait Tools uses before it sends. */
function marker(doc) {
    return JSON.stringify([doc.id, doc.width, doc.height, String(doc.mode), doc.bitsPerChannel,
        doc.colorProfileName || "", doc.activeHistoryState.id, Array.from(doc.historyStates).map(state => state.id)]);
}

/* Get Image: a temporary flattened copy converted to 8-bit sRGB in Photoshop, read in tiles and closed again.
   The document itself is not converted or changed. */
async function capture(job) {
    captures.clear();
    const EIGHT = ps.constants.BitsPerChannelType.EIGHT;
    const {info, before, tiles} = await ps.core.executeAsModal(async context => {
        P.check(!context.isCancelled, "AI Fill Get Image cancelled.");
        P.check(ps.app.documents.length > 0, "Open a document in Photoshop first.");
        const doc = ps.app.activeDocument;
        P.dimensions(doc.width, doc.height);
        P.check(doc.bitsPerChannel !== ps.constants.BitsPerChannelType.THIRTYTWO,
            "32-bit documents are not supported; use a 16-bit or 8-bit copy.");
        P.check(!doc.quickMaskMode, "Leave Quick Mask before using Get Image.");
        const info = describe(doc), before = marker(doc);
        let copy, registered = false;
        try {
            copy = await doc.duplicate("AI Fill Get Image", true);
            P.check(copy && copy.id !== doc.id, "Photoshop did not create a separate copy.");
            await context.hostControl.registerAutoCloseDocument(copy.id);
            registered = true;
            if (copy.mode !== ps.constants.DocumentMode.RGB) await copy.changeMode(ps.constants.ChangeMode.RGB);
            if (copy.colorProfileName !== SRGB)
                await copy.convertProfile(SRGB, ps.constants.Intent.RELATIVECOLORIMETRIC, true);
            if (copy.bitsPerChannel !== EIGHT) copy.bitsPerChannel = EIGHT;
            P.check(copy.width === info.width && copy.height === info.height &&
                copy.mode === ps.constants.DocumentMode.RGB && copy.bitsPerChannel === EIGHT &&
                copy.colorProfileName === SRGB, "Photoshop did not convert the copy to 8-bit sRGB.");
            const rows = P.rows(info.width, 4, 8), tiles = [];
            for (let y = 0; y < info.height; y += rows) {
                P.check(!context.isCancelled, "AI Fill Get Image cancelled.");
                const height = Math.min(rows, info.height - y);
                const captured = await ps.imaging.getPixels({documentID: copy.id,
                    sourceBounds: {left: 0, top: y, right: info.width, bottom: y + height},
                    componentSize: 8, applyAlpha: false});
                try {
                    P.check(captured.level === 0, "Photoshop returned downsampled pixels.");
                    const data = await captured.imageData.getData();
                    tiles.push(P.packTile(captured.imageData, data, captured.sourceBounds, info.width, y, height));
                } finally { captured.imageData.dispose(); }
                context.reportProgress({value: (y + height) / info.height, commandName: "Reading the picture"});
            }
            return {info, before, tiles};
        } finally {
            if (copy && !context.isCancelled) {
                await copy.closeWithoutSaving();
                if (registered) await context.hostControl.unregisterAutoCloseDocument(copy.id);
            }
            if (Array.from(ps.app.documents).some(item => item.id === doc.id)) ps.app.activeDocument = doc;
        }
    }, {commandName: "AI Fill Get Image", timeOut: 1});
    let offset = 0;
    for (const tile of tiles) {
        P.check(connected, "Connection to AI Fill lost; Get Image cancelled.");
        await request(`chunk?request=${job.request}&name=pixels&offset=${offset}`, undefined, tile.buffer);
        offset += tile.byteLength;
        status(`Sending the picture to AI Fill ${Math.round(offset / (info.width * info.height * 3) * 100)}%`);
    }
    await ps.core.executeAsModal(async context => {
        P.check(!context.isCancelled, "AI Fill Get Image cancelled.");
        const doc = Array.from(ps.app.documents).find(item => item.id === info.index);
        P.check(doc && marker(doc) === before, "The document closed or changed during Get Image; Get Image again.");
    }, {commandName: "Check AI Fill Get Image", timeOut: 1});
    const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    captures.set(id, {info, marker: before});
    return {doc: {...info, marker: before, capture: id}};
}

async function perform(job) {
    P.check(job.protocol === P.VERSION && job.session === session && P.identifier.test(job.request),
        "Invalid command identity.");
    if (handled.has(job.request)) return handled.get(job.request);
    // Record before executing: even if reporting fails, this command is never rerun.
    handled.set(job.request, {error: "Command outcome uncertain; inspect the document. Not replayed."});
    let value;
    try {
        if (job.kind === "status") {
            const doc = await ps.core.executeAsModal(async context => {
                P.check(!context.isCancelled, "AI Fill status cancelled.");
                return ps.app.documents.length ? describe(ps.app.activeDocument) : null;
            }, {commandName: "Check AI Fill document", timeOut: 1});
            value = {result: {doc}};
        } else if (job.kind === "capture") value = {result: await capture(job)};
        else throw new Error("This AI Fill Connector does not support that command; update the connector.");
    } catch (error) {
        console.error(error);
        value = {error: String(error.message || error).slice(0, 2000)};
    }
    handled.set(job.request, value);
    while (handled.size > 32) handled.delete(handled.keys().next().value);
    return value;
}

function clearReconnectTimer() {
    if (reconnectTimer !== null) clearTimeout(reconnectTimer);
    reconnectTimer = null;
}

function stopConnectionTimers() {
    clearReconnectTimer();
    if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
        const wake = pollWake;
        pollWake = null;
        if (wake) wake();
    }
}

function waitForNextPoll() {
    return new Promise(resolve => {
        pollWake = resolve;
        pollTimer = setTimeout(() => {
            pollTimer = null;
            pollWake = null;
            resolve();
        }, 750);
    });
}

function connectionErrorStatus(error) {
    const match = String(error && error.message || error).match(/AI Fill HTTP (\d{3}):/);
    return match ? Number(match[1]) : null;
}

function scheduleReconnect(reason) {
    if (!autoConnectEnabled || panelUnloaded || reconnectTimer !== null) return;
    const delay = retryDelay;
    retryDelay = Math.min(retryDelay * 2, MAX_RETRY_DELAY);
    status(`${reason ? reason + "\n" : ""}Waiting for AI Fill. Retrying in ${Math.ceil(delay / 1000)}s.`);
    reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        void connect(true);
    }, delay);
}

function reportConnectionFailure(error) {
    const code = connectionErrorStatus(error);
    const message = String(error && error.message || error);
    if (code !== null && code < 500 && !(code === 400 && /session expired/i.test(message))) {
        if (code === 401 || code === 403) {
            status("AI Fill rejected the saved pairing. If it was forgotten, create a new pairing code in AI Fill and pair again.");
        } else {
            status(`AI Fill rejected the connector (HTTP ${code}). Update AI Fill or the connector; the pairing was not changed.`);
        }
        return;
    }
    scheduleReconnect(message);
}

async function savedToken() {
    const secure = uxp.storage.secureStorage;
    if (secure.length === 0) return null;
    const value = await secure.getItem("ai-fill-token");
    if (!value || value.length === 0) return null;
    return typeof value === "string" ? value : String.fromCharCode(...value);
}

async function loop() {
    if (running) return;
    running = true;
    try {
        while (connected && !panelUnloaded) {
            const job = await request("poll");
            if (!connected || panelUnloaded) break;
            if (job) {
                const value = await perform(job);
                // Never replay a mutation on a lost reply. AI Fill exposes request status for inspection.
                await request("reply", {request: job.request, value});
                status(value.error || "Connected to AI Fill. Use Get Image in AI Fill.");
            }
            await waitForNextPoll();
        }
    } catch (error) {
        connected = false;
        captures.clear();
        console.error(error);
        if (autoConnectEnabled && !panelUnloaded) {
            reportConnectionFailure(new Error(`Connection lost; nothing is replayed. ${error.message || String(error)}`));
        }
    } finally { running = false; }
}

async function connect(automatic = false) {
    if (panelUnloaded) return;
    if (!automatic) {
        autoConnectEnabled = true;
        retryDelay = 1000;
        clearReconnectTimer();
    }
    if (!autoConnectEnabled || connected || running || connecting) return;
    connecting = true;
    let readingCredential = false;
    try {
        if (!token) {
            readingCredential = true;
            const saved = await savedToken();
            readingCredential = false;
            if (panelUnloaded || !autoConnectEnabled) return;
            if (!token && saved) token = saved;
        }
        if (!token) {
            status("Not paired with AI Fill yet. In AI Fill choose the Photoshop connection, create a pairing code and enter it here.");
            return;
        }
        await request("hello", {session, protocol: P.VERSION, capabilities: ["capture-srgb8-v1"]});
        if (panelUnloaded || !autoConnectEnabled) return;
        connected = true;
        retryDelay = 1000;
        status("Connected to AI Fill. Use Get Image in AI Fill.");
        void loop();
    } catch (error) {
        console.error(error);
        if (panelUnloaded || !autoConnectEnabled) return;
        if (readingCredential) {
            status(`Cannot read the saved AI Fill pairing: ${error.message || String(error)}. Pair again if needed.`);
        } else {
            reportConnectionFailure(error);
        }
    } finally { connecting = false; }
}

function action(id, callback) {
    $(id).onclick = async () => {
        $(id).disabled = true;
        try { await callback(); }
        catch (error) { console.error(error); status(error.message || String(error)); }
        finally { $(id).disabled = false; }
    };
}
action("pair", async () => {
    P.check(!running, "Disconnect before pairing again.");
    P.check(!connecting, "Wait for the current connection attempt to finish.");
    const response = await request("pair", {code: $("code").value.trim()});
    token = response.token;
    await uxp.storage.secureStorage.setItem("ai-fill-token", token);
    $("code").value = "";
    await connect();
});
action("connect", connect);
action("disconnect", async () => {
    autoConnectEnabled = false;
    connected = false;
    stopConnectionTimers();
    status("Disconnected. Click Connect / resume to reconnect; use Forget pairing in AI Fill to remove the pairing.");
});

function unloadPanel() {
    if (panelUnloaded) return;
    panelUnloaded = true;
    autoConnectEnabled = false;
    connected = false;
    stopConnectionTimers();
}

function autoConnectOnLoad() {
    if (!panelUnloaded && autoConnectEnabled) void connect(true);
}

window.addEventListener("unload", unloadPanel, {once: true});
if (uxp.entrypoints && typeof uxp.entrypoints.setup === "function") {
    uxp.entrypoints.setup({panels: {aiFill: {
        create: autoConnectOnLoad,
        show: autoConnectOnLoad,
        destroy: unloadPanel
    }}});
}
if (document.readyState === "complete") autoConnectOnLoad();
else window.addEventListener("load", autoConnectOnLoad, {once: true});
