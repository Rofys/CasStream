import {paintToy} from './toy.js';

const panel = document.getElementById('studio-reports');
const el = key => panel.querySelector('#sr-' + key);
const slug = encodeURIComponent(panel.dataset.slug);
const api = '/api/channels/' + slug + '/seasons';
const cabinet = '/api/cabinet/season';
const picker = el('season');
const details = el('details');
const seasons = new Map();
const states = {scheduled:'Скоро',active:'Идёт',paused:'Пауза',closed:'Архив'};
const rewards = {lights:'Гирлянда',star:'Звезда',souvenir:'Сувенир'};
const dates = new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',dateStyle:'short'});
const fmt = n => n == null ? '—' : n.toLocaleString('ru-RU');
const date = value => dates.format(new Date(value));
let page, busy = false;
let retryAt = 0;

async function request(path, file = false) {
  if (Date.now() < retryAt) throw new Error('Повторите через '+Math.ceil((retryAt-Date.now())/1000)+' с.');
  const response = await fetch(path,{cache:'no-store',signal:AbortSignal.timeout(file ? 60000 : 20000)});
  if (response.status !== 200 || response.redirected) {
    if (response.status === 429) {
      const seconds = Number(response.headers.get('Retry-After')) || 10;
      retryAt = Date.now()+seconds*1000;
      throw new Error('Слишком много запросов. Повторите через '+seconds+' с.');
    }
    const data = await response.json().catch(()=>null);
    throw new Error(data?.error || 'Отчёт недоступен. Проверьте вход и попробуйте ещё раз.');
  }
  if (!file) return response.json();
  if (!response.headers.get('Content-Disposition')?.includes('attachment')) throw new Error('В ответе нет файла.');
  return response.blob();
}

function add(parent,tag,text,cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  parent.append(node);
  return node;
}

function table(parent,columns,rows,cls) {
  const wrap = add(parent,'div',null,'sr-table');
  wrap.tabIndex = 0;
  const grid = add(wrap,'table',null,cls);
  const head = add(add(grid,'thead'),'tr');
  for (const title of columns) add(head,'th',title).scope = 'col';
  const body = add(grid,'tbody');
  for (const row of rows) {
    const tr = add(body,'tr');
    for (const value of row) add(tr,'td',value);
  }
}

function historyPanel(seasonId) {
  const section = add(details,'details');
  add(section,'summary','Журнал управления сезоном');
  const filter = add(section,'select');
  filter.setAttribute('aria-label','Действие в журнале');
  filter.add(new Option('Все действия',''));
  filter.add(new Option('Скрытия','tree_hide'));
  filter.add(new Option('Восстановления','tree_restore'));
  const rows = add(section,'ol');
  const status = add(section,'p','','muted');
  status.setAttribute('role','status');
  const more = add(section,'button','Показать ещё','btn btn-secondary btn-sm');
  more.type = 'button';
  let cursor;
  async function load() {
    filter.disabled = more.disabled = true;
    status.textContent = 'Загрузка…';
    const query = new URLSearchParams({season_id:seasonId,limit:20});
    if (filter.value) query.set('action',filter.value);
    if (cursor) query.set('before_id',cursor);
    try {
      const data = await request(cabinet+'/history?'+query);
      for (const entry of data.items) {
        const row = add(rows,'li');
        const time = new Date(entry.created_at).toLocaleString('ru-RU',{timeZone:'Europe/Moscow'});
        add(row,'strong',entry.title);
        add(row,'div',time+' МСК · '+(entry.actor || 'Система'),'muted');
        const info = entry.details;
        if (info?.participant_id) add(row,'div','Участник №'+info.participant_id+' · '+(info.reason || 'Без причины'));
      }
      cursor = data.next_before_id;
      more.hidden = !cursor;
      more.textContent = 'Показать ещё';
      status.textContent = rows.childElementCount ? '' : 'Действий пока нет.';
    } catch (error) {
      status.textContent = error.name === 'Error' ? error.message : 'Не удалось загрузить журнал.';
      more.hidden = false;
      more.textContent = 'Повторить';
    } finally {
      filter.disabled = more.disabled = false;
    }
  }
  filter.onchange = () => {
    rows.replaceChildren();
    cursor = null;
    load();
  };
  more.onclick = load;
  section.ontoggle = () => {
    if (!section.open) return;
    section.ontoggle = null;
    load();
  };
}

