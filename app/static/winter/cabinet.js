(() => {
  const panel = document.getElementById('studio-winter');
  const el = key => panel.querySelector('#winter-' + key);
  const api = '/api/cabinet/season';
  const moderator = !!panel.dataset.season;
  const channel = encodeURIComponent(panel.dataset.channel || panel.closest('.studio').dataset.channel);
  const day = 86400000;
  const moscow = time => new Date(time + 3 * 3600000).toISOString().slice(0, 16);
  const utc = value => new Date(value + '+03:00').toISOString();
  const format = value => new Date(value).toLocaleString('ru-RU', {
    timeZone:'Europe/Moscow', dateStyle:'medium', timeStyle:'short'
  });
  let season, controls, decision, busy = false, page = 1, immediate = false;
  const base = () => '/api/channels/' + channel + '/seasons/' + season.season_id;

  async function request(url, method = 'GET', body) {
    const response = await fetch(url, {
      method, cache:'no-store', signal:AbortSignal.timeout(15000),
      headers:body ? {'Content-Type':'application/json',
        'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content} : {},
      body:JSON.stringify(body)
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const fallback = {401:'Войдите в аккаунт заново.',403:'Проверьте права и обновите страницу.',
        422:'Проверьте сроки и заполненные поля.',429:'Слишком много запросов. Повторите позже.'};
      if (response.status === 429) {
        const delay = Number(response.headers.get('Retry-After'));
        if (delay > 0) throw new Error('Повторите через ' + delay + ' сек.');
      }
      if (data?.code === 'capacity_in_use') {
        throw new Error('Ёлка №' + data.tree_number + ', ветка ' + data.slot_id +
          ' занята. Выберите больший лимит или освободите ветку. Вместимость не изменена.');
      }
      throw Object.assign(new Error(data?.error || fallback[response.status] || 'Сервер не ответил. Обновите данные.'),
        {status:response.status});
    }
    return data;
  }

  async function run(task, success = '') {
    if (busy) return;
    busy = true;
    const message = el('message');
    message.dataset.error = 'false';
    message.textContent = 'Загрузка…';
    for (const child of panel.children) if (child !== message) child.inert = true;
    try {
      await task();
      message.textContent = success;
    } catch (error) {
      message.dataset.error = 'true';
      message.textContent = error.name === 'Error' ? error.message :
        'Связь прервалась. Обновите данные перед повтором.';
      message.scrollIntoView({block:'nearest'});
    } finally {
      busy = false;
      for (const child of panel.children) child.inert = false;
    }
  }

  function people(key, rows, hidden) {
    const list = el(key);
    list.replaceChildren();
    if (!rows.length && key !== 'matches') list.textContent = hidden ? 'Скрытых участников нет.' :
      key === 'unplaced' ? 'Участников без размещений нет.' : 'На этой ёлке пока нет игрушек.';
    for (const row of rows) {
      const line = document.createElement('div');
      line.className = 'winter-row winter-person';
      const name = document.createElement('span');
      name.textContent = key === 'visible' ? row.nickname + ' · ' + row.title : row.nickname;
      const button = document.createElement('button');
      button.className = 'btn btn-secondary btn-sm';
      const concealed = row.hidden ?? hidden;
      if (key === 'matches') {
        const status = concealed ? 'Скрыт' : row.id ? 'На ёлке' : 'Без размещений';
        name.textContent = row.nickname + ' · ' + status;
      }
      button.type = 'button';
      button.textContent = concealed ? 'Вернуть' : 'Скрыть';
      button.onclick = () => confirmAction(concealed ? 'restore' : 'hide', row, !row.id);
      line.append(name,button);
      list.append(line);
    }
  }

  function showOccupancy(tree) {
    // Scheduled seasons have no placements yet.
    const occupied = tree.trees?.reduce((total,t)=>total+t.occupied,0) ?? 0;
    el('capacity-summary').textContent = 'Занято мест — ' + occupied + ' из ' +
      tree.capacity + ' · Ёлок — ' + tree.tree_count;
  }

  async function unplaced() {
    el('unplaced').textContent = 'Загрузка…';
    try {
      const data = await request(base() + '/participants/unplaced');
      people('unplaced',data.participants,false);
    } catch (error) {
      el('unplaced').textContent = error.name === 'Error' ? error.message :
        'Список недоступен. Откройте раздел ещё раз.';
    }
  }
  el('unplaced-group').ontoggle = () => {
    if (el('unplaced-group').open) run(unplaced);
  };

  let query = '';
  function clearMatches() {
    query = '';
    el('matches').replaceChildren();
    el('search-info').textContent = '';
  }
  el('query').oninput = clearMatches;
  async function search() {
    el('matches').replaceChildren();
    const info = el('search-info');
    info.textContent = 'Поиск…';
    try {
      const data = await request(base() + '/participants/search?q=' + encodeURIComponent(query));
      info.textContent = data.has_more ? 'Первые 50 результатов. Уточните запрос.' :
        data.participants.length ? 'Найдено — ' + data.participants.length : 'Участников с таким именем нет.';
      people('matches', data.participants.map(row => ({
        ...row, id:row.branch_id, nickname:(row.display_name || row.nickname) + ' (@' + row.username + ')'
      })));
    } catch (error) {
      info.textContent = error.name === 'Error' ? error.message : 'Не удалось выполнить поиск. Попробуйте ещё раз.';
    }
  }
  el('search').onsubmit = event => {
    event.preventDefault();
    query = el('query').value.trim();
    if (query) run(search);
  };

  async function participants() {
    el('matches').replaceChildren();
    el('unplaced').replaceChildren();
    el('visible').replaceChildren();
    el('hidden').replaceChildren();
    const [tree, hidden] = await Promise.all([
      request(base() + '/tree?tree=' + page), request(base() + '/participants/hidden')
    ]);
    if (!moderator) showOccupancy(tree);
    el('tree').replaceChildren(...tree.trees.map(t =>
      new Option('№' + t.tree_number + ' · ' + t.occupied + ' из ' + t.capacity, t.tree_number)));
    el('tree').value = page;
    people('visible',tree.placements,false);
    people('hidden',hidden.participants,true);
    if (el('unplaced-group').open) await unplaced();
    if (query) await search();
  }

  function describeGoals(goals) {
    return goals.map(({reward,threshold}) =>
      goalRows.find(row=>row.reward===reward).label + ' · ' + threshold);
  }
  function showGoals(live) {
    const saved = season?.goals || [];
    const locked = live && saved.length > 0;
    el('live-goals').hidden = !live || locked;
    el('goals-summary').hidden = !locked;
    if (locked) {
      el('goals-summary').querySelector('ul').replaceChildren(...describeGoals(saved).map(label=>{
        const li = document.createElement('li');
        li.textContent = label;
        return li;
      }));
      return;
    }
    el(live ? 'live-goals' : 'draft-goals').prepend(el('goals'));
    for (const {reward,enabled,input} of goalRows) {
      const goal = saved.find(item=>item.reward===reward);
      enabled.checked = !season || live || Boolean(goal);
      input.disabled = !enabled.checked;
      input.value = goal?.threshold ?? input.defaultValue;
    }
  }
  function readGoals() {
    const goals = [];
    for (const {reward,enabled,input} of goalRows) {
      if (!enabled.checked) continue;
      const threshold = input.valueAsNumber;
      if (goals.length && threshold <= goals[goals.length - 1].threshold) {
        input.setCustomValidity('Порог должен быть больше предыдущего.');
        input.reportValidity();
        input.setCustomValidity('');
        return null;
      }
      goals.push({reward,threshold});
    }
    return goals;
  }

  function updateSaveLabel() {
    el('save').textContent = immediate ? 'Включить ёлку сейчас' :
      season?.enabled ? 'Сохранить сроки' : 'Включить ёлку';
  }

  async function load() {
    if (moderator) return participants();
    el('capacity-form').hidden = el('dates').hidden = el('live').hidden = true;
    el('state').textContent = 'Настройки сезона';
    season = (await request(api)).season;
    const live = ['active','paused'].includes(season?.status);
    if (!live) {
      const scheduled = season?.status === 'scheduled' ||
        (season && !season.enabled && Date.parse(season.starts_at) > Date.now());
      immediate = !scheduled;
      if (!scheduled) {
        el('state').textContent = season ? 'Сезон завершён · Создать новый' : 'Новый сезон';
        season = null;
      } else {
        el('state').textContent = season.enabled ? 'Запланирован' : 'Отключён';
      }
      el('start').value = moscow(season ? Date.parse(season.starts_at) : Date.now());
      el('end').value = moscow(season ? Date.parse(season.ends_at) : Date.now() + 14 * day);
      updateSaveLabel();
      showGoals(false);
      el('dates').hidden = false;
      if (scheduled) {
        controls = await request(api + '/controls?season_id=' + season.season_id);
        showCapacity();
      }
      return;
    }
    controls = await request(api + '/controls?season_id=' + season.season_id);
    showCapacity();
    el('state').textContent = controls.paused ? 'Сезон на паузе' : 'Сезон активен';
    el('period').textContent = format(season.starts_at) + ' — ' + format(season.ends_at) + ' (МСК)';
    el('pause').textContent = controls.paused ? 'Возобновить сезон' : 'Поставить на паузу';
    el('place').textContent = controls.placements_enabled ? 'Запретить размещения' : 'Разрешить размещения';
    showGoals(true);
    el('live').hidden = false;
    page = Math.min(page, controls.tree_count);
    await participants();
  }

  function save(enabled, start, end, goals) {
    return request(api,'PUT',{season_id:season?.season_id ?? null, enabled,
      starts_at:start, ends_at:end, goals});
  }

  function confirmAction(action,row,withoutToy = false) {
    decision = {action,row,withoutToy};
    const closing = action === 'close';
    const hiding = action === 'hide';
    const goals = action === 'goals';
    el('question').textContent = goals ? 'Зафиксировать цели сезона?' : closing ? 'Завершить сезон сейчас?' :
      (hiding ? 'Скрыть участника ' : 'Вернуть участника ') + row.nickname + '?';
    el('effect').textContent = goals ? describeGoals(row).join('. ') +
      '. Уже достигнутые награды откроются сразу. Изменить пороги будет нельзя.' :
      closing ? 'Возобновить этот сезон будет нельзя. Для перерыва используйте паузу.' :
      hiding ? 'Имя исчезнет из списка участников. Размещать игрушки до возврата будет нельзя.' :
        'Имя снова появится в списке. Если у участника есть размещения, игрушка вернётся на свободную ветку.';
    el('reason-field').hidden = el('reason').disabled = closing || goals;
    el('reason').value = '';
    el('reason').setCustomValidity('');
    el('dialog').showModal();
  }
  el('reason').oninput = () => el('reason').setCustomValidity('');
  el('cancel').onclick = () => el('dialog').close();
  el('decision').onsubmit = event => {
    event.preventDefault();
    const {action,row,withoutToy} = decision;
    const reason = el('reason').value.trim();
    if (!el('reason').disabled && !reason) {
      el('reason').setCustomValidity('Укажите причину.');
      el('reason').reportValidity();
      return;
    }
    el('dialog').close();
    run(async () => {
      if (action === 'goals') {
        try {
          await request(api + '/goals','PATCH',{season_id:season.season_id,goals:row});
        } catch (error) {
          if (error.status === 409) await load();
          throw error;
        }
      } else if (action === 'close') {
        await save(false,season.starts_at,season.ends_at,season.goals);
        page = 1;
      } else if (action === 'hide') {
        const path = withoutToy ? '/participants/' + row.participant_id : '/placements/' + row.id;
        try {
          await request(base() + path + '/hide','POST',{reason});
        } catch (error) {
          if (error.status === 409 || error.status === 404) await load();
          throw error;
        }
      } else {
        try {
          const result = await request(base() + '/participants/' + row.participant_id + '/restore',
            'POST',{reason,public_slot_id:null,public_tree_number:page});
          page = result.public_tree_number || page;
        } catch (error) {
          if (error.status === 409 || error.status === 404) await load();
          throw error;
        }
      }
      await load();
    },{goals:'Цели сезона сохранены.',close:'Сезон завершён.',hide:'Участник скрыт.',restore:'Участник возвращён.'}[action]);
  };
  el('tree').onchange = () => {
    page = Number(el('tree').value);
    run(participants);
  };
  el('refresh').onclick = () => run(load);
  if (moderator) {
    season = {season_id:Number(panel.dataset.season)};
    panel.ontoggle = () => { if (panel.open) run(load); };
    if (panel.open) run(load);
    return;
  }

  el('capacity').oninput = () => {
    el('capacity-warning').hidden = !season.goals.some(goal=>goal.threshold > el('capacity').valueAsNumber);
  };
  function showCapacity() {
    el('capacity').value = controls.capacity;
    el('capacity').oninput();
    el('capacity-summary').textContent = 'Мест — ' + controls.capacity + ' · Ёлок — ' + controls.tree_count;
    if (!['active','paused'].includes(controls.status)) showOccupancy(controls);
    el('capacity-form').hidden = false;
  }
  el('capacity-form').onsubmit = event => {
    event.preventDefault();
    run(async () => {
      try {
        controls = await request(api + '/controls','PATCH',{season_id:season.season_id,
          version:controls.version, capacity:el('capacity').valueAsNumber});
      } catch (error) {
        if (error.status === 409) await load();
        else {
          el('capacity').value = controls.capacity;
          el('capacity').oninput();
        }
        throw error;
      }
      showCapacity();
      if (['active','paused'].includes(controls.status)) {
        page = Math.min(page,controls.tree_count);
        if (el('live').hidden) await load();
        else await participants();
      }
    },'Вместимость сохранена.');
  };

  const goalRows = [...el('goals').querySelectorAll('[data-reward]')].map(row => ({
    reward:row.dataset.reward, label:row.querySelector('span').textContent,
    enabled:row.querySelector('[type=checkbox]'), input:row.querySelector('[type=number]')
  }));
  for (const {enabled,input} of goalRows) {
    enabled.onchange = () => { input.disabled = !enabled.checked; };
  }
  el('dates').onsubmit = event => {
    event.preventDefault();
    const goals = readGoals();
    if (!goals) return;
    run(async () => {
      const start = immediate ? new Date().toISOString() : utc(el('start').value);
      // Preserve seconds from an existing schedule when only the other date changed.
      const end = season && el('end').value === moscow(Date.parse(season.ends_at))
        ? season.ends_at : utc(el('end').value);
      if (Date.parse(end) <= Math.max(Date.now(), Date.parse(start))) {
        throw new Error('Окончание должно быть позже начала и текущего времени.');
      }
      const keepStart = !immediate && season && el('start').value === moscow(Date.parse(season.starts_at));
      await save(true,keepStart ? season.starts_at : start,end,goals);
      await load();
    },'Настройки сохранены.');
  };
  el('start').oninput = () => {
    immediate = false;
    updateSaveLabel();
  };
  el('now').onclick = () => {
    immediate = true;
    el('start').value = moscow(Date.now());
    updateSaveLabel();
  };
  function toggle(field) {
    run(async () => {
      await request(api + '/controls','PATCH',{season_id:season.season_id,
        version:controls.version, [field]:!controls[field]});
      await load();
    },'Настройки обновлены.');
  }
  el('pause').onclick = () => toggle('paused');
  el('place').onclick = () => toggle('placements_enabled');

  el('close').onclick = () => confirmAction('close');
  el('live-goals').onsubmit = event => {
    event.preventDefault();
    const goals = readGoals();
    if (!goals) return;
    if (!goals.length) {
      const first = goalRows[0].enabled;
      first.setCustomValidity('Выберите хотя бы одну цель.');
      first.reportValidity();
      first.setCustomValidity('');
      return;
    }
    confirmAction('goals',goals);
  };
  function openPanel() {
    if (location.hash === '#studio-winter') run(load);
  }
  window.addEventListener('hashchange',openPanel);
  // studio.js can restore a panel via replaceState without a hashchange event.
  window.addEventListener('DOMContentLoaded',openPanel);
})();
