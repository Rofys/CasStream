document.addEventListener("DOMContentLoaded", function () {
  const balanceEl = document.getElementById("balance");
  const backdrop = document.getElementById("case-roulette-backdrop");
  const modalEl = backdrop ? backdrop.querySelector(".roulette-modal") : null;
  const viewport = document.getElementById("roulette-viewport");
  const track = document.getElementById("roulette-track");
  const caseTitleEl = document.getElementById("roulette-case-title");
  const statusLabelEl = document.getElementById("roulette-status-label");
  const resultBox = document.getElementById("roulette-result-box");
  const oddsPanel = document.getElementById("roulette-odds-panel");
  const oddsListEl = document.getElementById("roulette-odds-list");
  const winnerPanel = document.getElementById("roulette-winner-panel");
  const godraysEl = document.getElementById("roulette-godrays");
  const winIconEl = document.getElementById("roulette-win-icon");
  const winRarityEl = document.getElementById("roulette-win-rarity");
  const winTitleEl = document.getElementById("roulette-win-title");
  const winDescEl = document.getElementById("roulette-win-desc");
  const invLinkEl = document.getElementById("roulette-inv-link");
  const closeBtn = document.getElementById("roulette-close-btn");
  const okBtn = document.getElementById("roulette-ok-btn");
  const againBtn = document.getElementById("roulette-again-btn");
  const fastToggle = document.getElementById("fast-open-toggle");
  const casesStatsEl = document.getElementById("cases-session-stats");

  const FAST_OPEN_KEY = "casstream_fast_open";
  const CASES_STATS_KEY = "casstream_cases_stats_" + ((window.CASES_CONFIG && window.CASES_CONFIG.slug) || "default");
  const RARITY_RANK = { common: 1, rare: 2, epic: 3, legendary: 4 };
  let casesStats = { opened: 0, bestRarity: null, bestTitle: "" };
  try {
    const raw = sessionStorage.getItem(CASES_STATS_KEY);
    if (raw) casesStats = JSON.parse(raw) || casesStats;
  } catch (e) {}

  const RARITY_LABELS = {
    common: "Обычный",
    rare: "Редкий",
    epic: "Эпический",
    legendary: "Легендарный"
  };

  const RARITY_ICONS = {
    common: window.CASES_CONFIG.iconBase + "gift.svg",
    rare: window.CASES_CONFIG.iconBase + "gem.svg",
    epic: window.CASES_CONFIG.iconBase + "crown.svg",
    legendary: window.CASES_CONFIG.iconBase + "trophy.svg"
  };

  function getItemIconUrl(item) {
    if (item && item.item_type === "currency") {
      return window.CASES_CONFIG.iconBase + "coin.svg";
    }
    return RARITY_ICONS[(item && item.rarity) || "common"] || RARITY_ICONS.common;
  }

  function renderCasesStats() {
    if (!casesStatsEl) return;
    const bestLabel = casesStats.bestRarity ? (RARITY_LABELS[casesStats.bestRarity] || String(casesStats.bestRarity)) : "—";
    casesStatsEl.textContent = "";
    casesStatsEl.appendChild(document.createTextNode("Открыто: "));
    const openedStrong = document.createElement("strong");
    openedStrong.textContent = String(Number(casesStats.opened) || 0);
    casesStatsEl.appendChild(openedStrong);
    casesStatsEl.appendChild(document.createTextNode(" • Лучший: "));
    const bestStrong = document.createElement("strong");
    bestStrong.textContent = bestLabel;
    casesStatsEl.appendChild(bestStrong);
  }
  renderCasesStats();

  let isSpinning = false;
  const skipBtn = document.getElementById("roulette-skip-btn");
  const resultBalance = document.getElementById("roulette-balance");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const errorEl = document.getElementById("roulette-error");
  let requesting = false;
  let finishSpin = null;
  let activePrice;
  let balance = Number(balanceEl.textContent);
  let balanceVersion = 0;
  let refreshPending = false;

  function displayBalance(value) {
    if (!Number.isFinite(value)) return;
    balance = value;
    balanceEl.textContent = value;
    updateButtons();
    resultBalance.textContent = value + " " + window.CASES_CONFIG.currency;
    window.CasSyncSwitcherBalance?.(value);
  }

  async function refreshBalance() {
    if (requesting || isSpinning) {
      refreshPending = true;
      return;
    }
    refreshPending = false;
    const version = ++balanceVersion;
    try {
      const response = await fetch(window.CASES_CONFIG.balanceUrl, { cache: "no-store" });
      if (!response.ok) return;
      const data = await response.json();
      // A newer refresh or case opening supersedes this read.
      if (version === balanceVersion) displayBalance(data.balance);
    } catch {
      // Keep the last confirmed value until focus or connectivity returns.
    }
  }

  // Switching tabs can fire both focus and visibilitychange.
  let refreshTimer;
  function scheduleRefresh() {
    clearTimeout(refreshTimer);
    if (!document.hidden) refreshTimer = setTimeout(refreshBalance, 50);
  }
  document.addEventListener("visibilitychange", scheduleRefresh);
  window.addEventListener("focus", scheduleRefresh);
  window.addEventListener("online", refreshBalance);
  window.addEventListener("pageshow", event => {
    if (event.persisted) refreshBalance();
  });

  skipBtn.addEventListener("click", () => finishSpin?.());
  reducedMotion.addEventListener("change", () => {
    if (reducedMotion.matches) finishSpin?.();
  });
  backdrop.addEventListener("cancel", (event) => {
    event.preventDefault();
    if (isSpinning) finishSpin?.();
    else closeModal();
  });
  let activeCaseId = null;
  let activeCaseTitle = "";

  if (fastToggle) {
    try {
      fastToggle.checked = localStorage.getItem(FAST_OPEN_KEY) === "1";
    } catch (e) {}
    fastToggle.addEventListener("change", function () {
      if (window.CasSound) window.CasSound.playClick();
      try {
        localStorage.setItem(FAST_OPEN_KEY, fastToggle.checked ? "1" : "0");
      } catch (e) {}
    });
  }

  function isFastOpen() {
    return Boolean(fastToggle && fastToggle.checked);
  }

  function updateButtons() {
    function update(button, price) {
      const missing = price - balance;
      button.disabled = requesting || isSpinning || missing > 0;
      if (!button.hasAttribute("aria-busy")) {
        button.textContent = (missing > 0 ? "Не хватает " + missing : "Открыть за " + price)
          + " " + window.CASES_CONFIG.currency;
      }
    }
    document.querySelectorAll(".open-case-btn").forEach(btn => update(btn, Number(btn.dataset.price)));
    if (againBtn && activeCaseId) update(againBtn, activePrice);
  }

  updateButtons();
  // A Twitch top-up can arrive while this tab stays in the foreground.
  if (document.querySelector(".open-case-btn")) {
    setInterval(() => {
      if (!document.hidden && !requesting && !isSpinning && document.querySelector(".open-case-btn:disabled")) {
        refreshBalance();
      }
    }, 30000);
  }

  function closeModal() {
    if (isSpinning || requesting) return;
    backdrop.classList.remove("is-open");
    backdrop.close();
    document.getElementById("case-card-" + activeCaseId)?.querySelector(".open-case-btn")?.focus({ preventScroll: true });
  }

  if (closeBtn) closeBtn.addEventListener("click", closeModal);
  if (okBtn) okBtn.addEventListener("click", closeModal);
  if (backdrop) {
    backdrop.addEventListener("click", function (e) {
      if (e.target === backdrop) closeModal();
    });
  }

  function collectCasePool(caseId) {
    const card = document.getElementById("case-card-" + caseId);
    const pool = [];
    if (card) {
      card.querySelectorAll("[data-case-item-title]").forEach(function (el) {
        pool.push({
          title: el.dataset.caseItemTitle,
          rarity: el.dataset.caseItemRarity || "common",
          item_type: el.dataset.caseItemType || "prize",
          chance: Number(el.dataset.caseItemChance) || 0
        });
      });
    }
    return pool;
  }

  function pickWeightedRandom(pool, fallback) {
    if (!pool.length) return fallback;
    const total = pool.reduce(function (sum, it) { return sum + Math.max(0, it.chance); }, 0);
    let r = Math.random() * total;
    for (let i = 0; i < pool.length; i++) {
      r -= Math.max(0, pool[i].chance);
      if (r <= 0) return pool[i];
    }
    return pool[pool.length - 1];
  }

  function renderRouletteCard(item) {
    const rarity = item.rarity || "common";
    const card = document.createElement("div");
    card.className = "roulette-card rarity-" + rarity;

    const icon = document.createElement("img");
    icon.className = "roulette-card-icon";
    icon.src = getItemIconUrl(item);
    icon.alt = "";
    icon.draggable = false;

    const badge = document.createElement("span");
    badge.className = "badge rarity-pill-" + rarity;
    badge.textContent = RARITY_LABELS[rarity] || rarity;

    const title = document.createElement("div");
    title.className = "roulette-card-title";
    title.textContent = item.title || "Приз";

    card.appendChild(icon);
    card.appendChild(badge);
    card.appendChild(title);
    return card;
  }

  function showWinnerReveal(wonItem, newBalance) {
    isSpinning = false;
    skipBtn.hidden = true;
    closeBtn.hidden = false;
    viewport.style.display = "none";
    displayBalance(newBalance);
    if (refreshPending) refreshBalance();
    if (closeBtn) closeBtn.disabled = false;

    const rarity = wonItem.rarity || "common";
    if (statusLabelEl) statusLabelEl.textContent = "Награда получена!";
    if (winIconEl) {
      winIconEl.textContent = "";
      const winImg = document.createElement("img");
      winImg.src = getItemIconUrl(wonItem);
      winImg.alt = "";
      winImg.className = "roulette-win-art";
      winIconEl.appendChild(winImg);
    }
    if (godraysEl) {
      godraysEl.className = "roulette-godrays rays-" + rarity;
    }
    if (winRarityEl) {
      winRarityEl.className = "badge rarity-pill-" + rarity;
      winRarityEl.textContent = RARITY_LABELS[rarity] || rarity;
    }
    if (winTitleEl) winTitleEl.textContent = wonItem.title || "Предмет";
    if (winDescEl) {
      if (wonItem.item_type === "currency" && wonItem.currency_amount) {
        winDescEl.textContent = "Начислено на баланс: +" + wonItem.currency_amount + (wonItem.description ? " — " + wonItem.description : "");
      } else {
        winDescEl.textContent = wonItem.description || "Приз добавлен в ваш инвентарь. Активируйте его в Личном кабинете!";
      }
    }
    if (invLinkEl) {
      invLinkEl.style.display = wonItem.item_type === "currency" ? "none" : "inline-flex";
    }
    if (oddsPanel) oddsPanel.style.display = "none";
    if (winnerPanel) winnerPanel.classList.add("is-visible");
    if (resultBox) {
      resultBox.className = "roulette-result-box is-visible glow-" + rarity;
    }
    winTitleEl.focus({ preventScroll: true });
    modalEl.scrollTop = 0;
    if (!reducedMotion.matches && window.CasParticles) {
      window.CasParticles.celebrateRarity(rarity, winIconEl || resultBox);
    }
    if (window.CasSound) window.CasSound.playCaseReveal(rarity);

    casesStats.opened += 1;
    if (!casesStats.bestRarity || (RARITY_RANK[rarity] || 0) >= (RARITY_RANK[casesStats.bestRarity] || 0)) {
      casesStats.bestRarity = rarity;
      casesStats.bestTitle = wonItem.title || "";
    }
    try {
      sessionStorage.setItem(CASES_STATS_KEY, JSON.stringify(casesStats));
    } catch (e) {}
    renderCasesStats();
  }

  function renderOddsSummary(pool) {
    if (!oddsListEl) return;
    const sums = { common: 0, rare: 0, epic: 0, legendary: 0 };
    (pool || []).forEach(function (it) {
      const r = it.rarity || "common";
      if (sums[r] !== undefined) sums[r] += Number(it.chance) || 0;
    });
    oddsListEl.textContent = "";
    ["common", "rare", "epic", "legendary"].forEach(function (r) {
      if (sums[r] <= 0) return;
      const badge = document.createElement("span");
      badge.className = "badge rarity-pill-" + r;
      badge.textContent = (RARITY_LABELS[r] || r) + ": " + sums[r].toFixed(1) + "%";
      oddsListEl.appendChild(badge);
    });
  }

  function runRoulette(caseTitle, pool, wonItem, newBalance, fastMode) {
    if (!backdrop || !track || !viewport) return;

    isSpinning = true;
    if (closeBtn) closeBtn.disabled = true;
    if (againBtn) againBtn.disabled = true;
    if (caseTitleEl) caseTitleEl.textContent = caseTitle || "Открытие кейса";
    renderOddsSummary(pool);
    if (winnerPanel) winnerPanel.classList.remove("is-visible");
    if (oddsPanel) oddsPanel.style.display = "flex";
    if (resultBox) {
      resultBox.className = "roulette-result-box is-spinning";
    }

    const instant = fastMode || reducedMotion.matches;
    skipBtn.hidden = instant;
    closeBtn.hidden = !instant;
    viewport.style.display = instant ? "none" : "block";
    backdrop.classList.add("is-open");
    if (!backdrop.open) backdrop.showModal();
    modalEl.scrollTop = 0;
    if (instant) {
      showWinnerReveal(wonItem, newBalance);
      return;
    }

    skipBtn.focus();
    statusLabelEl.textContent = "Открываем кейс…";
    track.replaceChildren();
    const winIndex = 33;
    for (let i = 0; i < winIndex + 6; i++) {
      track.appendChild(renderRouletteCard(i === winIndex ? wonItem : pickWeightedRandom(pool, wonItem)));
    }

    // The track starts at 50% of the viewport, including after a resize.
    const winner = track.children[winIndex];
    const stride = winner.offsetLeft - track.children[winIndex - 1].offsetLeft;
    const target = winner.offsetLeft + winner.offsetWidth / 2;
    const start = target - stride * (winIndex - 5);
    const duration = 3650;
    let frame, landingTimer, lastIndex = 5, lastTick = 0;
    const marker = viewport.querySelector(".roulette-marker");
    const started = performance.now();

    finishSpin = () => {
      cancelAnimationFrame(frame);
      clearTimeout(landingTimer);
      finishSpin = null;
      showWinnerReveal(wonItem, newBalance);
    };

    function spin(now) {
      const t = Math.max(0, Math.min(1, (now - started) / duration));
      const progress = 1 - Math.pow(1 - t, 3.2);
      const position = start + (target - start) * progress;
      track.style.transform = "translate3d(" + (-position) + "px,0,0)";
      const index = winIndex - Math.round((target - position) / stride);
      if (index !== lastIndex) {
        lastIndex = index;
        if (t > .52 && !reducedMotion.matches && marker.animate) {
          marker.animate([{ scale: "1 1" }, { scale: "1.18 .94" }, { scale: "1 1" }],
            { duration: 110, easing: "ease-out" });
        }
        if (window.CasSound && now - lastTick > 48) {
          window.CasSound.playRouletteTick(t);
          lastTick = now;
        }
      }
      if (t < 1) {
        frame = requestAnimationFrame(spin);
      } else {
        winner.classList.add("is-winner-landed");
        landingTimer = setTimeout(finishSpin, 420);
      }
    }
    spin(started);
  }

  async function triggerOpenCase(caseId, caseTitle, price) {
    if (isSpinning || requesting || !caseId || price > balance) return;
    requesting = true;
    balanceVersion++;
    errorEl.textContent = "";
    const source = backdrop.open ? againBtn : document.getElementById("case-card-" + caseId).querySelector(".open-case-btn");
    source.textContent = "Открываем…";
    source.setAttribute("aria-busy", "true");
    activePrice = price;
    activeCaseId = caseId;
    activeCaseTitle = caseTitle || "Открытие кейса";
    updateButtons();
    if (window.CasSound) window.CasSound.playClick();

    try {
      const { res, data } = await window.postGameOperation(
        window.CASES_CONFIG.openUrlBase + caseId + "/open", { expected_price: price }
      );
      if (!res.ok) {
        const errMsg = data.error || "Не удалось открыть кейс";
        const isFunds = /недостаточно|средств/i.test(errMsg);
        displayBalance(data.balance);
        if (backdrop.open) {
          errorEl.textContent = errMsg;
        } else if (window.CasToast) {
          window.CasToast.show(
            isFunds ? "warning" : "error",
            errMsg,
            isFunds ? 6500 : 4200,
            isFunds && window.CASES_CONFIG && window.CASES_CONFIG.streamerUrl
              ? { label: "На страницу канала", href: window.CASES_CONFIG.streamerUrl }
              : null
          );
        }
        return;
      }
      const pool = collectCasePool(caseId);
      const item = data.item || { title: "Предмет", rarity: "common", item_type: "prize" };
      runRoulette(activeCaseTitle, pool, item, data.balance, isFastOpen());
    } catch (e) {
      const message = "Не удалось получить результат. Проверьте баланс и инвентарь.";
      if (backdrop.open) errorEl.textContent = message;
      else if (window.CasToast) window.CasToast.show("error", message);
    } finally {
      requesting = false;
      if (refreshPending && !isSpinning) refreshBalance();
      source.removeAttribute("aria-busy");
      updateButtons();
    }
  }

  document.querySelectorAll(".open-case-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      triggerOpenCase(btn.dataset.caseId, btn.dataset.caseTitle, Number(btn.dataset.price));
    });
  });

  if (againBtn) {
    againBtn.addEventListener("click", function () {
      if (activeCaseId) {
        triggerOpenCase(activeCaseId, activeCaseTitle, activePrice);
      }
    });
  }

});
