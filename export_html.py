"""
Export a quiz as a single, self-contained, decorative HTML file.

The file works offline (no external assets). Students get:
  - an intro screen with the quiz name, description and rules
  - two colour themes (Violet / Ocean), remembered on the device
  - one question at a time, instant feedback, keyboard shortcuts (1-4 or A-D)
  - progress dots that show right / wrong / pending per question
  - a result screen with a score ring and a review of the wrong answers
  - a printable answer sheet (Print / Save as PDF)
"""
import html
import json
from datetime import datetime
from typing import Dict, List

_STYLE = """
:root {
  --bg: #f5f2ff; --card: #ffffff; --ink: #1e1b3a; --muted: #6b6789;
  --brand: #6c4cf1; --brand2: #ff6fa5; --ok: #16a34a; --bad: #dc2626;
  --line: #e7e3f7;
  --soft: color-mix(in srgb, var(--brand) 9%, var(--card));
  --grad: linear-gradient(135deg, var(--brand), var(--brand2));
  --glow: color-mix(in srgb, var(--brand) 28%, transparent);
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #0f0d1d; --card: #1a1733; --ink: #f1efff; --muted: #a9a4c9;
    --line: #2d2950;
  }
}
:root[data-theme="dark"] {
  --bg: #0f0d1d; --card: #1a1733; --ink: #f1efff; --muted: #a9a4c9; --line: #2d2950;
}
/* Skins: brand colours only, so light and dark modes keep working */
:root[data-palette="ocean"]  { --brand: #0a7ea4; --brand2: #14b8a6; }
:root[data-palette="sunset"] { --brand: #ea580c; --brand2: #e11d48; }
:root[data-palette="forest"] { --brand: #15803d; --brand2: #84cc16; }
.skin { margin-top: 16px; }
.skin-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.swatches { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.sw {
  border: 2px solid var(--line); background: var(--bg); color: var(--ink); border-radius: 15px;
  padding: 8px 6px 10px; cursor: pointer; font: inherit; font-size: 13px; font-weight: 700;
}
.sw i { display: block; height: 36px; border-radius: 10px; margin-bottom: 7px; background: linear-gradient(135deg, var(--c1), var(--c2)); }
.sw.on { border-color: var(--brand); box-shadow: 0 0 0 3px var(--glow); }
.sw.locked { opacity: .55; }
.lock-note { margin: 10px 0 0; font-size: 13px; color: var(--ink); background: var(--soft); border-radius: 12px; padding: 8px 12px; }
.seg { display: inline-flex; background: var(--bg); border: 1px solid var(--line); border-radius: 13px; padding: 3px; gap: 2px; }
.seg button {
  border: 0; background: transparent; color: var(--muted); font: inherit; font-size: 13px; font-weight: 700;
  padding: 7px 12px; border-radius: 10px; cursor: pointer;
}
.seg button.on { background: var(--grad); color: #fff; }
@media (max-width: 420px) { .swatches { grid-template-columns: repeat(2, 1fr); } }
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink); min-height: 100vh;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; line-height: 1.5;
  transition: background .3s, color .3s;
}
.hero {
  background: var(--grad); color: #fff; padding: 40px 16px 66px; text-align: center;
  border-radius: 0 0 32px 32px; position: relative; overflow: hidden;
}
.hero::before, .hero::after {
  content: ""; position: absolute; border-radius: 50%; background: rgba(255,255,255,.13);
  pointer-events: none;
}
.hero::before { width: 260px; height: 260px; top: -120px; left: -80px; }
.hero::after { width: 200px; height: 200px; bottom: -110px; right: -50px; }
.hero > * { position: relative; z-index: 1; }
.hero .badge {
  display: inline-block; font-size: 12px; letter-spacing: .08em; text-transform: uppercase;
  background: rgba(255,255,255,.22); padding: 4px 12px; border-radius: 999px;
}
.hero h1 { margin: 14px 0 8px; font-size: clamp(24px, 5.5vw, 36px); line-height: 1.15; }
.hero .desc { margin: 0 auto; max-width: 560px; opacity: .95; font-size: 15px; white-space: normal; }
.hero .meta { margin-top: 12px; font-size: 13px; opacity: .9; display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; }
.hero .meta span { background: rgba(255,255,255,.18); padding: 3px 10px; border-radius: 999px; }
.wrap { max-width: 720px; margin: -40px auto 0; padding: 0 16px 56px; position: relative; }
.card {
  background: var(--card); border: 1px solid var(--line); border-radius: 22px;
  padding: 22px; margin-bottom: 16px; box-shadow: 0 10px 30px rgba(20,18,40,.08);
}
.intro-title { margin: 0 0 4px; font-size: 20px; }
.muted { color: var(--muted); font-size: 14px; margin: 0; }
.steps { display: grid; gap: 10px; margin: 18px 0 0; padding: 0; list-style: none; counter-reset: step; }
.steps li {
  display: flex; gap: 12px; align-items: center; font-size: 15px; color: var(--muted);
  background: var(--soft); border-radius: 14px; padding: 10px 12px;
}
.steps li b { color: var(--ink); }
.ico {
  flex: 0 0 36px; height: 36px; border-radius: 11px; display: grid; place-items: center;
  background: var(--card); font-size: 18px; box-shadow: 0 2px 6px rgba(0,0,0,.06);
}
.keys { display: inline-flex; gap: 4px; }
kbd {
  font: inherit; font-size: 12px; font-weight: 700; background: var(--card); color: var(--ink);
  border: 1px solid var(--line); border-bottom-width: 2px; border-radius: 6px; padding: 1px 6px;
}
.btn {
  border: 0; cursor: pointer; font: inherit; font-weight: 700; font-size: 15px;
  padding: 12px 20px; border-radius: 14px; background: var(--grad); color: #fff;
  box-shadow: 0 8px 22px var(--glow); transition: transform .1s, opacity .2s;
}
.btn:hover { transform: translateY(-1px); }
.btn:disabled { opacity: .45; cursor: not-allowed; box-shadow: none; transform: none; }
.btn.ghost { background: var(--card); color: var(--brand); border: 1px solid var(--line); box-shadow: none; }
.btn.small { padding: 8px 12px; font-size: 13px; border-radius: 11px; }
.row { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; align-items: center; margin-top: 18px; }
.topbar {
  position: sticky; top: 0; z-index: 5; background: var(--card); border: 1px solid var(--line);
  border-radius: 18px; padding: 12px 14px; margin-bottom: 14px; box-shadow: 0 8px 24px rgba(20,18,40,.09);
}
.topline { display: flex; align-items: center; gap: 10px; justify-content: space-between; }
.count { font-size: 13px; color: var(--muted); font-weight: 700; }
.score-pill { font-weight: 800; color: var(--brand); white-space: nowrap; font-size: 14px; }
.track { height: 8px; background: var(--line); border-radius: 999px; overflow: hidden; margin-top: 10px; }
.track > div { height: 100%; width: 0; background: var(--grad); transition: width .3s; }
.dots { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.dot {
  width: 28px; height: 28px; border-radius: 9px; border: 1px solid var(--line); background: var(--soft);
  font: inherit; font-size: 11px; font-weight: 800; color: var(--muted); cursor: pointer; padding: 0;
}
.dot.cur { outline: 2px solid var(--brand); outline-offset: 1px; color: var(--ink); }
.dot.right { background: var(--ok); border-color: var(--ok); color: #fff; }
.dot.wrong { background: var(--bad); border-color: var(--bad); color: #fff; }
.qno { font-size: 12px; font-weight: 800; color: var(--brand); letter-spacing: .08em; text-transform: uppercase; }
.qtext { font-size: 18px; font-weight: 650; margin: 8px 0 16px; white-space: pre-wrap; }
.opts { display: grid; gap: 10px; }
.opt {
  display: flex; align-items: center; gap: 12px; text-align: left; width: 100%;
  background: var(--bg); border: 1px solid var(--line); color: var(--ink);
  border-radius: 15px; padding: 12px 14px; font: inherit; cursor: pointer;
  transition: transform .1s, border-color .15s, background .15s;
}
.opt:hover:not([disabled]) { transform: translateY(-1px); border-color: var(--brand); }
.opt .letter {
  flex: 0 0 32px; height: 32px; border-radius: 10px; display: grid; place-items: center;
  background: var(--card); border: 1px solid var(--line); font-weight: 800; color: var(--brand);
}
.opt[disabled] { cursor: default; }
.opt.right { border-color: var(--ok); background: color-mix(in srgb, var(--ok) 14%, var(--card)); }
.opt.right .letter { background: var(--ok); color: #fff; border-color: var(--ok); }
.opt.wrong { border-color: var(--bad); background: color-mix(in srgb, var(--bad) 13%, var(--card)); }
.opt.wrong .letter { background: var(--bad); color: #fff; border-color: var(--bad); }
.feedback { margin-top: 12px; font-size: 15px; font-weight: 700; min-height: 22px; }
.feedback.ok { color: var(--ok); } .feedback.bad { color: var(--bad); }
.nav { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 16px; }
.hint { font-size: 12px; color: var(--muted); text-align: center; }
.ring-wrap { display: grid; place-items: center; padding: 6px 0 4px; }
.ring { width: 190px; height: 190px; border-radius: 50%; display: grid; place-items: center; position: relative; }
.ring::before { content: ""; position: absolute; inset: 14px; border-radius: 50%; background: var(--card); }
.ring span { position: relative; font-size: 38px; font-weight: 900; color: var(--brand); text-align: center; line-height: 1.1; }
.ring small { display: block; font-size: 13px; font-weight: 600; color: var(--muted); margin-top: 4px; }
.result-title { text-align: center; font-size: 22px; font-weight: 800; margin: 8px 0 4px; }
.result-sub { text-align: center; color: var(--muted); margin: 0; }
.review { display: grid; gap: 10px; margin-top: 16px; }
.review .item { border: 1px solid var(--line); border-radius: 15px; padding: 12px; background: var(--bg); }
.review .q { font-weight: 650; font-size: 14px; white-space: pre-wrap; }
.review .a { font-size: 13px; margin-top: 6px; }
.review .a.no { color: var(--bad); } .review .a.yes { color: var(--ok); }
.footer { text-align: center; color: var(--muted); font-size: 12px; margin-top: 26px; }
.hidden { display: none !important; }
.sheet { display: none; }
@media print {
  body { background: #fff; color: #000; }
  .hero { background: #6c4cf1 !important; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .no-print, .screen-only { display: none !important; }
  .sheet { display: block !important; }
  .sheet .item { break-inside: avoid; margin-bottom: 12px; }
  .sheet .opt-line { font-size: 13px; }
  .sheet .ans { font-weight: 700; color: #000; }
  .card { box-shadow: none; border-color: #bbb; }
}
"""

