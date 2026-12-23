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

  var DEFAULT_YAW = 0.48;
  var DEFAULT_PITCH = 0.36;
  var DEFAULT_FOCAL = 1450;
  var DEFAULT_LAYER_DEPTH = 155;
  var PITCH_LIMIT = 1.25;
  var NEAR_PLANE = 65;
  var NEAR_FADE_END = 210;
  var Z_OFFSET_MIN = -1200;
  var Z_OFFSET_MAX = 1350;

  var STRATA = [
    { index: 0, key: "core", label: "Core / MOC", mult: -1.35 },
    { index: 1, key: "project", label: "Projects", mult: -0.35 },
    { index: 2, key: "knowledge", label: "Knowledge", mult: 0.55 },
    { index: 3, key: "archive", label: "Archive", mult: 1.45 }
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

  function clamp(v, min, max) {
    return v < min ? min : v > max ? max : v;
  }

  function nowMs() {
    if (global.performance && typeof global.performance.now === "function") {
      return global.performance.now();
    }
    return Date.now();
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
        gridDot: "rgba(85, 101, 122, 0.19)",
        vignette: "rgba(29, 99, 216, 0.04)",
        ink: "#16202A",
        inkMuted: "#55657A",
        inkFaint: "rgba(85, 101, 122, 0.72)",
        labelBg: "rgba(255, 255, 255, 0.92)",
        labelBgPriority: "rgba(255, 255, 255, 0.96)",
        labelBorder: "rgba(60, 85, 120, 0.24)",
        edgeBase: "rgba(60, 85, 120, 0.15)",
        edgeActive: "rgba(29, 99, 216, 0.82)",
        bridge: "#0F8C80",
        bridgeBase: "rgba(15, 140, 128, 0.26)",
        bridgeActive: "rgba(15, 140, 128, 0.90)",
        ringStroke: "rgba(60, 85, 120, 0.14)",
        ringLabel: "rgba(60, 85, 120, 0.68)",
        cobalt: "#1D63D8",
        teal: "#0F8C80",
        violet: "#6D4CC9",
        amber: "#B7791F",
        coral: "#C93B3B",
        nodeStroke: "#FFFFFF",
        nodeHaloBorder: "rgba(22, 32, 42, 0.18)",
        catPalette: CATEGORY_PALETTE_LIGHT
      };
    }
    return {
      isLight: false,
      canvas: "#0D1117",
      gridDot: "rgba(139, 155, 180, 0.14)",
      vignette: "rgba(76, 154, 255, 0.05)",
      ink: "#E6EDF5",
      inkMuted: "#9BAAC2",
      inkFaint: "rgba(155, 170, 194, 0.62)",
      labelBg: "rgba(13, 17, 23, 0.84)",
      labelBgPriority: "rgba(13, 17, 23, 0.92)",
      labelBorder: "rgba(148, 178, 224, 0.28)",
      edgeBase: "rgba(148, 178, 224, 0.13)",
      edgeActive: "rgba(120, 182, 255, 0.82)",
      bridge: "#2EC4B6",
      bridgeBase: "rgba(46, 196, 182, 0.26)",
      bridgeActive: "rgba(46, 196, 182, 0.90)",
      ringStroke: "rgba(148, 178, 224, 0.13)",
      ringLabel: "rgba(148, 178, 224, 0.56)",
      cobalt: "#4C9AFF",
      teal: "#2EC4B6",
      violet: "#A78BFA",
      amber: "#E5A93B",
      coral: "#E86A6A",
      nodeStroke: "#0D1117",
      nodeHaloBorder: "rgba(230, 237, 245, 0.18)",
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

  function truncateLabel(text, maxChars) {
    var s = String(text || "");
    if (s.length > maxChars) return s.slice(0, maxChars - 1) + "…";
    return s;
  }

  /* ---- Barnes-Hut Quadtree on horizontal (x, z) plane ---- */
  function QuadNode(cx, cz, half) {
    this.cx = cx;
    this.cz = cz;
    this.half = half;
    this.mass = 0;
    this.mx = 0;
    this.mz = 0;
    this.body = null;
    this.nw = null;
    this.ne = null;
    this.sw = null;
    this.se = null;
  }

  QuadNode.prototype.subdivide = function () {
    var q = this.half * 0.5;
    this.nw = new QuadNode(this.cx - q, this.cz - q, q);
    this.ne = new QuadNode(this.cx + q, this.cz - q, q);
    this.sw = new QuadNode(this.cx - q, this.cz + q, q);
    this.se = new QuadNode(this.cx + q, this.cz + q, q);
  };

  QuadNode.prototype.childFor = function (x, z) {
    if (z < this.cz) return x < this.cx ? this.nw : this.ne;
    return x < this.cx ? this.sw : this.se;
  };

  function qtInsert(root, body, depth) {
    var totalMass = root.mass + body.mass;
    root.mx = (root.mx * root.mass + body.x * body.mass) / totalMass;
    root.mz = (root.mz * root.mass + body.z * body.mass) / totalMass;
    root.mass = totalMass;

    if (root.nw !== null) {
      qtInsert(root.childFor(body.x, body.z), body, depth + 1);
      return;
    }

    if (root.body === null) {
      root.body = body;
      return;
    }

    if (depth >= 16) return;

    var existing = root.body;
    root.body = null;
    root.subdivide();
    qtInsert(root.childFor(existing.x, existing.z), existing, depth + 1);
    qtInsert(root.childFor(body.x, body.z), body, depth + 1);
  }

  function qtApplyRepulsion(node, body, strength, theta, alpha) {
    if (!node || node.mass === 0) return;
    if (node.body === body && node.nw === null) return;

    var dx = node.mx - body.x;
    var dz = node.mz - body.z;
    var distSq = dx * dx + dz * dz + 16;
    var dist = Math.sqrt(distSq);

    if (node.nw === null || (node.half * 2) / dist < theta) {
      var force = (strength * node.mass * alpha) / distSq;
      if (force > 28) force = 28;
      body.vx -= (dx / dist) * force;
      body.vz -= (dz / dist) * force;
      return;
    }

    qtApplyRepulsion(node.nw, body, strength, theta, alpha);
    qtApplyRepulsion(node.ne, body, strength, theta, alpha);
    qtApplyRepulsion(node.sw, body, strength, theta, alpha);
    qtApplyRepulsion(node.se, body, strength, theta, alpha);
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

  /* ---- Main 2D / 3D Stratified Depth Constellation Class ---- */
  function ObservatoryGraph(canvas, callbacks) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.cb = callbacks || {};

    this.reducedMotion = Boolean(
      global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
    var docTheme = (typeof document !== "undefined" && document.documentElement)
      ? document.documentElement.getAttribute("data-theme")
      : "dark";
    this.theme = docTheme === "light" ? "light" : "dark";
    this.colors = getThemeColors(this.theme);

    this.width = 800;
    this.height = 600;
    this.dpr = Math.min(global.devicePixelRatio || 1, 2);

    this.cam = {
      yaw: DEFAULT_YAW,
      pitch: DEFAULT_PITCH,
      focal: DEFAULT_FOCAL,
      scale: 1,
      panX: 0,
      panY: 0,
      zOffset: 0
    };
    this.centroid = { x: 0, y: 0, z: 0 };
    this.ringRadius = 240;

    this.projBlend = 1; // 0 = 2D flat, 1 = 3D stratified perspective
    this.projAnim = null;
    this.camAnim = null;
    this.orbitVel = { yaw: 0, pitch: 0 };
    this.dollyVel = 0;
    this._lastEmittedZ = null;

    this.nodes = [];
    this.nodeById = new Map();
    this.edges = [];
    this.visibleNodes = [];
    this.visibleEdges = [];
    this.adjMap = new Map();
    this._projList = [];
    this._projById = new Map();

    this.options = {
      projection: "3d",
      layerDepth: DEFAULT_LAYER_DEPTH,
      autoOrbit: false,
      colorBy: "tier",
      showArchives: false,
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
    this.egoHops = null; // 1, 2, or null (all)
    this.egoSet = null;

    this.lastRenderStats = {
      projection: "3d",
      nodesDrawn: 0,
      edgesDrawn: 0,
      ringsDrawn: 0,
      labelsDrawn: 0,
      labelBoxes: []
    };

    this.pointer = {
      down: false,
      dragged: false,
      mode: "orbit", // "node" | "orbit" | "pan"
      pointerId: null,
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
    this._onPointerCancel = this._handlePointerCancel.bind(this);
    this._onPointerLeave = this._handlePointerLeave.bind(this);
    this._onWheel = this._handleWheel.bind(this);
    this._onContextMenu = function (evt) { evt.preventDefault(); };
    this._tick = this._loop.bind(this);

    if (this.canvas && typeof this.canvas.addEventListener === "function") {
      this.canvas.addEventListener("pointerdown", this._onPointerDown);
      this.canvas.addEventListener("pointercancel", this._onPointerCancel);
      this.canvas.addEventListener("pointerleave", this._onPointerLeave);
      this.canvas.addEventListener("wheel", this._onWheel, { passive: false });
      this.canvas.addEventListener("contextmenu", this._onContextMenu);
    }
    if (typeof global.addEventListener === "function") {
      global.addEventListener("pointermove", this._onPointerMove);
      global.addEventListener("pointerup", this._onPointerUp);
      global.addEventListener("pointercancel", this._onPointerCancel);
      global.addEventListener("resize", this._onResize);
    }

    if (typeof global.ResizeObserver === "function" && this.canvas && this.canvas.parentElement) {
      this._ro = new global.ResizeObserver(this._onResize);
      this._ro.observe(this.canvas.parentElement);
    }

    this.resize();
    this._emitPauseState();
    this._emitProjectionState();
    this._emitDepth();
  }

  ObservatoryGraph.prototype.destroy = function () {
    this.destroyed = true;
    if (this.rafId && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(this.rafId);
    }
    if (this.canvas && typeof this.canvas.removeEventListener === "function") {
      this.canvas.removeEventListener("pointerdown", this._onPointerDown);
      this.canvas.removeEventListener("pointercancel", this._onPointerCancel);
      this.canvas.removeEventListener("pointerleave", this._onPointerLeave);
      this.canvas.removeEventListener("wheel", this._onWheel);
      this.canvas.removeEventListener("contextmenu", this._onContextMenu);
    }
    if (typeof global.removeEventListener === "function") {
      global.removeEventListener("pointermove", this._onPointerMove);
      global.removeEventListener("pointerup", this._onPointerUp);
      global.removeEventListener("pointercancel", this._onPointerCancel);
      global.removeEventListener("resize", this._onResize);
    }
    if (this._ro) this._ro.disconnect();
  };

  ObservatoryGraph.prototype.resize = function () {
    var parent = this.canvas && this.canvas.parentElement;
    var w = parent ? parent.clientWidth : (this.canvas && this.canvas.width) || global.innerWidth || 800;
    var h = parent ? parent.clientHeight : (this.canvas && this.canvas.height) || global.innerHeight || 600;
    if (w <= 0 || h <= 0) return;
    this.width = w;
    this.height = h;
    this.dpr = Math.min(global.devicePixelRatio || 1, 2);
    if (this.canvas) {
      this.canvas.width = Math.round(w * this.dpr);
      this.canvas.height = Math.round(h * this.dpr);
      if (this.canvas.style) {
        this.canvas.style.width = w + "px";
        this.canvas.style.height = h + "px";
      }
    }
    this.render();
  };

  ObservatoryGraph.prototype.setTheme = function (theme) {
    this.theme = theme === "light" ? "light" : "dark";
    this.colors = getThemeColors(this.theme);
    this._emitLegend();
    this.render();
  };

  /* ---- Stratification & Tier Helpers ---- */
  ObservatoryGraph.prototype._tierFloor = function (node) {
    var tier = String(node.tier || "").toLowerCase();
    if (node.is_archive || tier === "archive" || tier === "raw_archive" || tier === "archived") {
      return 3;
    }
    if (
      tier === "active_core" ||
      tier === "moc" ||
      tier === "core" ||
      tier === "index" ||
      tier === "focus"
    ) {
      return 0;
    }
    if (
      tier === "active_project" ||
      tier === "project" ||
      tier === "worklog"
    ) {
      return 1;
    }
    return 2;
  };

  ObservatoryGraph.prototype._applyNodeLayers = function () {
    var depth = this.options.layerDepth;
    var jitterScale = clamp(depth / 40, 0, 1);
    for (var i = 0; i < this.nodes.length; i++) {
      var n = this.nodes[i];
      var floorIdx = this._tierFloor(n);
      n.floorIndex = floorIdx;
      n.baseY = STRATA[floorIdx].mult * depth;
      n.yLayer = n.baseY + n.yJitter * jitterScale;
    }
  };

  ObservatoryGraph.prototype._tierGroup = function (node) {
    if (node.is_orphan) return "orphan";
    if (node.is_archive) return "archive";
    var tier = String(node.tier || "").toLowerCase();
    if (
      tier === "active_core" ||
      tier === "moc" ||
      tier === "core" ||
      tier === "index" ||
      tier === "focus"
    ) {
      return "core";
    }
    if (tier === "active_project" || tier === "project" || tier === "worklog") {
      return "project";
    }
    if (tier === "archive" || tier === "raw_archive" || tier === "archived") {
      return "archive";
    }
    if (
      tier === "active_knowledge" ||
      tier === "active" ||
      tier === "knowledge" ||
      tier === "research" ||
      tier === "guide"
    ) {
      return "knowledge";
    }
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
    if (group === "project") return "Projects";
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

  /* ---- 3D Projection Math ---- */
  ObservatoryGraph.prototype.projectPoint = function (px, py, pz, camOverride) {
    var cam = camOverride || this.cam;
    var cosY = Math.cos(cam.yaw);
    var sinY = Math.sin(cam.yaw);
    var cosP = Math.cos(cam.pitch);
    var sinP = Math.sin(cam.pitch);
    var x1 = px * cosY - pz * sinY;
    var z1 = px * sinY + pz * cosY;
    var y2 = py * cosP - z1 * sinP;
    var z2 = py * sinP + z1 * cosP;
    var focal = cam.focal;
    var blend = camOverride ? 1 : this.projBlend;
    var zOff = (cam.zOffset || 0) * blend;
    var relZ = (focal + z2) - zOff;
    var behindCamera = relZ <= NEAR_PLANE;
    var persp = behindCamera ? (focal / NEAR_PLANE) : (focal / relZ);
    var sx = this.width * 0.5 + cam.panX + x1 * persp * cam.scale;
    var sy = this.height * 0.5 + cam.panY + y2 * persp * cam.scale;
    return {
      x1: x1,
      z1: z1,
      y2: y2,
      z2: z2,
      cx3d: x1,
      cy3d: y2,
      relZ: relZ,
      behindCamera: behindCamera,
      persp: persp,
      sx: sx,
      sy: sy
    };
  };

  ObservatoryGraph.prototype._projectClippedSegment = function (ps, pt) {
    var aBehind = ps.relZ <= NEAR_PLANE;
    var bBehind = pt.relZ <= NEAR_PLANE;
    if (aBehind && bBehind) return null;

    var sx0 = ps.sx;
    var sy0 = ps.sy;
    var sx1 = pt.sx;
    var sy1 = pt.sy;
    var clipped = false;

    if (aBehind || bBehind) {
      var hw = this.width * 0.5;
      var hh = this.height * 0.5;
      var panX = this.cam.panX;
      var panY = this.cam.panY;
      var focal = this.cam.focal;
      var scale = this.cam.scale;
      var pNear = focal / NEAR_PLANE;

      var behind = aBehind ? ps : pt;
      var front = aBehind ? pt : ps;
      var denom = front.relZ - behind.relZ;
      if (Math.abs(denom) < 1e-6) return null;
      var t = (NEAR_PLANE - behind.relZ) / denom;
      var clipX = behind.cx3d + (front.cx3d - behind.cx3d) * t;
      var clipY = behind.cy3d + (front.cy3d - behind.cy3d) * t;
      var csx = hw + panX + clipX * pNear * scale;
      var csy = hh + panY + clipY * pNear * scale;

      if (aBehind) {
        sx0 = csx;
        sy0 = csy;
      } else {
        sx1 = csx;
        sy1 = csy;
      }
      clipped = true;
    }

    if (!isFinite(sx0) || !isFinite(sy0) || !isFinite(sx1) || !isFinite(sy1)) {
      return null;
    }
    return { sx0: sx0, sy0: sy0, sx1: sx1, sy1: sy1, clipped: clipped };
  };

  ObservatoryGraph.prototype._recomputeCentroid = function (list) {
    var nodes = list || this.visibleNodes;
    if (!nodes || nodes.length === 0) {
      this.centroid.x = 0;
      this.centroid.y = 0;
      this.centroid.z = 0;
      this.ringRadius = 220;
      return;
    }
    var minX = Infinity, maxX = -Infinity;
    var minY = Infinity, maxY = -Infinity;
    var minZ = Infinity, maxZ = -Infinity;
    var sumX = 0, sumZ = 0;
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      sumX += n.x;
      sumZ += n.z;
      if (n.x < minX) minX = n.x;
      if (n.x > maxX) maxX = n.x;
      if (n.yLayer < minY) minY = n.yLayer;
      if (n.yLayer > maxY) maxY = n.yLayer;
      if (n.z < minZ) minZ = n.z;
      if (n.z > maxZ) maxZ = n.z;
    }
    this.centroid.x = sumX / nodes.length;
    this.centroid.y = (minY + maxY) * 0.5;
    this.centroid.z = sumZ / nodes.length;

    // Robust ring radius (94th percentile so a single far orphan does not blow out rings)
    var dists = [];
    for (var j = 0; j < nodes.length; j++) {
      var dx = nodes[j].x - this.centroid.x;
      var dz = nodes[j].z - this.centroid.z;
      dists.push(Math.hypot(dx, dz));
    }
    dists.sort(function (a, b) { return a - b; });
    var pIdx = Math.min(dists.length - 1, Math.floor(dists.length * 0.94));
    this.ringRadius = Math.max(150, dists[pIdx] * 1.08);
  };

  ObservatoryGraph.prototype._computeProjections = function () {
    var nodes = this.visibleNodes;
    var nLen = nodes.length;
    var b = this.projBlend;
    var cx = this.centroid.x;
    var cy = this.centroid.y;
    var cz = this.centroid.z;
    var hw = this.width * 0.5;
    var hh = this.height * 0.5;
    var panX = this.cam.panX;
    var panY = this.cam.panY;
    var scale = this.cam.scale;
    var focal = this.cam.focal;
    var zOffEff = (this.cam.zOffset || 0) * b;
    var cosY = Math.cos(this.cam.yaw);
    var sinY = Math.sin(this.cam.yaw);
    var cosP = Math.cos(this.cam.pitch);
    var sinP = Math.sin(this.cam.pitch);

    var minZ = Infinity;
    var maxZ = -Infinity;
    var projList = new Array(nLen);
    var projById = new Map();

    for (var i = 0; i < nLen; i++) {
      var node = nodes[i];
      var px = node.x - cx;
      var py = node.yLayer - cy;
      var pz = node.z - cz;

      var sx2 = hw + panX + px * scale;
      var sy2 = hh + panY + pz * scale;

      var sx = sx2;
      var sy = sy2;
      var persp = 1;
      var z2 = 0;
      var x1 = px;
      var y2 = pz;
      var relZ = focal;
      var behindCamera = false;
      var nearFade = 1;

      if (b > 0.0001) {
        var rx1 = px * cosY - pz * sinY;
        var rz1 = px * sinY + pz * cosY;
        var ry2 = py * cosP - rz1 * sinP;
        var rz2 = py * sinP + rz1 * cosP;
        var relZ3 = (focal + rz2) - zOffEff;
        relZ = b >= 0.9999 ? relZ3 : (focal + (relZ3 - focal) * b);

        if (relZ <= NEAR_PLANE) {
          behindCamera = true;
          var pClip = focal / NEAR_PLANE;
          persp = b >= 0.9999 ? pClip : (1 + (pClip - 1) * b);
          x1 = b >= 0.9999 ? rx1 : (px + (rx1 - px) * b);
          y2 = b >= 0.9999 ? ry2 : (pz + (ry2 - pz) * b);
          z2 = b >= 0.9999 ? rz2 : (rz2 * b);
          sx = hw + panX + x1 * persp * scale;
          sy = hh + panY + y2 * persp * scale;
          nearFade = 0;
        } else {
          var persp3 = focal / relZ;
          var sx3 = hw + panX + rx1 * persp3 * scale;
          var sy3 = hh + panY + ry2 * persp3 * scale;

          if (b >= 0.9999) {
            sx = sx3;
            sy = sy3;
            persp = persp3;
            z2 = rz2;
            x1 = rx1;
            y2 = ry2;
          } else {
            sx = sx2 + (sx3 - sx2) * b;
            sy = sy2 + (sy3 - sy2) * b;
            persp = 1 + (persp3 - 1) * b;
            z2 = rz2 * b;
            x1 = px + (rx1 - px) * b;
            y2 = pz + (ry2 - pz) * b;
          }

          if (relZ < NEAR_FADE_END) {
            var rawFade = clamp((relZ - NEAR_PLANE) / (NEAR_FADE_END - NEAR_PLANE), 0, 1);
            nearFade = 1 + (rawFade - 1) * b;
          }
        }
      }

      if (!behindCamera) {
        if (z2 < minZ) minZ = z2;
        if (z2 > maxZ) maxZ = z2;
      }

      var rec = {
        node: node,
        x1: x1,
        y2: y2,
        z2: z2,
        cx3d: x1,
        cy3d: y2,
        relZ: relZ,
        behindCamera: behindCamera,
        nearFade: nearFade,
        persp: persp,
        sx: sx,
        sy: sy,
        fog: 1,
        rScreen: 3
      };
      projList[i] = rec;
      projById.set(node.id, rec);
    }

    var span = (minZ <= maxZ)
      ? Math.max(maxZ - minZ, this.ringRadius * 1.4, 200)
      : Math.max(this.ringRadius * 1.4, 200);
    var scaleFactor = clamp(scale, 0.42, 1.35);
    for (var j = 0; j < nLen; j++) {
      var p = projList[j];
      if (b > 0.0001 && !p.behindCamera) {
        var normZ = clamp((p.z2 - minZ) / span, 0, 1);
        var fog3d = 1 - normZ * 0.66; // 1.0 closest front -> 0.34 farthest back
        p.fog = 1 + (fog3d - 1) * b;
      } else {
        p.fog = p.behindCamera ? 0 : 1;
      }
      p.rScreen = clamp(p.node.radius * scaleFactor * p.persp, 2.1, 88);
    }

    // Painter's algorithm: farthest back (largest z2) first -> closest front (smallest z2) last
    projList.sort(function (a, bRec) {
      return bRec.z2 - a.z2;
    });

    this._projList = projList;
    this._projById = projById;
  };

  /* ---- Data Loading ---- */
  ObservatoryGraph.prototype.loadData = function (data) {
    var prevPos = new Map();
    for (var i = 0; i < this.nodes.length; i++) {
      prevPos.set(this.nodes[i].id, { x: this.nodes[i].x, z: this.nodes[i].z });
    }

    var rawNodes = (data && Array.isArray(data.nodes)) ? data.nodes : [];
    var rawEdges = (data && Array.isArray(data.edges)) ? data.edges : [];
    var n = rawNodes.length;
    var initRadius = Math.max(220, 42 * Math.sqrt(Math.max(n, 1)));
    var GOLDEN_ANGLE = 2.399963229728653;

    this.nodes = [];
    this.nodeById = new Map();

    var sectorBuckets = new Map();
    for (var j = 0; j < n; j++) {
      var r = rawNodes[j];
      var deg = Number(r.degree || 0);
      var chunks = Number(r.chunks || 0);
      var radius = 3.2 + Math.min(9.0, Math.log1p(deg) * 2.0 + Math.sqrt(Math.max(chunks, 0)) * 0.42);
      var jitterNorm = ((hashString(r.id) % 2001) / 1000) - 1; // [-1, +1]
      var node = {
        id: r.id,
        title: r.title || r.id,
        tier: r.tier || "active_knowledge",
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
        floorIndex: 2,
        baseY: 0,
        yJitter: jitterNorm * 14,
        yLayer: 0,
        x: 0,
        z: 0,
        vx: 0,
        vz: 0,
        fx: null,
        fz: null
      };
      this.nodes.push(node);
      this.nodeById.set(node.id, node);

      var gKey = this.getNodeGroupKey(node);
      if (!sectorBuckets.has(gKey)) sectorBuckets.set(gKey, []);
      sectorBuckets.get(gKey).push(node);
    }

    this._applyNodeLayers();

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

      bucket.sort(function (a, b) { return (b.degree || 0) - (a.degree || 0); });
      for (var bi = 0; bi < bLen; bi++) {
        var bn = bucket[bi];
        var old = prevPos.get(bn.id);
        if (old) {
          bn.x = old.x;
          bn.z = old.z;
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
          radScale = 0.78 + 0.26 * Math.sqrt(tFrac);
        } else {
          radScale = 0.28 + 0.70 * Math.sqrt(tFrac);
        }
        var radDist = initRadius * radScale;
        bn.x = Math.cos(angle) * radDist;
        bn.z = Math.sin(angle) * radDist;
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
      this.egoHops = null;
      this.egoSet = null;
    }

    this._rebuildVisible();

    if (this.reducedMotion) {
      this.alpha = 1.0;
      for (var tIdx = 0; tIdx < 120; tIdx++) {
        this._physicsStep();
      }
      this.alpha = 0;
      this.paused = true;
      this._emitPauseState();
      this._recomputeCentroid(this.visibleNodes);
      this.fitView(false);
    } else {
      if (prevPos.size === 0) {
        this.alpha = 1.0;
        for (var wIdx = 0; wIdx < 110; wIdx++) {
          this._physicsStep();
        }
        this.alpha = Math.max(this.alpha, 0.20);
      } else {
        this.alpha = 0.50;
      }
      this._recomputeCentroid(this.visibleNodes);
      if (!this.paused) this._ensureLoop();
      this.fitView(false);
    }
    this.render();
  };

  ObservatoryGraph.prototype._isNodeEligible = function (node) {
    if (!this.options.showArchives && node.is_archive && node.id !== this.egoCenterId) {
      return false;
    }
    if (!this.options.showOrphans && node.is_orphan && node.id !== this.egoCenterId) {
      return false;
    }
    return true;
  };

  ObservatoryGraph.prototype._computeEgoSet = function () {
    var visited = new Set();
    var frontier = new Set();
    visited.add(this.egoCenterId);
    frontier.add(this.egoCenterId);

    var hops = this.egoHops === 2 ? 2 : 1;
    var showBridges = this.options.showBridges;
    var minSim = this.options.bridgeMinSim;

    for (var hop = 0; hop < hops; hop++) {
      var next = new Set();
      for (var i = 0; i < this.edges.length; i++) {
        var e = this.edges[i];
        if (e.type === "semantic" && (!showBridges || e.weight < minSim)) {
          continue;
        }
        if (!this._isNodeEligible(e.source) || !this._isNodeEligible(e.target)) {
          continue;
        }
        var sIn = frontier.has(e.source.id);
        var tIn = frontier.has(e.target.id);
        if (sIn && !visited.has(e.target.id)) {
          visited.add(e.target.id);
          next.add(e.target.id);
        } else if (tIn && !visited.has(e.source.id)) {
          visited.add(e.source.id);
          next.add(e.source.id);
        }
      }
      frontier = next;
      if (frontier.size === 0) break;
    }
    this.egoSet = visited;
  };

  ObservatoryGraph.prototype._rebuildVisible = function () {
    var allowed = new Set();

    if (this.egoCenterId && (this.egoHops === 1 || this.egoHops === 2) && this.nodeById.has(this.egoCenterId)) {
      this._computeEgoSet();
    } else {
      this.egoSet = null;
    }

    this.visibleNodes = [];
    for (var i = 0; i < this.nodes.length; i++) {
      var n = this.nodes[i];
      if (!this._isNodeEligible(n)) continue;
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
      if (e.type === "semantic" && (!showBridges || e.weight < minSim)) continue;
      this.visibleEdges.push(e);
      this.adjMap.get(e.source.id).add(e.target.id);
      this.adjMap.get(e.target.id).add(e.source.id);
    }

    this._recomputeCentroid(this.visibleNodes);
    this._emitLegend();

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

  ObservatoryGraph.prototype._emitLegend = function () {
    if (!this.cb.onLegendChange) return;
    var counts = new Map();
    var colorMap = new Map();
    for (var i = 0; i < this.visibleNodes.length; i++) {
      var n = this.visibleNodes[i];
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

  ObservatoryGraph.prototype._emitProjectionState = function () {
    if (this.cb.onProjectionChange) this.cb.onProjectionChange(this.options.projection);
  };

  ObservatoryGraph.prototype._emitAutoOrbitState = function () {
    if (this.cb.onAutoOrbitChange) this.cb.onAutoOrbitChange(this.options.autoOrbit);
  };

  ObservatoryGraph.prototype._emitZoom = function () {
    if (this.cb.onZoomChange) this.cb.onZoomChange(this.cam.scale);
  };

  ObservatoryGraph.prototype._emitDepth = function () {
    if (!this.cb.onDepthChange) return;
    var rounded = Math.round(this.cam.zOffset || 0);
    if (rounded === 0) rounded = 0;
    if (this._lastEmittedZ === rounded) return;
    this._lastEmittedZ = rounded;
    this.cb.onDepthChange(rounded);
  };

  /* ---- Public Controls API ---- */
  ObservatoryGraph.prototype.setZOffset = function (z) {
    var val = Number(z);
    if (isNaN(val)) return;
    this.dollyVel = 0;
    this.cam.zOffset = clamp(val, Z_OFFSET_MIN, Z_OFFSET_MAX);
    if (this.camAnim) this.camAnim.tzOffset = this.cam.zOffset;
    this._emitDepth();
    this.render();
  };

  ObservatoryGraph.prototype.setProjection = function (mode) {
    var next = String(mode || "").toLowerCase() === "2d" ? "2d" : "3d";
    var targetBlend = next === "3d" ? 1 : 0;
    var shouldResetZ = next === "2d" && Math.abs(this.cam.zOffset || 0) > 0.5;
    this.options.projection = next;
    this.orbitVel.yaw = 0;
    this.orbitVel.pitch = 0;
    this.dollyVel = 0;

    if (this.reducedMotion) {
      this.projBlend = targetBlend;
      this.projAnim = null;
      if (shouldResetZ) {
        this.cam.zOffset = 0;
        this._emitDepth();
      }
      this._emitProjectionState();
      this.fitView(false);
      this.render();
      return;
    }

    if (shouldResetZ && this.camAnim) {
      this.camAnim = null;
    }
    this.projAnim = {
      startBlend: this.projBlend,
      targetBlend: targetBlend,
      animateZ: shouldResetZ,
      startZOffset: this.cam.zOffset || 0,
      targetZOffset: 0,
      start: nowMs(),
      duration: 320
    };
    this._emitProjectionState();
    this._ensureLoop();
  };

  ObservatoryGraph.prototype.setLayerDepth = function (px) {
    var next = clamp(Number(px), 0, 300);
    if (isNaN(next)) return;
    this.options.layerDepth = next;
    this._applyNodeLayers();
    this._recomputeCentroid(this.visibleNodes);
    this.render();
  };

  ObservatoryGraph.prototype.setAutoOrbit = function (enabled) {
    var next = Boolean(enabled) && !this.reducedMotion;
    var changed = this.options.autoOrbit !== next;
    this.options.autoOrbit = next;
    if (changed || Boolean(enabled) !== next) {
      this._emitAutoOrbitState();
    }
    if (next && this.options.projection === "3d") {
      this._ensureLoop();
    }
  };

  ObservatoryGraph.prototype.resetCamera = function () {
    this.orbitVel.yaw = 0;
    this.orbitVel.pitch = 0;
    this.dollyVel = 0;
    this._recomputeCentroid(this.visibleNodes);
    var targetYaw = this.options.projection === "3d" ? DEFAULT_YAW : this.cam.yaw;
    var targetPitch = this.options.projection === "3d" ? DEFAULT_PITCH : this.cam.pitch;
    var targetScale = this._computeFitScale(this.visibleNodes, {
      yaw: targetYaw,
      pitch: targetPitch,
      focal: this.cam.focal,
      panX: 0,
      panY: 0,
      scale: 1
    }, this.options.projection === "3d" ? 1 : 0);

    this._animateCamera({
      yaw: targetYaw,
      pitch: targetPitch,
      panX: 0,
      panY: 0,
      scale: targetScale,
      zOffset: 0
    });
  };

  ObservatoryGraph.prototype.setDepthFilter = function (centerId, depth) {
    if (depth === null || depth === undefined || depth === "all") {
      var hadFilter = Boolean(this.egoCenterId || this.egoSet);
      this.egoCenterId = null;
      this.egoHops = null;
      this.egoSet = null;
      if (hadFilter) {
        this._rebuildVisible();
        this.fitView(true);
      }
      if (this.cb.onEgoChange) {
        this.cb.onEgoChange({ active: false, node: null, hops: null, depth: null });
      }
      this.render();
      return;
    }

    var targetId = centerId || this.selectedId || this.egoCenterId;
    if (!targetId || !this.nodeById.has(targetId)) return;
    var hopCount = Number(depth) === 2 ? 2 : 1;
    this.egoCenterId = targetId;
    this.egoHops = hopCount;
    this.selectedId = targetId;
    this._rebuildVisible();
    this.fitView(true);
    if (this.cb.onEgoChange) {
      this.cb.onEgoChange({
        active: true,
        node: this.nodeById.get(targetId),
        hops: hopCount,
        depth: hopCount
      });
    }
    this.render();
  };

  ObservatoryGraph.prototype.enterEgo = function (nodeId, hops) {
    this.setDepthFilter(nodeId, hops === 2 ? 2 : 1);
  };

  ObservatoryGraph.prototype.exitEgo = function () {
    this.setDepthFilter(null, null);
  };

  ObservatoryGraph.prototype.setOptions = function (patch) {
    var needRebuild = false;
    var needReheat = false;
    var prevArch = this.options.showArchives;

    if (patch.projection !== undefined) {
      this.setProjection(patch.projection);
    }
    if (patch.layerDepth !== undefined) {
      this.setLayerDepth(patch.layerDepth);
    }
    if (patch.autoOrbit !== undefined) {
      this.setAutoOrbit(patch.autoOrbit);
    }
    if (patch.colorBy !== undefined && patch.colorBy !== this.options.colorBy) {
      this.options.colorBy = patch.colorBy;
      this.activeFilter = null;
      this._emitLegend();
    }
    if (patch.showArchives !== undefined) {
      this.options.showArchives = Boolean(patch.showArchives);
      needRebuild = true;
      if (this.options.showArchives && !prevArch) {
        needReheat = true;
      }
    }
    if (patch.showBridges !== undefined) {
      this.options.showBridges = Boolean(patch.showBridges);
      needRebuild = true;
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

    if (needRebuild) {
      this._rebuildVisible();
      if (patch.showArchives !== undefined && patch.showArchives !== prevArch) {
        this.fitView(true);
      }
    }
    if (needReheat && !this.paused && !this.reducedMotion) {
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
    var oldScale = this.cam.scale;
    var newScale = clamp(oldScale * factor, 0.14, 4.5);
    var ratio = newScale / oldScale;
    var dx = cx - this.width * 0.5 - this.cam.panX;
    var dy = cy - this.height * 0.5 - this.cam.panY;
    this.cam.panX -= dx * (ratio - 1);
    this.cam.panY -= dy * (ratio - 1);
    this.cam.scale = newScale;
    this.camAnim = null;
    this._emitZoom();
    this.render();
  };

  ObservatoryGraph.prototype._animateCamera = function (target) {
    var nextYaw = target.yaw !== undefined ? target.yaw : this.cam.yaw;
    var nextPitch = target.pitch !== undefined ? clamp(target.pitch, -PITCH_LIMIT, PITCH_LIMIT) : this.cam.pitch;
    var nextPanX = target.panX !== undefined ? target.panX : this.cam.panX;
    var nextPanY = target.panY !== undefined ? target.panY : this.cam.panY;
    var nextScale = target.scale !== undefined ? clamp(target.scale, 0.14, 4.5) : this.cam.scale;
    var nextZOffset = target.zOffset !== undefined ? clamp(target.zOffset, Z_OFFSET_MIN, Z_OFFSET_MAX) : this.cam.zOffset;

    if (this.reducedMotion || typeof requestAnimationFrame !== "function") {
      this.cam.yaw = nextYaw;
      this.cam.pitch = nextPitch;
      this.cam.panX = nextPanX;
      this.cam.panY = nextPanY;
      this.cam.scale = nextScale;
      this.cam.zOffset = nextZOffset;
      this.dollyVel = 0;
      this.camAnim = null;
      this._emitZoom();
      this._emitDepth();
      this.render();
      return;
    }

    this.camAnim = {
      syaw: this.cam.yaw,
      spitch: this.cam.pitch,
      spanX: this.cam.panX,
      spanY: this.cam.panY,
      sscale: this.cam.scale,
      szOffset: this.cam.zOffset,
      tyaw: nextYaw,
      tpitch: nextPitch,
      tpanX: nextPanX,
      tpanY: nextPanY,
      tscale: nextScale,
      tzOffset: nextZOffset,
      start: nowMs(),
      duration: 340
    };
    this._ensureLoop();
  };

  ObservatoryGraph.prototype._computeFitScale = function (list, camState, blend) {
    if (!list || list.length === 0) return 1;
    var b = blend !== undefined ? blend : this.projBlend;
    var cx = this.centroid.x;
    var cy = this.centroid.y;
    var cz = this.centroid.z;
    var cosY = Math.cos(camState.yaw);
    var sinY = Math.sin(camState.yaw);
    var cosP = Math.cos(camState.pitch);
    var sinP = Math.sin(camState.pitch);
    var focal = camState.focal;

    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (var i = 0; i < list.length; i++) {
      var n = list[i];
      var px = n.x - cx;
      var py = n.yLayer - cy;
      var pz = n.z - cz;
      var ux = px;
      var uy = pz;
      if (b > 0.001) {
        var rx1 = px * cosY - pz * sinY;
        var rz1 = px * sinY + pz * cosY;
        var ry2 = py * cosP - rz1 * sinP;
        var rz2 = py * sinP + rz1 * cosP;
        var p3 = focal / Math.max(220, focal + rz2);
        var ux3 = rx1 * p3;
        var uy3 = ry2 * p3;
        ux = px + (ux3 - px) * b;
        uy = pz + (uy3 - pz) * b;
      }
      if (ux - n.radius < minX) minX = ux - n.radius;
      if (ux + n.radius > maxX) maxX = ux + n.radius;
      if (uy - n.radius < minY) minY = uy - n.radius;
      if (uy + n.radius > maxY) maxY = uy + n.radius;
    }

    // Account slightly for stratum rim label width on the right when in 3D
    if (b > 0.2 && this.options.layerDepth >= 25 && list === this.visibleNodes) {
      maxX += 58;
    }

    var bw = Math.max(maxX - minX, 180);
    var bh = Math.max(maxY - minY, 180);
    return clamp(Math.min((this.width * 0.80) / bw, (this.height * 0.78) / bh), 0.16, 2.1);
  };

  ObservatoryGraph.prototype._computeFitTarget = function (list) {
    if (!list || list.length === 0) return { panX: 0, panY: 0, scale: 1 };
    var cx = this.centroid.x;
    var cy = this.centroid.y;
    var cz = this.centroid.z;
    var b = this.projBlend;
    var cosY = Math.cos(this.cam.yaw);
    var sinY = Math.sin(this.cam.yaw);
    var cosP = Math.cos(this.cam.pitch);
    var sinP = Math.sin(this.cam.pitch);
    var focal = this.cam.focal;

    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (var i = 0; i < list.length; i++) {
      var n = list[i];
      var px = n.x - cx;
      var py = n.yLayer - cy;
      var pz = n.z - cz;
      var ux = px;
      var uy = pz;
      if (b > 0.001) {
        var rx1 = px * cosY - pz * sinY;
        var rz1 = px * sinY + pz * cosY;
        var ry2 = py * cosP - rz1 * sinP;
        var rz2 = py * sinP + rz1 * cosP;
        var p3 = focal / Math.max(220, focal + rz2);
        ux = px + (rx1 * p3 - px) * b;
        uy = pz + (ry2 * p3 - pz) * b;
      }
      if (ux - n.radius < minX) minX = ux - n.radius;
      if (ux + n.radius > maxX) maxX = ux + n.radius;
      if (uy - n.radius < minY) minY = uy - n.radius;
      if (uy + n.radius > maxY) maxY = uy + n.radius;
    }

    var bw = Math.max(maxX - minX, 160);
    var bh = Math.max(maxY - minY, 160);
    var scale = clamp(Math.min((this.width * 0.78) / bw, (this.height * 0.76) / bh), 0.16, 2.2);
    var midX = (minX + maxX) * 0.5;
    var midY = (minY + maxY) * 0.5;
    return { panX: -midX * scale, panY: -midY * scale, scale: scale };
  };

  ObservatoryGraph.prototype.fitNodes = function (list, animate) {
    if (!list || list.length === 0) return;
    if (list === this.visibleNodes) {
      this._recomputeCentroid(list);
    }
    var target = this._computeFitTarget(list);
    target.zOffset = 0;
    this.dollyVel = 0;
    if (animate === false) {
      this.cam.panX = target.panX;
      this.cam.panY = target.panY;
      this.cam.scale = target.scale;
      this.cam.zOffset = 0;
      this.camAnim = null;
      this._emitZoom();
      this._emitDepth();
      this.render();
    } else {
      this._animateCamera(target);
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
    var targetScale = clamp(Math.max(this.cam.scale, minScale || 1.15), 0.25, 2.4);
    var px = n.x - this.centroid.x;
    var py = n.yLayer - this.centroid.y;
    var pz = n.z - this.centroid.z;
    var b = this.projBlend;
    var p3 = this.projectPoint(px, py, pz, {
      yaw: this.cam.yaw,
      pitch: this.cam.pitch,
      focal: this.cam.focal,
      scale: 1,
      panX: 0,
      panY: 0
    });
    var ux = px + (p3.x1 * p3.persp - px) * b;
    var uy = pz + (p3.y2 * p3.persp - pz) * b;
    this.dollyVel = 0;
    this._animateCamera({
      panX: -ux * targetScale,
      panY: -uy * targetScale,
      scale: targetScale,
      zOffset: 0
    });
  };

  /* ---- Physics on Horizontal XZ Stratum Plane ---- */
  ObservatoryGraph.prototype._resolveCollisions = function (nodes) {
    var count = nodes.length;
    if (count < 2) return;
    var cellSize = 48;
    var grid = new Map();

    for (var i = 0; i < count; i++) {
      var n = nodes[i];
      var gx = Math.floor(n.x / cellSize);
      var gz = Math.floor(n.z / cellSize);
      var key = gx + "," + gz;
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
      var agz = Math.floor(na.z / cellSize);
      for (var ox = -1; ox <= 1; ox++) {
        for (var oz = -1; oz <= 1; oz++) {
          var bucket = grid.get((agx + ox) + "," + (agz + oz));
          if (!bucket) continue;
          for (var bi = 0; bi < bucket.length; bi++) {
            var b = bucket[bi];
            if (b <= a) continue;
            var nb = nodes[b];
            var dx = nb.x - na.x;
            var dz = nb.z - na.z;
            var minDist = na.radius + nb.radius + 14;
            var distSq = dx * dx + dz * dz;
            if (distSq >= minDist * minDist) continue;
            var dist = Math.sqrt(distSq);
            var nx, nz;
            if (dist < 0.01) {
              var ang = (a * 2.39996 + b * 0.618) % (Math.PI * 2);
              nx = Math.cos(ang);
              nz = Math.sin(ang);
              dist = 0.01;
            } else {
              nx = dx / dist;
              nz = dz / dist;
            }
            var overlap = (minDist - dist) * 0.52;
            var aFree = na.fx === null;
            var bFree = nb.fx === null;
            if (aFree && bFree) {
              na.x -= nx * overlap;
              na.z -= nz * overlap;
              nb.x += nx * overlap;
              nb.z += nz * overlap;
            } else if (aFree) {
              na.x -= nx * overlap * 2;
              na.z -= nz * overlap * 2;
            } else if (bFree) {
              nb.x += nx * overlap * 2;
              nb.z += nz * overlap * 2;
            }
          }
        }
      }
    }
  };

  ObservatoryGraph.prototype._physicsStep = function () {
    var nodes = this.visibleNodes;
    var edges = this.visibleEdges;
    var count = nodes.length;
    if (count === 0) return;

    var alpha = this.alpha;
    var minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
    for (var i = 0; i < count; i++) {
      var ni = nodes[i];
      if (ni.x < minX) minX = ni.x;
      if (ni.x > maxX) maxX = ni.x;
      if (ni.z < minZ) minZ = ni.z;
      if (ni.z > maxZ) maxZ = ni.z;
    }

    var cx = (minX + maxX) * 0.5;
    var cz = (minZ + maxZ) * 0.5;
    var half = Math.max(maxX - minX, maxZ - minZ, 240) * 0.55 + 24;
    var qt = new QuadNode(cx, cz, half);
    for (var q = 0; q < count; q++) {
      qtInsert(qt, nodes[q], 0);
    }

    var repulseScale = Math.max(1.0, Math.sqrt(count / 45));
    var repulse = this.options.repulsion * 14 * repulseScale;
    var centerPull = 0.012 * alpha;
    for (var r = 0; r < count; r++) {
      var body = nodes[r];
      if (body.fx !== null) continue;
      qtApplyRepulsion(qt, body, repulse, 0.80, alpha);
      body.vx -= body.x * centerPull;
      body.vz -= body.z * centerPull;
    }

    var autoLinkDist = Math.max(95, Math.min(180, 60 + 5 * Math.sqrt(count)));
    var targetDist = this._customLinkDistance ? this.options.linkDistance : autoLinkDist;
    for (var eIdx = 0; eIdx < edges.length; eIdx++) {
      var e = edges[eIdx];
      var s = e.source;
      var t = e.target;
      var dx = t.x - s.x;
      var dz = t.z - s.z;
      var dist = Math.sqrt(dx * dx + dz * dz) || 0.01;
      var degA = (this.adjMap.get(s.id) ? this.adjMap.get(s.id).size : 0) || s.degree || 1;
      var degB = (this.adjMap.get(t.id) ? this.adjMap.get(t.id).size : 0) || t.degree || 1;
      var degNorm = Math.sqrt(Math.max(degA, degB, 1));
      var desired = e.type === "semantic" ? targetDist * 1.25 : targetDist;
      var baseK = e.type === "semantic" ? 0.045 : 0.14;
      var k = baseK / degNorm;
      var force = (dist - desired) * k * alpha;
      var fx = (dx / dist) * force;
      var fz = (dz / dist) * force;
      if (s.fx === null) { s.vx += fx; s.vz += fz; }
      if (t.fx === null) { t.vx -= fx; t.vz -= fz; }
    }

    var damping = 0.78;
    for (var m = 0; m < count; m++) {
      var b = nodes[m];
      if (b.fx !== null && b.fz !== null) {
        b.x = b.fx;
        b.z = b.fz;
        b.vx = 0;
        b.vz = 0;
        continue;
      }
      b.vx *= damping;
      b.vz *= damping;
      b.vx = clamp(b.vx, -36, 36);
      b.vz = clamp(b.vz, -36, 36);
      b.x += b.vx;
      b.z += b.vz;
    }

    this._resolveCollisions(nodes);
    this._recomputeCentroid(nodes);

    this.alpha *= 0.968;
    if (this.alpha < 0.002) this.alpha = 0;
  };

  /* ---- Animation Loop ---- */
  ObservatoryGraph.prototype._ensureLoop = function () {
    if (this.rafId || this.destroyed || typeof requestAnimationFrame !== "function") return;
    this.lastTime = nowMs();
    this.rafId = requestAnimationFrame(this._tick);
  };

  ObservatoryGraph.prototype._loop = function (now) {
    this.rafId = 0;
    if (this.destroyed) return;
    var dt = Math.min(Math.max((now - this.lastTime) / 1000, 0), 0.05);
    this.lastTime = now;

    var keepGoing = false;

    if (this.projAnim) {
      var pp = clamp((now - this.projAnim.start) / this.projAnim.duration, 0, 1);
      var pe = 1 - Math.pow(1 - pp, 3);
      this.projBlend = this.projAnim.startBlend + (this.projAnim.targetBlend - this.projAnim.startBlend) * pe;
      if (this.projAnim.animateZ) {
        this.cam.zOffset = this.projAnim.startZOffset + (this.projAnim.targetZOffset - this.projAnim.startZOffset) * pe;
        this._emitDepth();
      }
      if (pp >= 1) {
        if (this.projAnim.animateZ) {
          this.cam.zOffset = this.projAnim.targetZOffset;
          this._emitDepth();
        }
        this.projAnim = null;
      } else {
        keepGoing = true;
      }
    }

    if (this.camAnim) {
      var p = clamp((now - this.camAnim.start) / this.camAnim.duration, 0, 1);
      var ease = 1 - Math.pow(1 - p, 3);
      this.cam.yaw = this.camAnim.syaw + (this.camAnim.tyaw - this.camAnim.syaw) * ease;
      this.cam.pitch = this.camAnim.spitch + (this.camAnim.tpitch - this.camAnim.spitch) * ease;
      this.cam.panX = this.camAnim.spanX + (this.camAnim.tpanX - this.camAnim.spanX) * ease;
      this.cam.panY = this.camAnim.spanY + (this.camAnim.tpanY - this.camAnim.spanY) * ease;
      this.cam.scale = this.camAnim.sscale + (this.camAnim.tscale - this.camAnim.sscale) * ease;
      this.cam.zOffset = this.camAnim.szOffset + (this.camAnim.tzOffset - this.camAnim.szOffset) * ease;
      this._emitZoom();
      this._emitDepth();
      if (p >= 1) this.camAnim = null;
      else keepGoing = true;
    }

    if (!this.pointer.down && !this.reducedMotion && this.options.projection === "3d") {
      if (Math.abs(this.orbitVel.yaw) > 0.0002 || Math.abs(this.orbitVel.pitch) > 0.0002) {
        this.cam.yaw += this.orbitVel.yaw;
        this.cam.pitch = clamp(this.cam.pitch + this.orbitVel.pitch, -PITCH_LIMIT, PITCH_LIMIT);
        this.orbitVel.yaw *= 0.90;
        this.orbitVel.pitch *= 0.90;
        keepGoing = true;
      } else {
        this.orbitVel.yaw = 0;
        this.orbitVel.pitch = 0;
      }
      if (Math.abs(this.dollyVel) > 0.25) {
        this.cam.zOffset = clamp(this.cam.zOffset + this.dollyVel, Z_OFFSET_MIN, Z_OFFSET_MAX);
        if (this.cam.zOffset === Z_OFFSET_MIN || this.cam.zOffset === Z_OFFSET_MAX) {
          this.dollyVel = 0;
        } else {
          this.dollyVel *= 0.88;
        }
        this._emitDepth();
        keepGoing = true;
      } else {
        this.dollyVel = 0;
      }
      if (this.options.autoOrbit && !this.camAnim) {
        this.cam.yaw += dt * 0.14;
        keepGoing = true;
      }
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

  /* ---- Picking (Front-to-Back in Projected Screen Space) ---- */
  ObservatoryGraph.prototype._pickNode = function (sx, sy) {
    var proj = this._projList;
    // _projList is sorted back-to-front (largest z2 -> smallest z2); iterate reverse for frontmost first
    for (var i = proj.length - 1; i >= 0; i--) {
      var p = proj[i];
      if (p.behindCamera) continue;
      var hitR = Math.max(p.rScreen + 5, 9);
      var dx = sx - p.sx;
      var dy = sy - p.sy;
      if (dx * dx + dy * dy <= hitR * hitR) {
        return p.node;
      }
    }
    return null;
  };

  ObservatoryGraph.prototype._pickSemanticEdge = function (sx, sy) {
    var thresholdSq = 64;
    var best = null;
    var bestD2 = thresholdSq;
    for (var i = 0; i < this.visibleEdges.length; i++) {
      var e = this.visibleEdges[i];
      if (e.type !== "semantic") continue;
      var ps = this._projById.get(e.source.id);
      var pt = this._projById.get(e.target.id);
      if (!ps || !pt) continue;
      var seg = this._projectClippedSegment(ps, pt);
      if (!seg) continue;
      var mx = (seg.sx0 + seg.sx1) * 0.5;
      var my = (seg.sy0 + seg.sy1) * 0.5;
      var dx = seg.sx1 - seg.sx0;
      var dy = seg.sy1 - seg.sy0;
      var len = Math.hypot(dx, dy) || 1;
      var offset = Math.min(28, len * 0.14) * e.curveDir;
      var cx = mx - (dy / len) * offset;
      var cy = my + (dx / len) * offset;
      var d2 = distToQuadCurveSq(sx, sy, seg.sx0, seg.sy0, cx, cy, seg.sx1, seg.sy1);
      if (d2 < bestD2) {
        bestD2 = d2;
        best = e;
      }
    }
    return best;
  };

  ObservatoryGraph.prototype._dragNodeOnStratum = function (node, sx, sy, dsx, dsy) {
    if (this.projBlend < 0.05) {
      node.x += dsx / this.cam.scale;
      node.z += dsy / this.cam.scale;
      node.fx = node.x;
      node.fz = node.z;
      return;
    }

    var py = node.yLayer - this.centroid.y;
    var cosY = Math.cos(this.cam.yaw);
    var sinY = Math.sin(this.cam.yaw);
    var cosP = Math.cos(this.cam.pitch);
    var sinP = Math.sin(this.cam.pitch);
    var focal = this.cam.focal;
    var u = (sx - this.width * 0.5 - this.cam.panX) / this.cam.scale;
    var v = (sy - this.height * 0.5 - this.cam.panY) / this.cam.scale;
    var zOff = (this.cam.zOffset || 0) * this.projBlend;
    var denom = v * cosP + focal * sinP;

    if (Math.abs(denom) > 120 && this.projBlend > 0.85) {
      var z1 = (focal * py * cosP - v * (focal + py * sinP - zOff)) / denom;
      var z2 = py * sinP + z1 * cosP;
      var relZ = focal + z2 - zOff;
      if (relZ >= Math.max(NEAR_PLANE + 20, 120)) {
        var persp = focal / relZ;
        var x1 = u / persp;
        var wx = x1 * cosY + z1 * sinY;
        var wz = -x1 * sinY + z1 * cosY;
        node.x = this.centroid.x + wx;
        node.z = this.centroid.z + wz;
        node.fx = node.x;
        node.fz = node.z;
        return;
      }
    }

    // Fallback near edge-on camera angles: inverse-yaw screen-plane delta
    var pRec = this._projById.get(node.id);
    var pScale = (pRec ? pRec.persp : 1) * this.cam.scale;
    var dx1 = dsx / Math.max(pScale, 0.05);
    var dz1 = dsy / Math.max(pScale * Math.max(Math.abs(sinP), 0.35), 0.05);
    node.x += dx1 * cosY + dz1 * sinY;
    node.z += -dx1 * sinY + dz1 * cosY;
    node.fx = node.x;
    node.fz = node.z;
  };

  /* ---- Pointer Events ---- */
  ObservatoryGraph.prototype._canvasPos = function (evt) {
    var rect = this.canvas.getBoundingClientRect();
    return { x: evt.clientX - rect.left, y: evt.clientY - rect.top };
  };

  ObservatoryGraph.prototype._handlePointerDown = function (evt) {
    if (this.pointer.down) return;
    if (evt.button !== 0 && evt.button !== 1 && evt.button !== 2) return;
    if (evt.button === 1 || evt.button === 2) evt.preventDefault();

    var pos = this._canvasPos(evt);
    var node = evt.button === 0 ? this._pickNode(pos.x, pos.y) : null;
    this.pointer.down = true;
    this.pointer.dragged = false;
    this.pointer.pointerId = evt.pointerId;
    try {
      if (this.canvas && typeof this.canvas.setPointerCapture === "function" && evt.pointerId != null) {
        this.canvas.setPointerCapture(evt.pointerId);
      }
    } catch (_) {}
    this.pointer.startX = pos.x;
    this.pointer.startY = pos.y;
    this.pointer.lastX = pos.x;
    this.pointer.lastY = pos.y;
    this.pointer.node = node;
    this.camAnim = null;
    this.orbitVel.yaw = 0;
    this.orbitVel.pitch = 0;
    this.dollyVel = 0;

    if (node) {
      this.pointer.mode = "node";
      node.fx = node.x;
      node.fz = node.z;
    } else if (this.options.projection === "3d" && evt.button === 2) {
      this.pointer.mode = "dolly";
      if (this.options.autoOrbit) {
        this.options.autoOrbit = false;
        this._emitAutoOrbitState();
      }
    } else if (this.options.projection === "3d" && evt.button === 0 && !evt.shiftKey) {
      this.pointer.mode = "orbit";
      if (this.options.autoOrbit) {
        this.options.autoOrbit = false;
        this._emitAutoOrbitState();
      }
    } else {
      this.pointer.mode = "pan";
    }
    this.canvas.classList.add("is-dragging");
  };

  ObservatoryGraph.prototype._handlePointerMove = function (evt) {
    var pos = this._canvasPos(evt);
    if (this.pointer.down && (this.pointer.pointerId == null || evt.pointerId === this.pointer.pointerId)) {
      var dx = pos.x - this.pointer.lastX;
      var dy = pos.y - this.pointer.lastY;
      this.pointer.lastX = pos.x;
      this.pointer.lastY = pos.y;
      if (Math.hypot(pos.x - this.pointer.startX, pos.y - this.pointer.startY) > 3) {
        this.pointer.dragged = true;
      }

      if (this.pointer.mode === "node" && this.pointer.node) {
        this._dragNodeOnStratum(this.pointer.node, pos.x, pos.y, dx, dy);
        if (!this.paused) {
          this.alpha = Math.max(this.alpha, 0.16);
          this._ensureLoop();
        }
      } else if (this.pointer.mode === "dolly") {
        var dZ = -dy * 4.4;
        this.cam.zOffset = clamp(this.cam.zOffset + dZ, Z_OFFSET_MIN, Z_OFFSET_MAX);
        this.cam.panX += dx * 0.45;
        if (!this.reducedMotion) {
          this.dollyVel = dZ * 0.55;
        } else {
          this.dollyVel = 0;
        }
        this._emitDepth();
      } else if (this.pointer.mode === "orbit") {
        var dYaw = dx * 0.0065;
        var dPitch = dy * 0.0055;
        this.cam.yaw += dYaw;
        this.cam.pitch = clamp(this.cam.pitch + dPitch, -PITCH_LIMIT, PITCH_LIMIT);
        if (!this.reducedMotion) {
          this.orbitVel.yaw = dYaw * 0.65;
          this.orbitVel.pitch = dPitch * 0.65;
        }
      } else {
        this.cam.panX += dx;
        this.cam.panY += dy;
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
    if (!this.pointer.down) return;
    var cancelled = Boolean(evt && evt.type === "pointercancel");
    if (!cancelled && this.pointer.pointerId != null && (!evt || evt.pointerId !== this.pointer.pointerId)) return;
    if (cancelled && this.pointer.pointerId != null && evt && evt.pointerId != null && evt.pointerId !== this.pointer.pointerId) return;
    var activePointerId = this.pointer.pointerId;
    try {
      if (activePointerId != null && this.canvas && typeof this.canvas.releasePointerCapture === "function") {
        this.canvas.releasePointerCapture(activePointerId);
      }
    } catch (_) {}
    var dragged = this.pointer.dragged;
    var node = this.pointer.node;
    var mode = this.pointer.mode;
    this.pointer.down = false;
    this.pointer.pointerId = null;
    this.pointer.node = null;
    this.canvas.classList.remove("is-dragging");

    if (node) {
      node.fx = null;
      node.fz = null;
    }

    if ((mode === "orbit" && !this.reducedMotion &&
      (Math.abs(this.orbitVel.yaw) > 0.0005 || Math.abs(this.orbitVel.pitch) > 0.0005)) ||
      (mode === "dolly" && !this.reducedMotion && Math.abs(this.dollyVel) > 0.25)) {
      this._ensureLoop();
    }

    if (!cancelled && !dragged && node) {
      var now = nowMs();
      if (this.lastClickNodeId === node.id && (now - this.lastClickTime) < 340) {
        this.lastClickTime = 0;
        this.lastClickNodeId = null;
        this.setDepthFilter(node.id, 1);
      } else {
        this.lastClickTime = now;
        this.lastClickNodeId = node.id;
        this.selectedId = node.id;
        if (this.cb.onSelectNode) this.cb.onSelectNode(node);
        this.render();
      }
    }
  };

  ObservatoryGraph.prototype._handlePointerCancel = function (evt) {
    this._handlePointerUp(evt);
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

  /* ---- 3D Hologram Stratum Rings ---- */
  ObservatoryGraph.prototype._drawStratumRings = function (ctx, c) {
    if (this.projBlend < 0.04 || this.options.layerDepth < 25 || this.visibleNodes.length === 0) {
      return 0;
    }

    var presentFloors = new Set();
    for (var i = 0; i < this.visibleNodes.length; i++) {
      presentFloors.add(this.visibleNodes[i].floorIndex);
    }

    var ringEntries = [];
    var r = this.ringRadius;
    var segs = 64;
    var cy = this.centroid.y;
    var depth = this.options.layerDepth;

    for (var s = 0; s < STRATA.length; s++) {
      var st = STRATA[s];
      if (st.index === 3 && !this.options.showArchives && !presentFloors.has(3)) continue;
      if (this.egoSet && !presentFloors.has(st.index)) continue;

      var py = st.mult * depth - cy;
      var centerProj = this.projectPoint(0, py, 0);
      var pts = new Array(segs);
      var rightPt = null;
      for (var k = 0; k < segs; k++) {
        var ang = (k / segs) * Math.PI * 2;
        var pt = this.projectPoint(Math.cos(ang) * r, py, Math.sin(ang) * r);
        pts[k] = pt;
        if (!pt.behindCamera && (!rightPt || pt.sx > rightPt.sx)) rightPt = pt;
      }
      ringEntries.push({
        label: st.label,
        z2: centerProj.z2,
        pts: pts,
        rightPt: rightPt,
        active: presentFloors.has(st.index)
      });
    }

    // Back-to-front by layer center depth
    ringEntries.sort(function (a, b) { return b.z2 - a.z2; });

    ctx.save();
    ctx.setLineDash([5, 6]);
    ctx.lineWidth = 1;
    ctx.font = '500 10px "JetBrains Mono", "SF Mono", "Menlo", monospace';
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";

    var ringsDrawn = 0;
    for (var ri = 0; ri < ringEntries.length; ri++) {
      var re = ringEntries[ri];
      var ringAlpha = this.projBlend * (re.active ? 1 : 0.55);
      ctx.globalAlpha = ringAlpha;
      ctx.beginPath();
      var drewAnySeg = false;
      var inPath = false;
      for (var pi = 0; pi < re.pts.length; pi++) {
        var pa = re.pts[pi];
        var pb = re.pts[(pi + 1) % re.pts.length];
        var seg = this._projectClippedSegment(pa, pb);
        if (!seg) {
          inPath = false;
          continue;
        }
        if (!inPath || seg.clipped) {
          ctx.moveTo(seg.sx0, seg.sy0);
        }
        ctx.lineTo(seg.sx1, seg.sy1);
        inPath = !pb.behindCamera;
        drewAnySeg = true;
      }
      if (!drewAnySeg) continue;
      ctx.strokeStyle = c.ringStroke;
      ctx.stroke();
      ringsDrawn++;

      if (
        re.rightPt &&
        !re.rightPt.behindCamera &&
        this.width > 520 &&
        re.rightPt.sx > -40 &&
        re.rightPt.sx < this.width + 40 &&
        re.rightPt.sy > -40 &&
        re.rightPt.sy < this.height + 40
      ) {
        ctx.setLineDash([]);
        ctx.fillStyle = c.ringLabel;
        ctx.globalAlpha = ringAlpha * 0.92;
        ctx.fillText(re.label, re.rightPt.sx + 9, re.rightPt.sy);
        ctx.setLineDash([5, 6]);
      }
    }
    ctx.restore();
    return ringsDrawn;
  };

  /* ---- Rendering ---- */
  ObservatoryGraph.prototype.render = function () {
    var ctx = this.ctx;
    var w = this.width;
    var h = this.height;
    if (!ctx || w <= 0 || h <= 0) return;

    var c = this.colors;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);

    // 1. Canvas background
    ctx.fillStyle = c.canvas;
    ctx.fillRect(0, 0, w, h);

    var grad = ctx.createRadialGradient(w * 0.5, h * 0.48, 20, w * 0.5, h * 0.48, Math.max(w, h) * 0.65);
    grad.addColorStop(0, c.vignette);
    grad.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    // 2. Subtle zoom-adaptive dot grid (faded gently in 3D mode)
    var stepWorld = 48;
    if (this.cam.scale < 0.45) stepWorld = 120;
    else if (this.cam.scale < 0.8) stepWorld = 72;
    var stepScreen = stepWorld * this.cam.scale;
    if (stepScreen >= 20) {
      var offX = ((this.cam.panX + w * 0.5) % stepScreen + stepScreen) % stepScreen;
      var offY = ((this.cam.panY + h * 0.5) % stepScreen + stepScreen) % stepScreen;
      ctx.globalAlpha = 1 - this.projBlend * 0.45;
      ctx.fillStyle = c.gridDot;
      for (var gx = offX; gx < w; gx += stepScreen) {
        for (var gy = offY; gy < h; gy += stepScreen) {
          ctx.fillRect(gx - 0.7, gy - 0.7, 1.4, 1.4);
        }
      }
      ctx.globalAlpha = 1;
    }

    // 3. Compute 2D/3D blended projections & sort back-to-front
    this._computeProjections();
    var projList = this._projList;
    var projById = this._projById;

    // 4. 3D Hologram Stratum Rings (behind constellation)
    var ringsDrawn = this._drawStratumRings(ctx, c);

    var focusId = this.hoveredNode ? this.hoveredNode.id : null;
    var focusNeighbors = focusId ? (this.adjMap.get(focusId) || new Set()) : null;
    var hasSearch = this.searchMatches.size > 0;
    var hasFilter = Boolean(this.activeFilter && this.activeFilter.mode === this.options.colorBy);
    var isDepthFocus = Boolean(this.egoCenterId && (this.egoHops === 1 || this.egoHops === 2));

    var self = this;
    function nodeFocusAlpha(n) {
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
      if (n.is_archive && n.id !== self.selectedId) return 0.72;
      return 1;
    }

    // 5. Sort edges back-to-front (painter's algorithm) with true 3D near-plane clipping
    var edgeRecords = [];
    for (var ei = 0; ei < this.visibleEdges.length; ei++) {
      var e = this.visibleEdges[ei];
      var ps = projById.get(e.source.id);
      var pt = projById.get(e.target.id);
      if (!ps || !pt) continue;
      var seg = this._projectClippedSegment(ps, pt);
      if (!seg) continue;
      if (
        (seg.sx0 < -90 && seg.sx1 < -90) || (seg.sx0 > w + 90 && seg.sx1 > w + 90) ||
        (seg.sy0 < -90 && seg.sy1 < -90) || (seg.sy0 > h + 90 && seg.sy1 > h + 90)
      ) continue;
      var effFogS = ps.behindCamera ? 1 : ps.fog;
      var effFogT = pt.behindCamera ? 1 : pt.fog;
      edgeRecords.push({
        edge: e,
        ps: ps,
        pt: pt,
        seg: seg,
        avgZ: (ps.z2 + pt.z2) * 0.5,
        avgFog: (effFogS + effFogT) * 0.5
      });
    }
    edgeRecords.sort(function (a, bRec) { return bRec.avgZ - a.avgZ; });

    // Draw wikilinks then semantic bridges (back-to-front inside each pass)
    var edgesDrawn = 0;
    for (var wi = 0; wi < edgeRecords.length; wi++) {
      var wr = edgeRecords[wi];
      var we = wr.edge;
      if (we.type === "semantic") continue;
      var wseg = wr.seg;
      var wpt = wr.pt;

      var isActive = false;
      var edgeOpacity = wr.avgFog;
      if (focusId) {
        isActive = (we.source.id === focusId || we.target.id === focusId);
        edgeOpacity = isActive ? 1 : 0.10 * wr.avgFog;
      } else if (this.selectedId && (we.source.id === this.selectedId || we.target.id === this.selectedId)) {
        isActive = true;
        edgeOpacity = 1;
      } else if (hasSearch) {
        var bothMatch = this.searchMatches.has(we.source.id) && this.searchMatches.has(we.target.id);
        isActive = bothMatch;
        edgeOpacity = bothMatch ? 0.88 : 0.12 * wr.avgFog;
      } else if (hasFilter) {
        var sMatch = this.getNodeGroupKey(we.source) === this.activeFilter.key;
        var tMatch = this.getNodeGroupKey(we.target) === this.activeFilter.key;
        edgeOpacity = (sMatch && tMatch) ? wr.avgFog : (sMatch || tMatch ? 0.38 * wr.avgFog : 0.10);
      }

      if (wseg.clipped && !focusId && !hasSearch && !hasFilter) {
        edgeOpacity = Math.max(edgeOpacity, 0.55);
      }

      ctx.beginPath();
      ctx.moveTo(wseg.sx0, wseg.sy0);
      ctx.lineTo(wseg.sx1, wseg.sy1);
      ctx.strokeStyle = isActive ? c.edgeActive : c.edgeBase;
      ctx.globalAlpha = clamp(edgeOpacity, 0, 1);
      ctx.lineWidth = isActive ? 1.45 : (wseg.clipped ? 1.15 : (0.85 * clamp(wr.avgFog + 0.25, 0.65, 1.0)));
      ctx.stroke();
      edgesDrawn++;

      if (!wpt.behindCamera && (isActive || (this.cam.scale > 1.38 && isDepthFocus))) {
        var ang = Math.atan2(wseg.sy1 - wseg.sy0, wseg.sx1 - wseg.sx0);
        var tr = wpt.rScreen + 3.5;
        var ax = wseg.sx1 - Math.cos(ang) * tr;
        var ay = wseg.sy1 - Math.sin(ang) * tr;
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
    for (var bi = 0; bi < edgeRecords.length; bi++) {
      var br = edgeRecords[bi];
      var be = br.edge;
      if (be.type !== "semantic") continue;
      var bseg = br.seg;
      var mx = (bseg.sx0 + bseg.sx1) * 0.5;
      var my = (bseg.sy0 + bseg.sy1) * 0.5;
      var dx = bseg.sx1 - bseg.sx0;
      var dy = bseg.sy1 - bseg.sy0;
      var len = Math.hypot(dx, dy) || 1;
      var offset = Math.min(34, len * 0.16) * be.curveDir;
      var cxCurve = mx - (dy / len) * offset;
      var cyCurve = my + (dx / len) * offset;

      var isHoveredEdge = (this.hoveredEdge === be);
      var isConnectedFocus = focusId && (be.source.id === focusId || be.target.id === focusId);
      var isSelectedEdge = this.selectedId && (be.source.id === this.selectedId || be.target.id === this.selectedId);
      var bBright = isHoveredEdge || isConnectedFocus || isSelectedEdge;
      var bAlpha = br.avgFog;
      if (bBright) bAlpha = 1;
      else if (focusId) bAlpha = 0.10 * br.avgFog;
      else if (hasSearch) {
        var bothBMatch = this.searchMatches.has(be.source.id) && this.searchMatches.has(be.target.id);
        bBright = bothBMatch;
        bAlpha = bothBMatch ? 0.92 : 0.14 * br.avgFog;
      } else if (hasFilter) bAlpha = 0.22 * br.avgFog;

      if (bseg.clipped && !focusId && !hasSearch && !hasFilter) {
        bAlpha = Math.max(bAlpha, 0.65);
      }

      ctx.beginPath();
      ctx.moveTo(bseg.sx0, bseg.sy0);
      ctx.quadraticCurveTo(cxCurve, cyCurve, bseg.sx1, bseg.sy1);
      ctx.strokeStyle = bBright ? c.bridgeActive : c.bridgeBase;
      ctx.globalAlpha = clamp(bAlpha, 0, 1);
      ctx.lineWidth = bBright ? 1.85 : (bseg.clipped ? 1.45 : 1.15);
      ctx.stroke();
      edgesDrawn++;
    }
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;

    // 6. Nodes back-to-front with perspective scaling, depth-of-field fog & near-camera fade
    var nodesDrawn = 0;
    for (var ni = 0; ni < projList.length; ni++) {
      var rec = projList[ni];
      if (rec.behindCamera) continue;
      if (!isFinite(rec.sx) || !isFinite(rec.sy)) continue;
      var node = rec.node;
      var r = rec.rScreen;
      var cullMargin = Math.max(50, r + 14);
      if (rec.sx < -cullMargin || rec.sx > w + cullMargin || rec.sy < -cullMargin || rec.sy > h + cullMargin) continue;

      var col = this.getNodeColor(node);
      var isSel = node.id === this.selectedId;
      var isHov = node.id === focusId;
      var isEgo = node.id === this.egoCenterId;
      var matchInfo = this.searchMatches.get(node.id);
      var focusAlpha = nodeFocusAlpha(node);
      var isApproaching = (this.projBlend > 0.05 && rec.relZ < 650 && !rec.behindCamera);
      var closeBoost = isApproaching
        ? clamp((650 - rec.relZ) / (650 - NEAR_FADE_END), 0, 1) * this.projBlend
        : 0;
      var effFog = isApproaching ? Math.max(rec.fog, 0.58 + closeBoost * 0.42) : rec.fog;
      var baseAlpha = (isSel || isHov || isEgo || matchInfo)
        ? focusAlpha
        : clamp(focusAlpha * effFog, 0.10, 1);
      var alpha = clamp(baseAlpha * rec.nearFade, 0, 1);
      if (alpha <= 0.005) continue;

      if (matchInfo) {
        var rankBoost = clamp(1 - (matchInfo.rank || 0) * 0.05, 0.55, 1);
        var pulse = this.reducedMotion ? 0.5 : (0.5 + 0.5 * Math.sin(this.pulsePhase - (matchInfo.rank || 0) * 0.4));
        var ringR = r + 4.5 + pulse * 7.5 * rankBoost;
        ctx.beginPath();
        ctx.arc(rec.sx, rec.sy, ringR, 0, Math.PI * 2);
        ctx.strokeStyle = c.cobalt;
        ctx.globalAlpha = (this.reducedMotion ? 0.72 : (0.28 + (1 - pulse) * 0.55)) * rec.nearFade;
        ctx.lineWidth = this.reducedMotion ? 1.8 : 2;
        ctx.stroke();
      }

      if (isSel || isHov || isEgo || (node.degree >= 6 && alpha > 0.52) || (closeBoost > 0.15 && alpha > 0.35)) {
        var haloR = r + (isSel || isHov || isEgo ? 9.5 : (6.0 + closeBoost * 5.0) * clamp(rec.persp, 0.6, 2.2));
        var hg = ctx.createRadialGradient(rec.sx, rec.sy, r * 0.4, rec.sx, rec.sy, haloR);
        hg.addColorStop(0, hexToRgba(col, isSel || isHov || isEgo ? 0.38 : (c.isLight ? 0.18 : (0.16 + closeBoost * 0.14))));
        hg.addColorStop(1, hexToRgba(col, 0));
        ctx.globalAlpha = alpha;
        ctx.fillStyle = hg;
        ctx.beginPath();
        ctx.arc(rec.sx, rec.sy, haloR, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.globalAlpha = alpha;
      ctx.beginPath();
      ctx.arc(rec.sx, rec.sy, r, 0, Math.PI * 2);
      ctx.fillStyle = col;
      ctx.fill();
      ctx.lineWidth = isSel || isHov || isEgo ? 2.1 : (c.isLight ? 1.2 : 1.0);
      ctx.strokeStyle = isSel || isHov || isEgo ? c.ink : c.nodeStroke;
      ctx.stroke();
      if (c.isLight && !(isSel || isHov || isEgo) && r >= 4.2 && alpha > 0.5) {
        ctx.beginPath();
        ctx.arc(rec.sx, rec.sy, r + 0.85, 0, Math.PI * 2);
        ctx.lineWidth = 0.7;
        ctx.strokeStyle = c.nodeHaloBorder;
        ctx.stroke();
      }
      nodesDrawn++;
    }
    ctx.globalAlpha = 1;

    // 7. Aggressive Label Diet with generous collision padding (0 overlaps)
    var labelsDrawn = 0;
    var placedBoxes = [];

    if (this.options.showLabels) {
      var activeId = focusId || this.selectedId;
      var activeNeighbors = activeId ? (this.adjMap.get(activeId) || new Set()) : null;
      var isInteractiveFocus = Boolean(focusId || hasSearch || isDepthFocus);
      var padX = 14;
      var padY = 18;

      var overviewCap = 12;
      if (this.cam.scale >= 1.15) {
        overviewCap = 36;
      } else if (this.cam.scale >= 0.95) {
        overviewCap = Math.round(12 + ((this.cam.scale - 0.95) / 0.20) * 24);
      }

      var maxTraceLabels = 12;
      var maxDepthLabels = 24;
      var maxCloseLabels = 10;
      var traceLabelsDrawn = 0;
      var depthLabelsDrawn = 0;
      var closeLabelsDrawn = 0;
      var overviewLabelsDrawn = 0;

      var tier1 = []; // hovered / selected / ego center
      var tier2 = []; // search trace hits
      var tier3 = []; // 1-hop neighbors / depth focus nodes
      var tierClose = []; // approaching close stars in 3D fly-through
      var tier4 = []; // overview priority hubs (Core/MOC first, then degree)

      for (var ci = 0; ci < this.visibleNodes.length; ci++) {
        var cn = this.visibleNodes[ci];
        var cp = projById.get(cn.id);
        if (!cp || cp.behindCamera) continue;
        if (cn.id === focusId || cn.id === this.selectedId || cn.id === this.egoCenterId) {
          tier1.push(cn);
        } else if (this.searchMatches.has(cn.id)) {
          tier2.push(cn);
        } else if (isDepthFocus || (focusId && activeNeighbors && activeNeighbors.has(cn.id))) {
          tier3.push(cn);
        } else if (!isInteractiveFocus && this.projBlend > 0.2 && cp.relZ < 650 && cp.nearFade > 0.12) {
          tierClose.push(cn);
        } else if (!isInteractiveFocus) {
          tier4.push(cn);
        }
      }

      tier1.sort(function (a, b) {
        var pa = (a.id === focusId ? 4 : 0) + (a.id === self.selectedId ? 2 : 0) + (a.id === self.egoCenterId ? 1 : 0);
        var pb = (b.id === focusId ? 4 : 0) + (b.id === self.selectedId ? 2 : 0) + (b.id === self.egoCenterId ? 1 : 0);
        return pb - pa;
      });
      tier2.sort(function (a, b) {
        var ra = self.searchMatches.get(a.id).rank;
        var rb = self.searchMatches.get(b.id).rank;
        return (ra !== undefined ? ra : 999) - (rb !== undefined ? rb : 999);
      });
      tier3.sort(function (a, b) { return (b.degree || 0) - (a.degree || 0); });
      tierClose.sort(function (a, b) {
        var pa = projById.get(a.id);
        var pb = projById.get(b.id);
        return (pa ? pa.relZ : 9999) - (pb ? pb.relZ : 9999);
      });
      tier4.sort(function (a, b) {
        var aCore = self._tierFloor(a) === 0 ? 1 : 0;
        var bCore = self._tierFloor(b) === 0 ? 1 : 0;
        if (aCore !== bCore) return bCore - aCore;
        return (b.degree || 0) - (a.degree || 0);
      });

      var candidates = tier1.concat(tier2, tier3, tierClose, tier4);

      ctx.font = '500 11px "Pretendard Variable", "Pretendard", "Apple SD Gothic Neo", "Inter", system-ui, sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      for (var li = 0; li < candidates.length; li++) {
        var ln = candidates[li];
        var lp = projById.get(ln.id);
        if (!lp || lp.behindCamera || lp.nearFade < 0.08) continue;
        if (lp.sx < -90 || lp.sx > w + 90 || lp.sy < -40 || lp.sy > h + 40) continue;

        var isSingleFocus = (ln.id === focusId || ln.id === this.selectedId);
        var isEgoLabel = (ln.id === this.egoCenterId);
        var matchMeta = this.searchMatches.get(ln.id);
        var isTraceHit = Boolean(matchMeta);
        var isNeighbor = Boolean(focusId && activeNeighbors && activeNeighbors.has(ln.id));
        var isCloseStar = Boolean(!isInteractiveFocus && this.projBlend > 0.2 && lp.relZ < 650 && !isSingleFocus && !isEgoLabel);
        var isPriority = isSingleFocus || isEgoLabel || isTraceHit || isDepthFocus;

        if (isTraceHit && !isSingleFocus && !isEgoLabel && traceLabelsDrawn >= maxTraceLabels) {
          continue;
        }
        if (isDepthFocus && !isSingleFocus && !isEgoLabel && !isTraceHit && depthLabelsDrawn >= maxDepthLabels) {
          continue;
        }
        if (isCloseStar && closeLabelsDrawn >= maxCloseLabels) {
          continue;
        }
        if (!isInteractiveFocus && !isSingleFocus && !isEgoLabel && !isCloseStar && overviewLabelsDrawn >= overviewCap) {
          continue;
        }

        var rawTitle = ln.title || ln.id;
        var shortTitle = truncateLabel(rawTitle, 22);
        var label = isTraceHit
          ? ("#" + ((matchMeta.rank || 0) + 1) + " " + truncateLabel(rawTitle, 19))
          : shortTitle;

        var tw = ctx.measureText(label).width;
        var lx = lp.sx - tw * 0.5 - 6;
        var ly = lp.sy + lp.rScreen + 4;
        var lw = tw + 12;
        var lh = 19;

        var collides = false;
        for (var bx = 0; bx < placedBoxes.length; bx++) {
          var box = placedBoxes[bx];
          if (
            lx < box.x + box.w + padX &&
            lx + lw + padX > box.x &&
            ly < box.y + box.h + padY &&
            ly + lh + padY > box.y
          ) {
            collides = true;
            break;
          }
        }
        if (collides) continue;

        placedBoxes.push({ x: lx, y: ly, w: lw, h: lh });
        labelsDrawn++;
        if (isTraceHit && !isSingleFocus && !isEgoLabel) traceLabelsDrawn++;
        else if (isDepthFocus && !isSingleFocus && !isEgoLabel) depthLabelsDrawn++;
        else if (isCloseStar) closeLabelsDrawn++;
        else if (!isInteractiveFocus && !isSingleFocus && !isEgoLabel) overviewLabelsDrawn++;

        var la = nodeFocusAlpha(ln);
        var fogAlpha = (isPriority || isNeighbor || isCloseStar) ? 1 : clamp(lp.fog + 0.25, 0.55, 0.96);
        if (isPriority || isNeighbor) {
          ctx.globalAlpha = clamp(lp.nearFade, 0, 1);
          drawRoundedRect(ctx, lx, ly, lw, lh, 6);
          ctx.fillStyle = isPriority ? c.labelBgPriority : c.labelBg;
          ctx.fill();
          ctx.lineWidth = 1;
          ctx.strokeStyle = isTraceHit ? hexToRgba(c.cobalt, 0.58) : c.labelBorder;
          ctx.stroke();
          ctx.fillStyle = c.ink;
        } else {
          ctx.globalAlpha = clamp(la * fogAlpha * lp.nearFade, 0, 0.94);
          drawRoundedRect(ctx, lx, ly, lw, lh, 5);
          ctx.fillStyle = c.labelBg;
          ctx.fill();
          if (c.isLight || isCloseStar) {
            ctx.lineWidth = 0.8;
            ctx.strokeStyle = c.labelBorder;
            ctx.stroke();
          }
          ctx.fillStyle = c.ink;
        }
        ctx.fillText(label, lp.sx, ly + lh * 0.5 + 0.5);
      }
      ctx.globalAlpha = 1;
    }

    this.lastRenderStats = {
      projection: this.options.projection,
      nodesDrawn: nodesDrawn,
      edgesDrawn: edgesDrawn,
      ringsDrawn: ringsDrawn,
      labelsDrawn: labelsDrawn,
      labelBoxes: placedBoxes
    };
  };

  global.ObservatoryGraph = ObservatoryGraph;
})(typeof window !== "undefined" ? window : globalThis);
