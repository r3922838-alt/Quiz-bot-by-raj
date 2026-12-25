"""
Export a quiz as a single, self-contained, decorative HTML file.

The file works offline (no external assets): students open it in any browser,
pick an option to get instant feedback, see a final score, and can print or
save it as PDF.
"""
import html
import json
from datetime import datetime
from typing import Dict, List

_STYLE = """
:root {
  --bg: #f4f1ff; --card: #ffffff; --ink: #1e1b3a; --muted: #6b6789;
  --brand: #6c4cf1; --brand2: #ff6fa5; --ok: #16a34a; --bad: #dc2626;
  --line: #e7e3f7;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #100e1f; --card: #1a1733; --ink: #f1efff; --muted: #a9a4c9;
    --line: #2d2950;
  }
}
:root[data-theme="dark"] {
  --bg: #100e1f; --card: #1a1733; --ink: #f1efff; --muted: #a9a4c9; --line: #2d2950;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  line-height: 1.5;
}
.hero {
  background: linear-gradient(135deg, var(--brand), var(--brand2));
  color: #fff; padding: 36px 16px 56px; text-align: center;
  border-radius: 0 0 28px 28px;
}
.hero .badge {
  display: inline-block; font-size: 12px; letter-spacing: .08em; text-transform: uppercase;
  background: rgba(255,255,255,.2); padding: 4px 12px; border-radius: 999px;
}
.hero h1 { margin: 12px 0 6px; font-size: clamp(22px, 5vw, 34px); }
.hero p { margin: 0; opacity: .9; font-size: 14px; }
.wrap { max-width: 760px; margin: -36px auto 0; padding: 0 16px 48px; }
.bar {
  position: sticky; top: 0; z-index: 5; background: var(--card);
  border: 1px solid var(--line); border-radius: 16px; padding: 12px 16px;
  display: flex; align-items: center; gap: 12px; margin-bottom: 18px;
  box-shadow: 0 6px 20px rgba(30,27,58,.08);
}
.progress { flex: 1; height: 8px; background: var(--line); border-radius: 999px; overflow: hidden; }
.progress > div { height: 100%; width: 0; background: linear-gradient(90deg, var(--brand), var(--brand2)); transition: width .3s; }
.score-pill { font-weight: 700; white-space: nowrap; color: var(--brand); }
.btn {
  border: 0; cursor: pointer; font: inherit; font-weight: 600;
  padding: 8px 14px; border-radius: 10px; background: var(--brand); color: #fff;
}
.btn.ghost { background: transparent; color: var(--brand); border: 1px solid var(--line); }
.card {
  background: var(--card); border: 1px solid var(--line); border-radius: 18px;
  padding: 18px; margin-bottom: 14px; box-shadow: 0 4px 14px rgba(30,27,58,.05);
}
.qno { font-size: 12px; font-weight: 700; color: var(--brand); letter-spacing: .06em; text-transform: uppercase; }
.qtext { font-size: 17px; font-weight: 600; margin: 6px 0 14px; white-space: pre-wrap; }
.opts { display: grid; gap: 8px; }
.opt {
  display: flex; align-items: center; gap: 12px; text-align: left; width: 100%;
  background: var(--bg); border: 1px solid var(--line); color: var(--ink);
  border-radius: 12px; padding: 10px 12px; font: inherit; cursor: pointer;
  transition: transform .1s, border-color .15s;
}
.opt:hover:not([disabled]) { transform: translateY(-1px); border-color: var(--brand); }
.opt .letter {
  flex: 0 0 30px; height: 30px; border-radius: 9px; display: grid; place-items: center;
  background: var(--card); border: 1px solid var(--line); font-weight: 700; color: var(--brand);
}
.opt[disabled] { cursor: default; }
.opt.right { border-color: var(--ok); background: rgba(22,163,74,.12); }
.opt.right .letter { background: var(--ok); color: #fff; border-color: var(--ok); }
.opt.wrong { border-color: var(--bad); background: rgba(220,38,38,.12); }
.opt.wrong .letter { background: var(--bad); color: #fff; border-color: var(--bad); }
.note { margin-top: 10px; font-size: 14px; font-weight: 600; min-height: 20px; }
.note.ok { color: var(--ok); } .note.bad { color: var(--bad); }
.key { margin-top: 6px; font-size: 13px; color: var(--muted); }
.key.show { color: var(--ink); }
.result { text-align: center; padding: 28px 16px; }
.result .big { font-size: 46px; font-weight: 800; color: var(--brand); }
.footer { text-align: center; color: var(--muted); font-size: 12px; margin-top: 24px; }
.hidden { display: none !important; }
@media print {
  .bar, .hero .btn, .no-print { display: none !important; }
  body { background: #fff; color: #000; }
  .card { box-shadow: none; break-inside: avoid; }
  .opt { border: 1px solid #999; background: #fff; color: #000; }
  .key { display: block !important; color: #000; }
  .hero { background: #6c4cf1 !important; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
"""

