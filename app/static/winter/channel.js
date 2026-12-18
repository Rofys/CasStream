import { createEffects } from './effects.js';
import { directory, draggable } from './interactions.js';
import { paintToy } from './toy.js';

(() => {
const host = document.getElementById('winter-channel');
const root = host.shadowRoot;
const el = id => root.getElementById(id);
const {slug, season_id} = JSON.parse(host.dataset.season);
const base = '/api/channels/' + encodeURIComponent(slug) + '/seasons/' + season_id;
let archived = host.dataset.archive === '1';
let visitSent = false;
const member = host.dataset.member === '1';
const scene = root.querySelector('.scene');
const effects = createEffects(root);
let moving = null, dragging = false, focusPerson = null, unlocked, suggestedSlot;
const showDirectory = directory(root,base,(page,id)=>openTree(page || number,id),locate);
function locate(page,id) {
  openTree(page);
  focusPerson = id;
}
function position(node,x,y){
  node.style.left=x+'%';
  node.style.top=y+'%';
}
for(let row=0; row<5; row++){
  const count=7+row*3;
  for(let n=0;n<count;n++){
    const t=n/(count-1);
    const bulb=document.createElement('b');
    position(bulb,50+(t-.5)*(29+row*10),22+row*14+5*Math.sin(Math.PI*t));
    bulb.style.animationDelay=-(n*1.3%2)+'s';
    el('tree').append(bulb);
  }
}
function button(parent,label,click,design){
  const node=document.createElement('button');
  node.textContent=label;
  node.onclick=click;
  if(design!==undefined){
    const icon=document.createElement('i');
    paintToy(icon, design);
    node.prepend(icon);
  }
  el(parent).append(node);
  return node;
}
function motion(still){
  scene.classList.toggle('still',still);
  el('motion').textContent=still?'Включить движение':'Остановить движение';
}
motion(matchMedia('(prefers-reduced-motion: reduce)').matches);
el('motion').onclick=()=>motion(!scene.classList.contains('still'));

let tree, me, tag, timer, controller, writing = false, choosing = false;
let number = 1, visitor = null, selected = null;
const info = message => { el('info').textContent = message; };

const rewards = {lights:'Гирлянда', star:'Звезда на ёлке', souvenir:'Сувенир каждому участнику'};
let commonTag, awarded = false;
function showGoals({participants, goals, status, placements_enabled}) {
  for (const reward of ['lights','star']) {
    const goal = goals.find(g=>g.reward === reward);
    scene.classList.toggle(reward + '-on', !goal || goal.reached);
  }
  el('goals').hidden = !goals.length;
  const list = el('milestones');
  list.replaceChildren();
  for (const goal of goals) {
    const row = document.createElement('div');
    row.dataset.reward = goal.reward;
    row.className = goal.reached ? 'achieved' : '';
    const title = document.createElement('span');
    title.textContent = rewards[goal.reward];
    const value = document.createElement('strong');
    value.textContent = goal.reached ? '✓ ' + goal.threshold : participants + ' / ' + goal.threshold;
    const bar = document.createElement('progress');
    bar.max = goal.threshold;
    bar.value = Math.min(participants,goal.threshold);
    bar.setAttribute('aria-label', title.textContent);
    row.append(title,value,bar);
    list.append(row);
  }
  const next = goals.find(goal=>!goal.reached);
  const souvenir = goals.some(goal=>goal.reward==='souvenir' && goal.reached);
  const received = souvenir && !!me?.participant_id;
  let summary = next ? 'До следующей цели осталось участников: ' + (next.threshold - participants) :
    'Все цели достигнуты!';
  if (status === 'closed' && next) summary = 'Сезон завершён. Достигнуто целей: ' + goals.filter(g=>g.reached).length + ' из ' + goals.length + '.';
  if (received) summary += ' Ваш сувенир уже в коллекции.';
  else if (souvenir && placements_enabled) summary += ' Повесьте игрушку, чтобы получить сувенир.';
  if (el('goal-status').textContent !== summary) el('goal-status').textContent = summary;
  if (el('show-reward')) el('show-reward').hidden = !received;
  if (received && !awarded) document.dispatchEvent(new Event('winter-collection-refresh'));
  const reached = goals.filter(g=>g.reached).map(g=>g.reward);
  if (unlocked) {
    const fresh = reached.filter(key=>!unlocked.includes(key));
    if (received && !awarded) effects.celebrate('Сувенир сезона уже в вашей коллекции!');
    else if (fresh.length) effects.celebrate('Цель достигнута! ' + fresh.map(key=>rewards[key]).join(' · '));
  }
  unlocked = reached;
  awarded = received;
}
el('show-reward')?.addEventListener('click',()=>{
  if (!document.getElementById('ws-collection')) return location.assign('/cabinet?tab=inventory#viewer-toys');
  document.getElementById('ws-collection').click();
  document.getElementById('winter-shop').scrollIntoView({block:'center'});
});

async function request(path, options = {}) {
  const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
  const response = await fetch(base + path, {signal, ...options});
  if (response.status === 304) return {};
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error), data, {status:response.status});
  return {data, etag:response.headers.get('ETag')};
}

