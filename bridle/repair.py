"""Supervised self-repair: "fix that" turns the last bad answer into a regression scenario and a proposed code change.

A coding agent CLI works in a throwaway git worktree; the selftest must pass there; then the owner is asked. Nothing
reaches the live checkout without the reply "apply fix <id>" (fast-forward only, clean checkout only)."""
import json, re, subprocess, sys, tempfile, threading, time
from pathlib import Path
from bridle import config, store
from bridle.assistant import route

REPO = Path(__file__).resolve().parents[1]
GIT_ID = ["-c", "user.name=Bridle repair", "-c", "user.email=bridle@example.com"]

PROMPT = """Bridle gave a bad answer.
The user asked: {ask}
Bridle replied: {bad}
What it should have done: {expected}

Fix the root cause in bridle/ (not just this one sentence). Add a check to bridle/selftest.py that fails before your
fix and passes after. Keep it Python stdlib-only. Do not touch anything outside this checkout."""

def git(*a, cwd=REPO, timeout=60):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, timeout=timeout)

def start_fix(rt, expected, repo=None, wait=False):
    """Record the scenario, then repair in the background. Returns the owner-facing reply."""
    repo = Path(repo or REPO)
    if not (repo / ".git").exists(): return "I can only repair myself when installed from a git clone (git clone, then pip install -e .)."
    last = next((t for t in store.traces(10) if t["route"] not in ("fix_that", "apply_fix", "discard_fix")), None)
    if not last: return "There's nothing earlier in this conversation to fix."
    rid = str(int(time.time()))
    d = config.HOME / "scenarios"; d.mkdir(parents=True, exist_ok=True)
    (d / f"{rid}.json").write_text(json.dumps({"turns": [last["ask"]], "bad_reply": last["reply"], "expected": expected}, indent=1))
    t = threading.Thread(target=repair, args=(rt, rid, last, expected, repo), daemon=True)
    t.start()
    if wait: t.join()
    return f"Saved that as a test case and started a fix (id {rid}). I'll tell you when it's ready; nothing changes until you say \"apply fix {rid}\"."

