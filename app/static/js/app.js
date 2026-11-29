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
        const isSameOrigin = !url || url.startsWith("/") || url.startsWith(window.location.origin);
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

  document.addEventListener("DOMContentLoaded", function () {
    if (csrfToken) {
      document.querySelectorAll("form").forEach(function (form) {
        const method = (form.getAttribute("method") || "GET").toUpperCase();
        if (method === "POST" && !form.querySelector('input[name="csrf_token"]')) {
          const hidden = document.createElement("input");
          hidden.type = "hidden";
          hidden.name = "csrf_token";
          hidden.value = csrfToken;
          form.appendChild(hidden);
        }
      });
    }

    const container = document.getElementById("toast-container");
    const flashData = document.getElementById("flash-data");
    if (!container) return;

    function showToast(category, message) {
      const toast = document.createElement("div");
      toast.className = "toast toast-" + (category || "info");
      const text = document.createElement("span");
      text.textContent = message;
      const close = document.createElement("button");
      close.className = "toast-close";
      close.innerHTML = "&times;";
      close.addEventListener("click", function () { toast.remove(); });
      toast.appendChild(text);
      toast.appendChild(close);
      container.appendChild(toast);
      setTimeout(function () { toast.remove(); }, 4000);
    }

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
  });
})();
