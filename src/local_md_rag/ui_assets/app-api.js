"use strict";

// Shared API client (token capture, headers, 401 retry) and safe DOM/render helpers.

export var API_BASE = (typeof window !== "undefined" && window.location && window.location.pathname
  ? window.location.pathname
  : "/")
  .replace(/\/index\.html$/, "")
  .replace(/\/+$/, "");

export var POST_HEADERS = {
  "Content-Type": "application/json",
  "X-MD-RAG-UI": "1"
};

/* ---- Cross-module hooks (set by app.js) ---- */
export var hooks = { inspectNote: function () {}, locateOnGraph: function () {}, resolveWikilink: function () {} };

export function $(id) {
  return document.getElementById(id);
}

export function clearEl(node) {
  if (!node) return;
  while (node.firstChild) node.removeChild(node.firstChild);
}

export function el(tag, props) {
  var node = document.createElement(tag);
  if (props) {
    var keys = Object.keys(props);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      var v = props[k];
      if (v === undefined || v === null || v === false) continue;
      if (k === "className") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "dataset" && typeof v === "object") {
        var dKeys = Object.keys(v);
        for (var j = 0; j < dKeys.length; j++) {
          node.dataset[dKeys[j]] = String(v[dKeys[j]]);
        }
      } else if (k.indexOf("on") === 0 && typeof v === "function") {
        node.addEventListener(k.slice(2).toLowerCase(), v);
      } else if (v === true) {
        node.setAttribute(k, "");
      } else {
        node.setAttribute(k, String(v));
      }
    }
  }
  for (var a = 2; a < arguments.length; a++) {
    var child = arguments[a];
    if (child === undefined || child === null || child === false) continue;
    if (Array.isArray(child)) {
      for (var c = 0; c < child.length; c++) {
        if (child[c] !== undefined && child[c] !== null && child[c] !== false) {
          node.appendChild(typeof child[c] === "string" ? document.createTextNode(child[c]) : child[c]);
        }
      }
    } else {
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
  }
  return node;
}

export function formatBytes(bytes) {
  var b = Number(bytes || 0);
  if (b < 1024) return b + " B";
  if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
  return (b / (1024 * 1024)).toFixed(2) + " MB";
}

export function pad2(n) {
  return n < 10 ? "0" + n : String(n);
}

export function formatTime(ts) {
  if (!ts) return "—";
  if (typeof ts === "number") {
    var d = new Date(ts > 1e12 ? ts : ts * 1000);
    if (!isNaN(d.getTime())) {
      return (
        d.getFullYear() + "-" +
        pad2(d.getMonth() + 1) + "-" +
        pad2(d.getDate()) + " " +
        pad2(d.getHours()) + ":" +
        pad2(d.getMinutes())
      );
    }
  }
  return String(ts).slice(0, 19).replace("T", " ");
}

export function toast(message, kind) {
  var container = $("toast-container");
  if (!container) return;
  var node = el("div", {
    className: "toast" + (kind === "ok" ? " is-ok" : kind === "err" ? " is-err" : ""),
    text: message
  });
  container.appendChild(node);
  setTimeout(function () {
    if (node.parentNode) node.parentNode.removeChild(node);
  }, 3400);
}

export function copyText(text, okMessage) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(function () {
      toast(okMessage || "Copied to clipboard", "ok");
    }, function () {
      fallbackCopy(text, okMessage);
    });
  } else {
    fallbackCopy(text, okMessage);
  }
}

export function fallbackCopy(text, okMessage) {
  var ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
    toast(okMessage || "Copied to clipboard", "ok");
  } catch (e) {
    toast("Copy failed — select text manually", "err");
  }
  document.body.removeChild(ta);
}

var TOKEN_STORAGE_KEY = "mdrag-ui-token";
var tokenPromptPromise = null;

export function getAuthToken() {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch (e) {
    return "";
  }
}

