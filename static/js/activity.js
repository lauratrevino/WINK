// Counts time only while this page is on screen AND being used.
(function () {
  const tag = document.currentScript;
  const token = tag.getAttribute('data-csrf');
  const IDLE_MS = 5 * 60 * 1000;   // no mouse, keys, touch or scroll: stop counting
  const SEND_EVERY = 30;           // seconds
  const visit = Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
  let lastUsed = Date.now();
  let lastTick = Date.now();
  let pending = 0;                 // milliseconds not yet reported

  // A demo shuts down after 30 minutes without use. The time of last use is
  // shared, so working in one tab keeps the others open.
  const isDemo = tag.getAttribute('data-demo') === '1';
  const DEMO_IDLE_MS = 30 * 60 * 1000;
  const KEY = 'wink_demo_used';
  let shared = Date.now();
  let ended = false;

  function lastShared() {
    try { return Number(localStorage.getItem(KEY)) || shared; } catch (e) { return shared; }
  }
  function markUsed() {
    shared = Date.now();
    try { localStorage.setItem(KEY, String(shared)); } catch (e) { /* storage blocked */ }
  }
  function endIfIdle() {
    if (!isDemo) return false;
    if (!ended && Date.now() - lastShared() >= DEMO_IDLE_MS) {
      ended = true;
      window.winkLogout();
    }
    return ended;
  }
  function used() {
    if (endIfIdle()) return;
    lastUsed = Date.now();
    if (isDemo && lastUsed - lastShared() > 5000) markUsed();
  }
  if (isDemo) markUsed();

  ['pointerdown', 'pointermove', 'keydown', 'scroll', 'wheel', 'touchstart', 'input'].forEach(function (name) {
    document.addEventListener(name, used, { capture: true, passive: true });
  });

  function count() {
    const now = Date.now();
    // Capped so a computer waking from sleep does not add the hours asleep.
    const step = Math.min(now - lastTick, 2000);
    lastTick = now;
    if (document.visibilityState === 'visible' && now - lastUsed < IDLE_MS) pending += step;
  }

  function send(first) {
    const seconds = Math.min(Math.floor(pending / 1000), 60);
    if (!seconds && !first) return;
    pending -= seconds * 1000;
    fetch('/activity', {
      method: 'POST', keepalive: true, credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
      body: JSON.stringify({ visit: visit, path: location.pathname, seconds: seconds })
    }).catch(function () {});
  }

  setInterval(function () {
    if (endIfIdle()) return;
    count();
    if (pending >= SEND_EVERY * 1000) send();
  }, 1000);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') { count(); send(); }
    else if (!endIfIdle()) { lastTick = Date.now(); used(); }
  });
  window.addEventListener('pagehide', function () { count(); send(); });
  send(true);
})();