_SCRIPT = """
(function () {
  var Q = JSON.parse(document.getElementById('quiz-data').textContent);
  var list = document.getElementById('list');
  var bar = document.getElementById('bar');
  var scoreEl = document.getElementById('score');
  var resultEl = document.getElementById('result');
  var answered = 0, correct = 0;
  var L = ['A', 'B', 'C', 'D'];

  function esc(s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

  function render() {
    list.innerHTML = Q.map(function (q, i) {
      var opts = ['a', 'b', 'c', 'd'].map(function (k, j) {
        return '<button class="opt" data-q="' + i + '" data-o="' + L[j] + '">' +
          '<span class="letter">' + L[j] + '</span><span>' + esc(q[k]) + '</span></button>';
      }).join('');
      return '<section class="card" id="q' + i + '">' +
        '<div class="qno">Question ' + (i + 1) + ' of ' + Q.length + '</div>' +
        '<div class="qtext">' + esc(q.question) + '</div>' +
        '<div class="opts">' + opts + '</div>' +
        '<div class="note" id="n' + i + '"></div>' +
        '<div class="key" id="k' + i + '">Correct answer: <b>' + q.correct + '</b></div>' +
        '</section>';
    }).join('');
    list.addEventListener('click', onPick);
  }

  function onPick(e) {
    var btn = e.target.closest('.opt');
    if (!btn || btn.disabled) return;
    var i = +btn.getAttribute('data-q'), pick = btn.getAttribute('data-o');
    var q = Q[i], card = document.getElementById('q' + i);
    var btns = card.querySelectorAll('.opt');
    btns.forEach(function (b) { b.disabled = true; });
    answered++;
    var note = document.getElementById('n' + i);
    if (pick === q.correct) {
      correct++;
      btn.classList.add('right');
      note.textContent = 'Sahi jawab! 🎉'; note.className = 'note ok';
    } else {
      btn.classList.add('wrong');
      card.querySelector('.opt[data-o="' + q.correct + '"]').classList.add('right');
      note.textContent = 'Galat. Sahi jawab ' + q.correct + ' hai.'; note.className = 'note bad';
    }
    document.getElementById('k' + i).classList.add('show');
    bar.style.width = (answered / Q.length * 100) + '%';
    scoreEl.textContent = correct + ' / ' + answered;
    if (answered === Q.length) finish();
  }

  function finish() {
    var pct = Math.round(correct / Q.length * 100);
    var msg = pct === 100 ? 'Perfect score! 🏆' : pct >= 60 ? 'Badhiya kiya! 👏' : 'Aur practice karo 💪';
    resultEl.innerHTML = '<div class="card result"><div class="big">' + correct + ' / ' + Q.length +
      '</div><p>' + pct + '% — ' + msg + '</p>' +
      '<button class="btn" onclick="location.reload()">Dobara try karein</button></div>';
    resultEl.classList.remove('hidden');
    resultEl.scrollIntoView({ behavior: 'smooth' });
  }

  document.getElementById('showAll').addEventListener('click', function () {
    document.querySelectorAll('.key').forEach(function (k) { k.classList.add('show'); });
  });
  document.getElementById('printBtn').addEventListener('click', function () { window.print(); });
  render();
})();
"""


def _esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def build_quiz_html(title: str, category: str, quiz_code: str,
                    questions: List[Dict]) -> str:
    """Return one self-contained HTML document for the quiz."""
    payload = [
        {
            "question": q["question"], "a": q["a"], "b": q["b"],
            "c": q["c"], "d": q["d"], "correct": q["correct"],
        }
        for q in questions
    ]
    # Safe to embed in <script>: escape "</" so user text cannot close the tag.
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    generated = datetime.now().strftime("%d %b %Y")
    safe_title = _esc(title or "Quiz")
    safe_cat = _esc(category or "General")
    safe_code = _esc(quiz_code)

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
  <p>{len(payload)} questions · Code {safe_code} · {generated}</p>
</header>
<main class="wrap">
  <div class="bar">
    <div class="progress"><div id="bar"></div></div>
    <span class="score-pill">Score: <span id="score">0 / 0</span></span>
    <button id="showAll" class="btn ghost no-print">Answers</button>
    <button id="printBtn" class="btn no-print">PDF</button>
  </div>
  <div id="list"></div>
  <div id="result" class="hidden"></div>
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