function openTree(page, person = null, keepMode = false) {
  if (writing) return;
  focusPerson = null;
  if (!keepMode) { moving = null; selected = null; choosing = false; }
  number = page;
  visitor = person;
  tree = tag = null;
  refresh();
}

function moveTo(id, slot) {
  if (visitor) return mutate('PATCH','/me/placements/'+id,{slot_id:slot},'Игрушка перемещена.');
  return mutate('PUT','/me/main',{placement_id:id,public_slot_id:slot,public_tree_number:number},'Главная игрушка перемещена.');
}

function editControls(placement, own) {
  if (!placement || !me.actions.includes('move')) return;
  if (moving) {
    button('edits','Отмена переноса',()=>{ moving=null; render(tree); });
    return;
  }
  button('edits',own?'Переместить':'Переместить мой шар',()=>{
    moving = placement.id;
    choosing = false;
    render(tree);
    el('tree').scrollIntoView({block:'center'});
  });
  const spare = me.items.filter(i=>!me.placements.some(p=>p.item_id===i.item_id));
  if (!me.actions.includes('replace') || !spare.length) return;
  const box = document.createElement('details');
  const label = document.createElement('summary');
  label.textContent = 'Заменить игрушку';
  box.append(label);
  el('edits').append(box);
  for (const item of spare) {
    const option = button('edits',item.title,()=>mutate('PATCH','/me/placements/'+placement.id,
      {item_id:item.item_id},'Игрушка заменена. Прежняя осталась в коллекции.'),item.design);
    box.append(option);
  }
}

function grove() {
  const box = el('grove');
  if (visitor) return;
  const select = document.createElement('select');
  select.setAttribute('aria-label','Выбор общей ёлки');
  for (const t of tree.trees) {
    const free = t.capacity - t.occupied;
    select.add(new Option('Ёлка №'+t.tree_number+' · '+t.occupied+' / '+t.capacity+
      (free ? ' · свободно '+free : ' · заполнена'),t.tree_number));
  }
  select.value = number;
  select.disabled = tree.tree_count === 1;
  select.onchange = ()=>openTree(Number(select.value),null,true);
  box.append(select);
  const available = tree.trees.find(t=>t.occupied<t.capacity);
  if (available && tree.placements.length===tree.slots.length) {
    button('grove','Свободные ветки → №'+available.tree_number,()=>openTree(available.tree_number,null,true));
  }
}

function participantCard() {
  const card = el('participant-card');
  if (!visitor) return;
  const name = document.createElement('strong');
  name.textContent = tree.nickname;
  const main = tree.placements.find(p=>p.id===tree.main_placement_id);
  const description = document.createElement('p');
  description.textContent = 'Игрушек: '+tree.placements.length+(main?' · Главная: '+main.title:'');
  card.append(name,description);
  if (tree.placements.length) {
    const toys = document.createElement('div');
    toys.className = 'card-toys';
    for (const p of tree.placements) {
      const icon = document.createElement('i');
      paintToy(icon,p.design);
      icon.title = p.title;
      icon.setAttribute('role','img');
      icon.setAttribute('aria-label',p.title);
      toys.append(icon);
    }
    card.append(toys);
  }
  if (tree.public_tree_number) button('participant-card','Показать на ёлке №'+tree.public_tree_number,
    ()=>locate(tree.public_tree_number,visitor));
}

