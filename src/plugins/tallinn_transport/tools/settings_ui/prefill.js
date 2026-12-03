(async () => {
  const r = {};
  await until(() => entries().length === 3 && sel(1, 'toStop').value, 'prefill done', 8000);
  await sleep(300);
  r.language = document.getElementById('ttpLanguage').value;
  r.fontSize = document.getElementById('ttpFontSize').value;
  r.entries = entries().map((e, i) => ({
    values: ['transport', 'route', 'direction', 'fromStop', 'toStop'].map(f => sel(i, f).value),
    from: sel(i, 'fromStop').selectedOptions[0]?.textContent,
    to: sel(i, 'toStop').selectedOptions[0]?.textContent,
    warning: e.querySelector('.ttp-warning').hidden ? null : e.querySelector('.ttp-warning').textContent,
  }));
  r.addHidden = document.getElementById('ttpAddRouteBtn').hidden;
  r.form = formArrays();
  done(r);
})();
