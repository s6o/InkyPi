const log = [];
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function until(fn, label, ms = 5000) {
  for (let t = 0; t < ms; t += 50) { try { if (fn()) return true; } catch (e) {} await sleep(50); }
  log.push('TIMEOUT ' + label); return false;
}
const entries = () => [...document.querySelectorAll('.ttp-route')];
const sel = (i, f) => entries()[i].querySelector(`select[name="${f}[]"]`);
const opts = s => [...s.options].filter(o => o.value).map(o => o.textContent);
async function choose(s, value) { s.value = value; s.dispatchEvent(new Event('change')); }
function formArrays() {
  const fd = new FormData(document.getElementById('settingsForm')); const o = {};
  for (const k of ['language', 'fontSize', 'transport[]', 'route[]', 'direction[]', 'fromStop[]', 'toStop[]']) o[k] = fd.getAll(k);
  return o;
}
function done(result) {
  const pre = document.createElement('pre'); pre.id = 'ttp-result';
  pre.textContent = JSON.stringify({...result, log}, null, 1); document.body.append(pre);
}
window.addEventListener('error', e => log.push('JSERROR ' + e.message));
