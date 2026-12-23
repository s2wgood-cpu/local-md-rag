"use strict";

import { DEFAULT_FOCAL, DEFAULT_LAYER_DEPTH, DEFAULT_PITCH, DEFAULT_YAW, PITCH_LIMIT, Z_OFFSET_MAX, Z_OFFSET_MIN, clamp, getThemeColors, nowMs } from "./graph-math.js";
import { installLayout } from "./graph-layout.js";
import { installRender } from "./graph-render.js";

const global = typeof window !== "undefined" ? window : globalThis;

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

installLayout(ObservatoryGraph);
installRender(ObservatoryGraph);

global.ObservatoryGraph = ObservatoryGraph;
global.VaultGraph = ObservatoryGraph;

export { ObservatoryGraph, ObservatoryGraph as VaultGraph };
