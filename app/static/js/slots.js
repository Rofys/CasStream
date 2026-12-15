document.addEventListener("DOMContentLoaded", function () {
  const spinBtn = document.getElementById("spin-btn");
  const betInput = document.getElementById("bet");
  const gridEl = document.getElementById("slot-grid");
  const resultEl = document.getElementById("result");
  const balanceEl = document.getElementById("balance");
  const cabinetFrame = document.getElementById("slot-cabinet-frame");
  const machineCard = document.getElementById("slot-machine-card");
  const paylineSvg = document.getElementById("slot-payline-svg");
  const particlesEl = document.getElementById("slot-particles");
  const winBadgeEl = document.getElementById("slot-win-badge");
  const megaBannerEl = document.getElementById("slot-mega-banner");
  const turboToggle = document.getElementById("slots-turbo-toggle");
  const statsEl = document.getElementById("slots-session-stats");
  if (!spinBtn || !gridEl) return;

  const STATS_KEY = "casstream_slots_stats_" + ((window.SLOTS_CONFIG && window.SLOTS_CONFIG.slug) || "default");
  let sessionStats = { spins: 0, net: 0 };
  try {
    const rawStats = sessionStorage.getItem(STATS_KEY);
    if (rawStats) sessionStats = JSON.parse(rawStats) || sessionStats;
  } catch (e) {}

  function renderSessionStats() {
    if (!statsEl) return;
    const spins = Number(sessionStats.spins) || 0;
    const net = Number(sessionStats.net) || 0;
    const cls = net > 0 ? "session-net-pos" : (net < 0 ? "session-net-neg" : "");
    const sign = net > 0 ? "+" : "";
    statsEl.textContent = "";
    statsEl.appendChild(document.createTextNode("Спинов: "));
    const spinsStrong = document.createElement("strong");
    spinsStrong.textContent = String(spins);
    statsEl.appendChild(spinsStrong);
    statsEl.appendChild(document.createTextNode(" • Итог: "));
    const netSpan = document.createElement("span");
    if (cls) netSpan.className = cls;
    netSpan.textContent = sign + String(net);
    statsEl.appendChild(netSpan);
  }
  renderSessionStats();

  const TURBO_KEY = "casstream_slots_turbo";
  const SLOTS_BET_KEY = "casstream_slots_bet_" + ((window.SLOTS_CONFIG && window.SLOTS_CONFIG.slug) || "default");
  if (betInput) {
    try {
      const savedBet = parseInt(sessionStorage.getItem(SLOTS_BET_KEY) || "", 10);
      if (savedBet > 0) betInput.value = String(savedBet);
    } catch (e) {}
  }
  function saveSlotsBet() {
    if (!betInput) return;
    const v = parseInt(betInput.value, 10);
    if (v > 0) {
      try { sessionStorage.setItem(SLOTS_BET_KEY, String(v)); } catch (e) {}
    }
  }
  if (betInput) betInput.addEventListener("change", saveSlotsBet);
  if (turboToggle) {
    try {
      turboToggle.checked = localStorage.getItem(TURBO_KEY) === "1";
    } catch (e) {}
    turboToggle.addEventListener("change", function () {
      if (window.CasSound) window.CasSound.playClick();
      try {
        localStorage.setItem(TURBO_KEY, turboToggle.checked ? "1" : "0");
      } catch (e) {}
    });
  }

  function isTurbo() {
    return Boolean(turboToggle && turboToggle.checked);
  }

  const isRetroSkin = machineCard && machineCard.classList.contains("skin-retro");
  const SYMBOLS = ["🍒", "🍋", "🔔", "⭐", "7"];

  const SYMBOL_SVG = {
    "🍒": '<img class="slot-symbol-svg slot-symbol-img" src="/static/vendor/icons/casino/cherries.svg" alt="🍒" draggable="false">',
    "🍋": '<img class="slot-symbol-svg slot-symbol-img" src="/static/vendor/icons/casino/lemon.svg" alt="🍋" draggable="false">',
    "🔔": '<img class="slot-symbol-svg slot-symbol-img" src="/static/vendor/icons/casino/bell.svg" alt="🔔" draggable="false">',
    "⭐": '<img class="slot-symbol-svg slot-symbol-img" src="/static/vendor/icons/casino/star.svg" alt="⭐" draggable="false">',
    "7": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><rect x="9" y="9" width="46" height="46" rx="11" fill="#1b1430" stroke="#c084fc" stroke-width="2.5"/><path d="M21 20H43L28 47" stroke="url(#seven-g)" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/><defs><linearGradient id="seven-g" x1="20" y1="18" x2="44" y2="48" gradientUnits="userSpaceOnUse"><stop stop-color="#f472b6"/><stop offset="0.5" stop-color="#c084fc"/><stop offset="1" stop-color="#fbbf24"/></linearGradient></defs></svg>',
    "?": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><circle cx="32" cy="32" r="22" stroke="#3e3e48" stroke-width="2.5" stroke-dasharray="5 5"/><path d="M26 25C26 21.7 28.7 19 32 19C35.3 19 38 21.7 38 25C38 28 35.5 29.5 33.5 31C32.4 31.8 32 32.8 32 35" stroke="#9146ff" stroke-width="3.2" stroke-linecap="round"/><circle cx="32" cy="42" r="2.2" fill="#a970ff"/></svg>'
  };

  const RETRO_SYMBOL_SVG = {
    "🍒": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M21 35C22 23 29 14 39 10C37 19 39 27 44 35" stroke="#0d0c18" stroke-width="4" stroke-linecap="round"/><path d="M21 35C22 23 29 14 39 10C37 19 39 27 44 35" stroke="#5346a8" stroke-width="2" stroke-linecap="round"/><path d="M39 10L48 13L43 19Z" fill="#5346a8" stroke="#0d0c18" stroke-width="2.4" stroke-linejoin="round"/><circle cx="20" cy="44" r="10.5" fill="#3a2f7a" stroke="#0d0c18" stroke-width="3.4"/><circle cx="44" cy="44" r="10.5" fill="#3a2f7a" stroke="#0d0c18" stroke-width="3.4"/><path d="M15 41C16 38 18 37 21 37" stroke="#e9e4d7" stroke-width="2.4" stroke-linecap="round"/><path d="M39 41C40 38 42 37 45 37" stroke="#e9e4d7" stroke-width="2.4" stroke-linecap="round"/></svg>',
    "🍋": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M14 43C10 33 17 18 31 14C42 11 51 16 51 25C51 37 39 49 25 49C19 49 16 46 14 43Z" fill="#4f439e" stroke="#0d0c18" stroke-width="3.5"/><path d="M22 24C28 20 35 19 41 21" stroke="#e9e4d7" stroke-width="2.6" stroke-linecap="round"/><rect x="14" y="45" width="36" height="9" rx="2" fill="#0d0c18"/><text x="32" y="52" text-anchor="middle" fill="#e9e4d7" font-size="7.5" font-weight="900" font-family="serif" letter-spacing="1.5">BAR</text></svg>',
    "🔔": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M32 10C22 10 17 18 17 29V39L12 46H52L47 39V29C47 18 42 10 32 10Z" fill="#483d92" stroke="#0d0c18" stroke-width="3.5" stroke-linejoin="round"/><path d="M25 22C25 18 27.5 15.5 31 15" stroke="#e9e4d7" stroke-width="2.4" stroke-linecap="round"/><path d="M26 47C26 51 28.7 53.5 32 53.5C35.3 53.5 38 51 38 47" stroke="#0d0c18" stroke-width="3.5" stroke-linecap="round"/></svg>',
    "⭐": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M34 10L40.5 23L55 25L44.5 35L47 49.5L34 42.5L21 49.5L23.5 35L13 25L27.5 23L34 10Z" fill="#0d0c18"/><path d="M31 8L37.5 21L52 23L41.5 33L44 47.5L31 40.5L18 47.5L20.5 33L10 23L24.5 21L31 8Z" fill="#5346a8" stroke="#0d0c18" stroke-width="3" stroke-linejoin="round"/></svg>',
    "7": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><path d="M18 15H49L32 52H22L38 23H18V15Z" fill="#0d0c18"/><path d="M15 12H46L29 49H19L35 20H15V12Z" fill="#4b3fa0" stroke="#0d0c18" stroke-width="3" stroke-linejoin="round"/></svg>',
    "?": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><rect x="12" y="12" width="40" height="40" rx="6" fill="#dcd6c8" stroke="#0d0c18" stroke-width="3"/><text x="32" y="42" text-anchor="middle" fill="#2c255e" font-size="30" font-weight="900" font-family="serif">7</text></svg>'
  };

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function getSymbolHtml(sym) {
    const map = isRetroSkin ? RETRO_SYMBOL_SVG : SYMBOL_SVG;
    return map[sym] || ('<span style="font-size:32px">' + escapeHtml(sym) + "</span>");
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

  // Create 3 full-height column reel overlays for unified column spinning
  const reelCols = [0, 1, 2].map(function (colIdx) {
    const colEl = document.createElement("div");
    colEl.className = "slot-reel-col";
    colEl.dataset.col = String(colIdx);
    const stripEl = document.createElement("div");
    stripEl.className = "slot-reel-col-strip";
    colEl.appendChild(stripEl);
    gridEl.appendChild(colEl);
    return { colEl: colEl, stripEl: stripEl };
  });

  function startColumnSpin(colIdx) {
    const reel = reelCols[colIdx];
    if (!reel) return;
    const baseItems = [];
    for (let i = 0; i < 6; i++) {
      const sym = SYMBOLS[Math.floor(Math.random() * SYMBOLS.length)];
      baseItems.push('<div class="slot-symbol-wrap">' + getSymbolHtml(sym) + "</div>");
    }
    // Duplicate 6 items for seamless 50% -> 0% loop
    reel.stripEl.innerHTML = baseItems.join("") + baseItems.join("");
    reel.stripEl.style.animationDelay = (-colIdx * 0.08) + "s";
    reel.colEl.classList.add("is-active");
    const cells = gridEl.querySelectorAll(".slot-cell");
    for (let row = 0; row < 3; row++) {
      const cell = cells[row * 3 + colIdx];
      if (cell) {
        cell.classList.remove("is-landing", "is-winning", "is-spinning");
        cell.classList.add("is-col-hidden");
      }
    }
  }

  function stopColumnWithSymbols(colIdx, colSymbols) {
    const reel = reelCols[colIdx];
    if (reel) reel.colEl.classList.remove("is-active");
    const cells = gridEl.querySelectorAll(".slot-cell");
    for (let row = 0; row < 3; row++) {
      const cell = cells[row * 3 + colIdx];
      if (cell) {
        cell.classList.remove("is-col-hidden", "is-spinning");
        setCellSymbol(cell, colSymbols[row]);
        void cell.offsetWidth;
        cell.classList.add("is-landing");
      }
    }
  }

  function stopCellWithSymbol(cell, sym) {
    const strip = cell.querySelector(".slot-reel-strip");
    if (strip) strip.style.animationDelay = "";
    cell.classList.remove("is-spinning", "is-col-hidden");
    setCellSymbol(cell, sym);
    void cell.offsetWidth;
    cell.classList.add("is-landing");
  }

  function clearEffects() {
    gridEl.querySelectorAll(".slot-cell").forEach(function (c) {
      c.classList.remove("is-winning", "is-landing");
    });
    if (cabinetFrame) cabinetFrame.classList.remove("is-win-flash");
    if (machineCard) machineCard.classList.remove("is-shake");
    if (megaBannerEl) megaBannerEl.classList.remove("is-visible");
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
      saveSlotsBet();
    });
  });
  document.querySelectorAll("[data-bet-mult]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (window.CasSound) window.CasSound.playClick();
      const cur = parseInt(betInput.value, 10) || 10;
      const mult = parseFloat(btn.dataset.betMult) || 1;
      betInput.value = Math.max(1, Math.round(cur * mult));
      saveSlotsBet();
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
    saveSlotsBet();

    spinBtn.disabled = true;
    clearEffects();
    resultEl.classList.remove("is-win");
    resultEl.textContent = "Барабаны вращаются...";

    const cells = Array.from(gridEl.querySelectorAll(".slot-cell"));
    for (let col = 0; col < 3; col++) {
      startColumnSpin(col);
    }
    const tickTimer = setInterval(function () {
      if (window.CasSound) window.CasSound.playSpinTick();
    }, 110);

    try {
      const prevBalance = parseNumericText(balanceEl);
      const { res, data } = await window.postGameOperation(
        window.SLOTS_CONFIG.spinUrl, { bet }
      );
      if (!res.ok) {
        clearInterval(tickTimer);
        for (let col = 0; col < 3; col++) {
          stopColumnWithSymbols(col, ["?", "?", "?"]);
        }
        const errMsg = data.error || "Ошибка";
        resultEl.textContent = errMsg;
        const isFunds = /недостаточно|средств/i.test(errMsg);
        if (window.CasToast) {
          window.CasToast.show(
            isFunds ? "warning" : "error",
            errMsg,
            isFunds ? 6500 : 4200,
            isFunds && window.SLOTS_CONFIG && window.SLOTS_CONFIG.streamerUrl
              ? { label: "На страницу канала (баллы / DEV)", href: window.SLOTS_CONFIG.streamerUrl }
              : null
          );
        }
        return;
      }

      // Staggered reel stops column by column
      const turbo = isTurbo();
      await sleep(turbo ? 80 : 240);
      for (let col = 0; col < 3; col++) {
        stopColumnWithSymbols(col, [data.grid[0][col], data.grid[1][col], data.grid[2][col]]);
        if (window.CasSound) window.CasSound.playReelStop(col);
        await sleep(turbo ? 65 : 200);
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

        const winCells = [];
        (data.winning_lines || []).forEach(function (line) {
          (line.positions || []).forEach(function (pos) {
            const idx = pos[0] * 3 + pos[1];
            if (cells[idx]) {
              cells[idx].classList.add("is-winning");
              if (winCells.indexOf(cells[idx]) === -1) winCells.push(cells[idx]);
            }
          });
        });
        drawPaylines(data.winning_lines);
        if (cabinetFrame) cabinetFrame.classList.add("is-win-flash");
        spawnParticles(isBig ? 36 : 18);

        if (window.CasParticles) {
          winCells.forEach(function (cellEl, idx) {
            setTimeout(function () {
              window.CasParticles.burstElement(cellEl, {
                palette: isBig ? "legendary" : "win",
                count: isBig ? 24 : 14,
                speed: isBig ? 9.5 : 7,
                lift: 2
              });
            }, idx * 40);
          });
          if (isBig) {
            window.CasParticles.celebrateRarity("legendary", cabinetFrame);
          }
        }

        if (isBig) {
          if (megaBannerEl) {
            megaBannerEl.textContent = "MEGA WIN! +" + data.total_win.toLocaleString("ru-RU");
            megaBannerEl.classList.add("is-visible");
          }
          if (machineCard) {
            machineCard.classList.remove("is-shake");
            void machineCard.offsetWidth;
            machineCard.classList.add("is-shake");
          }
        }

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
      if (window.CasSyncSwitcherBalance) window.CasSyncSwitcherBalance(data.balance);

      sessionStats.spins += 1;
      sessionStats.net += (Number(data.total_win) || 0) - bet;
      try {
        sessionStorage.setItem(STATS_KEY, JSON.stringify(sessionStats));
      } catch (e) {}
      renderSessionStats();
    } catch (e) {
      clearInterval(tickTimer);
      for (let col = 0; col < 3; col++) {
        stopColumnWithSymbols(col, ["?", "?", "?"]);
      }
      resultEl.textContent = "Ошибка сети";
      if (window.CasToast) window.CasToast.show("error", "Ошибка сети при обращении к серверу");
    } finally {
      clearInterval(tickTimer);
      spinBtn.disabled = false;
    }
  });

  document.addEventListener("keydown", function (e) {
    if (e.code !== "Space" || e.repeat) return;
    const tag = (document.activeElement && document.activeElement.tagName || "").toUpperCase();
    if (["INPUT", "TEXTAREA", "SELECT", "BUTTON", "A"].includes(tag)) return;
    e.preventDefault();
    if (!spinBtn.disabled) spinBtn.click();
  });
});
