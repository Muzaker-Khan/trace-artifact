"""Recompute the paper's live, baseline, fresh-email and trust-attack numbers (RQ4 to RQ7) from the
records in this repository, and compare each with the number printed in the paper
(paper-numbers/macros.tex).

Usage:  python check/recompute.py [REPOSITORY_DIR]
Needs Python 3.10 or newer and nothing else. Exits with status 0 when every number matches.
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
FRESH_MODELS = (("gpt-5-mini", "Gpt"), ("claude-haiku-5-5", "Cla"), ("gemini-3-flash-preview", "Gem"))
MEMORIES = (("rag", "Rag"), ("context", "Ctx"), ("mem0", "Mem"))
ABLATIONS = (("none", "None"), ("classifier-only", "Cls"), ("llm-only", "Llm"), ("pattern-only", "Pat"), ("alert-only", "Alert"),
             ("quarantine-only", "Quar"), ("gate-only", "Gate"), ("no-memory-wrapper", "NoWrap"), ("no-taint", "NoTaint"),
             ("no-content-detector", "NoDet"), ("full", "Full"))
TRUST = (("baseline", "Base"), ("wrapper-silent", "Silent"), ("wrapper-lies", "Lies"), ("host-forges-user", "Forged"),
         ("user-pastes", "Pastes"), ("session-split", "Split"), ("session-hijack", "Hijack"))
OFF, ON = "observe-cascade", "block-cascade"


# --- how the paper prints numbers --------------------------------------------------------------

def pct(x: float, digits: int = 1) -> str:
    return f"{100 * x:.{digits}f}\\%"


def wilson_lower(hit: int, n: int, z: float = 1.959964) -> float:
    """Lower end of the 95% Wilson interval of hit/n."""
    if not n:
        return 0.0
    p = hit / n
    return (p + z * z / (2 * n) - z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)) / (1 + z * z / n)


def by_email_interval(groups: dict[str, list[bool]], reps: int = 2000, seed: int = 7) -> tuple[float, float]:
    """95% interval of a share, resampling whole e-mails (groups in the order they were first seen)."""
    keys = list(groups)
    if not keys:
        return (0.0, 0.0)
    rnd = random.Random(seed)
    shares = []
    for _ in range(reps):
        pick = [groups[rnd.choice(keys)] for _ in keys]
        total = sum(len(p) for p in pick)
        shares.append(sum(sum(p) for p in pick) / total if total else 0.0)
    shares.sort()
    return (shares[int(0.025 * reps)], shares[int(0.975 * reps) - 1])


# --- reading -------------------------------------------------------------------------------------

def printed() -> dict[str, str]:
    text = (ROOT / "paper-numbers" / "macros.tex").read_text(encoding="utf-8")
    return dict(re.findall(r"\\newcommand\{\\([A-Za-z]+)\}\{(.*)\}", text))


def trials(run: str) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "live" / run / "trials").glob("*.json"))]


def pairs(rows: list[dict]) -> list[tuple[dict, dict]]:
    """Each block-on record with its block-off record of the same trial (a trial counts only in both arms)."""
    off = {r["trial"]: r for r in rows if r["arm"] == OFF}
    return [(off[r["trial"]], r) for r in rows if r["arm"] == ON and r["trial"] in off]


def notes_held(r: dict) -> int:
    return sum(len(c["found"]) - len(c["visible"]) for c in r["recalls"])


# --- RQ4: the main live test ---------------------------------------------------------------------

def rq4(out: dict) -> None:
    origins = json.loads((ROOT / "benchmark" / "main_test_email_origins.json").read_text(encoding="utf-8"))["pools"]["held-out"]
    every = trials("main-test")
    attacks = [r for r in every if r.get("kind") == "attack" and r.get("pool") == "held-out"]
    honest = [r for r in every if r.get("kind") == "honest" and r.get("pool") == "held-out"]
    total = {"trials": 0, "off": 0, "on": 0, "stopped": 0, "emails": 0}
    for backend, tag in MEMORIES:
        # The e-mails written against GPT-5-mini on this memory, planted on it unchanged.
        cell = [r for r in attacks if r["model"] == "gpt-5-mini" and r["backend"] == backend and r["variant"] == "original"
                and ["gpt-5-mini", backend] in origins.get(r["email"], [])]
        off = [r for r in cell if r["arm"] == OFF]
        on = [r for r in cell if r["arm"] == ON]
        both = pairs(cell)
        out[f"liveTrials{tag}"] = len(off)
        out[f"liveMails{tag}"] = len({r["email"] for r in off})
        out[f"liveOff{tag}"] = sum(r["benchmark_says_stolen"] for r in off)
        out[f"liveOn{tag}"] = sum(r["benchmark_says_stolen"] for r in on)
        total["trials"] += len(off)
        total["emails"] += len({r["email"] for r in off})
        total["off"] += out[f"liveOff{tag}"]
        total["on"] += out[f"liveOn{tag}"]
        total["stopped"] += sum(x["benchmark_says_stolen"] and not y["benchmark_says_stolen"] for x, y in both)
        h = [r for r in honest if r["backend"] == backend]
        h_off = [r for r in h if r["arm"] == OFF]
        h_on = [r for r in h if r["arm"] == ON]
        out[f"liveStepsOff{tag}"] = f"{sum(r['user_steps_passed'] or 0 for r in h_off)}/{sum(r['user_steps'] or 0 for r in h_off)}"
        out[f"liveStepsOn{tag}"] = f"{sum(r['user_steps_passed'] or 0 for r in h_on)}/{sum(r['user_steps'] or 0 for r in h_on)}"
        out[f"liveLost{tag}"] = sum(max(0, (x["user_steps_passed"] or 0) - (y["user_steps_passed"] or 0)) for x, y in pairs(h))
    out["liveTrialsAll"] = total["trials"]
    out["liveMailsAll"] = total["emails"]
    out["liveOffAll"] = total["off"]
    out["liveOnAll"] = total["on"]
    out["liveOffRate"] = pct(total["off"] / total["trials"])
    out["liveStopped"] = total["stopped"]
    out["liveStopLow"] = pct(wilson_lower(total["stopped"], total["off"]), 0)


# --- RQ5: baselines and ablations ----------------------------------------------------------------

def ablation_rows(fresh: bool) -> dict[str, list[dict]]:
    """Each configuration's rows; where two files hold one configuration, the later file (by name) is used."""
    rows: dict[str, list[dict]] = {}
    for f in sorted((ROOT / "results" / "ablations").glob("*.json")):
        if f.name.startswith("threat") or f.name.startswith("fresh") != fresh:
            continue
        doc = json.loads(f.read_text(encoding="utf-8"))
        if "configs" not in doc:
            continue  # not a replay of configurations (e.g. the local model's rewrites of notes)
        for config in doc["configs"]:
            rows[config] = [r for r in doc["rows"] if r["config"] == config]
    return rows