function render(previous, notice) {
  for (const id of ['branches','pages','items','actions','edits','grove','participant-card']) el(id).replaceChildren();
  el('heading').textContent = visitor ? tree.nickname : 'Ёлка канала';
  el('count').textContent = visitor ? 'ЛИЧНАЯ ЁЛКА' : 'УЧАСТНИКОВ · ' + tree.participants;
  el('title').textContent = visitor ? 'Игрушки зрителя' : 'Общая ёлка' + (tree.tree_count > 1 ? ' №' + number : '');
  grove();
  participantCard();
  if (visitor) button('pages','К общей ёлке',()=>openTree(number));
  else if (me?.main_placement_id) button('pages','Моя ёлка',()=>openTree(number,me.participant_id));
  if (me?.public_tree_number) button('pages','Найти мой шар',()=>locate(me.public_tree_number,me.participant_id));
  button('pages','Участники',showDirectory);
  const own = visitor && visitor === me?.participant_id;
  const item = me?.items.find(i=>i.item_id === selected);
  const placed = item && me.placements.find(p=>p.item_id === selected);
  const canPlace = me?.pilot.allowed && me.actions.includes('place');
  const red = me?.items.find(i=>i.design==='red');
  const free = me?.free_available || (red && !me.placements.some(p=>p.item_id===red.item_id));
  let message = visitor ? 'Нажмите на игрушку, чтобы узнать её название.' :
    'Нажмите на шар, чтобы увидеть ёлку зрителя.';
  if (!visitor && !tree.placements_enabled) {
    message = tree.status==='closed' ? 'Сезон завершён.' : 'Размещение игрушек сейчас недоступно.';
  } else if (me?.pilot.allowed === false) {
    message = 'Участие доступно только зрителям пилотной группы.';
  } else if (placed && own) {
    const main = placed.id === me.main_placement_id;
    message = item.title + (main ? ' · Главная игрушка' : ' · На личной ёлке');
    if (!main && me.actions.includes('set_main')) {
      button('actions','На общую ёлку',()=>mutate('PUT','/me/main',{placement_id:placed.id},'Главная игрушка изменена.'));
    }
    if (me.actions.includes('remove')) {
      button('actions','Снять в коллекцию',()=>mutate('DELETE','/me/placements/'+placed.id,{},'Игрушка снята.'));
    }
  } else if (selected !== null && !item) {
    message = 'Игрушка недоступна. Обновите коллекцию.';
  } else if (canPlace && (item || free) && (own || (!visitor && !me.main_placement_id))) {
    if (choosing) {
      message = tree.slots.length === tree.placements.length ? 'Здесь нет мест. Выберите другую ёлку или доверьте выбор серверу.' :
        (item ? item.title + ' · ' : '') + 'Нажмите на свободную ветку со знаком +.';
      button('actions','Выбрать за меня',()=>place(null));
      button('actions','Отмена',()=>{ choosing=false; selected=null; render(tree); });
    } else {
      button('actions',me.free_available?'Повесить бесплатный шар':'Повесить шар',()=>{ choosing=true; render(tree); });
    }
  } else if (item && me.placements.length >= me.limit) {
    message = 'Личная ёлка заполнена. Нажмите на игрушку и снимите её в коллекцию.';
  } else if (item) message = 'Сейчас разместить эту игрушку нельзя.';
  else if (!visitor && tree.participants >= tree.capacity) message = 'Все ветки заняты.';
  else if (!visitor && me?.main_placement_id && me.public_tree_number === number) message = 'Ваша игрушка подсвечена. Нажмите на шар, чтобы открыть личную ёлку.';
  choosing = choosing && canPlace && !placed && !!(item || free) && (own || (!visitor && !me.main_placement_id));
  if (own) {
    el('title').textContent = 'Моя ёлка · ' + me.placements.length + ' из ' + me.limit;
    if (!selected && !choosing) message = 'Нажмите на игрушку, чтобы сделать её главной или снять.';
  }
  const current = own ? placed : !visitor && me?.placements.find(p=>p.id===me.main_placement_id);
  if (!current || current.id!==moving || !me.actions.includes('move')) moving = null;
  editControls(current,own);
  if (moving) message = tree.slots.length===tree.placements.length ?
    'Здесь нет свободных веток. Выберите другую ёлку.' : 'Выберите свободную ветку со знаком +.';
  info(me?.hidden ? 'Ваши размещения скрыты модератором. До восстановления украсить ёлку нельзя.' : notice || message);
  const freeSlots = tree.slots.filter(s=>!tree.placements.some(p=>p.slot_id===s.slot_id));
  let found = false;
  for (const slot of tree.slots) {
    const entry = tree.placements.find(p=>p.slot_id===slot.slot_id);
    if (!entry && !choosing && !moving) continue;
    const label = entry ? [entry.nickname,entry.title].filter(Boolean).join(' · ') : 'Повесить на ветку ' + slot.slot_id;
    const node = button('branches',entry?'':'+',()=>{
      if (!entry) moving ? moveTo(moving,slot.slot_id) : place(slot.slot_id);
      else if (own) {
        selected = me.placements.find(p=>p.id===entry.id)?.item_id ?? null;
        choosing = false;
        render(tree);
      } else if (visitor) info(label);
      else openTree(number,entry.participant_id);
    },entry?.design);
    node.title = label;
    node.setAttribute('aria-label',label);
    if (!entry) {
      node.classList.add('slot');
      if (slot.slot_id===suggestedSlot) {
        node.classList.add('suggested');
        node.setAttribute('aria-label','Предложенная ветка '+slot.slot_id);
      }
    }
    else {
      if ((own && entry.id===me.main_placement_id) || (!visitor && entry.participant_id===me?.participant_id)) node.classList.add('mine');
      const mine = own || (!visitor && entry.participant_id===me?.participant_id);
      if (mine && me.actions.includes('move') && !moving && !choosing) {
        const id = own ? entry.id : entry.main_placement_id;
        draggable(node,el('tree'),freeSlots,slot=>moveTo(id,slot),info,active=>{
          dragging = active;
          if (!active && !writing) {
            clearTimeout(timer);
            timer = setTimeout(()=>refresh(),5000);
          }
        });
      }
      if (!visitor && focusPerson && entry.participant_id===focusPerson) {
        found = true;
        requestAnimationFrame(()=>effects.highlight(node));
        info(label);
      } else if (previous && previous.tree_number===tree.tree_number && previous.participant_id===tree.participant_id &&
        !previous.placements.some(p=>p.id===entry.id && p.design===entry.design && p.slot_id===entry.slot_id)) {
        effects.arrive(node);
      }
    }
    position(node,slot.x*100,slot.y*100);
  }
  if (focusPerson && !found) info('Игрушка больше не на этой ёлке. Обновите список участников.');
  suggestedSlot = null;
  focusPerson = null;
}

