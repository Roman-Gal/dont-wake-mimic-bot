// Only injected by the local preview. Never sent to Telegram.
(() => {
  const listeners = {};
  const state = /*INITIAL*/{};
  let inFlight = false;
  const tg = window.TelegramWidget = {
    chatData: JSON.stringify(state),
    onEvent(name, fn) { (listeners[name] ||= []).push(fn); },
    ready() {},
    HapticFeedback: { notificationOccurred() {} },
    async request(action) {
      if (inFlight) throw Object.assign(new Error('Busy'), { code: 'BUSY' });
      inFlight = true;
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const response = await fetch('/api/action', {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mimic-Preview': '1' },
          body: JSON.stringify({ action }), signal: controller.signal,
        });
        if (!response.ok) throw new Error('Request failed');
        tg.chatData = JSON.stringify(await response.json());
        (listeners.chatDataChanged || []).forEach(fn => fn());
        return { result: tg.chatData };
      } finally {
        clearTimeout(timeout);
        inFlight = false;
      }
    },
  };
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.source !== parent || !event.data?.theme) return;
    const light = event.data.theme === 'light';
    const palette = light ? {
      'bg-color': '#f5f5f0', 'text-color': '#242b25', 'hint-color': '#626e62',
      'accent-text-color': '#76571e', 'button-color': '#6b542d',
      'button-text-color': '#fffaf0', 'secondary-bg-color': '#e5e9df',
    } : {
      'bg-color': '#202322', 'text-color': '#efe9df', 'hint-color': '#b3b9b1',
      'accent-text-color': '#d6b574', 'button-color': '#dbba78',
      'button-text-color': '#24251e', 'secondary-bg-color': '#2b302b',
    };
    Object.entries(palette).forEach(([key, value]) => document.documentElement.style.setProperty('--tg-theme-' + key, value));
  });
  window.addEventListener('DOMContentLoaded', () => {
    new ResizeObserver(() => {
      parent.postMessage({ height: Math.ceil(document.getElementById('card').getBoundingClientRect().height) }, location.origin);
    }).observe(document.getElementById('card'));
  });
})();
