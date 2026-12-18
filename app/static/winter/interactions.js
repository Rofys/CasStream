export function directory(root, base, open, locate) {
  const el = id => root.getElementById(id);
  const dialog = el('directory');
  const search = el('lookup');
  let pending, timer;
  function action(parent, label, fn) {
    const button = document.createElement('button');
    button.textContent = label;
    button.onclick = fn;
    parent.append(button);
  }
  async function load(page) {
    pending?.abort();
    const current = pending = new AbortController();
    const status = el('directory-status');
    status.textContent = 'Ищем участников…';
    const list = el('matches'), pages = el('pagination');
    list.replaceChildren();
    pages.replaceChildren();
    try {
      const params = new URLSearchParams({query:search.value.trim(),page});
      const response = await fetch(base+'/participants?'+params, {
        signal:AbortSignal.any([current.signal, AbortSignal.timeout(12000)])
      });
      const data = await response.json();
      if (current.signal.aborted) return;
      if (!response.ok) {
        status.textContent = data.error || 'Не удалось получить список.';
        action(pages,'Повторить',()=>load(page));
        return;
      }
      status.textContent = data.total ? 'Найдено: '+data.total+' · Страница '+page+' из '+data.pages : 'Нет участников';
      for (const person of data.participants) {
        const row = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = person.nickname;
        row.append(name);
        if (person.public_tree_number) {
          action(row,'Ёлка №'+person.public_tree_number+' · '+person.title,()=>{
            dialog.close();
            locate(person.public_tree_number, person.participant_id);
          });
        }
        action(row,'Личная ёлка',()=>{
          dialog.close();
          open(person.public_tree_number, person.participant_id);
        });
        list.append(row);
      }
      if (page>1) action(pages,'← Назад',()=>load(page-1));
      if (page<data.pages) action(pages,'Вперёд →',()=>load(page+1));
      dialog.scrollTop = 0;
    } catch {
      if (current.signal.aborted) return;
      status.textContent = 'Не удалось загрузить список.';
      action(pages,'Повторить',()=>load(page));
    }
  }
  search.oninput = () => {
    pending?.abort();
    clearTimeout(timer);
    timer = setTimeout(()=>load(1),300);
  };
  el('directory-close').onclick = ()=>dialog.close();
  dialog.onclose = ()=>{ clearTimeout(timer); pending?.abort(); };
  return () => { dialog.showModal(); load(1); };
}

// Keep the original button under capture until pointerup, including on touchscreens.
export function draggable(node, tree, free, move, feedback, pause) {
  node.classList.add('movable');
  node.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0 || !free.length) return;
    const id = event.pointerId;
    const rect = tree.getBoundingClientRect();
    const targets = [];
    let active = false, target;
    node.setPointerCapture(id);
    function drag(e) {
      if (e.pointerId !== id) return;
      if (!active) {
        if (Math.hypot(e.clientX-event.clientX,e.clientY-event.clientY)<6) return;
        active = true;
        pause(true);
        node.classList.add('dragging');
        for (const slot of free) {
          const marker = document.createElement('span');
          marker.className = 'drop-marker';
          marker.style.left = slot.x*100+'%';
          marker.style.top = slot.y*100+'%';
          tree.append(marker);
          targets.push({slot,marker});
        }
      }
      const x = e.clientX-rect.left, y = e.clientY-rect.top;
      node.style.transform = 'translate('+(e.clientX-event.clientX)+'px,'+(e.clientY-event.clientY)+'px)';
      target = null;
      let distance = Math.max(19,rect.width*.075);
      for (const {slot} of targets) {
        const d = Math.hypot(x-slot.x*rect.width,y-slot.y*rect.height);
        if (d<distance) { target = slot; distance = d; }
      }
      for (const {slot,marker} of targets) marker.classList.toggle('over',slot===target);
    }
    function finish(e) {
      if (e.pointerId!==id) return;
      node.onpointermove = node.onpointerup = node.onpointercancel = node.onlostpointercapture = null;
      if (!active) return;
      pause(false);
      for (const {marker} of targets) marker.remove();
      node.classList.remove('dragging');
      node.style.transform = '';
      const block = click => click.stopImmediatePropagation();
      node.addEventListener('click',block,{capture:true,once:true});
      setTimeout(()=>node.removeEventListener('click',block,true),350);
      if (e.type==='pointerup' && target) move(target.slot_id);
      else feedback('Игрушка осталась на прежней ветке. Выберите свободное место.');
    }
    node.onpointermove = drag;
    node.onpointerup = node.onpointercancel = node.onlostpointercapture = finish;
  };
}
