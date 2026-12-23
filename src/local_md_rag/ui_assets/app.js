(function () {
  "use strict";

  var API_BASE = (window.location.pathname || "/")
    .replace(/\/index\.html$/, "")
    .replace(/\/+$/, "");

  var POST_HEADERS = {
    "Content-Type": "application/json",
    "X-MD-RAG-UI": "1"
  };

  var VIEWS = ["graph", "search", "worklogs", "health", "mcp"];

  var state = {
    view: "graph",
    overview: null,
    graphData: null,
    graph: null,
    readOnly: false,
    searchChunks: 1,
    searchHits: [],
    traceIndex: 0,
    traceSeq: 0,
    simSeq: 0,
    traceTimer: 0,
    bridgeTimer: 0,
    graphMinFetchedSim: 1,
    worklogs: [],
    auditData: null,
    mcpClients: null,
    mcpActiveClient: null,
    selectedNotePath: null,
    pendingDemote: null,
    activeDepth: null
  };

  /* ---- Safe DOM Helpers ---- */
  function $(id) {
    return document.getElementById(id);
  }

  function clearEl(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function el(tag, props) {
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

  function formatBytes(bytes) {
    var b = Number(bytes || 0);
    if (b < 1024) return b + " B";
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
    return (b / (1024 * 1024)).toFixed(2) + " MB";
  }

  function pad2(n) {
    return n < 10 ? "0" + n : String(n);
  }

  function formatTime(ts) {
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

  function toast(message, kind) {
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

  function copyText(text, okMessage) {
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

  function fallbackCopy(text, okMessage) {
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

  /* ---- Session-Scoped Auth Token ---- */
  var TOKEN_STORAGE_KEY = "mdrag-ui-token";
  var tokenPromptPromise = null;

  function getAuthToken() {
    try {
      return sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
    } catch (e) {
      return "";
    }
  }

  function setAuthToken(tok) {
    var cleaned = tok == null ? "" : String(tok).trim();
    try {
      if (cleaned) sessionStorage.setItem(TOKEN_STORAGE_KEY, cleaned);
      else sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    } catch (e) {}
    return cleaned;
  }

  function captureAuthTokenFromHash() {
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

  function promptForAuthToken(staleToken) {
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

  captureAuthTokenFromHash();

  /* ---- API Helpers ---- */
  function buildApiHeaders(baseHeaders, token) {
    var headers = {};
    var keys = Object.keys(baseHeaders);
    for (var i = 0; i < keys.length; i++) headers[keys[i]] = baseHeaders[keys[i]];
    if (token) headers["X-MD-RAG-Token"] = token;
    return headers;
  }

  function apiRequest(path, initBase, baseHeaders, retried) {
    var fullUrl = path.indexOf("/") === 0 ? (API_BASE + path) : path;
    var token = getAuthToken();
    var opts = {
      method: initBase.method,
      headers: buildApiHeaders(baseHeaders, token)
    };
    if (initBase.body !== undefined) opts.body = initBase.body;
    return fetch(fullUrl, opts).then(function (res) {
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

  function apiGet(path) {
    return apiRequest(path, { method: "GET" }, { "Accept": "application/json" }, false);
  }

  function apiPost(path, payload) {
    return apiRequest(
      path,
      { method: "POST", body: JSON.stringify(payload || {}) },
      POST_HEADERS,
      false
    );
  }

  /* ---- Theme ---- */
  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  }

  function setTheme(theme) {
    var next = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    document.documentElement.style.colorScheme = next;
    try { localStorage.setItem("mdrag-theme", next); } catch (e) {}
    if (state.graph) state.graph.setTheme(next);
  }

  function toggleTheme() {
    setTheme(currentTheme() === "dark" ? "light" : "dark");
  }

  /* ---- Native Dialog Safari Fallback ---- */
  function initDialogs() {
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

  function openDialog(id) {
    var dlg = $(id);
    if (!dlg) return;
    if (typeof dlg.showModal === "function") dlg.showModal();
    else dlg.setAttribute("open", "");
  }

  function closeDialog(id) {
    var dlg = $(id);
    if (!dlg) return;
    if (typeof dlg.close === "function") dlg.close();
    else dlg.removeAttribute("open");
  }

  /* ---- View Switching ---- */
  function switchView(name) {
    if (VIEWS.indexOf(name) === -1) return;
    state.view = name;

    var tabs = document.querySelectorAll(".rail-item[data-view]");
    for (var i = 0; i < tabs.length; i++) {
      var active = tabs[i].dataset.view === name;
      tabs[i].classList.toggle("is-active", active);
      tabs[i].setAttribute("aria-selected", active ? "true" : "false");
    }

    for (var v = 0; v < VIEWS.length; v++) {
      var panel = $("view-" + VIEWS[v]);
      if (!panel) continue;
      var show = VIEWS[v] === name;
      panel.hidden = !show;
      panel.classList.toggle("is-active", show);
    }

    if (name === "graph" && state.graph) {
      state.graph.resize();
    } else if (name === "search") {
      var gInput = $("global-search-input");
      var sInput = $("sim-query");
      var globalQ = gInput ? gInput.value.trim() : "";
      if (globalQ && sInput && sInput.value.trim() !== globalQ) {
        sInput.value = globalQ;
        runSimSearch();
      }
    } else if (name === "worklogs" && state.worklogs.length === 0) {
      loadWorklogs();
    } else if (name === "health" && !state.auditData) {
      loadAudit();
    } else if (name === "mcp" && !state.mcpClients) {
      loadMcpConfig();
    }
  }

  /* ---- Overview ---- */
  function loadOverview() {
    return apiGet("/api/overview").then(function (data) {
      state.overview = data;
      state.readOnly = Boolean(data.read_only);

      if (data.app_label) $("app-label").textContent = data.app_label;
      if (data.vault_name) $("vault-pill").textContent = data.vault_name;

      var stats = data.stats || {};
      var secretCount = Number(stats.secret_vault_count || 0);
      var privPill = $("privacy-pill");
      var privText = $("privacy-pill-text");
      if (secretCount === 0) {
        privPill.classList.remove("is-warn");
        privText.textContent = "0 Private Leaks";
      } else {
        privPill.classList.add("is-warn");
        privText.textContent = secretCount + " Private Flagged";
      }

      $("tel-notes").textContent = String(stats.total_notes !== undefined ? stats.total_notes : "—");
      $("tel-chunks").textContent = String(stats.total_chunks !== undefined ? stats.total_chunks : "—");
      $("tel-sync").textContent = "Sync: " + formatTime(stats.last_sync_ts);

      var health = data.health || {};
      var statusText = String(health.status || (health.is_healthy ? "Healthy" : "Check"));
      var telHealth = $("tel-health");
      telHealth.textContent = statusText;
      telHealth.style.color = /healthy|ok|100%/i.test(statusText) ? "var(--teal)" : "var(--coral)";

      var embed = data.embed || {};
      var eDot = $("tel-embed-dot");
      var eText = $("tel-embed-text");
      eDot.classList.remove("is-ok", "is-warn", "is-err");
      if (embed.configured) {
        eDot.classList.add("is-ok");
        eText.textContent = embed.model ? "Ready" : "Configured";
      } else {
        eDot.classList.add("is-warn");
        eText.textContent = "Off";
      }

      // Sync button read-only state
      var syncBtn = $("btn-sync");
      if (state.readOnly) {
        syncBtn.disabled = true;
        syncBtn.title = "Server is running in read-only mode";
      } else {
        syncBtn.disabled = false;
        syncBtn.title = "Sync search index";
      }

      // Health badge count
      var issueSum = countHealthIssues(health);
      var hBadge = $("badge-health");
      hBadge.textContent = String(issueSum);
      hBadge.hidden = issueSum === 0;

      // Populate categories dropdown in search view
      populateCategories(stats.embed_categories);

      // Prefill embed tester fields
      if (embed.urls && embed.urls.length > 0 && !$("embed-url").value) {
        $("embed-url").value = embed.urls[0];
      }
      if (embed.model && !$("embed-model").value) {
        $("embed-model").value = embed.model;
      }
    }).catch(function (err) {
      $("vault-pill").textContent = "Offline";
      toast("Failed to load overview: " + err.message, "err");
    });
  }

  function countHealthIssues(h) {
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

  function populateCategories(cats) {
    var sel = $("sim-category");
    if (!sel) return;
    var prev = sel.value;
    clearEl(sel);
    sel.appendChild(el("option", { value: "", text: "All categories" }));
    var list = [];
    if (Array.isArray(cats)) list = cats;
    else if (cats && typeof cats === "object") list = Object.keys(cats);
    for (var i = 0; i < list.length; i++) {
      sel.appendChild(el("option", { value: list[i], text: list[i] }));
    }
    if (prev) sel.value = prev;
  }

  /* ---- Graph View ---- */
  function shortTitle(text, maxChars) {
    var s = String(text || "");
    var limit = maxChars || 22;
    return s.length > limit ? s.slice(0, limit - 1) + "…" : s;
  }

  function syncProjectionUI(mode) {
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

  function syncDepthUI(node, depth) {
    var pill = $("ego-pill");
    if (!pill) return;
    var activeKey = (depth === 1 || depth === 2) ? String(depth) : "all";
    state.activeDepth = (depth === 1 || depth === 2) ? depth : null;

    var depthBtns = document.querySelectorAll("[data-depth]");
    for (var i = 0; i < depthBtns.length; i++) {
      depthBtns[i].classList.toggle("is-active", depthBtns[i].dataset.depth === activeKey);
    }

    if (!node) {
      pill.hidden = true;
      return;
    }
    pill.hidden = false;
    $("ego-label").textContent = shortTitle(node.title || node.id || "Selected", 22);
  }

  function initGraph() {
    var canvas = $("graph-canvas");
    if (!canvas || typeof window.ObservatoryGraph !== "function") return;

    state.graph = new window.ObservatoryGraph(canvas, {
      onSelectNode: function (node) {
        if (node && node.id) {
          var keepDepth = state.graph && state.graph.egoCenterId === node.id ? state.graph.egoHops : null;
          syncDepthUI(node, keepDepth);
          inspectNote(node.id);
        }
      },
      onHoverNode: function (info) {
        showNodeTooltip(info.node, info.x, info.y);
      },
      onHoverEdge: function (info) {
        showEdgeTooltip(info.edge, info.x, info.y);
      },
      onHoverClear: function () {
        $("graph-tooltip").hidden = true;
      },
      onLegendChange: function (payload) {
        renderLegend(payload);
      },
      onPauseChange: function (paused) {
        $("btn-physics-toggle").textContent = paused ? "Resume physics" : "Pause physics";
      },
      onProjectionChange: function (mode) {
        syncProjectionUI(mode);
      },
      onAutoOrbitChange: function (enabled) {
        var box = $("opt-auto-orbit");
        if (box) box.checked = Boolean(enabled);
      },
      onZoomChange: function (scale) {
        $("zoom-readout").textContent = Math.round(scale * 100) + "%";
      },
      onDepthChange: function (zOffset) {
        var elZ = $("z-readout");
        if (!elZ) return;
        var z = Math.round(zOffset || 0);
        if (z === 0) {
          elZ.textContent = "Z 0";
        } else {
          elZ.textContent = "Z " + (z > 0 ? "+" : "") + z;
        }
        elZ.classList.toggle("is-active", Math.abs(z) >= 10);
      },
      onStatsChange: function (s) {
        $("graph-meta-stats").textContent =
          s.nodes + " nodes · " + s.wikilinks + " wikilinks · " + s.bridges + " bridges";
      },
      onEgoChange: function (ego) {
        if (!ego.active) {
          var fallbackNode = (state.selectedNotePath && state.graph && state.graph.nodeById)
            ? state.graph.nodeById.get(state.selectedNotePath)
            : null;
          syncDepthUI(fallbackNode || null, null);
          return;
        }
        syncDepthUI(ego.node, ego.hops);
      }
    });
  }

  function showNodeTooltip(node, x, y) {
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

  function showEdgeTooltip(edge, x, y) {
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

  function positionTooltip(tip, x, y) {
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

  function renderLegend(payload) {
    var bar = $("graph-legend");
    clearEl(bar);
    var items = payload.items || [];
    for (var i = 0; i < items.length; i++) {
      (function (item) {
        var isActive = payload.activeKey === item.key;
        var isDim = payload.activeKey && !isActive;
        var btn = el("button", {
          type: "button",
          className: "legend-item" + (isActive ? " is-active" : "") + (isDim ? " is-dim" : ""),
          onclick: function () {
            if (state.graph) state.graph.setActiveFilter(item.key);
          }
        },
          el("span", { className: "legend-dot", style: "background:" + item.color }),
          el("span", { text: item.label }),
          el("span", { className: "mono", style: "opacity:0.65", text: String(item.count) })
        );
        bar.appendChild(btn);
      })(items[i]);
    }
    if (payload.showBridges) {
      bar.appendChild(el("span", { className: "bar-divider", "aria-hidden": "true" }));
      bar.appendChild(el("span", { className: "legend-item", style: "cursor:default" },
        el("span", { className: "legend-dash" }),
        el("span", { text: "Semantic bridge" })
      ));
    }
  }

  function loadGraph() {
    var statusEl = $("graph-status");
    statusEl.textContent = "Loading knowledge graph…";
    statusEl.hidden = false;

    var minSim = $("range-bridge-sim").value || "0.78";
    var minSimNum = Number(minSim);
    var url = "/api/graph?include_archive=1&semantic_bridges=1&bridge_min_sim=" + encodeURIComponent(minSim);
    return apiGet(url).then(function (data) {
      state.graphData = data;
      state.graphMinFetchedSim = minSimNum;
      if (!data.nodes || data.nodes.length === 0) {
        statusEl.textContent = "No Markdown notes found in vault";
        statusEl.hidden = false;
      } else {
        statusEl.hidden = true;
      }
      if (state.graph) {
        state.graph.setOptions({ bridgeMinSim: minSimNum });
        state.graph.loadData(data);
      }
    }).catch(function (err) {
      statusEl.textContent = "Failed to load graph: " + err.message;
      statusEl.hidden = false;
    });
  }

  /* ---- Global Search -> Live Graph Highlight ---- */
  function runGlobalHighlight(query) {
    var seq = ++state.traceSeq;
    var q = (query || "").trim();
    $("global-search-clear").hidden = q.length === 0;
    if (!q) {
      state.searchHits = [];
      state.traceIndex = 0;
      $("search-trace-bar").hidden = true;
      if (state.graph) state.graph.setSearchMatches(new Map());
      return;
    }

    var url = "/api/search?q=" + encodeURIComponent(q) + "&limit=30&chunks=0&semantic=auto";
    apiGet(url).then(function (data) {
      if (seq !== state.traceSeq) return;
      var results = Array.isArray(data.results) ? data.results : [];
      var matchMap = new Map();
      var ordered = [];
      for (var i = 0; i < results.length; i++) {
        var r = results[i];
        if (!matchMap.has(r.rel_path)) {
          matchMap.set(r.rel_path, {
            rank: ordered.length,
            score: r.score,
            mode: r.match_mode || data.mode || "fts"
          });
          ordered.push(r.rel_path);
        }
      }
      state.searchHits = ordered;
      state.traceIndex = 0;
      if (state.graph) state.graph.setSearchMatches(matchMap);

      var bar = $("search-trace-bar");
      if (ordered.length > 0) {
        bar.hidden = false;
        $("search-trace-text").textContent = ordered.length + (ordered.length === 1 ? " match" : " matches");
      } else {
        bar.hidden = false;
        $("search-trace-text").textContent = "0 matches";
      }
    }).catch(function () {
      // Quiet fail during rapid typing
    });
  }

  function stepTrace(delta) {
    if (state.searchHits.length === 0 || !state.graph) return;
    state.traceIndex = (state.traceIndex + delta + state.searchHits.length) % state.searchHits.length;
    var path = state.searchHits[state.traceIndex];
    state.graph.focusNode(path, 1.15);
    $("search-trace-text").textContent = (state.traceIndex + 1) + " / " + state.searchHits.length + " matches";
    inspectNote(path);
  }

  /* ---- View 2: Search & Chunk Simulator ---- */
  function runSimSearch() {
    var q = $("sim-query").value.trim();
    if (!q) {
      toast("Enter a query to run retrieval", "err");
      return;
    }
    var seq = ++state.simSeq;
    var gSyncInput = $("global-search-input");
    if (gSyncInput && gSyncInput.value.trim() !== q) {
      gSyncInput.value = q;
      var gClear = $("global-search-clear");
      if (gClear) gClear.hidden = q.length === 0;
    }
    var params = [
      "q=" + encodeURIComponent(q),
      "limit=16",
      "chunks=" + encodeURIComponent(String(state.searchChunks)),
      "semantic=" + encodeURIComponent($("sim-semantic").value),
      "active_only=" + ($("sim-active-only").checked ? "1" : "0"),
      "category=" + encodeURIComponent($("sim-category").value),
      "category_only=" + ($("sim-category-only").checked ? "1" : "0")
    ];

    var container = $("search-results");
    clearEl(container);
    container.appendChild(el("div", { className: "empty-state" },
      el("p", { className: "empty-title", text: "Searching index…" })
    ));

    apiGet("/api/search?" + params.join("&")).then(function (data) {
      if (seq !== state.simSeq) return;
      renderSearchResults(data);
      // Also mirror highlights onto graph
      var map = new Map();
      var ordered = [];
      var list = Array.isArray(data.results) ? data.results : [];
      for (var i = 0; i < list.length; i++) {
        var p = list[i].rel_path;
        if (!map.has(p)) {
          map.set(p, { rank: ordered.length, score: list[i].score, mode: list[i].match_mode || data.mode });
          ordered.push(p);
        }
      }
      state.searchHits = ordered;
      if (state.graph) state.graph.setSearchMatches(map);
    }).catch(function (err) {
      if (seq !== state.simSeq) return;
      clearEl(container);
      container.appendChild(el("div", { className: "empty-state" },
        el("p", { className: "empty-title", text: "Search failed" }),
        el("p", { className: "empty-desc", text: err.message })
      ));
    });
  }

  function renderSearchResults(data) {
    var savings = data.token_savings || {};
    var panel = $("savings-panel");
    panel.hidden = false;
    var pct = Number(savings.saved_pct || 0);
    $("savings-pct").textContent = "Saved " + pct.toFixed(1) + "% tokens";
    $("savings-detail").textContent = (data.count || 0) + " hits returned";
    $("sim-elapsed").textContent = (data.elapsed_ms !== undefined ? Number(data.elapsed_ms).toFixed(1) : "—") + " ms";
    $("sim-mode-badge").textContent = data.mode || (state.searchChunks ? "chunks" : "documents");
    $("sim-semantic-badge").textContent = data.semantic_status || "unknown";

    var fullTok = Number(savings.est_full_tokens || 0);
    var retTok = Number(savings.est_returned_tokens || 0);
    var usedRatio = fullTok > 0 ? Math.min(100, (retTok / fullTok) * 100) : 0;
    $("savings-fill").style.width = usedRatio.toFixed(1) + "%";
    $("savings-returned").textContent = "Injected: ~" + retTok.toLocaleString() + " tokens";
    $("savings-full").textContent = "Full notes: ~" + fullTok.toLocaleString() + " tokens";

    var container = $("search-results");
    clearEl(container);
    var results = Array.isArray(data.results) ? data.results : [];
    if (results.length === 0) {
      container.appendChild(el("div", { className: "empty-state" },
        el("p", { className: "empty-title", text: "No matching memory found" }),
        el("p", { className: "empty-desc", text: "Try loosening category filters or switching Hybrid mode to Force semantic." })
      ));
      return;
    }

    for (var i = 0; i < results.length; i++) {
      (function (r) {
        var title = r.heading || r.best_heading || r.title || r.rel_path;
        var excerpt = r.content || r.snippet || "";
        var lineRange = r.line_range || (r.line_start ? ("L" + r.line_start + "-" + (r.line_end || r.line_start)) : "");

        var badges = el("div", { className: "result-badges" });
        if (r.tier) badges.appendChild(el("span", { className: "badge badge-cobalt", text: r.tier }));
        if (r.top_category) badges.appendChild(el("span", { className: "badge", text: r.top_category }));
        if (r.match_mode) badges.appendChild(el("span", { className: "badge badge-teal", text: r.match_mode }));
        if (lineRange) badges.appendChild(el("span", { className: "badge mono", text: lineRange }));
        if (r.cos_sim !== undefined && r.cos_sim !== null) {
          badges.appendChild(el("span", { className: "badge badge-violet mono", text: "cos " + Number(r.cos_sim).toFixed(3) }));
        }
        if (r.score !== undefined && r.score !== null) {
          badges.appendChild(el("span", { className: "badge mono", text: "score " + Number(r.score).toFixed(2) }));
        }

        var card = el("article", { className: "result-card" },
          el("div", { className: "result-top" },
            el("div", { className: "result-title-block" },
              el("div", { className: "result-heading", text: title }),
              el("div", { className: "result-path mono", text: r.rel_path })
            ),
            badges
          ),
          el("pre", { className: "result-excerpt", text: excerpt }),
          el("div", { className: "result-actions" },
            el("button", {
              type: "button",
              className: "btn btn-secondary btn-sm",
              text: "Inspect note",
              onclick: function () { inspectNote(r.rel_path); }
            }),
            el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm",
              text: "Show on graph",
              onclick: function () { locateOnGraph(r.rel_path); }
            })
          )
        );
        container.appendChild(card);
      })(results[i]);
    }
  }

  /* ---- View 3: Worklogs ---- */
  function loadWorklogs() {
    var list = $("worklog-list");
    clearEl(list);
    list.appendChild(el("div", { className: "empty-state" },
      el("p", { className: "empty-title", text: "Loading worklogs…" })
    ));

    return apiGet("/api/worklogs").then(function (data) {
      state.worklogs = Array.isArray(data.worklogs) ? data.worklogs : [];
      renderWorklogs();
    }).catch(function (err) {
      clearEl(list);
      list.appendChild(el("div", { className: "empty-state" },
        el("p", { className: "empty-title", text: "Could not load worklogs" }),
        el("p", { className: "empty-desc", text: err.message })
      ));
    });
  }

  function renderWorklogs() {
    var list = $("worklog-list");
    clearEl(list);

    var rotCount = 0;
    for (var r = 0; r < state.worklogs.length; r++) {
      if (state.worklogs[r].needs_rotation) rotCount++;
    }
    var badge = $("badge-rotation");
    badge.textContent = String(rotCount);
    badge.hidden = rotCount === 0;

    if (state.worklogs.length === 0) {
      list.appendChild(el("div", { className: "empty-state" },
        el("p", { className: "empty-title", text: "No active worklogs found" }),
        el("p", { className: "empty-desc", text: "Project worklog files with active state summaries will appear here." })
      ));
      return;
    }

    for (var i = 0; i < state.worklogs.length; i++) {
      (function (wl) {
        var maxEntries = Math.max(Number(wl.max_entries || 8), 1);
        var maxBytes = Math.max(Number(wl.max_bytes || 18432), 1);
        var ePct = Math.min(100, (Number(wl.entry_count || 0) / maxEntries) * 100);
        var bPct = Math.min(100, (Number(wl.bytes || 0) / maxBytes) * 100);

        var headRight = el("div", { style: "display:flex;gap:5px;align-items:center;" });
        if (wl.needs_rotation) {
          headRight.appendChild(el("span", { className: "badge badge-amber", text: "Rotation notice" }));
        }
        headRight.appendChild(el("button", {
          type: "button",
          className: "btn btn-ghost btn-sm",
          text: "Inspect",
          onclick: function () { inspectNote(wl.rel_path); }
        }));

        var card = el("article", { className: "worklog-card" + (wl.needs_rotation ? " is-warn" : "") },
          el("div", { className: "worklog-head" },
            el("div", null,
              el("h3", { className: "worklog-title", text: wl.title || wl.slug }),
              el("div", { className: "muted small mono", text: (wl.slug || "") + " · " + (wl.updated || "—") })
            ),
            headRight
          ),
          el("div", { className: "worklog-gauges" },
            el("div", { className: "gauge-item" },
              el("div", { className: "gauge-label" },
                el("span", { text: "Entries" }),
                el("span", { className: "mono", text: (wl.entry_count || 0) + " / " + maxEntries })
              ),
              el("div", { className: "meter-track" },
                el("div", {
                  className: "meter-fill" + (ePct >= 100 ? " is-danger" : ePct >= 75 ? " is-warn" : ""),
                  style: "width:" + ePct.toFixed(1) + "%"
                })
              )
            ),
            el("div", { className: "gauge-item" },
              el("div", { className: "gauge-label" },
                el("span", { text: "Size" }),
                el("span", { className: "mono", text: formatBytes(wl.bytes) + " / " + formatBytes(maxBytes) })
              ),
              el("div", { className: "meter-track" },
                el("div", {
                  className: "meter-fill" + (bPct >= 100 ? " is-danger" : bPct >= 75 ? " is-warn" : ""),
                  style: "width:" + bPct.toFixed(1) + "%"
                })
              )
            )
          )
        );

        if (Array.isArray(wl.active_state) && wl.active_state.length > 0) {
          var ul = el("ul", { className: "active-state-list" });
          for (var a = 0; a < wl.active_state.length; a++) {
            ul.appendChild(el("li", { text: wl.active_state[a] }));
          }
          card.appendChild(el("div", { className: "active-state-box" },
            el("div", { className: "active-state-title", text: "Active state" }),
            ul
          ));
        }

        if (Array.isArray(wl.entries) && wl.entries.length > 0) {
          var details = el("details", { className: "entries-disclosure" },
            el("summary", { text: "Recent entries (" + wl.entries.length + ")" })
          );
          var eList = el("div", { className: "entries-list" });
          for (var e = 0; e < wl.entries.length; e++) {
            (function (entry) {
              var pattern = entry.heading || entry.timestamp || "";
              var row = el("div", { className: "entry-row" },
                el("div", { className: "entry-main" },
                  el("div", { className: "entry-heading", text: entry.heading || entry.timestamp }),
                  entry.preview ? el("div", { className: "entry-preview", text: entry.preview }) : null
                ),
                (!state.readOnly && pattern) ? el("button", {
                  type: "button",
                  className: "btn btn-secondary btn-sm",
                  text: "Demote to archive",
                  onclick: function () {
                    state.pendingDemote = {
                      project: wl.slug || wl.rel_path,
                      pattern: pattern,
                      label: entry.heading || pattern
                    };
                    $("dialog-demote-detail").textContent = (wl.title || wl.slug) + " → " + (entry.heading || pattern);
                    openDialog("dialog-demote");
                  }
                }) : null
              );
              eList.appendChild(row);
            })(wl.entries[e]);
          }
          details.appendChild(eList);
          card.appendChild(details);
        }

        list.appendChild(card);
      })(state.worklogs[i]);
    }
  }

  function confirmDemote() {
    var req = state.pendingDemote;
    if (!req) return;
    var btn = $("btn-confirm-demote");
    btn.disabled = true;
    apiPost("/api/worklogs/demote", { project: req.project, pattern: req.pattern })
      .then(function (data) {
        closeDialog("dialog-demote");
        toast("Demoted " + (data.demoted || 1) + " entry to archive", "ok");
        state.pendingDemote = null;
        loadWorklogs();
        loadOverview();
      })
      .catch(function (err) {
        toast("Demote failed: " + err.message, "err");
      })
      .finally(function () {
        btn.disabled = false;
      });
  }

  /* ---- View 4: Vault Health Auditor ---- */
  function loadAudit() {
    return apiGet("/api/audit").then(function (data) {
      state.auditData = data;
      renderAudit(data);
    }).catch(function (err) {
      $("health-title").textContent = "Audit failed: " + err.message;
    });
  }

  function renderAudit(data) {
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
              if (pathCandidate.indexOf(".md") !== -1) inspectNote(pathCandidate);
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

  /* ---- View 5: Agent & MCP Setup ---- */
  function loadMcpConfig() {
    return apiGet("/api/mcp-config").then(function (data) {
      var clients = (data && data.clients && typeof data.clients === "object" && Object.keys(data.clients).length > 0)
        ? data.clients
        : null;
      if (!clients && data && typeof data === "object") {
        var knownKeys = ["claude_desktop", "cursor", "windsurf", "claude_code", "antigravity"];
        var defaultLabels = {
          claude_desktop: "Claude Desktop",
          cursor: "Cursor",
          windsurf: "Windsurf",
          claude_code: "Claude Code",
          antigravity: "Antigravity"
        };
        var synthesized = {};
        for (var i = 0; i < knownKeys.length; i++) {
          var k = knownKeys[i];
          if (data[k] !== undefined && data[k] !== null) {
            var entry = data[k];
            if (typeof entry === "object" && entry.json !== undefined) {
              synthesized[k] = entry;
            } else {
              synthesized[k] = { label: defaultLabels[k] || k, json: entry };
            }
          }
        }
        clients = synthesized;
      }
      state.mcpClients = clients || {};
      var keys = Object.keys(state.mcpClients);
      if (keys.length === 0) {
        $("mcp-json-output").textContent = "No MCP client templates returned by server.";
        return;
      }
      if (!state.mcpActiveClient || !state.mcpClients[state.mcpActiveClient]) {
        state.mcpActiveClient = keys[0];
      }
      renderMcpTabs();
    }).catch(function (err) {
      $("mcp-json-output").textContent = "Failed to load MCP config: " + err.message;
    });
  }

  function renderMcpTabs() {
    var tabs = $("mcp-tabs");
    clearEl(tabs);
    var clients = state.mcpClients || {};
    var keys = Object.keys(clients);
    for (var i = 0; i < keys.length; i++) {
      (function (key) {
        var c = clients[key];
        var active = key === state.mcpActiveClient;
        tabs.appendChild(el("button", {
          type: "button",
          className: "tab-btn" + (active ? " is-active" : ""),
          role: "tab",
          "aria-selected": active ? "true" : "false",
          text: c.label || key,
          onclick: function () {
            state.mcpActiveClient = key;
            renderMcpTabs();
          }
        }));
      })(keys[i]);
    }
    var current = clients[state.mcpActiveClient];
    if (current) {
      $("mcp-path-hint").textContent = current.config_path_hint
        ? "Config file hint: " + current.config_path_hint
        : "";
      var jsonStr = typeof current.json === "string"
        ? current.json
        : JSON.stringify(current.json, null, 2);
      var out = $("mcp-json-output");
      clearEl(out);
      out.appendChild(el("code", { text: jsonStr }));
    }
  }

  function testEmbedConnection(evt) {
    evt.preventDefault();
    var url = $("embed-url").value.trim();
    var model = $("embed-model").value.trim();
    var btn = $("btn-test-embed");
    var badge = $("embed-test-badge");
    var resEl = $("embed-test-result");

    btn.disabled = true;
    btn.textContent = "Testing…";
    resEl.hidden = true;
    badge.hidden = true;

    apiPost("/api/test-embed", { url: url, model: model })
      .then(function (data) {
        resEl.hidden = false;
        badge.hidden = false;
        if (data.ok) {
          badge.className = "badge badge-teal";
          badge.textContent = "Connected";
          resEl.className = "embed-result mono is-ok";
          resEl.textContent = "Connected · " + (data.dim || "?") + " dims · " + (data.latency_ms !== undefined ? data.latency_ms : "?") + " ms · " + (data.model || model || "default");
        } else {
          badge.className = "badge badge-coral";
          badge.textContent = "Failed";
          resEl.className = "embed-result mono is-err";
          resEl.textContent = "Error: " + (data.error || "Unable to connect to endpoint");
        }
      })
      .catch(function (err) {
        resEl.hidden = false;
        badge.hidden = false;
        badge.className = "badge badge-coral";
        badge.textContent = "Error";
        resEl.className = "embed-result mono is-err";
        resEl.textContent = "Error: " + err.message;
      })
      .finally(function () {
        btn.disabled = false;
        btn.textContent = "Test connection";
      });
  }

  /* ---- Sync Index ---- */
  function runSync(embed) {
    closeDialog("dialog-sync");
    var btn = $("btn-sync");
    btn.disabled = true;
    var icon = btn.querySelector(".icon");
    if (icon) icon.classList.add("is-spinning");

    apiPost("/api/sync", { embed: Boolean(embed) })
      .then(function (data) {
        if (embed) {
          var embedRes = data && data.embed;
          if (!embedRes) {
            toast("FTS5 synced · embeddings skipped (no embed URL configured)");
          } else if (embedRes.ok === false) {
            toast("FTS5 synced · embedding failed: " + (embedRes.error || "unknown error"), "err");
          } else if (embedRes.ok === true) {
            toast("Index & embeddings synced", "ok");
          } else {
            toast("FTS5 synced · embeddings skipped (no embed URL configured)");
          }
        } else {
          toast("FTS5 index synced", "ok");
        }
        return Promise.all([loadOverview(), loadGraph()]);
      })
      .catch(function (err) {
        toast("Sync failed: " + err.message, "err");
      })
      .finally(function () {
        btn.disabled = state.readOnly;
        if (icon) icon.classList.remove("is-spinning");
      });
  }

  /* ---- Inspector Drawer & Safe Markdown Renderer ---- */
  function locateOnGraph(relPath) {
    if (!relPath) return;
    switchView("graph");
    if (state.graph) {
      state.graph.focusNode(relPath, 1.2);
    }
    inspectNote(relPath);
  }

  function inspectNote(relPath) {
    if (!relPath) return;
    state.selectedNotePath = relPath;
    if (state.graph) {
      state.graph.selectNode(relPath);
      var gn = state.graph.nodeById ? state.graph.nodeById.get(relPath) : null;
      if (gn) {
        var keepDepth = state.graph.egoCenterId === relPath ? state.graph.egoHops : null;
        syncDepthUI(gn, keepDepth);
      }
    }

    var drawer = $("inspector");
    drawer.hidden = false;
    $("insp-title").textContent = "Loading…";
    $("insp-path").textContent = relPath;
    clearEl($("insp-meta"));
    clearEl($("insp-body"));

    apiGet("/api/note?path=" + encodeURIComponent(relPath)).then(function (data) {
      if (state.selectedNotePath !== relPath) return;
      renderInspector(data);
    }).catch(function (err) {
      $("insp-title").textContent = "Unable to load note";
      $("insp-body").appendChild(el("div", { className: "empty-state" },
        el("p", { className: "empty-desc", text: err.message })
      ));
    });
  }

  function renderInspector(note) {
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
            onclick: function () { locateOnGraph(p); }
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
            onclick: function () { locateOnGraph(p); }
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

  function appendInlineMarkdown(parent, text) {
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
            onclick: function () { resolveAndInspectWikilink(tgt); }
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

  function resolveAndInspectWikilink(target) {
    if (!target) return;
    if (state.graphData && Array.isArray(state.graphData.nodes)) {
      var low = target.toLowerCase();
      for (var i = 0; i < state.graphData.nodes.length; i++) {
        var n = state.graphData.nodes[i];
        var stem = n.id.split("/").pop().replace(/\.md$/i, "").toLowerCase();
        if (n.id.toLowerCase() === low || n.id.toLowerCase() === low + ".md" || stem === low) {
          locateOnGraph(n.id);
          return;
        }
      }
    }
    inspectNote(target.endsWith(".md") ? target : target + ".md");
  }

  function renderSafeMarkdown(text) {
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

  /* ---- Wire Events ---- */
  function bindEvents() {
    $("btn-brand").addEventListener("click", function () { switchView("graph"); });
    $("btn-theme").addEventListener("click", toggleTheme);
    $("btn-shortcuts").addEventListener("click", function () { openDialog("dialog-shortcuts"); });
    $("btn-close-shortcuts").addEventListener("click", function () { closeDialog("dialog-shortcuts"); });
    $("btn-sync").addEventListener("click", function () {
      if (!state.readOnly) openDialog("dialog-sync");
    });
    $("btn-sync-fts").addEventListener("click", function () { runSync(false); });
    $("btn-sync-embed").addEventListener("click", function () { runSync(true); });
    $("btn-confirm-demote").addEventListener("click", confirmDemote);

    // Rail tabs
    var tabs = document.querySelectorAll(".rail-item[data-view]");
    for (var i = 0; i < tabs.length; i++) {
      (function (btn) {
        btn.addEventListener("click", function () { switchView(btn.dataset.view); });
      })(tabs[i]);
    }

    // Global search
    var gInput = $("global-search-input");
    gInput.addEventListener("input", function () {
      clearTimeout(state.traceTimer);
      state.traceTimer = setTimeout(function () {
        runGlobalHighlight(gInput.value);
      }, 220);
    });
    $("global-search-form").addEventListener("submit", function (evt) {
      evt.preventDefault();
      var q = gInput.value.trim();
      if (!q) return;
      if (state.view === "graph") {
        runGlobalHighlight(q);
      } else {
        $("sim-query").value = q;
        switchView("search");
        runSimSearch();
      }
    });
    $("global-search-clear").addEventListener("click", function () {
      gInput.value = "";
      runGlobalHighlight("");
      gInput.focus();
    });

    // Graph trace controls
    $("btn-trace-prev").addEventListener("click", function () { stepTrace(-1); });
    $("btn-trace-next").addEventListener("click", function () { stepTrace(1); });
    $("btn-trace-fit").addEventListener("click", function () {
      if (state.graph) state.graph.fitMatches();
    });
    $("btn-trace-clear").addEventListener("click", function () {
      gInput.value = "";
      runGlobalHighlight("");
    });

    // Depth Focus controls (1-hop | 2-hop | All)
    var depthBtns = document.querySelectorAll("[data-depth]");
    for (var db = 0; db < depthBtns.length; db++) {
      (function (btn) {
        btn.addEventListener("click", function () {
          if (!state.graph) return;
          var targetId = state.graph.egoCenterId || state.selectedNotePath;
          if (!targetId) return;
          var d = btn.dataset.depth;
          state.graph.setDepthFilter(targetId, d === "all" ? null : Number(d));
        });
      })(depthBtns[db]);
    }
    $("btn-ego-exit").addEventListener("click", function () {
      if (state.graph) {
        state.graph.setDepthFilter(null, null);
        state.graph.selectNode(null);
      }
      state.selectedNotePath = null;
      $("inspector").hidden = true;
      syncDepthUI(null, null);
    });

    // Graph Projection (2D | 3D)
    var projBtns = document.querySelectorAll("[data-projection]");
    for (var pb = 0; pb < projBtns.length; pb++) {
      (function (btn) {
        btn.addEventListener("click", function () {
          var mode = btn.dataset.projection;
          if (state.graph) state.graph.setProjection(mode);
          syncProjectionUI(mode);
        });
      })(projBtns[pb]);
    }

    // Graph Color By
    var colorBtns = document.querySelectorAll("[data-color-by]");
    for (var c = 0; c < colorBtns.length; c++) {
      (function (btn) {
        btn.addEventListener("click", function () {
          for (var j = 0; j < colorBtns.length; j++) {
            colorBtns[j].classList.toggle("is-active", colorBtns[j] === btn);
          }
          if (state.graph) state.graph.setOptions({ colorBy: btn.dataset.colorBy });
        });
      })(colorBtns[c]);
    }

    // Graph option toggles
    $("opt-archives").addEventListener("change", function (e) {
      if (state.graph) state.graph.setOptions({ showArchives: e.target.checked });
    });
    $("opt-bridges").addEventListener("change", function (e) {
      if (state.graph) state.graph.setOptions({ showBridges: e.target.checked });
    });
    $("opt-orphans").addEventListener("change", function (e) {
      if (state.graph) state.graph.setOptions({ showOrphans: e.target.checked });
    });
    $("opt-labels").addEventListener("change", function (e) {
      if (state.graph) state.graph.setOptions({ showLabels: e.target.checked });
    });

    // Physics popover
    var popBtn = $("btn-physics-popover");
    var pop = $("physics-popover");
    popBtn.addEventListener("click", function () {
      var open = !pop.hidden;
      pop.hidden = open;
      popBtn.setAttribute("aria-expanded", open ? "false" : "true");
    });

    $("range-repulsion").addEventListener("input", function (e) {
      $("val-repulsion").textContent = e.target.value;
      if (state.graph) state.graph.setOptions({ repulsion: Number(e.target.value) });
    });
    $("range-distance").addEventListener("input", function (e) {
      $("val-distance").textContent = e.target.value;
      if (state.graph) state.graph.setOptions({ linkDistance: Number(e.target.value) });
    });
    $("range-bridge-sim").addEventListener("input", function (e) {
      var val = Number(e.target.value);
      $("val-bridge-sim").textContent = val.toFixed(2);
      if (state.graph) state.graph.setOptions({ bridgeMinSim: val });
      if (val < state.graphMinFetchedSim - 0.001) {
        clearTimeout(state.bridgeTimer);
        state.bridgeTimer = setTimeout(function () {
          loadGraph();
        }, 260);
      }
    });
    $("range-layer-depth").addEventListener("input", function (e) {
      var val = Number(e.target.value);
      $("val-layer-depth").textContent = String(val);
      if (state.graph) state.graph.setLayerDepth(val);
    });
    $("opt-auto-orbit").addEventListener("change", function (e) {
      if (state.graph) state.graph.setAutoOrbit(e.target.checked);
    });
    $("btn-reset-angle").addEventListener("click", function () {
      if (state.graph) state.graph.resetCamera();
    });

    // Graph toolbar buttons
    $("btn-physics-toggle").addEventListener("click", function () {
      if (state.graph) state.graph.togglePaused();
    });
    $("btn-graph-reheat").addEventListener("click", function () {
      if (state.graph) state.graph.reheat();
    });
    $("btn-graph-fit").addEventListener("click", function () {
      if (state.graph) state.graph.fitView(true);
    });
    $("btn-zoom-in").addEventListener("click", function () {
      if (state.graph) state.graph.zoomBy(1.22);
    });
    $("btn-zoom-out").addEventListener("click", function () {
      if (state.graph) state.graph.zoomBy(0.82);
    });
    var zReadoutEl = $("z-readout");
    if (zReadoutEl) {
      zReadoutEl.addEventListener("click", function () {
        if (state.graph) state.graph.setZOffset(0);
      });
      zReadoutEl.addEventListener("keydown", function (e) {
        if ((e.key === "Enter" || e.key === " ") && state.graph) {
          e.preventDefault();
          state.graph.setZOffset(0);
        }
      });
    }

    // Search simulator view
    $("sim-search-form").addEventListener("submit", function (evt) {
      evt.preventDefault();
      runSimSearch();
    });
    var chunkBtns = document.querySelectorAll("[data-sim-chunks]");
    for (var sb = 0; sb < chunkBtns.length; sb++) {
      (function (btn) {
        btn.addEventListener("click", function () {
          state.searchChunks = Number(btn.dataset.simChunks);
          for (var j = 0; j < chunkBtns.length; j++) {
            chunkBtns[j].classList.toggle("is-active", chunkBtns[j] === btn);
          }
          if ($("sim-query").value.trim()) runSimSearch();
        });
      })(chunkBtns[sb]);
    }

    // Worklogs / Health / MCP
    $("btn-refresh-worklogs").addEventListener("click", loadWorklogs);
    $("btn-rerun-audit").addEventListener("click", loadAudit);
    $("btn-copy-mcp").addEventListener("click", function () {
      var text = $("mcp-json-output").textContent || "";
      copyText(text, "MCP JSON copied");
    });
    $("embed-test-form").addEventListener("submit", testEmbedConnection);

    // Inspector actions
    $("btn-insp-close").addEventListener("click", function () {
      $("inspector").hidden = true;
      state.selectedNotePath = null;
      if (state.graph) {
        state.graph.selectNode(null);
        if (!state.graph.egoCenterId) syncDepthUI(null, null);
      } else {
        syncDepthUI(null, null);
      }
    });
    $("btn-insp-copy-path").addEventListener("click", function () {
      if (state.selectedNotePath) copyText(state.selectedNotePath, "Path copied");
    });
    $("btn-insp-locate").addEventListener("click", function () {
      if (state.selectedNotePath) locateOnGraph(state.selectedNotePath);
    });
    $("btn-insp-focus").addEventListener("click", function () {
      if (state.selectedNotePath && state.graph) {
        switchView("graph");
        state.graph.setDepthFilter(state.selectedNotePath, 1);
      }
    });

    // Global keyboard shortcuts
    document.addEventListener("keydown", function (evt) {
      var tag = evt.target && evt.target.tagName ? evt.target.tagName.toLowerCase() : "";
      var typing = tag === "input" || tag === "textarea" || tag === "select" || (evt.target && evt.target.isContentEditable);

      if ((evt.metaKey || evt.ctrlKey) && evt.key.toLowerCase() === "k") {
        evt.preventDefault();
        gInput.focus();
        gInput.select();
        return;
      }

      if (evt.key === "Escape") {
        if (!$("inspector").hidden) {
          $("inspector").hidden = true;
          state.selectedNotePath = null;
          if (state.graph) {
            state.graph.selectNode(null);
            if (!state.graph.egoCenterId) syncDepthUI(null, null);
          } else {
            syncDepthUI(null, null);
          }
        } else if (state.graph && state.graph.egoCenterId) {
          state.graph.setDepthFilter(null, null);
        } else if (!$("ego-pill").hidden) {
          if (state.graph) state.graph.selectNode(null);
          state.selectedNotePath = null;
          syncDepthUI(null, null);
        } else if (!pop.hidden) {
          pop.hidden = true;
          popBtn.setAttribute("aria-expanded", "false");
        }
        return;
      }

      if (typing) return;

      if (evt.key === "/") {
        evt.preventDefault();
        gInput.focus();
      } else if (evt.key === "?") {
        openDialog("dialog-shortcuts");
      } else if (evt.key === "1") {
        switchView("graph");
      } else if (evt.key === "2") {
        switchView("search");
      } else if (evt.key === "3") {
        switchView("worklogs");
      } else if (evt.key === "4") {
        switchView("health");
      } else if (evt.key === "5") {
        switchView("mcp");
      } else if (evt.key.toLowerCase() === "p" && state.view === "graph" && state.graph) {
        var nextProj = state.graph.options.projection === "3d" ? "2d" : "3d";
        state.graph.setProjection(nextProj);
        syncProjectionUI(nextProj);
      } else if (evt.key.toLowerCase() === "t") {
        toggleTheme();
      } else if (evt.key.toLowerCase() === "f" && state.view === "graph" && state.graph) {
        state.graph.resetCamera();
      } else if (evt.key === " " && state.view === "graph" && state.graph) {
        evt.preventDefault();
        state.graph.togglePaused();
      }
    });
  }

  /* ---- Bootstrap ---- */
  function init() {
    var parentLink = document.getElementById("parent-home-link");
    if (parentLink && API_BASE !== "") {
      parentLink.hidden = false;
    }
    initDialogs();
    initGraph();
    bindEvents();
    loadOverview().then(function () {
      loadGraph();
      // Preload rotation badge quietly
      apiGet("/api/worklogs").then(function (data) {
        state.worklogs = Array.isArray(data.worklogs) ? data.worklogs : [];
        var rot = 0;
        for (var i = 0; i < state.worklogs.length; i++) {
          if (state.worklogs[i].needs_rotation) rot++;
        }
        var b = $("badge-rotation");
        b.textContent = String(rot);
        b.hidden = rot === 0;
      }).catch(function () {});
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
