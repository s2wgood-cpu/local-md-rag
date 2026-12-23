"use strict";

import { NEAR_PLANE, PITCH_LIMIT, STRATA, Z_OFFSET_MAX, Z_OFFSET_MIN, clamp, hashString, nowMs } from "./graph-math.js";

export function QuadNode(cx, cz, half) {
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

export function qtInsert(root, body, depth) {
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

export function qtApplyRepulsion(node, body, strength, theta, alpha) {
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

export function distToQuadCurveSq(px, py, x0, y0, cx, cy, x1, y1) {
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

export function installLayout(ObservatoryGraph) {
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
}