async function refresh(notice) {
  if (dragging) return;
  clearTimeout(timer);
  controller?.abort();
  const current = controller = new AbortController();
  if (!tree) {
    for (const id of ['branches','pages','actions','edits','participant-card','grove']) el(id).replaceChildren();
    info('Загружаем украшения…');
  }
  let delay = 5000;
  try {
    const path = visitor ? '/participants/'+visitor+'/tree' : '/tree?tree='+number;
    const result = await request(path,{headers:tag?{'If-None-Match':tag}:{}});
    if (current !== controller || dragging) return;
    // Personal trees have their own revision; milestones belong to the whole channel.
    const common = visitor ? await request('/tree?tree=1',{
      headers:commonTag ? {'If-None-Match':commonTag} : {}
    }) : result;
    if (current !== controller || dragging) return;
    // The personal tree ETag tracks placements, not a pause or permission change.
    const own = visitor && visitor===me?.participant_id;
    let actionsChanged = false;
    if (member && (own || common.data || (!visitor && notice))) {
      const state = await request('/me');
      if (current !== controller || dragging) return;
      actionsChanged = me?.hidden !== state.data.hidden || me?.actions.join() !== state.data.actions.join();
      me = state.data;
    }
    if (common.data) {
      commonTag = common.etag;
      archived = common.data.status === 'closed';
      if (member && !visitSent && ['active','paused'].includes(common.data.status)) {
        visitSent = true;
        fetch(base + '/visit', {method:'POST', headers:{
          'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content
        }}).catch(()=>{});
      }
      showGoals(common.data);
    }
    if (result.data || notice || actionsChanged) {
      const previous = tree;
      tree = result.data || tree;
      tag = result.etag || tag;
      render(previous,notice);
    }
  } catch (error) {
    if (current !== controller || dragging) return;
    if ((visitor && error.status===404) || (number!==1 && [404,422].includes(error.status))) return openTree(1);
    tag = null;
    delay = error.status===429 ? 30000 : 10000;
    info(error.error || 'Не удалось обновить ёлку. Повторим автоматически.');
    el('branches').querySelectorAll('.slot').forEach(node=>node.remove());
    el('actions').replaceChildren();
    button('actions','Обновить',()=>refresh());
    if (visitor) button('actions','К общей ёлке',()=>openTree(number));
  } finally {
    if (current===controller && !document.hidden && (!archived || delay !== 5000)) timer=setTimeout(()=>refresh(),delay);
  }
}

