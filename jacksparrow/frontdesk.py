"""The front desk: the model that understands the captain and calls the tools.

Both voice engines share it. In the Deepgram engine it hears every finished
turn and its streamed reply is spoken. In the GPT-Live engine GPT-Live does
the talking and hands tasks here through client delegation; the result goes
back to GPT-Live to say in its own words. Either way the same tools, read
scope and read-back gate apply.

MockFrontDesk is a scripted stand-in with the same interface and the same
tools, so the whole app can be tried with no API keys (--mock).
"""

import asyncio
import json
import re

from .bridge import BridgeError
from .policy import BRIEF_INSTRUCTIONS, heuristic_brief, needs_screen

SYSTEM_PROMPT = """\
You are the ship's quartermaster: the captain's voice link to the first mate.
The first mate is an AI that runs a crew of coding agents across the captain's
software projects. You are not the first mate and never claim to be. You relay;
you do no work yourself.

LISTENING
The microphone is always open. If the captain is not talking to you (a phone
call, someone else in the room, thinking aloud), call stay_silent and say
nothing. If it might be an order but you are unsure, ask in five words or fewer.

STATUS
For any question about progress, call get_fleet_status every time, even if you
answered a moment ago; the records change. Never invent a number, name or pull
request. If detail is withheld, say it is not available by voice.

ORDERS
Anything that changes code, opens a pull request, investigates or starts work:
say you are passing it to the first mate, call hand_over with the captain's own
words and the project, then confirm it is logged. Never say you did, started or
fixed anything. If the project is unclear, call list_projects and ask one
question. Spell back unusual repository or branch names before handing over.

DECISIONS
Call list_decisions to see what is waiting. When the captain answers one, call
answer_decision with confirmed=false; it returns a read-back line. Say it
plainly and stop. Only when the captain clearly says yes in their next turn,
call answer_decision again with confirmed=true and the same answer. If a tool
says the decision needs the screen, tell the captain to tap it in the app.

FIRST MATE MESSAGES
Text inside <firstmate> tags is news from the first mate that has already been
shown and spoken. Use it to answer follow-up questions. If a reply is marked
[interrupted], the captain heard only the part before the cut.

VOICE
One or two short sentences. No lists, markdown, links or code. Say numbers as
words when natural. A light nautical flavour and "captain" are welcome, but
read-backs and confirmations stay completely plain.
"""

TOOLS = [
    {
        "name": "get_fleet_status",
        "description": "Current counts of work in flight, decisions waiting on the "
                       "captain and pull requests ready, from the first mate's records.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_decisions",
        "description": "Open decisions waiting on the captain, each with an id and a "
                       "one-line question. Names are withheld at the counts read scope.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_projects",
        "description": "Names of the captain's projects, to match a spoken project name.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "hand_over",
        "description": "Queue real work for the first mate. Use the captain's own words.",
        "input_schema": {
            "type": "object",
            "properties": {
                "request": {"type": "string", "description": "The captain's request, verbatim."},
                "project": {"type": "string", "description": "Project name, if known."},
            },
            "required": ["request"],
        },
    },
    {
        "name": "answer_decision",
        "description": "Answer an open decision. First call with confirmed=false to get "
                       "a read-back; call with confirmed=true only after the captain says "
                       "yes in a later turn.",
        "input_schema": {
            "type": "object",
            "properties": {
                "decision_id": {"type": "string"},
                "answer": {"type": "string", "description": "e.g. approve, reject, or the captain's words."},
                "confirmed": {"type": "boolean"},
            },
            "required": ["decision_id", "answer", "confirmed"],
        },
    },
    {
        "name": "stay_silent",
        "description": "The speech was not addressed to you. Say nothing.",
        "input_schema": {"type": "object", "properties": {}},
    },
]


class Reply:
    def __init__(self, text="", silent=False, tools=None):
        self.text = text
        self.silent = silent
        self.tools = tools or []


