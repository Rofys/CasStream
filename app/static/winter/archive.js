import {paintToy} from './toy.js';

const panel = document.getElementById('season-archive');
const el = id => document.getElementById('archive-' + id);
const slug = panel.dataset.slug;
const base = '/api/channels/' + encodeURIComponent(slug) + '/seasons';
const date = new Intl.DateTimeFormat('ru-RU',{dateStyle:'short',timeZone:'Europe/Moscow'});
const range = s => date.format(new Date(s.starts_at)) + ' — ' + date.format(new Date(s.ends_at));
const rewards = {lights:'Гирлянда',star:'Звезда',souvenir:'Сувенир'};
const names = {red:'Рубин',blue:'Сапфир',gold:'Золото',gingerbread:'Пряник',penguin:'Пингвин',amethyst:'Аметист'};
let controller, started = false;

function node(parent,tag,text='',cls='') {
  const part = document.createElement(tag);
  part.textContent = text;
  part.className = cls;
  parent.append(part);
  return part;
}
function button(parent,label,click) {
  const action = node(parent,'button',label,'btn btn-secondary btn-sm');
  action.type = 'button';
  action.onclick = click;
  return action;
}
function tiles(parent) {
  return node(parent,'div','','archive-tiles');
}
function toy(parent,key,title) {
  const tile = node(parent,'span');
  paintToy(node(tile,'i'),key);
  tile.append(title);
}

async function run(task) {
  controller?.abort();
  const current = controller = new AbortController();
  el('status').textContent = 'Загружаем архив…';
  el('retry').hidden = true;
  async function get(path) {
    const response = await fetch(base + path,{signal:AbortSignal.any([current.signal,AbortSignal.timeout(15000)])});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Сезон недоступен.');
    current.signal.throwIfAborted();
    return data;
  }
  try {
    await task(get);
    if (!current.signal.aborted) el('status').textContent = '';
  } catch (error) {
    if (current.signal.aborted) return;
    el('status').textContent = error.name === 'Error' ? error.message : 'Не удалось загрузить архив.';
    el('retry').hidden = false;
    el('retry').onclick = () => run(task);
  }
}

function page(number,initial) {
  run(async get=>{
    const data = await get('/archive?page='+number+'&limit=10');
    const list = el('list'), pages = el('pages');
    list.replaceChildren();
    pages.replaceChildren();
    if (!data.total) list.textContent = 'Завершённых сезонов пока нет.';
    for (const s of data.seasons) {
      const row = button(list,'№'+s.season_id+' · '+range(s),()=>results(s.season_id));
      row.dataset.season = s.season_id;
      row.setAttribute('aria-pressed',String(s.season_id === Number(el('result').dataset.season)));
    }
    if (number>1) button(pages,'← Назад',()=>page(number-1));
    if (number*10<data.total) button(pages,'Вперёд →',()=>page(number+1));
    if (initial) results(initial);
  });
}

function results(id) {
  run(async get=>{
    const result = el('result');
    result.replaceChildren();
    el('personal')?.replaceChildren();
    result.dataset.season = id;
    for (const row of el('list').children) row.setAttribute('aria-pressed',String(row.dataset.season===String(id)));
    const path = '/'+id+'/results';
    const s = await get(path);
    node(result,'h3','Итоги сезона №'+id+' · '+range(s));
    if (s.ended_early) node(result,'p','Сезон завершён досрочно.');
    const stats = tiles(result);
    for (const value of ['Участников — '+s.participants,'На общих ёлках — '+s.occupied+' из '+s.capacity,'Ёлок — '+s.tree_count]) node(stats,'span',value);
    const goals = tiles(result);
    for (const goal of s.goals) node(goals,'span',(goal.reached?'✓ ':'')+rewards[goal.reward]+' · '+goal.threshold,goal.reached?'won':'');
    if (s.top_designs.length) {
      node(result,'h3','Популярные украшения');
      const top = tiles(result);
      for (const t of s.top_designs) {
        const name = s.design_titles?.[t.design] || names[t.design] || (t.design.startsWith('souvenir_')?'Сувенир':'Игрушка канала');
        toy(top,t.design,name+' × '+t.count);
      }
    }
    const link = node(result,'a','Посмотреть итоговую ёлку →','btn btn-primary btn-sm');
    link.id = 'archive-tree';
    link.href = '/s/'+encodeURIComponent(slug)+'?season='+id+'#winter-channel';
    if (panel.dataset.member === '1') personal(s,await get(path+'/me'));
  });
}

