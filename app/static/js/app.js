document.addEventListener("DOMContentLoaded", function () {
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
