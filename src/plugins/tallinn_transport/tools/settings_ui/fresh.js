(async () => {
  const r = {};
  await until(() => entries().length === 1 && opts(sel(0, 'route')).length > 10, 'routes loaded');
  r.status = document.getElementById('ttpStatusText').textContent;
  r.transportOpts = opts(sel(0, 'transport'));
  r.selectedTransport = sel(0, 'transport').value;
  r.firstRoutes = opts(sel(0, 'route')).slice(0, 4);
  r.removeHiddenWithOne = entries()[0].querySelector('.remove-btn').hidden;

  await choose(sel(0, 'route'), '1');
  await until(() => opts(sel(0, 'direction')).length === 2, 'directions');
  r.directions = opts(sel(0, 'direction'));
  await choose(sel(0, 'direction'), 'a-b');
  await until(() => opts(sel(0, 'fromStop')).length > 10, 'stops');
  const from = sel(0, 'fromStop');
  r.fromCount = opts(from).length;
  r.toBeforeFrom = opts(sel(0, 'toStop')).length;
  await choose(from, from.options[6].value);              // 6th stop (index 0 is placeholder)
  r.fromName = from.options[from.selectedIndex].textContent;
  r.toCount = opts(sel(0, 'toStop')).length;
  r.toFirst = opts(sel(0, 'toStop'))[0];
  await choose(sel(0, 'toStop'), sel(0, 'toStop').options[3].value);
  r.toName = sel(0, 'toStop').options[sel(0, 'toStop').selectedIndex].textContent;

  // changing route clears everything below
  await choose(sel(0, 'route'), '2');
  await until(() => opts(sel(0, 'direction')).length === 2, 'route 2 directions');
  r.clearedAfterRouteChange = [sel(0, 'direction').value, opts(sel(0, 'fromStop')).length, opts(sel(0, 'toStop')).length];
  await choose(sel(0, 'route'), '1');
  await until(() => opts(sel(0, 'direction')).length === 2, 'directions again');
  await choose(sel(0, 'direction'), 'a-b');
  await until(() => opts(sel(0, 'fromStop')).length > 10, 'stops again');
  await choose(sel(0, 'fromStop'), sel(0, 'fromStop').options[1].value);
  await choose(sel(0, 'toStop'), sel(0, 'toStop').options[5].value);

  // add up to 3 routes; tram cascade in entry 2; trolleybus in entry 3
  document.getElementById('ttpAddRouteBtn').click();
  await until(() => entries().length === 2 && opts(sel(1, 'route')).length > 10, 'second entry');
  await choose(sel(1, 'transport'), 'tram');
  await until(() => opts(sel(1, 'route'))[0]?.startsWith('T1'), 'tram routes');
  r.tramRoutes = opts(sel(1, 'route'));
  document.getElementById('ttpAddRouteBtn').click();
  await until(() => entries().length === 3, 'third entry');
  await choose(sel(2, 'transport'), 'trol');
  await until(() => opts(sel(2, 'route')).length > 0 && opts(sel(2, 'route'))[0].startsWith('72'), 'trolleybus routes');
  r.trolRoutes = opts(sel(2, 'route')).map(s => s.split(' ')[0]);
  r.transportOptions = opts(sel(2, 'transport'));  // night buses excluded (PLAN D12)
  r.addHiddenAtThree = document.getElementById('ttpAddRouteBtn').hidden;
  r.titles = entries().map(e => e.querySelector('.ttp-route-title').textContent);

  // remove the middle one
  entries()[1].querySelector('.remove-btn').click();
  r.afterRemove = {count: entries().length, titles: entries().map(e => e.querySelector('.ttp-route-title').textContent),
                   addVisible: !document.getElementById('ttpAddRouteBtn').hidden};

  // language switch
  await choose(document.getElementById('ttpLanguage'), 'et');
  r.estonian = {title: entries()[0].querySelector('.ttp-route-title').textContent,
                label: entries()[0].querySelector('label[data-i18n="fromStop"]').textContent,
                transports: opts(sel(0, 'transport')), add: document.getElementById('ttpAddRouteBtn').textContent,
                placeholder: sel(1, 'direction').options[0].textContent};
  r.form = formArrays();
  done(r);
})();
