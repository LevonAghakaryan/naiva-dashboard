/* Shared formatting helpers (PROJECT.md §4). Exposed as window.fmt */
(function () {
  const MONTHS = ["Հունվ", "Փետր", "Մարտ", "Ապր", "Մայիս", "Հունիս", "Հուլիս", "Օգոստ", "Սեպտ", "Հոկտ", "Նոյ", "Դեկտ"];

  function trim(n) {
    return n.toFixed(1).replace(/\.0$/, "");
  }

  const fmt = {
    /** 48230 → 48.2K, 1200000 → 1.2M, 950 → 950 */
    compact(n) {
      n = Number(n) || 0;
      const abs = Math.abs(n);
      if (abs >= 1e6) return trim(n / 1e6) + "M";
      if (abs >= 1e3) return trim(n / 1e3) + "K";
      return String(Math.round(n));
    },

    /** 48230 → 48,230 */
    full(n) {
      return Math.round(Number(n) || 0).toLocaleString("en-US");
    },

    /** 1240000 → ֏1,240,000 */
    amd(n) {
      return "֏" + fmt.full(n);
    },

    /** 1240000 → ֏1.24M, 310000 → ֏310K, -12400 → −֏12.4K */
    amdShort(n) {
      n = Number(n) || 0;
      const abs = Math.abs(n);
      const sign = n < 0 ? "−" : "";
      let body;
      if (abs >= 1e6) body = (abs / 1e6).toFixed(2).replace(/\.?0+$/, "") + "M";
      else if (abs >= 1e3) body = trim(abs / 1e3) + "K";
      else body = String(Math.round(abs));
      return sign + "֏" + body;
    },

    /** "2026-11-05" → "Նոյ 5" (date-only strings are read as local dates) */
    dayMonth(iso) {
      const [, m, d] = String(iso).slice(0, 10).split("-").map(Number);
      return `${MONTHS[m - 1]} ${d}`;
    },

    percent(n) {
      return trim(Number(n) || 0) + "%";
    },

    /** Relative Armenian time: "15 րոպե առաջ" */
    ago(iso) {
      if (!iso) return "";
      const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
      if (min < 1) return "հենց նոր";
      if (min < 60) return `${min} րոպե առաջ`;
      const h = Math.round(min / 60);
      if (h < 24) return `${h} ժամ առաջ`;
      return `${Math.round(h / 24)} օր առաջ`;
    },

    escape(s) {
      return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    },

    // A link from data (Instagram permalinks): only http(s) or a same-site path, never javascript:/data:.
    safeUrl(u) {
      const s = String(u ?? "").trim();
      // "/\evil.com" and "/<tab>/evil.com" are read by browsers as "//evil.com" (another site)
      if (/[\\\u0000-\u0020\u007f]/.test(s)) return "";
      if (s.startsWith("/") && !s.startsWith("//")) return s;
      try {
        const url = new URL(s);
        return url.protocol === "https:" || url.protocol === "http:" ? url.href : "";
      } catch { return ""; }
    },

    // For url('…') inside a style="" attribute: no quote or bracket can end the CSS string.
    // Takes a safeUrl() result (already %-encoded, so no second encodeURI that would turn %20 into %2520).
    cssUrl(u) {
      return String(u ?? "").replace(/['"()\\\s]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase().padStart(2, "0"));
    },
  };

  window.fmt = fmt;

  // <img data-hide-broken>: a picture that fails to load is removed. One listener instead of inline
  // onerror="" handlers, which the Content-Security-Policy (script-src 'self') blocks.
  document.addEventListener("error", (e) => {
    const el = e.target;
    if (el instanceof HTMLImageElement && el.hasAttribute("data-hide-broken")) el.remove();
  }, true);

  // Any element with data-compact="12345" gets the compact form.
  document.querySelectorAll("[data-compact]").forEach((el) => {
    el.textContent = fmt.compact(el.dataset.compact);
  });
})();
