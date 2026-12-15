(() => {
  const dialog = document.getElementById("prize-dialog");
  const form = document.getElementById("prize-request");
  const comment = document.getElementById("request-comment");
  const cancel = document.getElementById("request-cancel");
  const error = document.getElementById("request-error");
  const send = form.querySelector('[type="submit"]');
  const drafts = new Map();
  let trigger;

  document.querySelectorAll(".request-prize").forEach(button => {
    button.addEventListener("click", () => {
      trigger = button;
      const card = button.closest(".inventory-card");
      dialog.querySelector("img").src = card.querySelector(".inv-item-icon").src;
      document.getElementById("request-name").textContent = card.querySelector(".prize-name").textContent;
      document.getElementById("request-channel").textContent = card.querySelector(".inventory-channel-pill")?.textContent.trim() || "";
      comment.value = drafts.get(button) || "";
      error.textContent = "";
      dialog.showModal();
    });
  });
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", event => {
    if (send.disabled) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    if (trigger.isConnected) drafts.set(trigger, comment.value);
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (send.disabled) return;
    const id = trigger.dataset.prizeId;
    const card = trigger.closest(".inventory-card");
    const text = comment.value.trim();
    error.textContent = "";
    send.disabled = cancel.disabled = comment.disabled = true;
    send.textContent = "Отправляем…";
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch("/api/inventory/" + id + "/activate", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ comment: text }), signal: controller.signal
      });
      const data = await response.json();
      if (!response.ok) {
        error.textContent = data.error || "Не удалось отправить заявку.";
        return;
      }
    } catch {
      error.textContent = "Нет подтверждения от сервера. Обновите инвентарь перед повторной отправкой.";
      return;
    } finally {
      clearTimeout(timeout);
      send.disabled = cancel.disabled = comment.disabled = false;
      send.textContent = "Отправить заявку";
    }

    drafts.delete(trigger);
    dialog.close();
    const badge = document.getElementById("inv-status-" + id);
    badge.className = "badge badge-warning";
    badge.textContent = "Ожидает выдачи";
    card.dataset.invStatus = "pending";
    document.querySelectorAll("[data-ready-count]").forEach(counter => {
      const remaining = Math.max(0, Number(counter.textContent) - 1);
      counter.textContent = remaining;
      if (!remaining && counter.classList.contains("tab-count")) counter.remove();
    });
    const receipt = document.createElement("div");
    receipt.className = "inv-processor-note request-receipt";
    receipt.tabIndex = -1;
    receipt.textContent = text.trim() ? "Ваш комментарий: " + text : "Заявка отправлена стримеру";
    const pending = document.querySelector('[data-inv-filter="pending"]');
    if (pending) {
      const link = document.createElement("button");
      link.type = "button";
      link.className = "btn btn-ghost btn-sm";
      link.textContent = "К ожидающим →";
      link.addEventListener("click", () => pending.click());
      receipt.appendChild(link);
    }
    trigger.replaceWith(receipt);
    receipt.focus({ preventScroll: true });
    card.classList.add("request-sent");
    window.CasToast?.show("success", "Заявка на выдачу отправлена стримеру!");
    if (document.querySelector('[data-inv-filter="in_inventory"].is-active')) {
      // Refresh server pagination when the item no longer matches the filter.
      window.location.reload();
    }
  });
})();
