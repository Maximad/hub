(() => {
  const form = document.querySelector('[data-manual-start]');
  if (!form) return;
  const mode = form.elements.mode;
  function showFields() {
    for (const [field, choice] of [['package', 'package'], ['voucher', 'pass']]) {
      const shown = mode.value === choice;
      form.querySelector('[data-field="' + field + '"]').hidden = !shown;
      form.elements[field].disabled = !shown;
      form.elements[field].required = shown;
    }
    form.querySelectorAll('[data-pricing]').forEach(p => { p.hidden = p.dataset.pricing !== mode.value; });
  }
  mode.addEventListener('change', showFields);
  form.addEventListener('change', event => {
    if (event.target !== form.elements.confirmed) form.elements.confirmed.checked = false;
  });
  showFields();

  const status = document.querySelector('[data-manual-status]');
  let panel = document.querySelector('[data-manual-panel]');
  let loading = false;
  const count = node => node.querySelectorAll('.desk-row.desk-alert').length;
  function button() {
    const refresh = panel.querySelector('[data-refresh]');
    refresh.hidden = false;
    refresh.addEventListener('click', () => update(true));
  }
  async function update(clicked = false) {
    if (loading || document.hidden) return;
    loading = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch('?panel=active', {cache: 'no-store', signal: controller.signal});
      if (!response.ok || response.redirected) throw Error();
      const html = new DOMParser().parseFromString(await response.text(), 'text/html');
      const updated = html.querySelector('[data-manual-panel]');
      if (!updated) throw Error();
      const onRefresh = document.activeElement === panel.querySelector('[data-refresh]');
      if (!clicked && panel.contains(document.activeElement) && !onRefresh) return;
      const urgent = count(updated);
      panel.replaceWith(updated);
      panel = updated;
      button();
      if (clicked || onRefresh) panel.querySelector('[data-refresh]').focus({preventScroll: true});
      const warning = urgent ? 'جلسات قريبة من الانتهاء أو تجاوزت الوقت المسموح: ' + urgent : '';
      if (status.textContent !== warning) status.textContent = warning;
      status.hidden = !urgent;
    } catch {
      status.hidden = false;
      status.textContent = 'تعذّر تحديث القائمة. الأوقات المعروضة قديمة. تحقّق من الاتصال وأعد التحديث.';
    } finally {
      clearTimeout(timeout);
      loading = false;
    }
  }
  button();
  setInterval(() => update(), 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) update(); });
})();
