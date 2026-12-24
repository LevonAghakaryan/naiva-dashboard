/* Inbox page: tabs work even without an account (a file, not inline, so the CSP can forbid inline scripts). */
(function () {
  const ib = document.getElementById("ib");
  if (!ib || ib.dataset.account === "1") return; // inbox.js owns the tabs
  ib.querySelectorAll("[data-tab]").forEach((b) => b.disabled = b.dataset.tab !== "inbox");
})();
