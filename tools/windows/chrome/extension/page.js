// Functions that run inside a page, for chrome.scripting.executeScript.
// Chrome copies each function into the page on its own, so none of them
// may use anything from outside its body. They follow the page code of
// the macOS tools (tools/macos/chrome.js), so both answer the same.

/** The page's visible text. */
export function read(limit) {
	return document.body ? document.body.innerText.slice(0, limit) : "";
}

/**
 * Numbers the visible fields, buttons and links with a data attribute, so
 * that fill and click find them again. Numbers from an earlier list go
 * first: a hidden element that kept one would otherwise be found instead
 * of the visible one.
 */
export function mark() {
	document.querySelectorAll("[data-kuterlapa]").forEach((el) => el.removeAttribute("data-kuterlapa"));
	const seen = (el) => {
		const r = el.getBoundingClientRect();
		const st = getComputedStyle(el);
		return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
	};
	const label = (el) => (el.getAttribute("aria-label") || el.labels?.[0]?.innerText || el.placeholder ||
		el.title || el.name || el.innerText || el.value || "").replace(/\s+/g, " ").trim().slice(0, 80);
	const all = [...document.querySelectorAll(
		"input:not([type=hidden]), textarea, select, button, [contenteditable=true], [role=button], [role=textbox], a[href]")]
		.filter(seen).slice(0, 150);
	return all.map((el, i) => {
		el.setAttribute("data-kuterlapa", String(i + 1));
		const kind = el.tagName.toLowerCase() + (el.type && el.tagName === "INPUT" ? ":" + el.type : "") +
			(el.isContentEditable ? ":editable" : "");
		return "[" + (i + 1) + "] " + kind + " " + JSON.stringify(label(el)) +
			(el.value && el.tagName !== "BUTTON" && el.type !== "password" ? " = " + JSON.stringify(String(el.value).slice(0, 60)) : "");
	});
}

/**
 * Element n of the last list: fill it with text ("ok"), read what it shows
 * ({ name, value }) or click it ("ok: <name>"). An error is a string that
 * starts with "error:".
 */
export function element(action, n, text) {
	const seen = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
	const marked = [...document.querySelectorAll(`[data-kuterlapa="${Number(n)}"]`)];
	const el = marked.find(seen);
	if (!el) {
		return marked.length ? `error: element ${n} is not visible any more; list the fields again`
			: `error: no element ${n}; list the fields first`;
	}
	const name = (el.getAttribute("aria-label") || el.labels?.[0]?.innerText || el.placeholder || el.name || "")
		.replace(/\s+/g, " ").trim().slice(0, 60);
	if (action === "value") {
		const shown = el.isContentEditable ? el.innerText : el.tagName === "SELECT" ? el.options[el.selectedIndex]?.text : el.value;
		return { name, value: String(shown ?? "") };
	}
	if (action === "click") {
		el.scrollIntoView({ block: "center" });
		el.click();
		return "ok: " + JSON.stringify(name || el.innerText?.trim().slice(0, 60) || "");
	}
	// fill
	if (el.type === "password") return "error: Kuterlapa does not fill passwords";
	if (["checkbox", "radio", "button", "submit", "reset", "image", "file", "color", "range"].includes(el.type) ||
		["BUTTON", "A"].includes(el.tagName)) {
		return `error: element ${n} (${el.type || el.tagName.toLowerCase()} ${JSON.stringify(name)}) takes no text; use chrome_click`;
	}
	el.focus();
	if (el.isContentEditable) {
		document.execCommand("selectAll");
		document.execCommand("insertText", false, text);
	} else if (el.tagName === "SELECT") {
		const option = [...el.options].find((o) => o.value === text || o.text.trim() === text);
		if (!option) return `error: ${JSON.stringify(name)} has no option ${JSON.stringify(text)}`;
		el.value = option.value;
		el.dispatchEvent(new Event("change", { bubbles: true }));
	} else {
		// As if typed: select all and insert, which fires the events that
		// frameworks listen to. If the page keeps the old text, the native
		// setter, which React and others notice too.
		el.select?.();
		document.execCommand("insertText", false, text);
		if (el.value !== text) {
			const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
			Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text);
			el.dispatchEvent(new Event("input", { bubbles: true }));
			el.dispatchEvent(new Event("change", { bubbles: true }));
		}
	}
	return "ok";
}

/** Enter in the focused element, made in the page. */
export function enter() {
	const el = document.activeElement;
	for (const type of ["keydown", "keypress", "keyup"]) {
		el?.dispatchEvent(new KeyboardEvent(type, { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
	}
	return "ok";
}

/**
 * Screen pixels per CSS pixel of the window's frame: site packs give
 * points for a real click in the units of window.screenX, which Windows
 * scales with the display.
 */
export function scale() {
	const zoom = window.outerWidth / window.innerWidth;
	return window.devicePixelRatio / (zoom || 1);
}
