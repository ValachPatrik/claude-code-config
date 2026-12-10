"""Mine transcripts since a date: time split (model vs tool) and repeated tool-call chains."""
import glob, json, os, re, sys
from collections import Counter, defaultdict
from datetime import datetime

SINCE = sys.argv[1] if len(sys.argv) > 1 else "2026-11-01"
ROOT = os.path.expanduser("~/.claude/projects")
files = [f for f in glob.glob(f"{ROOT}/**/*.jsonl", recursive=True) if os.path.getmtime(f) >= datetime.fromisoformat(SINCE).timestamp()]


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def norm_bash(cmd):
    line = cmd.strip().splitlines()[0] if cmd.strip() else ""
    line = re.sub(r"^(cd \S+ *(&&|;) *)+", "", line)
    line = re.sub(r"^(\w+=\S+ +)+", "", line)
    toks = line.split()
    if not toks:
        return "bash:?"
    t0 = os.path.basename(toks[0])
    if t0 in ("git", "gh", "pnpm", "uv", "npm", "docker", "yarn", "cargo", "go", "pip", "make", "mvn", "gradle", "dotnet") and len(toks) > 1:
        sub = toks[1]
        if t0 == "git" and sub == "-C" and len(toks) > 3:
            sub = toks[3]
        if t0 == "gh" and len(toks) > 2:
            sub = f"{toks[1]} {toks[2]}"
        return f"{t0} {sub}"
    if t0 in ("python3", "python") and len(toks) > 1:
        return f"python {os.path.basename(toks[1])}"
    return t0


def name_of(tu):
    n = tu.get("name", "")
    inp = tu.get("input", {}) or {}
    if n == "Bash":
        return norm_bash(inp.get("command", ""))
    if n == "Skill":
        return f"Skill:{inp.get('skill','')}"
    if n.startswith("mcp__claude-in-chrome__"):
        return "chrome:" + n.split("__")[-1]
    if n.startswith("mcp__"):
        return n.split("__", 2)[-1]
    return n


seqs = []  # per file list of call names
tool_time = defaultdict(float)
tool_n = Counter()
model_time = 0.0
tool_total = 0.0
turns = 0
for f in files:
    pending = {}
    last_result_ts = None
    seq = []
    try:
        fh = open(f)
    except OSError:
        continue
    for raw in fh:
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        t = r.get("timestamp")
        if not t or t < SINCE:
            continue
        msg = r.get("message") or {}
        content = msg.get("content")
        if not isinstance(content, list):
            if r.get("type") == "user":
                last_result_ts = None
            continue
        if r.get("type") == "assistant":
            uses = [c for c in content if c.get("type") == "tool_use"]
            if last_result_ts is not None and uses:
                gap = ts(t) - last_result_ts
                if 0 < gap < 600:
                    model_time += gap
                    turns += 1
                last_result_ts = None
            for u in uses:
                nm = name_of(u)
                pending[u["id"]] = (nm, ts(t))
                seq.append(nm)
        elif r.get("type") == "user":
            for c in content:
                if c.get("type") == "tool_result" and c.get("tool_use_id") in pending:
                    nm, t0 = pending.pop(c["tool_use_id"])
                    d = ts(t) - t0
                    if 0 <= d < 3600:
                        key = nm.split(":")[0] if nm.startswith("chrome:") else nm
                        tool_time[key] += d
                        tool_n[key] += 1
                        tool_total += d
                    last_result_ts = ts(t)
    seqs.append(seq)

print(f"files={len(files)} calls={sum(tool_n.values())} model-gap turns={turns}")
print(f"model time between result and next call: {model_time/3600:.0f} h ({model_time/max(turns,1):.1f} s per turn)")
print(f"tool time: {tool_total/3600:.0f} h")
print("\nTool time by call kind (top 25): hours, n, s/call")
for k, v in sorted(tool_time.items(), key=lambda x: -x[1])[:25]:
    print(f"  {k:40s} {v/3600:6.1f}h n={tool_n[k]:6d} {v/tool_n[k]:6.1f}s")

print("\nMost frequent call kinds (top 30)")
allc = Counter(x for s in seqs for x in s)
for k, v in allc.most_common(30):
    print(f"  {v:6d} {k}")

for n in (2, 3, 4):
    grams = Counter()
    for s in seqs:
        for i in range(len(s) - n + 1):
            g = tuple(s[i : i + n])
            if len(set(g)) == 1 and g[0] in ("Read", "Edit", "Grep", "Glob"):
                continue
            grams[g] += 1
    print(f"\nTop {n}-call chains")
    for g, v in grams.most_common(25):
        print(f"  {v:6d} " + " -> ".join(g))