function render(stats,result,titles) {
  const {current,previous} = stats;
  const grid = add(details,'div',null,'sr-grid');
  function metric(label,value) {
    const cell = add(grid,'div',label);
    add(cell,'strong',value);
  }
  metric('Участники',fmt(stats.participants));
  metric('Посетители',fmt(stats.visitors));
  metric('Вернулись',fmt(stats.returning_visitors));
  metric('Доля вернувшихся',stats.visitors ? fmt(Math.round(1000*stats.returning_visitors/stats.visitors)/10)+' %' : '—');
  metric('Участники с покупками',fmt(stats.participant_buyers));
  metric('Покупали игрушки',fmt(current.buyers));
  metric('Покупки игрушек',fmt(current.purchases));
  metric('Монет на игрушки',fmt(current.toy_spend));
  metric('Доля покупателей среди участников',stats.conversion_pct == null ? '—' : fmt(stats.conversion_pct)+' %');
  add(details,'p','Посещения учитываются с момента запуска счётчика для вошедших зрителей. Возврат — визит в разные дни UTC.','muted');
  if (result) {
    metric('Игрушки на общих ёлках',fmt(result.occupied));
    metric('Ёлки',fmt(result.tree_count));
    add(details,'h3',result.ended_early ? 'Итоги · завершён досрочно' : 'Итоги сезона');
    for (const goal of result.goals) {
      const row = add(details,'div',null,'sr-row');
      add(row,'span',rewards[goal.reward]+' · '+goal.threshold);
      add(row,'span',goal.reached ? '✓ Достигнута' : 'Не достигнута');
    }
    if (!result.goals.length) add(details,'p','Общих целей не было.','muted');
  }

  function ranking(title,rows,value) {
    add(details,'h3',title);
    if (!rows.length) add(details,'p','Нет данных за этот период.','muted');
    for (const item of rows) {
      const row = add(details,'div',null,'sr-row');
      paintToy(add(row,'i'),item.design);
      add(row,'span',titles[item.design] || (item.design.startsWith('souvenir_') ? 'Сувенир' : 'Игрушка'));
      add(row,'span',value(item));
    }
  }
  if (result) ranking('На общих ёлках', result.top_designs, item=>fmt(item.count)+' шт.');
  ranking('Лидеры продаж',stats.top_designs,item=>fmt(item.units)+' шт. · '+fmt(item.coins)+' мон.');
  add(details,'h3','Экономика канала');
  if (previous) add(details,'p','Сравнение с периодом той же длины перед сезоном. Суммы в монетах канала.','muted');
  const metrics = [['Начислено','credits'],['Списано','debits'],['На кейсы','case_spend'],['На игрушки','toy_spend'],
    ['Покупки, шт.','purchases'],['Покупатели, чел.','buyers'],
    ['Среднее начисление','avg_credit'],['Среднее списание','avg_debit'],['Медиана начислений Twitch на получателя','median_twitch_credit_per_recipient']];
  table(details,['Показатель','Сезон','До сезона','Изменение'],metrics.map(([label,key])=>{
    const now = current[key], before = previous?.[key];
    const change = before > 0 && now != null ? (now-before)/before : null;
    return [label,fmt(now),fmt(before),change == null ? '—' :
      change.toLocaleString('ru-RU',{style:'percent',maximumFractionDigits:1,signDisplay:'exceptZero'})];
  }));
  const days = add(details,'details');
  add(days,'summary','Активность по дням · UTC');
  if (stats.daily.length) table(days,['Дата','Посетители','Новые участники','Покупатели','Покупки','На игрушки'],
    stats.daily.map(d=>[d.day,fmt(d.visitors),fmt(d.participants),fmt(d.buyers),fmt(d.purchases),fmt(d.toy_spend)]),'sr-day');
  else add(days,'p','Активности ещё не было.','muted');
  historyPanel(stats.season_id);
}

