"""Compare another backend with what Whisper wrote, on saved recordings.

    kuterlapa-speech compare [--backend cohere] [--count 40] [--days 7]
                             [--out report.html]

The provider saves each recording with the text it typed
(~/.local/share/kuterlapa/recordings/<day>/<time>.wav and .txt). This
reads the newest recordings again with another backend, applies the same
replacements, and writes an HTML page with the two texts of each
recording whose words differ, the differences marked. The user then
judges which reading is right: the saved text is no reference, it is the
other candidate.

Live dictation reads pieces cut at pauses; this reads each recording
whole (Cohere cuts long audio at quiet points itself). Cancelled
recordings are skipped.
"""

import argparse
import datetime
import difflib
import html
import re
import time
import wave
from pathlib import Path

import numpy as np

from . import backends, config
from .text import clean


def words(text):
    """Words for comparing: lower case, without punctuation."""
    return re.findall(r"[\w'-]+", text.lower())


def recordings(folder, days, count):
    """The newest recordings with a text, newest first."""
    found = []
    for day in sorted(Path(folder).iterdir(), reverse=True)[:days]:
        if not day.is_dir():
            continue
        for wav in sorted(day.glob("*.wav"), reverse=True):
            txt = wav.with_suffix(".txt")
            if not txt.is_file():
                continue
            text = txt.read_text(encoding="utf-8")
            if "# cancelled" in text:
                continue
            found.append((wav, text.strip()))
    return found[:count]


def read_wav(path):
    with wave.open(str(path), "rb") as f:
        data = f.readframes(f.getnframes())
        rate = f.getframerate()
    audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32767
    return audio, rate


def marked(a, b):
    """HTML of the words of `a`, with those that `b` does not have marked."""
    wa, wb = a.split(), b.split()
    key = lambda w: re.sub(r"[^\w'-]", "", w.lower())
    matcher = difflib.SequenceMatcher(a=[key(w) for w in wa], b=[key(w) for w in wb], autojunk=False)
    out = []
    for op, i1, i2, _j1, _j2 in matcher.get_opcodes():
        part = html.escape(" ".join(wa[i1:i2]))
        if part:
            out.append(part if op == "equal" else f"<mark>{part}</mark>")
    return " ".join(out)


PAGE = """<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8"><title>{title}</title>
<style>
body {{ font: 15px/1.5 -apple-system, sans-serif; max-width: 70em; margin: 2em auto; padding: 0 1em; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border-top: 1px solid #ccc; padding: .5em; vertical-align: top; text-align: left; }}
td.name {{ white-space: nowrap; color: #666; font-size: 12px; }}
mark {{ background: #ffd76e; }}
@media (prefers-color-scheme: dark) {{ body {{ background: #1e1e1e; color: #ddd; }} mark {{ background: #7a5c00; color: #fff; }} }}
</style></head><body>
<h1>{title}</h1>
<p>{summary}</p>
<table><tr><th>Recording</th><th>Whisper (typed live)</th><th>{other}</th></tr>
{rows}
</table></body></html>
"""


def main(argv):
    parser = argparse.ArgumentParser(prog="kuterlapa-speech compare")
    parser.add_argument("--backend", default="cohere")
    parser.add_argument("--count", type=int, default=40, help="how many recordings, newest first")
    parser.add_argument("--days", type=int, default=7, help="look in this many newest days")
    parser.add_argument("--min-seconds", type=float, default=1.5)
    parser.add_argument("--out", default="speech-comparison.html")
    args = parser.parse_args(argv)

    settings = config.load()
    model = backends.model_for(args.backend, settings)
    print(f"loading {args.backend} {model or '(default)'}", flush=True)
    _name, backend = backends.load(args.backend, model, settings.remote)
    main_language = settings.languages[0] if settings.languages else (settings.language or None)
    picks = getattr(backend, "picks_language", False)

    rows, same, audio_seconds, spent = [], 0, 0.0, 0.0
    found = recordings(settings.recordings, args.days, args.count)
    for n, (wav, whisper) in enumerate(found, 1):
        audio, rate = read_wav(wav)
        seconds = len(audio) / rate
        if seconds < args.min_seconds or rate != 16000:
            continue
        started = time.time()
        language = None if picks and len(settings.languages) > 1 else main_language
        raw = backend.transcribe(audio, language, "")
        took = time.time() - started
        audio_seconds += seconds
        spent += took
        other = clean(raw, [settings.replacements], main_language or "")
        print(f"[{n}/{len(found)}] {wav.parent.name}/{wav.name} {seconds:.1f}s in {took:.1f}s", flush=True)
        if words(other) == words(whisper):
            same += 1
            continue
        rows.append(
            f'<tr><td class="name">{wav.parent.name}<br>{wav.stem}<br>{seconds:.0f} s</td>'
            f"<td>{marked(whisper, other)}</td><td>{marked(other, whisper)}</td></tr>"
        )
    read = same + len(rows)
    summary = (f"{read} recordings, {audio_seconds / 60:.1f} min of audio; {same} with the same words, "
               f"{len(rows)} different (below). {args.backend}: {spent:.0f} s, "
               f"{audio_seconds / spent if spent else 0:.1f}× real time. Marked: words the other "
               f"reading does not have. Made {datetime.datetime.now():%Y-%m-%d %H:%M}.")
    title = f"Whisper vs {args.backend}"
    Path(args.out).write_text(
        PAGE.format(title=title, summary=html.escape(summary), other=html.escape(args.backend),
                    rows="\n".join(rows)),
        encoding="utf-8",
    )
    print(summary)
    print(f"written {args.out}")
    return 0
