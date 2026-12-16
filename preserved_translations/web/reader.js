/* DafLingo: the book reader (Preserved Translations).
 *
 * Data comes in .js files that call PT.book / PT.page / PT.search (so the
 * site works straight from the disk, where a page may not fetch its own files). Nothing
 * is sent anywhere: Learn shows what the desktop app already made (paragraph
 * translations, the glossary, saved word glosses).
 */
(function () {
  "use strict";
  var B = null;                 // the book (book.js)
  var pages = {};               // stem -> page data (pages/<stem>.js)
  var waiting = {};             // stem -> [callbacks]
  var SEARCH = null;            // stem -> [words] (search.js)
  var searchWaiting = [];
  var st = { i: 0, view: "orig", wide: false, sel: null, hit: null };
  var dragging = null;          // a selection being made with the mouse or a tap
  var $ = function (id) { return document.getElementById(id); };
  var stage, panel, body;

  window.PT = {
    book: function (b) { B = b; start(); },
    page: function (p) {
      pages[p.stem] = p;
      (waiting[p.stem] || []).forEach(function (f) { f(p); });
      delete waiting[p.stem];
    },
    search: function (s) { SEARCH = s; searchWaiting.forEach(function (f) { f(); }); searchWaiting = []; }
  };

  // ---------------------------------------------------------------- helpers
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function script(src, onerror) {
    if (window.PT_JSON) { // hosted (Daflingo Learning): the data is JSON, fetched and never run as a script
      var call = /^pages\//.test(src) ? window.PT.page : window.PT.search;
      fetch(src.replace(/\.js$/, ".json"), { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(call, function () { if (onerror) onerror(); });
      return;
    }
    var s = document.createElement("script");
    s.src = src;
    s.onerror = onerror || null;
    document.head.appendChild(s);
  }
  function loadPage(stem, cb) {
    if (pages[stem]) return cb(pages[stem]);
    if (!waiting[stem]) {
      waiting[stem] = [];
      script("pages/" + encodeURIComponent(stem) + ".js");
    }
    waiting[stem].push(cb);
  }
  function loadSearch(cb) {
    if (SEARCH) return cb();
    searchWaiting.push(cb);
    if (searchWaiting.length === 1) script("search.js");
  }
  // as translate._norm: no vowel points, cantillation, punctuation or case
  function norm(s) {
    s = (s || "").normalize("NFD").replace(/[֑-ׇ]/g, "").replace(/\p{M}/gu, "");
    return s.replace(/[^\p{L}\p{N}]+/gu, " ").trim().toLowerCase();
  }
  function esc(s) {
    return (s || "").replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; });
  }
  function markup(t) { // the translation's light markup: **bold**, new lines, note markers
    return notes(esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\n/g, "<br>"));
  }
  // a note marker comes as [^12] and the number its note opens with as [^12]: ;
  // the marker is raised, and each leads to the other (noteJump)
  function notes(html) {
    if (html.indexOf("[^") < 0) return html;
    return html.replace(/\s*\[\^([^\]\s\[&<]{1,6})\](:?)/g, function (all, n, opens) {
      if (opens) return ' <a class="notenum" role="link" tabindex="0" data-note="' + n + '">' + n + ".</a>";
      return '<sup><a class="noteref" role="link" tabindex="0" data-note="' + n + '">' + n + "</a></sup>";
    });
  }
  function noteJump(a) {
    var n = a.dataset.note, back = a.classList.contains("notenum");
    var want = (back ? ".noteref" : ".notenum") + '[data-note="' + n + '"]';
    var show = function () {
      var to = stage.querySelector(want);
      if (!to) return false;
      to.scrollIntoView({ block: "center" });
      to.classList.add("flash");
      setTimeout(function () { to.classList.remove("flash"); }, 1600);
      return true;
    };
    if (show()) return;
    // on another page (a note at the foot of the next page): open that page's text
    loadPage(B.pages[st.i].stem, function (data) {
      var stem = (data.notes || {})[(back ? "<" : "") + n];
      var i = B.pages.findIndex(function (p) { return p.stem === stem; });
      if (i < 0) return;
      st.view = "text"; st.i = i;
      draw();
      loadPage(stem, function () { setTimeout(show, 60); });
    });
  }
  function highlight(t, m) { // as learn.highlight
    var plain = (t || "").replace(/\*\*/g, "");
    m = (m || "").replace(/\*\*/g, "").trim();
    if (!m) return markup(t);
    var re = m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    var hit = new RegExp("(?<![\\p{L}\\p{N}])" + re + "(?![\\p{L}\\p{N}])", "iu").exec(plain) || new RegExp(re, "iu").exec(plain);
    if (!hit) return markup(t);
    return markup(plain.slice(0, hit.index)) + "<mark>" + markup(hit[0]) + "</mark>" + markup(plain.slice(hit.index + hit[0].length));
  }
  function isRtl(t) {
    var he = (t.match(/[֐-׿]/g) || []).length, la = (t.match(/[A-Za-z]/g) || []).length;
    return he > la;
  }
  // --- find matcher (begin): the same rules as learn.find_norm / learn.match_words;
  // tests/find_vectors.json is run against both
  // no vowel points or cantillation, no quote marks (geresh, gershayim, " and '),
  // other punctuation (the maqaf too) as a space, lower case, plain final letters
  var FINALS = { "\u05da": "\u05db", "\u05dd": "\u05de", "\u05df": "\u05e0", "\u05e3": "\u05e4", "\u05e5": "\u05e6" };
  function findNorm(s) {
    s = (s || "").normalize("NFD").replace(/\u05be/g, " ").replace(/[\u0591-\u05c7]/g, "").replace(/\p{M}/gu, "");
    s = s.replace(/["'`\u00b4\u05f3\u05f4\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u2032\u2033]/g, "");
    s = s.replace(/[^\p{L}\p{N}]+/gu, " ").trim().toLowerCase();
    return s.replace(/[\u05da\u05dd\u05df\u05e3\u05e5]/g, function (c) { return FINALS[c]; });
  }
  // a word matches inside a word (Hebrew prefixes); a phrase matches whole words,
  // its first word may carry a prefix, its last a suffix; words joined by a maqaf
  // or hyphen are separate words of a phrase
  function matchWords(words, query) {
    var q = findNorm(query).split(" ").filter(Boolean), out = [];
    if (!q.length) return out;
    var whole = [], parts = [];
    words.forEach(function (w, i) {
      var ps = findNorm(w).split(" ").filter(Boolean);
      if (!ps.length) return;
      whole.push([i, ps.join("")]);
      ps.forEach(function (t) { parts.push([i, t]); });
    });
    if (q.length === 1) {
      whole.forEach(function (t) { if (t[1].indexOf(q[0]) >= 0) out.push([t[0], t[0]]); });
      return out;
    }
    for (var k = 0; k + q.length <= parts.length; k++) {
      var win = parts.slice(k, k + q.length).map(function (t) { return t[1]; }), ok = true;
      if (!(win[0].endsWith(q[0]) && win[win.length - 1].startsWith(q[q.length - 1]))) continue;
      for (var j = 1; j < q.length - 1; j++) if (win[j] !== q[j]) { ok = false; break; }
      var a = parts[k][0], b = parts[k + q.length - 1][0];
      if (ok && !out.some(function (h) { return h[0] === a && h[1] === b; })) out.push([a, b]);
    }
    return out;
  }
  // --- find matcher (end)
  function glossaryHits(text, limit) { // as LearnBook.glossary_hits
    var t = norm(text), hits = [], seen = {};
    if (!t) return hits;
    var padded = " " + t + " ";
    (B.glossary || []).forEach(function (term) {
      var k = norm(term.source);
      if (!k || seen[k]) return;
      if (k === t || padded.indexOf(" " + k + " ") >= 0 || (t.indexOf(" ") < 0 && t.length > 1 && k.split(" ").indexOf(t) >= 0)) {
        hits.push(term); seen[k] = 1;
      }
    });
    hits.sort(function (a, b) { return (norm(a.source) !== t) - (norm(b.source) !== t) || a.source.length - b.source.length; });
    return hits.slice(0, limit || 6);
  }
  function store(k, v) { try { localStorage.setItem("pt:" + B.id + ":" + k, v); } catch (e) { /* file:// in some browsers */ } }
  function recall(k) { try { return localStorage.getItem("pt:" + B.id + ":" + k); } catch (e) { return null; } }

  // ---------------------------------------------------------------- start
  function start() {
    stage = $("stage"); panel = $("panel"); body = $("panelbody");
    document.title = B.title + " · DafLingo";
    $("title").textContent = B.title;
    $("title").dir = "auto";
    $("pagecount").textContent = "of " + B.pages.length;
    $("pageno").max = B.pages.length;
    var anyTr = B.pages.some(function (p) { return p.tr; });
    var anyText = B.pages.some(function (p) { return p.translated; });
    document.querySelectorAll(".views button").forEach(function (b) {
      if ((b.dataset.view === "tr" || b.dataset.view === "both") && !anyTr) b.disabled = true;
      b.addEventListener("click", function () { setView(b.dataset.view); });
    });
    if (!anyText) $("hint").textContent = "This book is not translated yet. You can read it and use Find.";
    readHash(true);
    if (st.view !== "text" && !anyTr) st.view = "orig";
    $("prev").addEventListener("click", function () { go(st.i - 1); });
    $("next").addEventListener("click", function () { go(st.i + 1); });
    $("fit").addEventListener("click", function () { st.wide = !st.wide; store("wide", st.wide ? "1" : ""); draw(); });
    $("pageno").addEventListener("change", function (e) { go(parseInt(e.target.value, 10) - 1); });
    $("findform").addEventListener("submit", function (e) { e.preventDefault(); find($("find").value); });
    $("closepanel").addEventListener("click", closePanel);
    $("toc").addEventListener("click", function () { if (st.toc && !panel.hidden) closePanel(); else contents(); });
    window.addEventListener("hashchange", function () { readHash(false); });
    document.addEventListener("keydown", keys);
    window.addEventListener("pointerup", function () {
      if (!dragging) return;
      var d = dragging; dragging = null;
      select(d.a, d.b, true);
    });
    window.addEventListener("pointercancel", function () { // a touch that became a scroll
      if (!dragging) return;
      st.sel = dragging.before;
      dragging = null;
      markWords();
    });
    swipe();
    st.wide = recall("wide") === "1";
    draw();
    if (narrow.matches) $("hint").textContent = $("hint").textContent.replace("Drag across words to pick a phrase.", "Use “word ›” to take in more words.");
    var hide = function () { $("hint").classList.add("gone"); };
    setTimeout(hide, 6000);
    stage.addEventListener("pointerdown", hide, { once: true });
    narrow.addEventListener("change", draw);
  }
  function readHash(first) {
    var h = new URLSearchParams(location.hash.slice(1));
    var p = parseInt(h.get("p") || (first ? recall("page") : "") || "1", 10) - 1;
    var v = h.get("v") || (first ? recall("view") : "") || st.view;
    var changed = p !== st.i || v !== st.view;
    st.i = Math.max(0, Math.min(B.pages.length - 1, isNaN(p) ? 0 : p));
    if (["orig", "tr", "both", "text"].indexOf(v) >= 0) st.view = v;
    if (!first && changed) { st.sel = null; draw(); }
  }
  function writeHash() {
    var h = "#p=" + (st.i + 1) + "&v=" + st.view;
    if (location.hash !== h) history.replaceState(null, "", h);
    store("page", String(st.i + 1));
    store("view", st.view);
  }
  function go(i) {
    if (i < 0 || i >= B.pages.length || i === st.i) { $("pageno").value = st.i + 1; return; }
    st.i = i; st.sel = null; st.hit = null;
    draw();
    stage.scrollTop = 0;
  }
  function setView(v) { st.view = v; draw(); }
  function keys(e) {
    if (e.target.tagName === "INPUT") return;
    var next = B.rtl ? "ArrowLeft" : "ArrowRight", prev = B.rtl ? "ArrowRight" : "ArrowLeft";
    if (e.key === next || e.key === "PageDown") { go(st.i + 1); e.preventDefault(); }
    else if (e.key === prev || e.key === "PageUp") { go(st.i - 1); e.preventDefault(); }
    else if (e.key === "Escape") { closePanel(); }
    else if (e.key === "/" ) { $("find").focus(); e.preventDefault(); }
  }
  function swipe() { // a Hebrew book turns its pages the other way
    var x0 = null, y0 = 0;
    stage.addEventListener("touchstart", function (e) {
      if (e.touches.length !== 1) { x0 = null; return; }
      x0 = e.touches[0].clientX; y0 = e.touches[0].clientY;
    }, { passive: true });
    stage.addEventListener("touchend", function (e) {
      if (x0 === null || st.wide) return;
      var dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
      x0 = null;
      if (Math.abs(dx) < 70 || Math.abs(dy) > Math.abs(dx) * 0.6) return;
      var forward = B.rtl ? dx > 0 : dx < 0;
      go(st.i + (forward ? 1 : -1));
    }, { passive: true });
  }

  // ---------------------------------------------------------------- drawing
  function draw() {
    var p = B.pages[st.i];
    writeHash();
    $("pageno").value = st.i + 1;
    $("pagecount").textContent = "of " + B.pages.length + (p.printed && p.printed.length ? " · p. " + p.printed.join("–") : "");
    if (st.toc && !panel.hidden) markToc();
    $("prev").disabled = st.i === 0;
    $("next").disabled = st.i === B.pages.length - 1;
    $("fit").style.visibility = st.view === "text" ? "hidden" : "";
    stage.classList.toggle("wide", st.wide);
    document.querySelectorAll(".views button").forEach(function (b) {
      b.setAttribute("aria-selected", b.dataset.view === st.view ? "true" : "false");
    });
    var token = {};
    draw.token = token;
    loadPage(p.stem, function (data) {
      if (draw.token !== token) return;
      stage.textContent = "";
      if (st.view === "text") stage.appendChild(textView(p, data));
      else stage.appendChild(pageView(p, data));
      if (st.hit && st.hit.stem === p.stem) showHit();
      if (st.sel) learn();
      var n = B.pages[st.i + 1];
      if (n) loadPage(n.stem, function () {});
    });
  }
  function image(src, alt) {
    var img = el("img");
    img.src = src; img.alt = alt; img.draggable = false;
    return img;
  }
  var narrow = window.matchMedia("(max-width: 820px)");
  function cutsOf(p, data) { return p.cuts && p.cuts.length ? p.cuts : [[0, data.w]]; }
  // one book page of the photo (x range c), cut from the original ("o") or translated ("t") image
  function cropBox(p, data, c, kind, maxWidth) {
    var span = Math.max(1, c[1] - c[0]);
    var crop = el("div", "pg crop");
    crop.style.aspectRatio = span + " / " + data.h;
    if (maxWidth && !st.wide) crop.style.width = "min(" + maxWidth + ", calc((100vh - var(--barh) - 44px) * " + (span / data.h).toFixed(4) + "))";
    if (kind === "t" && !p.tr) {
      crop.appendChild(el("div", "missing", "This page has no translated page yet."));
      return crop;
    }
    var full = el("div", "full");
    full.style.width = (100 * data.w / span) + "%";
    full.style.left = (-100 * c[0] / span) + "%";
    full.appendChild(image("img/" + p.stem + "." + kind + ".jpg", "Page " + p.label + (kind === "o" ? " as scanned" : " translated")));
    if (kind === "o") full.appendChild(wordLayer(p, data));
    crop.appendChild(full);
    return crop;
  }
  function pageView(p, data) {
    var kind = st.view === "tr" ? "t" : "o";
    var cuts = cutsOf(p, data);
    if (st.view === "both") {
      // each book page (a spread holds two) beside its translation, the
      // original on the right for a right-to-left book
      var box = el("div", "facing");
      cuts.forEach(function (c) {
        var pair = el("div", "spread pair" + (B.rtl ? " rtl" : ""));
        pair.appendChild(cropBox(p, data, c, "o", "calc(50% - 7px)"));
        pair.appendChild(cropBox(p, data, c, "t", "calc(50% - 7px)"));
        box.appendChild(pair);
      });
      return box;
    }
    if (narrow.matches && cuts.length > 1) { // a phone: the pages of a spread one under the other
      var col = el("div", "facing");
      cuts.forEach(function (c) { col.appendChild(cropBox(p, data, c, kind, "")); });
      return col;
    }
    var spread = el("div", "spread");
    spread.appendChild(cropBox(p, data, [0, data.w], kind, "100%"));
    return spread;
  }
  function wordLayer(p, data) {
    var layer = el("div", "words");
    data.words.forEach(function (w, i) {
      var d = el("span", "w");
      d.dataset.i = i;
      d.style.left = (100 * w[1] / data.w) + "%";
      d.style.top = (100 * w[2] / data.h) + "%";
      d.style.width = (100 * (w[3] - w[1]) / data.w) + "%";
      d.style.height = (100 * (w[4] - w[2]) / data.h) + "%";
      d.title = w[0];
      layer.appendChild(d);
    });
    function at(e) {
      var t = document.elementFromPoint(e.clientX, e.clientY);
      return t && t.classList.contains("w") && t.parentNode === layer ? parseInt(t.dataset.i, 10) : null;
    }
    layer.addEventListener("pointerdown", function (e) {
      var i = at(e);
      if (i === null || e.button > 0) return;
      dragging = { a: i, b: i, mouse: e.pointerType === "mouse", before: st.sel };
      if (dragging.mouse) e.preventDefault();
      select(i, i, false);
    });
    layer.addEventListener("pointermove", function (e) {
      if (!dragging || !dragging.mouse) return;
      var i = at(e);
      if (i !== null && i !== dragging.b) { dragging.b = i; select(dragging.a, i, false); }
    });
    markWords(layer);
    return layer;
  }
  function markWords(layer) {
    var s = st.sel, h = st.hit && st.hit.stem === B.pages[st.i].stem ? st.hit : null;
    (layer || stage).querySelectorAll(".w").forEach(function (d) {
      var i = parseInt(d.dataset.i, 10);
      d.classList.toggle("sel", !!s && i >= s.a && i <= s.b);
      d.classList.toggle("hit", !!h && i >= h.a && i <= h.b);
    });
  }
  function textView(p, data) {
    var box = el("div", "text");
    if (!data.paras.length) box.appendChild(el("p", "small", "No text was read on this page."));
    var hitPara = -1;
    if (st.hit && st.hit.stem === p.stem && data.words[st.hit.a]) hitPara = data.words[st.hit.a][5];
    data.paras.forEach(function (para, k) {
      var row = el("div", "row" + (B.rtl ? " rtl" : "") + (para.heading ? " heading" : "") + (k === hitPara ? " hit" : ""));
      row.dataset.k = k;
      var s = el("div", "src", para.source);
      s.dir = isRtl(para.source) ? "rtl" : "ltr";
      var t = el("div", "trn" + (para.tr ? "" : " none"));
      if (para.tr) { t.innerHTML = markup(para.tr); t.dir = isRtl(para.tr) ? "rtl" : "ltr"; }
      else t.textContent = "Not translated yet";
      if (para.refs) s.appendChild(sourceLinks(para.refs));
      row.appendChild(s); row.appendChild(t);
      box.appendChild(row);
    });
    box.addEventListener("click", function (e) {
      var a = e.target.closest ? e.target.closest("a.noteref, a.notenum") : null;
      if (a) { e.preventDefault(); noteJump(a); }
    });
    return box;
  }

  // ---------------------------------------------------------------- learn
  function select(a, b, done) {
    if (a > b) { var x = a; a = b; b = x; }
    if (b - a > 39) b = a + 39;
    st.sel = { a: a, b: b };
    markWords();
    if (done) learn();
  }
  function openPanel() { panel.hidden = false; }
  function closePanel() { panel.hidden = true; st.sel = null; st.toc = false; markWords(); }

  // ---------------------------------------------------------------- contents, printed pages, sources
  // --- source links (begin)
  function sefariaUrl(ref) { // "Song of Songs 1:2-4" -> Song_of_Songs.1.2-4 (a plain link; opened only on a tap)
    var m = /^(.*\S)\s+(\d+):(\d+(?:-\d+)?)$/.exec(ref);
    var path = m ? m[1].replace(/ /g, "_") + "." + m[2] + "." + m[3] : ref.replace(/ /g, "_");
    return "https://www.sefaria.org/" + encodeURIComponent(path).replace(/%2C/g, ",");
  }
  // --- source links (end)
  function sourceLinks(refs) {
    var d = el("div", "refs");
    d.dir = "ltr";
    refs.forEach(function (r) {
      var a = el("a", "", r);
      a.href = sefariaUrl(r); a.target = "_blank"; a.rel = "noopener noreferrer";
      a.title = "Open this source on Sefaria (a new tab)";
      d.appendChild(a);
    });
    return d;
  }
  function printedIndex(text) { // the page with this printed number: 154, קנד, קנ"ד
    var t = (text || "").replace(/[\s'"\u05f3\u05f4.]/g, "");
    if (!t) return -1;
    var n = /^\d+$/.test(t) ? parseInt(t, 10) : null;
    for (var i = 0; i < B.pages.length; i++) {
      var p = B.pages[i];
      if ((p.printed || []).some(function (l) { return l.replace(/[\s'"\u05f3\u05f4.]/g, "") === t; })) return i;
      if (n !== null && (p.nums || []).indexOf(n) >= 0) return i;
    }
    return -1;
  }
  function markToc() {
    var cur = null;
    body.querySelectorAll(".toc button").forEach(function (b) {
      b.classList.remove("cur");
      if (parseInt(b.dataset.i, 10) <= st.i) cur = b;
    });
    if (cur) cur.classList.add("cur");
  }
  function contents() {
    st.sel = null; st.toc = true; markWords();
    body.textContent = "";
    body.appendChild(el("h2", "", "Contents"));
    if (B.pages.some(function (p) { return p.printed && p.printed.length; })) {
      var f = el("form", "goto");
      var inp = el("input"); inp.type = "text"; inp.placeholder = "Go to printed page…"; inp.dir = "auto";
      inp.setAttribute("aria-label", "Go to printed page");
      var msg = el("div", "small");
      f.appendChild(inp);
      f.addEventListener("submit", function (e) {
        e.preventDefault();
        var i = printedIndex(inp.value);
        msg.textContent = i < 0 ? "No page with that printed number." : "";
        if (i >= 0) go(i);
      });
      body.appendChild(f); body.appendChild(msg);
    }
    var list = el("div", "toc");
    (B.toc || []).forEach(function (e) {
      var b = el("button");
      b.type = "button"; b.dataset.i = e.i;
      var t = el("span", "t", e.t); t.dir = "auto";
      b.appendChild(t);
      b.appendChild(el("span", "n", e.p || String(e.i + 1)));
      if (e.tr) { var tr = el("span", "tr", e.tr); tr.dir = "auto"; b.appendChild(tr); }
      b.addEventListener("click", function () { go(e.i); markToc(); });
      list.appendChild(b);
    });
    if (!(B.toc || []).length) body.appendChild(el("p", "small", "No contents or headings were found in this book."));
    else if (B.toc_kind === "headings") body.appendChild(el("p", "small", "The headings found in the book, in order."));
    body.appendChild(list);
    markToc();
    openPanel();
  }

  function learn() {
    var p = B.pages[st.i], data = pages[p.stem], s = st.sel;
    if (!data || !s) return;
    st.toc = false;
    var ws = data.words.slice(s.a, s.b + 1);
    if (!ws.length) return;
    var text = ws.map(function (w) { return w[0]; }).join(" ");
    var para = data.paras[ws[0][5]] || null;
    var gloss = para ? data.glosses[para.id + "|" + norm(text)] : null;
    body.textContent = "";
    var h = el("div", "selected", text);
    h.dir = "auto";
    body.appendChild(h);
    var ext = el("div", "extend");
    [["‹ word", function () { select(s.a - 1 < 0 ? 0 : s.a - 1, s.b, true); }],
     ["word ›", function () { select(s.a, Math.min(data.words.length - 1, s.b + 1), true); }],
     ["one word", function () { select(s.a, s.a, true); }]].forEach(function (x) {
      var b = el("button", "", x[0]);
      b.addEventListener("click", x[1]);
      ext.appendChild(b);
    });
    body.appendChild(ext);
    if (gloss) {
      body.appendChild(el("h2", "", "In this place"));
      var g = el("div", "gloss", gloss.translation);
      g.dir = "auto";
      body.appendChild(g);
      if (gloss.base_form) body.appendChild(el("div", "small", "Dictionary form: " + gloss.base_form));
      if (gloss.note) body.appendChild(el("div", "small", gloss.note));
    }
    var gl = glossaryHits(text);
    if (gl.length) {
      body.appendChild(el("h2", "", "Glossary"));
      var dl = el("dl");
      gl.forEach(function (t) {
        var dt = el("dt", "", t.source); dt.dir = "auto";
        var dd = el("dd", "", t.target + (t.note ? " (" + t.note + ")" : "")); dd.dir = "auto";
        dl.appendChild(dt); dl.appendChild(dd);
      });
      body.appendChild(dl);
    }
    if (para && para.tr && !para.keep) {
      body.appendChild(el("h2", "", "The paragraph in " + B.tgt));
      var pt = el("div", "para");
      pt.innerHTML = highlight(para.tr, gloss ? gloss.match : "");
      pt.dir = isRtl(para.tr) ? "rtl" : "ltr";
      body.appendChild(pt);
    } else if (para && !para.keep) {
      body.appendChild(el("p", "small", "This paragraph is not translated yet."));
    }
    if (para && para.refs) {
      body.appendChild(el("h2", "", "Source"));
      body.appendChild(sourceLinks(para.refs));
    }
    if (window.PT.onLearn) { // hosted: Daflingo Learning adds its word tool and teacher here
      window.PT.onLearn({ book: B, stem: p.stem, text: text, para: para, paraIndex: ws[0][5], gloss: gloss, panel: body, el: el });
    } else if (!gloss && para && para.tr) {
      body.appendChild(el("p", "small", "No saved explanation for this word yet: tap it in the desktop app's Learn window to look it up, then make the website again."));
    }
    openPanel();
  }

  // ---------------------------------------------------------------- find
  function find(q) {
    q = (q || "").trim();
    if (!q) return;
    body.textContent = "";
    body.appendChild(el("p", "small", "Searching…"));
    openPanel();
    loadSearch(function () {
      var hits = [];
      B.pages.forEach(function (p, i) {
        var ws = SEARCH[p.stem] || [];
        matchWords(ws, q).forEach(function (m) {
          if (hits.length < 500) hits.push({ i: i, stem: p.stem, a: m[0], b: m[1], ws: ws });
        });
      });
      body.textContent = "";
      var h = el("h2", "", hits.length ? hits.length + (hits.length >= 500 ? "+" : "") + " found: " : "Not found: ");
      h.appendChild(document.createTextNode(q));
      body.appendChild(h);
      var ul = el("ul", "hits");
      hits.forEach(function (x) {
        var li = el("li");
        li.tabIndex = 0;
        li.appendChild(el("span", "pgn", "Page " + B.pages[x.i].label));
        var snip = el("span");
        snip.dir = "auto";
        snip.appendChild(document.createTextNode(x.ws.slice(Math.max(0, x.a - 6), x.a).join(" ") + " "));
        snip.appendChild(el("b", "", x.ws.slice(x.a, x.b + 1).join(" ")));
        snip.appendChild(document.createTextNode(" " + x.ws.slice(x.b + 1, x.b + 7).join(" ")));
        li.appendChild(snip);
        var open = function () {
          st.hit = { stem: x.stem, a: x.a, b: x.b };
          st.sel = null;
          if (x.i !== st.i) { st.i = x.i; draw(); } else { markWords(); showHit(); if (st.view === "text") draw(); }
        };
        li.addEventListener("click", open);
        li.addEventListener("keydown", function (e) { if (e.key === "Enter") open(); });
        ul.appendChild(li);
      });
      body.appendChild(ul);
    });
  }
  function showHit() {
    var t = Array.prototype.filter.call(stage.querySelectorAll(".w.hit"), function (w) {
      var c = w.closest(".crop");  // a spread's word layer is in both halves: the one that shows
      if (!c) return true;
      var a = w.getBoundingClientRect(), b = c.getBoundingClientRect();
      return a.right > b.left && a.left < b.right;
    })[0] || stage.querySelector(".row.hit");
    if (t) t.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
  }
})();
