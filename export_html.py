"""
Export a quiz as a single, self-contained, decorative HTML file.

The file works offline (no external assets). Students get:
  - an intro screen with the quiz name, description and rules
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
  --line: #e7e3f7; --soft: #f1edff;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #0f0d1d; --card: #1a1733; --ink: #f1efff; --muted: #a9a4c9;
    --line: #2d2950; --soft: #221e40;
  }
}
:root[data-theme="dark"] {
  --bg: #0f0d1d; --card: #1a1733; --ink: #f1efff; --muted: #a9a4c9;
  --line: #2d2950; --soft: #221e40;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink); min-height: 100vh;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; line-height: 1.5;
}
.hero {
  background: linear-gradient(135deg, var(--brand), var(--brand2));
  color: #fff; padding: 40px 16px 64px; text-align: center; border-radius: 0 0 32px 32px;
  position: relative; overflow: hidden;
}
.hero::after {
  content: ""; position: absolute; inset: auto -60px -80px auto; width: 220px; height: 220px;
  border-radius: 50%; background: rgba(255,255,255,.12);
}
.hero .badge {
  display: inline-block; font-size: 12px; letter-spacing: .08em; text-transform: uppercase;
  background: rgba(255,255,255,.2); padding: 4px 12px; border-radius: 999px;
}
.hero h1 { margin: 14px 0 8px; font-size: clamp(22px, 5vw, 34px); line-height: 1.2; }
.hero .desc { margin: 0 auto; max-width: 560px; opacity: .95; font-size: 15px; }
.hero .meta { margin-top: 10px; font-size: 13px; opacity: .85; }
.wrap { max-width: 720px; margin: -40px auto 0; padding: 0 16px 56px; position: relative; }
.card {
  background: var(--card); border: 1px solid var(--line); border-radius: 20px;
  padding: 20px; margin-bottom: 16px; box-shadow: 0 8px 28px rgba(30,27,58,.07);
}
.rules { display: grid; gap: 10px; margin: 14px 0 0; padding: 0; list-style: none; }
.rules li { display: flex; gap: 10px; align-items: flex-start; font-size: 14px; color: var(--muted); }
.rules b { color: var(--ink); }
.ico { flex: 0 0 28px; height: 28px; border-radius: 9px; display: grid; place-items: center; background: var(--soft); }
.btn {
  border: 0; cursor: pointer; font: inherit; font-weight: 700; font-size: 15px;
  padding: 12px 18px; border-radius: 14px; background: linear-gradient(135deg, var(--brand), var(--brand2)); color: #fff;
  box-shadow: 0 8px 20px rgba(108,76,241,.25); transition: transform .1s;
}
.btn:hover { transform: translateY(-1px); }
.btn:disabled { opacity: .45; cursor: not-allowed; box-shadow: none; transform: none; }
.btn.ghost { background: var(--card); color: var(--brand); border: 1px solid var(--line); box-shadow: none; }
.btn.block { display: block; width: 100%; }
.topbar {
  position: sticky; top: 0; z-index: 5; background: var(--card); border: 1px solid var(--line);
  border-radius: 16px; padding: 12px 14px; margin-bottom: 14px; box-shadow: 0 6px 20px rgba(30,27,58,.08);
}
.topline { display: flex; align-items: center; gap: 10px; justify-content: space-between; }
.count { font-size: 13px; color: var(--muted); font-weight: 600; }
.score-pill { font-weight: 800; color: var(--brand); white-space: nowrap; }
.dots { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.dot {
  width: 26px; height: 26px; border-radius: 8px; border: 1px solid var(--line); background: var(--soft);
  font: inherit; font-size: 11px; font-weight: 700; color: var(--muted); cursor: pointer; padding: 0;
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
  border-radius: 14px; padding: 12px 14px; font: inherit; cursor: pointer;
  transition: transform .1s, border-color .15s, background .15s;
}
.opt:hover:not([disabled]) { transform: translateY(-1px); border-color: var(--brand); }
.opt .letter {
  flex: 0 0 32px; height: 32px; border-radius: 10px; display: grid; place-items: center;
  background: var(--card); border: 1px solid var(--line); font-weight: 800; color: var(--brand);
}
.opt[disabled] { cursor: default; }
.opt.right { border-color: var(--ok); background: rgba(22,163,74,.13); }
.opt.right .letter { background: var(--ok); color: #fff; border-color: var(--ok); }
.opt.wrong { border-color: var(--bad); background: rgba(220,38,38,.12); }
.opt.wrong .letter { background: var(--bad); color: #fff; border-color: var(--bad); }
.feedback { margin-top: 12px; font-size: 15px; font-weight: 700; min-height: 22px; }
.feedback.ok { color: var(--ok); } .feedback.bad { color: var(--bad); }
.nav { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 16px; }
.hint { font-size: 12px; color: var(--muted); }
.ring-wrap { display: grid; place-items: center; padding: 8px 0 4px; }
.ring {
  width: 180px; height: 180px; border-radius: 50%; display: grid; place-items: center; position: relative;
}
.ring::before {
  content: ""; position: absolute; inset: 14px; border-radius: 50%; background: var(--card);
}
.ring span { position: relative; font-size: 36px; font-weight: 900; color: var(--brand); }
.ring small { display: block; font-size: 13px; font-weight: 600; color: var(--muted); text-align: center; }
.result-title { text-align: center; font-size: 20px; font-weight: 800; margin: 6px 0 4px; }
.result-sub { text-align: center; color: var(--muted); margin: 0 0 14px; }
.review { display: grid; gap: 10px; margin-top: 10px; }
.review .item { border: 1px solid var(--line); border-radius: 14px; padding: 12px; background: var(--bg); }
.review .q { font-weight: 650; font-size: 14px; white-space: pre-wrap; }
.review .a { font-size: 13px; margin-top: 6px; }
.review .a.no { color: var(--bad); } .review .a.yes { color: var(--ok); }
.row { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; margin-top: 14px; }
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
  var idx = 0, answers = {}, $ = function (id) { return document.getElementById(id); };

  function esc(s) { var d = document.createElement('div'); d.textContent = String(s); return d.innerHTML; }

  function show(screen) {
    ['intro', 'quiz', 'result'].forEach(function (n) { $(n).classList.toggle('hidden', n !== screen); });
    $('topbar').classList.toggle('hidden', screen !== 'quiz');
    window.scrollTo(0, 0);
  }

  function dots() {
    $('dots').innerHTML = Q.map(function (q, i) {
      var cls = 'dot' + (i === idx ? ' cur' : '');
      if (answers[i] !== undefined) cls += answers[i] === q.correct ? ' right' : ' wrong';
      return '<button class="' + cls + '" data-i="' + i + '" aria-label="Question ' + (i + 1) + '">' + (i + 1) + '</button>';
    }).join('');
  }

  function renderQ() {
    var q = Q[idx], done = answers[idx] !== undefined;
    $('count').textContent = 'Question ' + (idx + 1) + ' / ' + Q.length;
    $('score').textContent = 'Score ' + correctCount() + ' / ' + Object.keys(answers).length;
    $('bar').style.width = (Object.keys(answers).length / Q.length * 100) + '%';
    $('qno').textContent = 'Question ' + (idx + 1);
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
    else if (answers[idx] === q.correct) { fb.textContent = 'Sahi jawab! 🎉'; fb.className = 'feedback ok'; }
    else { fb.textContent = 'Galat. Sahi jawab ' + q.correct + ' hai.'; fb.className = 'feedback bad'; }
    $('prev').disabled = idx === 0;
    $('next').textContent = idx === Q.length - 1 ? 'Result dekhein' : 'Next →';
    $('next').disabled = !done;
    dots();
  }

  function correctCount() {
    return Object.keys(answers).filter(function (i) { return answers[i] === Q[i].correct; }).length;
  }

  function pick(letter) {
    if (answers[idx] !== undefined) return;
    answers[idx] = letter;
    renderQ();
  }

  function finish() {
    var c = correctCount(), pct = Math.round(c / Q.length * 100);
    var msg = pct === 100 ? 'Perfect score! 🏆' : pct >= 60 ? 'Badhiya kiya! 👏' : 'Aur practice karo 💪';
    $('ring').style.background = 'conic-gradient(var(--brand) ' + pct + '%, var(--line) 0)';
    $('ringText').innerHTML = pct + '%<small>' + c + ' / ' + Q.length + ' sahi</small>';
    $('resultTitle').textContent = msg;
    $('resultSub').textContent = 'Aapne ' + Q.length + ' questions mein se ' + c + ' sahi kiye.';
    var wrong = Q.map(function (q, i) { return { q: q, i: i }; }).filter(function (x) {
      return answers[x.i] !== x.q.correct;
    });
    $('review').innerHTML = wrong.length ? wrong.map(function (x) {
      var given = answers[x.i] ? x.q[K[L.indexOf(answers[x.i])]] : 'Chhoda gaya';
      return '<div class="item"><div class="q">' + (x.i + 1) + '. ' + esc(x.q.question) + '</div>' +
        '<div class="a no">Aapka jawab: ' + esc(given) + '</div>' +
        '<div class="a yes">Sahi: ' + x.q.correct + ') ' + esc(x.q[K[L.indexOf(x.q.correct)]]) + '</div></div>';
    }).join('') : '<p class="result-sub">Koi galat jawab nahi. Kamaal hai! ✨</p>';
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
    $('answersBtn').textContent = on ? 'Answers' : 'Hide answers';
  });

  document.addEventListener('keydown', function (e) {
    if ($('quiz').classList.contains('hidden')) return;
    var k = e.key.toUpperCase();
    if (['A', 'B', 'C', 'D'].indexOf(k) !== -1) pick(k);
    else if (k === '1' || k === '2' || k === '3' || k === '4') pick(L[+k - 1]);
    else if (k === 'ENTER' || k === 'ARROWRIGHT') { if (answers[idx] !== undefined) next(); }
    else if (k === 'ARROWLEFT') { if (idx > 0) { idx--; renderQ(); } }
  });

  $('total').textContent = Q.length + ' questions';
  buildSheet();
  show('intro');
})();
"""


