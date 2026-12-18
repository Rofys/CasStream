import {paintToy} from './toy.js';

const panel = document.getElementById('viewer-toys');
const el = id => document.getElementById('vt-' + id);
const channel = el('channel');
const season = el('season');
const phases = {active:'Идёт', scheduled:'Скоро', closed:'Архив', paused:'На паузе'};
const sources = {free:'Подарок', purchase:'Покупка', reward:'Награда'};
const date = new Intl.DateTimeFormat('ru-RU', {timeZone:'Europe/Moscow', dateStyle:'short'});
const stamp = value => date.format(new Date(value));
let data, channels, seasons;

function node(parent, tag, text) {
  const part = document.createElement(tag);
  part.textContent = text;
  parent.append(part);
  return part;
}

function seasonName(id) {
  const entry = seasons.get(id);
  if (!entry) return 'Сезон №' + id;
  return (phases[entry.status] || 'Сезон') + ' · ' + stamp(entry.starts_at) + ' — ' + stamp(entry.ends_at);
}

function setSeasons() {
  const old = season.value;
  season.replaceChildren(new Option('Все сезоны', ''));
  for (const entry of data.seasons) {
    if (channel.value && channel.value !== entry.channel) continue;
    season.add(new Option('@' + entry.channel + ' · ' + seasonName(entry.season_id) + ' · №' + entry.season_id, entry.season_id));
  }
  if ([...season.options].some(option => option.value === old)) season.value = old;
}

function renderItem(item) {
  const card = node(el('items'), 'article', '');
  const icon = node(card, 'i', '');
  icon.setAttribute('aria-hidden', 'true');
  paintToy(icon, item.design);
  node(card, 'h3', item.title);
  const active = channels.get(item.channel)?.active;
  const name = node(card, active ? 'a' : 'span', '@' + item.channel);
  if (active) name.href = '/s/' + encodeURIComponent(item.channel) + '#winter-channel';
  node(card, 'small', (sources[item.source] || 'Получено') + ' · ' + stamp(item.acquired_at));
  if (item.season_id) node(card, 'small', 'Получено в сезоне №' + item.season_id);
  const locations = item.placements.filter(p => !season.value || p.season_id === Number(season.value));
  if (!locations.length) node(card,'p', season.value ? 'В этом сезоне не размещена' : 'Не размещена');
  for (const p of locations) {
    const place = node(card,'p','');
    const archived = active && seasons.get(p.season_id)?.status === 'closed';
    const label = node(place, archived ? 'a' : 'small', seasonName(p.season_id) + ' · №' + p.season_id);
    if (archived) label.href = '/s/' + encodeURIComponent(item.channel) + '?season=' + p.season_id + '#winter-channel';
    node(place,'span','Личная ёлка · ветка ' + p.slot_id);
    if (p.hidden) node(place,'span','Скрыто модератором');
    else if (p.public_tree_number) {
      node(place,'strong','Общая ёлка №' + p.public_tree_number + ' · ветка ' + p.public_slot_id);
    }
  }
}

function render() {
  const slug = channel?.value;
  const id = Number(season?.value);
  const matches = row => !slug || row.channel === slug;
  const badges = data.badges.filter(b => matches(b) && (!id || id === b.season_id));
  el('badges').replaceChildren();
  for (const badge of panel ? badges : badges.slice(0, 5)) {
    const pill = node(el('badges'), 'div', '');
    node(pill,'strong','✦ ' + badge.title + (badge.rank ? ' №' + badge.rank : ''));
    node(pill,'small','@' + badge.channel + ' · ' + stamp(badge.acquired_at));
  }
  if (!panel) {
    el('status').textContent = badges.length ? 'Значков в коллекции — ' + badges.length :
      'Повесьте первую игрушку на ёлку канала, чтобы получить значок.';
    return;
  }
  const items = data.items.filter(item => matches(item) && (!id || item.season_id === id ||
    item.placements.some(p => p.season_id === id)));
  el('total').textContent = data.items.length;
  el('items').replaceChildren();
  el('status').textContent = !data.items.length ? 'Здесь появятся подарки, покупки и награды.' :
    items.length ? 'Игрушек — ' + items.length + ' · Значков — ' + badges.length :
      'По этим условиям игрушек нет.';
  items.forEach(renderItem);
}

async function load() {
  el('reload').disabled = true;
  el('status').textContent = 'Загружаем коллекцию…';
  try {
    const response = await fetch('/api/cabinet/collection', {cache:'no-store',signal:AbortSignal.timeout(15000)});
    if (!response.ok) {
      el('status').textContent = response.status === 401 ? 'Войдите заново, чтобы увидеть коллекцию.' :
        'Не удалось получить коллекцию. Попробуйте ещё раз.';
      return;
    }
    data = await response.json();
    channels = new Map(data.channels.map(c => [c.slug,c]));
    seasons = new Map(data.seasons.map(s => [s.season_id,s]));
    if (panel) {
      const old = channel.value;
      channel.replaceChildren(new Option('Все каналы',''));
      for (const c of data.channels) channel.add(new Option((c.display_name || c.slug) + ' · @' + c.slug,c.slug));
      if (channels.has(old)) channel.value = old;
      setSeasons();
      channel.disabled = season.disabled = false;
    }
    render();
  } catch {
    el('status').textContent = 'Не удалось обновить коллекцию. Проверьте соединение.';
  } finally {
    el('reload').disabled = false;
  }
}

if (panel) {
  function reveal() {
    if (location.hash === '#viewer-toys') {
      panel.open = true;
      panel.scrollIntoView({block:'start'});
    }
  }
  window.addEventListener('hashchange', reveal);
  reveal();
  channel.onchange = () => { season.value = ''; setSeasons(); render(); };
  season.onchange = render;
  el('reset').onclick = () => {
    if (!data) return;
    channel.value = season.value = '';
    setSeasons();
    render();
  };
}
el('reload').onclick = load;
load();
