document.addEventListener("DOMContentLoaded", function () {
  const spinBtn = document.getElementById("spin-btn");
  const betInput = document.getElementById("bet");
  const gridEl = document.getElementById("slot-grid");
  const resultEl = document.getElementById("result");
  const balanceEl = document.getElementById("balance");
  const cabinetFrame = document.getElementById("slot-cabinet-frame");
  const paylineSvg = document.getElementById("slot-payline-svg");
  const particlesEl = document.getElementById("slot-particles");
  const winBadgeEl = document.getElementById("slot-win-badge");
  if (!spinBtn || !gridEl) return;

  const SYMBOLS = ["🍒", "🍋", "🔔", "⭐", "7"];

  const SYMBOL_SVG = {
    "🍒": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M22 36C22 25 29 17 37 12C35 20 38 28 42 36" stroke="#34d399" stroke-width="3.2" stroke-linecap="round"/><path d="M37 12C43 10 49 12 52 17C46 19 40 17 37 12Z" fill="#34d399"/><circle cx="21" cy="43" r="10.5" fill="url(#cherry-g)" stroke="#ff7a9e" stroke-width="2"/><circle cx="43" cy="44" r="10.5" fill="url(#cherry-g)" stroke="#ff7a9e" stroke-width="2"/><circle cx="17.5" cy="39.5" r="2.6" fill="#fff" fill-opacity="0.6"/><circle cx="39.5" cy="40.5" r="2.6" fill="#fff" fill-opacity="0.6"/><defs><linearGradient id="cherry-g" x1="12" y1="32" x2="52" y2="54" gradientUnits="userSpaceOnUse"><stop stop-color="#ff3366"/><stop offset="1" stop-color="#b91c48"/></linearGradient></defs></svg>',
    "🍋": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M15 44C10 34 16 19 30 14C42 10 52 15 52 24C52 37 40 50 26 50C20 50 17 47 15 44Z" fill="url(#lemon-g)" stroke="#fde047" stroke-width="2.2"/><path d="M13 43L10 47M52 19L55 16" stroke="#fde047" stroke-width="3" stroke-linecap="round"/><path d="M24 23C29 20 36 19 41 21" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-opacity="0.65"/><defs><linearGradient id="lemon-g" x1="14" y1="14" x2="50" y2="50" gradientUnits="userSpaceOnUse"><stop stop-color="#fde047"/><stop offset="1" stop-color="#eab308"/></linearGradient></defs></svg>',
    "🔔": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M32 10C22 10 17 18 17 29V39L12 46H52L47 39V29C47 18 42 10 32 10Z" fill="url(#bell-g)" stroke="#fcd34d" stroke-width="2.2" stroke-linejoin="round"/><path d="M26 48C26 52 28.7 54 32 54C35.3 54 38 52 38 48" stroke="#fbbf24" stroke-width="3.2" stroke-linecap="round"/><circle cx="32" cy="9" r="3" fill="#fde047"/><defs><linearGradient id="bell-g" x1="16" y1="12" x2="48" y2="48" gradientUnits="userSpaceOnUse"><stop stop-color="#fcd34d"/><stop offset="1" stop-color="#d97706"/></linearGradient></defs></svg>',
    "⭐": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M32 8L38.9 22.1L54.5 24.3L43.2 35.3L45.9 50.8L32 43.5L18.1 50.8L20.8 35.3L9.5 24.3L25.1 22.1L32 8Z" fill="url(#star-g)" stroke="#67e8f9" stroke-width="2.2" stroke-linejoin="round"/><defs><linearGradient id="star-g" x1="12" y1="10" x2="52" y2="52" gradientUnits="userSpaceOnUse"><stop stop-color="#38bdf8"/><stop offset="1" stop-color="#818cf8"/></linearGradient></defs></svg>',
    "7": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><rect x="10" y="10" width="44" height="44" rx="12" fill="rgba(145,70,255,0.18)" stroke="#c084fc" stroke-width="2"/><path d="M20 19H44L29 48" stroke="url(#seven-g)" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round"/><defs><linearGradient id="seven-g" x1="20" y1="18" x2="44" y2="48" gradientUnits="userSpaceOnUse"><stop stop-color="#f472b6"/><stop offset="0.5" stop-color="#c084fc"/><stop offset="1" stop-color="#fbbf24"/></linearGradient></defs></svg>',
    "?": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><circle cx="32" cy="32" r="22" stroke="#3e3e48" stroke-width="2.5" stroke-dasharray="5 5"/><path d="M26 25C26 21.7 28.7 19 32 19C35.3 19 38 21.7 38 25C38 28 35.5 29.5 33.5 31C32.4 31.8 32 32.8 32 35" stroke="#9146ff" stroke-width="3.2" stroke-linecap="round"/><circle cx="32" cy="42" r="2.2" fill="#a970ff"/></svg>'
  };

  function getSymbolHtml(sym) {
    return SYMBOL_SVG[sym] || ('<span style="font-size:32px">' + sym + "</span>");
  }

  // Hydrate paytable icons
  document.querySelectorAll("#slot-paytable .paytable-row").forEach(function (row) {
    const sym = row.dataset.symbol;
    const iconEl = row.querySelector(".paytable-icon");
    if (iconEl && sym) {
      iconEl.innerHTML = getSymbolHtml(sym);
    }
  });

  function setCellSymbol(cell, sym) {
    const strip = cell.querySelector(".slot-reel-strip");
    if (strip) {
      strip.innerHTML = '<div class="slot-symbol-wrap">' + getSymbolHtml(sym) + "</div>";
    }
  }

  function startCellSpin(cell) {
    const strip = cell.querySelector(".slot-reel-strip");
    if (!strip) return;
    const items = [];
    for (let i = 0; i < 4; i++) {
      const sym = SYMBOLS[Math.floor(Math.random() * SYMBOLS.length)];
      items.push('<div class="slot-symbol-wrap">' + getSymbolHtml(sym) + "</div>");
    }
    strip.innerHTML = items.join("");
    cell.classList.remove("is-landing", "is-winning");
    cell.classList.add("is-spinning");
  }

  function stopCellWithSymbol(cell, sym) {
    cell.classList.remove("is-spinning");
    setCellSymbol(cell, sym);
    void cell.offsetWidth;
    cell.classList.add("is-landing");
  }

  function clearEffects() {
    gridEl.querySelectorAll(".slot-cell").forEach(function (c) {
      c.classList.remove("is-winning", "is-landing");
    });
    if (cabinetFrame) cabinetFrame.classList.remove("is-win-flash");
    if (paylineSvg) paylineSvg.innerHTML = "";
    if (particlesEl) particlesEl.innerHTML = "";
    if (winBadgeEl) winBadgeEl.textContent = "";
  }

  function drawPaylines(winningLines) {
    if (!paylineSvg || !winningLines || !winningLines.length) return;
    const coords = function (r, c) {
      return { x: c * 100 + 50, y: r * 100 + 50 };
    };
    const colors = ["#fbbf24", "#34d399", "#a970ff", "#38bdf8", "#f472b6"];
    winningLines.forEach(function (wl, idx) {
      const pts = (wl.positions || []).map(function (pos) {
        const p = coords(pos[0], pos[1]);
        return p.x + "," + p.y;
      }).join(" ");
      if (!pts) return;
      const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      poly.setAttribute("points", pts);
      poly.setAttribute("fill", "none");
      poly.setAttribute("stroke", colors[idx % colors.length]);
      poly.setAttribute("stroke-width", "4");
      poly.setAttribute("stroke-linecap", "round");
      poly.setAttribute("stroke-linejoin", "round");
      poly.setAttribute("stroke-opacity", "0.85");
      paylineSvg.appendChild(poly);
    });
  }

  function spawnParticles(count) {
    if (!particlesEl) return;
    const palette = ["#fbbf24", "#9146ff", "#34d399", "#38bdf8", "#f472b6"];
    for (let i = 0; i < count; i++) {
      const p = document.createElement("span");
      p.className = "slot-particle";
      p.style.left = (25 + Math.random() * 50) + "%";
      p.style.top = (30 + Math.random() * 35) + "%";
      p.style.background = palette[i % palette.length];
      p.style.setProperty("--tx", ((Math.random() - 0.5) * 280) + "px");
      p.style.setProperty("--ty", ((Math.random() - 0.7) * 240) + "px");
      p.style.setProperty("--rot", (Math.random() * 540 - 270) + "deg");
      particlesEl.appendChild(p);
    }
    setTimeout(function () {
      particlesEl.innerHTML = "";
    }, 1000);
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  // Initial symbols
  const initCells = gridEl.querySelectorAll(".slot-cell");
  initCells.forEach(function (cell) {
    setCellSymbol(cell, "?");
  });

  // Bet chips
  document.querySelectorAll("[data-bet-set]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (window.CasSound) window.CasSound.playClick();
      betInput.value = btn.dataset.betSet;
    });
  });
  document.querySelectorAll("[data-bet-mult]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (window.CasSound) window.CasSound.playClick();
      const cur = parseInt(betInput.value, 10) || 10;
      const mult = parseFloat(btn.dataset.betMult) || 1;
      betInput.value = Math.max(1, Math.round(cur * mult));
    });
  });

  function parseNumericText(el) {
    if (!el) return 0;
    return parseInt(String(el.textContent || "0").replace(/\s+/g, ""), 10) || 0;
  }

  spinBtn.addEventListener("click", async function () {
    const bet = parseInt(betInput.value, 10);
    if (!bet || bet <= 0) {
      if (window.CasToast) window.CasToast.show("error", "Введите корректную ставку");
      return;
    }

    spinBtn.disabled = true;
    clearEffects();
    resultEl.classList.remove("is-win");
    resultEl.textContent = "Барабаны вращаются...";

    const cells = Array.from(gridEl.querySelectorAll(".slot-cell"));
    cells.forEach(startCellSpin);
    const tickTimer = setInterval(function () {
      if (window.CasSound) window.CasSound.playSpinTick();
    }, 110);

    try {
      const prevBalance = parseNumericText(balanceEl);
      const res = await fetch(window.SLOTS_CONFIG.spinUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bet: bet })
      });
      const data = await res.json();
      if (!res.ok) {
        clearInterval(tickTimer);
        cells.forEach(function (c) { stopCellWithSymbol(c, "?"); });
        resultEl.textContent = data.error || "Ошибка";
        if (window.CasToast) window.CasToast.show("error", data.error || "Ошибка спина");
        return;
      }

      // Staggered reel stops column by column
      await sleep(240);
      for (let col = 0; col < 3; col++) {
        for (let row = 0; row < 3; row++) {
          const idx = row * 3 + col;
          stopCellWithSymbol(cells[idx], data.grid[row][col]);
        }
        if (window.CasSound) window.CasSound.playReelStop(col);
        await sleep(200);
      }
      clearInterval(tickTimer);

      if (data.total_win > 0) {
        const isBig = data.total_win >= bet * 10;
        resultEl.classList.add("is-win");
        resultEl.textContent = "Выигрыш: +" + data.total_win.toLocaleString("ru-RU");
        if (winBadgeEl) {
          const multSum = (data.winning_lines || []).reduce(function (acc, l) { return acc + (l.multiplier || 0); }, 0);
          winBadgeEl.textContent = "Линий: " + (data.winning_lines || []).length + (multSum ? " (×" + multSum + ")" : "");
        }

        (data.winning_lines || []).forEach(function (line) {
          (line.positions || []).forEach(function (pos) {
            const idx = pos[0] * 3 + pos[1];
            if (cells[idx]) cells[idx].classList.add("is-winning");
          });
        });
        drawPaylines(data.winning_lines);
        if (cabinetFrame) cabinetFrame.classList.add("is-win-flash");
        spawnParticles(isBig ? 34 : 18);
        if (window.CasSound) window.CasSound.playWin(isBig);
        if (isBig && window.CasToast) {
          window.CasToast.show("success", "Крупный занос! +" + data.total_win);
        }
      } else {
        resultEl.textContent = "Без выигрыша — попробуйте ещё!";
        if (window.CasSound) window.CasSound.playLose();
      }

      if (balanceEl) {
        if (window.CasAnimateNumber) {
          window.CasAnimateNumber(balanceEl, prevBalance, data.balance, 480);
        } else {
          balanceEl.textContent = data.balance;
        }
      }
    } catch (e) {
      clearInterval(tickTimer);
      cells.forEach(function (c) { stopCellWithSymbol(c, "?"); });
      resultEl.textContent = "Ошибка сети";
      if (window.CasToast) window.CasToast.show("error", "Ошибка сети при обращении к серверу");
    } finally {
      clearInterval(tickTimer);
      spinBtn.disabled = false;
    }
  });
});
