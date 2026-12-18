// Effects are scoped to one tree. Only decorate buttons; never replace the hit target.
export function createEffects(root) {
  const tree = root.getElementById('tree');
  const scene = root.querySelector('.scene');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const still = () => reduced.matches || scene.classList.contains('still');
  const dragging = node => node.classList.contains('dragging');
  const notice = document.createElement('div');
  notice.className = 'winter-celebration';
  notice.setAttribute('role', 'status');
  notice.setAttribute('aria-atomic', 'true');
  tree.parentElement.append(notice);

  const timers = new WeakMap();
  function mark(node, name, duration) {
    clearTimeout(timers.get(node));
    node.classList.remove('winter-swing', 'winter-arrival', 'winter-found');
    node.classList.add(name);
    timers.set(node, setTimeout(() => {
      node.classList.remove(name);
      timers.delete(node);
    }, duration));
  }

  function sparkle(node) {
    if (still()) return;
    const burst = document.createElement('span');
    burst.className = 'winter-burst';
    burst.setAttribute('aria-hidden', 'true');
    for (let n = 0; n < 9; n++) {
      const spark = document.createElement('span');
      const angle = n * 2 * Math.PI / 9;
      const distance = n % 2 ? 880 : 640;
      spark.style.setProperty('--dx', Math.cos(angle) * distance + '%');
      spark.style.setProperty('--dy', Math.sin(angle) * distance + '%');
      spark.style.animationDelay = (n % 3) * 55 + 90 + 'ms';
      burst.append(spark);
    }
    node.append(burst);
    setTimeout(() => burst.remove(), 1150);
  }

  let pending = 0;
  let previousX;
  tree.addEventListener('pointerleave', () => {
    previousX = undefined;
    cancelAnimationFrame(pending);
    pending = 0;
  });
  tree.addEventListener('pointermove', event => {
    if (event.pointerType !== 'mouse' || event.buttons || pending || still()) return;
    const {clientX, clientY} = event;
    pending = requestAnimationFrame(() => {
      pending = 0;
      if (still() || tree.querySelector('.dragging')) return;
      const direction = clientX < previousX ? -1 : 1;
      previousX = clientX;
      const nearby = [];
      for (const node of tree.querySelectorAll('#branches button:not(.slot)')) {
        if (timers.has(node) || !node.querySelector('i')) continue;
        const {left, top, width, height} = node.getBoundingClientRect();
        const distance = Math.hypot(clientX - left - width / 2, clientY - top - height / 2);
        if (distance < width * 1.65) nearby.push([node, 1 - distance / (width * 1.65)]);
      }
      for (const [node, force] of nearby) {
        node.style.setProperty('--swing', direction * (4 + 13 * force) + 'deg');
        mark(node, 'winter-swing', 1250);
      }
    });
  }, {passive:true});

  let dismiss;
  return {
    arrive(node) {
      if (!node || dragging(node) || still()) return;
      mark(node, 'winter-arrival', 1250);
      sparkle(node);
    },
    celebrate(text) {
      if (!text) return;
      clearTimeout(dismiss);
      notice.textContent = text;
      for (const animation of notice.getAnimations()) animation.currentTime = 0;
      dismiss = setTimeout(() => { notice.textContent = ''; }, 5000);
    },
    highlight(node) {
      if (!node || dragging(node)) return;
      mark(node, 'winter-found', 3400);
      sparkle(node);
      node.focus({preventScroll:true});
      node.scrollIntoView({block:'center', behavior:still() ? 'instant' : 'smooth'});
    }
  };
}
