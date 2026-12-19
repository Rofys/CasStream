import {render as drawTree} from '../winter/obs.js';

(() => {
  const root = document.querySelector('#obs-editor');
  const get = selector => root.querySelector(selector);
  const fields = root.querySelectorAll('[data-field]');
  const stage = get('.ob-stage');
  const alerts = get('[data-box=alerts]');
  const sample = get('.cast-alert');
  const replay = get('#replay-alert');
  const note = get('#ob-tree-state');
  const channel = encodeURIComponent(root.closest('.studio').dataset.channel);
  let playing, current, rotateAt, loading, active;
  sample.dataset.tone = 'legendary';
  replay.onclick = () => {
    clearTimeout(playing);
    sample.classList.remove('is-visible');
    void sample.offsetWidth;
    sample.classList.add('is-visible');
    playing = setTimeout(() => sample.classList.remove('is-visible'), 5200);
  };
  new ResizeObserver(() => {
    const scale = Math.min(alerts.clientWidth / 560, alerts.clientHeight / 210,
      alerts.classList.contains('ob-full') ? stage.clientWidth / 1920 : Infinity);
    get('.obs-card').style.transform = 'scale(' + scale + ')';
  }).observe(alerts);

  async function refreshTree() {
    if (!active || loading || document.hidden) return;
    loading = true;
    try {
      const options = {cache:'no-store', signal:AbortSignal.timeout(10000)};
      const response = await fetch('/api/cabinet/season', options);
      if (!response.ok) throw Error();
      const {season} = await response.json();
      if (!['active', 'paused'].includes(season?.status)) {
        current = null;
        get('#obs-toys').replaceChildren();
        get('.star').hidden = get('#obs-progress').hidden = true;
        note.textContent = 'Нет активного сезона';
        return;
      }
      if (current?.season_id !== season.season_id) current = null;
      let page = current?.tree_number || 1;
      const occupied = current?.trees.filter(t => t.occupied).map(t => t.tree_number) || [];
      if (occupied.length && (!occupied.includes(page) || Date.now() >= rotateAt)) {
        page = occupied[(occupied.indexOf(page) + 1) % occupied.length];
      }
      const result = await fetch('/api/channels/' + channel + '/seasons/' + season.season_id + '/tree?tree=' + page, options);
      if (!result.ok) {
        if (result.status === 404 || result.status === 422) current = null;
        throw Error();
      }
      const data = await result.json();
      if (current?.tree_number !== page) rotateAt = Date.now() + 15000;
      if (current?.version !== data.version || current?.tree_number !== page) {
        get('#obs-progress').hidden = false;
        drawTree(data, current);
        current = data;
      }
      note.textContent = '';
    } catch {
      note.textContent = 'Не удалось обновить ёлку. Повторяем автоматически.';
    } finally {
      loading = false;
    }
  }
  new ResizeObserver(() => {
    const visible = get('[data-box=tree]').clientWidth > 0;
    if (visible === active) return;
    active = visible;
    note.hidden = !active;
    refreshTree();
  }).observe(get('[data-box=tree]'));
  setInterval(refreshTree, 5000);
  const status = get('[role=status]');
  const visible = get('#ob-visible');
  const keys = ['alerts', 'tree'];
  const scale = {x:1920, width:1920, y:1080, height:1080};
  let saved, draft, selected = 'alerts', drag;
  const other = () => selected === 'alerts' ? 'tree' : 'alerts';
  const isFull = w => w.width === 1920 && w.height === 1080;
  const clamp = (n, min, max) => Math.max(min, Math.min(max, Math.round(n)));

  function restore() {
    draft = structuredClone(saved.widgets);
    for (const widget of Object.values(draft)) {
      for (const field in scale) widget[field] = Math.round(widget[field] * scale[field]);
      widget.width = clamp(widget.width, 1, 1920);
      widget.height = clamp(widget.height, 1, 1080);
      widget.x = clamp(widget.x, 0, 1920-widget.width);
      widget.y = clamp(widget.y, 0, 1080-widget.height);
    }
    render();
  }

  function render() {
    for (const key of keys) {
      const box = get('[data-box='+key+']');
      const w = draft[key];
      box.hidden = !w.visible;
      box.classList.toggle('ob-full', isFull(w));
      box.style.zIndex = w.z;
      box.style.left = w.x/1920*100+'%';
      box.style.top = w.y/1080*100+'%';
      box.style.width = w.width/1920*100+'%';
      box.style.height = w.height/1080*100+'%';
      box.setAttribute('aria-pressed', key === selected);
      get('[data-select='+key+']').setAttribute('aria-pressed', key === selected);
    }
    const w = draft[selected];
    replay.disabled = !draft.alerts.visible;
    replay.title = replay.disabled ? 'Включите уведомления на холсте' : '';
    visible.checked = w.visible;
    get('#ob-front').disabled = w.z > draft[other()].z;
    for (const input of fields) {
      const field = input.dataset.field;
      input.min = field === 'x' || field === 'y' ? 0 : 1;
      input.max = scale[field] - w[{x:'width', y:'height', width:'x', height:'y'}[field]];
      input.value = w[field];
    }
  }

  function change(values) {
    Object.assign(draft[selected], values);
    for (const input of fields) {
      const field = input.dataset.field;
      if (field in values) draft[selected][field] = clamp(values[field], +input.min, +input.max);
    }
    status.textContent = 'Есть несохранённые изменения';
    render();
  }

  // The legacy source fills the frame. Give its centered card room to move.
  function movable(w) {
    return selected === 'alerts' && isFull(w) ? {x:660, y:420, width:600, height:240} : w;
  }

  for (const input of fields) input.onchange = () => {
    if (input.value) change({[input.dataset.field]:input.valueAsNumber});
    else render();
  };
  visible.onchange = () => change({visible:visible.checked});
  get('#ob-front').onclick = () => {
    const back = draft[other()];
    const z = back.z;
    back.z = draft[selected].z;
    change({z});
  };
  for (const key of keys) {
    get('[data-select='+key+']').onclick = () => { selected = key; render(); };
    const box = get('[data-box='+key+']');
    box.onpointerdown = e => {
      if (drag || e.button !== 0 || get('fieldset').disabled) return;
      selected = key;
      render();
      box.setPointerCapture(e.pointerId);
      drag = {id:e.pointerId, x:e.clientX, y:e.clientY, size:e.target.hasAttribute('data-resize'), start:{...draft[key]}};
    };
    box.onlostpointercapture = () => { drag = null; };
    box.onpointermove = e => {
      if (drag?.id !== e.pointerId || selected !== key) return;
      const rect = stage.getBoundingClientRect();
      const dx = (e.clientX-drag.x)*1920/rect.width;
      const dy = (e.clientY-drag.y)*1080/rect.height;
      const w = drag.size ? drag.start : movable(drag.start);
      if (w !== drag.start) {
        drag.start = w;
        change(w);
      }
      change(drag.size ? {width:w.width+dx,height:w.height+dy} : {x:w.x+dx,y:w.y+dy});
    };
    box.onkeydown = e => {
      const delta = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
      if (!delta) return;
      e.preventDefault();
      selected = key;
      render();
      const w = movable(draft[key]);
      if (w !== draft[key]) change(w);
      const step = e.shiftKey ? 10 : 1;
      change({x:draft[key].x+delta[0]*step,y:draft[key].y+delta[1]*step});
    };
  }
  for (const button of root.querySelectorAll('[data-layout]')) button.onclick = () => {
    const left = button.dataset.layout === 'left';
    const solo = button.dataset.layout === 'solo';
    draft.alerts = {visible:true,x:solo?660:left?1272:48,y:48,width:600,height:240,z:2};
    draft.tree = {visible:!solo,x:left?48:1332,y:312,width:540,height:720,z:1};
    selected = solo ? 'alerts' : 'tree';
    change({});
  };

  function payload() {
    const widgets = structuredClone(draft);
    for (const w of Object.values(widgets)) {
      for (const field in scale) w[field] /= scale[field];
    }
    return {version:saved.version,widgets};
  }
  async function sync(save = false) {
    get('fieldset').disabled = true;
    get('#ob-retry').hidden = true;
    status.textContent = save ? 'Сохранение…' : 'Загрузка сцены…';
    try {
      const url = '/api/cabinet/overlay';
      let response = await fetch(url, save ? {
        method:'PUT', headers:{'Content-Type':'application/json',
          'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content},
        body:JSON.stringify(payload())
      } : {cache:'no-store'});
      const conflict = save && response.status === 409;
      if (conflict) response = await fetch(url, {cache:'no-store'});
      const data = await response.json();
      if (!response.ok) {
        status.textContent = data.error || 'Ошибка при обращении к серверу';
        return;
      }
      saved = data;
      if (conflict) {
        status.textContent = 'Сцена изменена в другой вкладке. Ваш черновик сохранён на холсте. Отмените изменения для загрузки новой версии или сохраните ещё раз для её замены.';
      } else {
        restore();
        status.textContent = save ? 'Сцена сохранена' : '';
      }
    } catch {
      status.textContent = 'Не удалось получить сцену. Проверьте соединение и повторите попытку.';
    } finally {
      get('fieldset').disabled = !saved;
      get('#ob-retry').hidden = !!saved;
    }
  }
  get('#ob-save').onclick = () => sync(true);
  get('#ob-reset').onclick = () => { restore(); status.textContent = ''; };
  get('#ob-retry').onclick = () => sync();
  sync();
})();
