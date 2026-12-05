// Kuterlapa's Chrome extension: a link between Chrome and Kuterlapa's
// tools (tools/windows/chrome.py). Chrome starts the native host
// (tools/windows/chrome/host.py) when this worker connects to it; the
// host takes requests from the tools and sends them here, one JSON
// message each, and returns the answers.
//
// Each Chrome profile runs its own copy of the extension, and each copy
// its own host. The tools ask all hosts and put the windows together.

import * as page from "./page.js";

const HOST = "kuterlapa.chrome";
const FOCUS = "focus";

let port = null;

function connect() {
	if (port) return;
	try {
		port = chrome.runtime.connectNative(HOST);
	} catch (error) {
		port = null;
		return;
	}
	port.onMessage.addListener((message) => {
		handle(message).then(
			(result) => port?.postMessage({ id: message.id, result }),
			(error) => port?.postMessage({ id: message.id, error: String(error?.message ?? error) }),
		);
	});
	port.onDisconnect.addListener(() => {
		// The host is gone (not installed, or it quit): the alarm tries again.
		void chrome.runtime.lastError;
		port = null;
	});
}

// An open port keeps this worker alive. When Chrome stops it anyway, or
// the host is not installed yet, the alarm wakes it to connect again.
chrome.alarms.create("connect", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(connect);
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();

// When each window last had the focus: the tools order windows by it, the
// one in front first, as the macOS tools do by Chrome's own order. The
// worker may stop, so the times live in session storage.
async function focusTimes() {
	return (await chrome.storage.session.get(FOCUS))[FOCUS] ?? {};
}

async function focused(windowId) {
	if (windowId === chrome.windows.WINDOW_ID_NONE) return;
	const times = await focusTimes();
	times[windowId] = Date.now();
	await chrome.storage.session.set({ [FOCUS]: times });
}

chrome.windows.onFocusChanged.addListener((id) => void focused(id));
chrome.windows.getLastFocused().then((w) => focusTimes().then((times) => (times[w.id] ? null : focused(w.id))), () => {});

async function inPage(tabId, func, args = []) {
	const [first] = await chrome.scripting.executeScript({ target: { tabId }, func, args });
	return first?.result ?? "";
}

/** A site pack's script, as text: only the user scripts API runs text. */
async function userScript(tabId, code) {
	let api;
	try {
		api = chrome.userScripts;
		await api.getScripts();
	} catch (error) {
		return "error: Chrome does not let the Kuterlapa extension run site scripts. The user turns on \"Allow user scripts\" " +
			"in the extension's details (chrome://extensions, Kuterlapa, Details).";
	}
	const [first] = await api.execute({ target: { tabId }, js: [{ code }] });
	if (first?.error) return `error: ${first.error}`;
	return first?.result ?? "";
}

async function handle(message) {
	const { command } = message;
	switch (command) {
		case "windows": {
			const times = await focusTimes();
			const windows = await chrome.windows.getAll({ populate: true, windowTypes: ["normal", "popup", "app"] });
			return windows.map((w) => ({
				id: w.id,
				focused: w.focused,
				focusedAt: times[w.id] ?? 0,
				incognito: w.incognito,
				// Where the window is: the tools find its Windows window by it.
				left: w.left,
				top: w.top,
				width: w.width,
				height: w.height,
				tabs: (w.tabs ?? []).map((t) => ({ id: t.id, title: t.title ?? "", url: t.url ?? t.pendingUrl ?? "", active: t.active })),
			}));
		}
		case "activate": {
			await chrome.tabs.update(message.tabId, { active: true });
			await chrome.windows.update(message.windowId, { focused: true });
			await focused(message.windowId);
			const tab = await chrome.tabs.get(message.tabId);
			return { title: tab.title ?? "", url: tab.url ?? "" };
		}
		case "close":
			await chrome.tabs.remove(message.tabIds);
			return "ok";
		case "open": {
			if (message.windowId === undefined || message.windowId === null) {
				const w = await chrome.windows.create({ url: message.url, focused: true });
				await focused(w.id);
				return { windowId: w.id, tabId: w.tabs?.[0]?.id };
			}
			const tab = await chrome.tabs.create({ windowId: message.windowId, url: message.url, active: true });
			await chrome.windows.update(message.windowId, { focused: true });
			await focused(message.windowId);
			return { windowId: message.windowId, tabId: tab.id };
		}
		case "page": {
			const func = page[message.name];
			if (typeof func !== "function") throw new Error(`no page function ${message.name}`);
			return inPage(message.tabId, func, message.args ?? []);
		}
		case "script":
			return userScript(message.tabId, message.code);
		case "ping":
			return { version: chrome.runtime.getManifest().version };
		default:
			throw new Error(`unknown command ${command}`);
	}
}