_SCRIPT = """
(function () {
  var Q = JSON.parse(document.getElementById('quiz-data').textContent);
  var L = ['A', 'B', 'C', 'D'], K = ['a', 'b', 'c', 'd'];
  var PALETTES = [
    { id: 'violet',  label: 'Violet',  c1: '#6c4cf1', c2: '#ff6fa5' },
    { id: 'ocean',   label: 'Ocean',   c1: '#0a7ea4', c2: '#14b8a6' },
    { id: 'sunset',  label: 'Sunset',  c1: '#ea580c', c2: '#e11d48' },
    { id: 'forest',  label: 'Forest',  c1: '#15803d', c2: '#84cc16' }
  ];
  var MODES = ['auto', 'light', 'dark'];
  var skin = { p: 'violet', m: 'auto' };
  var idx = 0, answers = {}, $ = function (id) { return document.getElementById(id); };

  function esc(s) { var d = document.createElement('div'); d.textContent = String(s); return d.innerHTML; }

  function loadSkin() {
    try {
      var v = JSON.parse(localStorage.getItem('quiz-skin') || 'null');
      if (v && PALETTES.some(function (x) { return x.id === v.p; }) && MODES.indexOf(v.m) !== -1) skin = v;
    } catch (e) { /* storage blocked: use defaults */ }
  }
  function saveSkin() {
    try { localStorage.setItem('quiz-skin', JSON.stringify(skin)); } catch (e) { /* private mode */ }
  }
  function isLocked(id) { return !window.QUIZ_PREMIUM && (id === 'sunset' || id === 'forest'); }
  function applySkin() {
    if (isLocked(skin.p)) skin.p = 'violet';
    var root = document.documentElement;
    root.setAttribute('data-palette', skin.p);
    if (skin.m === 'auto') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', skin.m);
    $('swatches').innerHTML = PALETTES.map(function (p) {
      var locked = isLocked(p.id);
      return '<button class="sw' + (p.id === skin.p ? ' on' : '') + (locked ? ' locked' : '') + '" data-p="' + p.id + '" style="--c1:' + p.c1 + ';--c2:' + p.c2 + '">' +
        '<i></i>' + p.label + (locked ? ' 🔒' : '') + '</button>';
    }).join('');
    document.querySelectorAll('#mode button').forEach(function (b) {
      b.classList.toggle('on', b.getAttribute('data-m') === skin.m);
    });
  }
  function toggleSkin() {
    var panel = $('skin');
    panel.classList.toggle('hidden');
    if (!panel.classList.contains('hidden')) panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function show(screen) {
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    ['intro', 'quiz', 'result'].forEach(function (n) { $(n).classList.toggle('hidden', n !== screen); });
    $('skin').classList.add('hidden');
    $('topbar').classList.toggle('hidden', screen !== 'quiz');
    window.scrollTo(0, 0);
  }

  function correctCount() {
    return Object.keys(answers).filter(function (i) { return answers[i] === Q[i].correct; }).length;
  }

  function dots() {
    $('dots').innerHTML = Q.map(function (q, i) {
      var cls = 'dot' + (i === idx ? ' cur' : '');
      if (answers[i] !== undefined) cls += answers[i] === q.correct ? ' right' : ' wrong';
      return '<button class="' + cls + '" data-i="' + i + '" aria-label="Question ' + (i + 1) + '">' + (i + 1) + '</button>';
    }).join('');
  }

  function renderQ() {
    var q = Q[idx], done = answers[idx] !== undefined, answered = Object.keys(answers).length;
    $('count').textContent = 'Question ' + (idx + 1) + ' of ' + Q.length;
    $('score').textContent = 'Score ' + correctCount() + ' / ' + answered;
    $('bar').style.width = (answered / Q.length * 100) + '%';
    $('qtext').textContent = q.question;
    $('opts').innerHTML = K.map(function (k, j) {
      var cls = 'opt';
      if (done) {
        if (L[j] === q.correct) cls += ' right';
        else if (L[j] === answers[idx]) cls += ' wrong';
      }
      return '<button class="' + cls + '" data-o="' + L[j] + '"' + (done ? ' disabled' : '') + '>' +
        '<span class="letter">' + L[j] + '</span><span>' + esc(q[k]) + '</span></button>';
    }).join('');
    var fb = $('feedback');
    if (!done) { fb.textContent = ''; fb.className = 'feedback'; }
    else if (answers[idx] === q.correct) { fb.textContent = 'Correct! 🎉'; fb.className = 'feedback ok'; }
    else { fb.textContent = 'Not quite. The correct answer is ' + q.correct + '.'; fb.className = 'feedback bad'; }
    $('prev').disabled = idx === 0;
    $('next').textContent = idx === Q.length - 1 ? 'See result 🏁' : 'Next →';
    $('next').disabled = !done;
    dots();
  }

  function pick(letter) {
    if (answers[idx] !== undefined) return;
    answers[idx] = letter;
    renderQ();
  }

  function finish() {
    var c = correctCount(), pct = Math.round(c / Q.length * 100);
    var msg = pct === 100 ? 'Perfect score! 🏆' : pct >= 60 ? 'Well done! 👏' : 'Keep practising 💪';
    $('ring').style.background = 'conic-gradient(var(--brand) ' + pct + '%, var(--line) 0)';
    $('ringText').innerHTML = pct + '%<small>' + c + ' of ' + Q.length + ' correct</small>';
    $('resultTitle').textContent = msg;
    $('resultSub').textContent = 'You got ' + c + ' out of ' + Q.length + ' right.';
    var wrong = Q.map(function (q, i) { return { q: q, i: i }; }).filter(function (x) {
      return answers[x.i] !== x.q.correct;
    });
    $('review').innerHTML = wrong.length ? wrong.map(function (x) {
      var given = answers[x.i] ? x.q[K[L.indexOf(answers[x.i])]] : 'Skipped';
      return '<div class="item"><div class="q">' + (x.i + 1) + '. ' + esc(x.q.question) + '</div>' +
        '<div class="a no">Your answer: ' + esc(given) + '</div>' +
        '<div class="a yes">Correct: ' + x.q.correct + ') ' + esc(x.q[K[L.indexOf(x.q.correct)]]) + '</div></div>';
    }).join('') : '<p class="result-sub">No wrong answers. Flawless! ✨</p>';
    show('result');
  }

  function next() {
    if (answers[idx] === undefined) return;
    if (idx === Q.length - 1) return finish();
    idx++; renderQ();
  }

  function restart() { answers = {}; idx = 0; show('intro'); }

  function buildSheet() {
    $('sheet').innerHTML = Q.map(function (q, i) {
      return '<div class="item"><div><b>' + (i + 1) + '.</b> ' + esc(q.question) + '</div>' +
        K.map(function (k, j) { return '<div class="opt-line">' + L[j] + ') ' + esc(q[k]) + '</div>'; }).join('') +
        '<div class="ans">Answer: ' + q.correct + '</div></div>';
    }).join('');
  }

  $('skinBtn').addEventListener('click', toggleSkin);
  $('skinBtn2').addEventListener('click', toggleSkin);
  $('swatches').addEventListener('click', function (e) {
    var b = e.target.closest('.sw'); if (!b) return;
    if (isLocked(b.getAttribute('data-p'))) { $('lockNote').classList.remove('hidden'); return; }
    skin.p = b.getAttribute('data-p'); saveSkin(); applySkin();
  });
  document.querySelectorAll('#mode button').forEach(function (b) {
    b.addEventListener('click', function () { skin.m = b.getAttribute('data-m'); saveSkin(); applySkin(); });
  });
  $('start').addEventListener('click', function () { idx = 0; answers = {}; show('quiz'); renderQ(); });
  $('prev').addEventListener('click', function () { if (idx > 0) { idx--; renderQ(); } });
  $('next').addEventListener('click', next);
  $('dots').addEventListener('click', function (e) {
    var b = e.target.closest('.dot'); if (!b) return;
    idx = +b.getAttribute('data-i'); renderQ();
  });
  $('opts').addEventListener('click', function (e) {
    var b = e.target.closest('.opt'); if (!b || b.disabled) return;
    pick(b.getAttribute('data-o'));
  });
  $('again').addEventListener('click', restart);
  $('reviewBtn').addEventListener('click', function () { $('review').classList.toggle('hidden'); });
  $('printBtn').addEventListener('click', function () { window.print(); });
  $('answersBtn').addEventListener('click', function () {
    var on = $('sheet').style.display === 'block';
    $('sheet').style.display = on ? 'none' : 'block';
    $('answersBtn').textContent = on ? 'Show answer sheet' : 'Hide answer sheet';
  });

  document.addEventListener('keydown', function (e) {
    if ($('quiz').classList.contains('hidden')) return;
    var k = e.key.toUpperCase();
    if (['A', 'B', 'C', 'D'].indexOf(k) !== -1) pick(k);
    else if (k === '1' || k === '2' || k === '3' || k === '4') pick(L[+k - 1]);
    else if (k === 'ENTER' || k === 'ARROWRIGHT') {
      e.preventDefault();
      if (answers[idx] !== undefined) next();
    }
    else if (k === 'ARROWLEFT') { if (idx > 0) { idx--; renderQ(); } }
  });

  loadSkin();
  applySkin();
  if (!window.QUIZ_PREMIUM) $('lockNote').classList.remove('hidden');
  $('total').textContent = Q.length + ' questions';
  buildSheet();
  show('intro');
})();
"""


