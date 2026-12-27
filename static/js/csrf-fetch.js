













// Lets the server show times on this device's clock.
try {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) document.cookie = `tz=${zone}; path=/; max-age=31536000; SameSite=Lax`;
} catch (e) { /* the account's saved time zone is used instead */ }

(function() {
  const token = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content');
  const originalFetch = window.fetch;
  window.fetch = function(input, init) {
    init = init || {};
    const method = (init.method || 'GET').toUpperCase();
    if (token && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      const headers = new Headers(init.headers || {});
      if (!headers.has('X-CSRFToken')) headers.set('X-CSRFToken', token);
      init.headers = headers;
    }
    return originalFetch(input, init);
  };
})();
