/* Inbox page without Instagram: only the two tabs. «Բոտեր» opens empty (bots.js); creating an automation is
   refused by the server (409) with «connect Instagram». (A file, not inline, so the CSP can forbid inline scripts.) */
(function () {
  const ib = document.getElementById("ib");
  if (!ib || ib.dataset.account === "1") return; // inbox.js owns the tabs
  const buttons = [...ib.querySelectorAll("[data-tab]")];
  const current = () => (new URL(location.href).searchParams.get("tab") === "bots" ? "bots" : "inbox");

  function show(tab) {
    buttons.forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
    document.getElementById("tab-inbox").hidden = tab !== "inbox";
    document.getElementById("tab-bots").hidden = tab !== "bots";
    if (tab === "bots" && window.Bots) window.Bots.show();
  }
  function go(tab) {
    if (tab === current()) return;
    const u = new URL(location.href);
    if (tab === "bots") u.searchParams.set("tab", "bots");
    else { u.searchParams.delete("tab"); u.searchParams.delete("r"); }
    history.pushState(null, "", u);
    show(tab);
  }

  buttons.forEach((b) => b.addEventListener("click", () => go(b.dataset.tab)));
  ib.querySelector(".ib-tabs").addEventListener("keydown", (e) => { // ←/→ between the two tabs
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const next = current() === "inbox" ? "bots" : "inbox";
    go(next);
    buttons.find((b) => b.dataset.tab === next).focus();
  });
  window.addEventListener("popstate", () => show(current()));
  show(current());
})();
