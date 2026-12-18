import {paintToy} from './toy.js';

const el = key => document.getElementById('global-' + key);
const api = '/api/admin/toys';
const content = el('content');
const message = el('message');
const designs = el('designs');
const channels = el('channels');
const image = el('image');
const preview = el('preview');
const submit = el('create').querySelector('button');
const drafts = new Map();
let catalog, busy = false;

async function request(url, method = 'GET', body) {
  const headers = {};
  if (body) {
    headers['X-CSRFToken'] = document.querySelector('meta[name="csrf-token"]').content;
    if (!(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
  }
  const response = await fetch(url, {method, headers, body, cache:'no-store', signal:AbortSignal.timeout(30000)});
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const fallback = {401:'Войдите заново.',403:'Нужны права администратора.',413:'Файл слишком большой.'};
    throw Object.assign(new Error(data?.error || fallback[response.status] || 'Не удалось получить данные.'),
      {code:data?.code});
  }
  return data;
}

function notify(text, error = false) {
  message.dataset.error = String(error);
  message.textContent = text;
  if (text && !document.getElementById('admin-catalog').hidden) message.scrollIntoView({block:'nearest'});
}

async function run(task) {
  if (busy) return;
  busy = content.inert = el('reload').disabled = true;
  message.textContent = 'Загрузка…';
  try {
    const result = await task();
    notify(result || '');
    if (result) document.dispatchEvent(new Event('global-catalog-updated'));
  } catch (error) {
    if (error.code === 'catalog_changed') {
      try {
        await load();
        notify('Каталог обновился. Проверьте цены и состав набора перед повторным подтверждением.', true);
      } catch {
        notify('Каталог изменился. Обновите список перед повторной отправкой.', true);
      }
    } else {
      notify(error.name === 'Error' ? error.message : 'Нет связи. Обновите каталог и проверьте результат.', true);
    }
  } finally {
    busy = content.inert = el('reload').disabled = false;
  }
}

function checked(container) {
  return [...container.querySelectorAll('input[name=include]:checked')].map(input => input.value);
}

function filterRows() {
  const toy = el('find-toy').value.trim().toLocaleLowerCase('ru');
  const channel = el('find-channel').value.trim().toLocaleLowerCase('ru');
  for (const row of designs.children) {
    row.hidden = !row.querySelector('strong').textContent.toLocaleLowerCase('ru').includes(toy);
  }
  for (const row of channels.children) {
    row.hidden = !row.textContent.toLocaleLowerCase('ru').includes(channel);
  }
}
el('find-toy').oninput = el('find-channel').oninput = filterRows;

function updateCount() {
  const count = checked(designs).length;
  const targets = el('all').checked ? channels.children.length : checked(channels).length;
  channels.hidden = el('search-label').hidden = el('all').checked;
  el('count').textContent = channels.children.length ?
    'Игрушек выбрано — ' + count + ' · Каналов — ' + targets : 'Нет активных каналов.';
  el('publish').disabled = !count || !targets;
}

function render() {
  const included = checked(designs);
  designs.replaceChildren();
  for (const toy of catalog.designs) {
    const row = el('row').content.firstElementChild.cloneNode(true);
    row.dataset.design = toy.design;
    paintToy(row.querySelector('i'), toy.design);
    row.querySelector('strong').textContent = toy.title;
    const {include, price, starter} = row.elements;
    include.value = toy.design;
    include.checked = included.includes(toy.design);
    price.setAttribute('aria-label', 'Цена · ' + toy.title);
    starter.setAttribute('aria-label', 'В стартовом наборе · ' + toy.title);
    const draft = drafts.get(toy.design);
    price.value = draft?.price ?? toy.price;
    starter.checked = draft?.starter ?? toy.starter;
    if (draft) {
      const current = document.createElement('small');
      current.textContent = 'Сохранено — ' + toy.price + (toy.starter ? ', в наборе' : ', вне набора');
      row.querySelector('strong').append(document.createElement('br'),current);
    }
    price.oninput = starter.onchange = () => {
      if (price.valueAsNumber === toy.price && starter.checked === toy.starter) drafts.delete(toy.design);
      else drafts.set(toy.design, {price:price.value, starter:starter.checked});
    };
    row.onsubmit = event => {
      event.preventDefault();
      run(async () => {
        catalog = await request(api,'PATCH',{version:catalog.version,design:toy.design,
          price:price.valueAsNumber,starter:starter.checked});
        drafts.delete(toy.design);
        render();
        return toy.title + ' · Изменения сохранены.';
      });
    };
    designs.append(row);
  }
  if (!catalog.designs.length) designs.textContent = 'Добавьте первую игрушку.';
  filterRows();
  updateCount();
}

async function load() {
  const [data, shops] = await Promise.all([request(api), request('/api/admin/shops')]);
  catalog = data;
  const previous = checked(channels);
  channels.replaceChildren();
  for (const {slug,display_name} of shops.channels) {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.name = 'include';
    input.value = slug;
    input.checked = previous.includes(slug);
    label.append(input, (display_name || slug) + ' · @' + slug);
    channels.append(label);
  }
  render();
  content.hidden = false;
}

function resetPreview() {
  preview.hidden = submit.disabled = true;
  preview.removeAttribute('src');
}

image.onchange = () => {
  resetPreview();
  const file = image.files[0];
  notify('');
  if (!file) return;
  if (!['image/png','image/jpeg','image/webp'].includes(file.type) || file.size > 3 * 1024 * 1024) {
    return notify('Выберите PNG, JPEG или WebP до 3 МБ.',true);
  }
  const reader = new FileReader();
  reader.onerror = () => notify('Не удалось прочитать файл.',true);
  reader.onload = async () => {
    if (image.files[0] !== file) return;
    preview.src = reader.result;
    try {
      await preview.decode();
    } catch {
      if (image.files[0] === file) notify('Не удалось открыть изображение.',true);
      return;
    }
    if (image.files[0] !== file) return;
    if (Math.max(preview.naturalWidth,preview.naturalHeight) > 4096) {
      return notify('Размер изображения превышает 4096 × 4096 пикселей.',true);
    }
    preview.hidden = submit.disabled = false;
  };
  reader.readAsDataURL(file);
};

el('create').onsubmit = event => {
  event.preventDefault();
  if (submit.disabled) return;
  const title = el('title').value.trim();
  if (!title) return notify('Введите название игрушки.',true);
  const form = new FormData();
  form.set('version',catalog.version);
  form.set('title',title);
  form.set('price',String(el('price').valueAsNumber));
  form.set('starter',el('starter').checked ? '1' : '0');
  form.set('image',image.files[0]);
  run(async () => {
    catalog = await request(api,'POST',form);
    el('find-toy').value = '';
    el('create').reset();
    resetPreview();
    render();
    return title + ' · Игрушка добавлена в каталог.';
  });
};

function selectStarter(enabled) {
  const ids = new Set(catalog.designs.filter(toy => toy.starter).map(toy => toy.design));
  for (const input of designs.querySelectorAll('[name=include]')) input.checked = enabled && ids.has(input.value);
  updateCount();
}

el('select').onclick = () => selectStarter(true);
el('clear').onclick = () => selectStarter(false);
content.onchange = updateCount;
el('cancel').onclick = () => el('dialog').close();
el('publish').onclick = () => {
  const selected = checked(designs);
  if (selected.some(id => drafts.has(id))) return notify('Сохраните изменения выбранных игрушек.',true);
  const targets = el('all').checked ? null : checked(channels);
  const body = {version:catalog.version, designs:selected, channels:targets};
  el('summary').textContent = catalog.designs.filter(toy => selected.includes(toy.design))
    .map(toy => toy.title + ' — ' + toy.price + ' мон.').join(', ');
  el('target').textContent = targets ? 'Каналы — ' + targets.map(slug => '@' + slug).join(', ') :
    'Все активные каналы (' + channels.children.length + ')';
  el('confirm').onclick = () => {
    el('dialog').close();
    run(async () => {
      const result = await request(api + '/publish','POST',body);
      selectStarter(false);
      el('all').checked = false;
      updateCount();
      return 'Каналов — ' + result.channels + ' · Добавлено — ' + result.added + ' · Пропущено — ' + result.skipped;
    });
  };
  el('dialog').showModal();
};

el('reload').onclick = () => run(load);
function openCatalog() {
  if (location.hash === '#admin-catalog') run(load);
}
window.addEventListener('hashchange', openCatalog);
window.addEventListener('DOMContentLoaded',openCatalog);
openCatalog();