function appendSeason(s) {
  if (!s || seasons.has(s.season_id)) return;
  seasons.set(s.season_id,s);
  picker.add(new Option('№'+s.season_id+' · '+states[s.status]+' · '+date(s.starts_at)+' – '+date(s.ends_at),s.season_id));
}

async function archive(next) {
  const data = await request(api+'/archive?page='+next+'&limit=20');
  page = next;
  for (const s of data.seasons) appendSeason(s);
  el('more').hidden = next * data.limit >= data.total;
}

async function selectSeason() {
  const s = seasons.get(Number(picker.value));
  el('content').hidden = true;
  details.replaceChildren();
  el('export-info').textContent = '';
  if (!s) return 'Сезонов ещё нет. Настройте первое событие в разделе «Новогодняя ёлка».';
  const key = s.season_id;
  const closed = s.status === 'closed';
  const [stats,result,shop] = await Promise.all([
    request(cabinet+'/analytics?season_id='+key),
    closed ? request(api+'/'+key+'/results') : null,
    request('/api/cabinet/shop').catch(()=>null)
  ]);
  const titles = Object.fromEntries((shop?.designs || []).map(d=>[d.design,d.title]));
  render(stats,result,{red:'Рубин',...titles,...result?.design_titles});
  el('tree').href = '/s/'+slug+(closed ? '?season='+key : '')+'#winter-channel';
  el('tree').textContent = closed ? 'Посмотреть итоговую ёлку →' : 'Открыть ёлку →';
  el('report').querySelector('[value=results]').disabled = !closed;
  if (!closed && el('report').value==='results') el('report').value='summary';
  el('content').hidden = false;
  return 'Даты сезона по Москве · '+states[stats.status];
}

async function reload() {
  const previous = Number(picker.value);
  const current = (await request(cabinet)).season;
  picker.replaceChildren();
  seasons.clear();
  el('content').hidden = el('more').hidden = true;
  if (current?.enabled && current.status !== 'closed') appendSeason(current);
  await archive(1);
  if (seasons.has(previous)) picker.value = previous;
  return selectSeason();
}

async function run(task, download = false) {
  if (busy) return;
  const status = el(download ? 'export-info' : 'info');
  busy = true;
  for (const control of [picker,el('more'),el('refresh'),el('download')]) control.disabled = true;
  status.textContent = 'Загрузка…';
  status.dataset.error = 'false';
  try {
    status.textContent = await task() || '';
  } catch (error) {
    status.textContent = error.name === 'Error' ? error.message : 'Не удалось получить данные. Повторите попытку.';
    status.dataset.error = 'true';
  } finally {
    busy = false;
    for (const control of [el('more'),el('refresh'),el('download')]) control.disabled = false;
    picker.disabled = !picker.options.length;
  }
}

el('export').onsubmit = event => {
  event.preventDefault();
  run(async ()=>{
    const report = el('report').value, format = el('format').value;
    const filename = 'season-'+picker.value+'-'+report+'.'+format;
    const query = new URLSearchParams({season_id:picker.value,report,format});
    const blob = await request(cabinet+'/export?'+query,true);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    return 'Файл подготовлен.';
  },true);
};
picker.onchange = ()=>run(selectSeason);
el('refresh').onclick = ()=>run(reload);
el('more').onclick = ()=>run(async ()=>{
  const count = picker.options.length;
  await archive(page+1);
  if (picker.options.length > count) picker.selectedIndex = count;
  return selectSeason();
});
function show() { if (!panel.hidden) run(reload); }
new MutationObserver(show).observe(panel,{attributes:true,attributeFilter:['hidden']});
show();
