"use strict";

window.GameScene = class GameScene {
  constructor(canvas, onMove, onNpc) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", {alpha: false});
    this.images = new Map();
    this.direction = 4;
    this.renderFrame = time => {
      if (!this.state) return;
      this.advance(time);
      this.draw(time);
      this.frame = requestAnimationFrame(this.renderFrame);
    };
    canvas.addEventListener("click", event => {
      if (!this.state || this.motion || !this.camera) return;
      const rect = canvas.getBoundingClientRect();
      const x = (event.clientX - rect.left) / this.camera.scale + this.camera.x;
      const y = (event.clientY - rect.top) / this.camera.scale + this.camera.y;
      const hit = this.npcBounds.find(hit => x >= hit.left && x <= hit.right && y >= hit.top && y <= hit.bottom);
      if (hit) {
        onNpc(hit.id);
      } else {
        onMove(Math.floor(x / this.map.tileWidth), Math.floor(y / this.map.tileHeight));
      }
    });
  }

  async init() {
    const response = await fetch("/art/scene.json");
    if (!response.ok) throw new Error("本地场景资源未能读取");
    const scene = await response.json();
    this.map = scene.map;
    this.actors = scene.actors;
    const urls = [this.map.overview, ...Object.values(this.actors).map(actor => actor["04"].image)];
    await Promise.all(urls.map(url => this.load(url)));
  }

  load(url) {
    const image = new Image();
    this.images.set(url, image);
    return new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => reject(new Error("场景图片加载失败 " + url));
      image.src = url;
    });
  }

  image(url) {
    if (!this.images.has(url)) this.load(url).catch(() => {});
    const image = this.images.get(url);
    return image.complete && image.naturalWidth ? image : null;
  }

  show(state) {
    this.state = state;
    this.x = state.x;
    this.y = state.y;
    if (this.frame == null) this.renderFrame(performance.now());
  }

  hide() {
    this.state = null;
    cancelAnimationFrame(this.frame);
    this.frame = null;
    if (this.motion) {
      this.motion.reject(new Error("已离开地图"));
      this.motion = null;
    }
  }

  async walk(path, start = performance.now()) {
    if (!this.state || !path.length) return;
    if (this.motion) throw new Error("角色正在移动");
    return new Promise((resolve, reject) => {
      this.motion = {points: [[this.x, this.y], ...path], start, resolve, reject};
    });
  }

  advance(time) {
    if (!this.motion) return;
    const {points, start, resolve} = this.motion;
    // EntityData.moveSpeed is the duration of a grid step, including diagonals.
    const stepMs = 233000 / this.state.speed;
    const progress = Math.max(0, (time - start) / stepMs);
    const step = Math.min(points.length - 2, Math.floor(progress));
    const [x, y] = points[step];
    const [endX, endY] = points[step + 1];
    const amount = Math.min(1, progress - step);
    this.x = x + (endX - x) * amount;
    this.y = y + (endY - y) * amount;
    this.direction = (Math.round(Math.atan2(endX - x, y - endY) / (Math.PI / 4)) + 8) % 8;
    if (progress >= points.length - 1) {
      this.motion = null;
      resolve();
    }
  }

  draw(time) {
    const {canvas, ctx, map} = this;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const pixelsWide = Math.round(width * ratio);
    const pixelsHigh = Math.round(height * ratio);
    if (canvas.width !== pixelsWide || canvas.height !== pixelsHigh) {
      canvas.width = pixelsWide;
      canvas.height = pixelsHigh;
    }
    const scale = Math.max(0.45, Math.min(1.15, width / 1080, height / 680));
    const viewW = width / scale, viewH = height / scale;
    const px = (this.x + 0.5) * map.tileWidth;
    const py = (this.y + 0.5) * map.tileHeight;
    const left = Math.max(0, Math.min(map.width - viewW, px - viewW / 2));
    const top = Math.max(0, Math.min(map.height - viewH, py - viewH * 0.56));
    this.camera = {x: left, y: top, scale};
    ctx.setTransform(ratio * scale, 0, 0, ratio * scale, -left * ratio * scale, -top * ratio * scale);
    ctx.fillStyle = "#282b24";
    ctx.fillRect(left, top, viewW, viewH);
    const overview = this.image(map.overview);
    if (overview) ctx.drawImage(overview, 0, 0, map.width, map.height);
    const size = map.chunkSize;
    const keep = new Set();
    for (let y = Math.floor(top / size); y < Math.ceil((top + viewH) / size); y++) {
      for (let x = Math.floor(left / size); x < Math.ceil((left + viewW) / size); x++) {
        const url = map.chunks[x + "," + y];
        if (!url) continue;
        keep.add(url);
        const image = this.image(url);
        if (image) ctx.drawImage(image, x * size, y * size);
      }
    }
    if (this.images.size > 64 + keep.size) {
      for (const url of this.images.keys()) {
        if (url.startsWith("/art/map/") && !keep.has(url)) this.images.delete(url);
      }
    }
    const npc = this.state.npc;
    this.npcBounds = [];
    for (const other of this.state.npcs) {
      if (other.id === npc.id) continue;
      const x = (other.x+0.5)*map.tileWidth, y = (other.y+0.5)*map.tileHeight;
      if (x < left-60 || x > left+viewW+60 || y < top-18 || y > top+viewH+18) continue;
      ctx.font = "bold 17px sans-serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const half = ctx.measureText(other.name).width/2+9;
      ctx.fillStyle = "#251e15dd"; ctx.fillRect(x-half,y-24,2*half,25);
      ctx.fillStyle = "#ead8a7"; ctx.fillText(other.name,x,y-11);
      this.npcBounds.push({id:other.id,left:x-half,right:x+half,top:y-24,bottom:y+1});
    }
    const npcX = (npc.x + 0.5) * map.tileWidth, npcY = (npc.y + 0.5) * map.tileHeight;
    const drawNpc = () => {
      const bounds = this.actor(this.actors.guide["04"], npcX, npcY, false, time, npc.name,
        "#ffe49a", !this.state.task.done);
      this.npcBounds.unshift({id:npc.id,...bounds});
    };
    if (npcY <= py) drawNpc();
    const actor = this.state.sex === 2 ? this.actors.female : this.actors.male;
    const direction = Math.min(this.direction, 8 - this.direction);
    this.actor(actor[(this.motion ? "2" : "0") + direction], px, py, this.direction > 4,
      time, this.state.name, "#f7f5de", false);
    if (npcY > py) drawNpc();
  }

  actor(anim, x, y, mirror, time, name, color, pending) {
    const ctx = this.ctx;
    const image = this.image(anim.image);
    const frame = anim.frames[Math.floor(time / anim.interval) % anim.frames.length];
    const {w, h, dx, dy} = frame;
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = "rgba(12, 12, 9, 0.3)";
    ctx.beginPath();
    ctx.ellipse(0, -2, 20, 7, 0, 0, Math.PI * 2);
    ctx.fill();
    if (image) {
      ctx.save();
      ctx.scale(mirror ? -anim.scaleX : anim.scaleX, anim.scaleY);
      ctx.drawImage(image, frame.x, frame.y, w, h, dx, dy, w, h);
      ctx.restore();
    }
    const fontSize = Math.max(17, 12 / this.camera.scale);
    const labelY = dy * anim.scaleY - 5;
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.font = "bold " + fontSize + "px sans-serif";
    ctx.lineJoin = "round";
    ctx.lineWidth = 3.5;
    ctx.strokeStyle = "#221c13";
    ctx.fillStyle = color;
    const label = pending ? "﹗" + name : name;
    ctx.strokeText(label, 0, labelY);
    ctx.fillText(label, 0, labelY);
    const halfWidth = Math.max(ctx.measureText(label).width / 2, w * anim.scaleX / 2) + 6;
    ctx.restore();
    return {left: x - halfWidth, right: x + halfWidth, top: y + labelY - fontSize - 5, bottom: y + 8};
  }
};
