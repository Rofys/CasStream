import { paintToy } from './toy.js';

(() => {
  const panel = document.getElementById('winter-shop');
  const el = key => panel.querySelector('#ws-' + key);
  const api = '/api/channels/' + encodeURIComponent(panel.dataset.channel);
  let shop, collection, selected, pending;
  let viewingCollection = false, writing = false, generation = 0;
  const money = n => n.toLocaleString('ru-RU') + ' ' + shop.currency.symbol;

  async function request(path, body) {
    const response = await fetch(api + path, {
      method: body ? 'POST' : 'GET',
      cache: 'no-store',
      signal: AbortSignal.timeout(15000),
      headers: body ? {'Content-Type':'application/json',
        'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content} : {},
      body: JSON.stringify(body)
    });
    const data = await response.json();
    if (!response.ok) {
      const fallback = response.status === 403 ? 'Обновите страницу и проверьте доступ.' : 'Запрос не выполнен.';
      throw Object.assign(new Error(data.error || fallback), {status:response.status});
    }
    return data;
  }

  function text(parent, tag, content) {
    const node = document.createElement(tag);
    node.textContent = content;
    parent.append(node);
    return node;
  }

  function toy(parent, design) {
    const icon = document.createElement('span');
    icon.setAttribute('aria-hidden', 'true');
    icon.className = 'ws-toy';
    paintToy(icon, design);
    parent.append(icon);
  }

  function preview(offer) {
    selected = offer;
    el('title').textContent = offer.title;
    el('preview').replaceChildren();
    toy(el('preview'), offer.design);
    const remaining = shop.balance - offer.price;
    el('total').textContent = 'Цена ' + money(offer.price) + ' · ' +
      (remaining >= 0 ? 'Останется ' + money(remaining) : 'Не хватает ' + money(-remaining));
    el('confirm').disabled = remaining < 0;
    el('dialog').showModal();
  }

  function render(notice = '') {
    el('catalog').setAttribute('aria-pressed', !viewingCollection);
    el('collection').setAttribute('aria-pressed', viewingCollection);
    el('items').replaceChildren();
    el('badges').replaceChildren();
    el('retry').hidden = !pending || writing;
    el('refresh').disabled = writing;
    if (!shop) return;
    const rows = viewingCollection ? collection.items : shop.offers;
    let message = '';
    if (!rows.length) message = viewingCollection ? 'В коллекции пока нет игрушек.' :
      shop.purchases_enabled ? 'Пока нет товаров.' : 'Покупки временно отключены.';
    if (pending) message = writing ? 'Подтверждаем покупку…' :
      'Нет подтверждения покупки. Повторите запрос для получения чека.';
    el('message').textContent = [notice, message].filter(Boolean).join(' ');
    el('message').hidden = !el('message').textContent;
    for (const row of rows) {
      const card = document.createElement('article');
      toy(card, row.design);
      text(card, 'b', row.title);
      if (viewingCollection) {
        const labels = {free:'Подарок', purchase:'Покупка', reward:'Награда'};
        text(card, 'small', labels[row.source] || 'В коллекции');
        if (panel.dataset.season === '1') {
          const action = text(card, 'button', 'На ёлку');
          action.dataset.item = row.item_id;
          action.disabled = writing;
          action.onclick = () => document.dispatchEvent(new CustomEvent('winter-equip',{detail:row}));
        }
      } else {
        text(card, 'small', row.season_id ? 'Сезонная' : 'Постоянная');
        const action = text(card, 'button', row.owned ? 'В коллекции' : money(row.price));
        action.dataset.offer = row.offer_id;
        action.disabled = row.owned || !!pending;
        action.onclick = () => preview(row);
      }
      el('items').append(card);
    }
    if (viewingCollection) {
      for (const badge of collection.badges) {
        text(el('badges'), 'span', '✦ ' + badge.title + (badge.rank ? ' №' + badge.rank : ''));
      }
    }
  }

  function displayError(error, notice = '') {
    el('login').hidden = error.status !== 401;
    el('message').hidden = false;
    el('message').textContent = notice + ' ' + (error.status ? error.message :
      'Не удалось обновить магазин. Проверьте соединение.');
  }

  async function refresh(notice = '') {
    if (writing) return;
    const sequence = ++generation;
    try {
      const result = await Promise.all([request('/shop'), request('/collection')]);
      if (sequence !== generation) return;
      [shop, collection] = result;
      el('login').hidden = true;
      el('balance').textContent = 'Баланс · ' + money(shop.balance);
      const wallet = document.querySelector('.channel-wallet .balance-value');
      if (wallet) wallet.textContent = shop.balance;
      render(notice);
    } catch (error) {
      if (sequence === generation) displayError(error, notice);
    }
  }

  async function purchase() {
    if (!pending || writing) return;
    writing = true;
    ++generation;
    render();
    let notice;
    try {
      const receipt = await request('/purchases', pending);
      pending = null;
      notice = '«' + receipt.item.title + '» добавлено в коллекцию.';
      viewingCollection = true;
      document.dispatchEvent(new Event('winter-purchased'));
    } catch (error) {
      // A transport failure can occur after commit. Replay the exact order only on demand.
      if (error.status && error.status < 500) {
        pending = null;
        notice = error.message;
        el('login').hidden = error.status !== 401;
      }
    } finally {
      writing = false;
      render(notice);
    }
    if (!pending) await refresh(notice);
  }

  el('confirm').onclick = () => {
    if (pending || !selected) return;
    pending = {offer_id:selected.offer_id, expected_price:selected.price, request_id:crypto.randomUUID()};
    el('dialog').close();
    purchase();
  };
  el('cancel').onclick = () => el('dialog').close();
  el('retry').onclick = purchase;
  el('refresh').onclick = () => refresh();
  for (const tab of ['catalog', 'collection']) {
    el(tab).onclick = () => {
      viewingCollection = tab === 'collection';
      render();
      refresh();
    };
  }
  document.addEventListener('winter-collection-refresh', () => refresh());
  refresh();
})();
