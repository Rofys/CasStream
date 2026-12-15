(() => {
  const dialog = document.getElementById("action-review");
  const confirm = document.getElementById("review-submit");
  let pending;
  let approved;
  document.getElementById("review-cancel").onclick = () => dialog.close();
  confirm.onclick = () => {
    dialog.close();
    approved = pending;
    pending.requestSubmit();
    approved = null;
  };

  function describe(form) {
    const values = new FormData(form);
    const get = name => values.get(name);
    const { recipient, channel, prize } = form.dataset;
    switch (form.dataset.review) {
      case "reward": {
        const decision = get("action") === "complete" ? "Подтвердить выдачу" :
          get("refund") ? "Отклонить и вернуть валюту" : "Отклонить без возврата";
        const reply = get("processor_comment")?.trim();
        return [decision, prize + " · " + recipient + "\nКанал @" + channel +
          (reply ? "\nОтвет зрителю — " + reply : "")];
      }
      case "access":
        return [form.querySelector("button").textContent.trim() + " " + recipient + "?", "Изменится доступ пользователя к платформе."];
      case "balance":
        return ["Изменить баланс?", "Канал @" + channel + "\n" + get("target_username") + " · " +
          (Number(get("amount")) > 0 ? "+" : "") + get("amount") + "\n" + get("reason")];
      case "game":
        return ["Сохранить настройки игры?", get("game_key") + (get("is_enabled") ? " · включена" : " · отключена") +
          "\nСтавки от " + get("min_bet") + " до " + get("max_bet") +
          (get("win_chance") !== null ? "\nШанс выигрыша " + get("win_chance") + "%" : "")];
    }
  }

  document.querySelectorAll("form[data-review]").forEach(form => {
    if (form.dataset.review === "reward") {
      const action = form.elements.namedItem("action");
      const refund = form.elements.namedItem("refund");
      function updateRefund() {
        refund.disabled = action.value !== "reject";
        refund.closest("label").hidden = refund.disabled;
        if (refund.disabled) refund.checked = false;
      }
      action.addEventListener("change", updateRefund);
      updateRefund();
    }
    form.addEventListener("submit", event => {
      if (approved === form) return;
      event.preventDefault();
      pending = form;
      const [title, detail] = describe(form);
      document.getElementById("review-title").textContent = title;
      document.getElementById("review-detail").textContent = detail;
      dialog.showModal();
    });
  });

  if (document.querySelector(".studio")) return;
  document.querySelectorAll(".table-wrap table").forEach(table => {
    const labels = Array.from(table.querySelectorAll("th"), th => th.textContent);
    const rows = [...table.querySelectorAll("tbody tr")];
    rows.forEach(row => Array.from(row.cells).forEach((cell, i) => cell.dataset.label = labels[i] || ""));
    if (rows.length < 2) return;
    const wrap = table.closest(".table-wrap");
    const search = document.createElement("input");
    search.type = "search";
    search.placeholder = "Поиск на этой странице";
    search.setAttribute("aria-label", search.placeholder + " · " + labels[0]);
    const count = document.createElement("output");
    const bar = document.createElement("div");
    bar.className = "ops-search";
    bar.append(search, count);
    wrap.before(bar);
    const texts = rows.map(row => Array.from(row.cells)
      .filter(cell => !cell.querySelector("form"))
      .map(cell => cell.textContent).join(" ").toLowerCase());
    search.addEventListener("input", () => {
      const term = search.value.toLowerCase().trim();
      wrap.classList.toggle("searching", Boolean(term));
      let found = 0;
      rows.forEach((row, i) => {
        row.hidden = !texts[i].includes(term);
        if (!row.hidden) found++;
      });
      count.textContent = term ? "Найдено " + found + " из " + rows.length : "";
    });
  });
})();
