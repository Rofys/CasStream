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
    common: "/static/vendor/icons/casino/gift.svg",
    rare: "/static/vendor/icons/casino/gem.svg",
    epic: "/static/vendor/icons/casino/crown.svg",
    legendary: "/static/vendor/icons/casino/trophy.svg"
  };

  function getItemIconUrl(item) {
    if (item && item.item_type === "currency") {
      return "/static/vendor/icons/casino/coin.svg";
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
  let tickTimer = null;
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

  function parseBalance() {
    if (!balanceEl) return 0;
    return parseInt(String(balanceEl.textContent || "0").replace(/\s+/g, ""), 10) || 0;
  }

  function setButtonsDisabled(disabled) {
    document.querySelectorAll(".open-case-btn").forEach(function (b) {
      b.disabled = disabled;
    });
    if (againBtn) againBtn.disabled = disabled;
  }

  function closeModal() {
    if (isSpinning) return;
    if (backdrop) backdrop.classList.remove("is-open");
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
          chance: parseFloat(el.dataset.caseItemChance || "10") || 10
        });
      });
    }
    return pool;
  }

  function pickWeightedRandom(pool, fallback) {
    if (!pool.length) return fallback;
    const total = pool.reduce(function (sum, it) { return sum + Math.max(1, it.chance); }, 0);
    let r = Math.random() * total;
    for (let i = 0; i < pool.length; i++) {
      r -= Math.max(1, pool[i].chance);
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
    if (tickTimer) cancelAnimationFrame(tickTimer);
    if (closeBtn) closeBtn.disabled = false;
    setButtonsDisabled(false);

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
    if (modalEl && (rarity === "epic" || rarity === "legendary")) {
      modalEl.classList.remove("is-shake");
      void modalEl.offsetWidth;
      modalEl.classList.add("is-shake");
    }

    if (window.CasParticles) {
      window.CasParticles.celebrateRarity(rarity, winIconEl || resultBox);
    }
    if (window.CasSound) window.CasSound.playCaseReveal(rarity);
    if (window.CasToast) {
      window.CasToast.show("success", "Выпало: " + (wonItem.title || "предмет"));
    }
    if (balanceEl && newBalance !== undefined) {
      const prevBal = parseBalance();
      if (window.CasAnimateNumber) {
        window.CasAnimateNumber(balanceEl, prevBal, newBalance, 450);
      } else {
        balanceEl.textContent = newBalance;
      }
      if (window.CasSyncSwitcherBalance) window.CasSyncSwitcherBalance(newBalance);
    }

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

    if (fastMode) {
      if (viewport) viewport.style.display = "none";
      if (statusLabelEl) statusLabelEl.textContent = "Быстрое открытие...";
      backdrop.classList.add("is-open");
      setTimeout(function () {
        showWinnerReveal(wonItem, newBalance);
      }, 180);
      return;
    }

    if (viewport) viewport.style.display = "block";
    if (statusLabelEl) statusLabelEl.textContent = "Крутим ленту наград...";

    const totalCards = 52;
    const winIndex = 41;
    track.style.transition = "none";
    track.style.transform = "translate3d(0, 0, 0)";
    track.innerHTML = "";

    for (let i = 0; i < totalCards; i++) {
      const entry = (i === winIndex) ? wonItem : pickWeightedRandom(pool, wonItem);
      const node = renderRouletteCard(entry);
      if (i === winIndex) node.dataset.winnerCard = "1";
      track.appendChild(node);
    }

    backdrop.classList.add("is-open");

    // Card width (140) + gap (10) = 150px
    const stepPx = 150;
    const cardCenter = winIndex * stepPx + 70;
    const viewportCenter = viewport.clientWidth / 2;
    const jitter = (Math.random() - 0.5) * 44;
    const targetX = -(cardCenter - viewportCenter + jitter);

    const spinDurationMs = 3800;
    const startTime = performance.now();
    let lastTickStep = 0;

    function scheduleTick() {
      if (!isSpinning) return;
      const elapsed = performance.now() - startTime;
      const t = Math.min(1, elapsed / spinDurationMs);
      if (window.CasSound && t < 0.96) {
        const expectedDelay = 55 + Math.pow(t, 2.3) * 280;
        if (elapsed - lastTickStep >= expectedDelay) {
          lastTickStep = elapsed;
          window.CasSound.playRouletteTick(t);
        }
      }
      if (t < 1) {
        tickTimer = requestAnimationFrame(scheduleTick);
      }
    }

    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        track.style.transition = "transform " + (spinDurationMs / 1000) + "s cubic-bezier(0.06, 0.9, 0.14, 1)";
        track.style.transform = "translate3d(" + targetX + "px, 0, 0)";
        tickTimer = requestAnimationFrame(scheduleTick);
      });
    });

    setTimeout(function () {
      const winNode = track.querySelector('[data-winner-card="1"]');
      if (winNode) winNode.classList.add("is-winner-landed");
      showWinnerReveal(wonItem, newBalance);
    }, spinDurationMs + 90);
  }

  let activePrice;
  async function triggerOpenCase(caseId, caseTitle, price) {
    if (isSpinning || !caseId) return;
    activePrice = price;
    activeCaseId = caseId;
    activeCaseTitle = caseTitle || "Открытие кейса";
    setButtonsDisabled(true);
    if (window.CasSound) window.CasSound.playClick();

    try {
      const { res, data } = await window.postGameOperation(
        window.CASES_CONFIG.openUrlBase + caseId + "/open", { expected_price: price }
      );
      if (!res.ok) {
        setButtonsDisabled(false);
        const errMsg = data.error || "Не удалось открыть кейс";
        const isFunds = /недостаточно|средств/i.test(errMsg);
        if (window.CasToast) {
          window.CasToast.show(
            isFunds ? "warning" : "error",
            errMsg,
            isFunds ? 6500 : 4200,
            isFunds && window.CASES_CONFIG && window.CASES_CONFIG.streamerUrl
              ? { label: "На страницу канала (баллы / DEV)", href: window.CASES_CONFIG.streamerUrl }
              : null
          );
        }
        return;
      }
      const pool = collectCasePool(caseId);
      const item = data.item || { title: "Предмет", rarity: "common", item_type: "prize" };
      runRoulette(activeCaseTitle, pool, item, data.balance, isFastOpen());
    } catch (e) {
      setButtonsDisabled(false);
      if (window.CasToast) window.CasToast.show("error", "Ошибка сети");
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

  document.addEventListener("keydown", function (e) {
    if (!backdrop || !backdrop.classList.contains("is-open") || isSpinning) return;
    if (e.code === "Escape") {
      closeModal();
    } else if ((e.code === "Space" || e.code === "Enter") && againBtn && !againBtn.disabled) {
      const tag = (document.activeElement && document.activeElement.tagName || "").toUpperCase();
      if (["INPUT", "TEXTAREA", "SELECT", "A"].includes(tag)) return;
      e.preventDefault();
      againBtn.click();
    }
  });
});
