(function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = meta ? meta.getAttribute("content") : "";

  if (csrfToken && window.fetch) {
    const origFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      const opts = Object.assign({}, init || {});
      const method = (opts.method || "GET").toUpperCase();
      if (!["GET", "HEAD", "OPTIONS", "TRACE"].includes(method)) {
        const url = typeof input === "string" ? input : (input && input.url) || "";
        let isSameOrigin = false;
        if (!url) {
          isSameOrigin = true;
        } else {
          try {
            const resolved = new URL(url, window.location.origin);
            isSameOrigin = resolved.origin === window.location.origin;
          } catch (e) {
            isSameOrigin = false;
          }
        }
        if (isSameOrigin) {
          const headers = new Headers(opts.headers || {});
          if (!headers.has("X-CSRFToken")) {
            headers.set("X-CSRFToken", csrfToken);
          }
          opts.headers = headers;
        }
      }
      return origFetch(input, opts);
    };
  }

  // Keep the same key after a lost response, including a manual retry on this page.
  const pending = new Map();
  window.postGameOperation = async function (url, params) {
    const key = JSON.stringify([url, params]);
    if (!pending.has(key)) {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      pending.set(key, Array.from(bytes, b => b.toString(16).padStart(2, "0")).join(""));
    }
    const body = JSON.stringify({ ...params, request_id: pending.get(key) });
    for (let attempt = 0; attempt < 2; attempt++) {
      const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = controller ? setTimeout(function () { controller.abort(); }, 15000) : null;
      try {
        const res = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body,
          signal: controller ? controller.signal : undefined
        });
        const data = await res.json();
        if (res.status < 500) pending.delete(key);
        return { res, data };
      } catch (error) {
        if (attempt) throw error;
      } finally {
        if (timer) clearTimeout(timer);
      }
    }
  };

  const TOAST_ICONS = {
    success: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><path d="M4.5 10.5l3.5 3.5 7.5-8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    error: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><circle cx="10" cy="10" r="7.5"/><path d="M12.5 7.5l-5 5M7.5 7.5l5 5" stroke-linecap="round"/></svg>',
    info: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><circle cx="10" cy="10" r="7.5"/><path d="M10 9v4M10 6.5h.01" stroke-linecap="round"/></svg>',
    warning: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 3.2L17.5 16.5H2.5L10 3.2z" stroke-linejoin="round"/><path d="M10 8.5v3.5M10 14h.01" stroke-linecap="round"/></svg>',
  };

  function showToast(category, message, durationMs, action) {
    const container = document.getElementById("toast-container");
    if (!container || !message) return;

    const safeCat = ["success", "error", "info", "warning"].includes(category) ? category : "info";
    const toast = document.createElement("div");
    toast.className = "toast toast-" + safeCat;
    toast.setAttribute("role", "status");

    const iconWrap = document.createElement("span");
    iconWrap.className = "toast-icon";
    iconWrap.innerHTML = TOAST_ICONS[safeCat] || TOAST_ICONS.info;

    const bodyWrap = document.createElement("div");
    bodyWrap.className = "toast-body";

    const text = document.createElement("span");
    text.className = "toast-message";
    text.textContent = message;
    bodyWrap.appendChild(text);

    if (action && action.href && action.label) {
      const actionLink = document.createElement("a");
      actionLink.className = "toast-action-link";
      actionLink.href = action.href;
      actionLink.textContent = action.label;
      bodyWrap.appendChild(actionLink);
    }

    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Закрыть");
    close.innerHTML = "&times;";

    const progress = document.createElement("div");
    progress.className = "toast-progress";
    const ttl = durationMs || (action ? 6500 : 4200);
    progress.style.animationDuration = ttl + "ms";

    let timer;
    let remaining = ttl;
    let started;
    const pauses = new Set();
    function pause(reason) {
      if (!pauses.size) {
        clearTimeout(timer);
        remaining -= performance.now() - started;
        progress.style.animationPlayState = "paused";
      }
      pauses.add(reason);
    }
    function resume(reason) {
      pauses.delete(reason);
      if (removed || pauses.size) return;
      clearTimeout(timer);
      started = performance.now();
      timer = setTimeout(dismiss, Math.max(0, remaining));
      progress.style.animationPlayState = "running";
    }
    let removed = false;
    function dismiss() {
      if (removed) return;
      removed = true;
      clearTimeout(timer);
      toast.classList.add("is-leaving");
      setTimeout(function () {
        if (toast.parentNode) toast.parentNode.removeChild(toast);
      }, 220);
    }

    close.addEventListener("click", dismiss);
    toast.appendChild(iconWrap);
    toast.appendChild(bodyWrap);
    toast.appendChild(close);
    toast.appendChild(progress);
    container.appendChild(toast);

    toast.addEventListener("mouseenter", () => pause("mouse"));
    toast.addEventListener("mouseleave", () => resume("mouse"));
    toast.addEventListener("focusin", () => pause("focus"));
    toast.addEventListener("focusout", event => {
      if (!toast.contains(event.relatedTarget)) resume("focus");
    });
    resume();
  }

  function animateValue(el, fromVal, toVal, duration) {
    if (!el) return;
    const start = Number(fromVal) || 0;
    const end = Number(toVal) || 0;
    if (start === end || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      el.textContent = end.toLocaleString("ru-RU");
      return;
    }
    const dur = duration || 450;
    const startTime = performance.now();
    function step(now) {
      const t = Math.max(0, Math.min(1, (now - startTime) / dur));
      const eased = 1 - Math.pow(1 - t, 3);
      const current = Math.round(start + (end - start) * eased);
      el.textContent = current.toLocaleString("ru-RU");
      if (t < 1) {
        requestAnimationFrame(step);
      } else {
        el.textContent = end.toLocaleString("ru-RU");
      }
    }
    requestAnimationFrame(step);
  }

  function syncSwitcherBalance(newBalance) {
    const sel = document.getElementById("channel-currency-switcher");
    if (!sel || newBalance === undefined || newBalance === null) return;
    const opt = sel.options[sel.selectedIndex];
    if (!opt) return;
    opt.textContent = opt.textContent.replace(/\(\s*-?[\d\s\u00a0]+\s*\)/, "(" + newBalance + ")");
  }

  window.CasToast = { show: showToast };
  window.showToast = showToast;
  window.CasAnimateNumber = animateValue;
  window.CasSyncSwitcherBalance = syncSwitcherBalance;

  document.addEventListener("DOMContentLoaded", function () {
    if (csrfToken) {
      document.querySelectorAll("form").forEach(function (form) {
        const method = (form.getAttribute("method") || "GET").toUpperCase();
        if (method === "POST" && !form.querySelector('input[name="csrf_token"]')) {
          const input = document.createElement("input");
          input.type = "hidden";
          input.name = "csrf_token";
          input.value = csrfToken;
          form.appendChild(input);
        }
      });
    }

    const navToggle = document.getElementById("nav-toggle");
    const navMenu = document.getElementById("nav-menu");
    if (navToggle && navMenu) {
      navToggle.addEventListener("click", function () {
        const open = navMenu.classList.toggle("is-open");
        navToggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
      function closeNavigation() {
        navMenu.classList.remove("is-open");
        navToggle.setAttribute("aria-expanded", "false");
      }
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && navMenu.classList.contains("is-open")) {
          closeNavigation();
          navToggle.focus();
        }
      });
      document.addEventListener("click", (event) => {
        if (!navToggle.contains(event.target) &&
            (!navMenu.contains(event.target) || event.target.closest("a"))) {
          closeNavigation();
        }
      });
    }

    const flashData = document.getElementById("flash-data");
    if (flashData) {
      let messages = [];
      try {
        messages = JSON.parse(flashData.dataset.messages || "[]");
      } catch (e) {
        messages = [];
      }
      messages.forEach(function (item) {
        showToast(item[0], item[1]);
      });
    }

    initExpandableLists();
  });

  function initExpandableLists() {
    document.querySelectorAll("[data-expandable-list]").forEach(function (container) {
      const initial = parseInt(container.dataset.initial || "5", 10);
      const step = parseInt(container.dataset.step || "10", 10);
      const items = Array.from(container.children);
      if (items.length <= initial) return;

      let visibleCount = initial;

      const bar = document.createElement("div");
      bar.className = "expand-list-bar";

      const meta = document.createElement("span");
      meta.className = "expand-list-meta";

      const actions = document.createElement("div");
      actions.className = "expand-list-actions";

      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.className = "btn btn-secondary btn-sm";

      const collapseBtn = document.createElement("button");
      collapseBtn.type = "button";
      collapseBtn.className = "btn btn-ghost btn-sm";
      collapseBtn.textContent = "Свернуть";

      actions.appendChild(moreBtn);
      actions.appendChild(collapseBtn);
      bar.appendChild(meta);
      bar.appendChild(actions);

      const anchor = container.closest(".table-wrap") || container;
      if (anchor.parentNode) {
        anchor.parentNode.insertBefore(bar, anchor.nextSibling);
      }

      function render() {
        items.forEach(function (item, idx) {
          item.classList.toggle("is-collapsed-item", idx >= visibleCount);
        });
        const remaining = items.length - visibleCount;
        meta.textContent = "Показано " + visibleCount + " из " + items.length;
        if (remaining > 0) {
          const nextBatch = Math.min(step, remaining);
          moreBtn.style.display = "inline-flex";
          moreBtn.textContent = "Раскрыть больше (+" + nextBatch + ")";
        } else {
          moreBtn.style.display = "none";
        }
        collapseBtn.style.display = visibleCount > initial ? "inline-flex" : "none";
      }

      moreBtn.addEventListener("click", function () {
        if (window.CasSound) window.CasSound.playClick();
        visibleCount = Math.min(items.length, visibleCount + step);
        render();
      });

      collapseBtn.addEventListener("click", function () {
        if (window.CasSound) window.CasSound.playClick();
        visibleCount = initial;
        render();
      });

      render();
    });
  }
})();
