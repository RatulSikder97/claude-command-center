/* FleetDeck website: theme toggle, copy buttons, install tabs, the live fleet board,
   screenshot zoom, live version. No dependencies, no tracking. */
(function () {
  "use strict";
  var root = document.documentElement;
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------------------------------------------------------- theme */
  var toggle = document.querySelector(".theme-toggle");
  var systemDark = window.matchMedia("(prefers-color-scheme: dark)");
  function current() {
    return root.getAttribute("data-theme") || (systemDark.matches ? "dark" : "light");
  }
  function syncToggle() {
    if (!toggle) return;
    var c = current();
    toggle.setAttribute("data-current", c);
    toggle.setAttribute("aria-label", c === "dark" ? "Switch to light theme" : "Switch to dark theme");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", c === "dark" ? "#1e1e2e" : "#eff1f5");
  }
  if (toggle) {
    toggle.addEventListener("click", function () {
      var next = current() === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("fd-theme", next); } catch (e) { /* not saved: fine */ }
      syncToggle();
    });
    if (systemDark.addEventListener) systemDark.addEventListener("change", syncToggle);
    syncToggle();
  }

  /* ---------------------------------------------------------- header border on scroll */
  var header = document.querySelector(".site-header");
  if (header) {
    var onScroll = function () { header.classList.toggle("scrolled", window.scrollY > 8); };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  /* ---------------------------------------------------------- copy buttons */
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy") ? resolve() : reject(); } catch (e) { reject(e); }
      document.body.removeChild(ta);
    });
  }
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    var label = btn.querySelector(".label");
    btn.addEventListener("click", function () {
      var src = document.getElementById(btn.getAttribute("data-copy"));
      if (!src) return;
      copyText(src.textContent.trim()).then(function () {
        btn.classList.add("done"); if (label) label.textContent = "Copied";
      }, function () {
        if (label) label.textContent = "Press ⌘C";
        var range = document.createRange(); range.selectNodeContents(src);
        var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      });
      clearTimeout(btn._t);
      btn._t = setTimeout(function () { btn.classList.remove("done"); if (label) label.textContent = "Copy"; }, 1800);
    });
  });

  /* ---------------------------------------------------------- install tabs */
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role="tab"]'));
  function selectTab(tab, focus) {
    tabs.forEach(function (t) {
      var on = t === tab;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tab.focus();
  }
  tabs.forEach(function (t, i) {
    t.addEventListener("click", function () { selectTab(t); });
    t.addEventListener("keydown", function (e) {
      var n = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (e.key === "Home") n = -i; else if (e.key === "End") n = tabs.length - 1 - i;
      if (n === undefined) return;
      e.preventDefault();
      selectTab(tabs[(i + n + tabs.length) % tabs.length], true);
    });
  });

  /* ---------------------------------------------------------- the live fleet board */
  var board = document.getElementById("board-list");
  if (board) {
    var STATUS = {
      permission: { glyph: "▲", label: "Permission required", rank: 0 },
      waiting:    { glyph: "◐", label: "Waiting for input",   rank: 1 },
      running:    { glyph: "●", label: "Running",             rank: 2 },
      failed:     { glyph: "✗", label: "Failed",              rank: 3 },
      completed:  { glyph: "✓", label: "Completed",           rank: 4 }
    };
    var agents = [
      { name: "add-stripe-webhooks", proj: "billing-api", st: "running" },
      { name: "migrate-auth-to-oidc", proj: "web-console", st: "running" },
      { name: "draft-release-notes", proj: "personal-blog", st: "waiting" },
      { name: "fix-flaky-e2e", proj: "web-console", st: "running" },
      { name: "backfill-partitions", proj: "data-pipeline", st: "completed" },
      { name: "profile-render-loop", proj: "raytracer", st: "running" }
    ];
    // a scripted afternoon: who needs you rises to the top
    var script = [
      [1, "permission", "needs permission to run a migration"],
      [3, "completed"], [2, "running"], [5, "completed"],
      [1, "running"], [0, "waiting", "is waiting for your answer"],
      [3, "running"], [4, "running"], [0, "running"], [5, "running"],
      [3, "failed"], [2, "completed"], [4, "completed"], [3, "running"]
    ];
    var needEl = document.getElementById("board-need");
    var actEl = document.getElementById("board-active");
    var toast = document.getElementById("board-toast");
    var rows = agents.map(function (a) {
      var li = document.createElement("li");
      li.className = "agent";
      li.innerHTML = '<span class="g"></span><span class="name"></span><span class="proj"></span><span class="st"></span>';
      li.querySelector(".name").textContent = a.name;
      li.querySelector(".proj").textContent = a.proj;
      a.el = li;
      return li;
    });

    function paint(a) {
      var s = STATUS[a.st];
      a.el.querySelector(".g").textContent = s.glyph;
      a.el.querySelector(".g").className = "g st-" + a.st;
      var st = a.el.querySelector(".st");
      st.textContent = s.label; st.className = "st st-" + a.st;
      a.el.classList.toggle("attn", a.st === "permission" || a.st === "waiting");
    }
    function order() {
      return agents.slice().sort(function (x, y) {
        return STATUS[x.st].rank - STATUS[y.st].rank || agents.indexOf(x) - agents.indexOf(y);
      });
    }
    function render(animate) {
      var first = new Map();
      if (animate) agents.forEach(function (a) { first.set(a, a.el.getBoundingClientRect().top); });
      order().forEach(function (a) { board.appendChild(a.el); });
      var need = agents.filter(function (a) { return a.st === "permission" || a.st === "waiting"; }).length;
      var act = agents.filter(function (a) { return a.st !== "completed" && a.st !== "failed"; }).length;
      needEl.textContent = "▲ " + need + " need you";
      needEl.hidden = need === 0;
      actEl.textContent = "● " + act + " active";
      if (!animate) return;
      agents.forEach(function (a) {   // FLIP: slide rows from their old place
        var dy = first.get(a) - a.el.getBoundingClientRect().top;
        if (!dy) return;
        a.el.animate([{ transform: "translateY(" + dy + "px)" }, { transform: "none" }],
                     { duration: 520, easing: "cubic-bezier(.2,.75,.2,1)" });
      });
    }
    agents.forEach(paint);
    render(false);

    if (!reduceMotion) {
      var step = 0, timer = null, toastTimer = null;
      var tick = function () {
        var ev = script[step % script.length]; step++;
        var a = agents[ev[0]];
        a.st = ev[1]; paint(a); render(true);
        if (ev[2]) {
          a.el.classList.remove("flash"); void a.el.offsetWidth; a.el.classList.add("flash");
          toast.innerHTML = "";
          var strong = document.createElement("span"); strong.textContent = "▲ " + a.name;
          var small = document.createElement("small"); small.textContent = ev[2];
          toast.appendChild(strong); toast.appendChild(small);
          toast.classList.add("show");
          clearTimeout(toastTimer);
          toastTimer = setTimeout(function () { toast.classList.remove("show"); }, 3200);
        }
      };
      var start = function () { if (!timer) timer = setInterval(tick, 2300); };
      var stop = function () { clearInterval(timer); timer = null; };
      // only animate while the board is on screen and the tab is visible
      if ("IntersectionObserver" in window) {
        new IntersectionObserver(function (entries) {
          entries[0].isIntersecting && !document.hidden ? start() : stop();
        }, { threshold: 0.25 }).observe(board);
      } else { start(); }
      document.addEventListener("visibilitychange", function () { document.hidden ? stop() : null; });
    }
  }

  /* ---------------------------------------------------------- screenshot zoom */
  var dialog = document.getElementById("zoom");
  if (dialog && dialog.showModal) {
    var zImg = dialog.querySelector("img"), zCap = dialog.querySelector(".zoom-cap");
    document.querySelectorAll(".shot").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var img = btn.querySelector("img");
        zImg.src = btn.getAttribute("data-full"); zImg.alt = img.alt;
        zCap.textContent = img.alt;
        dialog.showModal();
      });
    });
    dialog.addEventListener("click", function (e) { if (e.target === dialog || e.target.closest(".zoom-close")) dialog.close(); });
  } else {
    document.querySelectorAll(".shot").forEach(function (btn) {
      btn.addEventListener("click", function () { window.open(btn.getAttribute("data-full"), "_blank", "noopener"); });
    });
  }

  /* ---------------------------------------------------------- live version + stars */
  try {
    fetch("https://pypi.org/pypi/fleetdeck/json", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var v = d && d.info && d.info.version;
        if (!v || !/^[0-9][0-9a-z.+-]*$/i.test(v)) return;
        document.querySelectorAll("[data-version]").forEach(function (el) { el.textContent = "v" + v; });
      }).catch(function () {});
    fetch("https://api.github.com/repos/RatulSikder97/fleetdeck")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var n = d && d.stargazers_count;
        if (typeof n !== "number" || n < 10) return;   // too few to be worth showing
        document.querySelectorAll("[data-stars]").forEach(function (el) {
          el.textContent = n >= 1000 ? (n / 1000).toFixed(1).replace(/\.0$/, "") + "k" : String(n);
          el.hidden = false;
        });
      }).catch(function () {});
  } catch (e) { /* offline: static values stay */ }
})();