function personal(s,me) {
  const box = el('personal');
  node(box,'h3','Мои итоги');
  if (!me.participant_id && !me.items.length && !me.badges.length) {
    node(box,'p','Вы не участвовали в этом сезоне.');
    return;
  }
  if (me.hidden) node(box,'p','Размещение скрыто модератором.');
  const badges = tiles(box);
  for (const badge of me.badges) node(badges,'span','✦ '+badge.title,'won');
  node(box,'p','На личной ёлке — '+me.placements.length);
  const placed = tiles(box);
  for (const p of me.placements) toy(placed,p.design,p.title+' · '+p.slot_id);
  node(box,'p','Получено в сезоне — '+me.items.length);
  const acquired = tiles(box);
  for (const item of me.items) toy(acquired,item.design,item.title+(item.source==='reward'?' · награда':''));
  if (me.participant_id) button(box,'Сохранить открытку PNG',()=>postcard(s,me)).id='archive-download';
}

async function postcard(s,me) {
  const canvas = document.createElement('canvas');
  canvas.width = 1200;
  canvas.height = 720;
  const ctx = canvas.getContext('2d');
  const sky = ctx.createLinearGradient(0,0,1200,720);
  sky.addColorStop(0,'#070e2b');
  sky.addColorStop(1,'#146378');
  ctx.fillStyle = sky;
  ctx.fillRect(0,0,1200,720);
  ctx.fillStyle = '#ffffff73';
  for(let i=0;i<390;i++){
    ctx.beginPath();
    ctx.arc((i*379)%1200,(i*i*31+17*i)%720,1+i%3*.55,0,Math.PI*2);
    ctx.fill();
  }
  const fir = new Image();
  fir.src = new URL('./tree.png',import.meta.url);
  try { await fir.decode(); ctx.drawImage(fir,710,38,440,660); } catch { /* Offline card keeps the snowy backdrop. */ }
  ctx.strokeStyle = '#f6d29a99';
  ctx.lineWidth = 2;
  ctx.strokeRect(26,26,1148,668);
  const line = (text,y,font,color='#edf8ff')=>{
    ctx.font = font;
    ctx.fillStyle = color;
    ctx.fillText(text,78,y,650);
  };
  line('CasStream   ✦   '+range(s),108,'bold 26px sans-serif','#ffd899');
  line('Мой Новый год',230,'bold 72px Georgia');
  line('@'+slug,295,'42px sans-serif','#ffde9f');
  line('На моей ёлке — '+me.placements.length,396,'36px sans-serif');
  line('Мои значки — '+me.badges.length,461,'36px sans-serif');
  line('Участников сезона — '+s.participants,526,'36px sans-serif');
  if (s.goals.length) line('✦  Общие цели   '+s.goals.filter(g=>g.reached).length+' / '+s.goals.length,631,'bold 30px sans-serif','#ffd899');
  canvas.toBlob(blob=>{
    if (!blob) { el('status').textContent = 'Не удалось сохранить открытку.'; return; }
    const link = document.createElement('a');
    link.download = 'CasStream-'+slug+'-'+s.season_id+'.png';
    link.href = URL.createObjectURL(blob);
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  });
}

function openArchive() {
  if (!panel.open || started) return;
  started = true;
  const id = Number(new URLSearchParams(location.search).get('season'));
  page(1,Number.isSafeInteger(id) && id>0 ? id : null);
}
panel.ontoggle = openArchive;
if (new URLSearchParams(location.search).has('season') || location.hash==='#season-archive') panel.open = true;
openArchive();
