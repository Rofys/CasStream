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
  const balanceEl = document.getElementById("balance");
  if (!startBtn) return;

  function renderState(state) {
    if (!state) return;
    playerHandEl.textContent = (state.player_hand || []).join(" ");
    dealerHandEl.textContent = (state.dealer_hand || []).join(" ");
    playerValueEl.textContent = state.player_value || 0;
    dealerValueEl.textContent = state.dealer_value || 0;
    if (state.status && state.status !== "active") {
      resultEl.textContent = "Результат: " + state.status;
      hitBtn.disabled = true;
      standBtn.disabled = true;
      doubleBtn.disabled = true;
    } else if (state.status === "active") {
      resultEl.textContent = "";
      hitBtn.disabled = false;
      standBtn.disabled = false;
      doubleBtn.disabled = (state.player_hand || []).length !== 2;
    }
  }

  async function post(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : null
    });
    return { res, data: await res.json() };
  }

  async function loadState() {
    try {
      const res = await fetch(window.BJ_CONFIG.stateUrl);
      const data = await res.json();
      if (data.status && data.status !== "none") {
        renderState(data);
      } else {
        resultEl.textContent = "Нет активной партии";
      }
    } catch (e) {
      resultEl.textContent = "Ошибка загрузки";
    }
  }

  startBtn.addEventListener("click", async function () {
    startBtn.disabled = true;
    const { res, data } = await post(window.BJ_CONFIG.startUrl, { bet: parseInt(betInput.value, 10) });
    if (!res.ok) {
      resultEl.textContent = data.error || "Ошибка";
      startBtn.disabled = false;
      return;
    }
    renderState(data);
    if (data.balance !== undefined && balanceEl) balanceEl.textContent = data.balance;
    startBtn.disabled = false;
  });

  hitBtn.addEventListener("click", async function () {
    hitBtn.disabled = true;
    const { res, data } = await post(window.BJ_CONFIG.hitUrl);
    if (!res.ok) {
      resultEl.textContent = data.error || "Ошибка";
      hitBtn.disabled = false;
      return;
    }
    renderState(data);
    if (data.balance !== undefined && balanceEl) balanceEl.textContent = data.balance;
    hitBtn.disabled = false;
  });

  standBtn.addEventListener("click", async function () {
    standBtn.disabled = true;
    const { res, data } = await post(window.BJ_CONFIG.standUrl);
    if (!res.ok) {
      resultEl.textContent = data.error || "Ошибка";
      standBtn.disabled = false;
      return;
    }
    renderState(data);
    if (data.balance !== undefined && balanceEl) balanceEl.textContent = data.balance;
    standBtn.disabled = false;
  });

  doubleBtn.addEventListener("click", async function () {
    doubleBtn.disabled = true;
    const { res, data } = await post(window.BJ_CONFIG.doubleUrl);
    if (!res.ok) {
      resultEl.textContent = data.error || "Ошибка";
      doubleBtn.disabled = false;
      return;
    }
    renderState(data);
    if (data.balance !== undefined && balanceEl) balanceEl.textContent = data.balance;
    doubleBtn.disabled = false;
  });

  loadState();
});
