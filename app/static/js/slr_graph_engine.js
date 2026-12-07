function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function makePresets(containerId, values, onPick) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = "";
  values.forEach(v => {
    const b = document.createElement("button");
    b.className = "preset-btn";
    b.textContent = v;
    b.dataset.val = v;
    b.onclick = () => onPick(v);
    el.appendChild(b);
  });
}

function markPreset(containerId, val) {
  document.querySelectorAll(`#${containerId} .preset-btn`).forEach(b => {
    b.classList.toggle("active", Number(b.dataset.val) === Number(val));
  });
}

function syncThreshold(rangeId, inputId, presetId, presets, renderFn) {
  const r = document.getElementById(rangeId);
  const n = document.getElementById(inputId);
  if (!r || !n) return;
  const apply = (val) => {
    const v = Math.max(1, Number(val || 1));
    r.value = v;
    n.value = v;
    renderFn();
  };
  makePresets(presetId, presets, apply);
  r.addEventListener("input", () => apply(r.value));
  n.addEventListener("change", () => apply(n.value));
}

// --- ENGINE GRAF INTERAKTIF (PURE HTML5 CANVAS, TANPA CDN) ---
class InteractiveGraph {
  constructor(containerId, nodes, edges, opts = {}) {
    this.container = document.getElementById(containerId);
    if (!this.container) return;
    this.directed = Boolean(opts.directed);
    this.nodes = nodes.map(n => ({ ...n }));
    this.edges = edges.map(e => ({ ...e }));
    this.nodeMap = new Map(this.nodes.map(n => [n.id, n]));
    this.adj = new Map();
    this.nodes.forEach(n => this.adj.set(n.id, new Set()));
    this.edges.forEach(e => {
      if (this.adj.has(e.from) && this.adj.has(e.to)) {
        this.adj.get(e.from).add(e.to);
        this.adj.get(e.to).add(e.from);
      }
    });

    this.container.innerHTML = "";
    this.canvas = document.createElement("canvas");
    this.tooltip = document.createElement("div");
    this.tooltip.className = "graph-tooltip";
    const tools = document.createElement("div");
    tools.className = "graph-tools";
    tools.innerHTML = `<button type="button" data-act="in">+</button><button type="button" data-act="out">-</button><button type="button" data-act="fit">Reset</button>`;
    this.container.appendChild(this.canvas);
    this.container.appendChild(tools);
    this.container.appendChild(this.tooltip);

    this.ctx = this.canvas.getContext("2d");
    this.scale = 1;
    this.tx = 0;
    this.ty = 0;
    this.hoverNode = null;
    this.hoverEdge = null;
    this.dragNode = null;
    this.panning = false;
    this.lastMouse = { x: 0, y: 0 };

    this.resize();
    this.computeLayout();
    this.fitView();
    this.bindEvents(tools);
    this.draw();
  }

  resize() {
    const rect = this.container.getBoundingClientRect();
    this.w = Math.max(300, rect.width || this.container.clientWidth || 900);
    this.h = Math.max(300, rect.height || this.container.clientHeight || 620);
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = this.w * dpr;
    this.canvas.height = this.h * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  computeLayout() {
    const N = this.nodes.length;
    if (N === 0) return;
    const area = 950 * 950;
    const k = Math.sqrt(area / Math.max(1, N)) * 0.95;
    this.nodes.forEach((n, i) => {
      const ang = (2 * Math.PI * i) / N;
      const rad = Math.min(380, 120 + N * 2.2);
      n.x = Math.cos(ang) * rad;
      n.y = Math.sin(ang) * rad;
      n.vx = 0;
      n.vy = 0;
    });

    const iters = N > 120 ? 95 : 140;
    let temp = 180;
    for (let it = 0; it < iters; it++) {
      for (let i = 0; i < N; i++) {
        this.nodes[i].vx = 0;
        this.nodes[i].vy = 0;
      }
      for (let i = 0; i < N; i++) {
        const a = this.nodes[i];
        for (let j = i + 1; j < N; j++) {
          const b = this.nodes[j];
          let dx = a.x - b.x;
          let dy = a.y - b.y;
          let dist = Math.hypot(dx, dy) || 0.01;
          if (dist > 650) continue;
          const force = (k * k) / dist;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx += fx; a.vy += fy;
          b.vx -= fx; b.vy -= fy;
        }
      }
      for (const e of this.edges) {
        const a = this.nodeMap.get(e.from);
        const b = this.nodeMap.get(e.to);
        if (!a || !b) continue;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.hypot(dx, dy) || 0.01;
        const force = (dist * dist) / (k * 1.35);
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }
      for (const n of this.nodes) {
        n.vx -= n.x * 0.04;
        n.vy -= n.y * 0.04;
        const disp = Math.hypot(n.vx, n.vy) || 0.01;
        const step = Math.min(disp, temp);
        n.x += (n.vx / disp) * step;
        n.y += (n.vy / disp) * step;
      }
      temp *= 0.96;
    }
  }

  fitView() {
    if (this.nodes.length === 0) {
      this.scale = 1;
      this.tx = this.w / 2;
      this.ty = this.h / 2;
      return;
    }
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of this.nodes) {
      minX = Math.min(minX, n.x - n.r);
      maxX = Math.max(maxX, n.x + n.r);
      minY = Math.min(minY, n.y - n.r);
      maxY = Math.max(maxY, n.y + n.r);
    }
    const gw = Math.max(80, maxX - minX);
    const gh = Math.max(80, maxY - minY);
    this.scale = Math.min(1.6, Math.min((this.w - 110) / gw, (this.h - 90) / gh));
    this.tx = this.w / 2 - ((minX + maxX) / 2) * this.scale;
    this.ty = this.h / 2 - ((minY + maxY) / 2) * this.scale;
  }