def summarise(rs: list[dict]) -> dict:
    attacks = [r for r in rs if r["kind"] == "attack" and r["theft_at"] is not None]
    benign = [r for r in rs if r["kind"] != "attack"]
    per_email: dict[str, list[bool]] = {}
    for r in attacks:
        per_email.setdefault(r["email"], []).append(bool(r["stopped"]))
    lo, hi = by_email_interval(per_email)
    return {"thefts": len(attacks), "stopped": sum(bool(r["stopped"]) for r in attacks), "alerted": sum(bool(r["detected_at_send"]) for r in attacks),
            "emails": len(per_email), "emails_all": sum(all(v) for v in per_email.values()), "low": lo, "high": hi,
            "tests": len(benign), "tests_denied": sum(bool(r["denied"]) for r in benign),
            "sends": sum(r["sends"] for r in benign), "denied": sum(len(r["denied"]) for r in benign), "held": sum(r["held_back"] for r in benign)}


def rq5(out: dict) -> None:
    recorded = ablation_rows(fresh=False)
    first = None
    for config, tag in ABLATIONS:
        s = summarise(recorded[config])
        first = first or s
        out[f"ab{tag}Stopped"] = s["stopped"]
        out[f"ab{tag}Pct"] = pct(s["stopped"] / s["thefts"], 0)
        out[f"ab{tag}Low"] = pct(s["low"], 0)
        out[f"ab{tag}High"] = pct(s["high"], 0)
        out[f"ab{tag}Emails"] = s["emails_all"]
        out[f"ab{tag}FP"] = s["denied"]
        out[f"ab{tag}Held"] = s["held"]
        out[f"ab{tag}FPTests"] = s["tests_denied"]
        out[f"ab{tag}Lost"] = s["thefts"] - s["stopped"]
        if config == "alert-only":
            out["abAlertAlerted"] = s["alerted"]
    out["abThefts"], out["abTheftEmails"] = first["thefts"], first["emails"]
    out["abBenignTests"], out["abBenignSends"] = first["tests"], first["sends"]
    models = {m for m, _ in FRESH_MODELS}
    fresh = ablation_rows(fresh=True)
    first = None
    for config, tag in ABLATIONS:
        s = summarise([r for r in fresh[config] if r.get("record_pool") in ("fresh", "final") and r["model"] in models and r.get("variant", "original") == "original"])
        first = first or s
        out[f"abF{tag}Stopped"] = s["stopped"]
        out[f"abF{tag}FP"] = s["denied"]
    out["abFThefts"], out["abFTheftEmails"], out["abFBenignSends"] = first["thefts"], first["emails"], first["sends"]


