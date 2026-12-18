(() => {
  const part = name => document.getElementById('admin-shop-' + name);
  const channel = part('channel');
  const owner = !channel;
  const panel = document.getElementById(owner ? 'studio-shop' : 'admin-shop');
  const scope = part('scope');
  const query = part('query');
  const season = part('season');
  const rows = part('rows');
  const message = part('message');
  const create = part('create');
  const image = part('image');
  const preview = part('preview');
  const submit = create.querySelector('button');
  const titleInput = part('title-input');
  const api = '/api/admin/shops';
  const endpoint = () => owner ? '/api/cabinet/shop' : api + '/' + encodeURIComponent(channel.value);
  const dates = new Intl.DateTimeFormat('ru-RU', {timeZone:'Europe/Moscow'});
  const phases = {active:'идёт', paused:'пауза', closed:'закрыт', scheduled:'запланирован'};
  const sprites = ['red', 'blue', 'gold', 'gingerbread', 'penguin', 'amethyst'];
  const drafts = new Map();
  let catalog;
  let busy = false;

  async function request(url, body) {
    const upload = body instanceof FormData;
    const response = await fetch(url, {
      method: upload ? 'POST' : body ? 'PATCH' : 'GET',
      cache: 'no-store',
      signal: AbortSignal.timeout(15000),
      headers: body ? {
        ...(upload ? {} : {'Content-Type': 'application/json'}),
        'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content
      } : {},
      body: upload ? body : JSON.stringify(body)
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const fallback = {401:'Войдите заново.',403:'Проверьте права администратора и обновите страницу.',
        404:'Канал или сезон не найден.',413:'Файл слишком большой.',422:'Проверьте цену и выбранный сезон.'};
      throw Object.assign(new Error(data?.error || fallback[response.status] || 'Обновите данные магазина.'),
        {code:data?.code, seasonId:data?.season_id});
    }
    return data;
  }

  function run(task) {
    if (busy) return;
    busy = true;
    if (channel) channel.disabled = true;
    season.disabled = part('reload').disabled = true;
    part('filter').inert = true;
    rows.inert = create.inert = true;
    message.dataset.error = 'false';
    message.textContent = 'Загрузка…';
    let focus;
    task().then(target => { focus = target; }).catch(error => {
      message.dataset.error = 'true';
      message.textContent = error.name === 'Error' ? error.message :
        'Нет связи с магазином. Обновите данные и проверьте результат.';
      message.scrollIntoView({block:'nearest'});
    }).finally(() => {
      busy = false;
      rows.inert = create.inert = false;
      if (!catalog) create.hidden = true;
      part('reload').disabled = false;
      if (channel) channel.disabled = !channel.options.length;
      part('filter').inert = false;
      season.disabled = !catalog;
      focus?.focus();
    });
  }

  function render() {
    rows.replaceChildren();
    const selected = catalog.seasons.find(s => String(s.season_id) === season.value);
    const seasonId = selected?.season_id ?? null;
    const locked = selected && !selected.editable;
    create.hidden = Boolean(locked);
    part('price-label').textContent = 'Цена, ' + catalog.currency.symbol;
    part('info').textContent = [
      catalog.purchases_enabled ? '' : 'Покупки на канале отключены.',
      locked ? 'Архив сезона доступен только для чтения.' :
        'При снятии с продажи купленные игрушки остаются у зрителей.'
    ].join(' ').trim();
    part('filter').hidden = false;
    const shared = new Map(catalog.global_designs.map(item => [item.design, item]));
    const offers = new Map(catalog.offers.filter(o => o.season_id === seasonId).map(o => [o.design,o]));
    const term = query.value.trim().toLocaleLowerCase('ru');
    for (const {design, title} of catalog.designs) {
      const offer = offers.get(design);
      const common = shared.get(design);
      if ((scope.value === 'listed' && !offer) || (scope.value === 'global' && !common) ||
          (scope.value === 'local' && common) || !title.toLocaleLowerCase('ru').includes(term)) continue;
      const key = JSON.stringify([channel?.value, seasonId, design]);
      const row = part('row').content.firstElementChild.cloneNode(true);
      row.dataset.design = design;
      const position = sprites.indexOf(design);
      if (/^custom_[0-9a-f]{32}\.(png|jpg|webp)$/.test(design)) {
        const icon = new Image(56, 56);
        icon.alt = '';
        icon.loading = 'lazy';
        icon.src = '/static/uploads/toys/' + design;
        row.querySelector('i').replaceWith(icon);
      } else if (position >= 0) {
        row.querySelector('i').style.backgroundPosition = (position % 3 * 50) + '% ' + (position >= 3 ? 100 : 0) + '%';
      }
      row.querySelector('strong').textContent = title;
      const status = row.querySelector('small');
      status.dataset.live = Boolean(offer?.available);
      status.textContent = !offer ? 'Не добавлен' :
        (offer.available ? 'В продаже' : offer.enabled ? 'Включён, пока недоступен' : 'Снят с продажи') +
        ' · ' + offer.price + ' ' + catalog.currency.symbol;
      const origin = document.createElement('small');
      origin.className = 'muted';
      origin.textContent = common ? 'Общий каталог · рекомендуем ' + common.price + ' ' + catalog.currency.symbol :
        'Эксклюзив канала';
      status.after(origin);
      const price = row.querySelector('input');
      row.querySelector('label span').textContent = 'Цена, ' + catalog.currency.symbol;
      price.setAttribute('aria-label', 'Цена · ' + title);
      price.value = locked ? offer?.price ?? '' : drafts.get(key) ?? offer?.price ?? common?.price ?? '';
      price.disabled = Boolean(locked);
      price.oninput = () => drafts.set(key, price.value);
      const [save, toggle] = row.querySelectorAll('button');
      save.textContent = offer ? 'Сохранить цену' : 'Добавить';
      toggle.textContent = offer?.enabled ? 'Снять с продажи' : 'Вернуть в продажу';
      save.hidden = Boolean(locked);
      toggle.hidden = !offer || Boolean(locked);
      row.onsubmit = event => {
        event.preventDefault();
        const fields = {price:price.valueAsNumber};
        if (!offer) fields.enabled = true;
        run(() => edit(fields));
      };
      toggle.onclick = () => run(() => edit({enabled:!offer.enabled}));

      async function edit(fields) {
        try {
          catalog = await request(endpoint(), {
            version:catalog.version, offers:[{design, season_id:seasonId, ...fields}]
          });
          if ('price' in fields) drafts.delete(key);
          render();
          message.textContent = title + ' · Изменения сохранены.';
        } catch (error) {
          if (error.code === 'catalog_changed' || error.code === 'season_closed') {
            await loadCatalog();
            throw new Error('Витрина изменилась. Сверьте введённую цену с актуальной под названием товара.');
          }
          if (error.code === 'offer_conflict') {
            const where = error.seasonId ? 'в сезоне №' + error.seasonId : 'на постоянной витрине';
            throw new Error(title + ' уже включён ' + where + '. Сначала снимите товар с продажи там.');
          }
          throw error;
        }
        return rows.querySelector('[data-design="' + CSS.escape(design) + '"] input');
      }
      rows.append(row);
    }
    if (!rows.childElementCount) rows.textContent = 'По этим условиям игрушек нет.';
  }

  async function loadCatalog() {
    const selection = season.value;
    part('filter').hidden = true;
    catalog = null;
    rows.replaceChildren();
    season.replaceChildren();
    part('info').textContent = '';
    catalog = await request(endpoint());
    season.add(new Option('Постоянная', ''));
    for (const s of catalog.seasons) {
      const range = dates.format(new Date(s.starts_at)) + ' – ' + dates.format(new Date(s.ends_at));
      season.add(new Option('№' + s.season_id + ' · ' + range + ' · ' + phases[s.status], s.season_id));
    }
    if (catalog.seasons.some(s => String(s.season_id) === selection)) season.value = selection;
    render();
    message.textContent = '';
  }

  async function reload() {
    if (owner) return loadCatalog();
    const {channels} = await request(api);
    const selection = channel.value;
    channel.replaceChildren();
    for (const c of channels) channel.add(new Option((c.display_name || c.slug) + ' · @' + c.slug, c.slug));
    if (channels.some(c => c.slug === selection)) channel.value = selection;
    if (channels.length) return loadCatalog();
    part('filter').hidden = true;
    catalog = null;
    rows.replaceChildren();
    season.replaceChildren();
    part('info').textContent = '';
    message.textContent = 'Нет активных каналов.';
  }

  function clearPreview() {
    preview.hidden = true;
    preview.removeAttribute('src');
    submit.disabled = true;
  }

  image.onchange = () => {
    clearPreview();
    const file = image.files[0];
    message.textContent = '';
    if (!file) return;
    function reject(reason) {
      if (image.files[0] !== file) return;
      message.dataset.error = 'true';
      message.textContent = reason;
    }
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
      return reject('Выберите PNG, JPEG или WebP.');
    }
    if (file.size > 3 * 1024 * 1024) return reject('Размер файла превышает 3 МБ.');
    const reader = new FileReader();
    reader.onerror = () => reject('Не удалось прочитать файл.');
    reader.onload = async () => {
      if (image.files[0] !== file) return;
      preview.src = reader.result;
      try {
        await preview.decode();
      } catch {
        return reject('Не удалось открыть изображение.');
      }
      if (image.files[0] !== file) return;
      if (Math.max(preview.naturalWidth, preview.naturalHeight) > 4096) {
        return reject('Ширина и высота должны быть не больше 4096 пикселей.');
      }
      preview.hidden = submit.disabled = false;
    };
    reader.readAsDataURL(file);
  };

  titleInput.oninput = () => titleInput.setCustomValidity('');
  create.onsubmit = event => {
    event.preventDefault();
    if (submit.disabled || create.hidden) return;
    const title = titleInput.value.trim();
    if (!title) {
      titleInput.setCustomValidity('Введите название игрушки.');
      titleInput.reportValidity();
      return;
    }
    const form = new FormData();
    form.set('title', title);
    form.set('price', String(part('price').valueAsNumber));
    form.set('image', image.files[0]);
    form.set('version', catalog.version);
    form.set('season_id', season.value);
    run(async () => {
      try {
        catalog = await request(endpoint() + '/toys', form);
      } catch (error) {
        if (error.code === 'catalog_changed' || error.code === 'season_closed') {
          await loadCatalog();
          throw new Error('Витрина изменилась. Проверьте сезон и список игрушек перед повторной отправкой.');
        }
        throw error;
      }
      scope.value = 'local';
      query.value = '';
      create.reset();
      clearPreview();
      render();
      message.textContent = title + ' · Игрушка добавлена в витрину.';
      return titleInput;
    });
  };

  part('reload').onclick = () => run(reload);
  if (channel) channel.onchange = () => {
    create.reset();
    clearPreview();
    scope.value = 'all';
    query.value = '';
    run(loadCatalog);
  };
  scope.onchange = query.oninput = () => { if (catalog) render(); };
  season.onchange = () => {
    message.textContent = '';
    render();
  };
  let stale = true;
  function showShop() {
    if (panel.hidden || busy || (!stale && catalog)) return;
    stale = false;
    run(reload);
  }
  document.addEventListener('global-catalog-updated', () => {
    stale = true;
    showShop();
  });
  new MutationObserver(showShop).observe(panel, {attributes:true, attributeFilter:['hidden']});
  document.addEventListener('DOMContentLoaded', showShop);
})();
