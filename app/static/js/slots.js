document.addEventListener("DOMContentLoaded", function () {
  const spinBtn = document.getElementById("spin-btn");
  const betInput = document.getElementById("bet");
  const gridEl = document.getElementById("slot-grid");
  const resultEl = document.getElementById("result");
  const balanceEl = document.getElementById("balance");
  if (!spinBtn) return;

  function renderGrid(grid) {
    const cells = gridEl.querySelectorAll(".slot-cell");
    let i = 0;
    for (let r = 0; r < grid.length; r++) {
      for (let c = 0; c < grid[r].length; c++) {
        cells[i].textContent = grid[r][c];
        i++;
      }
    }
  }

  spinBtn.addEventListener("click", async function () {
    spinBtn.disabled = true;
    resultEl.textContent = "Крутим...";
    try {
      const res = await fetch(window.SLOTS_CONFIG.spinUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bet: parseInt(betInput.value, 10) })
      });
      const data = await res.json();
      if (!res.ok) {
        resultEl.textContent = data.error || "Ошибка";
        return;
      }
      renderGrid(data.grid);
      if (data.total_win > 0) {
        resultEl.textContent = "Выигрыш: " + data.total_win;
      } else {
        resultEl.textContent = "Без выигрыша";
      }
      if (balanceEl) balanceEl.textContent = data.balance;
    } catch (e) {
      resultEl.textContent = "Ошибка сети";
    } finally {
      spinBtn.disabled = false;
    }
  });
});
