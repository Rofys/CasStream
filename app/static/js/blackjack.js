document.addEventListener("DOMContentLoaded", function () {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const chips = document.querySelectorAll("[data-bj-bet]");
  const shoe = document.querySelector(".bj-shoe");
  const startBtn = document.getElementById("start-btn");
  const hitBtn = document.getElementById("hit-btn");
  const standBtn = document.getElementById("stand-btn");
  const doubleBtn = document.getElementById("double-btn");
  const betInput = document.getElementById("bet");
  const dealerHandEl = document.getElementById("dealer-hand");
  const playerHandEl = document.getElementById("player-hand");
  const dealerValueEl = document.getElementById("dealer-value");
  const playerValueEl = document.getElementById("player-value");
  const playerHintEl = document.getElementById("player-hint");
  const resultEl = document.getElementById("result");
  const resultBannerEl = document.getElementById("bj-result-banner");
  const statusSubEl = document.getElementById("bj-status-sub");
  const balanceEl = document.getElementById("balance");
  const deckRemainingEl = document.getElementById("bj-deck-remaining");
  const currentBetEl = document.getElementById("bj-current-bet");
  const bjStatsEl = document.getElementById("bj-session-stats");
  if (!startBtn || !dealerHandEl || !playerHandEl) return;

  const BJ_STATS_KEY = "casstream_bj_stats_" + ((window.BJ_CONFIG && window.BJ_CONFIG.slug) || "default");
  let bjStats = { hands: 0, wins: 0, net: 0 };
  try {
    const raw = sessionStorage.getItem(BJ_STATS_KEY);
    if (raw) bjStats = JSON.parse(raw) || bjStats;
  } catch (e) {}

  function renderBjStats() {
    if (!bjStatsEl) return;
    const hands = Number(bjStats.hands) || 0;
    const wins = Number(bjStats.wins) || 0;
    const net = Number(bjStats.net) || 0;
    const cls = net > 0 ? "session-net-pos" : (net < 0 ? "session-net-neg" : "");
    const sign = net > 0 ? "+" : "";
    bjStatsEl.textContent = "";
    bjStatsEl.appendChild(document.createTextNode("Раздач: "));
    const handsStrong = document.createElement("strong");
    handsStrong.textContent = String(hands);
    bjStatsEl.appendChild(handsStrong);
    bjStatsEl.appendChild(document.createTextNode(" • Побед: "));
    const winsStrong = document.createElement("strong");
    winsStrong.textContent = String(wins);
    bjStatsEl.appendChild(winsStrong);
    bjStatsEl.appendChild(document.createTextNode(" • Итог: "));
    const netSpan = document.createElement("span");
    if (cls) netSpan.className = cls;
    netSpan.textContent = sign + String(net);
    bjStatsEl.appendChild(netSpan);
  }
  renderBjStats();

  const SUITS = [
    { name: "spades", symbol: "♠", red: false },
    { name: "hearts", symbol: "♥", red: true },
    { name: "diamonds", symbol: "♦", red: true },
    { name: "clubs", symbol: "♣", red: false }
  ];

  const RANK_FILE_MAP = {
    "A": "ace",
    "J": "jack",
    "Q": "queen",
    "K": "king"
  };

  function getCardSvgPath(rank, suitObj) {
    const r = RANK_FILE_MAP[String(rank).toUpperCase()] || String(rank);
    return window.BJ_CONFIG.cardBase + r + "_of_" + suitObj.name + ".svg";
  }

  const STATUS_TEXT = {
    active: "Ваш ход",
    won: "Победа! Вы обыграли дилера",
    blackjack: "БЛЭКДЖЕК! Выплата 2.5×",
    lost: "Дилер победил",
    push: "Ничья — ставка возвращена"
  };

  let prevPlayerLen = 0;
  let prevDealerLen = 0;
  let prevStatus = "none";
  let currentSessionId = null;
  let currentVersion = 0;
  let renderedPlayerKey = "";
  let renderedDealerKey = "";
  let isBusy = false;
  let isInitialized = false;
  let isSyncingState = false;
  // Only an unanswered move survives reload. Ordinary visits ask for the active hand.
  const recoveryKey = window.BJ_CONFIG.recoveryKey;
  let pendingId = null;
  try { pendingId = sessionStorage.getItem(recoveryKey); } catch (e) {}

  function rememberMove(id) {
    pendingId = id || null;
    try {
      if (pendingId) sessionStorage.setItem(recoveryKey, String(pendingId));
      else sessionStorage.removeItem(recoveryKey);
    } catch (e) {}
  }

  const BJ_BET_KEY = "casstream_bj_bet_" + ((window.BJ_CONFIG && window.BJ_CONFIG.slug) || "default");
  try {
    const savedBet = parseInt(sessionStorage.getItem(BJ_BET_KEY) || "", 10);
    if (betInput && savedBet >= Number(betInput.min) && savedBet <= Number(betInput.max)) betInput.value = String(savedBet);
  } catch (e) {}

  function saveBjBet() {
    if (!betInput) return;
    const v = parseInt(betInput.value, 10);
    if (v > 0) {
      try { sessionStorage.setItem(BJ_BET_KEY, String(v)); } catch (e) {}
    }
  }
  if (betInput) betInput.addEventListener("change", saveBjBet);

  function pickSuit(sessionId, side, index, rank) {
    let hash = (Number(sessionId) || 1) * 31 + index * 17 + (side === "dealer" ? 7 : 3);
    for (let i = 0; i < String(rank).length; i++) {
      hash += String(rank).charCodeAt(i) * (i + 1);
    }
    return SUITS[Math.abs(hash) % SUITS.length];
  }

  function createCardNode(rank, suitObj, faceUp, animateFlip) {
    const slot = document.createElement("div");
    slot.className = "bj-card-slot";
    if (!faceUp) {
      slot.dataset.holeCard = "1";
      slot.setAttribute("role", "img");
      slot.setAttribute("aria-label", "Закрытая карта");
    }

    const inner = document.createElement("div");
    inner.className = "bj-card-inner";
    if (faceUp && !animateFlip) {
      inner.classList.add("is-flipped");
    }

    const back = document.createElement("div");
    back.className = "bj-card-face bj-card-back";

    const front = document.createElement("div");
    front.className = "bj-card-face bj-card-front bj-card-front-svg" + (suitObj.red ? " is-red" : "");

    if (faceUp && rank !== "?") {
      const img = document.createElement("img");
      img.className = "bj-card-svg";
      img.src = getCardSvgPath(rank, suitObj);
      img.alt = rank + " " + suitObj.symbol;
      img.draggable = false;
      front.appendChild(img);
    } else {
      const center = document.createElement("div");
      center.className = "bj-card-center";
      center.textContent = suitObj.symbol;
      front.appendChild(center);
    }

    inner.appendChild(back);
    inner.appendChild(front);
    slot.appendChild(inner);

    return slot;
  }

  function updateScoreBadge(el, val, softLow) {
    if (!el) return;
    const numeric = Number(val) || 0;
    if (softLow !== null && softLow !== undefined && numeric > 0 && numeric < 21) {
      el.textContent = softLow + " / " + numeric;
    } else {
      el.textContent = numeric;
    }
    el.classList.remove("is-bust", "is-21");
    if (numeric > 21) el.classList.add("is-bust");
    else if (numeric === 21) el.classList.add("is-21");
  }

  function renderHand(container, cards, sessionId, side, animateNew, showHoleBack) {
    const list = cards || [];
    const nextKey = String(sessionId || 0) + "|" + list.join(",") + "|" + (showHoleBack ? "1" : "0");
    const prevKey = side === "player" ? renderedPlayerKey : renderedDealerKey;
    if (nextKey === prevKey && container.children.length > 0) {
      return;
    }

    const same = container.dataset.sessionId === String(sessionId);
    if (!same) container.replaceChildren();
    container.dataset.sessionId = String(sessionId);
    let delayEnd = 0;
    const ranks = showHoleBack ? [...list, null] : list;
    ranks.forEach((rank, index) => {
      const previous = container.children[index];
      const hidden = rank === null;
      if (previous && (hidden ? previous.dataset.holeCard : previous.dataset.rank === String(rank))) return;
      const flip = Boolean(previous?.dataset.holeCard);
      const animate = animateNew && !reduced.matches;
      const suit = hidden ? SUITS[0] : pickSuit(sessionId, side, index, rank);
      const node = createCardNode(rank, suit, !hidden, animate);
      if (!hidden) node.dataset.rank = String(rank);
      if (previous) previous.replaceWith(node);
      else container.appendChild(node);
      if (!animate) return;
      const order = same ? (side === "dealer" ? Math.max(0, index - 1) : 0)
                         : 2 * index + (side === "dealer" ? 1 : 0);
      const delay = order * (same ? 210 : 115);
      node.style.setProperty("--deal-delay", delay + "ms");
      node.classList.add(flip ? "revealing" : "dealing");
      if (!hidden) node.firstChild.classList.add("is-flipped");
      delayEnd = Math.max(delayEnd, delay + (flip ? 365 : 490));
    });
    while (container.children.length > ranks.length) container.lastChild.remove();
    if (delayEnd) {
      const origin = shoe.getBoundingClientRect();
      for (const card of container.querySelectorAll(".dealing")) {
        const rc = card.getBoundingClientRect();
        card.style.setProperty("--dx", (origin.left - rc.left) + "px");
        card.style.setProperty("--dy", (origin.top - rc.top) + "px");
        card.classList.add("in-flight");
      }
    }

    if (side === "player") renderedPlayerKey = nextKey;
    else renderedDealerKey = nextKey;
    return delayEnd;
  }

  function syncButtons(state) {
    const active = state && state.status === "active";
    resultBannerEl.closest(".bj-controls-bar").classList.toggle("in-play", active);
    startBtn.disabled = !isInitialized || isBusy || active;
    betInput.disabled = !isInitialized || isBusy || active;
    chips.forEach(chip => {
      chip.disabled = betInput.disabled;
      chip.classList.toggle("selected", chip.dataset.bjBet === betInput.value);
    });
    hitBtn.disabled = !isInitialized || isBusy || !active;
    standBtn.disabled = !isInitialized || isBusy || !active;
    doubleBtn.disabled = !isInitialized || isBusy || !active || ((state.player_hand || []).length !== 2);
  }

  async function renderState(state, fromAction) {
    if (!state) return;

    const pCards = state.player_hand || [];
    const dCards = state.dealer_hand || [];
    const showHole = state.status === "active" && dCards.length === 1;
    const prevSession = currentSessionId;
    const isSameSession = prevSession !== null && prevSession === state.session_id;

    const playerDelay = renderHand(playerHandEl, pCards, state.session_id, "player", fromAction, false);
    const dealerDelay = renderHand(dealerHandEl, dCards, state.session_id, "dealer", fromAction, showHole);

    if (fromAction) {
      if (!isSameSession || pCards.length > prevPlayerLen || dCards.length > prevDealerLen) {
        if (window.CasSound) {
          if (state.status !== "active" && prevStatus === "active") {
            window.CasSound.playCardFlip();
          } else {
            window.CasSound.playCardDeal();
          }
        }
      }
    }

    const wait = Math.max(playerDelay || 0, dealerDelay || 0);
    if (wait) {
      resultEl.textContent = "Раздача…";
      await new Promise(resolve => setTimeout(resolve, wait));
      document.querySelectorAll(".bj-card-slot.in-flight, .bj-card-slot.revealing").forEach(card => {
        card.classList.remove("in-flight", "dealing", "revealing");
      });
    }
    const softLow = state.status === "active" && state.player_is_soft ? state.player_soft_low : null;
    updateScoreBadge(playerValueEl, state.player_value || 0, softLow);
    updateScoreBadge(dealerValueEl, state.dealer_value || 0, null);
    if (playerHintEl) {
      if (state.status === "active" && state.player_is_soft && (state.player_value || 0) < 21) {
        playerHintEl.textContent = "Мягкая рука (Туз = 1 или 11)";
      } else if (state.status === "active") {
        playerHintEl.textContent = "Туз = 1 или 11 • J/Q/K = 10";
      } else {
        playerHintEl.textContent = "";
      }
    }

    if (deckRemainingEl && state.deck_remaining !== undefined) {
      deckRemainingEl.textContent = state.deck_remaining;
    }
    if (currentBetEl && state.bet_amount !== undefined) {
      currentBetEl.textContent = state.bet_amount;
      if (state.status === "active") betInput.value = String(state.bet_amount);
    }

    if (resultBannerEl) {
      resultBannerEl.className = "bj-result-banner" + (state.status ? " status-" + state.status : "");
    }
    resultEl.textContent = STATUS_TEXT[state.status] || ("Результат: " + state.status);
    if (statusSubEl) {
      statusSubEl.textContent = state.status === "active" ? "Ставка в игре: " + state.bet_amount : "";
    }

    if (fromAction && state.status !== "active") {
      const betAmt = Number(state.bet_amount) || 0;
      bjStats.hands += 1;
      if (state.status === "blackjack") {
        bjStats.wins += 1;
        bjStats.net += Math.floor(betAmt * 1.5);
        if (window.CasSound) window.CasSound.playWin(true);
        if (!reduced.matches && window.CasParticles) window.CasParticles.celebrateRarity("legendary", playerHandEl);
        if (window.CasToast) window.CasToast.show("success", "Блэкджек! Отличная раздача!");
      } else if (state.status === "won") {
        bjStats.wins += 1;
        bjStats.net += betAmt;
        if (window.CasSound) window.CasSound.playWin(false);
        if (!reduced.matches && window.CasParticles) window.CasParticles.burstElement(playerHandEl, { palette: "win", count: 28, speed: 8 });
      } else if (state.status === "lost") {
        bjStats.net -= betAmt;
        if (window.CasSound) window.CasSound.playLose();
      }
      try {
        sessionStorage.setItem(BJ_STATS_KEY, JSON.stringify(bjStats));
      } catch (e) {}
      renderBjStats();
    }

    if (state.balance !== undefined && balanceEl) {
      balanceEl.textContent = state.balance;
      if (window.CasSyncSwitcherBalance) window.CasSyncSwitcherBalance(state.balance);
    }

    currentVersion = state.version;
    currentSessionId = state.status === "active" ? (state.session_id || null) : null;
    prevPlayerLen = pCards.length;
    prevDealerLen = dCards.length;
    prevStatus = state.status || "none";
    syncButtons(state);
  }

  async function fetchJsonWithTimeout(url, options, timeoutMs) {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = controller ? setTimeout(function () { controller.abort(); }, timeoutMs || 15000) : null;
    try {
      const opts = Object.assign({ cache: "no-store" }, options || {});
      if (controller) opts.signal = controller.signal;
      const res = await fetch(url, opts);
      let data = {};
      try {
        data = await res.json();
      } catch (parseErr) {
        if (res.ok) throw parseErr;
      }
      return { res: res, data: data };
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function post(url, body) {
    return fetchJsonWithTimeout(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : null
    }, 15000);
  }

  async function runAction(url, body) {
    if (isBusy || isSyncingState || !isInitialized || pendingId) return;
    isBusy = true;
    rememberMove(body && body.session_id);
    saveBjBet();
    syncButtons({ status: prevStatus, player_hand: new Array(prevPlayerLen) });
    let shouldResync = false;
    try {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      const request_id = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
      const result = await post(url, { ...body, request_id });
      if (!result.res.ok) {
        const errMsg = result.data.error || "Ошибка";
        if (result.data && result.data.state) {
          await renderState(result.data.state, false);
          if (window.CasToast) {
            window.CasToast.show("info", errMsg, 3500);
          }
          return;
        }
        resultEl.textContent = errMsg;
        const isFunds = /недостаточно|средств/i.test(errMsg);
        if (window.CasToast) {
          window.CasToast.show(
            isFunds ? "warning" : "error",
            errMsg,
            isFunds ? 6500 : 4200,
            isFunds && window.BJ_CONFIG && window.BJ_CONFIG.streamerUrl
              ? { label: "На страницу канала", href: window.BJ_CONFIG.streamerUrl }
              : null
          );
        }
        if (result.res.status >= 500 || result.res.status === 409 || /нет активной партии|уже есть активная/i.test(errMsg)) {
          shouldResync = true;
        }
        return;
      }
      if (!result.data.status) throw new Error("Missing hand status");
      await renderState(result.data, true);
    } catch (e) {
      resultEl.textContent = "Связь прервана — синхронизируем стол...";
      if (window.CasToast) window.CasToast.show("warning", "Запрос прерван — обновляем состояние стола");
      shouldResync = true;
    } finally {
      isBusy = false;
      if (shouldResync) await loadState(false);
      else {
        rememberMove(null);
        syncButtons({ status: prevStatus, player_hand: new Array(prevPlayerLen) });
      }
    }
  }

  document.querySelectorAll("[data-bj-bet]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (betInput.disabled) return;
      if (window.CasSound) window.CasSound.playClick();
      betInput.value = btn.dataset.bjBet;
      betInput.dispatchEvent(new Event("input"));
      saveBjBet();
    });
  });

  betInput.addEventListener("input", () => {
    chips.forEach(chip => chip.classList.toggle("selected", chip.dataset.bjBet === betInput.value));
  });

  startBtn.addEventListener("click", function () {
    if (!betInput.reportValidity()) return;
    runAction(window.BJ_CONFIG.startUrl, { bet: parseInt(betInput.value, 10) });
  });

  hitBtn.addEventListener("click", function () {
    runAction(window.BJ_CONFIG.hitUrl, currentSessionId ? { session_id: currentSessionId, version: currentVersion } : null);
  });

  standBtn.addEventListener("click", function () {
    runAction(window.BJ_CONFIG.standUrl, currentSessionId ? { session_id: currentSessionId, version: currentVersion } : null);
  });

  doubleBtn.addEventListener("click", function () {
    runAction(window.BJ_CONFIG.doubleUrl, currentSessionId ? { session_id: currentSessionId, version: currentVersion } : null);
  });

  document.addEventListener("keydown", function (e) {
    if (e.repeat) return;
    const tag = (document.activeElement && document.activeElement.tagName || "").toUpperCase();
    if (["INPUT", "TEXTAREA", "SELECT", "BUTTON", "A"].includes(tag)) return;
    if (e.code === "Space") {
      e.preventDefault();
      if (!hitBtn.disabled) hitBtn.click();
      else if (!startBtn.disabled) startBtn.click();
    } else if (e.code === "KeyS" && !standBtn.disabled) {
      e.preventDefault();
      standBtn.click();
    } else if (e.code === "KeyD" && !doubleBtn.disabled) {
      e.preventDefault();
      doubleBtn.click();
    }
  });

  async function loadState(preserveFinishedResult) {
    if (isSyncingState || isBusy) return;
    isSyncingState = true;
    isInitialized = false;
    syncButtons({ status: prevStatus, player_hand: new Array(prevPlayerLen) });
    try {
      const url = new URL(window.BJ_CONFIG.stateUrl, window.location.href);
      if (pendingId) url.searchParams.set("session_id", pendingId);
      const result = await fetchJsonWithTimeout(url.href, { method: "GET" }, 12000);
      if (!result.res.ok) {
        if (pendingId || !preserveFinishedResult) {
          resultEl.textContent = result.data.error || "Ошибка загрузки состояния стола";
        }
        return;
      }
      const data = result.data || {};
      if (!data.status) throw new Error("Missing hand status");
      if (data.status && data.status !== "none") {
        await renderState(data, Boolean(pendingId) && data.status !== "active");
      } else if (!preserveFinishedResult || prevStatus === "active" || prevStatus === "none") {
        if (prevStatus === "active") {
          playerHandEl.innerHTML = "";
          dealerHandEl.innerHTML = "";
          renderedPlayerKey = "";
          renderedDealerKey = "";
          updateScoreBadge(playerValueEl, 0, null);
          updateScoreBadge(dealerValueEl, 0, null);
        }
        currentSessionId = null;
        prevPlayerLen = 0;
        prevDealerLen = 0;
        prevStatus = "none";
        if (playerHintEl) playerHintEl.textContent = "";
        resultBannerEl.className = "bj-result-banner";
        currentBetEl.textContent = "0";
        deckRemainingEl.textContent = "52";
        statusSubEl.textContent = "";
        resultEl.textContent = "Выберите ставку для раздачи";
        syncButtons({ status: "none" });
      }
      rememberMove(null);
    } catch (e) {
      if (pendingId || !preserveFinishedResult) {
        resultEl.textContent = "Не удалось обновить стол. Проверьте связь и обновите страницу.";
      }
    } finally {
      isSyncingState = false;
      isInitialized = !pendingId;
      syncButtons({ status: prevStatus, player_hand: new Array(prevPlayerLen) });
    }
  }

  window.addEventListener("online", function () {
    if (pendingId) loadState(false);
  });

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible" && !isBusy) {
      loadState(true);
    }
  });

  window.addEventListener("pageshow", function (e) {
    if (e.persisted && !isBusy) {
      loadState(true);
    }
  });

  loadState(false);
});
