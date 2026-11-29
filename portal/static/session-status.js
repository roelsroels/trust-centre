(() => {
  const { check: statusUrl, account, tier } = document.currentScript.dataset;
  let checking = false;

  async function checkSession() {
    if (checking || document.hidden) return;
    checking = true;
    try {
      const response = await fetch(statusUrl, { cache: "no-store", redirect: "manual" });
      if (response.status === 401 || response.status === 403 || response.type === "opaqueredirect") {
        window.location.reload();
      } else if (response.ok) {
        const current = await response.json();
        if (String(current.account) !== account || String(current.tier) !== tier) {
          window.location.reload();
        }
      }
    } catch {
      // A temporary connection failure does not determine session validity.
    } finally {
      checking = false;
    }
  }

  window.addEventListener("focus", checkSession);
  window.addEventListener("pageshow", checkSession);
  document.addEventListener("visibilitychange", checkSession);
  window.setInterval(checkSession, 20000);
})();
