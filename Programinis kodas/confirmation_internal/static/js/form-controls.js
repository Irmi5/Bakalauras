// Pagerina formų pasirinkimo ir datos laukus nekeičiant jų duomenų perdavimo backendui.
(() => {
  const monthNames = Array.from({length: 12}, (_, month) => new Intl.DateTimeFormat('en-GB', {month: 'long'}).format(new Date(2026, month, 1)));
  const days = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'];
  const controllers = [];
  let active = null;
  let serial = 0;
  const icon = name => name === 'calendar' ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18"/></svg>' : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
  const two = value => String(value).padStart(2, '0');
  const iso = date => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
  // Paverčia įvestą datos tekstą tinkama datos reikšme.
  const parse = value => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return null;
    const [year, month, day] = value.split('-').map(Number);
    const d = new Date(year, month - 1, day);
    return d.getFullYear() === year && d.getMonth() === month - 1 && d.getDate() === day ? d : null;
  };
  // Paruošia datos reikšmę rodyti valdiklio lauke.
  const format = value => {
    const d = parse(value);
    return d ? `${two(d.getDate())}/${two(d.getMonth() + 1)}/${d.getFullYear()}` : '';
  };
  const close = () => {
    if (!active) return;
    active.dismiss();
    active = null;
  };
  const open = controller => {
    if (active !== controller) close();
    active = controller;
    controller.show();
  };
  // Parenka pasirinkimo sąrašo vietą matomame lange.
  const dropdownPosition = (wrapper, panel, height = 335) => {
    const rect = wrapper.getBoundingClientRect();
    panel.classList.toggle('la-open-up', window.innerHeight - rect.bottom < height && rect.top > height);
  };


  // Pakeičia įprastą pasirinkimo lauką patogesniu valdikliu.
  const enhanceSelect = select => {
    if (select.dataset.laEnhanced) return;
    select.dataset.laEnhanced = '1';
    const wrapper = document.createElement('div');
    wrapper.className = 'la-select';
    select.parentNode.insertBefore(wrapper, select);
    wrapper.append(select);
    select.classList.add('la-native-control');
    select.tabIndex = -1;
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'la-trigger la-select-trigger';
    trigger.setAttribute('role', 'combobox');
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-label', select.closest('.field')?.querySelector('.field-title')?.textContent?.trim() || select.name || 'Choose option');
    const label = document.createElement('span');
    label.className = 'la-trigger-label';
    const chevron = document.createElement('span');
    chevron.className = 'la-trigger-icon';
    chevron.innerHTML = icon('chevron');
    trigger.append(label, chevron);
    const menu = document.createElement('div');
    menu.className = 'la-select-menu';
    menu.hidden = true;
    const list = document.createElement('div');
    list.className = 'la-options';
    const listId = 'la-options-' + ++serial;
    list.id = listId;
    list.setAttribute('role', 'listbox');
    trigger.setAttribute('aria-controls', listId);
    const search = document.createElement('input');
    search.type = 'search';
    search.className = 'la-search';
    search.placeholder = 'Search options...';
    search.setAttribute('aria-label', 'Search options');
    menu.append(search, list);
    wrapper.append(trigger, menu);
    let focusIndex = 0;
    const visibleOptions = () => [...list.querySelectorAll('.la-option:not([hidden])')];
    const focusOption = direction => {
      const available = visibleOptions();
      if (!available.length) return;
      focusIndex = Math.max(0, Math.min(available.length - 1, focusIndex + direction));
      available.forEach((item, idx) => item.classList.toggle('la-focused', idx === focusIndex));
      available[focusIndex].scrollIntoView({block: 'nearest'});
    };
    const choose = value => {
      if (select.disabled) return;
      select.value = value;
      select.dispatchEvent(new Event('change', {bubbles: true}));
      sync();
      close();
      trigger.focus();
    };
    const build = () => {
      const options = [...select.options];
      list.replaceChildren();
      for (const option of options) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'la-option';
        item.setAttribute('role', 'option');
        item.dataset.value = option.value;
        item.disabled = option.disabled;
        item.textContent = option.textContent.trim();
        item.addEventListener('click', event => {
          event.preventDefault();
          choose(option.value);
        });
        list.append(item);
      }
      search.hidden = options.length <= 7;
      search.value = '';
      focusIndex = Math.max(0, options.findIndex(option => option.value === select.value));
      sync();
    };
    const sync = () => {
      const selected = select.selectedOptions[0];
      label.textContent = selected?.textContent?.trim() || 'Choose an option';
      trigger.disabled = select.disabled;
      trigger.classList.toggle('la-placeholder', !select.value);
      for (const item of list.children) {
        const chosen = item.dataset.value === select.value;
        item.setAttribute('aria-selected', chosen ? 'true' : 'false');
        item.classList.toggle('la-selected', chosen);
      }
    };
    const controller = {
      show() {
        if (select.disabled) return;
        dropdownPosition(wrapper, menu, 310);
        menu.hidden = false;
        trigger.setAttribute('aria-expanded', 'true');
        wrapper.classList.add('la-is-open');
        focusIndex = Math.max(0, visibleOptions().findIndex(el => el.dataset.value === select.value));
        focusOption(0);
      },
      dismiss() {
        menu.hidden = true;
        trigger.setAttribute('aria-expanded', 'false');
        wrapper.classList.remove('la-is-open');
      },
      refresh: sync,
      wrapper,
    };
    trigger.addEventListener('click', event => {
      event.preventDefault();
      if (active === controller) close(); else open(controller);
    });
    trigger.addEventListener('keydown', event => {
      if (!['ArrowDown', 'ArrowUp', 'Enter', ' ', 'Escape'].includes(event.key)) return;
      event.preventDefault();
      if (event.key === 'Escape') return close();
      if (active !== controller) open(controller);
      if (event.key === 'ArrowDown') focusOption(1);
      if (event.key === 'ArrowUp') focusOption(-1);
      if (event.key === 'Enter' || event.key === ' ') visibleOptions()[focusIndex]?.click();
    });
    search.addEventListener('input', () => {
      const term = search.value.toLocaleLowerCase().trim();
      for (const item of list.children) item.hidden = !item.textContent.toLocaleLowerCase().includes(term);
      focusIndex = 0;
      focusOption(0);
    });
    search.addEventListener('keydown', event => {
      if (event.key === 'Escape') {event.preventDefault(); close(); trigger.focus();}
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {event.preventDefault(); focusOption(event.key === 'ArrowDown' ? 1 : -1);}
      if (event.key === 'Enter') {event.preventDefault(); visibleOptions()[focusIndex]?.click();}
    });
    select.addEventListener('change', sync);
    new MutationObserver(build).observe(select, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['disabled', 'label']});
    build();
    controllers.push(controller);
  };


  // Pakeičia datos lauką kalendoriumi išsaugodama formos reikšmę.
  const enhanceDate = input => {
    if (input.dataset.laEnhanced) return;
    input.dataset.laEnhanced = '1';
    const wrapper = document.createElement('div');
    wrapper.className = 'la-date';
    input.parentNode.insertBefore(wrapper, input);
    wrapper.append(input);
    input.type = 'hidden';
    input.classList.add('la-native-control');
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'la-trigger la-date-trigger';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-label', input.closest('.field')?.querySelector('.field-title')?.textContent?.trim() || 'Choose a date');
    const label = document.createElement('span');
    label.className = 'la-trigger-label';
    trigger.innerHTML = icon('calendar');
    trigger.append(label);
    const panel = document.createElement('div');
    panel.className = 'la-calendar';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Choose a date');
    panel.hidden = true;
    wrapper.append(trigger, panel);
    const selected = parse(input.value);
    let year = (selected || new Date()).getFullYear();
    let month = (selected || new Date()).getMonth();
    const refresh = () => {
      label.textContent = format(input.value) || 'DD / MM / YYYY';
      trigger.classList.toggle('la-placeholder', !input.value);
      trigger.disabled = input.disabled;
    };
    const setDate = value => {
      input.value = value;
      input.dispatchEvent(new Event('input', {bubbles: true}));
      input.dispatchEvent(new Event('change', {bubbles: true}));
      refresh();
      close();
      trigger.focus();
    };
    const navigate = delta => {
      const d = new Date(year, month + delta, 1);
      year = d.getFullYear();
      month = d.getMonth();
      render();
    };
    const render = () => {
      panel.replaceChildren();
      const header = document.createElement('div');
      header.className = 'la-cal-header';
      const prev = document.createElement('button');
      prev.type = 'button';
      prev.className = 'la-cal-nav';
      prev.textContent = '‹';
      prev.setAttribute('aria-label', 'Previous month');
      prev.addEventListener('click', () => navigate(-1));
      const monthSelect = document.createElement('select');
      monthSelect.className = 'la-cal-month';
      monthSelect.setAttribute('aria-label', 'Month');
      monthNames.forEach((name, value) => monthSelect.add(new Option(name, String(value), false, value === month)));
      monthSelect.addEventListener('change', () => {month = Number(monthSelect.value); render();});
      const yearSelect = document.createElement('select');
      yearSelect.className = 'la-cal-year';
      yearSelect.setAttribute('aria-label', 'Year');
      const min = Math.min(1900, year - 50);
      const max = Math.max(new Date().getFullYear() + 40, year + 20);
      for (let y = max; y >= min; y--) yearSelect.add(new Option(String(y), String(y), false, y === year));
      yearSelect.addEventListener('change', () => {year = Number(yearSelect.value); render();});
      const next = document.createElement('button');
      next.type = 'button';
      next.className = 'la-cal-nav';
      next.textContent = '›';
      next.setAttribute('aria-label', 'Next month');
      next.addEventListener('click', () => navigate(1));
      header.append(prev, monthSelect, yearSelect, next);
      panel.append(header);
      const grid = document.createElement('div');
      grid.className = 'la-cal-grid';
      for (const name of days) {
        const day = document.createElement('span');
        day.className = 'la-cal-weekday';
        day.textContent = name;
        grid.append(day);
      }
      const weekday = (new Date(year, month, 1).getDay() + 6) % 7;
      const datesInMonth = new Date(year, month + 1, 0).getDate();
      const cellCount = Math.ceil((weekday + datesInMonth) / 7) * 7;
      const now = iso(new Date());
      for (let i = 0; i < cellCount; i++) {
        const d = new Date(year, month, i - weekday + 1);
        const value = iso(d);
        const cell = document.createElement('button');
        cell.type = 'button';
        cell.className = 'la-cal-day';
        cell.textContent = d.getDate();
        cell.setAttribute('aria-label', new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'long', year: 'numeric'}).format(d));
        if (d.getMonth() !== month) cell.classList.add('la-other-month');
        if (value === now) cell.classList.add('la-today');
        if (value === input.value) {cell.classList.add('la-selected-day'); cell.setAttribute('aria-selected', 'true');}
        cell.addEventListener('click', () => setDate(value));
        grid.append(cell);
      }
      panel.append(grid);
      const footer = document.createElement('div');
      footer.className = 'la-cal-footer';
      const clear = document.createElement('button');
      clear.type = 'button';
      clear.textContent = 'Clear';
      clear.addEventListener('click', () => setDate(''));
      const today = document.createElement('button');
      today.type = 'button';
      today.textContent = 'Today';
      today.addEventListener('click', () => setDate(iso(new Date())));
      footer.append(clear, today);
      panel.append(footer);
    };
    const controller = {
      show() {
        if (input.disabled) return;
        const date = parse(input.value);
        if (date) {month = date.getMonth(); year = date.getFullYear();}
        render();
        dropdownPosition(wrapper, panel, 410);
        panel.hidden = false;
        wrapper.classList.add('la-is-open');
        trigger.setAttribute('aria-expanded', 'true');
      },
      dismiss() {
        panel.hidden = true;
        wrapper.classList.remove('la-is-open');
        trigger.setAttribute('aria-expanded', 'false');
      },
      refresh,
      wrapper,
    };
    trigger.addEventListener('click', event => {event.preventDefault(); if (active === controller) close(); else open(controller);});
    trigger.addEventListener('keydown', event => {if (event.key === 'Escape') {close(); return;} if (event.key === 'ArrowDown') {event.preventDefault(); open(controller);}});
    panel.addEventListener('keydown', event => {if (event.key === 'Escape') {event.preventDefault(); close(); trigger.focus();}});
    input.addEventListener('change', refresh);
    refresh();
    controllers.push(controller);
  };
  // Prijungia formos valdiklius prie puslapyje esančių laukų.
  const mount = () => {
    for (const select of document.querySelectorAll('select:not(.la-cal-month):not(.la-cal-year)')) enhanceSelect(select);
    for (const input of document.querySelectorAll('input[type="date"]')) enhanceDate(input);
  };
  document.addEventListener('pointerdown', event => {if (active && !active.wrapper.contains(event.target)) close();});
  document.addEventListener('keydown', event => {if (event.key === 'Escape' && active) close();});
  document.addEventListener('scroll', event => {if (active && event.target !== active.wrapper && !active.wrapper.contains(event.target)) close();}, true);
  window.LaistaFormControls = {mount, refresh() {controllers.forEach(controller => controller.refresh());}};
  // Paleidžia formos valdiklius be tiesioginių backend užklausų.
  const start = () => {
    mount();
    new MutationObserver(records => {
      if (records.some(record => [...record.addedNodes].some(node => node.nodeType === 1 && (node.matches?.('select,input[type="date"]') || node.querySelector?.('select,input[type="date"]'))))) mount();
    }).observe(document.body, {childList: true, subtree: true});
    document.addEventListener('reset', () => requestAnimationFrame(() => window.LaistaFormControls.refresh()));
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
