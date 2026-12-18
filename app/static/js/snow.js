(() => {
  const button = document.getElementById('snow-toggle');
  const key = 'casstream.snow';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const layer = document.createElement('div');
  layer.id = 'site-snow';
  layer.setAttribute('aria-hidden', 'true');
  let preference;
  try { preference = localStorage.getItem(key); } catch {}

  function render() {
    const enabled = preference == null ? !reduced.matches : preference === 'on';
    button.disabled = false;
    button.setAttribute('aria-pressed', String(enabled));
    button.title = enabled ? 'Выключить снег' : 'Включить снег';
    if (!enabled || document.hidden) {
      layer.remove();
      return;
    }
    if (!layer.childElementCount) {
      for (let i = 0; i < 30; i++) {
        const flake = document.createElement('span');
        const duration = 17 + Math.random() * 16;
        flake.style.left = ((i * 61.803 + Math.random() * 3) % 100) + '%';
        flake.style.opacity = 0.18 + Math.random() * 0.32;
        flake.style.setProperty('--size', (1.4 + Math.random() * 1.8) + 'px');
        flake.style.setProperty('--drift', (Math.random() * 90 - 45) + 'px');
        flake.style.animationDuration = duration + 's';
        flake.style.animationDelay = -Math.random() * duration + 's';
        layer.append(flake);
      }
    }
    if (!layer.isConnected) document.body.append(layer);
  }

  button.onclick = () => {
    preference = button.getAttribute('aria-pressed') === 'true' ? 'off' : 'on';
    try { localStorage.setItem(key, preference); } catch {}
    render();
  };
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) {
      preference = event.newValue;
      render();
    }
  });
  document.addEventListener('visibilitychange', render);
  reduced.addEventListener('change', render);
  render();
})();
