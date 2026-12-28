(() => {
  for (const root of document.querySelectorAll('[data-pilot]')) {
    const fields = [...root.querySelectorAll('[data-amount]')];
    const units = root.querySelector('[data-units]');
    const output = root.querySelector('output');
    const empty = output.value;
    const format = new Intl.NumberFormat('en-US', {maximumFractionDigits: 0});
    function update() {
      const total = fields.reduce((sum, field) =>
        sum + field.valueAsNumber * Number(field.dataset.amount), Number(root.dataset.base));
      const hourly = total / units.valueAsNumber;
      const valid = [units, ...fields].every(field => field.validity.valid)
        && Number.isSafeInteger(total) && Number.isFinite(hourly);
      output.value = valid
        ? `المساهمة التقديرية ${format.format(total)} ل.س · ${format.format(hourly)} ل.س للساعة`
        : empty;
    }
    root.addEventListener('input', update);
    update();
  }
})();