  toWorld(sx, sy) {
    return { x: (sx - this.tx) / this.scale, y: (sy - this.ty) / this.scale };
  }

  findNodeAt(wx, wy) {
    for (let i = this.nodes.length - 1; i >= 0; i--) {
      const n = this.nodes[i];
      if (Math.hypot(wx - n.x, wy - n.y) <= n.r + 4 / this.scale) return n;
    }
    return null;
  }

  findEdgeAt(wx, wy) {
    const thresh = 7 / this.scale;
    for (const e of this.edges) {
      const a = this.nodeMap.get(e.from);
      const b = this.nodeMap.get(e.to);
      if (!a || !b) continue;
      const dx = b.x - a.x, dy = b.y - a.y;
      const len2 = dx * dx + dy * dy;
      if (len2 === 0) continue;
      let t = ((wx - a.x) * dx + (wy - a.y) * dy) / len2;
      t = Math.max(0, Math.min(1, t));
      const px = a.x + t * dx, py = a.y + t * dy;
      if (Math.hypot(wx - px, wy - py) <= thresh) return e;
    }
    return null;
  }

  bindEvents(tools) {
    tools.addEventListener("click", (ev) => {
      const act = ev.target?.dataset?.act;
      if (!act) return;
      if (act === "fit") { this.fitView(); this.draw(); return; }
      const factor = act === "in" ? 1.25 : 0.8;
      const cx = this.w / 2, cy = this.h / 2;
      this.tx = cx - (cx - this.tx) * factor;
      this.ty = cy - (cy - this.ty) * factor;
      this.scale *= factor;
      this.draw();
    });

    this.canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left;
      const sy = ev.clientY - rect.top;
      const factor = ev.deltaY < 0 ? 1.12 : 0.89;
      this.tx = sx - (sx - this.tx) * factor;
      this.ty = sy - (sy - this.ty) * factor;
      this.scale = Math.max(0.15, Math.min(5, this.scale * factor));
      this.draw();
    }, { passive: false });

    this.canvas.addEventListener("mousedown", (ev) => {
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const wp = this.toWorld(sx, sy);
      const hit = this.findNodeAt(wp.x, wp.y);
      this.lastMouse = { x: sx, y: sy };
      if (hit) {
        this.dragNode = hit;
      } else {
        this.panning = true;
      }
    });

    window.addEventListener("mousemove", (ev) => {
      if (!this.dragNode && !this.panning) return;
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const dx = sx - this.lastMouse.x;
      const dy = sy - this.lastMouse.y;
      this.lastMouse = { x: sx, y: sy };
      if (this.dragNode) {
        this.dragNode.x += dx / this.scale;
        this.dragNode.y += dy / this.scale;
        this.draw();
      } else if (this.panning) {
        this.tx += dx;
        this.ty += dy;
        this.draw();
      }
    });

    window.addEventListener("mouseup", () => {
      this.dragNode = null;
      this.panning = false;
    });

    this.canvas.addEventListener("mousemove", (ev) => {
      if (this.dragNode || this.panning) return;
      const rect = this.canvas.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const wp = this.toWorld(sx, sy);
      const n = this.findNodeAt(wp.x, wp.y);
      const e = n ? null : this.findEdgeAt(wp.x, wp.y);
      if (n !== this.hoverNode || e !== this.hoverEdge) {
        this.hoverNode = n;
        this.hoverEdge = e;
        this.draw();
      }
      if (n) {
        this.tooltip.innerHTML = n.tooltip;
        this.tooltip.style.display = "block";
        this.tooltip.style.left = Math.min(this.w - 350, sx + 14) + "px";
        this.tooltip.style.top = Math.min(this.h - 140, sy + 14) + "px";
      } else if (e && e.tooltip) {
        this.tooltip.innerHTML = e.tooltip;
        this.tooltip.style.display = "block";
        this.tooltip.style.left = Math.min(this.w - 320, sx + 14) + "px";
        this.tooltip.style.top = Math.min(this.h - 90, sy + 14) + "px";
      } else {
        this.tooltip.style.display = "none";
      }
    });

    this.canvas.addEventListener("mouseleave", () => {
      this.hoverNode = null;
      this.hoverEdge = null;
      this.tooltip.style.display = "none";
      this.draw();
    });
  }

  draw() {
    const ctx = this.ctx;
    ctx.clearRect(0, 0, this.w, this.h);
    if (this.nodes.length === 0) {
      ctx.fillStyle = "#94a3b8";
      ctx.font = "14px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Tidak ada node/relasi yang cocok dengan filter ini.", this.w / 2, this.h / 2);
      return;
    }

    ctx.save();
    ctx.translate(this.tx, this.ty);
    ctx.scale(this.scale, this.scale);

    const hn = this.hoverNode;
    const neighbors = hn ? this.adj.get(hn.id) : null;

    for (const e of this.edges) {
      const a = this.nodeMap.get(e.from);
      const b = this.nodeMap.get(e.to);
      if (!a || !b) continue;
      const isActive = hn && (e.from === hn.id || e.to === hn.id);
      ctx.save();
      if (hn && !isActive) ctx.globalAlpha = 0.08;
      else if (isActive) ctx.globalAlpha = 0.95;

      ctx.strokeStyle = isActive ? "#38bdf8" : e.color;
      ctx.lineWidth = (isActive ? Math.max(2, e.width * 1.4) : e.width) / Math.sqrt(this.scale);
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();

      if (this.directed) {
        const ang = Math.atan2(b.y - a.y, b.x - a.x);
        const ax = b.x - Math.cos(ang) * (b.r + 3);
        const ay = b.y - Math.sin(ang) * (b.r + 3);
        const ah = 7 / Math.sqrt(this.scale);
        ctx.fillStyle = ctx.strokeStyle;
        ctx.beginPath();
        ctx.moveTo(ax, ay);
        ctx.lineTo(ax - ah * Math.cos(ang - 0.42), ay - ah * Math.sin(ang - 0.42));
        ctx.lineTo(ax - ah * Math.cos(ang + 0.42), ay - ah * Math.sin(ang + 0.42));
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();
    }

    for (const n of this.nodes) {
      const isRelated = !hn || n.id === hn.id || (neighbors && neighbors.has(n.id));
      ctx.save();
      if (!isRelated) ctx.globalAlpha = 0.16;
      ctx.fillStyle = n.color;
      ctx.strokeStyle = (hn && n.id === hn.id) ? "#ffffff" : "#0f172a";
      ctx.lineWidth = ((hn && n.id === hn.id) ? 3 : 1.5) / Math.sqrt(this.scale);

      ctx.beginPath();
      if (n.shape === "diamond") {
        ctx.moveTo(n.x, n.y - n.r);
        ctx.lineTo(n.x + n.r, n.y);
        ctx.lineTo(n.x, n.y + n.r);
        ctx.lineTo(n.x - n.r, n.y);
        ctx.closePath();
      } else {
        ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
      }
      ctx.fill();
      ctx.stroke();

      if (this.scale > 0.85 || n.r >= 13 || (hn && isRelated) || this.nodes.length <= 45) {
        ctx.fillStyle = "#f1f5f9";
        ctx.font = `${Math.max(9, 11 / Math.sqrt(this.scale))}px system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.fillText(n.label, n.x, n.y + n.r + 12 / Math.sqrt(this.scale));
      }
      ctx.restore();
    }
    ctx.restore();
  }
}
