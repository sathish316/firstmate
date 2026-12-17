"""The only door between the Jacksparrow gateway and a firstmate home.

Everything the gateway learns or changes goes through the scripts firstmate
already owns, so no second queue or second record format appears:

  reading status      bin/fm_voice_records.py fleet_status (read scope and deny
                      list apply to anything a model sees)
  queueing work       bin/fm-inbox.sh note --request-id (idempotent capture)
  hearing replies     bin/fm-inbox.sh receipts --after <cursor>
  hearing alerts      state/captain-outbox/, written by bin/fm-captain-say.sh
  readiness           bin/fm-inbox.sh ready

The gateway never edits the backlog, never answers a captain hold itself and
never touches projects/. A spoken decision becomes an inbox note addressed to
the first mate, which records it through its own captain-hold lifecycle.
"""

import json
import os
import subprocess
import sys
import uuid

from .config import BIN_DIR

if BIN_DIR not in sys.path:
    sys.path.insert(0, BIN_DIR)

import fm_voice_records as records  # noqa: E402  (lives in bin/)


class BridgeError(Exception):
    """A firstmate script refused or failed; the message says which."""


class Bridge:
    def __init__(self, home):
        self.home = home
        self.inbox = os.path.join(BIN_DIR, "fm-inbox.sh")
        self.state = records.state_dir(home)
        self.own_state = os.path.join(self.state, "jacksparrow")
        self.outbox = os.path.join(self.state, "captain-outbox")
        os.makedirs(self.own_state, exist_ok=True)
        self._cursor_path = os.path.join(self.own_state, "cursors.json")

    # ------------------------------------------------------------ plumbing

    def _run(self, args, timeout=30):
        env = dict(os.environ, FM_HOME=self.home)
        try:
            done = subprocess.run(
                [self.inbox] + args, stdin=subprocess.DEVNULL, env=env,
                capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BridgeError("fm-inbox.sh {} could not run: {}".format(args[0], exc))
        return done

    def _json(self, args):
        done = self._run(args)
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise BridgeError("fm-inbox.sh {} failed: {}".format(
                args[0], (done.stderr or done.stdout).strip()[:300]))

    # ------------------------------------------------------------ reading

    def status_for_model(self):
        """What a model may hear: the home's configured read scope applies."""
        return records.fleet_status(home=self.home)

    def status_for_screen(self):
        """What the local screen shows: names and links, deny list still applied.

        This never reaches a model, so it uses the full scope regardless of
        config/voice-read-scope. Items on config/voice-read-deny stay withheld.
        """
        full = records.fleet_status(home=self.home, scope="full")
        return {
            "working": full.get("in_flight", 0),
            "waiting_on_you": full.get("awaiting_captain", 0),
            "ready_to_review": full.get("open_pull_requests", 0),
            "queued": full.get("queued", 0),
            "notes_waiting": full.get("captain_notes_waiting", 0),
            "in_flight": full.get("in_flight_detail", []),
            "decisions": full.get("awaiting_captain_detail", []),
            "pull_requests": full.get("pull_request_detail", []),
        }

    def decision_title(self, decision_id):
        for item in self.status_for_screen()["decisions"]:
            if item.get("id") == decision_id:
                return item.get("title") or decision_id
        return None

    def ready(self):
        """firstmate's own readiness projection; never inferred from panes."""
        try:
            answer = self._json(["ready"])
        except BridgeError:
            return {"can_receive": False}
        return answer

    def projects(self):
        base = os.path.join(self.home, "projects")
        try:
            names = sorted(n for n in os.listdir(base)
                           if os.path.isdir(os.path.join(base, n)) and not n.startswith("."))
        except OSError:
            names = []
        return names

    # ------------------------------------------------------------ writing

    def hand_over(self, request, project=None):
        """Queue real work for the first mate in the captain's own words."""
        body = (request or "").strip()
        if not body:
            raise BridgeError("refusing to queue an empty request")
        if project:
            body = "{}\n\n(project named by voice: {})".format(body, project)
        request_id = "jacksparrow-" + uuid.uuid4().hex[:16]
        answer = self._json(["note", "--request-id", request_id, "--json", "--", body])
        if not answer.get("saved"):
            raise BridgeError("the note was not saved")
        return {"queued": True, "note_id": answer.get("id"),
                "announced": bool(answer.get("announced"))}

    def answer_decision(self, decision_id, answer):
        """Pass a confirmed answer to the first mate, which records it itself."""
        title = self.decision_title(decision_id) or decision_id
        body = ("Answer to the open decision {} ({}): {}\n\n"
                "Given by voice in Jacksparrow and confirmed after a read-back."
                ).format(decision_id, title, answer.strip())
        return self.hand_over(body)

    # ------------------------------------------------------------ cursors

    def _load_cursors(self):
        try:
            with open(self._cursor_path, encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return {}

    def _save_cursors(self, cursors):
        tmp = self._cursor_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(cursors, handle)
        os.replace(tmp, self._cursor_path)

    def start_cursors(self):
        """Pick up where the last run stopped; on a first run, start at now.

        A first run must not read the whole reply and outbox history aloud.
        """
        cursors = self._load_cursors()
        if "reply" not in cursors:
            try:
                cursors["reply"] = self._json(["receipts"]).get("reply_cursor", "")
            except BridgeError:
                cursors["reply"] = ""
        if "outbox" not in cursors:
            names = self._outbox_names()
            cursors["outbox"] = names[-1] if names else ""
        self._save_cursors(cursors)
        return cursors

    # ------------------------------------------------------------ news

    def new_replies(self):
        """Replies the first mate published since the last call, oldest first."""
        cursors = self._load_cursors()
        args = ["receipts"]
        if cursors.get("reply"):
            args += ["--after", cursors["reply"]]
        answer = self._json(args)
        replies = answer.get("replies", [])
        if answer.get("reply_cursor"):
            cursors["reply"] = answer["reply_cursor"]
            self._save_cursors(cursors)
        return [{"note_id": r.get("id"), "text": r.get("body", ""), "at": r.get("at")}
                for r in replies]

    def _outbox_names(self):
        try:
            return sorted(n for n in os.listdir(self.outbox) if n.endswith(".json"))
        except OSError:
            return []

    def new_alerts(self):
        """Messages the first mate addressed to the captain since the last call."""
        cursors = self._load_cursors()
        last = cursors.get("outbox", "")
        alerts = []
        for name in self._outbox_names():
            if name <= last:
                continue
            try:
                with open(os.path.join(self.outbox, name), encoding="utf-8") as handle:
                    record = json.load(handle)
            except (OSError, ValueError):
                continue
            alerts.append({
                "id": name[:-5],
                "priority": record.get("priority", "outcome"),
                "text": record.get("text", ""),
                "spoken": record.get("spoken") or None,
                "url": record.get("url") or None,
            })
            last = name
        if last != cursors.get("outbox", ""):
            cursors["outbox"] = last
            self._save_cursors(cursors)
        return alerts
