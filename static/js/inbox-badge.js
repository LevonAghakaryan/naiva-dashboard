/* Unread conversations badge on the «Նամակներ ու բոտեր» nav item (sidebar + phone bottom nav).
   inbox.js calls window.setInboxBadge(n) after its own refreshes. */
(function () {
  function set(n) {
    document.querySelectorAll("[data-inbox-badge]").forEach((el) => {
      el.textContent = n > 99 ? "99+" : String(n);
      el.hidden = !n;
    });
  }
  window.setInboxBadge = set;
  if (document.body.dataset.page === "inbox") return; // the page itself keeps it fresh
  fetch("/api/inbox/summary").then((r) => (r.ok ? r.json() : null)).then((d) => d && set(d.unread)).catch(() => {});
})();
