"use strict";

import { NEAR_FADE_END, NEAR_PLANE, STRATA, clamp, hexToRgba } from "./graph-math.js";

export function drawRoundedRect(ctx, x, y, w, h, r) {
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

export function truncateLabel(text, maxChars) {
  var s = String(text || "");
  if (s.length > maxChars) return s.slice(0, maxChars - 1) + "…";
  return s;
}

/* ---- Barnes-Hut Quadtree on horizontal (x, z) plane ---- */

export function installRender(ObservatoryGraph) {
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
}
