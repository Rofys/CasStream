document.addEventListener("DOMContentLoaded", function () {
  const balanceEl = document.getElementById("balance");
  const backdrop = document.getElementById("case-roulette-backdrop");
  const viewport = document.getElementById("roulette-viewport");
  const track = document.getElementById("roulette-track");
  const caseTitleEl = document.getElementById("roulette-case-title");
  const statusLabelEl = document.getElementById("roulette-status-label");
  const resultBox = document.getElementById("roulette-result-box");
  const winRarityEl = document.getElementById("roulette-win-rarity");
  const winTitleEl = document.getElementById("roulette-win-title");
  const winDescEl = document.getElementById("roulette-win-desc");
  const invLinkEl = document.getElementById("roulette-inv-link");
  const closeBtn = document.getElementById("roulette-close-btn");
  const okBtn = document.getElementById("roulette-ok-btn");

  const RARITY_LABELS = {
    common: "Обычный",
    rare: "Редкий",
    epic: "Эпический",
    legendary: "Легендарный"
  };

  let isSpinning = false;
  let tickTimer = null;

  function parseBalance() {
    if (!balanceEl) return 0;
    return parseInt(String(balanceEl.textContent || "0").replace(/\s+/g, ""), 10) || 0;
  }

  function setButtonsDisabled(disabled) {
    document.querySelectorAll(".open-case-btn").forEach(function (b) {
      b.disabled = disabled;
    });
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

    const badge = document.createElement("span");
    badge.className = "badge rarity-pill-" + rarity;
    badge.textContent = RARITY_LABELS[rarity] || rarity;

    const title = document.createElement("div");
    title.className = "roulette-card-title";
    title.textContent = item.title || "Приз";

    card.appendChild(badge);
    card.appendChild(title);
    return card;
  }

  function runRoulette(caseTitle, pool, wonItem, newBalance) {
    if (!backdrop || !track || !viewport) return;

    isSpinning = true;
    if (closeBtn) closeBtn.disabled = true;
    if (caseTitleEl) caseTitleEl.textContent = caseTitle || "Открытие кейса";
    if (statusLabelEl) statusLabelEl.textContent = "Крутим ленту наград...";
    if (resultBox) {
      resultBox.className = "roulette-result-box";
    }

    const totalCards = 48;
    const winIndex = 38;
    track.style.transition = "none";
    track.style.transform = "translate3d(0, 0, 0)";
    track.innerHTML = "";

    for (let i = 0; i < totalCards; i++) {
      const entry = (i === winIndex) ? wonItem : pickWeightedRandom(pool, wonItem);
      track.appendChild(renderRouletteCard(entry));
    }

    backdrop.classList.add("is-open");

    // Card width (140) + gap (10) = 150px
    const stepPx = 150;
    const cardCenter = winIndex * stepPx + 70;
    const viewportCenter = viewport.clientWidth / 2;
    const jitter = (Math.random() - 0.5) * 44;
    const targetX = -(cardCenter - viewportCenter + jitter);

    const spinDurationMs = 3600;
    const startTime = performance.now();
    let lastTickStep = 0;

    function scheduleTick() {
      if (!isSpinning) return;
      const elapsed = performance.now() - startTime;
      const t = Math.min(1, elapsed / spinDurationMs);
      if (window.CasSound && t < 0.96) {
        const expectedDelay = 60 + Math.pow(t, 2.2) * 260;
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
        track.style.transition = "transform " + (spinDurationMs / 1000) + "s cubic-bezier(0.08, 0.88, 0.18, 1)";
        track.style.transform = "translate3d(" + targetX + "px, 0, 0)";
        tickTimer = requestAnimationFrame(scheduleTick);
      });
    });

    setTimeout(function () {
      isSpinning = false;
      if (tickTimer) cancelAnimationFrame(tickTimer);
      if (closeBtn) closeBtn.disabled = false;
      setButtonsDisabled(false);

      const rarity = wonItem.rarity || "common";
      if (statusLabelEl) statusLabelEl.textContent = "Выпала награда!";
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
      if (resultBox) {
        resultBox.className = "roulette-result-box is-visible glow-" + rarity;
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
      }
    }, spinDurationMs + 80);
  }

  document.querySelectorAll(".open-case-btn").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      if (isSpinning) return;
      const caseId = btn.dataset.caseId;
      const caseTitle = btn.dataset.caseTitle || "Открытие кейса";
      setButtonsDisabled(true);
      if (window.CasSound) window.CasSound.playClick();

      try {
        const res = await fetch(window.CASES_CONFIG.openUrlBase + caseId + "/open", {
          method: "POST",
          headers: { "Content-Type": "application/json" }
        });
        const data = await res.json();
        if (!res.ok) {
          setButtonsDisabled(false);
          if (window.CasToast) window.CasToast.show("error", data.error || "Не удалось открыть кейс");
          return;
        }
        const pool = collectCasePool(caseId);
        const item = data.item || { title: "Предмет", rarity: "common", item_type: "prize" };
        runRoulette(caseTitle, pool, item, data.balance);
      } catch (e) {
        setButtonsDisabled(false);
        if (window.CasToast) window.CasToast.show("error", "Ошибка сети");
      }
    });
  });
});
