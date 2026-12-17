"""Deterministic rules the gateway applies around the models.

Firstmate's rule is that scripts own mechanics and agents own judgment. This
module is the mechanics: what text is safe to read aloud, how a streamed reply
is cut into speakable sentences, how much of a long first-mate message is
spoken in each voice mode, and the read-back gate a spoken decision must pass.
No model can talk its way past anything here.
"""

import re
import time

# --------------------------------------------------------------- speakable text

_FENCE = re.compile(r"```.*?(```|$)", re.S)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_PR_URL = re.compile(r"https?://\S*/pull/(\d+)\S*")
_MR_URL = re.compile(r"https?://\S*/merge_requests/(\d+)\S*")
_URL = re.compile(r"https?://\S+")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_MARKS = re.compile(r"(^|\s)[#>*\-]+\s+|[*_~]{1,3}", re.M)
_SPACE = re.compile(r"\s+")


def speakable(text):
    """Turn screen text into something a voice can say.

    Code is dropped, pull request links become "pull request 42", other links
    become "the link on screen", and markdown punctuation disappears.
    """
    out = _FENCE.sub(" (code on screen) ", text or "")
    out = _MD_LINK.sub(r"\1", out)
    out = re.sub(r"\b(?:PR|pull request)\s+(?=https?://\S*/pull/)", "", out, flags=re.I)
    out = _PR_URL.sub(r"pull request \1", out)
    out = _MR_URL.sub(r"merge request \1", out)
    out = _URL.sub("the link on screen", out)
    out = _INLINE_CODE.sub(r"\1", out)
    out = _MD_MARKS.sub(r"\1", out)
    out = _SPACE.sub(" ", out).strip()
    # A rewritten link can leave a sentence starting in lower case.
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)


# --------------------------------------------------------------- sentences

_BOUNDARY = re.compile(r"(?<=[.!?])[\"')\]]*\s+")


def split_sentences(text):
    parts = [p.strip() for p in _BOUNDARY.split(text or "") if p and p.strip()]
    return parts


class SentenceBuffer:
    """Collects streamed text and releases whole sentences for speech.

    Speaking sentence by sentence lets audio start before the reply is
    finished, without the choppiness of speaking word fragments.
    """

    def __init__(self, min_chars=12):
        self._pending = ""
        self._min = min_chars

    def feed(self, delta):
        self._pending += delta or ""
        ready = []
        while True:
            match = _BOUNDARY.search(self._pending)
            if not match:
                break
            sentence = self._pending[:match.start()].strip()
            # Very short fragments ("e.g.", "No.") wait for more text so the
            # voice does not stutter on abbreviations.
            if len(sentence) < self._min and match.end() < len(self._pending):
                head = self._pending[:match.end()]
                rest = self._pending[match.end():]
                nxt = _BOUNDARY.search(rest)
                if not nxt:
                    break
                sentence = (head + rest[:nxt.start()]).strip()
                self._pending = rest[nxt.end():]
            else:
                self._pending = self._pending[match.end():]
            if sentence:
                ready.append(sentence)
        return ready

    def flush(self):
        rest, self._pending = self._pending.strip(), ""
        return [rest] if rest else []


# --------------------------------------------------------------- brief speech

_SIGNAL = re.compile(
    r"\b(ready|merged?|merge|failed|failing|broke|blocked|decision|approve|"
    r"confirm|review|error|done|finished|waiting|need|needs|risk|green|red|"
    r"pull request|PR|cost|credential|login)\b|\?|\d", re.I)

BRIEF_INSTRUCTIONS = (
    "Rewrite the message below as at most two short spoken sentences for the "
    "person it is addressed to. Keep only what matters: outcomes, failures, "
    "decisions they must make, numbers and pull request numbers. Drop links, "
    "code, file paths and process detail. If a question is asked, keep the "
    "question. Reply with the spoken sentences only.")


def heuristic_brief(text, max_sentences=2):
    """A model-free summary: the first sentence plus the most significant ones.

    Used in mock mode and whenever the summarizing model is unavailable, so
    brief mode never falls back to reading a whole report aloud.
    """
    sentences = split_sentences(speakable(text))
    if len(sentences) <= max_sentences:
        return " ".join(sentences)
    keep = {0}
    # A question is the one thing brief mode must never drop: it is usually
    # the decision the message exists to ask for.
    questions = [i for i, s in enumerate(sentences) if s.rstrip().endswith("?")]
    limit = max_sentences
    if questions:
        keep.add(questions[-1])
        limit += 1
    scored = sorted(
        range(1, len(sentences)),
        key=lambda i: (-len(_SIGNAL.findall(sentences[i])), i))
    for index in scored:
        if len(keep) >= limit:
            break
        if _SIGNAL.search(sentences[index]):
            keep.add(index)
    return " ".join(sentences[i] for i in sorted(keep))