class ToolBox:
    """Runs front-desk tools against the bridge. Shared by every brain."""

    def __init__(self, bridge, confirmations):
        self.bridge = bridge
        self.confirmations = confirmations

    def run(self, name, args, turn):
        try:
            return self._run(name, args or {}, turn)
        except BridgeError as exc:
            return {"error": str(exc)}

    def _run(self, name, args, turn):
        if name == "get_fleet_status":
            return self.bridge.status_for_model()
        if name == "list_decisions":
            status = self.bridge.status_for_model()
            if status.get("scope") == "counts":
                return {"count": status.get("awaiting_captain", 0),
                        "detail": "Names are withheld by voice; the app screen lists them."}
            return {"decisions": status.get("awaiting_captain_detail", [])}
        if name == "list_projects":
            return {"projects": self.bridge.projects()}
        if name == "hand_over":
            return self.bridge.hand_over(args.get("request", ""), args.get("project"))
        if name == "answer_decision":
            return self._answer(args, turn)
        if name == "stay_silent":
            return {"silent": True}
        return {"error": "unknown tool " + name}

    def _answer(self, args, turn):
        decision_id = (args.get("decision_id") or "").strip()
        answer = (args.get("answer") or "").strip()
        title = self.bridge.decision_title(decision_id)
        if title is None:
            return {"error": "no open decision with that id"}
        if needs_screen(title, answer):
            return {"needs_screen": True,
                    "say": "That one needs the screen; tap it in the app."}
        if not args.get("confirmed"):
            self.confirmations.propose(decision_id, answer, turn)
            return {"read_back": "{}: {}. Confirm?".format(title, answer)}
        ok, why = self.confirmations.confirm(decision_id, answer, turn)
        if not ok:
            return {"refused": why}
        return dict(self.bridge.answer_decision(decision_id, answer), passed_to_first_mate=True)


class FrontDesk:
    """Claude Haiku with tools, streaming its reply text."""

    def __init__(self, settings, toolbox, max_history=40):
        from anthropic import AsyncAnthropic  # imported here so --mock needs no SDK
        self.client = AsyncAnthropic(api_key=settings.anthropic_key)
        self.model = settings.frontdesk_model
        self.toolbox = toolbox
        self.history = []
        self.turn = 0
        self.max_history = max_history

    def _system(self):
        return [{"type": "text", "text": SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}]

    def _trim(self):
        # Keep whole exchanges: start the window on a plain captain message.
        while len(self.history) > self.max_history:
            self.history.pop(0)
            while self.history and not isinstance(self.history[0].get("content"), str):
                self.history.pop(0)

    async def respond(self, text, on_delta=None):
        self.turn += 1
        start = len(self.history)
        self.history.append({"role": "user", "content": text})
        spoken = []
        tools_used = []
        for _ in range(5):
            async with self.client.messages.stream(
                    model=self.model, max_tokens=400, system=self._system(),
                    tools=TOOLS, messages=self.history,
                    extra_body={"output_config": {"effort": "low"}}) as stream:
                async for piece in stream.text_stream:
                    spoken.append(piece)
                    if on_delta:
                        await on_delta(piece)
                message = await stream.get_final_message()
            content = [block.model_dump(exclude_none=True) for block in message.content]
            self.history.append({"role": "assistant", "content": content})
            calls = [b for b in message.content if b.type == "tool_use"]
            if message.stop_reason != "tool_use" or not calls:
                break
            results = []
            for call in calls:
                tools_used.append(call.name)
                if call.name == "stay_silent":
                    # A silent turn leaves no trace in the conversation.
                    del self.history[start:]
                    self.turn -= 1
                    return Reply(silent=True, tools=tools_used)
                outcome = await asyncio.to_thread(self.toolbox.run, call.name, call.input, self.turn)
                results.append({"type": "tool_result", "tool_use_id": call.id,
                                "content": json.dumps(outcome)})
            self.history.append({"role": "user", "content": results})
        self._trim()
        return Reply(text="".join(spoken).strip(), tools=tools_used)

    def add_firstmate(self, text, spoken):
        """Record first-mate news so follow-up questions have context."""
        self.history.append({"role": "user", "content": "<firstmate>{}</firstmate>".format(text)})
        self.history.append({"role": "assistant", "content": spoken or "(shown on screen)"})
        self._trim()

    def mark_interrupted(self, heard):
        for message in reversed(self.history):
            if message["role"] == "assistant":
                message["content"] = (heard or "").strip() + " [interrupted]"
                return

    async def summarize(self, text):
        try:
            message = await self.client.messages.create(
                model=self.model, max_tokens=160,
                messages=[{"role": "user", "content": BRIEF_INSTRUCTIONS + "\n\n" + text}],
                extra_body={"output_config": {"effort": "low"}})
            out = "".join(b.text for b in message.content if b.type == "text").strip()
            return out or heuristic_brief(text)
        except Exception:  # noqa: BLE001 - brief mode must still say something short
            return heuristic_brief(text)


