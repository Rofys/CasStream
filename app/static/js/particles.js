(function () {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let canvas = null;
  let ctx = null;
  let particles = [];
  let rings = [];
  let rafId = null;

  const RARITY_PALETTES = {
    common: ["#d1d5db", "#9ca3af", "#f3f4f6"],
    rare: ["#3b82f6", "#60a5fa", "#38bdf8", "#e0f2fe"],
    epic: ["#a855f7", "#c084fc", "#f472b6", "#9146ff"],
    legendary: ["#fbbf24", "#f59e0b", "#fde047", "#ffffff", "#fb923c"],
    win: ["#fbbf24", "#34d399", "#a970ff", "#38bdf8", "#f472b6"],
  };

  function ensureCanvas() {
    if (canvas) return canvas;
    canvas = document.createElement("canvas");
    canvas.id = "cas-particle-canvas";
    canvas.style.position = "fixed";
    canvas.style.inset = "0";
    canvas.style.width = "100vw";
    canvas.style.height = "100vh";
    canvas.style.pointerEvents = "none";
    canvas.style.zIndex = "1300";
    (document.querySelector("dialog[open]") || document.body).appendChild(canvas);
    ctx = canvas.getContext("2d");
    resize();
    window.addEventListener("resize", resize);
    return canvas;
  }

  function resize() {
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.floor(window.innerWidth * dpr);
    canvas.height = Math.floor(window.innerHeight * dpr);
    if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function spawnParticle(x, y, vx, vy, color, size, shape, gravity, life) {
    particles.push({
      x: x,
      y: y,
      vx: vx,
      vy: vy,
      color: color,
      size: size,
      shape: shape || "rect",
      gravity: gravity !== undefined ? gravity : 0.28,
      drag: 0.985,
      rot: Math.random() * Math.PI * 2,
      vrot: (Math.random() - 0.5) * 0.25,
      life: life || 65,
      maxLife: life || 65,
    });
  }

  function spawnRing(x, y, color, maxRadius) {
    rings.push({
      x: x,
      y: y,
      radius: 8,
      maxRadius: maxRadius || 220,
      color: color || "#fbbf24",
      alpha: 0.9,
    });
  }

  function startLoop() {
    if (rafId) return;
    let previous = performance.now();
    function tick(now) {
      // Velocities use a 60 Hz reference. Bound the step after tab suspension.
      const dt = Math.min(3, Math.max(0, (now - previous) * .06));
      previous = now;
      if (reduced.matches || document.hidden) {
        particles.length = rings.length = 0;
      }
      if (!ctx || !canvas) {
        rafId = null;
        return;
      }
      ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);

      for (let i = rings.length - 1; i >= 0; i--) {
        const ring = rings[i];
        ring.radius += (ring.maxRadius - ring.radius + 3 / .14) * (1 - .86 ** dt);
        ring.alpha *= .9 ** dt;
        ctx.save();
        ctx.beginPath();
        ctx.arc(ring.x, ring.y, ring.radius, 0, Math.PI * 2);
        ctx.strokeStyle = ring.color;
        ctx.globalAlpha = Math.max(0, ring.alpha);
        ctx.lineWidth = 4;
        ctx.stroke();
        ctx.restore();
        if (ring.alpha < 0.03 || ring.radius >= ring.maxRadius) {
          rings.splice(i, 1);
        }
      }

      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];
        const friction = p.drag ** dt;
        const distance = p.drag * (1 - friction) / (1 - p.drag);
        const terminal = p.gravity / (1 - p.drag);
        p.x += p.vx * distance;
        p.y += terminal * dt + (p.vy - terminal) * distance;
        p.vx *= friction;
        p.vy = terminal + (p.vy - terminal) * friction;
        p.rot += p.vrot * dt;
        p.life -= dt;

        const alpha = Math.max(0, p.life / p.maxLife);
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.fillStyle = p.color;

        if (p.shape === "circle") {
          ctx.beginPath();
          ctx.arc(0, 0, p.size * 0.55, 0, Math.PI * 2);
          ctx.fill();
        } else if (p.shape === "star") {
          ctx.beginPath();
          for (let s = 0; s < 5; s++) {
            const ang = (s * 4 * Math.PI) / 5 - Math.PI / 2;
            const px = Math.cos(ang) * p.size;
            const py = Math.sin(ang) * p.size;
            if (s === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          }
          ctx.closePath();
          ctx.fill();
        } else {
          ctx.fillRect(-p.size * 0.6, -p.size * 0.35, p.size * 1.2, p.size * 0.7);
        }
        ctx.restore();

        if (p.life <= 0 || p.y > window.innerHeight + 60) {
          particles.splice(i, 1);
        }
      }

      if (particles.length || rings.length) {
        rafId = requestAnimationFrame(tick);
      } else {
        ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
        rafId = null;
      }
    }
    rafId = requestAnimationFrame(tick);
  }

  function burstAt(x, y, options) {
    if (reduced.matches || document.hidden) return;
    ensureCanvas();
    const opts = options || {};
    const palette = RARITY_PALETTES[opts.palette] || RARITY_PALETTES.win;
    const count = opts.count || 36;
    const speed = opts.speed || 9;
    const shapes = opts.shapes || ["rect", "circle", "star"];

    if (opts.ring) {
      spawnRing(x, y, palette[0], opts.ringRadius || 240);
    }

    for (let i = 0; i < count; i++) {
      const angle = Math.random() * Math.PI * 2;
      const spd = (0.3 + Math.random() * 0.9) * speed;
      const color = palette[i % palette.length];
      const shape = shapes[i % shapes.length];
      spawnParticle(
        x,
        y,
        Math.cos(angle) * spd,
        Math.sin(angle) * spd - (opts.lift || 2.5),
        color,
        4 + Math.random() * 5,
        shape,
        opts.gravity !== undefined ? opts.gravity : 0.25,
        45 + Math.floor(Math.random() * 35)
      );
    }
    startLoop();
  }

  function burstElement(el, options) {
    if (!el) {
      burstAt(window.innerWidth / 2, window.innerHeight / 2, options);
      return;
    }
    const rect = el.getBoundingClientRect();
    burstAt(rect.left + rect.width / 2, rect.top + rect.height / 2, options);
  }

  function celebrateRarity(rarity, anchorEl) {
    const r = RARITY_PALETTES[rarity] ? rarity : "common";
    if (r === "legendary") {
      burstElement(anchorEl, { palette: "legendary", count: 85, speed: 12.5, ring: true, ringRadius: 340, lift: 4 });
      setTimeout(function () {
        burstAt(window.innerWidth * 0.18, window.innerHeight * 0.72, {
          palette: "legendary",
          count: 45,
          speed: 13,
          lift: 8,
          gravity: 0.22,
        });
        burstAt(window.innerWidth * 0.82, window.innerHeight * 0.72, {
          palette: "legendary",
          count: 45,
          speed: 13,
          lift: 8,
          gravity: 0.22,
        });
      }, 150);
    } else if (r === "epic") {
      burstElement(anchorEl, { palette: "epic", count: 60, speed: 10.5, ring: true, ringRadius: 260, lift: 3 });
    } else if (r === "rare") {
      burstElement(anchorEl, { palette: "rare", count: 40, speed: 8.5, ring: true, ringRadius: 190, lift: 2 });
    } else {
      burstElement(anchorEl, { palette: "common", count: 22, speed: 6.5, ring: false, lift: 1.5 });
    }
  }

  window.CasParticles = {
    burstAt: burstAt,
    burstElement: burstElement,
    celebrateRarity: celebrateRarity,
  };
})();
