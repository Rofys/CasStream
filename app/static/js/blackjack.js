document.addEventListener("DOMContentLoaded", function () {
  const startBtn = document.getElementById("start-btn");
  const hitBtn = document.getElementById("hit-btn");
  const standBtn = document.getElementById("stand-btn");
  const doubleBtn = document.getElementById("double-btn");
  const betInput = document.getElementById("bet");
  const dealerHandEl = document.getElementById("dealer-hand");
  const playerHandEl = document.getElementById("player-hand");
  const dealerValueEl = document.getElementById("dealer-value");
  const playerValueEl = document.getElementById("player-value");
  const resultEl = document.getElementById("result");
  const resultBannerEl = document.getElementById("bj-result-banner");
  const statusSubEl = document.getElementById("bj-status-sub");
  const balanceEl = document.getElementById("balance");
  const deckRemainingEl = document.getElementById("bj-deck-remaining");
  const currentBetEl = document.getElementById("bj-current-bet");
  if (!startBtn || !dealerHandEl || !playerHandEl) return;

  const SUITS = [
    { symbol: "♠", red: false },
    { symbol: "♥", red: true },
    { symbol: "♦", red: true },
    { symbol: "♣", red: false }
  ];

  const STATUS_TEXT = {
    active: "Ваш ход: возьмите карту, остановитесь или удвойте ставку",
    won: "Победа! Вы обыграли дилера",
    blackjack: "БЛЭКДЖЕК! Выплата 2.5×",
    lost: "Дилер победил",
    push: "Ничья — ставка возвращена"
  };

  let prevPlayerLen = 0;
  let prevDealerLen = 0;
  let prevStatus = "none";
  let isBusy = false;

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

    const inner = document.createElement("div");
    inner.className = "bj-card-inner";
    if (faceUp && !animateFlip) {
      inner.classList.add("is-flipped");
    }

    const back = document.createElement("div");
    back.className = "bj-card-face bj-card-back";

    const front = document.createElement("div");
    front.className = "bj-card-face bj-card-front" + (suitObj.red ? " is-red" : "");

    const topCorner = document.createElement("div");
    topCorner.className = "bj-card-corner";
    topCorner.innerHTML = "<span>" + rank + "</span><span>" + suitObj.symbol + "</span>";

    const center = document.createElement("div");
    center.className = "bj-card-center";
    center.textContent = suitObj.symbol;

    const botCorner = document.createElement("div");
    botCorner.className = "bj-card-corner bj-card-corner-bottom";
    botCorner.innerHTML = "<span>" + rank + "</span><span>" + suitObj.symbol + "</span>";

    front.appendChild(topCorner);
    front.appendChild(center);
    front.appendChild(botCorner);

    inner.appendChild(back);
    inner.appendChild(front);
    slot.appendChild(inner);

    if (faceUp && animateFlip) {
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          inner.classList.add("is-flipped");
        });
      });
    }
    return slot;
  }

  function updateScoreBadge(el, val) {
    if (!el) return;
    el.textContent = val || 0;
    el.classList.remove("is-bust", "is-21");
    if (val > 21) el.classList.add("is-bust");
    else if (val === 21) el.classList.add("is-21");
  }

  function renderHand(container, cards, sessionId, side, previousCount, showHoleBack) {
    container.innerHTML = "";
    const list = cards || [];
    list.forEach(function (rank, idx) {
      const suit = pickSuit(sessionId, side, idx, rank);
      const isNew = idx >= previousCount;
      const node = createCardNode(rank, suit, true, isNew);
      container.appendChild(node);
    });
    if (showHoleBack) {
      const holeNode = createCardNode("?", SUITS[0], false, false);
      container.appendChild(holeNode);
    }
  }

  function syncButtons(state) {
    const active = state && state.status === "active";
    startBtn.disabled = isBusy || active;
    betInput.disabled = isBusy || active;
    hitBtn.disabled = isBusy || !active;
    standBtn.disabled = isBusy || !active;
    doubleBtn.disabled = isBusy || !active || ((state.player_hand || []).length !== 2);
  }

  function parseBalance() {
    if (!balanceEl) return 0;
    return parseInt(String(balanceEl.textContent || "0").replace(/\s+/g, ""), 10) || 0;
  }

  function renderState(state, fromAction) {
    if (!state) return;

    const pCards = state.player_hand || [];
    const dCards = state.dealer_hand || [];
    const showHole = state.status === "active" && dCards.length === 1;

    renderHand(playerHandEl, pCards, state.session_id, "player", fromAction ? prevPlayerLen : 0, false);
    renderHand(dealerHandEl, dCards, state.session_id, "dealer", fromAction ? prevDealerLen : 0, showHole);

    if (fromAction) {
      if (pCards.length > prevPlayerLen || dCards.length > prevDealerLen) {
        if (window.CasSound) {
          if (state.status !== "active" && prevStatus === "active") {
            window.CasSound.playCardFlip();
          } else {
            window.CasSound.playCardDeal();
          }
        }
      }
    }

    updateScoreBadge(playerValueEl, state.player_value || 0);
    updateScoreBadge(dealerValueEl, state.dealer_value || 0);

    if (deckRemainingEl && state.deck_remaining !== undefined) {
      deckRemainingEl.textContent = state.deck_remaining;
    }
    if (currentBetEl && state.bet_amount !== undefined) {
      currentBetEl.textContent = state.bet_amount;
    }

    if (resultBannerEl) {
      resultBannerEl.className = "bj-result-banner" + (state.status ? " status-" + state.status : "");
    }
    resultEl.textContent = STATUS_TEXT[state.status] || ("Результат: " + state.status);
    if (statusSubEl) {
      statusSubEl.textContent = state.status === "active" ? "Ставка в игре: " + state.bet_amount : "";
    }

    if (fromAction && state.status !== "active") {
      if (state.status === "blackjack" || state.status === "won") {
        if (window.CasSound) window.CasSound.playWin(state.status === "blackjack");
        if (state.status === "blackjack" && window.CasToast) {
          window.CasToast.show("success", "Блэкджек! Отличная раздача!");
        }
      } else if (state.status === "lost") {
        if (window.CasSound) window.CasSound.playLose();
      }
    }

    if (state.balance !== undefined && balanceEl) {
      const prevBal = parseBalance();
      if (fromAction && window.CasAnimateNumber) {
        window.CasAnimateNumber(balanceEl, prevBal, state.balance, 420);
      } else {
        balanceEl.textContent = state.balance;
      }
    }

    prevPlayerLen = pCards.length;
    prevDealerLen = dCards.length;
    prevStatus = state.status || "none";
    syncButtons(state);
  }

  async function post(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : null
    });
    return { res: res, data: await res.json() };
  }

  async function runAction(url, body) {
    if (isBusy) return;
    isBusy = true;
    syncButtons({ status: prevStatus, player_hand: new Array(prevPlayerLen) });
    try {
      const result = await post(url, body);
      if (!result.res.ok) {
        resultEl.textContent = result.data.error || "Ошибка";
        if (window.CasToast) window.CasToast.show("error", result.data.error || "Ошибка");
        return;
      }
      renderState(result.data, true);
    } catch (e) {
      resultEl.textContent = "Ошибка сети";
      if (window.CasToast) window.CasToast.show("error", "Ошибка сети");
    } finally {
      isBusy = false;
      syncButtons({ status: prevStatus, player_hand: new Array(prevPlayerLen) });
    }
  }

  document.querySelectorAll("[data-bj-bet]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (betInput.disabled) return;
      if (window.CasSound) window.CasSound.playClick();
      betInput.value = btn.dataset.bjBet;
    });
  });

  startBtn.addEventListener("click", function () {
    prevPlayerLen = 0;
    prevDealerLen = 0;
    runAction(window.BJ_CONFIG.startUrl, { bet: parseInt(betInput.value, 10) });
  });

  hitBtn.addEventListener("click", function () {
    runAction(window.BJ_CONFIG.hitUrl);
  });

  standBtn.addEventListener("click", function () {
    runAction(window.BJ_CONFIG.standUrl);
  });

  doubleBtn.addEventListener("click", function () {
    runAction(window.BJ_CONFIG.doubleUrl);
  });

  async function loadState() {
    try {
      const res = await fetch(window.BJ_CONFIG.stateUrl);
      const data = await res.json();
      if (data.status && data.status !== "none") {
        renderState(data, false);
      } else {
        resultEl.textContent = "Нет активной партии — сделайте ставку и нажмите «Раздать»";
        syncButtons({ status: "none" });
      }
    } catch (e) {
      resultEl.textContent = "Ошибка загрузки состояния стола";
    }
  }

  loadState();
});