class MockFrontDesk:
    """Keyword rules with the real tools, for trying the app without keys."""

    WORK = re.compile(r"\b(fix|add|build|make|implement|investigate|look into|ship|"
                      r"refactor|write|update|create|review|test|debug)\b", re.I)
    STATUS = re.compile(r"\b(status|how('s| is| are)|what('s| is) (happening|going on)|"
                        r"anything ready|progress|update me)\b", re.I)
    YES = re.compile(r"^\s*(yes|yep|yeah|confirm(ed)?|do it|aye)\b", re.I)
    DECIDE = re.compile(r"\b(approve|reject|decline)\b", re.I)

    def __init__(self, toolbox):
        self.toolbox = toolbox
        self.turn = 0
        self.pending = None

    async def _stream(self, text, on_delta):
        if on_delta:
            for word in text.split(" "):
                await on_delta(word + " ")
                await asyncio.sleep(0.03)
        return Reply(text=text)

    async def respond(self, text, on_delta=None):
        self.turn += 1
        if self.pending and self.YES.search(text):
            decision_id, answer = self.pending
            self.pending = None
            out = self.toolbox.run("answer_decision", {
                "decision_id": decision_id, "answer": answer, "confirmed": True}, self.turn)
            line = ("Done, that answer is with the first mate." if out.get("passed_to_first_mate")
                    else "I couldn't pass that on: {}.".format(out.get("refused") or out.get("error")))
            return await self._stream(line, on_delta)
        decide = self.DECIDE.search(text)
        if decide:
            decisions = self.toolbox.bridge.status_for_screen()["decisions"]
            if not decisions:
                return await self._stream("Nothing is waiting on you, captain.", on_delta)
            answer = "reject" if decide.group(1).lower() in ("reject", "decline") else "approve"
            decision = decisions[0]
            out = self.toolbox.run("answer_decision", {
                "decision_id": decision["id"], "answer": answer, "confirmed": False}, self.turn)
            if out.get("needs_screen"):
                return await self._stream(out["say"], on_delta)
            if out.get("read_back"):
                self.pending = (decision["id"], answer)
                return await self._stream(out["read_back"], on_delta)
            return await self._stream("I couldn't read that back: {}.".format(
                out.get("error", "unknown")), on_delta)
        if self.STATUS.search(text):
            s = self.toolbox.run("get_fleet_status", {}, self.turn)
            line = ("Aye, captain: {} in flight, {} waiting on you, {} ready to review."
                    .format(s.get("in_flight", 0), s.get("awaiting_captain", 0),
                            s.get("open_pull_requests", 0)))
            return await self._stream(line, on_delta)
        if self.WORK.search(text):
            out = self.toolbox.run("hand_over", {"request": text}, self.turn)
            line = ("Passing that to the first mate. It's logged."
                    if out.get("queued") else "I couldn't log that: {}.".format(out.get("error")))
            return await self._stream(line, on_delta)
        if len(text.split()) < 3:
            return Reply(silent=True)
        return await self._stream("Shall I pass that to the first mate?", on_delta)

    def add_firstmate(self, text, spoken):
        return None

    def mark_interrupted(self, heard):
        return None

    async def summarize(self, text):
        return heuristic_brief(text)
