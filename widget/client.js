(() => {
  const tg = window.TelegramWidget;
  const el = id => document.getElementById(id);
  let state, busy = false, recovering = false;
  function read(text) {
    if (!text) return;
    try {
      const next = JSON.parse(text);
      if (typeof next.v === 'number' && (!state || next.v >= state.v)) state = next;
    } catch (_) {}
  }
  function draw() {
    if (!state) return;
    const active = state.status === 'playing';
    el('card').className = state.status;
    el('loot-label').textContent = ['banked', 'cleared'].includes(state.status) ? 'Збережено' : 'У руках';
    ['gold', 'best'].forEach(id => el(id).textContent = state[id]);
    el('total').textContent = state.bank;
    el('round').textContent = 'СКРИНЯ ' + (state.rounds + (active ? 1 : 0));
    el('risk').textContent = active ? state.risk + '%' : '—';
    el('note').textContent = state.note;
    el('scene-label').textContent = ({lost:'ЦЕ БУЛА НЕ ПРОСТО СКРИНЯ',banked:'ВЧАСНО ПІТИ — ТЕЖ ПЕРЕМОГА',cleared:'ЖОДНОГО ЗАМКА. ЛИШЕ ЗОЛОТО.'})[state.status] || 'НЕ БУДИ ТЕ, ЩО СПИТЬ';
    Array.from(el('locks').children).forEach((lock, i) => {
      lock.className = i < state.step ? 'done' : active && i === state.step ? 'next' : '';
      lock.textContent = i < state.step ? '✓' : i + 1;
    });
    el('open').textContent = busy ? 'Зачекай…' : active ? 'Відкрити замок · +' + state.reward : 'Наступна скриня';
    el('open').disabled = busy || recovering;
    el('bank').hidden = !active;
    el('bank').disabled = busy || recovering || !state.gold;
    el('sync').hidden = !recovering;
    el('sync').disabled = busy;
  }
  async function send(action) {
    if (busy) return;
    busy = true;
    draw();
    try {
      const answer = await tg.request(action);
      if (!answer.result) throw new Error('Empty answer');
      const result = JSON.parse(answer.result);
      if (result.error) throw new Error(result.error);
      read(answer.result);
      recovering = false;
      tg.HapticFeedback?.notificationOccurred(state.status === 'lost' ? 'warning' : 'success');
      draw();
    } catch (error) {
      recovering = true;
      draw();
      el('note').textContent = error.code === 'RATE_LIMITED' ? 'Трохи повільніше. Зачекай кілька секунд і онови стан.' : 'Відповідь не надійшла. Онови стан, щоб перевірити результат.';
    } finally {
      busy = false;
      el('sync').disabled = false;
      el('open').disabled = recovering;
      el('bank').disabled = recovering || !state?.gold;
      if (recovering) el('open').textContent = 'Перевір результат';
      else draw();
    }
  }
  if (!tg) {
    el('note').textContent = 'Для гри відкрий локальний перегляд або картку в Telegram.';
    el('open').disabled = true;
    return;
  }
  read(tg.chatData);
  draw();
  el('open').addEventListener('click', () => send((state?.status === 'playing' ? 'o:' : 'n:') + state?.v));
  el('bank').addEventListener('click', () => send('b:' + state?.v));
  el('sync').addEventListener('click', () => send('s'));
  tg.onEvent('chatDataChanged', () => { read(tg.chatData); if (!recovering) draw(); });
  tg.ready();
  send('s');
})();
