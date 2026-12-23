(function (global) {
  "use strict";

  var CATEGORY_PALETTE_DARK = [
    "#4C9AFF",
    "#2EC4B6",
    "#A78BFA",
    "#E5A93B",
    "#E86A6A",
    "#38BDF8",
    "#34D399",
    "#F472B6",
    "#FB923C",
    "#818CF8"
  ];

  var CATEGORY_PALETTE_LIGHT = [
    "#1D63D8",
    "#0F8C80",
    "#6D4CC9",
    "#B7791F",
    "#C93B3B",
    "#0284C7",
    "#059669",
    "#DB2777",
    "#EA580C",
    "#4F46E5"
  ];

  function hashString(str) {
    var h = 2166136261;
    var s = String(str || "");
    for (var i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function hexToRgba(hex, alpha) {
    if (!hex || hex.charAt(0) !== "#") return "rgba(139, 155, 180, " + alpha + ")";
    var clean = hex.slice(1);
    if (clean.length === 3) {
      clean = clean[0] + clean[0] + clean[1] + clean[1] + clean[2] + clean[2];
    }
    var n = parseInt(clean, 16);
    var r = (n >> 16) & 255;
    var g = (n >> 8) & 255;
    var b = n & 255;
    return "rgba(" + r + ", " + g + ", " + b + ", " + alpha + ")";
  }

  function getThemeColors(theme) {
    if (theme === "light") {
      return {
        isLight: true,
        canvas: "#F5F6F8",
        gridDot: "rgba(85, 101, 122, 0.22)",
        vignette: "rgba(29, 99, 216, 0.035)",
        ink: "#16202A",
        inkMuted: "#55657A",
        labelBg: "rgba(255, 255, 255, 0.90)",
        labelBgPriority: "rgba(255, 255, 255, 0.95)",
        labelBorder: "rgba(60, 85, 120, 0.22)",
        edgeBase: "rgba(60, 85, 120, 0.22)",
        edgeActive: "rgba(29, 99, 216, 0.78)",
        bridge: "#0F8C80",
        bridgeBase: "rgba(15, 140, 128, 0.34)",
        bridgeActive: "rgba(15, 140, 128, 0.92)",
        cobalt: "#1D63D8",
        teal: "#0F8C80",
        violet: "#6D4CC9",
        amber: "#B7791F",
        coral: "#C93B3B",
        nodeStroke: "#FFFFFF",
        catPalette: CATEGORY_PALETTE_LIGHT
      };
    }
    return {
      isLight: false,
      canvas: "#0D1117",
      gridDot: "rgba(139, 155, 180, 0.16)",
      vignette: "rgba(76, 154, 255, 0.045)",
      ink: "#E6EDF5",
      inkMuted: "#9BAAC2",
      labelBg: "rgba(13, 17, 23, 0.84)",
      labelBgPriority: "rgba(13, 17, 23, 0.92)",
      labelBorder: "rgba(148, 178, 224, 0.26)",
      edgeBase: "rgba(148, 178, 224, 0.22)",
      edgeActive: "rgba(148, 178, 224, 0.78)",
      bridge: "#2EC4B6",
      bridgeBase: "rgba(46, 196, 182, 0.34)",
      bridgeActive: "rgba(46, 196, 182, 0.92)",
      cobalt: "#4C9AFF",
      teal: "#2EC4B6",
      violet: "#A78BFA",
      amber: "#E5A93B",
      coral: "#E86A6A",
      nodeStroke: "#0D1117",
      catPalette: CATEGORY_PALETTE_DARK
    };
  }

  function drawRoundedRect(ctx, x, y, w, h, r) {
    var rr = Math.min(r, w * 0.5, h * 0.5);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr);
    ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  }

  /* ---- Barnes-Hut Quadtree ---- */
  function QuadNode(cx, cy, half) {
    this.cx = cx;
    this.cy = cy;
    this.half = half;
    this.mass = 0;
    this.mx = 0;
    this.my = 0;
    this.body = null;
    this.nw = null;
    this.ne = null;
    this.sw = null;
    this.se = null;
  }

  QuadNode.prototype.subdivide = function () {
    var q = this.half * 0.5;
    this.nw = new QuadNode(this.cx - q, this.cy - q, q);
    this.ne = new QuadNode(this.cx + q, this.cy - q, q);
    this.sw = new QuadNode(this.cx - q, this.cy + q, q);
    this.se = new QuadNode(this.cx + q, this.cy + q, q);
  };

  QuadNode.prototype.childFor = function (x, y) {
    if (y < this.cy) return x < this.cx ? this.nw : this.ne;
    return x < this.cx ? this.sw : this.se;
  };

  function qtInsert(root, body, depth) {
    var totalMass = root.mass + body.mass;
    root.mx = (root.mx * root.mass + body.x * body.mass) / totalMass;
    root.my = (root.my * root.mass + body.y * body.mass) / totalMass;
    root.mass = totalMass;

    if (root.nw !== null) {
      qtInsert(root.childFor(body.x, body.y), body, depth + 1);
      return;
    }

    if (root.body === null) {
      root.body = body;
      return;
    }

    if (depth >= 16) {
      return;
    }

    var existing = root.body;
    root.body = null;
    root.subdivide();
    qtInsert(root.childFor(existing.x, existing.y), existing, depth + 1);
    qtInsert(root.childFor(body.x, body.y), body, depth + 1);
  }

  function qtApplyRepulsion(node, body, strength, theta, alpha) {
    if (!node || node.mass === 0) return;
    if (node.body === body && node.nw === null) return;

    var dx = node.mx - body.x;
    var dy = node.my - body.y;
    var distSq = dx * dx + dy * dy + 16;
    var dist = Math.sqrt(distSq);

    if (node.nw === null || (node.half * 2) / dist < theta) {
      var force = (strength * node.mass * alpha) / distSq;
      if (force > 28) force = 28;
      var nx = dx / dist;
      var ny = dy / dist;
      body.vx -= nx * force;
      body.vy -= ny * force;
      return;
    }

    qtApplyRepulsion(node.nw, body, strength, theta, alpha);
    qtApplyRepulsion(node.ne, body, strength, theta, alpha);
    qtApplyRepulsion(node.sw, body, strength, theta, alpha);
    qtApplyRepulsion(node.se, body, strength, theta, alpha);
  }

  function clamp(v, min, max) {
    return v < min ? min : v > max ? max : v;
  }

  function distToQuadCurveSq(px, py, x0, y0, cx, cy, x1, y1) {
    var minSq = Infinity;
    var steps = 8;
    for (var i = 0; i <= steps; i++) {
      var t = i / steps;
      var inv = 1 - t;
      var x = inv * inv * x0 + 2 * inv * t * cx + t * t * x1;
      var y = inv * inv * y0 + 2 * inv * t * cy + t * t * y1;
      var dx = px - x;
      var dy = py - y;
      var d2 = dx * dx + dy * dy;
      if (d2 < minSq) minSq = d2;
    }
    return minSq;
  }

  /* ---- Main Graph Class ---- */
  function ObservatoryGraph(canvas, callbacks) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.cb = callbacks || {};

    this.reducedMotion = Boolean(
      global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
    this.theme = document.documentElement.getAttribute("data-theme") || "dark";
    this.colors = getThemeColors(this.theme);

    this.width = 800;
    this.height = 600;
    this.dpr = Math.min(global.devicePixelRatio || 1, 2);

    this.cam = { x: 0, y: 0, scale: 1 };
    this.camAnim = null;

    this.nodes = [];
    this.nodeById = new Map();
    this.edges = [];
    this.visibleNodes = [];
    this.visibleEdges = [];
    this.adjMap = new Map();

    this.options = {
      colorBy: "tier",
      showArchives: true,
      showBridges: true,
      showOrphans: true,
      showLabels: true,
      repulsion: 260,
      linkDistance: 92,
      bridgeMinSim: 0.78
    };
    this._customLinkDistance = false;

    this.alpha = 0;
    this.paused = this.reducedMotion;
    this.rafId = 0;
    this.lastTime = 0;
    this.pulsePhase = 0;

    this.hoveredNode = null;
    this.hoveredEdge = null;
    this.selectedId = null;
    this.activeFilter = null; // { mode, key }
    this.searchMatches = new Map(); // id -> { rank, score, mode }
    this.egoCenterId = null;
    this.egoHops = 1;
    this.egoSet = null;

    this.pointer = {
      down: false,
      dragged: false,
      id: null,
      startX: 0,
      startY: 0,
      lastX: 0,
      lastY: 0,
      node: null
    };
    this.lastClickTime = 0;
    this.lastClickNodeId = null;
    this.destroyed = false;

    this._onResize = this.resize.bind(this);
    this._onPointerDown = this._handlePointerDown.bind(this);
    this._onPointerMove = this._handlePointerMove.bind(this);
    this._onPointerUp = this._handlePointerUp.bind(this);
    this._onPointerLeave = this._handlePointerLeave.bind(this);
    this._onWheel = this._handleWheel.bind(this);
    this._tick = this._loop.bind(this);

    this.canvas.addEventListener("pointerdown", this._onPointerDown);
    global.addEventListener("pointermove", this._onPointerMove);
    global.addEventListener("pointerup", this._onPointerUp);
    this.canvas.addEventListener("pointerleave", this._onPointerLeave);
    this.canvas.addEventListener("wheel", this._onWheel, { passive: false });
    global.addEventListener("resize", this._onResize);

    if (typeof ResizeObserver === "function" && this.canvas.parentElement) {
      this._ro = new ResizeObserver(this._onResize);
      this._ro.observe(this.canvas.parentElement);
    }

    this.resize();
    this._emitPauseState();
  }

  ObservatoryGraph.prototype.destroy = function () {
    this.destroyed = true;
    if (this.rafId) cancelAnimationFrame(this.rafId);
    this.canvas.removeEventListener("pointerdown", this._onPointerDown);
    global.removeEventListener("pointermove", this._onPointerMove);
    global.removeEventListener("pointerup", this._onPointerUp);
    this.canvas.removeEventListener("pointerleave", this._onPointerLeave);
    this.canvas.removeEventListener("wheel", this._onWheel);
    global.removeEventListener("resize", this._onResize);
    if (this._ro) this._ro.disconnect();
  };

  ObservatoryGraph.prototype.resize = function () {
    var parent = this.canvas.parentElement;
    var w = parent ? parent.clientWidth : global.innerWidth;
    var h = parent ? parent.clientHeight : global.innerHeight;
    if (w <= 0 || h <= 0) return;
    this.width = w;
    this.height = h;
    this.dpr = Math.min(global.devicePixelRatio || 1, 2);
    this.canvas.width = Math.round(w * this.dpr);
    this.canvas.height = Math.round(h * this.dpr);
    this.canvas.style.width = w + "px";
    this.canvas.style.height = h + "px";
    this.render();
  };

  ObservatoryGraph.prototype.setTheme = function (theme) {
    this.theme = theme === "light" ? "light" : "dark";
    this.colors = getThemeColors(this.theme);
    this._emitLegend();
    this.render();
  };

  ObservatoryGraph.prototype._tierGroup = function (node) {
    if (node.is_orphan) return "orphan";
    if (node.is_archive) return "archive";
    var tier = String(node.tier || "").toLowerCase();
    if (tier === "core" || tier === "moc" || tier === "index" || tier === "focus") return "core";
    if (tier === "project" || tier === "worklog" || tier === "active_project") return "project";
    if (tier === "active" || tier === "knowledge" || tier === "research" || tier === "guide") return "knowledge";
    if (tier === "archive" || tier === "archived") return "archive";
    if (node.has_active_state) return "project";
    if ((node.degree || 0) >= 8) return "core";
    return "knowledge";
  };

  ObservatoryGraph.prototype._tierColor = function (group) {
    var c = this.colors;
    if (group === "core") return c.cobalt;
    if (group === "project") return c.teal;
    if (group === "knowledge") return c.violet;
    if (group === "archive") return c.amber;
    if (group === "orphan") return c.coral;
    return c.violet;
  };

  ObservatoryGraph.prototype._tierLabel = function (group) {
    if (group === "core") return "Core / MOC";
    if (group === "project") return "Active project";
    if (group === "knowledge") return "Knowledge";
    if (group === "archive") return "Archive";
    if (group === "orphan") return "Orphan";
    return group;
  };

  ObservatoryGraph.prototype._categoryColor = function (cat) {
    var name = String(cat || "uncategorized");
    var idx = hashString(name) % this.colors.catPalette.length;
    return this.colors.catPalette[idx];
  };

  ObservatoryGraph.prototype.getNodeColor = function (node) {
    if (this.options.colorBy === "category") {
      return this._categoryColor(node.category || "uncategorized");
    }
    return this._tierColor(this._tierGroup(node));
  };

  ObservatoryGraph.prototype.getNodeGroupKey = function (node) {
    if (this.options.colorBy === "category") {
      return String(node.category || "uncategorized");
    }
    return this._tierGroup(node);
  };

  ObservatoryGraph.prototype.loadData = function (data) {
    var prevPos = new Map();
    for (var i = 0; i < this.nodes.length; i++) {
      prevPos.set(this.nodes[i].id, { x: this.nodes[i].x, y: this.nodes[i].y });
    }

    var rawNodes = (data && Array.isArray(data.nodes)) ? data.nodes : [];
    var rawEdges = (data && Array.isArray(data.edges)) ? data.edges : [];
    var n = rawNodes.length;
    var initRadius = Math.max(220, 42 * Math.sqrt(Math.max(n, 1)));
    var GOLDEN_ANGLE = 2.399963229728653;

    this.nodes = [];
    this.nodeById = new Map();

    // First pass: construct nodes and group by domain sector for organic constellation islands
    var sectorBuckets = new Map();
    for (var j = 0; j < n; j++) {
      var r = rawNodes[j];
      var deg = Number(r.degree || 0);
      var chunks = Number(r.chunks || 0);
      var radius = 3.2 + Math.min(9.5, Math.log1p(deg) * 2.1 + Math.sqrt(Math.max(chunks, 0)) * 0.45);
      var node = {
        id: r.id,
        title: r.title || r.id,
        tier: r.tier || "active",
        category: r.category || "uncategorized",
        chunks: chunks,
        bytes: Number(r.bytes || 0),
        updated: r.updated || "",
        degree: deg,
        in_degree: Number(r.in_degree || 0),
        out_degree: Number(r.out_degree || 0),
        is_archive: Boolean(r.is_archive),
        is_orphan: Boolean(r.is_orphan),
        has_active_state: Boolean(r.has_active_state),
        radius: radius,
        mass: 1 + Math.log1p(deg) * 0.35,
        x: 0,
        y: 0,
        vx: 0,
        vy: 0,
        fx: null,
        fy: null
      };
      this.nodes.push(node);
      this.nodeById.set(node.id, node);

      var gKey = this.getNodeGroupKey(node);
      if (!sectorBuckets.has(gKey)) sectorBuckets.set(gKey, []);
      sectorBuckets.get(gKey).push(node);
    }

    // Assign angular sectors proportional to group size so islands breathe evenly
    var sectorKeys = Array.from(sectorBuckets.keys()).sort();
    var cursorAngle = -Math.PI * 0.5;
    for (var sIdx = 0; sIdx < sectorKeys.length; sIdx++) {
      var sk = sectorKeys[sIdx];
      var bucket = sectorBuckets.get(sk);
      var bLen = bucket.length;
      var sectorSpan = (bLen / Math.max(n, 1)) * Math.PI * 2;
      var sectorCenter = cursorAngle + sectorSpan * 0.5;
      var halfUsable = sectorSpan * 0.42;
      cursorAngle += sectorSpan;

      // Sort hubs earlier inside each sector for balanced spiral spacing
      bucket.sort(function (a, b) { return (b.degree || 0) - (a.degree || 0); });
      for (var bi = 0; bi < bLen; bi++) {
        var bn = bucket[bi];
        var old = prevPos.get(bn.id);
        if (old) {
          bn.x = old.x;
          bn.y = old.y;
          continue;
        }
        var tFrac = (bi + 0.5) / Math.max(bLen, 1);
        var spiralAngle = ((bi * GOLDEN_ANGLE) % (Math.PI * 2)) / (Math.PI * 2) - 0.5;
        var angle = sectorCenter + spiralAngle * 2 * Math.max(halfUsable, 0.14);
        var tierGrp = this._tierGroup(bn);
        var radScale;
        if (this.options.colorBy === "tier" && tierGrp === "core") {
          radScale = 0.16 + 0.42 * Math.sqrt(tFrac);
        } else if (this.options.colorBy === "tier" && tierGrp === "orphan") {
          radScale = 0.78 + 0.28 * Math.sqrt(tFrac);
        } else {
          radScale = 0.28 + 0.72 * Math.sqrt(tFrac);
        }
        var radDist = initRadius * radScale;
        bn.x = Math.cos(angle) * radDist;
        bn.y = Math.sin(angle) * radDist;
      }
    }

    this.edges = [];
    for (var k = 0; k < rawEdges.length; k++) {
      var e = rawEdges[k];
      var s = this.nodeById.get(e.source);
      var t = this.nodeById.get(e.target);
      if (!s || !t || s === t) continue;
      this.edges.push({
        source: s,
        target: t,
        type: e.type === "semantic" ? "semantic" : "wikilink",
        weight: Number(e.weight || 1),
        curveDir: (k % 2 === 0 ? 1 : -1)
      });
    }

    if (this.egoCenterId && !this.nodeById.has(this.egoCenterId)) {
      this.egoCenterId = null;
      this.egoSet = null;
    }

    this._rebuildVisible();
    this._emitLegend();

    if (this.reducedMotion) {
      this.alpha = 1.0;
      for (var tIdx = 0; tIdx < 120; tIdx++) {
        this._physicsStep();
      }
      this.alpha = 0;
      this.paused = true;
      this._emitPauseState();
      this.fitView(false);
    } else {
      if (prevPos.size === 0) {
        this.alpha = 1.0;
        for (var wIdx = 0; wIdx < 110; wIdx++) {
          this._physicsStep();
        }
        this.alpha = Math.max(this.alpha, 0.22);
      } else {
        this.alpha = 0.55;
      }
      if (!this.paused) this._ensureLoop();
      this.fitView(false);
    }
    this.render();
  };

  ObservatoryGraph.prototype._rebuildVisible = function () {
    var allowed = new Set();
    var showArch = this.options.showArchives;
    var showOrph = this.options.showOrphans;

    if (this.egoCenterId && this.nodeById.has(this.egoCenterId)) {
      this._computeEgoSet();
    } else {
      this.egoSet = null;
    }

    this.visibleNodes = [];
    for (var i = 0; i < this.nodes.length; i++) {
      var n = this.nodes[i];
      if (!showArch && n.is_archive && n.id !== this.egoCenterId) continue;
      if (!showOrph && n.is_orphan && n.id !== this.egoCenterId) continue;
      if (this.egoSet && !this.egoSet.has(n.id)) continue;
      allowed.add(n.id);
      this.visibleNodes.push(n);
    }

    this.visibleEdges = [];
    this.adjMap = new Map();
    for (var a = 0; a < this.visibleNodes.length; a++) {
      this.adjMap.set(this.visibleNodes[a].id, new Set());
    }

    var showBridges = this.options.showBridges;
    var minSim = this.options.bridgeMinSim;
    for (var j = 0; j < this.edges.length; j++) {
      var e = this.edges[j];
      if (!allowed.has(e.source.id) || !allowed.has(e.target.id)) continue;
      if (e.type === "semantic") {
        if (!showBridges || e.weight < minSim) continue;
      }
      this.visibleEdges.push(e);
      this.adjMap.get(e.source.id).add(e.target.id);
      this.adjMap.get(e.target.id).add(e.source.id);
    }

    if (this.cb.onStatsChange) {
      var wikiCount = 0;
      var bridgeCount = 0;
      for (var c = 0; c < this.visibleEdges.length; c++) {
        if (this.visibleEdges[c].type === "semantic") bridgeCount++;
        else wikiCount++;
      }
      this.cb.onStatsChange({
        nodes: this.visibleNodes.length,
        wikilinks: wikiCount,
        bridges: bridgeCount
      });
    }
  };

  ObservatoryGraph.prototype._computeEgoSet = function () {
    var visited = new Set();
    var frontier = [this.egoCenterId];
    visited.add(this.egoCenterId);

    for (var hop = 0; hop < this.egoHops; hop++) {
      var next = [];
      for (var i = 0; i < this.edges.length; i++) {
        var e = this.edges[i];
        if (e.type === "semantic" && (!this.options.showBridges || e.weight < this.options.bridgeMinSim)) {
          continue;
        }
        var sIn = frontier.indexOf(e.source.id) !== -1;
        var tIn = frontier.indexOf(e.target.id) !== -1;
        if (sIn && !visited.has(e.target.id)) {
          visited.add(e.target.id);
          next.push(e.target.id);
        } else if (tIn && !visited.has(e.source.id)) {
          visited.add(e.source.id);
          next.push(e.source.id);
        }
      }
      frontier = next;
    }
    this.egoSet = visited;
  };

  ObservatoryGraph.prototype._emitLegend = function () {
    if (!this.cb.onLegendChange) return;
    var counts = new Map();
    var colorMap = new Map();
    for (var i = 0; i < this.nodes.length; i++) {
      var n = this.nodes[i];
      var key = this.getNodeGroupKey(n);
      counts.set(key, (counts.get(key) || 0) + 1);
      if (!colorMap.has(key)) colorMap.set(key, this.getNodeColor(n));
    }

    var items = [];
    if (this.options.colorBy === "tier") {
      var order = ["core", "project", "knowledge", "archive", "orphan"];
      for (var j = 0; j < order.length; j++) {
        var g = order[j];
        if (!counts.has(g)) continue;
        items.push({
          key: g,
          label: this._tierLabel(g),
          color: this._tierColor(g),
          count: counts.get(g)
        });
      }
    } else {
      var keys = Array.from(counts.keys()).sort(function (a, b) {
        return counts.get(b) - counts.get(a);
      });
      for (var k = 0; k < Math.min(keys.length, 10); k++) {
        var ck = keys[k];
        items.push({
          key: ck,
          label: ck,
          color: colorMap.get(ck),
          count: counts.get(ck)
        });
      }
    }

    this.cb.onLegendChange({
      mode: this.options.colorBy,
      items: items,
      activeKey: (this.activeFilter && this.activeFilter.mode === this.options.colorBy)
        ? this.activeFilter.key
        : null,
      showBridges: this.options.showBridges,
      bridgeColor: this.colors.bridge
    });
  };

  ObservatoryGraph.prototype._emitPauseState = function () {
    if (this.cb.onPauseChange) this.cb.onPauseChange(this.paused);
  };

  ObservatoryGraph.prototype._emitZoom = function () {
    if (this.cb.onZoomChange) this.cb.onZoomChange(this.cam.scale);
  };

  ObservatoryGraph.prototype.setOptions = function (patch) {
    var needRebuild = false;
    var needLegend = false;
    var needReheat = false;

    if (patch.colorBy !== undefined && patch.colorBy !== this.options.colorBy) {
      this.options.colorBy = patch.colorBy;
      this.activeFilter = null;
      needLegend = true;
    }
    if (patch.showArchives !== undefined) {
      this.options.showArchives = Boolean(patch.showArchives);
      needRebuild = true;
    }
    if (patch.showBridges !== undefined) {
      this.options.showBridges = Boolean(patch.showBridges);
      needRebuild = true;
      needLegend = true;
    }
    if (patch.showOrphans !== undefined) {
      this.options.showOrphans = Boolean(patch.showOrphans);
      needRebuild = true;
    }
    if (patch.showLabels !== undefined) {
      this.options.showLabels = Boolean(patch.showLabels);
    }
    if (patch.repulsion !== undefined) {
      this.options.repulsion = Number(patch.repulsion);
      needReheat = true;
    }
    if (patch.linkDistance !== undefined) {
      this.options.linkDistance = Number(patch.linkDistance);
      this._customLinkDistance = true;
      needReheat = true;
    }
    if (patch.bridgeMinSim !== undefined) {
      this.options.bridgeMinSim = Number(patch.bridgeMinSim);
      needRebuild = true;
    }

    if (needRebuild) this._rebuildVisible();
    if (needLegend) this._emitLegend();
    if (needReheat && !this.paused) {
      this.alpha = Math.max(this.alpha, 0.45);
      this._ensureLoop();
    }
    this.render();
  };

  ObservatoryGraph.prototype.setActiveFilter = function (key) {
    if (!key || (this.activeFilter && this.activeFilter.key === key && this.activeFilter.mode === this.options.colorBy)) {
      this.activeFilter = null;
    } else {
      this.activeFilter = { mode: this.options.colorBy, key: key };
    }
    this._emitLegend();
    this.render();
  };

  ObservatoryGraph.prototype.setSearchMatches = function (matchMap) {
    this.searchMatches = matchMap instanceof Map ? matchMap : new Map();
    if (this.searchMatches.size > 0 && !this.reducedMotion) {
      this._ensureLoop();
    }
    this.render();
  };

  ObservatoryGraph.prototype.selectNode = function (nodeId) {
    this.selectedId = nodeId || null;
    this.render();
  };

  ObservatoryGraph.prototype.enterEgo = function (nodeId, hops) {
    if (!this.nodeById.has(nodeId)) return;
    this.egoCenterId = nodeId;
    this.egoHops = hops === 2 ? 2 : 1;
    this._rebuildVisible();
    this.fitView(true);
    if (this.cb.onEgoChange) {
      var n = this.nodeById.get(nodeId);
      this.cb.onEgoChange({ active: true, node: n, hops: this.egoHops });
    }
    this.render();
  };

  ObservatoryGraph.prototype.exitEgo = function () {
    if (!this.egoCenterId) return;
    this.egoCenterId = null;
    this.egoSet = null;
    this._rebuildVisible();
    this.fitView(true);
    if (this.cb.onEgoChange) {
      this.cb.onEgoChange({ active: false, node: null, hops: this.egoHops });
    }
    this.render();
  };

  ObservatoryGraph.prototype.setPaused = function (paused) {
    this.paused = Boolean(paused);
    this._emitPauseState();
    if (!this.paused && this.alpha <= 0.002) {
      this.alpha = 0.25;
    }
    if (!this.paused) this._ensureLoop();
  };

  ObservatoryGraph.prototype.togglePaused = function () {
    this.setPaused(!this.paused);
  };

  ObservatoryGraph.prototype.reheat = function () {
    this.alpha = 0.85;
    if (this.paused) {
      this.paused = false;
      this._emitPauseState();
    }
    this._ensureLoop();
  };

  ObservatoryGraph.prototype.zoomBy = function (factor, sx, sy) {
    var cx = sx !== undefined ? sx : this.width * 0.5;
    var cy = sy !== undefined ? sy : this.height * 0.5;
    var wx = (cx - this.width * 0.5) / this.cam.scale + this.cam.x;
    var wy = (cy - this.height * 0.5) / this.cam.scale + this.cam.y;
    var newScale = clamp(this.cam.scale * factor, 0.14, 4.5);
    this.cam.scale = newScale;
    this.cam.x = wx - (cx - this.width * 0.5) / newScale;
    this.cam.y = wy - (cy - this.height * 0.5) / newScale;
    this.camAnim = null;
    this._emitZoom();
    this.render();
  };

  ObservatoryGraph.prototype._animateCamera = function (tx, ty, ts) {
    if (this.reducedMotion) {
      this.cam.x = tx;
      this.cam.y = ty;
      this.cam.scale = ts;
      this.camAnim = null;
      this._emitZoom();
      this.render();
      return;
    }
    this.camAnim = {
      sx: this.cam.x,
      sy: this.cam.y,
      ss: this.cam.scale,
      tx: tx,
      ty: ty,
      ts: ts,
      start: performance.now(),
      duration: 340
    };
    this._ensureLoop();
  };

  ObservatoryGraph.prototype.fitNodes = function (list, animate) {
    if (!list || list.length === 0) return;
    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (var i = 0; i < list.length; i++) {
      var n = list[i];
      if (n.x - n.radius < minX) minX = n.x - n.radius;
      if (n.x + n.radius > maxX) maxX = n.x + n.radius;
      if (n.y - n.radius < minY) minY = n.y - n.radius;
      if (n.y + n.radius > maxY) maxY = n.y + n.radius;
    }
    var bw = Math.max(maxX - minX, 160);
    var bh = Math.max(maxY - minY, 160);
    var targetScale = clamp(Math.min((this.width * 0.84) / bw, (this.height * 0.82) / bh), 0.16, 2.2);
    var cx = (minX + maxX) * 0.5;
    var cy = (minY + maxY) * 0.5;
    if (animate === false) {
      this.cam.x = cx;
      this.cam.y = cy;
      this.cam.scale = targetScale;
      this._emitZoom();
      this.render();
    } else {
      this._animateCamera(cx, cy, targetScale);
    }
  };

  ObservatoryGraph.prototype.fitView = function (animate) {
    this.fitNodes(this.visibleNodes, animate);
  };

  ObservatoryGraph.prototype.fitMatches = function () {
    if (this.searchMatches.size === 0) return;
    var matched = [];
    for (var i = 0; i < this.visibleNodes.length; i++) {
      if (this.searchMatches.has(this.visibleNodes[i].id)) {
        matched.push(this.visibleNodes[i]);
      }
    }
    if (matched.length > 0) this.fitNodes(matched, true);
  };

  ObservatoryGraph.prototype.focusNode = function (nodeId, minScale) {
    var n = this.nodeById.get(nodeId);
    if (!n) return;
    this.selectedId = nodeId;
    var targetScale = Math.max(this.cam.scale, minScale || 1.15);
    this._animateCamera(n.x, n.y, clamp(targetScale, 0.25, 2.4));
  };

  ObservatoryGraph.prototype._resolveCollisions = function (nodes) {
    var count = nodes.length;
    if (count < 2) return;
    var cellSize = 48;
    var grid = new Map();

    for (var i = 0; i < count; i++) {
      var n = nodes[i];
      var gx = Math.floor(n.x / cellSize);
      var gy = Math.floor(n.y / cellSize);
      var key = gx + "," + gy;
      var cell = grid.get(key);
      if (!cell) {
        cell = [];
        grid.set(key, cell);
      }
      cell.push(i);
    }

    for (var a = 0; a < count; a++) {
      var na = nodes[a];
      var agx = Math.floor(na.x / cellSize);
      var agy = Math.floor(na.y / cellSize);
      for (var ox = -1; ox <= 1; ox++) {
        for (var oy = -1; oy <= 1; oy++) {
          var bucket = grid.get((agx + ox) + "," + (agy + oy));
          if (!bucket) continue;
          for (var bi = 0; bi < bucket.length; bi++) {
            var b = bucket[bi];
            if (b <= a) continue;
            var nb = nodes[b];
            var dx = nb.x - na.x;
            var dy = nb.y - na.y;
            var minDist = na.radius + nb.radius + 14;
            var distSq = dx * dx + dy * dy;
            if (distSq >= minDist * minDist) continue;
            var dist = Math.sqrt(distSq);
            var nx, ny;
            if (dist < 0.01) {
              var ang = (a * 2.39996 + b * 0.618) % (Math.PI * 2);
              nx = Math.cos(ang);
              ny = Math.sin(ang);
              dist = 0.01;
            } else {
              nx = dx / dist;
              ny = dy / dist;
            }
            var overlap = (minDist - dist) * 0.52;
            var aFree = na.fx === null;
            var bFree = nb.fx === null;
            if (aFree && bFree) {
              na.x -= nx * overlap;
              na.y -= ny * overlap;
              nb.x += nx * overlap;
              nb.y += ny * overlap;
            } else if (aFree) {
              na.x -= nx * overlap * 2;
              na.y -= ny * overlap * 2;
            } else if (bFree) {
              nb.x += nx * overlap * 2;
              nb.y += ny * overlap * 2;
            }
          }
        }
      }
    }
  };

  /* ---- Physics Step ---- */
  ObservatoryGraph.prototype._physicsStep = function () {
    var nodes = this.visibleNodes;
    var edges = this.visibleEdges;
    var count = nodes.length;
    if (count === 0) return;

    var alpha = this.alpha;
    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (var i = 0; i < count; i++) {
      var ni = nodes[i];
      if (ni.x < minX) minX = ni.x;
      if (ni.x > maxX) maxX = ni.x;
      if (ni.y < minY) minY = ni.y;
      if (ni.y > maxY) maxY = ni.y;
    }

    var cx = (minX + maxX) * 0.5;
    var cy = (minY + maxY) * 0.5;
    var half = Math.max(maxX - minX, maxY - minY, 240) * 0.55 + 24;
    var qt = new QuadNode(cx, cy, half);
    for (var q = 0; q < count; q++) {
      qtInsert(qt, nodes[q], 0);
    }

    // Graph-scale repulsion so 20-node and 600-node vaults both breathe into airy constellations
    var repulseScale = Math.max(1.0, Math.sqrt(count / 45));
    var repulse = this.options.repulsion * 14 * repulseScale;
    var centerPull = 0.012 * alpha;
    for (var r = 0; r < count; r++) {
      var body = nodes[r];
      if (body.fx !== null) continue;
      qtApplyRepulsion(qt, body, repulse, 0.80, alpha);
      body.vx -= body.x * centerPull;
      body.vy -= body.y * centerPull;
    }

    var autoLinkDist = Math.max(95, Math.min(180, 60 + 5 * Math.sqrt(count)));
    var targetDist = this._customLinkDistance ? this.options.linkDistance : autoLinkDist;
    for (var eIdx = 0; eIdx < edges.length; eIdx++) {
      var e = edges[eIdx];
      var s = e.source;
      var t = e.target;
      var dx = t.x - s.x;
      var dy = t.y - s.y;
      var dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
      var degA = (this.adjMap.get(s.id) ? this.adjMap.get(s.id).size : 0) || s.degree || 1;
      var degB = (this.adjMap.get(t.id) ? this.adjMap.get(t.id).size : 0) || t.degree || 1;
      var degNorm = Math.sqrt(Math.max(degA, degB, 1));
      var desired = e.type === "semantic" ? targetDist * 1.25 : targetDist;
      var baseK = e.type === "semantic" ? 0.045 : 0.14;
      var k = baseK / degNorm;
      var force = (dist - desired) * k * alpha;
      var fx = (dx / dist) * force;
      var fy = (dy / dist) * force;
      if (s.fx === null) { s.vx += fx; s.vy += fy; }
      if (t.fx === null) { t.vx -= fx; t.vy -= fy; }
    }

    var damping = 0.78;
    for (var m = 0; m < count; m++) {
      var b = nodes[m];
      if (b.fx !== null && b.fy !== null) {
        b.x = b.fx;
        b.y = b.fy;
        b.vx = 0;
        b.vy = 0;
        continue;
      }
      b.vx *= damping;
      b.vy *= damping;
      b.vx = clamp(b.vx, -36, 36);
      b.vy = clamp(b.vy, -36, 36);
      b.x += b.vx;
      b.y += b.vy;
    }

    this._resolveCollisions(nodes);

    this.alpha *= 0.968;
    if (this.alpha < 0.002) this.alpha = 0;
  };

  /* ---- Loop ---- */
  ObservatoryGraph.prototype._ensureLoop = function () {
    if (this.rafId || this.destroyed) return;
    this.lastTime = performance.now();
    this.rafId = requestAnimationFrame(this._tick);
  };

  ObservatoryGraph.prototype._loop = function (now) {
    this.rafId = 0;
    if (this.destroyed) return;
    var dt = Math.min((now - this.lastTime) / 1000, 0.05);
    this.lastTime = now;

    var keepGoing = false;

    if (this.camAnim) {
      var p = clamp((now - this.camAnim.start) / this.camAnim.duration, 0, 1);
      var ease = 1 - Math.pow(1 - p, 3);
      this.cam.x = this.camAnim.sx + (this.camAnim.tx - this.camAnim.sx) * ease;
      this.cam.y = this.camAnim.sy + (this.camAnim.ty - this.camAnim.sy) * ease;
      this.cam.scale = this.camAnim.ss + (this.camAnim.ts - this.camAnim.ss) * ease;
      this._emitZoom();
      if (p >= 1) this.camAnim = null;
      else keepGoing = true;
    }

    if (!this.paused && this.alpha > 0.002) {
      this._physicsStep();
      if (this.alpha > 0.002) keepGoing = true;
    }

    if (this.searchMatches.size > 0 && !this.reducedMotion) {
      this.pulsePhase += dt * 2.6;
      keepGoing = true;
    }

    this.render();

    if (keepGoing) {
      this.rafId = requestAnimationFrame(this._tick);
    }
  };

  /* ---- Coordinate Conversion ---- */
  ObservatoryGraph.prototype._worldToScreen = function (wx, wy) {
    return {
      x: (wx - this.cam.x) * this.cam.scale + this.width * 0.5,
      y: (wy - this.cam.y) * this.cam.scale + this.height * 0.5
    };
  };

  ObservatoryGraph.prototype._screenToWorld = function (sx, sy) {
    return {
      x: (sx - this.width * 0.5) / this.cam.scale + this.cam.x,
      y: (sy - this.height * 0.5) / this.cam.scale + this.cam.y
    };
  };

  ObservatoryGraph.prototype._pickNode = function (sx, sy) {
    var w = this._screenToWorld(sx, sy);
    var best = null;
    var bestDist = Infinity;
    for (var i = this.visibleNodes.length - 1; i >= 0; i--) {
      var n = this.visibleNodes[i];
      var hitR = Math.max(n.radius + 5 / this.cam.scale, 8 / this.cam.scale);
      var dx = w.x - n.x;
      var dy = w.y - n.y;
      var d2 = dx * dx + dy * dy;
      if (d2 <= hitR * hitR && d2 < bestDist) {
        best = n;
        bestDist = d2;
      }
    }
    return best;
  };

  ObservatoryGraph.prototype._pickSemanticEdge = function (sx, sy) {
    var thresholdSq = 64;
    var best = null;
    var bestD2 = thresholdSq;
    for (var i = 0; i < this.visibleEdges.length; i++) {
      var e = this.visibleEdges[i];
      if (e.type !== "semantic") continue;
      var s = this._worldToScreen(e.source.x, e.source.y);
      var t = this._worldToScreen(e.target.x, e.target.y);
      var mx = (s.x + t.x) * 0.5;
      var my = (s.y + t.y) * 0.5;
      var dx = t.x - s.x;
      var dy = t.y - s.y;
      var len = Math.hypot(dx, dy) || 1;
      var offset = Math.min(28, len * 0.14) * e.curveDir;
      var cx = mx - (dy / len) * offset;
      var cy = my + (dx / len) * offset;
      var d2 = distToQuadCurveSq(sx, sy, s.x, s.y, cx, cy, t.x, t.y);
      if (d2 < bestD2) {
        bestD2 = d2;
        best = e;
      }
    }
    return best;
  };

  /* ---- Pointer Events ---- */
  ObservatoryGraph.prototype._canvasPos = function (evt) {
    var rect = this.canvas.getBoundingClientRect();
    return { x: evt.clientX - rect.left, y: evt.clientY - rect.top };
  };

  ObservatoryGraph.prototype._handlePointerDown = function (evt) {
    if (evt.button !== 0) return;
    var pos = this._canvasPos(evt);
    var node = this._pickNode(pos.x, pos.y);
    this.pointer.down = true;
    this.pointer.dragged = false;
    this.pointer.id = evt.pointerId;
    this.pointer.startX = pos.x;
    this.pointer.startY = pos.y;
    this.pointer.lastX = pos.x;
    this.pointer.lastY = pos.y;
    this.pointer.node = node;
    this.camAnim = null;
    if (node) {
      node.fx = node.x;
      node.fy = node.y;
      this.canvas.classList.add("is-dragging");
    } else {
      this.canvas.classList.add("is-dragging");
    }
  };

  ObservatoryGraph.prototype._handlePointerMove = function (evt) {
    var pos = this._canvasPos(evt);
    if (this.pointer.down && evt.pointerId === this.pointer.id) {
      var dx = pos.x - this.pointer.lastX;
      var dy = pos.y - this.pointer.lastY;
      this.pointer.lastX = pos.x;
      this.pointer.lastY = pos.y;
      if (Math.hypot(pos.x - this.pointer.startX, pos.y - this.pointer.startY) > 3) {
        this.pointer.dragged = true;
      }
      if (this.pointer.node) {
        var w = this._screenToWorld(pos.x, pos.y);
        this.pointer.node.fx = w.x;
        this.pointer.node.fy = w.y;
        this.pointer.node.x = w.x;
        this.pointer.node.y = w.y;
        if (!this.paused) {
          this.alpha = Math.max(this.alpha, 0.18);
          this._ensureLoop();
        }
      } else {
        this.cam.x -= dx / this.cam.scale;
        this.cam.y -= dy / this.cam.scale;
      }
      this._hideTooltip();
      this.render();
      return;
    }

    if (evt.target !== this.canvas) return;
    var hoverN = this._pickNode(pos.x, pos.y);
    var hoverE = hoverN ? null : this._pickSemanticEdge(pos.x, pos.y);

    if (hoverN !== this.hoveredNode || hoverE !== this.hoveredEdge) {
      this.hoveredNode = hoverN;
      this.hoveredEdge = hoverE;
      this.canvas.classList.toggle("is-pointer", Boolean(hoverN));
      this.render();
    }

    if (hoverN && this.cb.onHoverNode) {
      this.cb.onHoverNode({ node: hoverN, x: pos.x, y: pos.y });
    } else if (hoverE && this.cb.onHoverEdge) {
      this.cb.onHoverEdge({ edge: hoverE, x: pos.x, y: pos.y });
    } else {
      this._hideTooltip();
    }
  };

  ObservatoryGraph.prototype._handlePointerUp = function (evt) {
    if (!this.pointer.down || evt.pointerId !== this.pointer.id) return;
    var dragged = this.pointer.dragged;
    var node = this.pointer.node;
    this.pointer.down = false;
    this.pointer.id = null;
    this.pointer.node = null;
    this.canvas.classList.remove("is-dragging");

    if (node) {
      node.fx = null;
      node.fy = null;
    }

    if (!dragged && node) {
      var now = performance.now();
      if (this.lastClickNodeId === node.id && (now - this.lastClickTime) < 340) {
        this.lastClickTime = 0;
        this.lastClickNodeId = null;
        this.enterEgo(node.id, 1);
      } else {
        this.lastClickTime = now;
        this.lastClickNodeId = node.id;
        this.selectedId = node.id;
        if (this.cb.onSelectNode) this.cb.onSelectNode(node);
        this.render();
      }
    }
  };

  ObservatoryGraph.prototype._handlePointerLeave = function () {
    if (this.pointer.down) return;
    if (this.hoveredNode || this.hoveredEdge) {
      this.hoveredNode = null;
      this.hoveredEdge = null;
      this.canvas.classList.remove("is-pointer");
      this.render();
    }
    this._hideTooltip();
  };

  ObservatoryGraph.prototype._hideTooltip = function () {
    if (this.cb.onHoverClear) this.cb.onHoverClear();
  };

  ObservatoryGraph.prototype._handleWheel = function (evt) {
    evt.preventDefault();
    var pos = this._canvasPos(evt);
    var factor = evt.deltaY < 0 ? 1.13 : 0.885;
    this.zoomBy(factor, pos.x, pos.y);
  };

  /* ---- Rendering ---- */
  ObservatoryGraph.prototype.render = function () {
    var ctx = this.ctx;
    var w = this.width;
    var h = this.height;
    if (w <= 0 || h <= 0) return;

    var c = this.colors;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);

    // 1. Canvas void background
    ctx.fillStyle = c.canvas;
    ctx.fillRect(0, 0, w, h);

    // Subtle radial observatory depth
    var grad = ctx.createRadialGradient(w * 0.5, h * 0.48, 20, w * 0.5, h * 0.48, Math.max(w, h) * 0.65);
    grad.addColorStop(0, c.vignette);
    grad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    // 2. Zoom-adaptive dotted grid
    var stepWorld = 48;
    if (this.cam.scale < 0.45) stepWorld = 120;
    else if (this.cam.scale < 0.8) stepWorld = 72;
    var stepScreen = stepWorld * this.cam.scale;
    if (stepScreen >= 18) {
      var offX = ((-this.cam.x * this.cam.scale + w * 0.5) % stepScreen + stepScreen) % stepScreen;
      var offY = ((-this.cam.y * this.cam.scale + h * 0.5) % stepScreen + stepScreen) % stepScreen;
      ctx.fillStyle = c.gridDot;
      for (var gx = offX; gx < w; gx += stepScreen) {
        for (var gy = offY; gy < h; gy += stepScreen) {
          ctx.fillRect(gx - 0.75, gy - 0.75, 1.5, 1.5);
        }
      }
    }

    var focusId = this.hoveredNode ? this.hoveredNode.id : null;
    var focusNeighbors = focusId ? (this.adjMap.get(focusId) || new Set()) : null;
    var hasSearch = this.searchMatches.size > 0;
    var hasFilter = Boolean(this.activeFilter && this.activeFilter.mode === this.options.colorBy);

    // Helper: determines alpha opacity for a node
    var self = this;
    function nodeAlpha(n) {
      if (focusId) {
        if (n.id === focusId || focusNeighbors.has(n.id)) return 1;
        return 0.14;
      }
      if (hasSearch) {
        if (self.searchMatches.has(n.id)) return 1;
        return 0.18;
      }
      if (hasFilter) {
        return self.getNodeGroupKey(n) === self.activeFilter.key ? 1 : 0.16;
      }
      if (n.is_archive && n.id !== self.selectedId) return 0.74;
      return 1;
    }

    // 3. Edges (wikilinks then semantic bridges)
    var edges = this.visibleEdges;
    for (var i = 0; i < edges.length; i++) {
      var e = edges[i];
      if (e.type === "semantic") continue;
      var s = this._worldToScreen(e.source.x, e.source.y);
      var t = this._worldToScreen(e.target.x, e.target.y);
      if (
        (s.x < -80 && t.x < -80) || (s.x > w + 80 && t.x > w + 80) ||
        (s.y < -80 && t.y < -80) || (s.y > h + 80 && t.y > h + 80)
      ) continue;

      var isActive = false;
      var edgeOpacity = 1;
      if (focusId) {
        isActive = (e.source.id === focusId || e.target.id === focusId);
        edgeOpacity = isActive ? 1 : 0.14;
      } else if (this.selectedId && (e.source.id === this.selectedId || e.target.id === this.selectedId)) {
        isActive = true;
        edgeOpacity = 1;
      } else if (hasSearch) {
        var bothMatch = this.searchMatches.has(e.source.id) && this.searchMatches.has(e.target.id);
        isActive = bothMatch;
        edgeOpacity = bothMatch ? 0.85 : 0.18;
      } else if (hasFilter) {
        var sMatch = this.getNodeGroupKey(e.source) === this.activeFilter.key;
        var tMatch = this.getNodeGroupKey(e.target) === this.activeFilter.key;
        edgeOpacity = (sMatch && tMatch) ? 1 : (sMatch || tMatch ? 0.45 : 0.14);
      }

      ctx.beginPath();
      ctx.moveTo(s.x, s.y);
      ctx.lineTo(t.x, t.y);
      ctx.strokeStyle = isActive ? c.edgeActive : c.edgeBase;
      ctx.globalAlpha = edgeOpacity;
      ctx.lineWidth = isActive ? 1.5 : 0.95;
      ctx.stroke();

      // Subtle directional arrowhead on highlighted edges
      if (isActive || this.cam.scale > 1.35) {
        var ang = Math.atan2(t.y - s.y, t.x - s.x);
        var tr = e.target.radius * clamp(this.cam.scale, 0.42, 1.35) + 4;
        var ax = t.x - Math.cos(ang) * tr;
        var ay = t.y - Math.sin(ang) * tr;
        var aLen = isActive ? 6 : 4.5;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - aLen * Math.cos(ang - 0.42), ay - aLen * Math.sin(ang - 0.42));
        ctx.lineTo(ax - aLen * Math.cos(ang + 0.42), ay - aLen * Math.sin(ang + 0.42));
        ctx.closePath();
        ctx.fillStyle = isActive ? c.edgeActive : c.edgeBase;
        ctx.fill();
      }
    }

    // Semantic bridges (dashed curved bioluminescent teal arcs)
    ctx.setLineDash([4, 4]);
    for (var b = 0; b < edges.length; b++) {
      var be = edges[b];
      if (be.type !== "semantic") continue;
      var bs = this._worldToScreen(be.source.x, be.source.y);
      var bt = this._worldToScreen(be.target.x, be.target.y);
      var mx = (bs.x + bt.x) * 0.5;
      var my = (bs.y + bt.y) * 0.5;
      var dx = bt.x - bs.x;
      var dy = bt.y - bs.y;
      var len = Math.hypot(dx, dy) || 1;
      var offset = Math.min(34, len * 0.16) * be.curveDir;
      var cx = mx - (dy / len) * offset;
      var cy = my + (dx / len) * offset;

      var isHoveredEdge = (this.hoveredEdge === be);
      var isConnectedFocus = focusId && (be.source.id === focusId || be.target.id === focusId);
      var isSelectedEdge = this.selectedId && (be.source.id === this.selectedId || be.target.id === this.selectedId);
      var bBright = isHoveredEdge || isConnectedFocus || isSelectedEdge;
      var bAlpha = 1;
      if (bBright) bAlpha = 1;
      else if (focusId) bAlpha = 0.12;
      else if (hasSearch) {
        var bothBMatch = this.searchMatches.has(be.source.id) && this.searchMatches.has(be.target.id);
        bBright = bothBMatch;
        bAlpha = bothBMatch ? 0.92 : 0.16;
      } else if (hasFilter) bAlpha = 0.22;

      ctx.beginPath();
      ctx.moveTo(bs.x, bs.y);
      ctx.quadraticCurveTo(cx, cy, bt.x, bt.y);
      ctx.strokeStyle = bBright ? c.bridgeActive : c.bridgeBase;
      ctx.globalAlpha = bAlpha;
      ctx.lineWidth = bBright ? 1.9 : 1.25;
      ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;

    // 4. Search pulse rings + Node halos + Node circles
    var nodes = this.visibleNodes;
    var scaleFactor = clamp(this.cam.scale, 0.42, 1.35);

    for (var ni = 0; ni < nodes.length; ni++) {
      var node = nodes[ni];
      var sp = this._worldToScreen(node.x, node.y);
      if (sp.x < -50 || sp.x > w + 50 || sp.y < -50 || sp.y > h + 50) continue;

      var r = Math.max(2.2, node.radius * scaleFactor);
      var col = this.getNodeColor(node);
      var alpha = nodeAlpha(node);
      var isSel = node.id === this.selectedId;
      var isHov = node.id === focusId;
      var isEgo = node.id === this.egoCenterId;
      var matchInfo = this.searchMatches.get(node.id);

      // Search match luminous ring
      if (matchInfo) {
        var rankBoost = clamp(1 - (matchInfo.rank || 0) * 0.05, 0.55, 1);
        var pulse = this.reducedMotion ? 0.5 : (0.5 + 0.5 * Math.sin(this.pulsePhase - (matchInfo.rank || 0) * 0.4));
        var ringR = r + 5 + pulse * 8 * rankBoost;
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, ringR, 0, Math.PI * 2);
        ctx.strokeStyle = c.cobalt;
        ctx.globalAlpha = this.reducedMotion ? 0.72 : (0.28 + (1 - pulse) * 0.55);
        ctx.lineWidth = this.reducedMotion ? 1.8 : 2;
        ctx.stroke();
      }

      // Subtle luminous outer halo for hubs / selected / hovered / ego
      if (isSel || isHov || isEgo || (node.degree >= 6 && alpha > 0.5)) {
        var haloR = r + (isSel || isHov || isEgo ? 9 : 6.5);
        var hg = ctx.createRadialGradient(sp.x, sp.y, r * 0.45, sp.x, sp.y, haloR);
        hg.addColorStop(0, hexToRgba(col, isSel || isHov ? 0.40 : 0.16));
        hg.addColorStop(1, hexToRgba(col, 0));
        ctx.globalAlpha = alpha;
        ctx.fillStyle = hg;
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, haloR, 0, Math.PI * 2);
        ctx.fill();
      }

      // Main circle
      ctx.globalAlpha = alpha;
      ctx.beginPath();
      ctx.arc(sp.x, sp.y, r, 0, Math.PI * 2);
      ctx.fillStyle = col;
      ctx.fill();
      ctx.lineWidth = isSel || isHov || isEgo ? 2.1 : 1.05;
      ctx.strokeStyle = isSel || isHov || isEgo ? c.ink : c.nodeStroke;
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // 5. Unified strict bounding-box label collision culling (zero overlap)
    if (this.options.showLabels) {
      var placedBoxes = [];
      var activeId = focusId || this.selectedId;
      var activeNeighbors = activeId ? (this.adjMap.get(activeId) || new Set()) : null;
      var maxTraceLabels = this.cam.scale < 0.85 ? 14 : 30;
      var traceLabelsDrawn = 0;

      // Build prioritized candidate list:
      // 1. hovered / selected / ego center
      // 2. search trace hits (sorted by rank #1, #2, #3...)
      // 3. 1-hop neighbors of hovered / selected
      // 4. high-degree hub nodes (scale >= 0.45) & normal nodes (scale >= 0.95)
      var tier1 = [];
      var tier2 = [];
      var tier3 = [];
      var tier4 = [];

      for (var ci = 0; ci < nodes.length; ci++) {
        var cn = nodes[ci];
        if (cn.id === focusId || cn.id === this.selectedId || cn.id === this.egoCenterId) {
          tier1.push(cn);
        } else if (this.searchMatches.has(cn.id)) {
          tier2.push(cn);
        } else if (activeNeighbors && activeNeighbors.has(cn.id)) {
          tier3.push(cn);
        } else {
          var isHub = cn.degree >= 6;
          if ((isHub && this.cam.scale >= 0.45) || this.cam.scale >= 0.95) {
            tier4.push(cn);
          }
        }
      }

      tier1.sort(function (a, b) {
        var pa = (a.id === focusId ? 3 : 0) + (a.id === self.selectedId ? 2 : 0) + (a.id === self.egoCenterId ? 1 : 0);
        var pb = (b.id === focusId ? 3 : 0) + (b.id === self.selectedId ? 2 : 0) + (b.id === self.egoCenterId ? 1 : 0);
        return pb - pa;
      });
      tier2.sort(function (a, b) {
        var ra = self.searchMatches.get(a.id).rank;
        var rb = self.searchMatches.get(b.id).rank;
        return (ra !== undefined ? ra : 999) - (rb !== undefined ? rb : 999);
      });
      tier3.sort(function (a, b) { return (b.degree || 0) - (a.degree || 0); });
      tier4.sort(function (a, b) { return (b.degree || 0) - (a.degree || 0); });

      var candidates = tier1.concat(tier2, tier3, tier4);

      ctx.font = '500 11.5px "Pretendard Variable", "Pretendard", "Apple SD Gothic Neo", "Inter", system-ui, sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      for (var li = 0; li < candidates.length; li++) {
        var ln = candidates[li];
        var isSingleFocus = (ln.id === focusId || ln.id === this.selectedId);
        var isEgoLabel = (ln.id === this.egoCenterId);
        var matchMeta = this.searchMatches.get(ln.id);
        var isTraceHit = Boolean(matchMeta);
        var isNeighbor = Boolean(activeNeighbors && activeNeighbors.has(ln.id));
        var isPriority = isSingleFocus || isEgoLabel || isTraceHit;

        if (isTraceHit && !isSingleFocus && !isEgoLabel && traceLabelsDrawn >= maxTraceLabels) {
          continue;
        }

        var lp = this._worldToScreen(ln.x, ln.y);
        if (lp.x < -80 || lp.x > w + 80 || lp.y < -40 || lp.y > h + 40) continue;

        var la = nodeAlpha(ln);
        if (la < 0.3 && !isPriority && !isNeighbor) continue;

        var rawTitle = ln.title || ln.id;
        var maxChars = isTraceHit ? 22 : 26;
        if (rawTitle.length > maxChars) rawTitle = rawTitle.slice(0, maxChars - 1) + "…";
        var label = isTraceHit ? ("#" + ((matchMeta.rank || 0) + 1) + " " + rawTitle) : rawTitle;

        var rScreen = Math.max(2.2, ln.radius * scaleFactor);
        var tw = ctx.measureText(label).width;
        var lx = lp.x - tw * 0.5 - 6;
        var ly = lp.y + rScreen + 4;
        var lw = tw + 12;
        var lh = 20;

        var collides = false;
        for (var bx = 0; bx < placedBoxes.length; bx++) {
          var box = placedBoxes[bx];
          if (lx < box.x + box.w && lx + lw > box.x && ly < box.y + box.h && ly + lh > box.y) {
            collides = true;
            break;
          }
        }
        if (collides && !isSingleFocus) continue;

        placedBoxes.push({ x: lx, y: ly, w: lw, h: lh });
        if (isTraceHit && !isSingleFocus && !isEgoLabel) traceLabelsDrawn++;

        if (isPriority || isNeighbor) {
          ctx.globalAlpha = 1;
          drawRoundedRect(ctx, lx, ly, lw, lh, 6);
          ctx.fillStyle = isPriority ? c.labelBgPriority : c.labelBg;
          ctx.fill();
          if (isPriority) {
            ctx.lineWidth = 1;
            ctx.strokeStyle = isTraceHit ? hexToRgba(c.cobalt, 0.55) : c.labelBorder;
            ctx.stroke();
          }
          ctx.fillStyle = c.ink;
        } else {
          ctx.globalAlpha = clamp(la * 0.9, 0, 0.9);
          drawRoundedRect(ctx, lx, ly, lw, lh, 5);
          ctx.fillStyle = c.labelBg;
          ctx.fill();
          ctx.fillStyle = c.inkMuted;
        }
        ctx.fillText(label, lp.x, ly + lh * 0.5 + 0.5);
      }
      ctx.globalAlpha = 1;
    }
  };

  global.ObservatoryGraph = ObservatoryGraph;
})(window);
