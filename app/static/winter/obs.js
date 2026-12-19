import {paintToy} from './toy.js';

const stage = document.querySelector('.overlay-stage');
const card = document.querySelector('.obs-card');
const tree = document.querySelector('#obs-tree');

function layout(node, widget) {
  Object.assign(node.style, {
    left: widget.x * 100 + '%', top: widget.y * 100 + '%',
    width: widget.width * 100 + '%', height: widget.height * 100 + '%',
    zIndex: widget.z
  });
}

let authorTimer;

export function render(data, previous) {
  const effects = new Set(data.goals.filter(g => g.reached).map(g => g.reward));
  tree.querySelector('.star').hidden = !effects.has('star');
  const toys = document.createDocumentFragment();
  if (effects.has('lights')) {
    for (let row = 0; row < 3; row++) {
      for (let i = 0; i <= 8; i++) {
        const light = document.createElement('span');
        light.className = 'obs-light';
        light.style.left = 50 + (i - 4) * (4 + row * 2) + '%';
        light.style.top = 27 + row * 20 + 6 * Math.sin(i * Math.PI / 8) + '%';
        light.style.animationDelay = -i * .27 + 's';
        toys.append(light);
      }
    }
  }
  for (const entry of data.placements) {
    const slot = data.slots.find(s => s.slot_id === entry.slot_id);
    if (!slot) continue;
    const icon = document.createElement('span');
    icon.className = 'obs-toy';
    icon.title = entry.nickname;
    icon.onclick = () => {
      clearTimeout(authorTimer);
      progress.textContent = entry.nickname;
      authorTimer = setTimeout(() => { progress.textContent = labelText; }, 3000);
    };
    if (previous?.tree_number === data.tree_number &&
        !previous.placements.some(p => p.id === entry.id)) icon.classList.add('obs-new');
    icon.style.left = slot.x * 100 + '%';
    icon.style.top = slot.y * 100 + '%';
    paintToy(icon, entry.design);
    toys.append(icon);
  }
  document.querySelector('#obs-toys').replaceChildren(toys);
  const next = data.goals.filter(g => !g.reached).sort((a,b) => a.threshold - b.threshold)[0];
  const progress = document.querySelector('#obs-progress');
  clearTimeout(authorTimer);
  const page = data.tree_count > 1 ? 'Ёлка ' + data.tree_number + ' · ' : '';
  const label = {star:'Звезда', lights:'Гирлянда', souvenir:'Сувенир'};
  progress.textContent = page + (next
    ? (label[next.reward] || 'Цель') + '  ' + data.participants + ' / ' + next.threshold
    : 'Участников  ' + data.participants);
  progress.style.setProperty('--progress', (next ? Math.min(100, data.participants * 100 / next.threshold) : 100) + '%');
  const labelText = progress.textContent;
  tree.hidden = false;
}

async function request(url, headers, stop) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(url, {headers, signal:controller.signal, cache:'no-store', referrerPolicy:'no-referrer'});
    if (response.status === 403) stop();
    if (!response.ok && response.status !== 304) throw response.status;
    return {
      data:response.status === 304 ? null : await response.json(),
      tag:response.headers.get('ETag')
    };
  } finally {
    clearTimeout(timeout);
  }
}

export function start({sceneUrl, treeUrl, overlayToken, setAlerts, stop, stopped}) {
  let fullFrame = true;
  function fit() {
    // Preserve native alert size for legacy full-frame configurations.
    const scale = Math.min(stage.clientWidth / 560, stage.clientHeight / 210, fullFrame ? 1 : Infinity);
    card.style.transform = 'scale(' + scale + ')';
  }
  new ResizeObserver(fit).observe(stage);
  let current = null, rotateAt = 0, target = null, loading = false;
  const pages = new Map();

  async function refresh() {
    if (loading || !target || stopped()) return;
    const season = target.season_id;
    const occupied = current?.trees.filter(t => t.occupied).map(t => t.tree_number) || [];
    let page = current?.tree_number || 1;
    if (page > target.tree_count) page = 1;
    else if (occupied.length && (!occupied.includes(page) || Date.now() >= rotateAt)) {
      page = occupied[(occupied.indexOf(page) + 1) % occupied.length];
    }
    if (current?.tree_number === page && current.version === target.tree_version) return;
    loading = true;
    const cached = pages.get(page);
    try {
      const result = await request(treeUrl.replace('{season_id}', season) + '?tree=' + page,
        cached?.tag ? {'If-None-Match':cached.tag} : {}, stop);
      if (stopped() || target?.season_id !== season) return;
      const data = result.data || cached.data;
      if (data.version < target.tree_version || !['active','paused'].includes(data.status)) return;
      if (result.data) pages.set(page, result);
      if (current?.tree_number !== page) rotateAt = Date.now() + 15000;
      render(data, current);
      current = data;
      if (!data.placements.length && data.trees.some(t => t.occupied)) {
        tree.hidden = true;
        setTimeout(refresh, 0);
      }
    } catch (error) {
      if (error === 404) {
        current = null;
        tree.hidden = true;
        pages.clear();
      }
    } finally {
      loading = false;
    }
  }

  let pending = false;
  async function poll() {
    if (stopped()) return clearInterval(timer);
    if (pending) return;
    pending = true;
    try {
      const {data} = await request(sceneUrl, {'X-Overlay-Token':overlayToken}, stop);
      if (stopped()) return;
      const widgets = data.scene.widgets;
      fullFrame = widgets.alerts.width === 1 && widgets.alerts.height === 1;
      layout(stage, widgets.alerts);
      setAlerts(widgets.alerts);
      layout(tree, widgets.tree);
      if (!widgets.tree.visible || !data.season_id || target?.season_id !== data.season_id) {
        tree.hidden = true;
        pages.clear();
        current = null;
      }
      target = widgets.tree.visible && data.season_id ? data : null;
      refresh();
    } catch (error) {
      if (error === 404) {
        target = current = null;
        pages.clear();
        tree.hidden = true;
      }
      // Keep transient scene failures independent of the event cursor.
    } finally {
      pending = false;
    }
  }
  const timer = setInterval(poll, 2500);
  poll();
}
