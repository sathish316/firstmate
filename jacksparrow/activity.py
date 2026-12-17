"""Firstmate activity for the app's views: live from the home, or sample data.

Live data comes only from firstmate's read-only surfaces: the canonical fleet
snapshot (bin/fm-fleet-snapshot.sh --json), each task's status log, the
captain outbox and inbox replies, and bin/fm-peek.sh for a worker's terminal.
Nothing here writes to firstmate or to a project.

Sample data is a made-up fleet for demos and for trying the views without a
running first mate; the app's Settings switch between the two.

Every view reads one normalized model:
  tasks      id, title, project, stage, agent, status, pr, updated
  log        at, project, task, kind, text
  decisions  id, title, project, question, context{pr, checks, risk, size, excerpt}
  prs        number, url, title, project, checks, review, age_hours, additions, deletions
  workers    id, task, project, agent, state
  projects   name, in_flight, queued, review, decisions, last_landed, delivery
  usage      crew[{agent, model, spend, quota_pct}], voice[{provider, minutes, cost}], note
"""

import datetime as dt
import json
import os
import re
import subprocess

from .config import BIN_DIR

STAGES = ("queued", "working", "checking", "review", "blocked", "landed")


def _iso(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago(minutes):
    return _iso(dt.datetime.utcnow() - dt.timedelta(minutes=minutes))


# ------------------------------------------------------------------ live

class Activity:
    def __init__(self, home, bridge):
        self.home = home
        self.bridge = bridge

    def _snapshot(self):
        done = subprocess.run(
            ["bash", os.path.join(BIN_DIR, "fm-fleet-snapshot.sh"), "--json"],
            env=dict(os.environ, FM_HOME=self.home), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=30, check=False)
        if done.returncode != 0 or not done.stdout.strip():
            raise RuntimeError("fleet snapshot failed: {}".format((done.stderr or "")[-300:]))
        return json.loads(done.stdout)

    def live(self):
        snap = self._snapshot()
        records = (snap.get("backlog") or {}).get("records") or []
        by_id = {r.get("id"): r for r in records}
        tasks, prs, workers, log = [], [], [], []
        for task in snap.get("tasks") or []:
            rec = by_id.get(task.get("id"), {})
            status_log = ((task.get("paths") or {}).get("status_log") or {})
            last = status_log.get("last_event") or {}
            pr_url = (task.get("pr") or {}).get("url") or rec.get("pr_url")
            stage = _stage(rec.get("state"), last.get("state"), pr_url, task.get("hints") or {})
            project = task.get("project") or rec.get("repo") or ""
            updated = _mtime(status_log.get("path"))
            tasks.append({"id": task["id"], "title": rec.get("title") or task["id"], "project": project,
                          "stage": stage, "agent": task.get("harness") or "", "status": last.get("note") or "",
                          "pr": pr_url, "updated": updated})
            if pr_url:
                prs.append({"number": _pr_number(pr_url), "url": pr_url, "title": rec.get("title") or task["id"],
                            "project": project, "checks": "unknown", "review": "unknown",
                            "age_hours": None, "additions": None, "deletions": None})
            workers.append({"id": task["id"], "task": rec.get("title") or task["id"], "project": project,
                            "agent": task.get("harness") or "",
                            "state": ((task.get("current_state") or {}).get("state")) or "unknown"})
            log.extend(_status_lines(status_log.get("path"), project, task["id"], updated))
        listed = {t["id"] for t in tasks}
        decisions = []
        for rec in records:
            if rec.get("state") == "done" or rec.get("checked"):
                continue
            held = rec.get("hold_kind") == "captain" or rec.get("kind") == "captain"
            if held:
                decisions.append({"id": rec["id"], "title": rec.get("title") or rec["id"], "project": rec.get("repo") or "",
                                  "question": rec.get("hold_reason") or rec.get("title") or "",
                                  "context": {"pr": rec.get("pr_url"), "excerpt": rec.get("body_excerpt")}})
            elif rec.get("id") not in listed:
                tasks.append({"id": rec["id"], "title": rec.get("title") or rec["id"], "project": rec.get("repo") or "",
                              "stage": "queued" if rec.get("state") != "in_flight" else "working",
                              "agent": "", "status": "", "pr": rec.get("pr_url"), "updated": None})
        log.extend(self._news())
        log.sort(key=lambda e: e.get("at") or "", reverse=True)
        return {"source": "live", "generated": _iso(dt.datetime.utcnow()), "tasks": tasks,
                "log": log[:200], "decisions": decisions, "prs": prs, "workers": workers,
                "projects": _projects(self.bridge.projects(), tasks, decisions),
                "usage": {"crew": [], "voice": [], "note": "Usage is not tracked from live records yet; "
                          "switch on sample data in Settings to preview this view."}}

    def _news(self):
        out = []
        outbox = self.bridge.outbox
        try:
            names = sorted(n for n in os.listdir(outbox) if n.endswith(".json"))[-50:]
        except OSError:
            names = []
        for name in names:
            try:
                with open(os.path.join(outbox, name), encoding="utf-8") as handle:
                    rec = json.load(handle)
            except (OSError, ValueError):
                continue
            out.append({"at": rec.get("at"), "project": "", "task": "", "text": rec.get("text", ""),
                        "kind": "decision" if rec.get("priority") == "decision" else "note"})
        return out

    def peek(self, task_id, lines=60):
        """A worker's terminal tail, read-only, through firstmate's own fm-peek.sh."""
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", task_id or ""):
            raise ValueError("bad task id")
        done = subprocess.run(["bash", os.path.join(BIN_DIR, "fm-peek.sh"), task_id, str(lines)],
                              env=dict(os.environ, FM_HOME=self.home), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=20, check=False)
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout or "peek failed").strip()[-300:])
        return done.stdout.splitlines()[-lines:]


