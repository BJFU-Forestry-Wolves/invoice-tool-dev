const find = s => document.querySelector(s);
let start = Date.now(), timer;
window.startup.watch(({stage, reason, started}) => {
  start = started;
  find('#stage').textContent = stage;
  find('#reason').textContent = reason || '';
  find('progress').hidden = !!reason;
  find('div').hidden = !reason;
  find('#note').textContent = '';
  clearInterval(timer);
  const tick = () => find('#elapsed').textContent = '已用时 ' + Math.floor((Date.now()-start)/1000) + ' 秒';
  tick();
  if (!reason) timer = setInterval(tick, 500);
});
for (const button of document.querySelectorAll('button')) {
  button.onclick = async () => {
    button.disabled = true;
    try { find('#note').textContent = await window.startup.action(button.id); }
    finally { button.disabled = false; }
  };
}
