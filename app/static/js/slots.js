const slotsScriptUrl = document.currentScript.src;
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
  const SYMBOLS = ["🍒", "🍋", "🔔", "⭐", "7"];

  function symbolImage(name, label) {
    const src = new URL("../vendor/icons/casino/" + name + ".svg", slotsScriptUrl);
    return '<img class="slot-symbol-svg slot-symbol-img" src="' + src.href + '" alt="' + label + '" draggable="false">';
  }
  const SYMBOL_SVG = {
    "🍒": symbolImage("cherries", "🍒"),
    "🍋": symbolImage("lemon", "🍋"),
    "🔔": symbolImage("bell", "🔔"),
    "⭐": symbolImage("star", "⭐"),
    "7": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" role="img" aria-label="7"><path d="M8 9H56V22Q40 38 38 57H17Q21 39 36 25H8Z" fill="#9d1839" stroke="#f59b27" stroke-width="4" stroke-linejoin="round"/><path d="M8 6H56V18Q39 34 36 52H17Q22 34 36 21H8Z" fill="#ff314b" stroke="#ffe985" stroke-width="3" stroke-linejoin="round"/><path d="M13 16V11H48M24 46L32 32" stroke="#ffac94" stroke-width="3" stroke-linecap="round"/></svg>',
    "?": '<svg class="slot-symbol-svg" viewBox="0 0 64 64" fill="none"><rect x="10" y="10" width="44" height="44" rx="4" fill="#0d1017" stroke="#373c4d" stroke-width="2" stroke-dasharray="4 4"/><path d="M26 25C26 21.7 28.7 19 32 19C35.3 19 38 21.7 38 25C38 28 35.5 29.5 33.5 31C32.4 31.8 32 32.8 32 35" stroke="#eab308" stroke-width="3.2" stroke-linecap="square"/><rect x="30" y="40" width="4" height="4" fill="#eab308"/></svg>'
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
    const map = (preview || machineCard).classList.contains("skin-retro") ? RETRO_SYMBOL_SVG : SYMBOL_SVG;
    return map[sym] || ('<span style="font-size:32px">' + escapeHtml(sym) + "</span>");
  }

  const preview = document.getElementById("slot-preview");
  if (preview) {
    const selector = document.getElementById("slots-skin-select");
    const picker = document.getElementById("accent-color-picker");
    function refreshSkin() {
      preview.className = "slot-machine-card skin-" + selector.value;
      preview.style.setProperty("--channel-accent", picker.value);
      document.getElementById("slot-preview-name").textContent = selector.selectedOptions[0].textContent;
      preview.querySelectorAll(".slot-cell").forEach((cell, i) => {
        cell.innerHTML = getSymbolHtml(["🍒", "7", "⭐"][i]);
      });
    }
    selector.addEventListener("change", refreshSkin);
    picker.addEventListener("input", refreshSkin);
    refreshSkin();
  }
  if (!spinBtn || !gridEl) return;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const controls = machineCard.querySelectorAll(".slot-controls input, .chip-btn");
  let round = 0;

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
      if (savedBet >= Number(betInput.min) && savedBet <= Number(betInput.max)) betInput.value = String(savedBet);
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
    if (reduced.matches) return;
    const reel = reelCols[colIdx];
    // Skip the overlay if cached or overridden styles cannot clip it.
    const style = getComputedStyle(reel.colEl);
    if (style.position !== "absolute" || style.overflowY !== "hidden") return;
    reel.stripEl.style.animation = "";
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
    reel.colEl.classList.remove("is-active");
    reel.stripEl.textContent = "";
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

  async function animateColumn(index, symbols, turbo) {
    const { stripEl, colEl } = reelCols[index];
    if (!reduced.matches && colEl.classList.contains("is-active") && stripEl.animate) {
      // Preserve the phase of the moving strip when inserting the confirmed symbols.
      const offset = new DOMMatrixReadOnly(getComputedStyle(stripEl).transform).m42;
      const pitch = stripEl.children[1].offsetTop - stripEl.children[0].offsetTop;
      stripEl.style.animation = "none";
      stripEl.insertAdjacentHTML("afterbegin", symbols.map(sym =>
        '<div class="slot-symbol-wrap">' + getSymbolHtml(sym) + '</div>').join(""));
      const animation = stripEl.animate([
        { transform: "translateY(" + (offset - 3 * pitch) + "px)", easing: "cubic-bezier(.15,.55,.3,1)" },
        { transform: "translateY(5px)", offset: .89 },
        { transform: "translateY(0)" }
      ], { duration: turbo ? 135 : 460 });
      // Background tabs can suspend the animation timeline.
      await Promise.race([animation.finished.catch(() => {}), sleep(turbo ? 200 : 550)]);
      animation.cancel();
    }
  }

  async function settleColumn(index, symbols, turbo) {
    try {
      await animateColumn(index, symbols, turbo);
    } catch (error) {
      console.warn("Slot animation skipped", error);
    }
    stopColumnWithSymbols(index, symbols);
    if (window.CasSound) window.CasSound.playReelStop(index);
  }

  function clearEffects() {
    gridEl.querySelectorAll(".slot-cell").forEach(function (c) {
      c.classList.remove("is-winning", "is-landing");
    });
    if (cabinetFrame) cabinetFrame.classList.remove("is-win-flash");
    if (machineCard) machineCard.classList.remove("is-shake");
    if (megaBannerEl) megaBannerEl.classList.remove("is-visible");
    if (paylineSvg) paylineSvg.replaceChildren();
    document.querySelectorAll(".slots-room .is-paid").forEach(el => el.classList.remove("is-paid"));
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
      poly.setAttribute("stroke-width", "3");
      poly.setAttribute("vector-effect", "non-scaling-stroke");
      poly.setAttribute("pathLength", "1");
      poly.style.animationDelay = (idx * 110) + "ms";
      const key = wl.positions.map(([r, c]) => r * 3 + c).join(",");
      document.querySelectorAll(".line-examples [data-line], #slot-paytable [data-symbol]").forEach(el => {
        if (el.dataset.line === key || el.dataset.symbol === wl.symbol) {
          el.classList.add("is-paid");
          el.style.setProperty("--line", colors[idx % colors.length]);
        }
      });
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
  initCells.forEach(function (cell, index) {
    setCellSymbol(cell, ["🍒","🔔","🍋","⭐","7","🍒","🍋","⭐","🔔"][index]);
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
      betInput.value = Math.min(Number(betInput.max), Math.max(Number(betInput.min), Math.round(cur * mult)));
      saveSlotsBet();
    });
  });

  spinBtn.addEventListener("click", async function () {
    const bet = Number(betInput.value);
    if (!Number.isSafeInteger(bet) || bet <= 0 || !betInput.reportValidity()) {
      if (window.CasToast) window.CasToast.show("error", "Введите корректную ставку");
      return;
    }
    saveSlotsBet();

    const currentRound = ++round;
    const turbo = isTurbo();
    controls.forEach(el => el.disabled = true);
    spinBtn.disabled = true;
    spinBtn.textContent = "Вращение…";
    clearEffects();
    resultEl.classList.remove("is-win");
    resultEl.textContent = "Барабаны вращаются...";

    const cells = Array.from(gridEl.querySelectorAll(".slot-cell"));
    for (let col = 0; col < 3; col++) {
      startColumnSpin(col);
    }
    const tickTimer = reduced.matches ? null : setInterval(function () {
      if (window.CasSound) window.CasSound.playSpinTick();
    }, 110);

    let confirmed = false;
    try {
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

      confirmed = true;
      if (balanceEl) balanceEl.textContent = data.balance;
      if (window.CasSyncSwitcherBalance) window.CasSyncSwitcherBalance(data.balance);

      sessionStats.spins += 1;
      sessionStats.net += (Number(data.total_win) || 0) - bet;
      try {
        sessionStorage.setItem(STATS_KEY, JSON.stringify(sessionStats));
      } catch (e) {}
      renderSessionStats();

      await Promise.all([0, 1, 2].map(async col => {
        if (!reduced.matches) await sleep(turbo ? 55 + col * 65 : 330 + col * 320);
        await settleColumn(col, data.grid.map(row => row[col]), turbo);
      }));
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
        if (!reduced.matches) spawnParticles(isBig ? 36 : 18);

        if (!reduced.matches && window.CasParticles) {
          winCells.forEach(function (cellEl, idx) {
            setTimeout(function () {
              if (round !== currentRound || reduced.matches) return;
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
            megaBannerEl.textContent = "Выплата +" + data.total_win.toLocaleString("ru-RU");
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
        resultEl.textContent = "Нет выигрышных линий";
        if (window.CasSound) window.CasSound.playLose();
      }

    } catch (e) {
      console.error("Slot spin failed", e);
      if (!confirmed) {
        for (let col = 0; col < 3; col++) stopColumnWithSymbols(col, ["?", "?", "?"]);
      }
      resultEl.textContent = confirmed
        ? "Спин завершён. Не удалось показать результат."
        : "Нет подтверждения спина. Проверьте баланс перед новой ставкой.";
      if (window.CasToast) window.CasToast.show("error", resultEl.textContent);
    } finally {
      clearInterval(tickTimer);
      reelCols.forEach(({ colEl, stripEl }) => {
        colEl.classList.remove("is-active");
        stripEl.textContent = "";
      });
      cells.forEach(cell => cell.classList.remove("is-col-hidden"));
      controls.forEach(el => el.disabled = false);
      spinBtn.textContent = "Крутить";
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
