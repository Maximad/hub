(() => {
  const marker = document.querySelector('[data-observe]');
  const csrf = document.querySelector('[name=csrfmiddlewaretoken]');
  if (!marker || !csrf) return;
  const report = (step, mode = '') => {
    const body = new URLSearchParams({
      csrfmiddlewaretoken: csrf.value, journey: marker.value, step, mode,
    });
    fetch(marker.dataset.observe, {method: 'POST', credentials: 'same-origin', body,
      keepalive: true, referrerPolicy: 'same-origin'}).catch(() => {});
  };
  if (!marker.form) {
    report('home');
    document.querySelectorAll('[data-visit-intent]').forEach(link => {
      link.addEventListener('click', () => report('intent'), {once: true});
    });
    return;
  }
  let mode;
  let nonempty = false;
  function observeCart() {
    const selected = marker.form.querySelector('[name=fulfillment_mode]:checked')?.value || '';
    if (nonempty && mode !== selected) {
      mode = selected;
      report('cart', mode);
    }
  }
  marker.form.addEventListener('hub:cart-updated', event => {
    nonempty = event.detail.totalQty > 0;
    observeCart();
  });
  marker.form.addEventListener('change', observeCart);
})();
