// Only behaviour HTML/CSS cannot do: mobile menu, confirmation prompts, copy-to-clipboard.
(() => {
  const sidebar = document.getElementById('sidebar');
  const button = document.getElementById('menu-button');
  if (sidebar && button) {
    button.setAttribute('aria-controls', 'sidebar');
    button.setAttribute('aria-expanded', 'false');
    const backdrop = document.createElement('div');
    backdrop.className = 'sidebar-backdrop';
    backdrop.setAttribute('aria-hidden', 'true');
    document.body.appendChild(backdrop);
    const dismiss = document.createElement('button');
    dismiss.type = 'button';
    dismiss.className = 'sidebar-dismiss';
    dismiss.setAttribute('aria-label', 'Close menu');
    dismiss.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M5 5l14 14M19 5L5 19"/></svg>';
    sidebar.prepend(dismiss);
    const close = (restoreFocus = false) => {
      if (!sidebar.classList.contains('is-open')) return;
      sidebar.classList.remove('is-open');
      document.body.classList.remove('menu-open');
      button.setAttribute('aria-expanded', 'false');
      if (restoreFocus) button.focus();
    };
    const open = () => {
      sidebar.classList.add('is-open');
      document.body.classList.add('menu-open');
      button.setAttribute('aria-expanded', 'true');
      dismiss.focus();
    };
    button.addEventListener('click', () => sidebar.classList.contains('is-open') ? close() : open());
    backdrop.addEventListener('click', () => close());
    dismiss.addEventListener('click', () => close(true));
    document.addEventListener('keydown', event => { if (event.key === 'Escape') close(true); });
    window.addEventListener('resize', () => { if (window.innerWidth > 750) close(); });
  }

  // <form data-confirm="Question?"> or <button data-confirm="Question?">
  document.addEventListener('submit', event => {
    const submitter = event.submitter;
    const message = submitter?.dataset.confirm || event.target.dataset.confirm;
    const translate = window.LaistaI18n?.translate || (text => text);
    if (message && !window.confirm(translate(message))) event.preventDefault();
  });

  // <button data-copy="#input-id">
  document.addEventListener('click', async event => {
    const trigger = event.target.closest('[data-copy]');
    if (!trigger) return;
    const field = document.querySelector(trigger.dataset.copy);
    if (!field) return;
    try {
      await navigator.clipboard.writeText(field.value);
      trigger.textContent = 'Copied';
    } catch (error) {
      field.focus();
      field.select();
    }
  });
})();
