// Wakes Rose Hands' background worker whenever a page comes to the front: Chrome puts the worker to sleep when it has been
// quiet, and this brings it (and its link to Rose) back at once. It reads nothing from the page and sends nothing out.
(() => {
  const wake = () => { try { chrome.runtime.sendMessage({ wake: 1 }).catch(() => {}); } catch (e) { /* the extension was reloaded */ } };
  wake();
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") wake(); });
  window.addEventListener("focus", wake);
})();
