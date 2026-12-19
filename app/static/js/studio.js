(() => {
  const studio = document.querySelector(".studio");
  const links = [...studio.querySelectorAll('.studio-nav a[href^="#"]')];
  const panels = [...studio.querySelectorAll(".studio-panel")];
  const storageKey = "studio-return:" + studio.dataset.channel;
  const menu = document.createElement("select");
  menu.className = "studio-menu";
  menu.setAttribute("aria-label", "Раздел управления каналом");
  for (const link of links) menu.add(new Option(link.textContent.trim(), link.hash));
  menu.addEventListener("change", () => { location.hash = menu.value; });
  studio.prepend(menu);

  const sample = studio.querySelector(".cast-alert");
  function replay() {
    sample.dataset.tone = "legendary";
    sample.classList.remove("is-visible");
    void sample.offsetWidth;
    sample.classList.add("is-visible");
  }
  document.getElementById("replay-alert").addEventListener("click", replay);
  function showPanel() {
    const active = links.find(link => link.hash === location.hash) || links[0];
    menu.value = active.hash;
    for (const link of links) {
      if (link === active) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    }
    for (const panel of panels) panel.hidden = "#" + panel.id !== active.hash;
    document.getElementById("studio-requests").style.display = active === links[0] ? "flex" : "none";
    if (active.hash === "#studio-obs") replay();
    if (location.hash === active.hash) {
      document.querySelector(active.hash).scrollIntoView({ block: "start" });
    }
  }

  studio.addEventListener("submit", event => {
    if (event.defaultPrevented) return;
    const panel = event.target.closest(".studio-panel");
    if (!panel) return;
    const editor = event.target.closest(".case-editor");
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({
        panel: panel.id, editor: editor?.id, time: Date.now()
      }));
    } catch {}
  });

  window.addEventListener("hashchange", showPanel);
  let target;
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey));
    sessionStorage.removeItem(storageKey);
    if (saved && Date.now() - saved.time < 60000 && panels.some(p => p.id === saved.panel)) {
      if (!location.hash) history.replaceState(null, "", "#" + saved.panel);
      if (saved.editor && location.hash === "#" + saved.panel) target = document.getElementById(saved.editor);
    }
  } catch {}
  showPanel();
  if (target) window.addEventListener("load", () => {
    const more = target.parentElement.nextElementSibling?.querySelector(".expand-list-actions button");
    while (target.classList.contains("is-collapsed-item") && more && more.style.display !== "none") {
      const count = target.parentElement.querySelectorAll(".is-collapsed-item").length;
      more.click();
      if (count === target.parentElement.querySelectorAll(".is-collapsed-item").length) break;
    }
    target.scrollIntoView({ block: "start" });
  });

  function setupRename(editor) {
    const form = editor.querySelector(".case-rename");
    const button = editor.querySelector("[data-rename-case]");
    const title = form.elements.namedItem("title");
    function toggle(open) {
      form.hidden = !open;
      button.setAttribute("aria-expanded", String(open));
      form.reset();
      title.setCustomValidity("");
      if (open) title.focus();
      else button.focus();
    }
    button.addEventListener("click", () => toggle(form.hidden));
    form.querySelector("[data-cancel-rename]").addEventListener("click", () => toggle(false));
    form.addEventListener("keydown", event => {
      if (event.key === "Escape" && !event.isComposing) {
        event.preventDefault();
        toggle(false);
      }
    });
    title.addEventListener("input", () => {
      title.setCustomValidity(title.value.trim() ? "" : "Введите название кейса");
    });
    form.addEventListener("submit", event => {
      title.value = title.value.trim();
      if (title.value === title.defaultValue) {
        event.preventDefault();
        toggle(false);
      }
    });
  }

  studio.querySelectorAll(".case-editor").forEach(editor => {
    setupRename(editor);
    const price = editor.querySelector('[name="price"]');
    const output = editor.querySelector(".preview-price output");
    price.addEventListener("input", () => {
      output.value = price.validity.valid ? price.value : "—";
      output.closest(".preview-price").classList.toggle("draft", price.value !== price.defaultValue);
    });

    const rows = [...editor.querySelectorAll(".case-item-row")];
    if (rows.length > 1) setupOrder(editor, rows);
    const weights = rows.map(row => row.querySelector('[name="weight"]'));
    const batch = editor.querySelector("[data-save-weights]");
    if (batch) {
      batch.hidden = false;
      batch.addEventListener("formdata", event => {
        for (const input of weights) {
          event.formData.append("item_id", input.dataset.itemId);
          event.formData.append("weight", String(input.valueAsNumber));
          event.formData.append("original_weight", input.defaultValue);
        }
      });
    }
    const caption = editor.querySelector(".odds-caption span");
    const saved = rows.map(row => row.querySelector(".tabular").textContent);
    function calculate() {
      const changes = weights.filter(input => input.value !== input.defaultValue);
      const invalid = weights.some(input => !input.validity.valid);
      const total = weights.reduce((sum, input) => sum + input.valueAsNumber, 0);
      if (batch) batch.querySelector("button").disabled = invalid || !changes.length;
      caption.textContent = invalid ? "Укажите целый вес от 1 до 2147483647" :
        changes.length ? "Предпросмотр · сохраните состав, чтобы применить все веса" : "Шансы по сохранённым весам";
      rows.forEach((row, i) => {
        const chance = invalid ? 0 : weights[i].valueAsNumber * 100 / total;
        const text = invalid ? "—" : changes.length ? chance.toFixed(2) + "%" : saved[i];
        row.querySelector(".tabular").textContent = text;
        row.querySelector(".chance-bar-wrap").title = text;
        row.querySelector(".chance-bar-fill").style.width = chance + "%";
        row.classList.toggle("changed", changes.includes(weights[i]));
      });
    }
    weights.forEach(input => input.addEventListener("input", calculate));
    calculate();
    const type = editor.querySelector('[name="item_type"]');
    const amount = editor.querySelector('[name="currency_amount"]');
    function syncAmount() {
      amount.hidden = amount.disabled = type.value !== "currency";
      amount.required = !amount.disabled;
    }
    type.addEventListener("change", syncAmount);
    syncAmount();
  });

  function setupOrder(editor, rows) {
    const list = editor.querySelector(".case-items-editor-list");
    const note = editor.querySelector(".case-order-note");
    const key = "studio-order:" + studio.dataset.channel + ":" + editor.id;
    const byId = new Map(rows.map(row => [row.dataset.itemId, row]));
    try {
      const ids = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(ids)) {
        const ordered = ids.map(id => byId.get(id)).filter(Boolean);
        list.append(...new Set([...ordered, ...rows]));
      }
    } catch {}

    function updateButtons() {
      for (const row of rows) {
        row.querySelector('[data-move="-1"]').disabled = !row.previousElementSibling;
        row.querySelector('[data-move="1"]').disabled = !row.nextElementSibling;
      }
    }
    updateButtons();
    list.addEventListener("click", event => {
      const button = event.target.closest("[data-move]");
      if (!button) return;
      const row = button.closest(".case-item-row");
      if (button.dataset.move === "-1") row.previousElementSibling.before(row);
      else row.nextElementSibling.after(row);
      updateButtons();
      (button.disabled ? row.querySelector("[data-move]:enabled") : button).focus();
      try {
        localStorage.setItem(key, JSON.stringify(Array.from(list.children, item => item.dataset.itemId)));
      } catch {
        note.textContent = "Не удалось сохранить порядок. После перезагрузки он может измениться.";
      }
    });
  }

  const preview = document.getElementById("appearance-preview");
  const original = preview.style.backgroundImage;
  const banner = studio.querySelector('[name="banner_file"]');
  const remove = studio.querySelector('[name="remove_banner"]');
  let bannerUrl;
  function previewBanner() {
    if (bannerUrl) URL.revokeObjectURL(bannerUrl);
    const file = banner.files[0];
    bannerUrl = file && URL.createObjectURL(file);
    preview.style.backgroundImage = remove?.checked ? "none" : bannerUrl ?
      "linear-gradient(#10101a55,#10101ad9),url(" + bannerUrl + ")" : original;
  }
  banner.addEventListener("change", previewBanner);
  remove?.addEventListener("change", previewBanner);
})();
