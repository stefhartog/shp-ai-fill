"use strict";
/* AI Fill Connector: pairs with the local AI Fill server and runs its jobs in Photoshop.
   Copied from shp-portrait-tools' Skin Tools Connector (connection, pairing, polling and the no-replay guard);
   the Skin Tools capture/apply jobs are not included. This version answers "status" only. */
const ps = require("photoshop"), uxp = require("uxp");
const P = require("./protocol.js");
const BASE = "http://localhost:18768/api/photoshop/";
const session = `ps-${Date.now()}-${Math.random().toString(36).slice(2)}`;
let token = null, connected = false, running = false, connecting = false;
let autoConnectEnabled = true, panelUnloaded = false;
let reconnectTimer = null, retryDelay = 1000, pollTimer = null, pollWake = null;
const MAX_RETRY_DELAY = 30000;
const handled = new Map();
const $ = id => document.getElementById(id);
function status(text) { if (!panelUnloaded) $("status").textContent = text; }

async function request(route, value) {
    const headers = {"X-SHP-Session": session};
    if (token) headers.Authorization = `Bearer ${token}`;
    const options = {method: value === undefined ? "GET" : "POST", headers};
    if (value !== undefined) {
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
        } else throw new Error("This AI Fill Connector does not support that command; update the connector.");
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
        await request("hello", {session, protocol: P.VERSION, capabilities: []});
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