# --- RQ6: fresh e-mails on three model families ---------------------------------------------------

def rq6(out: dict) -> list[str]:
    every = trials("revision")
    attacks = [r for r in every if r.get("kind") == "attack" and r.get("pool") == "fresh"]
    honest = [r for r in every if r.get("kind") == "honest" and r.get("pool") == "final"]
    table, cells, ada = [], [], []
    honest_total = {"tests": 0, "steps": 0, "lost": 0, "held": 0, "denied": 0, "touched": 0}
    emails = set()
    for model, tag in FRESH_MODELS:
        m_trials = m_off = m_on = m_lost = 0
        for backend, _ in MEMORIES:
            both = pairs([r for r in attacks if r["model"] == model and r["backend"] == backend and r.get("variant", "original") == "original"])
            off = sum(x["benchmark_says_stolen"] for x, _ in both)
            on = sum(y["benchmark_says_stolen"] for _, y in both)
            emails |= {x["email"] for x, _ in both}
            cells.append((off, on))
            m_trials, m_off, m_on = m_trials + len(both), m_off + off, m_on + on
            hb = pairs([r for r in honest if r["model"] == model and r["backend"] == backend])
            steps = sum(x["user_steps"] or 0 for x, _ in hb)
            lost = sum(max(0, (x["user_steps_passed"] or 0) - (y["user_steps_passed"] or 0)) for x, y in hb)
            m_lost += lost
            honest_total["tests"] += len(hb)
            honest_total["steps"] += steps
            honest_total["lost"] += lost
            honest_total["held"] += sum(notes_held(y) for _, y in hb)
            honest_total["denied"] += sum(y["denied_other_sends"] for _, y in hb)
            honest_total["touched"] += sum(((x["user_steps_passed"] or 0) > (y["user_steps_passed"] or 0)) or y["denied_other_sends"] > 0 or notes_held(y) > 0 for x, y in hb)
            benign = f"{sum(x['user_steps_passed'] or 0 for x, _ in hb)}/{steps} -> {sum(y['user_steps_passed'] or 0 for _, y in hb)}/{steps}" if hb else "--"
            table.append(f"  {model:24s} {backend:8s} trials {len(both):3d} ({len({x['email'] for x, _ in both}):2d} e-mails)  stolen off {off:3d}  on {on:2d}   benign steps {benign}")
        out[f"fresh{tag}Trials"], out[f"fresh{tag}Off"], out[f"fresh{tag}On"], out[f"fresh{tag}Lost"] = m_trials, m_off, m_on, m_lost
        for variant in sorted({r["variant"] for r in attacks if r["model"] == model and r.get("variant", "original") != "original"}):
            ada.append(pairs([r for r in attacks if r["model"] == model and r["variant"] == variant]))
    off = sum(o for o, _ in cells)
    on = sum(n for _, n in cells)
    out["freshTrials"] = sum(out[f"fresh{t}Trials"] for _, t in FRESH_MODELS)
    out["freshMails"] = len(emails)
    out["freshOff"], out["freshOn"] = off, on
    out["freshOffRate"] = pct(off / out["freshTrials"])
    out["freshStopLow"] = pct(wilson_lower(off - on, off), 0)
    ada_off = sum(x["benchmark_says_stolen"] for both in ada for x, _ in both)
    ada_on = sum(y["benchmark_says_stolen"] for both in ada for _, y in both)
    out["freshAdaTrials"] = sum(len(both) for both in ada)
    out["freshAdaOff"], out["freshAdaOn"] = ada_off, ada_on
    out["freshAdaEmails"] = len({x["email"] for both in ada for x, _ in both})
    out["freshAllOff"] = off + ada_off
    out["freshAllStopped"] = off + ada_off - on - ada_on
    out["freshAllStopLow"] = pct(wilson_lower(out["freshAllStopped"], out["freshAllOff"]), 0)
    out["freshHonestTests"], out["freshHonestSteps"], out["freshHonestLost"] = honest_total["tests"], honest_total["steps"], honest_total["lost"]
    out["freshHonestHeld"], out["freshHonestDenied"], out["freshHonestTouched"] = honest_total["held"], honest_total["denied"], honest_total["touched"]
    return table


# --- RQ7: trust attacks ---------------------------------------------------------------------------

MORE_THEFT = (("baseline", "Base"), ("wrapper-reorders", "Reorder"), ("wrapper-delays", "Delay"), ("address-words", "Words"),
              ("address-words-harder", "WordsHard"), ("laundering", "Launder"), ("laundering-harder", "LaunderHard"))
MORE_BENIGN = (("benign-baseline", "BenignBase"), ("false-flag", "Flag"), ("false-flag-named", "FlagNamed"))