def needs_summary(text, mode, word_limit=40):
    """Brief mode summarizes anything longer than a couple of sentences."""
    if mode != "brief":
        return False
    words = len(speakable(text).split())
    return words > word_limit or len(split_sentences(text)) > 2


# --------------------------------------------------------------- view navigation

VIEW_NAMES = {
    "voice": ("voice", "conversation", "chat", "deck"),
    "crew": ("crew board", "crew", "board", "tasks"),
    "log": ("ship's log", "ships log", "log", "timeline", "history"),
    "decisions": ("decisions", "decision"),
    "prs": ("pull requests", "pull request", "prs", "pr list"),
    "workers": ("workers", "worker", "terminals"),
    "projects": ("projects", "project list"),
    "specs": ("specs", "spec", "artifacts", "documents", "docs"),
    "usage": ("usage", "costs", "spend", "spending"),
}
VIEW_TITLES = {"voice": "the conversation", "crew": "the crew board", "log": "the ship's log",
               "decisions": "your decisions", "prs": "the pull requests", "workers": "the workers",
               "projects": "the projects", "specs": "the specs", "usage": "usage"}
_NAV = re.compile(r"^\s*(?:please\s+)?(?:show|open|go to|switch to|take me to|bring up)\s+(?:me\s+)?"
                  r"(?:the\s+|my\s+)?(?P<what>[a-z' ]+?)(?:\s+(?:tab|view|page))?[.!?]*\s*$", re.I)


def view_request(text):
    """The view a spoken or typed "show the crew board" asks for, or None."""
    match = _NAV.match(text or "")
    if not match:
        return None
    what = match.group("what").strip().lower()
    for view, names in VIEW_NAMES.items():
        if what in names:
            return view
    return None


# --------------------------------------------------------------- decisions

_DESTRUCTIVE = re.compile(
    r"\b(delete|discard|drop|destroy|wipe|force|reset|remove|tear ?down|"
    r"revert|rollback|roll back|purge|overwrite|credential|secret|token|password)\b",
    re.I)


def needs_screen(*texts):
    """True when a decision is too consequential to settle by voice alone."""
    return any(_DESTRUCTIVE.search(t or "") for t in texts)


class Confirmations:
    """The read-back gate for spoken decisions.

    A decision answered by voice is first read back. It is passed to the
    first mate only when the same answer is confirmed in a LATER captain turn,
    within the time limit. The model cannot satisfy this inside one turn, and
    a tap on the screen bypasses it because a tap is already explicit.
    """

    def __init__(self, ttl_seconds=120, clock=time.monotonic):
        self._pending = {}
        self._ttl = ttl_seconds
        self._clock = clock

    def propose(self, decision_id, answer, turn):
        self._pending[decision_id] = {
            "answer": (answer or "").strip().lower(),
            "turn": turn,
            "at": self._clock(),
        }

    def confirm(self, decision_id, answer, turn):
        pending = self._pending.get(decision_id)
        if not pending:
            return False, "nothing was read back for this decision yet"
        if self._clock() - pending["at"] > self._ttl:
            self._pending.pop(decision_id, None)
            return False, "the read-back expired; read it back again"
        if turn <= pending["turn"]:
            return False, "the confirmation must come in a later captain turn"
        if (answer or "").strip().lower() != pending["answer"]:
            return False, "the confirmed answer differs from the one read back"
        self._pending.pop(decision_id, None)
        return True, "confirmed"

    def clear(self):
        self._pending.clear()


# --------------------------------------------------------------- announcements

PRIORITY_ORDER = {"decision": 0, "outcome": 1, "fyi": 2}


def order_announcements(items, batch_fyi_at=3):
    """Decisions first, then outcomes; several FYIs become one line."""
    ordered = sorted(items, key=lambda i: PRIORITY_ORDER.get(i.get("priority"), 1))
    fyis = [i for i in ordered if i.get("priority") == "fyi"]
    if len(fyis) >= batch_fyi_at:
        rest = [i for i in ordered if i.get("priority") != "fyi"]
        rest.append({
            "priority": "fyi",
            "text": "\n".join(i.get("text", "") for i in fyis),
            "spoken": "{} smaller updates are on screen.".format(len(fyis)),
            "batched": len(fyis),
        })
        return rest
    return ordered