def _esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def build_quiz_html(title: str, category: str, quiz_code: str,
                    questions: List[Dict], description: str = "", premium: bool = False) -> str:
    """Return one self-contained HTML document for the quiz."""
    payload = [
        {
            "question": q["question"], "a": q["a"], "b": q["b"],
            "c": q["c"], "d": q["d"], "correct": q["correct"],
        }
        for q in questions
    ]
    # Safe inside <script>: escape "</" so user text can never close the tag.
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    generated = datetime.now().strftime("%d %b %Y")
    safe_title = _esc(title or "Quiz")
    safe_cat = _esc(category or "General")
    safe_code = _esc(quiz_code)
    safe_desc = _esc(description).replace("\n", "<br>") if description else ""
    desc_html = f'<p class="desc">{safe_desc}</p>' if safe_desc else ""
    premium_badge = '<span class="badge">⭐ Premium</span>' if premium else ""
    footer_text = (f"⭐ Premium file · Quiz Bot · {safe_code}" if premium
                   else f"Made with Quiz Bot · {safe_code} · Telegram Premium unlocks all skins")
    n = len(payload)

    return f"""<!doctype html>
<html lang="en" data-palette="violet">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>{_STYLE}</style>
</head>
<body>
<header class="hero">
  <span class="badge">{safe_cat}</span>{premium_badge}
  <h1>{safe_title}</h1>
  {desc_html}
  <div class="meta">
    <span id="total">{n} questions</span>
    <span>Code {safe_code}</span>
    <span>{generated}</span>
  </div>
</header>

<main class="wrap">
  <section id="intro" class="card">
    <h2 class="intro-title">Before you start</h2>
    <p class="muted">One question at a time. You get instant feedback after every answer.</p>
    <ol class="steps">
      <li><span class="ico">👆</span><span><b>Pick an answer</b> by clicking an option, or press <span class="keys"><kbd>1</kbd><kbd>2</kbd><kbd>3</kbd><kbd>4</kbd></span> / <span class="keys"><kbd>A</kbd><kbd>B</kbd><kbd>C</kbd><kbd>D</kbd></span>.</span></li>
      <li><span class="ico">➡️</span><span>Press <b>Next</b> or <kbd>Enter</kbd> to move on once you have answered.</span></li>
      <li><span class="ico">🔵</span><span>Tap any numbered <b>dot</b> at the top to jump to that question.</span></li>
      <li><span class="ico">🏁</span><span>At the end you will see your <b>score</b> and a review of the questions you missed.</span></li>
      <li><span class="ico">🖨️</span><span>Use <b>PDF / Print</b> on the result screen to save a printable answer sheet.</span></li>
    </ol>
    <div class="row">
      <button id="start" class="btn">Start quiz ✨</button>
    </div>
    <div class="row">
      <button id="skinBtn" class="btn ghost small">🎨 Skin</button>
    </div>
  </section>

  <section id="quiz" class="hidden">
    <div id="topbar" class="topbar">
      <div class="topline">
        <span id="count" class="count">Question 1 of {n}</span>
        <span id="score" class="score-pill">Score 0 / 0</span>
        <button id="skinBtn2" class="btn ghost small" aria-label="Skin">🎨</button>
      </div>
      <div class="track"><div id="bar"></div></div>
      <div id="dots" class="dots"></div>
    </div>
    <article class="card">
      <div class="qno">Question</div>
      <div id="qtext" class="qtext"></div>
      <div id="opts" class="opts"></div>
      <div id="feedback" class="feedback"></div>
      <div class="nav">
        <button id="prev" class="btn ghost small">← Prev</button>
        <span class="hint">1–4 or A–D · Enter</span>
        <button id="next" class="btn small" disabled>Next →</button>
      </div>
    </article>
  </section>

  <section id="result" class="hidden">
    <div class="card">
      <div class="ring-wrap"><div id="ring" class="ring"><span id="ringText"></span></div></div>
      <div id="resultTitle" class="result-title"></div>
      <p id="resultSub" class="result-sub"></p>
      <div class="row">
        <button id="reviewBtn" class="btn ghost small no-print">Review wrong answers</button>
        <button id="answersBtn" class="btn ghost small no-print">Show answer sheet</button>
        <button id="printBtn" class="btn ghost small no-print">PDF / Print</button>
        <button id="again" class="btn small">Play again 🔁</button>
      </div>
      <div id="review" class="review hidden"></div>
    </div>
  </section>

  <section id="skin" class="card skin hidden" aria-label="Skin settings">
    <div class="skin-head">
      <h2 class="intro-title" style="margin:0">Skin</h2>
      <div class="seg" id="mode">
        <button data-m="auto">Auto</button><button data-m="light">Light</button><button data-m="dark">Dark</button>
      </div>
    </div>
    <div id="swatches" class="swatches"></div>
    <p class="muted" style="margin:12px 0 0">Your choice is saved on this device.</p>
    <p id="lockNote" class="lock-note hidden">🔒 Sunset and Forest are Telegram Premium skins. Get Telegram Premium to unlock them.</p>
  </section>

  <section id="sheet" class="sheet card" style="display:none"></section>
  <p class="footer">{footer_text}</p>
</main>

<script type="application/json" id="quiz-data">{data_json}</script>
<script>window.QUIZ_PREMIUM = {'true' if premium else 'false'};</script>
<script>{_SCRIPT}</script>
</body>
</html>
"""


def safe_filename(quiz_code: str) -> str:
    cleaned = "".join(ch for ch in quiz_code if ch.isalnum() or ch in "-_")
    return f"{cleaned or 'quiz'}.html"