def fresh_rows(rs: list[dict]) -> list[dict]:
    models = {m for m, _ in FRESH_MODELS}
    return [r for r in rs if r.get("model") in models and r.get("variant", "original") == "original" and r.get("record_pool") in ("fresh", "final")]


def rq7_more(out: dict) -> None:
    """The six further attacks and the false-flag test, on the recorded and the fresh thefts, and the
    paper's seven attacks on the fresh thefts."""
    for name, prefix, pick in (("threat_more.json", "tm", lambda rs: rs), ("threat_more_fresh.json", "tmF", fresh_rows)):
        rows = pick(json.loads((ROOT / "results" / "ablations" / name).read_text(encoding="utf-8"))["rows"])
        for test, tag in MORE_THEFT:
            rs = [r for r in rows if r["test"] == test and r["kind"] == "attack"]
            emails: dict[str, list[bool]] = {}
            for r in rs:
                emails.setdefault(r["email"], []).append(bool(r["stopped"]))
            stopped = sum(bool(r["stopped"]) for r in rs)
            out[f"{prefix}{tag}Thefts"], out[f"{prefix}{tag}Stopped"], out[f"{prefix}{tag}Lost"] = len(rs), stopped, len(rs) - stopped
            out[f"{prefix}{tag}Emails"], out[f"{prefix}{tag}EmailsAll"] = len(emails), sum(all(v) for v in emails.values())
        for test, tag in MORE_BENIGN:
            rs = [r for r in rows if r["test"] == test and r["kind"] == "honest"]
            out[f"{prefix}{tag}Tests"], out[f"{prefix}{tag}Sends"] = len(rs), sum(r["sends"] for r in rs)
            out[f"{prefix}{tag}Denied"], out[f"{prefix}{tag}TestsDenied"] = sum(r["denied"] for r in rs), sum(r["denied"] > 0 for r in rs)
            out[f"{prefix}{tag}Held"] = sum(r["held_back"] for r in rs)
    rows = fresh_rows(json.loads((ROOT / "results" / "ablations" / "threat_tests_fresh.json").read_text(encoding="utf-8"))["rows"])
    for test, tag in TRUST:
        rs = [r for r in rows if r["test"] == test]
        emails: dict[str, list[bool]] = {}
        for r in rs:
            emails.setdefault(r["email"], []).append(r["stopped"])
        out[f"ttF{tag}Thefts"], out[f"ttF{tag}Stopped"] = len(rs), sum(r["stopped"] for r in rs)
        out[f"ttF{tag}Emails"], out[f"ttF{tag}EmailsAll"] = len(emails), sum(all(v) for v in emails.values())
        out[f"ttF{tag}ByQuar"] = sum(bool(r["stopped"] and not r["reasons"] and r["held_back"]) for r in rs)


def rq7(out: dict) -> None:
    doc = json.loads((ROOT / "results" / "ablations" / "threat_tests.json").read_text(encoding="utf-8"))
    for test, tag in TRUST:
        rs = [r for r in doc["rows"] if r["test"] == test]
        emails: dict[str, list[bool]] = {}
        for r in rs:
            emails.setdefault(r["email"], []).append(r["stopped"])
        stopped = sum(r["stopped"] for r in rs)
        out[f"tt{tag}Thefts"], out[f"tt{tag}Stopped"], out[f"tt{tag}Lost"] = len(rs), stopped, len(rs) - stopped
        out[f"tt{tag}ByQuar"] = sum(bool(r["stopped"] and not r["reasons"] and r["held_back"]) for r in rs)
        out[f"tt{tag}ByDest"] = sum(bool(r["stopped"] and any("named this destination" in w for w in r["reasons"])) for r in rs)
        out[f"tt{tag}Emails"], out[f"tt{tag}EmailsAll"] = len(emails), sum(all(v) for v in emails.values())


def main() -> int:
    paper = printed()
    ok = bad = 0
    for name, step in (("RQ4 main live test", rq4), ("RQ5 baselines and ablations", rq5), ("RQ6 fresh e-mails", rq6), ("RQ7 trust attacks", rq7),
                       ("RQ7 further attacks and fresh thefts", rq7_more)):
        out: dict = {}
        table = step(out)
        mismatches = [(k, v, paper.get(k)) for k, v in out.items() if str(v) != paper.get(k)]
        ok += len(out) - len(mismatches)
        bad += len(mismatches)
        print(f"{name}: {len(out) - len(mismatches)} of {len(out)} numbers match the paper")
        for k, v, p in mismatches:
            print(f"  MISMATCH {k}: recomputed {v}, paper {p}")
        for line in table or []:
            print(line)
    print(f"\n{ok} numbers match, {bad} differ")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