def repair(rt, rid, last, expected, repo):
    r = rt.cfg.get("repair", {})
    agent, timeout = r.get("agent", ["claude", "-p"]), r.get("timeout", 900)
    wt, branch = tempfile.mkdtemp(prefix="bridle-repair-"), f"repair-{rid}"
    try:
        base = git("rev-parse", "HEAD", cwd=repo).stdout
        if (g := git("worktree", "add", wt, "-b", branch, cwd=repo)).returncode: return rt.notify(f"Fix {rid}: couldn't set up a workspace: {g.stderr.strip()[:200]}")
        prompt = PROMPT.format(ask=last["ask"], bad=last["reply"], expected=expected or "(not said: use your judgment)")
        try: subprocess.run([*agent, prompt], cwd=wt, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e: return fail(rt, rid, repo, wt, branch, f"the coding agent didn't finish ({type(e).__name__})")
        git("add", "-A", cwd=wt); git(*GIT_ID, "commit", "-m", f"repair {rid}: {(expected or last['ask'])[:60]}", cwd=wt)
        stat = git("diff", "--stat", base.strip(), cwd=wt).stdout.strip()   # everything since the base: the agent may have committed on its own
        if git("rev-parse", branch, cwd=repo).stdout == base: return fail(rt, rid, repo, wt, branch, "the agent changed nothing")
        try: t = subprocess.run([sys.executable, "-m", "bridle.selftest"], cwd=wt, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired: return fail(rt, rid, repo, wt, branch, "the selftest timed out")
        if t.returncode: return fail(rt, rid, repo, wt, branch, "the selftest failed with the change")
        store.put(f"repair:{rid}", {"wt": wt, "branch": branch, "repo": str(repo), "base": base.strip()})
        rt.notify(f"Fix {rid} is ready, selftest passes:\n{stat[-600:]}\nReply \"show fix {rid}\" for the whole change, then \"apply fix {rid}\" or \"discard fix {rid}\".")
    except Exception as e:
        fail(rt, rid, repo, wt, branch, f"{type(e).__name__}: {e}")

def fail(rt, rid, repo, wt, branch, why):
    cleanup(repo, wt, branch); rt.notify(f"Fix {rid} didn't work out: {why}. The test case is saved in {config.HOME / 'scenarios'}.")

def cleanup(repo, wt, branch):
    git("worktree", "remove", "--force", wt, cwd=repo); git("branch", "-D", branch, cwd=repo)

@route(r"^\s*fix that(?:\s*:\s*(.+?))?\s*$")
def fix_that(rt, conv, m, text): return start_fix(rt, m.group(1) or "")

@route(r"^\s*apply fix (\d+)\s*$")
def apply_fix(rt, conv, m, text):
    p = store.get(f"repair:{m.group(1)}")
    if not p: return f"No pending fix {m.group(1)}."
    repo = Path(p["repo"])
    if git("status", "--porcelain", cwd=repo).stdout.strip(): return "The checkout has uncommitted changes, so I won't touch it. Commit or stash them and ask again."
    g = git("merge", "--ff-only", p["branch"], cwd=repo)
    if g.returncode: return f"Couldn't fast-forward (the checkout moved on): {g.stderr.strip()[:200]}. The fix stays pending."
    cleanup(repo, p["wt"], p["branch"]); store.put(f"repair:{m.group(1)}", None)
    return "Applied. Run `bridle restart` to load it."

@route(r"^\s*show fix (\d+)\s*$")
def show_fix(rt, conv, m, text):
    """The full diff, so a yes to "apply fix" is a yes to code he could read, not to a file list."""
    p = store.get(f"repair:{m.group(1)}")
    if not p: return f"No pending fix {m.group(1)}."
    d = git("diff", p.get("base") or "HEAD", p["branch"], cwd=Path(p["repo"])).stdout
    return d if len(d) <= 8000 else d[:8000] + f"\n... ({len(d) - 8000} more characters: see branch {p['branch']})"

@route(r"^\s*discard fix (\d+)\s*$")
def discard_fix(rt, conv, m, text):
    p = store.get(f"repair:{m.group(1)}")
    if not p: return f"No pending fix {m.group(1)}."
    cleanup(Path(p["repo"]), p["wt"], p["branch"]); store.put(f"repair:{m.group(1)}", None)
    return "Discarded."

def selftest():
    import os, shutil, stat
    from types import SimpleNamespace
    config.HOME = Path(tempfile.mkdtemp())
    repo = Path(tempfile.mkdtemp()); (repo / "bridle").mkdir()
    (repo / "bridle" / "__init__.py").write_text(""); (repo / "bridle" / "selftest.py").write_text("print('ok')\n")
    (repo / "bridle" / "x.py").write_text("V = 1\n")
    for c in (["init", "-q"], ["add", "-A"], [*GIT_ID, "commit", "-qm", "base"]): assert git(*c, cwd=repo).returncode == 0
    fake = repo.parent / "fake-agent.sh"   # the "coding agent": edits a file in its cwd
    fake.write_text("#!/bin/sh\necho 'V = 2' > bridle/x.py\n"); fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    sent = []
    rt = SimpleNamespace(cfg={"repair": {"agent": [str(fake)], "timeout": 30}}, notify=sent.append)
    store.trace("t", "me", "text maya hi", "agent", "Sent!", [])
    store.trace("t", "me", "fix that: it should ask first", "fix_that", "x", [])
    out = start_fix(rt, "it should ask first", repo=repo, wait=True)
    assert "started a fix" in out, out
    sc = json.loads(next((config.HOME / "scenarios").glob("*.json")).read_text())
    assert sc["turns"] == ["text maya hi"] and sc["bad_reply"] == "Sent!" and sc["expected"] == "it should ask first", sc
    assert len(sent) == 1 and "ready" in sent[0], sent
    rid = re.search(r"Fix (\d+)", sent[0]).group(1)
    assert (repo / "bridle" / "x.py").read_text() == "V = 1\n"   # nothing applied without the owner's word
    (repo / "dirty").write_text("x")
    assert "uncommitted" in apply_fix(rt, None, re.search(r"(\d+)", rid), "")
    os.remove(repo / "dirty")
    assert "show fix" in sent[0] and "+V = 2" in show_fix(rt, None, re.search(r"(\d+)", rid), "")
    assert "Applied" in apply_fix(rt, None, re.search(r"(\d+)", rid), "") and (repo / "bridle" / "x.py").read_text() == "V = 2\n"
    # a failing selftest is never offered; discard cleans up
    (repo / "bridle" / "selftest.py").write_text("raise SystemExit(1)\n"); git("add", "-A", cwd=repo); git(*GIT_ID, "commit", "-qm", "break", cwd=repo)
    fake.write_text("#!/bin/sh\necho 'V = 9' > bridle/x.py\n"); sent.clear(); time.sleep(1.1)
    start_fix(rt, "", repo=repo, wait=True)
    assert "selftest failed" in sent[0] and "repair-" not in git("branch", cwd=repo).stdout, sent
    (repo / "bridle" / "selftest.py").write_text("print('ok')\n"); git("add", "-A", cwd=repo); git(*GIT_ID, "commit", "-qm", "fix", cwd=repo)
    fake.write_text("#!/bin/sh\necho 'V = 3' > bridle/x.py\n"); sent.clear(); time.sleep(1.1)   # new id
    start_fix(rt, "", repo=repo, wait=True); rid = re.search(r"Fix (\d+)", sent[0]).group(1)
    assert discard_fix(rt, None, re.search(r"(\d+)", rid), "") == "Discarded." and f"repair-{rid}" not in git("branch", cwd=repo).stdout
    # an agent that commits on its own: the owner is shown every file it changed, not just the last commit
    fake.write_text("#!/bin/sh\necho x > bridle/other.py && git add -A && git commit -qm a && echo 'V = 4' > bridle/x.py && git commit -qam b\n")
    sent.clear(); time.sleep(1.1); start_fix(rt, "", repo=repo, wait=True)
    assert "other.py" in sent[0] and "x.py" in sent[0], sent
    discard_fix(rt, None, re.search(r"(\d+)", re.search(r"Fix (\d+)", sent[0]).group(1)), "")
    assert "git clone" in start_fix(rt, "", repo=tempfile.mkdtemp())
    shutil.rmtree(repo, ignore_errors=True)
