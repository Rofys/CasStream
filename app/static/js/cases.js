document.addEventListener("DOMContentLoaded", function () {
  const balanceEl = document.getElementById("balance");
  document.querySelectorAll(".open-case-btn").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      const caseId = btn.dataset.caseId;
      btn.disabled = true;
      try {
        const res = await fetch(window.CASES_CONFIG.openUrlBase + caseId + "/open", {
          method: "POST",
          headers: { "Content-Type": "application/json" }
        });
        const data = await res.json();
        if (!res.ok) {
          alert(data.error || "Ошибка");
          return;
        }
        if (balanceEl) balanceEl.textContent = data.balance;
        alert("Выпало: " + (data.item ? data.item.title : "предмет"));
      } catch (e) {
        alert("Ошибка сети");
      } finally {
        btn.disabled = false;
      }
    });
  });
});