def _stage(backlog_state, last_state, pr_url, hints):
    if backlog_state == "done":
        return "landed"
    if hints.get("pending_decision") or hints.get("blocked_event") or last_state in ("blocked", "needs-decision"):
        return "blocked"
    if last_state in ("validating", "checking"):
        return "checking"
    if pr_url and last_state in ("done", "pr-ready", None, ""):
        return "review"
    if backlog_state == "queued":
        return "queued"
    return "working"


def _pr_number(url):
    match = re.search(r"/(?:pull|merge_requests)/(\d+)", url or "")
    return int(match.group(1)) if match else None


def _mtime(path):
    try:
        return _iso(dt.datetime.utcfromtimestamp(os.path.getmtime(path)))
    except (OSError, TypeError):
        return None


def _status_lines(path, project, task_id, last_at):
    try:
        with open(path, encoding="utf-8") as handle:
            lines = [l.strip() for l in handle.read().splitlines() if l.strip()][-15:]
    except (OSError, TypeError):
        return []
    out = []
    for i, line in enumerate(lines):
        verb, _, note = line.partition(":")
        out.append({"at": last_at if i == len(lines) - 1 else None, "project": project, "task": task_id,
                    "kind": verb.strip().lower()[:20], "text": note.strip() or line})
    return out


def _projects(names, tasks, decisions):
    rows = {n: {"name": n, "in_flight": 0, "queued": 0, "review": 0, "decisions": 0,
                "last_landed": None, "delivery": None} for n in names}
    for t in tasks:
        row = rows.setdefault(t["project"] or "(none)", {"name": t["project"] or "(none)", "in_flight": 0,
                                                       "queued": 0, "review": 0, "decisions": 0,
                                                       "last_landed": None, "delivery": None})
        if t["stage"] == "queued":
            row["queued"] += 1
        elif t["stage"] == "review":
            row["review"] += 1
        elif t["stage"] != "landed":
            row["in_flight"] += 1
    for d in decisions:
        if d["project"] in rows:
            rows[d["project"]]["decisions"] += 1
    return list(rows.values())