export function setAuthToken(tok) {
  var cleaned = tok == null ? "" : String(tok).trim();
  try {
    if (cleaned) sessionStorage.setItem(TOKEN_STORAGE_KEY, cleaned);
    else sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch (e) {}
  return cleaned;
}

export function captureAuthTokenFromHash() {
  if (typeof window === "undefined" || !window.location) return;
  var hash = window.location.hash || "";
  if (hash.indexOf("#token=") !== 0) return;
  var raw = hash.slice("#token=".length);
  var ampIdx = raw.indexOf("&");
  if (ampIdx !== -1) raw = raw.slice(0, ampIdx);
  var decoded = raw;
  try {
    decoded = decodeURIComponent(raw);
  } catch (e) {}
  if (decoded.trim()) setAuthToken(decoded);
  try {
    history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch (e) {}
}

export function promptForAuthToken(staleToken) {
  var current = getAuthToken();
  if (current && current !== staleToken) {
    return Promise.resolve(current);
  }
  if (tokenPromptPromise) return tokenPromptPromise;
  setAuthToken("");
  tokenPromptPromise = new Promise(function (resolve) {
    var entered = "";
    try {
      var reply = window.prompt("This Observatory server requires an access token (--token):");
      if (reply !== null) entered = setAuthToken(reply);
    } catch (e) {
      entered = "";
    }
    resolve(entered);
  }).then(function (tok) {
    tokenPromptPromise = null;
    return tok;
  });
  return tokenPromptPromise;
}

export function buildApiHeaders(baseHeaders, token) {
  var headers = {};
  var keys = Object.keys(baseHeaders);
  for (var i = 0; i < keys.length; i++) headers[keys[i]] = baseHeaders[keys[i]];
  if (token) headers["X-MD-RAG-Token"] = token;
  return headers;
}

export function apiRequest(path, initBase, baseHeaders, retried) {
  var fullUrl = path.indexOf("/") === 0 ? (API_BASE + path) : path;
  var token = getAuthToken();
  var opts = {
    method: initBase.method,
    headers: buildApiHeaders(baseHeaders, token)
  };
  if (initBase.body !== undefined) opts.body = initBase.body;
  return window.fetch(fullUrl, opts).then(function (res) {
    if (res.status === 401 && !retried) {
      return promptForAuthToken(token).then(function (nextTok) {
        if (nextTok) return apiRequest(path, initBase, baseHeaders, true);
        return res.json().catch(function () { return {}; }).then(function (data) {
          throw new Error(data.error || ("HTTP " + res.status));
        });
      });
    }
    return res.json().catch(function () { return {}; }).then(function (data) {
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      return data;
    });
  });
}

export function apiGet(path) {
  return apiRequest(path, { method: "GET" }, { "Accept": "application/json" }, false);
}

export function apiPost(path, payload) {
  return apiRequest(
    path,
    { method: "POST", body: JSON.stringify(payload || {}) },
    POST_HEADERS,
    false
  );
}

if (typeof window !== "undefined") captureAuthTokenFromHash();

export function getQueryParam(name) {
  if (typeof window === "undefined" || !window.location) return null;
  try {
    return new URLSearchParams(window.location.search).get(name);
  } catch (e) {
    return null;
  }
}

export function setQueryParam(name, value) {
  if (typeof window === "undefined" || !window.location) return;
  try {
    var params = new URLSearchParams(window.location.search);
    if (value === null || value === undefined || value === "") params.delete(name);
    else params.set(name, String(value));
    var qs = params.toString();
    history.replaceState(null, "", window.location.pathname + (qs ? "?" + qs : "") + window.location.hash);
  } catch (e) {}
}

export function initDialogs() {
  var dialogs = document.querySelectorAll("dialog");
  var supportsClosedBy = typeof HTMLDialogElement !== "undefined" && ("closedBy" in HTMLDialogElement.prototype);
  for (var i = 0; i < dialogs.length; i++) {
    (function (dlg) {
      if (!supportsClosedBy) {
        dlg.addEventListener("click", function (evt) {
          if (evt.target === dlg) dlg.close();
        });
      }
    })(dialogs[i]);
  }
}

export function openDialog(id) {
  var dlg = $(id);
  if (!dlg) return;
  if (typeof dlg.showModal === "function") dlg.showModal();
  else dlg.setAttribute("open", "");
}

export function closeDialog(id) {
  var dlg = $(id);
  if (!dlg) return;
  if (typeof dlg.close === "function") dlg.close();
  else dlg.removeAttribute("open");
}

export function countHealthIssues(h) {
  if (!h) return 0;
  function lenOrNum(v) { return Array.isArray(v) ? v.length : Number(v || 0); }
  return (
    lenOrNum(h.orphans !== undefined ? h.orphans : h.orphan_nodes) +
    lenOrNum(h.broken_links) +
    lenOrNum(h.oversized !== undefined ? h.oversized : h.oversized_masters) +
    lenOrNum(h.fragmented !== undefined ? h.fragmented : h.fragmented_files) +
    lenOrNum(h.order_issues !== undefined ? h.order_issues : h.worklog_order_warnings)
  );
}

export function shortTitle(text, maxChars) {
  var s = String(text || "");
  var limit = maxChars || 22;
  return s.length > limit ? s.slice(0, limit - 1) + "…" : s;
}

export function syncProjectionUI(mode) {
  var next = mode === "2d" ? "2d" : "3d";
  var projBtns = document.querySelectorAll("[data-projection]");
  for (var i = 0; i < projBtns.length; i++) {
    projBtns[i].classList.toggle("is-active", projBtns[i].dataset.projection === next);
  }
  var hint = $("graph-nav-hint");
  if (hint) {
    hint.textContent = next === "3d" ? "L-drag: orbit · R-drag: Z-dive · Shift+drag: pan" : "Drag: pan · Scroll: zoom";
  }
  var zReadout = $("z-readout");
  if (zReadout) {
    zReadout.hidden = next !== "3d";
  }
}

export function showNodeTooltip(node, x, y) {
  var tip = $("graph-tooltip");
  clearEl(tip);
  tip.appendChild(el("div", { className: "tooltip-title", text: node.title || node.id }));
  tip.appendChild(el("div", {
    className: "tooltip-meta mono",
    text: (node.tier || "active") + " · " + (node.category || "—")
  }));
  tip.appendChild(el("div", {
    className: "tooltip-meta mono",
    text: node.degree + " links · " + node.chunks + " chunks · " + formatBytes(node.bytes)
  }));
  tip.hidden = false;
  positionTooltip(tip, x, y);
}

export function showEdgeTooltip(edge, x, y) {
  var tip = $("graph-tooltip");
  clearEl(tip);
  tip.appendChild(el("div", { className: "tooltip-title", text: "Semantic bridge" }));
  tip.appendChild(el("div", {
    className: "tooltip-meta",
    text: edge.source.title + " ↔ " + edge.target.title
  }));
  tip.appendChild(el("div", {
    className: "tooltip-meta mono",
    text: "Cosine similarity: " + edge.weight.toFixed(3)
  }));
  tip.hidden = false;
  positionTooltip(tip, x, y);
}

export function positionTooltip(tip, x, y) {
  var pad = 14;
  var left = x + pad;
  var top = y + pad;
  var parent = tip.parentElement;
  if (parent) {
    if (left + 260 > parent.clientWidth) left = Math.max(8, x - 260);
    if (top + 84 > parent.clientHeight) top = Math.max(8, y - 84);
  }
  tip.style.left = left + "px";
  tip.style.top = top + "px";
}

export function renderAudit(data) {
  var orphans = Array.isArray(data.orphan_nodes) ? data.orphan_nodes : (Array.isArray(data.orphans) ? data.orphans : []);
  var broken = Array.isArray(data.broken_links) ? data.broken_links : [];
  var oversized = Array.isArray(data.oversized_masters) ? data.oversized_masters : [];
  var fragmented = Array.isArray(data.fragmented_files) ? data.fragmented_files : [];
  var orderIssues = Array.isArray(data.worklog_order_warnings) ? data.worklog_order_warnings : (Array.isArray(data.out_of_order_logs) ? data.out_of_order_logs : []);

  var totalIssues = orphans.length + broken.length + oversized.length + fragmented.length + orderIssues.length;
  var healthy = Boolean(data.is_healthy !== undefined ? data.is_healthy : totalIssues === 0);

  var ind = $("health-indicator");
  ind.classList.remove("is-ok", "is-warn");
  ind.classList.add(healthy ? "is-ok" : "is-warn");
  $("health-title").textContent = healthy ? "100% healthy — no structural issues" : (totalIssues + " issue(s) detected");
  $("health-timestamp").textContent = "Last checked: " + (data.timestamp || formatTime(Date.now()));

  var hBadge = $("badge-health");
  hBadge.textContent = String(totalIssues);
  hBadge.hidden = totalIssues === 0;

  var metrics = $("health-metrics");
  clearEl(metrics);
  var cards = [
    { label: "Total files", val: data.total_files || 0, cls: "" },
    { label: "Active", val: data.active_files || 0, cls: "" },
    { label: "Archived", val: data.archived_files || 0, cls: "" },
    { label: "Orphans", val: orphans.length, cls: orphans.length ? "is-bad" : "is-good" },
    { label: "Broken links", val: broken.length, cls: broken.length ? "is-bad" : "is-good" },
    { label: "Oversized", val: oversized.length, cls: oversized.length ? "is-bad" : "is-good" },
    { label: "Fragmented", val: fragmented.length, cls: fragmented.length ? "is-bad" : "is-good" },
    { label: "Order issues", val: orderIssues.length, cls: orderIssues.length ? "is-bad" : "is-good" }
  ];
  for (var i = 0; i < cards.length; i++) {
    metrics.appendChild(el("div", { className: "metric-card" },
      el("div", { className: "metric-label", text: cards[i].label }),
      el("div", { className: "metric-val mono " + cards[i].cls, text: String(cards[i].val) })
    ));
  }

  var sections = $("health-issues");
  clearEl(sections);
  if (healthy) {
    sections.appendChild(el("div", { className: "empty-state" },
      el("p", { className: "empty-title", text: "Vault is clean and connected" }),
      el("p", { className: "empty-desc", text: "Zero orphan notes, broken wikilinks, oversized files, or worklog ordering warnings." })
    ));
    return;
  }

  var groups = [
    { title: "Orphan notes", items: orphans },
    { title: "Broken wikilinks", items: broken },
    { title: "Oversized masters", items: oversized },
    { title: "Fragmented worklogs", items: fragmented },
    { title: "Worklog order / rotation warnings", items: orderIssues }
  ];
  for (var g = 0; g < groups.length; g++) {
    if (groups[g].items.length === 0) continue;
    var listEl = el("div", { className: "audit-list" });
    for (var k = 0; k < groups[g].items.length; k++) {
      (function (rawItem) {
        var pathCandidate = String(rawItem)
          .split(" -> ")[0]
          .replace(/\s+\(\d+(?:\.\d+)?\s*(?:B|KB|MB|GB|bytes?|entries?|entry|links?|lines?|chunks?|items?|chars?|words?)\)$/i, "")
          .trim();
        listEl.appendChild(el("button", {
          type: "button",
          className: "audit-item",
          onclick: function () {
            if (pathCandidate.indexOf(".md") !== -1) hooks.inspectNote(pathCandidate);
          }
        },
          el("span", { className: "mono", text: String(rawItem) }),
          el("span", { className: "text-btn", text: "Inspect" })
        ));
      })(groups[g].items[k]);
    }
    sections.appendChild(el("div", { className: "panel" },
      el("div", { className: "panel-head" },
        el("h3", { className: "panel-title", text: groups[g].title }),
        el("span", { className: "badge badge-coral mono", text: String(groups[g].items.length) })
      ),
      listEl
    ));
  }
}

export function renderInspector(note) {
  $("insp-title").textContent = note.title || note.rel_path;
  $("insp-path").textContent = note.rel_path;

  var meta = $("insp-meta");
  clearEl(meta);
  if (note.status) meta.appendChild(el("span", { className: "badge badge-cobalt", text: note.status }));
  if (note.updated) meta.appendChild(el("span", { className: "badge mono", text: note.updated }));
  if (note.bytes !== undefined) meta.appendChild(el("span", { className: "badge mono", text: formatBytes(note.bytes) }));
  if (Array.isArray(note.tags)) {
    for (var t = 0; t < Math.min(note.tags.length, 6); t++) {
      meta.appendChild(el("span", { className: "badge badge-violet", text: "#" + note.tags[t] }));
    }
  }

  var body = $("insp-body");
  clearEl(body);

  // Section 1: Active State
  if (Array.isArray(note.active_state) && note.active_state.length > 0) {
    var ul = el("ul", { className: "active-state-list" });
    for (var a = 0; a < note.active_state.length; a++) {
      ul.appendChild(el("li", { text: note.active_state[a] }));
    }
    body.appendChild(el("div", { className: "active-state-box" },
      el("div", { className: "active-state-title", text: "Active state" }),
      ul
    ));
  }

  // Section 2: Connections (Outlinks & Backlinks)
  var outlinks = Array.isArray(note.outlinks) ? note.outlinks : [];
  var backlinks = Array.isArray(note.backlinks) ? note.backlinks : [];
  if (outlinks.length > 0 || backlinks.length > 0) {
    var connWrap = el("div", null,
      el("h3", { className: "insp-section-title", text: "Connections (" + outlinks.length + " out · " + backlinks.length + " in)" })
    );
    var chips = el("div", { className: "chip-list" });
    for (var o = 0; o < outlinks.length; o++) {
      (function (p) {
        chips.appendChild(el("button", {
          type: "button",
          className: "link-chip",
          text: "→ " + p.split("/").pop().replace(/\.md$/i, ""),
          title: p,
          onclick: function () { hooks.locateOnGraph(p); }
        }));
      })(outlinks[o]);
    }
    for (var b = 0; b < backlinks.length; b++) {
      (function (p) {
        chips.appendChild(el("button", {
          type: "button",
          className: "link-chip",
          text: "← " + p.split("/").pop().replace(/\.md$/i, ""),
          title: p,
          onclick: function () { hooks.locateOnGraph(p); }
        }));
      })(backlinks[b]);
    }
    connWrap.appendChild(chips);
    body.appendChild(connWrap);
  }

  // Section 3: Indexed Sections / Chunks
  if (Array.isArray(note.sections) && note.sections.length > 0) {
    var secList = el("div", { className: "section-list" });
    for (var s = 0; s < note.sections.length; s++) {
      var sec = note.sections[s];
      secList.appendChild(el("div", { className: "section-card" },
        el("span", { text: sec.heading || "(intro)" }),
        el("span", { className: "badge mono", text: "L" + sec.line_start + "-L" + sec.line_end })
      ));
    }
    body.appendChild(el("div", null,
      el("h3", { className: "insp-section-title", text: "Indexed sections (" + note.sections.length + ")" }),
      secList
    ));
  }

  // Section 4: Read-only XSS-safe Markdown preview
  var mdWrap = el("div", null,
    el("h3", { className: "insp-section-title", text: note.truncated ? "Preview (truncated)" : "Read-only preview" }),
    renderSafeMarkdown(note.content || "")
  );
  body.appendChild(mdWrap);
}

export function appendInlineMarkdown(parent, text) {
  // Parse [[wikilinks]], `inline code`, and **bold** strictly as safe DOM nodes
  var re = /(\[\[[^\]]+\]\]|`[^`]+`|\*\*[^*]+\*\*)/g;
  var last = 0;
  var m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) {
      parent.appendChild(document.createTextNode(text.slice(last, m.index)));
    }
    var tok = m[0];
    if (tok.indexOf("[[") === 0) {
      var inner = tok.slice(2, -2);
      var parts = inner.split("|");
      var target = parts[0].split("#")[0].trim();
      var label = parts.length > 1 ? parts[1].trim() : target;
      (function (tgt, lbl) {
        parent.appendChild(el("button", {
          type: "button",
          className: "md-wikilink",
          text: lbl,
          onclick: function () { hooks.resolveWikilink(tgt); }
        }));
      })(target, label);
    } else if (tok.charAt(0) === "`") {
      parent.appendChild(el("code", { className: "md-inline-code", text: tok.slice(1, -1) }));
    } else if (tok.indexOf("**") === 0) {
      parent.appendChild(el("strong", { text: tok.slice(2, -2) }));
    }
    last = re.lastIndex;
  }
  if (last < text.length) {
    parent.appendChild(document.createTextNode(text.slice(last)));
  }
}