def _esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def build_quiz_html(title: str, category: str, quiz_code: str,
                    questions: List[Dict], description: str = "") -> str:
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

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>{_STYLE}</style>
</head>
<body>
<header class="hero">
  <span class="badge">{safe_cat}</span>
  <h1>{safe_title}</h1>
  {desc_html}
  <div class="meta"><span id="total">{len(payload)} questions</span> · Code {safe_code} · {generated}</div>
</header>

<main class="wrap">
  <section id="intro" class="card">
    <h2 style="margin:0 0 4px">Shuru karne se pehle</h2>
    <p class="hint" style="margin:0">Ek-ek question. Har jawab par turant feedback milega.</p>
    <ul class="rules">
      <li><span class="ico">👆</span><span>Option par <b>click</b> karein ya <b>1-4 / A-D</b> key dabayein.</span></li>
      <li><span class="ico">➡️</span><span><b>Next</b> ya <b>Enter</b> se agle question par jayein.</span></li>
      <li><span class="ico">🔵</span><span>Upar ke <b>dots</b> se kisi bhi question par ja sakte hain.</span></li>
      <li><span class="ico">🖨️</span><span>Result ke baad <b>PDF</b> se print ya answer sheet save karein.</span></li>
    </ul>
    <div class="row"><button id="start" class="btn">Quiz shuru karein</button></div>
  </section>

  <section id="quiz" class="hidden">
    <div id="topbar" class="topbar">
      <div class="topline">
        <span id="count" class="count">Question 1 / {len(payload)}</span>
        <span id="score" class="score-pill">Score 0 / 0</span>
      </div>
      <div style="height:8px;background:var(--line);border-radius:999px;overflow:hidden;margin-top:10px">
        <div id="bar" style="height:100%;width:0;background:linear-gradient(90deg,var(--brand),var(--brand2));transition:width .3s"></div>
      </div>
      <div id="dots" class="dots"></div>
    </div>
    <article class="card">
      <div id="qno" class="qno">Question 1</div>
      <div id="qtext" class="qtext"></div>
      <div id="opts" class="opts"></div>
      <div id="feedback" class="feedback"></div>
      <div class="nav">
        <button id="prev" class="btn ghost">← Prev</button>
        <span class="hint">1-4 / A-D · Enter</span>
        <button id="next" class="btn" disabled>Next →</button>
      </div>
    </article>
  </section>

  <section id="result" class="hidden">
    <div class="card">
      <div class="ring-wrap"><div id="ring" class="ring"><span id="ringText"></span></div></div>
      <div id="resultTitle" class="result-title"></div>
      <p id="resultSub" class="result-sub"></p>
      <div class="row">
        <button id="reviewBtn" class="btn ghost">Galat jawab dekhein</button>
        <button id="answersBtn" class="btn ghost no-print">Answers</button>
        <button id="printBtn" class="btn ghost no-print">PDF / Print</button>
        <button id="again" class="btn">Dobara khelein</button>
      </div>
      <div id="review" class="review hidden"></div>
    </div>
  </section>

  <section id="sheet" class="sheet card" style="display:none"></section>
  <p class="footer">Made with Quiz Bot · {safe_code}</p>
</main>

<script type="application/json" id="quiz-data">{data_json}</script>
<script>{_SCRIPT}</script>
</body>
</html>
"""


def safe_filename(quiz_code: str) -> str:
    cleaned = "".join(ch for ch in quiz_code if ch.isalnum() or ch in "-_")
    return f"{cleaned or 'quiz'}.html"
