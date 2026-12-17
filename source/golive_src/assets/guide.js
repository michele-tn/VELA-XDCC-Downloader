/* VELA guide — interactions. Vanilla JS, no dependencies, no network requests. */
(function () {
  "use strict";
  var D = window.VELA_DATA || { errors: [], learn: [] };
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var finePointer = window.matchMedia("(pointer: fine)").matches;
  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function el(tag, attrs, html) {
    var e = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) { if (k === "class") e.className = attrs[k]; else e.setAttribute(k, attrs[k]); });
    if (html !== undefined) e.innerHTML = html;
    return e;
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }

  /* ---------- toast + copy ---------- */
  var toastT;
  function toast(msg) { var t = $("#toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(toastT); toastT = setTimeout(function () { t.classList.remove("on"); }, 2200); }
  function copyText(text) {
    function fallback() { var ta = el("textarea"); ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0"; document.body.appendChild(ta); ta.select(); var ok = false; try { ok = document.execCommand("copy"); } catch (e) { ok = false; } ta.remove(); toast(ok ? "Copied" : "Select and copy manually"); }
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(function () { toast("Copied to clipboard"); }, fallback); else fallback();
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-copy],[data-copy-text]");
    if (!b) return;
    if (b.dataset.copyText) { copyText(b.dataset.copyText); return; }
    var pre = document.getElementById(b.dataset.copy); if (!pre) return;
    var clone = pre.cloneNode(true); $$(".copy", clone).forEach(function (c) { c.remove(); });
    copyText(clone.textContent.trim());
  });

  /* ---------- typing headline ---------- */
  (function () {
    var target = $("#typed"); if (!target) return;
    var text = "Find the file.\nVELA does the rest.";
    if (reduce) { target.innerHTML = esc(text).replace("\n", "<br>"); return; }
    var i = 0;
    (function tick() {
      i++; target.innerHTML = esc(text.slice(0, i)).replace("\n", "<br>");
      if (i < text.length) setTimeout(tick, text[i - 1] === "." ? 260 : 38 + Math.random() * 40);
    })();
  })();

  /* ---------- halftone canvas (pointer-reactive dot field) ---------- */
  (function () {
    var c = $("#halftone"); if (!c || !c.getContext) return;
    var ctx = c.getContext("2d"), dpr = Math.min(window.devicePixelRatio || 1, 2), w, h, cols, rows, gap = 26;
    var mx = -999, my = -999, tx = -999, ty = -999, t0 = performance.now(), running = true, visible = true;
    function size() { var r = c.getBoundingClientRect(); w = r.width; h = r.height; c.width = w * dpr; c.height = h * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0); cols = Math.ceil(w / gap) + 1; rows = Math.ceil(h / gap) + 1; }
    function draw(now) {
      if (!running) return;
      var t = (now - t0) / 1000;
      mx += (tx - mx) * .08; my += (ty - my) * .08;
      ctx.clearRect(0, 0, w, h);
      for (var y = 0; y < rows; y++) {
        for (var x = 0; x < cols; x++) {
          var px = x * gap + (y % 2 ? gap / 2 : 0), py = y * gap;
          var wave = .5 + .5 * Math.sin(px * .012 + py * .018 - t * .9);
          var dx = px - mx, dy = py - my, d = Math.sqrt(dx * dx + dy * dy);
          var near = Math.max(0, 1 - d / 220);
          var fade = Math.max(0, 1 - py / (h * .95));
          var r = (.6 + wave * 1.5 + near * 4.2) * fade;
          if (r < .25) continue;
          ctx.beginPath(); ctx.arc(px, py, r, 0, 6.2832);
          ctx.fillStyle = near > .05 ? "rgba(234,88,12," + (.25 + near * .55) * fade + ")" : "rgba(28,25,23," + (.06 + wave * .07) * fade + ")";
          ctx.fill();
        }
      }
      if (!reduce && visible) requestAnimationFrame(draw);
    }
    size(); window.addEventListener("resize", size);
    if (finePointer) window.addEventListener("pointermove", function (e) { var r = c.getBoundingClientRect(); tx = e.clientX - r.left; ty = e.clientY - r.top; }, { passive: true });
    new IntersectionObserver(function (en) { var was = visible; visible = en[0].isIntersecting; if (visible && !was && !reduce) requestAnimationFrame(draw); }).observe(c);
    requestAnimationFrame(draw);
  })();

  /* ---------- hero tilt ---------- */
  (function () {
    var stack = $("#heroStack"); if (!stack || reduce || !finePointer) return;
    var desk = $(".desk", stack), phone = $(".phone", stack);
    window.addEventListener("pointermove", function (e) {
      var x = e.clientX / window.innerWidth - .5, y = e.clientY / window.innerHeight - .5;
      desk.style.transform = "rotateY(" + (12 + x * 10) + "deg) rotateX(" + (5 - y * 8) + "deg) rotateZ(-2deg) translateZ(0)";
      phone.style.transform = "rotateY(" + (-14 + x * 14) + "deg) rotateX(" + (6 - y * 10) + "deg) rotateZ(2deg) translate3d(" + x * 18 + "px," + y * 12 + "px,40px)";
    }, { passive: true });
  })();

  /* ---------- scroll: progress, nav, to-top, active section ---------- */
  (function () {
    var bar = $("#progress"), nav = $("#nav"), top = $("#toTop"), last = 0, ticking = false;
    function onScroll() {
      var y = window.scrollY, max = document.documentElement.scrollHeight - window.innerHeight;
      bar.style.width = (max > 0 ? (y / max) * 100 : 0) + "%";
      nav.classList.toggle("hide", y > 500 && y > last + 4);
      if (y < last - 4 || y < 500) nav.classList.remove("hide");
      top.classList.toggle("on", y > 900);
      last = y; ticking = false;
    }
    window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
    top.addEventListener("click", function () { window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" }); });
  })();
  /* active section in the nav */
  (function () {
    var links = $$(".nav a.link"), map = {};
    links.forEach(function (a) { map[a.getAttribute("href").slice(1)] = a; });
    var sectionObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting || !map[en.target.id]) return;
        links.forEach(function (a) { a.classList.remove("active"); a.removeAttribute("aria-current"); });
        map[en.target.id].classList.add("active"); map[en.target.id].setAttribute("aria-current", "true");
      });
    }, { rootMargin: "-45% 0px -50% 0px" });
    Object.keys(map).forEach(function (id) { var s = document.getElementById(id); if (s) sectionObserver.observe(s); });
  })();

  /* ---------- reveal + counters ---------- */
  (function () {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        en.target.classList.add("in"); io.unobserve(en.target);
        $$("[data-count]", en.target).forEach(countUp);
      });
    }, { threshold: .12 });
    $$(".reveal").forEach(function (e) { io.observe(e); });
    function countUp(node) {
      var end = parseInt(node.dataset.count, 10) || 0;
      if (reduce) { node.textContent = end; return; }
      var start = performance.now(), dur = 1300;
      (function f(now) { var p = Math.min(1, (now - start) / dur), e = 1 - Math.pow(1 - p, 3); node.textContent = Math.round(end * e); if (p < 1) requestAnimationFrame(f); })(start);
    }
  })();

  /* ---------- magnetic buttons + card glow ---------- */
  if (finePointer && !reduce) {
    $$(".magnetic").forEach(function (b) {
      b.addEventListener("pointermove", function (e) { var r = b.getBoundingClientRect(); b.style.setProperty("--mx", ((e.clientX - r.left - r.width / 2) * .25) + "px"); b.style.setProperty("--my", ((e.clientY - r.top - r.height / 2) * .35) + "px"); });
      b.addEventListener("pointerleave", function () { b.style.setProperty("--mx", "0px"); b.style.setProperty("--my", "0px"); });
    });
    document.addEventListener("pointermove", function (e) {
      var card = e.target.closest && e.target.closest(".card"); if (!card) return;
      var r = card.getBoundingClientRect(); card.style.setProperty("--gx", (e.clientX - r.left) + "px"); card.style.setProperty("--gy", (e.clientY - r.top) + "px");
    }, { passive: true });
  }

  /* ---------- tabs helper (roving, keyboard) ---------- */
  function tabs(root, onSelect) {
    var btns = $$('[role="tab"]', root), pill = $(".pill", root);
    function place(b) { if (pill) { pill.style.left = b.offsetLeft + "px"; pill.style.width = b.offsetWidth + "px"; } }
    function select(b, focus) {
      btns.forEach(function (x) { var on = x === b; x.setAttribute("aria-selected", on); x.tabIndex = on ? 0 : -1; });
      place(b); if (focus) b.focus(); onSelect(b);
    }
    btns.forEach(function (b, i) {
      b.addEventListener("click", function () { select(b); });
      b.addEventListener("keydown", function (e) {
        var k = e.key, j = k === "ArrowRight" ? (i + 1) % btns.length : k === "ArrowLeft" ? (i - 1 + btns.length) % btns.length : -1;
        if (j >= 0) { e.preventDefault(); select(btns[j], true); }
      });
    });
    var cur = btns.filter(function (b) { return b.getAttribute("aria-selected") === "true"; })[0] || btns[0];
    requestAnimationFrame(function () { select(cur); });
    window.addEventListener("resize", function () { place(btns.filter(function (b) { return b.getAttribute("aria-selected") === "true"; })[0]); });
  }

  /* ---------- showcase ---------- */
  (function () {
    var stage = $("#stage"), dark = $("#darkToggle"), platform = "android";
    var S = {
      android: { light: [["and_search_light", "Search"], ["and_results_light", "Results"], ["and_search_light", "Filters & chips"]], dark: [["and_search_dark", "Search"], ["and_downloads_dark", "Downloads"], ["and_panel_dark", "Command panel"]] },
      windows: { light: [["win_search_light", "Search with live results"], ["win_downloads_light", "Downloads"]], dark: [["win_search_dark", "Search"], ["win_downloads_dark", "Downloads"]] }
    };
    function render() {
      var theme = dark.checked ? "dark" : "light", list = S[platform][theme];
      stage.setAttribute("aria-labelledby", "tab-" + platform);
      var html;
      if (platform === "android") {
        html = '<div class="stage-grid">' + list.map(function (s, i) { return '<figure style="margin:0"><div class="frame phone"><img loading="lazy" src="media/shots/' + s[0] + '.png" alt="VELA Android, ' + esc(s[1]) + ' (' + theme + ' theme)" width="1080" height="2400"></div><figcaption class="caption">' + esc(s[1]) + "</figcaption></figure>"; }).join("") + "</div>";
      } else {
        html = '<div class="desk-pair">' + list.map(function (s) { return '<figure style="margin:0"><div class="frame"><img loading="lazy" src="media/shots/' + s[0] + '.png" alt="VELA Windows, ' + esc(s[1]) + ' (' + theme + ' theme)" width="1366" height="860"></div><figcaption class="caption">' + esc(s[1]) + "</figcaption></figure>"; }).join("") + "</div>";
      }
      stage.innerHTML = html; stage.classList.remove("fade-swap"); void stage.offsetWidth; stage.classList.add("fade-swap");
    }
    tabs($("#platformTabs"), function (b) { platform = b.dataset.platform; render(); });
    dark.addEventListener("change", render);
  })();

  /* ---------- spot video ---------- */
  (function () {
    var v = $("#spotVideo"); if (!v) return;
    tabs($("#videoTabs"), function (b) {
      var vert = b.dataset.video === "v", src = vert ? "media/vela-spot-1080x1920.mp4" : "media/vela-spot-1920x1080.mp4";
      if (v.currentSrc && v.currentSrc.indexOf(src) >= 0) return;
      v.pause(); v.className = vert ? "v" : "h";
      v.setAttribute("width", vert ? 1080 : 1920); v.setAttribute("height", vert ? 1920 : 1080);
      v.poster = vert ? "media/spot-poster-v.jpg" : "media/spot-poster.jpg";
      $("source", v).src = src; v.load();
    });
  })();

  /* ---------- scrollytelling ---------- */
  (function () {
    var steps = $$(".step"), layers = $$("#device .layer"), cap = $("#deviceCaption");
    var caps = ["$ unzip VELA-windows-x64.zip && XDCCDownloader.exe", "→ NICK u4817 · USER vela 0 * :VELA · MODE u4817 +i", "→ LIST   ← 322 #music 12 :Music only   ← 323 End of LIST", "Settings → Search mode → Global index (consent required)", "→ PRIVMSG Bot :xdcc send #12", "← DCC SEND … → TRANSFERRING 64% · 4.1 MB/s · ETA 0:12"];
    function show(i) {
      steps.forEach(function (s, j) { s.classList.toggle("active", j === i); });
      layers.forEach(function (l, j) { l.classList.toggle("on", j === i); });
      if (cap) cap.textContent = caps[i] || "";
    }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { if (en.isIntersecting) show(parseInt(en.target.dataset.shot, 10)); });
    }, { rootMargin: "-45% 0px -45% 0px" });
    steps.forEach(function (s) { io.observe(s); });
    show(0);
  })();

  /* ---------- scope demo ---------- */
  (function () {
    var nets = [
      { name: "ExampleNet", chans: ["#files", "#series", "#music", "#chat"], ex: ["#chat"] },
      { name: "OtherNet", chans: ["#docs", "#linux-iso", "#retro"], ex: [] },
      { name: "ThirdNet", chans: ["#audio", "#ebooks"], ex: [], excluded: true }
    ];
    var map = $("#netMap"), count = $("#scopeCount"), scope = "net";
    function render() {
      var n = 0, nn = 0;
      map.innerHTML = nets.map(function (net, i) {
        var netIn = scope === "net" ? !net.excluded : scope === "global" ? i === 0 : i === 0;
        var used = false;
        var chips = net.chans.map(function (c, j) {
          var exc = net.ex.indexOf(c) >= 0 || net.excluded;
          var on = !exc && netIn && (scope !== "single" || j === 0);
          if (on) { n++; used = true; }
          return '<span class="chan' + (on ? " in" : "") + '"' + (exc ? ' style="text-decoration:line-through"' : "") + ">" + esc(c) + "</span>";
        }).join("");
        if (used) nn++;
        return '<div class="net"><b>' + esc(net.name) + (net.excluded ? ' <span class="chip warn" style="font-size:11px;padding:2px 7px">excluded</span>' : "") + "</b><div>" + chips + "</div></div>";
      }).join("");
      count.textContent = n + " channel" + (n === 1 ? "" : "s") + " on " + nn + " network" + (nn === 1 ? "" : "s") + " · " + { single: "one channel you pick", global: "every channel of the selected network", net: "every network you know" }[scope];
    }
    $$("#scopeButtons button").forEach(function (b) {
      b.addEventListener("click", function () { scope = b.dataset.scope; $$("#scopeButtons button").forEach(function (x) { x.setAttribute("aria-pressed", x === b); }); render(); });
    });
    render();
  })();

  /* ---------- DCC address checker (mirrors core_dcc/address_policy.py) ---------- */
  (function () {
    var input = $("#ipIn"), verdict = $("#ipVerdict"), expl = $("#ipExplain");
    function classify(a) {
      var a0 = a[0], a1 = a[1], a2 = a[2];
      if (a0 === 0) return ["UNSPECIFIED", "0.0.0.0/8 means “this host”: never a valid peer (RFC 1122)."];
      if (a0 === 127) return ["LOOPBACK", "127.0.0.0/8 is your own computer (RFC 1122)."];
      if (a0 === 10 || (a0 === 172 && a1 >= 16 && a1 <= 31) || (a0 === 192 && a1 === 168)) return ["PRIVATE", "A private LAN address (RFC 1918): your router, NAS, printer…"];
      if (a0 === 169 && a1 === 254) return ["LINK_LOCAL", "169.254.0.0/16 is link-local (RFC 3927)."];
      if (a0 === 100 && a1 >= 64 && a1 <= 127) return ["RESERVED", "100.64.0.0/10 is carrier-grade NAT space (RFC 6598)."];
      if ((a0 === 192 && a1 === 0 && a2 === 2) || (a0 === 198 && a1 === 51 && a2 === 100) || (a0 === 203 && a1 === 0 && a2 === 113)) return ["RESERVED", "A documentation range (RFC 5737): it appears in examples, never on the Internet."];
      if (a0 === 198 && (a1 === 18 || a1 === 19)) return ["RESERVED", "198.18.0.0/15 is for benchmarking (RFC 2544)."];
      if (a0 >= 224 && a0 <= 239) return ["MULTICAST", "224.0.0.0/4 is multicast: not a single peer."];
      if (a0 >= 240) return ["RESERVED", "240.0.0.0/4 is reserved (RFC 1112)."];
      return ["PUBLIC", "A public address."];
    }
    function parse(s) {
      s = s.trim();
      if (/^\d{1,10}$/.test(s)) { var n = Number(s); if (n > 4294967295) return null; return [Math.floor(n / 16777216) % 256, Math.floor(n / 65536) % 256, Math.floor(n / 256) % 256, n % 256]; }
      var m = s.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
      if (!m) return null;
      var a = m.slice(1).map(Number); return a.every(function (x) { return x <= 255; }) ? a : null;
    }
    function run() {
      var raw = input.value, a = parse(raw);
      if (!a) { verdict.innerHTML = '<span class="dot"></span> Not an IPv4 address or DCC number'; expl.textContent = "DCC SEND carries the IPv4 address as an unsigned 32-bit number (a.b.c.d → a·2²⁴ + b·2¹⁶ + c·2⁸ + d). Host names are resolved and every returned address is checked."; return; }
      var c = classify(a), ip = a.join("."), num = ((a[0] * 16777216) + (a[1] * 65536) + (a[2] * 256) + a[3]);
      var ok = c[0] === "PUBLIC", local = ["PRIVATE", "LOOPBACK", "LINK_LOCAL"].indexOf(c[0]) >= 0;
      verdict.innerHTML = '<span class="dot ' + (ok ? "ok" : "bad") + '"></span> ' + (ok ? "Allowed" : "Blocked") + ' · <span class="mono">' + c[0] + "</span>";
      expl.innerHTML = "<b>" + ip + "</b> = <span class=\"mono\">" + num + "</span>. " + esc(c[1]) + " " + (ok ? "VELA connects only after you accepted the offer from the bot you asked." : local ? "Blocked by default; allowed only if you enable “Allow local DCC hosts” for your own LAN tests." : "Always blocked, even with “Allow local DCC hosts” on.");
    }
    input.addEventListener("input", run);
    $$("[data-ip]").forEach(function (b) { b.addEventListener("click", function () { input.value = b.dataset.ip; run(); }); });
    run();
  })();

  /* ---------- raw IRC line explainer (RFC 2812 §2.3.1, CTCP, DCC) ---------- */
  (function () {
    var input = $("#lineIn"), parts = $("#lineParts"), expl = $("#lineExplain"), ex = $("#lineExamples");
    var samples = [
      ["DCC SEND", input.value],
      ["JOIN", ":u4817!vela@host JOIN #files"],
      ["XDCC request", "PRIVMSG Bot :xdcc send #12"],
      ["Queue NOTICE", ":Bot!bot@host NOTICE u4817 :You have been queued, position 2"],
      ["DCC RESUME", "PRIVMSG Bot :\u0001DCC RESUME \"Ocean.Documentary.mkv\" 5000 4390912\u0001"],
      ["PING", "PING :irc.example.org"],
      ["474", ":irc.example.org 474 u4817 #vip :Cannot join channel (+b)"],
      ["001", ":irc.example.org 001 u4817 :Welcome to the network"]
    ];
    samples.forEach(function (s) { var b = el("button", { type: "button" }, esc(s[0])); b.addEventListener("click", function () { input.value = s[1]; run(); }); ex.appendChild(b); });
    var numerics = { "001": "RPL_WELCOME: registration completed (RFC 2812 §5.1).", "321": "RPL_LISTSTART: channel list begins.", "322": "RPL_LIST: one channel, its users and topic.", "323": "RPL_LISTEND: channel list complete.", "332": "RPL_TOPIC: channel topic.", "353": "RPL_NAMREPLY: users in the channel.", "366": "RPL_ENDOFNAMES.", "376": "RPL_ENDOFMOTD: end of the message of the day.", "403": "ERR_NOSUCHCHANNEL.", "433": "ERR_NICKNAMEINUSE: VELA picks another random nick.", "471": "ERR_CHANNELISFULL (+l).", "473": "ERR_INVITEONLYCHAN (+i): you need an invite.", "474": "ERR_BANNEDFROMCHAN (+b): you are banned.", "475": "ERR_BADCHANNELKEY (+k): wrong or missing key." };
    function chip(cls, label, value) { return '<span class="part ' + cls + '"><small>' + label + "</small>" + esc(value) + "</span>"; }
    function run() {
      var line = input.value.replace(/\\x01|\\u0001|\^A/g, "\u0001"), rest = line, prefix = "", html = "";
      if (rest[0] === ":") { var sp = rest.indexOf(" "); prefix = sp < 0 ? rest.slice(1) : rest.slice(1, sp); rest = sp < 0 ? "" : rest.slice(sp + 1); html += chip("p", "prefix", prefix); }
      rest = rest.replace(/^ +/, "");
      var sp2 = rest.indexOf(" "), cmd = (sp2 < 0 ? rest : rest.slice(0, sp2)).toUpperCase(); rest = sp2 < 0 ? "" : rest.slice(sp2 + 1);
      var params = [];
      while (rest.length) { if (rest[0] === ":") { params.push(rest.slice(1)); break; } var s3 = rest.indexOf(" "); if (s3 < 0) { params.push(rest); break; } if (s3 > 0) params.push(rest.slice(0, s3)); rest = rest.slice(s3 + 1); }
      if (!cmd) { parts.innerHTML = ""; expl.textContent = "Type or pick a line."; return; }
      html += chip("c", "command", cmd);
      params.forEach(function (p, i) { html += chip(i === params.length - 1 && /\s|\u0001/.test(p) ? "t" : "a", i === params.length - 1 ? "trailing" : "param " + (i + 1), p.replace(/\u0001/g, "␁")); });
      parts.innerHTML = html;
      var who = prefix.split("!")[0], text = params[params.length - 1] || "", msg = "";
      var ctcp = /^\u0001(.*)\u0001?$/.exec(text);
      if ((cmd === "PRIVMSG" || cmd === "NOTICE") && ctcp) {
        var body = ctcp[1].replace(/\u0001$/, ""), tok = body.match(/"[^"]*"|\S+/g) || [];
        if (tok[0] === "DCC" && tok[1] === "SEND" && tok.length >= 6) {
          var n = Number(tok[3]), ip = [Math.floor(n / 16777216) % 256, Math.floor(n / 65536) % 256, Math.floor(n / 256) % 256, n % 256].join("."), size = Number(tok[5]);
          msg = "<b>CTCP DCC SEND</b> from <b>" + esc(who || "you") + "</b>: file <b>" + esc(tok[2].replace(/"/g, "")) + "</b>, host <b>" + ip + "</b> (from " + tok[3] + "), port " + tok[4] + ", size " + fmtBytes(size) + ". VELA checks the address, that you asked this bot, and that the name is safe before connecting. Try the address in the checker above.";
        } else if (tok[0] === "DCC" && (tok[1] === "RESUME" || tok[1] === "ACCEPT")) {
          msg = "<b>CTCP DCC " + tok[1] + "</b>: " + (tok[1] === "RESUME" ? "ask the bot to continue file " + esc(tok[2]) + " on port " + tok[3] + " from byte " + Number(tok[4]).toLocaleString("en") + " (the size of your .part)." : "the bot agrees to continue from byte " + Number(tok[4]).toLocaleString("en") + ".");
        } else if (tok[0] === "VERSION") { msg = "<b>CTCP VERSION</b>: someone asks which client you use. VELA replies minimally, without OS or version details."; }
        else msg = "<b>CTCP " + esc(tok[0] || "") + "</b> request, wrapped in \\x01 characters inside a " + cmd + ".";
      } else if (/^\d{3}$/.test(cmd)) {
        msg = "<b>Numeric " + cmd + "</b> from server <b>" + esc(prefix) + "</b>. " + (numerics[cmd] ? esc(numerics[cmd]) : "Unknown numeric: VELA shows it raw and does not guess its meaning.");
      } else if (cmd === "PRIVMSG") {
        var m = /^xdcc\s+send\s+#?(\d+)/i.exec(text);
        msg = m ? "<b>XDCC request</b>: ask bot <b>" + esc(params[0]) + "</b> to send pack <b>#" + m[1] + "</b>. VELA waits for a matching DCC SEND for 120 s." : "<b>PRIVMSG</b> to <b>" + esc(params[0] || "") + "</b>: a message to a user or channel.";
      } else if (cmd === "NOTICE") {
        msg = "<b>NOTICE</b> from <b>" + esc(who) + "</b>" + (/queue|position/i.test(text) ? ": the bot put you in its queue — VELA shows the position and waits." : ": a message that must never trigger an automatic reply (RFC 2812 §3.3.2).");
      } else if (cmd === "JOIN") { msg = "<b>JOIN</b>: " + esc(who || "you") + " entered <b>" + esc(params[0] || "") + "</b>. When the echo of your own JOIN arrives, VELA sends the XDCC request."; }
      else if (cmd === "PING") { msg = "<b>PING</b>: the server checks you are alive. VELA answers <span class=\"mono\">PONG :" + esc(text) + "</span> immediately."; }
      else if (cmd === "NICK" || cmd === "USER") { msg = "<b>" + cmd + "</b>: part of registration. VELA uses a random nick by default."; }
      else if (cmd === "MODE") { msg = "<b>MODE</b>: " + (params[1] === "+i" ? "invisible mode, hides you from user lists." : "changes user or channel modes."); }
      else if (cmd === "LIST") { msg = "<b>LIST</b>: asks the server for the channel list (replies 321/322/323)."; }
      else msg = "<b>" + esc(cmd) + "</b>: shown raw.";
      expl.innerHTML = msg;
    }
    function fmtBytes(n) { if (!isFinite(n)) return "?"; var u = ["B", "KB", "MB", "GB", "TB"], i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + u[i]; }
    input.addEventListener("input", run); run();
  })();

  /* ---------- query syntax ---------- */
  (function () {
    var input = $("#queryIn"), parts = $("#queryParts"), expl = $("#queryExplain");
    function run() {
      var toks = input.value.match(/-?"[^"]*"?|\S+/g) || [], inc = [], exc = [], html = "";
      toks.forEach(function (t) {
        var neg = t[0] === "-" && t.length > 1, body = neg ? t.slice(1) : t, kind;
        if (body[0] === '"') { body = body.replace(/^"|"$/g, ""); kind = "phrase"; } else if (/\*$/.test(body)) kind = "prefix"; else kind = "word";
        if (!body.replace(/\*/g, "")) return;
        html += '<span class="part ' + (neg ? "t" : kind === "phrase" ? "p" : kind === "prefix" ? "a" : "c") + '"><small>' + (neg ? "exclude " : "") + kind + "</small>" + esc(body) + "</span>";
        (neg ? exc : inc).push(kind === "phrase" ? "the exact phrase “" + body + "”" : kind === "prefix" ? "a word starting with “" + body.replace(/\*$/, "") + "”" : "“" + body + "”");
      });
      parts.innerHTML = html;
      expl.innerHTML = !inc.length && !exc.length ? "Empty query: type words to search file names." : (inc.length ? "Find files containing <b>" + inc.map(esc).join("</b> and <b>") + "</b>" : "Find all files") + (exc.length ? ", but not <b>" + exc.map(esc).join("</b> or <b>") + "</b>" : "") + ". Matching ignores case and accents; filters (type, size, quality) apply on top.";
    }
    input.addEventListener("input", run); run();
  })();

  /* ---------- state machine (CONTRACTS §1) ---------- */
  (function () {
    var svg = $("#sm"), evBox = $("#smEvents"), expl = $("#smExplain");
    var N = {
      QUEUED_LOCAL: [70, 60], CONNECTING: [250, 60], JOINING: [430, 60], REQUEST_SENT: [610, 60], QUEUED_BOT: [790, 60], OFFER_RECEIVED: [790, 180],
      TRANSFERRING: [610, 180], COMPLETED: [430, 180], PAUSED_USER: [610, 300], PAUSED_NETWORK: [790, 300], WAITING_RESUME: [970, 240],
      FAILED_RETRYABLE: [250, 180], FAILED_FINAL: [970, 120], CANCELLED: [250, 300]
    };
    var T = [
      ["QUEUED_LOCAL", "slot free", "CONNECTING", "Open or reuse the server connection."],
      ["QUEUED_LOCAL", "cancel", "CANCELLED", "Removed from the queue."],
      ["CONNECTING", "registered (001)", "JOINING", "Send JOIN for the channel."],
      ["CONNECTING", "network error", "FAILED_RETRYABLE", "Back-off, at most 3 attempts."],
      ["JOINING", "JOIN echo", "REQUEST_SENT", "Send PRIVMSG bot :xdcc send #n."],
      ["JOINING", "471–475 / 403", "FAILED_FINAL", "Clear message: the channel refused you."],
      ["REQUEST_SENT", "queue NOTICE", "QUEUED_BOT", "Save the position and show it."],
      ["REQUEST_SENT", "DCC SEND", "OFFER_RECEIVED", "Validate the offer."],
      ["REQUEST_SENT", "offer timeout", "FAILED_RETRYABLE", "One new request after back-off."],
      ["QUEUED_BOT", "DCC SEND", "OFFER_RECEIVED", "Validate the offer."],
      ["QUEUED_BOT", "disconnect", "WAITING_RESUME", "Re-join and ask again; the queue position may be lost."],
      ["OFFER_RECEIVED", "valid + space", "TRANSFERRING", "Open the DCC socket, create or reuse the .part."],
      ["OFFER_RECEIVED", "invalid offer", "FAILED_FINAL", "Log the reason, never connect."],
      ["TRANSFERRING", "all bytes", "COMPLETED", "Check size, atomic rename .part → final."],
      ["TRANSFERRING", "pause", "PAUSED_USER", "Close the socket, keep .part and offset."],
      ["TRANSFERRING", "network lost", "PAUSED_NETWORK", "Keep .part; retry with back-off if enabled."],
      ["TRANSFERRING", "cancel", "CANCELLED", "Ask whether to delete the .part."],
      ["PAUSED_USER", "resume", "WAITING_RESUME", "Send DCC RESUME at the .part offset."],
      ["PAUSED_NETWORK", "network back", "WAITING_RESUME", "Send DCC RESUME at the .part offset."],
      ["WAITING_RESUME", "DCC ACCEPT", "TRANSFERRING", "Continue from the agreed byte."],
      ["WAITING_RESUME", "resume refused", "FAILED_RETRYABLE", "Restart from zero or cancel — never truncate silently."],
      ["FAILED_RETRYABLE", "retry", "QUEUED_LOCAL", "Respect attempt limits and anti-flood delay."]
    ];
    var NS = "http://www.w3.org/2000/svg", cur = "QUEUED_LOCAL", W = 150, H = 40;
    function mk(tag, a) { var e = document.createElementNS(NS, tag); Object.keys(a).forEach(function (k) { e.setAttribute(k, a[k]); }); return e; }
    var defs = mk("defs", {}), mrk = mk("marker", { id: "arrow", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" });
    mrk.appendChild(mk("path", { d: "M0 0 L10 5 L0 10 z", fill: "#a8a29e" })); defs.appendChild(mrk); svg.appendChild(defs);
    var edges = T.map(function (t) {
      var a = N[t[0]], b = N[t[2]], ax = a[0] + W / 2, ay = a[1] + H / 2, bx = b[0] + W / 2, by = b[1] + H / 2;
      var dx = bx - ax, dy = by - ay, len = Math.sqrt(dx * dx + dy * dy) || 1, ux = dx / len, uy = dy / len;
      var sx = ax + ux * Math.min(W / 2 / Math.abs(ux || 1e-9), H / 2 / Math.abs(uy || 1e-9)), sy = ay + uy * Math.min(W / 2 / Math.abs(ux || 1e-9), H / 2 / Math.abs(uy || 1e-9));
      var ex = bx - ux * Math.min(W / 2 / Math.abs(ux || 1e-9), H / 2 / Math.abs(uy || 1e-9)), ey = by - uy * Math.min(W / 2 / Math.abs(ux || 1e-9), H / 2 / Math.abs(uy || 1e-9));
      var mx = (sx + ex) / 2 - uy * 18, my = (sy + ey) / 2 + ux * 18;
      var p = mk("path", { class: "edge", d: "M" + sx + " " + sy + " Q" + mx + " " + my + " " + ex + " " + ey }); svg.appendChild(p); return p;
    });
    var nodes = {};
    Object.keys(N).forEach(function (k) {
      var g = mk("g", { class: "node", tabindex: "0", role: "button", "aria-label": "State " + k.replace(/_/g, " ") });
      g.appendChild(mk("rect", { x: N[k][0], y: N[k][1], width: W, height: H, rx: 12 }));
      var t = mk("text", { x: N[k][0] + W / 2, y: N[k][1] + H / 2 + 4, "text-anchor": "middle" }); t.textContent = k; g.appendChild(t);
      g.addEventListener("click", function () { go(k, null); });
      g.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(k, null); } });
      svg.appendChild(g); nodes[k] = g;
    });
    function go(state, via) {
      cur = state;
      var out = T.map(function (t, i) { return [t, i]; }).filter(function (x) { return x[0][0] === cur; });
      Object.keys(nodes).forEach(function (k) { nodes[k].classList.toggle("cur", k === cur); nodes[k].classList.toggle("next", out.some(function (x) { return x[0][2] === k; })); });
      edges.forEach(function (e, i) { e.classList.toggle("hot", T[i][0] === cur); });
      evBox.innerHTML = "";
      out.forEach(function (x) { var b = el("button", { type: "button" }, esc(x[0][1]) + " → " + esc(x[0][2])); b.addEventListener("click", function () { go(x[0][2], x[0]); }); evBox.appendChild(b); });
      if (!out.length) { var r = el("button", { type: "button" }, "↺ start again"); r.addEventListener("click", function () { go("QUEUED_LOCAL", null); }); evBox.appendChild(r); }
      expl.innerHTML = (via ? "<b>" + esc(via[0]) + "</b> + <i>" + esc(via[1]) + "</i> → <b>" + esc(via[2]) + "</b>: " + esc(via[3]) : "Current state: <b>" + esc(cur) + "</b>.") + (out.length ? "" : " This is a final state.") + " After a restart, active transfers come back as PAUSED_NETWORK with the .part kept — never COMPLETED without a size check.";
    }
    go(cur, null);
  })();

  /* ---------- errors table ---------- */
  (function () {
    var body = $("#errBody"), q = $("#errSearch");
    function render() {
      var s = q.value.trim().toLowerCase();
      var rows = D.errors.filter(function (e) { return !s || (e.code + " " + e.what + " " + e.cause + " " + e.action).toLowerCase().indexOf(s) >= 0; });
      body.innerHTML = rows.length ? rows.map(function (e) { return "<tr><td><code>" + esc(e.code) + "</code></td><td>" + esc(e.what) + "</td><td>" + esc(e.cause) + "</td><td>" + esc(e.action) + "</td></tr>"; }).join("") : '<tr><td colspan="4" class="muted">No code matches “' + esc(s) + "”.</td></tr>";
    }
    q.addEventListener("input", render); render();
  })();

  /* ---------- lessons ---------- */
  (function () {
    var grid = $("#learnGrid"); if (!grid) return;
    var labels = { purpose: "What it is for", syntax: "Syntax", example: "Example", variants: "Variants", replies: "Typical replies", errors: "Errors", classic: "In classic clients" };
    grid.innerHTML = D.learn.map(function (l) {
      var parts = ["purpose", "syntax", "example", "variants", "replies", "errors", "classic"].filter(function (k) { return l[k]; }).map(function (k) {
        return "<h4>" + labels[k] + "</h4>" + (k === "syntax" || k === "example" ? "<pre>" + esc(l[k]) + "</pre>" : "<p style=\"margin:0;white-space:pre-line\">" + esc(l[k]) + "</p>");
      }).join("");
      return '<details class="acc reveal in"><summary>' + esc(l.title) + '</summary><div class="body">' + parts + "</div></details>";
    }).join("");
  })();

  /* ---------- SHA3-256 file verifier ---------- */
  (function () {
    var drop = $("#drop"), input = $("#fileIn"), out = $("#hashOut"), meter = $("#meter");
    var known = {}; [["hashWin", "Windows ZIP"], ["hashApk", "Android APK"]].forEach(function (p) { var n = document.getElementById(p[0]); if (n) known[n.textContent.trim().toLowerCase()] = p[1]; });
    function hash(file) {
      var h = new window.Sha3_256(), off = 0, CH = 4 * 1024 * 1024, t0 = performance.now();
      out.textContent = "Hashing " + file.name + "…"; meter.style.width = "0%";
      function next() {
        if (off >= file.size) {
          var hex = h.hex(), match = known[hex];
          meter.style.width = "100%";
          out.innerHTML = "<b>" + esc(file.name) + "</b><br>SHA3-256 " + hex + "<br>" + (match ? '<span class="chip ok">✓ Matches the official ' + match + "</span>" : '<span class="chip bad">✗ Does not match any file published here</span>') + ' <span class="muted">(' + ((performance.now() - t0) / 1000).toFixed(1) + " s)</span>";
          return;
        }
        file.slice(off, off + CH).arrayBuffer().then(function (buf) {
          h.update(new Uint8Array(buf)); off += buf.byteLength; meter.style.width = (off / file.size * 100).toFixed(1) + "%";
          setTimeout(next, 0);
        }, function () { out.textContent = "The browser could not read the file."; });
      }
      next();
    }
    input.addEventListener("change", function () { if (input.files[0]) hash(input.files[0]); });
    drop.addEventListener("click", function () { input.click(); });
    drop.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    ["dragenter", "dragover"].forEach(function (t) { drop.addEventListener(t, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (t) { drop.addEventListener(t, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { var f = e.dataTransfer.files[0]; if (f) hash(f); });
  })();

  /* ---------- marquee duplicate for seamless loop ---------- */
  (function () { var m = $("#marquee"); if (m) m.innerHTML += m.innerHTML; })();
})();