export function renderSafeMarkdown(text) {
  var root = el("div", { className: "md-preview" });
  var lines = String(text || "").split(/\r?\n/);
  var inCode = false;
  var codeBuf = [];
  var ulEl = null;

  function flushList() {
    if (ulEl) {
      root.appendChild(ulEl);
      ulEl = null;
    }
  }

  for (var i = 0; i < lines.length; i++) {
    var line = lines[i];
    if (/^```|^~~~/.test(line.trim())) {
      flushList();
      if (inCode) {
        root.appendChild(el("pre", { className: "md-code-block", text: codeBuf.join("\n") }));
        codeBuf = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeBuf.push(line);
      continue;
    }
    if (!line.trim()) {
      flushList();
      continue;
    }
    var hm = /^(#{1,4})\s+(.+)$/.exec(line);
    if (hm) {
      flushList();
      var level = Math.min(hm[1].length, 3);
      var hNode = el("div", { className: "md-h" + level });
      appendInlineMarkdown(hNode, hm[2]);
      root.appendChild(hNode);
      continue;
    }
    if (/^\s*[-*+]\s+/.test(line)) {
      if (!ulEl) ulEl = el("ul", { className: "md-ul" });
      var li = el("li");
      appendInlineMarkdown(li, line.replace(/^\s*[-*+]\s+/, ""));
      ulEl.appendChild(li);
      continue;
    }
    if (/^>\s?/.test(line)) {
      flushList();
      var qNode = el("div", { className: "md-quote" });
      appendInlineMarkdown(qNode, line.replace(/^>\s?/, ""));
      root.appendChild(qNode);
      continue;
    }
    flushList();
    var pNode = el("p", { className: "md-p" });
    appendInlineMarkdown(pNode, line);
    root.appendChild(pNode);
  }
  flushList();
  if (inCode && codeBuf.length > 0) {
    root.appendChild(el("pre", { className: "md-code-block", text: codeBuf.join("\n") }));
  }
  return root;
}
