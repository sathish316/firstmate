"""Specs and artifacts for the Specs tab, grouped by the skill that made them.

Three read-only sources, all inside the firstmate home:

  published   records written by bin/fm-artifact-publish.sh under
              state/artifacts/, one per document a skill finished
  patterns    config/jacksparrow-artifacts.json maps a skill to glob patterns
              relative to the home, e.g.
                {"architecture": ["projects/*/docs/architecture/*.md"],
                 "implementation-spec": ["projects/*/specs/*.md"]}
              so skills that already write to a known place show up unchanged
  reports     every investigation report firstmate keeps at data/<id>/report.md,
              listed under "investigations"

Nothing is copied or changed. A document is served to the app only if it is in
this index and resolves inside the home; size is capped.
"""

import datetime as dt
import glob
import hashlib
import json
import os
import re

MAX_BYTES = 2 * 1024 * 1024
KINDS = {".md": "spec", ".markdown": "spec", ".html": "artifact", ".htm": "artifact"}


def _iso_mtime(path):
    try:
        return dt.datetime.utcfromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return None


def _title(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            head = handle.read(20000)
    except OSError:
        return os.path.basename(path)
    match = re.search(r"^#\s+(.+)$", head, re.M) or re.search(r"<title>([^<]+)</title>", head, re.I)
    return (match.group(1).strip() if match else os.path.basename(path))[:200]


class Artifacts:
    def __init__(self, home):
        self.home = os.path.realpath(home)

    def _inside(self, path):
        real = os.path.realpath(path)
        return real if os.path.commonpath([self.home, real]) == self.home else None

    def _entry(self, skill, path, **extra):
        real = self._inside(path)
        if not real or not os.path.isfile(real):
            return None
        ext = os.path.splitext(real)[1].lower()
        rel = os.path.relpath(real, self.home)
        entry = {"id": hashlib.sha1(real.encode()).hexdigest()[:16], "skill": skill,
                 "kind": KINDS.get(ext, "spec"), "title": _title(real), "path": rel,
                 "at": _iso_mtime(real), "project": _project(rel)}
        entry.update({k: v for k, v in extra.items() if v})
        return entry

    def index(self):
        found = {}

        def add(entry):
            if entry and (entry["id"] not in found or (entry.get("at") or "") > (found[entry["id"]].get("at") or "")):
                found[entry["id"]] = entry

        for name in _listdir(os.path.join(self.home, "state", "artifacts")):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.home, "state", "artifacts", name), encoding="utf-8") as handle:
                    rec = json.load(handle)
            except (OSError, ValueError):
                continue
            add(self._entry(rec.get("skill") or "other", os.path.join(self.home, rec.get("path", "")),
                            title=rec.get("title"), kind=rec.get("kind"), summary=rec.get("summary"),
                            task=rec.get("task"), project=rec.get("project"), at=rec.get("at")))
        for skill, patterns in self.patterns().items():
            for pattern in patterns:
                for path in glob.glob(os.path.join(self.home, pattern), recursive=True)[:500]:
                    if os.path.splitext(path)[1].lower() in KINDS:
                        add(self._entry(skill, path))
        for path in glob.glob(os.path.join(self.home, "data", "*", "report.md"))[:500]:
            add(self._entry("investigations", path, kind="report",
                            task=os.path.basename(os.path.dirname(path))))
        items = sorted(found.values(), key=lambda e: e.get("at") or "", reverse=True)
        return {"source": "live", "items": items, "skills": _skills(items),
                "patterns_file": os.path.join("config", "jacksparrow-artifacts.json")}

    def patterns(self):
        path = os.path.join(os.environ.get("FM_CONFIG_OVERRIDE") or os.path.join(self.home, "config"),
                            "jacksparrow-artifacts.json")
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return {str(k): [p for p in v if isinstance(p, str) and ".." not in p]
                for k, v in data.items() if isinstance(v, list)}

    def read(self, artifact_id):
        """The document's text, only if it is in the index and inside the home."""
        for item in self.index()["items"]:
            if item["id"] == artifact_id:
                real = self._inside(os.path.join(self.home, item["path"]))
                if not real or os.path.getsize(real) > MAX_BYTES:
                    raise ValueError("this document is too large to show here")
                with open(real, encoding="utf-8", errors="replace") as handle:
                    return item, handle.read()
        raise KeyError("no such document")


def _listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _project(rel):
    parts = rel.split(os.sep)
    return parts[1] if len(parts) > 2 and parts[0] == "projects" else None


def _skills(items):
    counts = {}
    for item in items:
        row = counts.setdefault(item["skill"], {"skill": item["skill"], "count": 0, "latest": None})
        row["count"] += 1
        if (item.get("at") or "") > (row["latest"] or ""):
            row["latest"] = item.get("at")
    return sorted(counts.values(), key=lambda r: r["latest"] or "", reverse=True)


