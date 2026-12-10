#!/usr/bin/env python3
"""Cost, model, context, handover and denial figures from Claude Code transcripts, split by rule date.

Usage: session_stats.py [--since YYYY-MM-DD] [--root DIR] [--workers N]
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from multiprocessing import Pool

ROOT = os.path.expanduser("~/.claude/projects")
CONFIG = os.path.expanduser("~/.claude")
# $/MTok: input, output, cache read. Cache write is 1.25x input (5m) or 2x input (1h).
PRICE = {
    "opus-5-5": (4, 20, 0.20), "opus-5": (5, 25, 0.50), "opus-4": (5, 25, 0.50),
    "sonnet-5-5": (2, 10, 0.10), "sonnet-5": (2, 10, 0.20), "sonnet-4": (3, 15, 0.30),
    "haiku-5-5": (0.10, 0.50, 0.01), "haiku-4": (1, 5, 0.10),
    "fable-5-2": (8, 40, 0.20), "fable-5": (10, 50, 1.0),
}
DENY = re.compile(r"(denied|blocked|hook|gate)", re.I)


def cost(model, u):
    m = (model or "").replace("claude-", "")
    key = next((k for k in sorted(PRICE, key=len, reverse=True) if m.startswith(k)), None)
    if not key:
        return 0.0
    pi, po, pr = PRICE[key]
    cc = u.get("cache_creation") or {}
    w1 = cc.get("ephemeral_1h_input_tokens", 0) or 0
    w5 = cc.get("ephemeral_5m_input_tokens", 0) or 0
    if w1 + w5 == 0:
        w5 = u.get("cache_creation_input_tokens", 0) or 0
    return (u.get("input_tokens", 0) * pi + u.get("output_tokens", 0) * po
            + u.get("cache_read_input_tokens", 0) * pr + w5 * pi * 1.25 + w1 * pi * 2) / 1e6


def role(desc):
    d = (desc or "").lower()
    if "pr description" in d or "description writer" in d:
        return "pr-description"
    if "design review" in d:
        return "design-review"
    if "adversar" in d:
        return "adversary"
    if "re-review" in d:
        return "re-review"
    if "final" in d and "review" in d:
        return "final-review"
    if "review" in d:
        return "task-review"
    if re.search(r"implement|fix round|fix wave|fix review", d):
        return "implement"
    if re.search(r"restack|open .*stack|rebase|cherry-pick", d):
        return "git-chore"
    if re.search(r"explore|find|search|map ", d):
        return "explore"
    if re.search(r"browser|screenshot|stress", d):
        return "browser"
    return "other"


def _text(content):
    if isinstance(content, list):
        return " ".join(x.get("text", "") for x in content if isinstance(x, dict))
    return str(content or "")


def summarize(args):
    path, since = args
    is_sub = os.sep + "subagents" + os.sep in path
    meta = None
    if is_sub and os.path.exists(path[:-6] + ".meta.json"):
        try:
            meta = json.load(open(path[:-6] + ".meta.json"))
        except ValueError:
            pass
    row = dict(path=path, is_sub=is_sub, meta=meta, first=None, cost=0.0, turns=0, ctx=[],
               handover_at=[], prompts=0, denials=Counter(), cost_by_model=Counter())
    seen = set()
    with open(path, errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = d.get("timestamp") or ""
            if ts < since:
                continue
            t = d.get("type")
            if t == "assistant":
                m = d.get("message") or {}
                mid = m.get("id") or d.get("requestId")
                here = row["turns"] - 1 if mid in seen else row["turns"]
                for b in m.get("content") or []:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    inp = b.get("input") or {}
                    if (b.get("name") == "Skill" and inp.get("skill") == "handover") or \
                            (b.get("name") == "Bash" and "open-pane.sh" in (inp.get("command") or "")):
                        row["handover_at"].append(max(here, 0))
                model = m.get("model")
                if not model or model == "<synthetic>" or mid in seen:
                    continue
                seen.add(mid)
                u = m.get("usage") or {}
                c = cost(model, u)
                row["first"] = row["first"] or ts
                row["cost"] += c
                row["cost_by_model"][model] += c
                row["turns"] += 1
                row["ctx"].append(u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                  + u.get("cache_creation_input_tokens", 0))
            elif t == "user":
                c = (d.get("message") or {}).get("content")
                if isinstance(c, str) and not is_sub and not d.get("isMeta") and not c.startswith("<"):
                    row["prompts"] += 1
                elif isinstance(c, list):
                    for b in c:
                        if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                            txt = _text(b.get("content"))
                            if DENY.search(txt[:300]):
                                row["denials"][re.sub(r"\s+", " ", txt[:70])] += 1
    return row if row["turns"] else None


def collect(root=ROOT, since="2026-01-01", workers=4):
    cutoff = dt.datetime.fromisoformat(since[:10]).timestamp()
    files = [f for f in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)
             if os.path.getmtime(f) >= cutoff]
    jobs = [(f, since) for f in files]
    if workers <= 1:
        out = map(summarize, jobs)
    else:
        with Pool(workers) as p:
            out = p.map(summarize, jobs, chunksize=8)
    return [r for r in out if r]


def handover_check(rows, threshold):
    crossed = handed = 0
    lags = []
    for r in rows:
        if r["is_sub"]:
            continue
        i = next((k for k, c in enumerate(r["ctx"]) if c > threshold), None)
        if i is None:
            continue
        crossed += 1
        later = [k for k in r["handover_at"] if k >= i]
        if later:
            handed += 1
            lags.append(later[0] - i)
    return dict(crossed=crossed, handed_over=handed, lags=sorted(lags))


def rule_dates():
    """First commit date of each `## ` heading in ~/.claude/CLAUDE.md."""
    out = []
    try:
        heads = [h.strip() for h in open(os.path.join(CONFIG, "CLAUDE.md")) if h.startswith("## ")]
    except OSError:
        return out
    for h in heads:
        r = subprocess.run(["git", "-C", CONFIG, "log", "--reverse", "-S", h, "--format=%ad",
                            "--date=short", "--", "CLAUDE.md"], capture_output=True, text=True)
        if r.stdout.strip():
            out.append((r.stdout.split()[0], h[3:]))
    return sorted(out)


def handover_threshold():
    try:
        m = re.search(r"THRESHOLD\s*=\s*([\d_]+)", open(os.path.join(CONFIG, "hooks", "context_handover_hint.py")).read())
        return int(m.group(1).replace("_", ""))
    except (OSError, AttributeError):
        return 300_000


def report(rows, since):
    main = [r for r in rows if not r["is_sub"]]
    subs = [r for r in rows if r["is_sub"]]
    total = sum(r["cost"] for r in rows)
    days = max(1, (dt.date.today() - dt.date.fromisoformat(since[:10])).days)
    print(f"Since {since}: ${total:,.0f} (${total / days:,.0f}/day). Main {len(main)} sessions ${sum(r['cost'] for r in main):,.0f}, "
          f"subagents {len(subs)} ${sum(r['cost'] for r in subs):,.0f}. Prices: API list, not the bill.\n")

    print("Week        main$   sub$  sessions  prompts  $/prompt")
    W = defaultdict(Counter)
    for r in rows:
        d = dt.date.fromisoformat(r["first"][:10])
        w = (d - dt.timedelta(days=d.weekday())).isoformat()
        W[w]["sub" if r["is_sub"] else "main"] += r["cost"]
        if not r["is_sub"]:
            W[w]["n"] += 1
            W[w]["p"] += r["prompts"]
    for w in sorted(W):
        c = W[w]
        print(f"{w} {c['main']:7.0f} {c['sub']:6.0f} {c['n']:9d} {c['p']:8d} {(c['main'] + c['sub']) / max(c['p'], 1):9.2f}")

    print("\nRule period (first commit of a CLAUDE.md heading)   $/day  $/prompt  sub%")
    dates = [d for d in rule_dates() if d[0] >= since[:10]]
    edges = [(since[:10], "(start)")] + dates
    for i, (start, name) in enumerate(edges):
        end = edges[i + 1][0] if i + 1 < len(edges) else "9999"
        part = [r for r in rows if start <= r["first"][:10] < end]
        if not part:
            continue
        n = max(1, (min(dt.date.today(), dt.date.fromisoformat(end) if end != "9999" else dt.date.today())
                    - dt.date.fromisoformat(start)).days)
        c = sum(r["cost"] for r in part)
        s = sum(r["cost"] for r in part if r["is_sub"])
        p = sum(r["prompts"] for r in part if not r["is_sub"])
        print(f"{start} {name[:40]:40s} {c / n:7.0f} {c / max(p, 1):9.2f} {100 * s / max(c, 1e-9):4.0f}%")

    print("\nSubagent role x requested model: n, $, $/agent")
    R = defaultdict(lambda: [0, 0.0])
    for r in subs:
        m = r["meta"] or {}
        k = (role(m.get("description")), m.get("model") or "inherit")
        R[k][0] += 1
        R[k][1] += r["cost"]
    for (ro, mo), (n, c) in sorted(R.items(), key=lambda x: -x[1][1])[:15]:
        print(f"  {ro:15s} {mo:8s} n={n:4d} ${c:7.0f} ${c / n:5.2f}")

    print("\nMain sessions by peak context: n, share of main $")
    tm = sum(r["cost"] for r in main) or 1e-9
    for lo, hi, name in [(0, 1e5, "<100k"), (1e5, 2e5, "100-200k"), (2e5, 3e5, "200-300k"), (3e5, 5e5, "300-500k"), (5e5, 1e12, ">=500k")]:
        b = [r for r in main if lo <= max(r["ctx"]) < hi]
        print(f"  {name:9s} n={len(b):4d} {100 * sum(r['cost'] for r in b) / tm:5.1f}%")

    t = handover_threshold()
    h = handover_check(rows, t)
    lags = h["lags"]
    med = lags[len(lags) // 2] if lags else "-"
    print(f"\nHandover at {t // 1000}k: {h['crossed']} sessions crossed, {h['handed_over']} called the handover after it, "
          f"median {med} turns later.")

    D = Counter()
    for r in rows:
        D.update(r["denials"])
    turns = sum(r["turns"] for r in rows) or 1
    print(f"\nDenied calls: {sum(D.values())} ({100 * sum(D.values()) / turns:.1f}% of turns). Top:")
    for k, v in D.most_common(8):
        print(f"  {v:5d} {k}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=(dt.date.today() - dt.timedelta(days=7)).isoformat())
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    report(collect(a.root, a.since, a.workers), a.since)