# ------------------------------------------------------------------ sample

def sample():
    """A made-up fleet across four projects, for demos and trying the views."""
    tasks = [
        {"id": "web-login-fix", "title": "Fix the flaky login test", "project": "web", "stage": "review", "agent": "claude", "status": "PR ready, checks green", "pr": "https://github.com/example/web/pull/42", "updated": _ago(4)},
        {"id": "api-dark-mode", "title": "Dark mode for the dashboard", "project": "api", "stage": "working", "agent": "codex", "status": "theme tokens in, settings toggle next", "pr": None, "updated": _ago(2)},
        {"id": "api-rate-limit", "title": "Rate limiting for the public API", "project": "api", "stage": "checking", "agent": "claude", "status": "running the full test suite", "pr": "https://github.com/example/api/pull/43", "updated": _ago(1)},
        {"id": "mobile-push", "title": "Push notifications on Android", "project": "mobile", "stage": "blocked", "agent": "pi", "status": "needs a Firebase credential", "pr": None, "updated": _ago(22)},
        {"id": "docs-quickstart", "title": "Rewrite the quickstart", "project": "docs", "stage": "queued", "agent": "", "status": "", "pr": None, "updated": None},
        {"id": "web-a11y", "title": "Fix colour contrast on the pricing page", "project": "web", "stage": "queued", "agent": "", "status": "", "pr": None, "updated": None},
        {"id": "api-n-plus-one", "title": "Remove the N+1 query on orders", "project": "api", "stage": "landed", "agent": "grok", "status": "merged", "pr": "https://github.com/example/api/pull/39", "updated": _ago(95)},
        {"id": "web-cache-bust", "title": "Cache-busting for static assets", "project": "web", "stage": "landed", "agent": "claude", "status": "merged", "pr": "https://github.com/example/web/pull/40", "updated": _ago(180)},
    ]
    log = [
        (1, "api", "api-rate-limit", "checking", "Running the full test suite on the rate limiter."),
        (2, "api", "api-dark-mode", "progress", "Theme tokens are in; starting on the settings toggle."),
        (4, "web", "web-login-fix", "green", "Pull request 42 is green: 38 lines changed, low risk."),
        (9, "web", "web-login-fix", "pr", "Opened pull request 42 for the flaky login test."),
        (16, "web", "web-login-fix", "progress", "Found a race in the session cache; patching it with a lock."),
        (22, "mobile", "mobile-push", "blocked", "Blocked: push notifications need a Firebase server key."),
        (31, "api", "api-rate-limit", "start", "Started rate limiting for the public API."),
        (40, "web", "web-login-fix", "start", "Started on the flaky login test."),
        (95, "api", "api-n-plus-one", "merged", "Merged pull request 39: the orders page loads 4x faster."),
        (180, "web", "web-cache-bust", "merged", "Merged pull request 40: static assets are cache-busted."),
    ]
    decisions = [
        {"id": "web-merge-42", "title": "Merge pull request 42?", "project": "web",
         "question": "Merge the flaky login fix? Checks are green and risk is low.",
         "context": {"pr": "https://github.com/example/web/pull/42", "checks": "passing", "risk": "low", "size": "+31 / -7",
                     "excerpt": "The login test failed one run in twenty because two requests raced on the session cache. A lock around the cache refresh fixes it; the test now passes 500 runs in a row."}},
        {"id": "mobile-push-key", "title": "Firebase key for push notifications", "project": "mobile",
         "question": "Provide a Firebase server key, or should the worker stub push for now?",
         "context": {"pr": None, "checks": None, "risk": "medium", "size": None,
                     "excerpt": "Android push needs a Firebase server key in the project's secrets. Without it, the worker can ship the UI behind a flag and leave delivery disabled."}},
    ]
    prs = [
        {"number": 43, "url": "https://github.com/example/api/pull/43", "title": "Rate limiting for the public API", "project": "api", "checks": "pending", "review": "waiting", "age_hours": 0.5, "additions": 212, "deletions": 18},
        {"number": 42, "url": "https://github.com/example/web/pull/42", "title": "Fix the flaky login test", "project": "web", "checks": "passing", "review": "waiting", "age_hours": 0.2, "additions": 31, "deletions": 7},
        {"number": 37, "url": "https://github.com/example/docs/pull/37", "title": "Typos in the API reference", "project": "docs", "checks": "failing", "review": "changes", "age_hours": 52, "additions": 9, "deletions": 9},
    ]
    workers = [
        {"id": "api-dark-mode", "task": "Dark mode for the dashboard", "project": "api", "agent": "codex", "state": "busy"},
        {"id": "api-rate-limit", "task": "Rate limiting for the public API", "project": "api", "agent": "claude", "state": "busy"},
        {"id": "mobile-push", "task": "Push notifications on Android", "project": "mobile", "agent": "pi", "state": "waiting"},
    ]
    projects = [
        {"name": "web", "in_flight": 0, "queued": 1, "review": 1, "decisions": 1, "last_landed": _ago(180), "delivery": "no-mistakes"},
        {"name": "api", "in_flight": 2, "queued": 0, "review": 0, "decisions": 0, "last_landed": _ago(95), "delivery": "direct-PR"},
        {"name": "mobile", "in_flight": 1, "queued": 0, "review": 0, "decisions": 1, "last_landed": None, "delivery": "no-mistakes"},
        {"name": "docs", "in_flight": 0, "queued": 1, "review": 0, "decisions": 0, "last_landed": _ago(1440), "delivery": "local-only"},
    ]
    usage = {
        "crew": [
            {"agent": "claude", "model": "Opus 5.5", "spend": 4.10, "quota_pct": 38},
            {"agent": "codex", "model": "GPT-6", "spend": 2.25, "quota_pct": 21},
            {"agent": "pi", "model": "Sonnet 5.5", "spend": 0.90, "quota_pct": 9},
            {"agent": "grok", "model": "Grok 5", "spend": 0.40, "quota_pct": 6},
        ],
        "voice": [
            {"provider": "Claude Haiku (front desk)", "minutes": None, "cost": 0.06},
            {"provider": "Deepgram Flux", "minutes": 18, "cost": 0.12},
            {"provider": "ElevenLabs", "minutes": 9, "cost": 0.31},
            {"provider": "GPT-Live", "minutes": 0, "cost": 0.0},
        ],
        "note": "Sample figures for today.",
    }
    return {"source": "sample", "generated": _iso(dt.datetime.utcnow()), "tasks": tasks,
            "log": [{"at": _ago(m), "project": p, "task": t, "kind": k, "text": x} for m, p, t, k, x in log],
            "decisions": decisions, "prs": prs, "workers": workers, "projects": projects, "usage": usage}


SAMPLE_TERMINAL = {
    "api-dark-mode": ["$ npm test -- theme", " PASS  src/theme/tokens.test.ts (12 tests)", " PASS  src/theme/contrast.test.ts (4 tests)",
                      "Editing src/settings/AppearanceToggle.tsx", "+ export function AppearanceToggle() {",
                      "+   const [mode, setMode] = useTheme();", "Running typecheck...", "✓ no type errors"],
    "api-rate-limit": ["$ pytest -q", "........................................................ [ 61%]",
                       "...................................                      [100%]", "212 passed in 41.8s",
                       "Pushing branch fm/api-rate-limit", "Waiting for CI on pull request 43..."],
    "mobile-push": ["Reading android/app/google-services.json... not found",
                    "Push delivery needs a Firebase server key.", "Asked the first mate for the key and waiting."],
}