# ------------------------------------------------------------------ sample

def _ago(minutes):
    return (dt.datetime.utcnow() - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


SAMPLE_DOCS = {
    "s-arch-api": ("architecture", "spec", "api", "Rate limiting: architecture", 25, """# Rate limiting: architecture

## Decision
Limit requests per API key with a token bucket held in Redis, enforced in the gateway middleware before any handler runs.

## Why
- One shared store keeps limits correct across all six API instances.
- The bucket refills smoothly, so a burst after a quiet minute is allowed while sustained abuse is not.

## Shape
| Piece | Owns |
| --- | --- |
| `RateLimitMiddleware` | Reads the key, asks the limiter, returns 429 with `Retry-After` |
| `TokenBucket` | One Lua script: refill, take, report remaining |
| Config | Per-plan limits: free 60/min, team 600/min |

## Risks
- Redis unavailable: fail open for 60 seconds and alert, rather than block every customer.
"""),
    "s-arch-push": ("architecture", "spec", "mobile", "Push notifications: architecture", 140, """# Push notifications: architecture

## Decision
Send through Firebase Cloud Messaging from a small worker that drains a `push_outbox` table.

## Open question
The project has no Firebase server key yet; until it does, the UI ships behind a flag with delivery off.
"""),
    "s-impl-rate": ("implementation-spec", "spec", "api", "Rate limiting: implementation spec", 18, """# Rate limiting: implementation spec

1. Add `limits.yaml` with per-plan limits and a test that every plan has one.
2. Write `token_bucket.lua` and a unit test covering refill, burst and empty bucket.
3. Add `RateLimitMiddleware` ahead of routing; return 429 with `Retry-After` in seconds.
4. Expose `X-RateLimit-Remaining` on every response.
5. Load test: 1,000 requests per second for one key must see 429s within one second.

**Done when** the load test passes and the public API docs describe the headers.
"""),
    "s-impl-login": ("implementation-spec", "spec", "web", "Flaky login test: fix plan", 50, """# Flaky login test: fix plan

- Reproduce: run the login test 500 times; it fails about one run in twenty.
- Cause: two requests refresh the session cache at once and one reads a half-written entry.
- Fix: a lock around the cache refresh, plus a test that fires both requests together.
"""),
    "s-review-pricing": ("design-review", "artifact", "web", "Pricing page contrast review", 70, """<!doctype html><meta charset="utf-8"><title>Pricing page contrast review</title>
<style>body{font:15px/1.5 system-ui;margin:24px;color:#1d2733;background:#fbfaf7}h1{font-size:22px}
.row{display:flex;gap:12px;margin:10px 0}.sw{flex:1;border-radius:8px;padding:14px}
.bad{background:#cfd8e3;color:#8a96a3}.good{background:#cfd8e3;color:#1d2733}
.tag{font-size:12px;font-weight:600}</style>
<h1>Pricing page contrast review</h1>
<p>Three text styles on the pricing cards fall below the 4.5:1 contrast needed for body text.</p>
<div class="row"><div class="sw bad"><span class="tag">Now · 2.1:1</span><br>Billed annually, cancel any time</div>
<div class="sw good"><span class="tag">Proposed · 9.8:1</span><br>Billed annually, cancel any time</div></div>
<p>Proposal: darken secondary text to the body colour and keep the lighter grey only for disabled states.</p>"""),
    "s-report-cache": ("investigations", "report", "web", "Why the login test is flaky", 60, """# Why the login test is flaky

**Finding:** a race between two session-cache refreshes, not a timing problem in the test itself.

Evidence: with request tracing on, every failing run shows two refreshes of the same session within 3 ms; passing runs show one.

Recommendation: serialize the refresh with a per-session lock; no test changes needed.
"""),
}


def sample_index():
    items = [{"id": key, "skill": skill, "kind": kind, "project": project, "title": title,
              "path": "sample/{}.{}".format(key, "html" if kind == "artifact" else "md"), "at": _ago(mins)}
             for key, (skill, kind, project, title, mins, _) in SAMPLE_DOCS.items()]
    items.sort(key=lambda e: e["at"], reverse=True)
    return {"source": "sample", "items": items, "skills": _skills(items),
            "patterns_file": os.path.join("config", "jacksparrow-artifacts.json")}


def sample_read(artifact_id):
    if artifact_id not in SAMPLE_DOCS:
        raise KeyError("no such document")
    item = next(i for i in sample_index()["items"] if i["id"] == artifact_id)
    return item, SAMPLE_DOCS[artifact_id][5]