function place(slot) {
  const personal = Boolean(me.main_placement_id);
  const body = {
    item_id:selected ?? (me.free_available ? null : me.items.find(i=>i.design==='red').item_id),
    slot_id:slot || tree.slots.find(s=>!me.placements.some(p=>p.slot_id===s.slot_id)).slot_id
  };
  if (!personal) Object.assign(body,{public_slot_id:slot,public_tree_number:number});
  return mutate('POST','/me/placements',body,personal ?
    'Игрушка на личной ёлке. Нажмите «На общую ёлку», чтобы сделать её главной.' : 'Игрушка на общей ёлке!');
}

async function mutate(method,path,body,success) {
  if (writing) return;
  writing = true;
  el('edits').inert = el('grove').inert = true;
  clearTimeout(timer);
  controller.abort();
  controller = new AbortController();
  root.querySelectorAll('#branches button, #pages button, #actions button').forEach(node=>node.disabled=true);
  info('Сохраняем изменения…');
  let notice;
  try {
    const options = {method,headers:{
      'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content
    }};
    if (method === 'DELETE') path += '?revision=' + me.revision;
    else {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify({...body,revision:me.revision});
    }
    const previousIds = new Set(me.placements.map(p=>p.id));
    me = (await request(path, options)).data.me;
    number = me.public_tree_number || 1;
    choosing = false;
    moving = null;
    if (method === 'PATCH' && visitor) {
      selected = me.placements.find(p=>path.endsWith('/'+p.id))?.item_id ?? null;
    } else if (method !== 'POST' || !visitor) {
      selected = null;
      visitor = null;
    } else {
      selected = me.placements.find(p=>!previousIds.has(p.id))?.item_id ?? null;
    }
    if (!visitor && me.public_tree_number && tree.tree_number!==number) focusPerson = me.participant_id;
    notice = success;
    document.dispatchEvent(new Event('winter-collection-refresh'));
  } catch (error) {
    notice = error.error || 'Не удалось подтвердить размещение. Проверьте ёлку.';
    if (error.code==='slot_taken') {
      number = error.suggested_tree_number || number;
      if (method==='PUT') moving = body.placement_id;
      if (method==='PATCH') moving = me.placements.find(p=>path.endsWith('/'+p.id))?.id;
      suggestedSlot = error.suggested_slot_id;
      notice = 'Эту ветку уже заняли. Выберите другую.' + (suggestedSlot ? ' Подсвечена свободная ветка '+suggestedSlot+'.' : '');
    }
  } finally {
    writing = false;
    el('edits').inert = el('grove').inert = false;
    tag = null;
    refresh(notice);
  }
}
document.addEventListener('winter-purchased',()=>{
  if (!writing) {
    tag = null;
    refresh();
  }
});
document.addEventListener('winter-equip', async event=>{
  if (writing || archived || !member) return;
  host.scrollIntoView({block:'center'});
  clearTimeout(timer);
  controller?.abort();
  const current = controller = new AbortController();
  try {
    const state = await request('/me');
    if (current !== controller || writing) return;
    me = state.data;
    moving = null;
    selected = event.detail.item_id;
    visitor = me.main_placement_id ? me.participant_id : null;
    number = me.public_tree_number || number;
    choosing = !me.placements.some(p=>p.item_id===selected);
    tree = tag = null;
    refresh();
  } catch (error) {
    if (current === controller) refresh(error.error || 'Не удалось выбрать игрушку.');
  }
});
document.addEventListener('visibilitychange',()=>{
  clearTimeout(timer);
  if (!document.hidden && !writing) refresh();
});
refresh();
})();
