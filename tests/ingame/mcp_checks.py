"""Checks the MCP server plugin by calling its tools in a fixed order, the way a model would, against the game in
saves/mcp_test.Civ5Save, and prints PASS or FAIL for each check. The same calls in the same order make the game's AI
answer the same way every run, so the checks expect exact results; a change to the calls changes what comes after.

    python tests/ingame/mcp_checks.py

run.py has Bazaar's checker load the save and then runs these checks; this file can also run on its own against that
save, freshly loaded and waiting in the game.
"""

import base64
import collections
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

from bazaar_check import game, tuner

URL = "http://127.0.0.1:7676/mcp"
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VERSION_FILE = os.path.join(REPO, "VERSION")
TOOLS = [
    "status",
    "wait_for_my_turn",
    "briefing",
    "overview",
    "units",
    "unit_options",
    "cities",
    "city_options",
    "map",
    "research_options",
    "policy_options",
    "game_settings",
    "rankings",
    "mods",
    "civs",
    "lookup",
    "move_unit",
    "unit_action",
    "attack",
    "city_attack",
    "promote_unit",
    "upgrade_unit",
    "set_production",
    "buy",
    "buy_tile",
    "set_city_focus",
    "city_citizens",
    "city_work_tile",
    "city_specialist",
    "set_research",
    "adopt_policy",
    "declare_war",
    "end_turn",
    "acknowledge_messages",
    "diplomacy",
    "respond_to_request",
    "deal_options",
    "propose_deal",
    "make_peace",
    "answer_deal",
    "demand",
    "discuss",
    "religion_options",
    "found_pantheon",
    "found_religion",
    "enhance_religion",
    "add_reformation_belief",
    "choose_great_person",
    "congress",
    "propose_resolution",
    "vote_resolution",
    "abstain",
    "spies",
    "move_spy",
    "stage_coup",
    "steal_tech",
    "city_state",
    "city_state_action",
    "choose_ideology",
    "switch_ideology",
    "archaeology",
    "great_works",
    "move_great_work",
    "trade_route_options",
    "establish_trade_route",
    "launch_spaceship",
    "advance_round",
    "city_task",
    "set_identity",
    "take_seat",
    "release_seat",
    "skip_human_turn",
    "testing_mode",
    "log",
    "chat",
    "say",
    "economic_overview",
    "trade_routes",
    "military_overview",
    "religion_overview",
    "victory_progress",
    "map_image",
    "known_cities",
]

# The save's own ids: Denmark's cities and units at turn 150, and the units the scenario makes or takes.
COPENHAGEN, AARHUS, KAUPANG = 8192, 16385, 24578
WORKER, WORKER_2, TRIREME, CARGO_SHIP = 32769, 106500, 155653, 262151
SPEARMAN, SPEARMAN_EAST, MISSIONARY_WEST, MISSIONARY_EAST = 24576, 49154, 212995, 245768
KNIGHT, BERSERKER, SWORDSMAN, BERSERKER_AARHUS = 278529, 286731, 294925, 303116
RECAPTURED_WORKER, MISSIONARY, SCOUT, CARAVAN = 319496, 335879, 344067, 352262
CAPTURED_SETTLER, GREAT_PROPHET, CAPTURED_WORKER, KEPT_WORKER = 360457, 368647, 376842, 385038
RAIDING_BERSERKER, RAIDING_KNIGHT, GREAT_MERCHANT, STORMING_KNIGHT = 393229, 401417, 409613, 417796
TREBUCHET, GREAT_SCIENTIST, PIKEMAN, BORN_GREAT_ARTIST = 425994, 434185, 442377, 450575
TOMBOUCTU, MOSCOW, JENNE = 32771, 40964, 49156
SPAIN, SONGHAI, DENMARK, INDIA, RUSSIA, POLAND = 0, 1, 2, 3, 4, 5
# Each civilization numbers its own cities and units, so the same number can name one of each.
MADRID, SEVILLE, CORDOBA = 8192, 24578, 32771
FIRST_SPANISH_MUSKETMAN, SPANISH_MUSKETMAN, SPANISH_CONQUISTADOR = 450575, 475141, 442381
SONGHAI_TRIREME = 221194
BLOCKED_INDIAN_WORKER = 196614
DELHI = 8192
INDIAN_CROSSBOWMAN, INDIAN_SETTLER, INDIAN_GREAT_ARTIST, INDIAN_WORKER = 155651, 180229, 212996, 163842
POLISH_WORKER = 368643
TOMBOUCTU_TILE = dict(x=46, y=19)
IDLE_UNITS = {
    TRIREME: ("Trireme", "sleep"),
    CARGO_SHIP: ("Cargo Ship", "sleep"),
    WORKER_2: ("Worker", "sleep"),
}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# The question window closes only through its own HideWindow, as its buttons do: closed from outside, it shows no
# question for the rest of the game.
GENERIC_POPUP = "GenericPopup"
POPUP = "Events.SerialEventGameMessagePopup({Type = ButtonPopupTypes.%s, %s})"
GREAT_WORK = "BUTTONPOPUP_GREAT_WORK_COMPLETED_ACTIVE_PLAYER"
GREAT_WORK_LOOKED_AT = POPUP % (GREAT_WORK, "Data1 = 0, Data2 = %d, Priority = PopupPriority.Current" % INDIA)
GREAT_WORK_RECEIVED = POPUP % (GREAT_WORK, "Data1 = 0, Data2 = %d" % INDIA)
CONGRESS_FOUNDED = POPUP % ("BUTTONPOPUP_LEAGUE_SPLASH", "Data1 = 0, Data2 = %d, Option1 = true" % RUSSIA)
CONGRESS_SPECIAL_SESSION = POPUP % ("BUTTONPOPUP_LEAGUE_SPLASH", "Data1 = 0, Data2 = %d, Option1 = false" % DENMARK)
QUESTION_OPEN = "print(tostring(not ContextPtr:IsHidden()))"
KEEP_CAPTURED_SETTLER = "Network.SendReturnCivilian(false, %d, %d) HideWindow()" % (INDIA, CAPTURED_SETTLER)
RETURN_CAPTURED_WORKER = "Network.SendReturnCivilian(true, %d, %d) HideWindow()" % (INDIA, CAPTURED_WORKER)
CLOSE_QUESTION = "HideWindow()"
GOLD = "Players[%d]:ChangeGold(%%d)" % DENMARK
ARMY_BY_TOMBOUCTU = (
    "local p = Players[%d]"
    " print(p:InitUnit(GameInfoTypes.UNIT_DANISH_BERSERKER, 46, 18):GetID())"
    " print(p:InitUnit(GameInfoTypes.UNIT_KNIGHT, 45, 19):GetID())" % DENMARK
)
KNIGHT_AND_TOMBOUCTU_AT_ONE_HP = (
    "local u = Players[%(denmark)d]:InitUnit(GameInfoTypes.UNIT_KNIGHT, 45, 19)"
    " local c = Map.GetPlot(%(x)d, %(y)d):GetPlotCity() c:SetDamage(c:GetMaxHitPoints() - 1)"
    " print(u:GetID())" % dict(TOMBOUCTU_TILE, denmark=DENMARK)
)
SPANISH_MUSKETMAN_BY_COPENHAGEN = "print(Players[%d]:InitUnit(GameInfoTypes.UNIT_MUSKETMAN, 16, 14):GetID())" % SPAIN
KILL_FIRST_SPANISH_MUSKETMAN = "Players[%d]:GetUnitByID(%d):Kill(true, -1)" % (SPAIN, FIRST_SPANISH_MUSKETMAN)
PIKEMAN_BY_COPENHAGEN = "print(Players[%d]:InitUnit(GameInfoTypes.UNIT_PIKEMAN, 16, 15):GetID())" % DENMARK
TRIREME_NEARLY_SUNK = "Players[%d]:GetUnitByID(%d):SetDamage(90)" % (SONGHAI, SONGHAI_TRIREME)
# Poland's worker on the Great Prophet's goal ends the prophet's queued move; Poland's AI walks it off, so it goes back.
POLISH_WORKER_ON_THE_PROPHETS_GOAL = "print(Players[%d]:InitUnit(GameInfoTypes.UNIT_WORKER, 8, 15):GetID())" % POLAND
POLISH_WORKER_BACK = "Players[%d]:GetUnitByID(%d):SetXY(8, 15)" % (POLAND, POLISH_WORKER)
# The save has no Great Writer and no empty writing slot.
WRITER_IN_AARHUS = (
    "local city = Players[%(denmark)d]:GetCityByID(%(aarhus)d)"
    " city:SetNumRealBuilding(GameInfoTypes.BUILDING_AMPHITHEATER, 1)"
    " print(Players[%(denmark)d]:InitUnit(GameInfoTypes.UNIT_WRITER, city:GetX(), city:GetY()):GetID())"
    % dict(denmark=DENMARK, aarhus=AARHUS)
)
ARMY = (
    "local p = Players[%d]"
    " print(p:InitUnit(GameInfoTypes.UNIT_KNIGHT, 15, 12):GetID())"
    " print(p:InitUnit(GameInfoTypes.UNIT_DANISH_BERSERKER, 15, 12):GetID())"
    " print(p:InitUnit(GameInfoTypes.UNIT_SWORDSMAN, 10, 13):GetID())" % DENMARK
)
GREAT_ARTIST = "print(Players[%d]:InitUnit(GameInfoTypes.UNIT_ARTIST, 15, 12):GetID())" % DENMARK
FREE_CHOICES = (
    "local p = Players[%d] p:ChangeNumFreeGreatPeople(1) p:SetNumFreeTechs(1) p:ChangeNumFreePolicies(1)" % DENMARK
)
HUNDREDTHS = (
    "local p = Players[%d]"
    " print(p:GetJONSCultureTimes100(), p:GetTotalJONSCulturePerTurnTimes100(), p:GetFaithTimes100(),"
    " p:GetTotalFaithPerTurnTimes100())"
    " for city in p:Cities() do print(city:GetID(), city:GetJONSCulturePerTurnTimes100(),"
    " city:GetFaithPerTurnTimes100()) end" % DENMARK
)
HUMAN_CHAT_TO_INDIA = 'Game.MCSend({"p%d"}, "mcp_checks: India, hold the line near Tombouctu.")' % INDIA
# The test save keeps the plugin's id for its game, which names the folder the game's Message Center chats go in.
TEST_GAME_ID = "civ5-game-65249555-3ad2-4ee0-bfa6-342abaa53c2f"
# Captures from someone other than the city's founder, the case where the game offers liberation.
CITY_TAKEN_FROM = (
    "local p = Map.GetPlot(%(x)d, %(y)d)"
    " Players[%(holder)d]:AcquireCity(p:GetPlotCity(), true, false)"
    " Players[%(denmark)d]:AcquireCity(p:GetPlotCity(), true, false)"
    " print(p:GetPlotCity():GetID())"
)
MOSCOW_TAKEN_FROM_SONGHAI = CITY_TAKEN_FROM % dict(x=46, y=35, holder=SONGHAI, denmark=DENMARK)
JENNE_TAKEN_FROM_SPAIN = CITY_TAKEN_FROM % dict(x=50, y=12, holder=SPAIN, denmark=DENMARK)

Result = collections.namedtuple("Result", "what passed found")


class Refused(Exception):
    pass


class StepStopped(Exception):
    """A check the rest of its step depends on failed; it has already been reported."""


class Mcp:
    """A client for the server's MCP endpoint: JSON-RPC over HTTP, one session."""

    def __init__(self):
        self.session = None
        self.next_id = 0

    def post(self, message, timeout):
        request = urllib.request.Request(URL, json.dumps(message).encode(), {"Content-Type": "application/json"})
        if self.session:
            request.add_header("Mcp-Session-Id", self.session)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            self.session = response.headers.get("Mcp-Session-Id") or self.session
            return response.status, response.read()

    def close(self):
        request = urllib.request.Request(URL, headers={"Mcp-Session-Id": self.session}, method="DELETE")
        urllib.request.urlopen(request, timeout=30).close()

    def rpc(self, method, params=None, timeout=120):
        self.next_id += 1
        _, body = self.post({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}, timeout)
        return json.loads(body)

    def notify(self, method):
        """Sends a notification, which has no id and gets no answer; returns the HTTP status and body."""
        return self.post({"jsonrpc": "2.0", "method": method}, 30)

    def connect(self, timeout=120):
        """The server opens once the game has loaded, so it is asked again until it answers."""
        deadline = time.time() + timeout
        while True:
            try:
                return self.rpc(
                    "initialize",
                    {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "mcp_checks"}},
                )["result"]
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                if time.time() > deadline:
                    raise
                time.sleep(2)

    def call(self, tool, **args):
        """The tool's answer parsed from JSON, or with an image a list of its parts, the image as
        {"image": mimeType, "data": bytes}; raises Refused with the server's reason."""
        data = self.rpc("tools/call", {"name": tool, "arguments": args})
        if "error" in data:
            raise Refused(data["error"].get("message", str(data["error"])))
        result = data["result"]
        parts = []
        for part in result.get("content", []):
            if part.get("type") == "image":
                parts.append({"image": part.get("mimeType"), "data": base64.b64decode(part.get("data", ""))})
                continue
            try:
                parts.append(json.loads(part["text"]))
            except ValueError:
                parts.append(part["text"])
        if result.get("isError"):
            raise Refused(" ".join(str(p) for p in parts))
        return parts[0] if len(parts) == 1 else parts


class Checks:
    def __init__(self, mcp):
        self.mcp = mcp
        self.results = []
        self.for_later = {}

    def check(self, what, passed, found=""):
        self.results.append(Result(what, bool(passed), found))
        print("  %s  %s" % ("PASS" if passed else "FAIL", what), flush=True)
        if not passed and found:
            print("        " + str(found), flush=True)

    def equal(self, what, actual, expected):
        self.check(what, actual == expected, "it gave %r, not %r" % (actual, expected))

    def answers(self, what, tool, **args):
        """Calls the tool and returns its answer; the check passes when the answer is JSON. A refusal or any other
        answer fails the check and stops the step, which cannot use it."""
        try:
            answer = self.mcp.call(tool, **args)
        except Refused as e:
            self.check(what, False, "refused: %s" % e)
            raise StepStopped()
        self.check(what, isinstance(answer, (dict, list)), "it gave %r" % str(answer)[:200])
        if not isinstance(answer, (dict, list)):
            raise StepStopped()
        return answer

    def refuses(self, what, tool, pattern, **args):
        """Checks that the tool refuses for the reason the pattern matches. A call that goes through instead has changed
        the game, so it stops the step."""
        try:
            answer = self.mcp.call(tool, **args)
        except Refused as e:
            self.check(what, re.search(pattern, str(e)), "refused with: %s" % e)
            return
        self.check(what, False, "it was not refused: %s" % json.dumps(answer)[:200])
        raise StepStopped()


def released_version():
    with open(VERSION_FILE, encoding="utf-8") as f:
        return re.search(r"^release (\S+)$", f.read(), re.M).group(1)


def without_version(name):
    return re.sub(r" \(v \d+\)$", "", name)


def work_titles(works):
    """The titles in each city's great work slots, by city name, in the order great_works lists them."""
    return {
        city["city"]: [slot["work"] for building in city["buildings"] for slot in building["slots"]]
        for city in works["cities"]
    }


def wait_for_turn(c, turn, tries=12):
    """Waits until it is the session's turn; returns the status, which may be an earlier turn that came back. turn is
    only for the message if it does not come."""
    for _ in range(tries):
        status = c.mcp.call("wait_for_my_turn", timeout_seconds=50)
        if status.get("is_my_turn"):
            return status
    raise RuntimeError("turn %d did not come within %d waits; the last status: %s" % (turn, tries, status))


def wait_for_seat_turn(c, turn, tries=12):
    """Waits for a seat's turn while nobody plays the screen: a unit that finishes a queued move with moves to spare
    reopens the idle human's turn, so it is skipped again."""
    refused = None
    for _ in range(tries):
        status = c.mcp.call("wait_for_my_turn", timeout_seconds=20)
        if status.get("is_my_turn"):
            return status
        try:
            c.mcp.call("skip_human_turn")
        except Refused as e:
            refused = e
    raise RuntimeError(
        "the seat's turn %d did not come within %d waits; skip_human_turn last refused with %s; the last status: %s"
        % (turn, tries, refused, status)
    )


def release_seat(c, civ, seconds=30):
    """release_seat, once the seat's ended turn has passed to the next player: the game refuses it until then."""
    deadline = time.time() + seconds
    while True:
        try:
            c.mcp.call("release_seat")
            return c.check("release_seat for %s" % civ, True)
        except Refused as e:
            if "end your turn first" not in str(e) or time.time() >= deadline:
                c.check("release_seat for %s" % civ, False, "refused: %s" % e)
                raise StepStopped()
        time.sleep(0.5)


def end_turn_and_wait(c, turn, summary=None, tries=5):
    """Ends the turn and waits for the next, as a model does: when the turn comes back early, because a unit finished a
    queued move with moves to spare, the idle units skip and the turn ends again. Returns the next turn's status and
    the units that brought the turn back, in order."""
    reopened_by = []
    for _ in range(tries):
        ended = c.mcp.call("end_turn", summary=summary or "mcp_checks: turn %d." % turn)
        c.equal("end_turn ends turn %d" % turn, ended.get("ended_turn"), turn)
        status = wait_for_turn(c, turn + 1)
        if status["turn"] != turn:
            return status, reopened_by
        c.mcp.call("acknowledge_messages")
        for unit in c.mcp.call("units")["units"]:
            if unit["needs_orders"]:
                reopened_by.append("%s %d at (%d,%d)" % (unit["name"], unit["id"], unit["x"], unit["y"]))
                c.mcp.call("unit_action", unit_id=unit["id"], action="skip")
    raise RuntimeError("turn %d kept coming back: %s" % (turn, reopened_by))


def answer_requests(c, briefing, expected, choice=None):
    """Answers every request from another leader with choice, or else its first choice, as the checks expect them to
    arrive."""
    requests = briefing["diplomacy_requests"]
    c.equal("the requests from other leaders", [(r["from"], r["kind"]) for r in requests], expected)
    for r in requests:
        answer = choice or r["choices"].split(", ")[0]
        c.answers(
            "respond_to_request: %s to %s's %s" % (answer, r["from"], r["kind"]),
            "respond_to_request",
            id=r["id"],
            choice=answer,
        )


def notices_of_turn(briefing, turn):
    return [(e["summary"], e["text"]) for e in briefing["events"] if e["turn"] == turn]


def wait_for_unread_message(c, text, seconds=20):
    """The unread game message containing text, or None, and the unread messages: the game reports it a few frames
    after the event."""
    deadline = time.time() + seconds
    while True:
        unread = [m["text"] for m in c.mcp.call("briefing")["game_messages"] if m.get("unread")]
        said = next((message for message in unread if text in message), None)
        if said or time.time() >= deadline:
            return said, unread
        time.sleep(1)


def turn_begins(c, turn):
    """The briefing that opens a turn, checked to be for that turn."""
    briefing = c.answers("briefing on turn %d" % turn, "briefing")
    c.equal("the briefing is for turn %d" % turn, briefing["turn"], turn)
    return briefing


def hear_and_acknowledge(c, what, text):
    """Waits for the unread game message containing text, then acknowledges every unread message."""
    said, unread = wait_for_unread_message(c, text)
    c.check(what, said, "the unread game messages: %s" % ("; ".join(unread) or "none"))
    c.answers("acknowledge: " + what, "acknowledge_messages")


def game_lua(code, state=game.IN_GAME):
    port = tuner.Tuner()
    port.connect(10)
    try:
        return port.run(state, code)
    finally:
        port.close()


def start_session(c, model, version):
    c.mcp = Mcp()
    c.mcp.connect()
    c.mcp.notify("notifications/initialized")
    label = "Test %s %s" % (model, version)
    named = c.answers("set_identity for " + label, "set_identity", provider="Test", model=model, version=version)
    c.equal(label + " is named", named.get("playing_as"), label)
    return named


def another_model(c, model, version):
    other = Checks(None)
    other.results = c.results
    start_session(other, model, version)
    return other


def turn_comes(c, civ, turn):
    status = wait_for_turn(c, turn)
    c.equal("%s's turn %d comes" % (civ, turn), (status["civilization"], status["turn"]), (civ, turn))
    return status


def turn_comes_back(c, civ, turn):
    status = c.mcp.call("wait_for_my_turn", timeout_seconds=20)
    c.equal("%s's turn %d comes back" % (civ, turn), (status.get("is_my_turn"), status.get("turn")), (True, turn))


def end_turn_forced(c, turn, summary):
    ended = c.answers("end_turn %d: %s" % (turn, summary), "end_turn", summary="mcp_checks: " + summary, force=True)
    c.equal("end_turn ends turn %d: %s" % (turn, summary), ended["ended_turn"], turn)


def request_from(briefing, civ, kind):
    requests = [(r["from"], r["kind"]) for r in briefing["diplomacy_requests"]]
    if (civ, kind) not in requests:
        raise RuntimeError("no %s from %s among the requests %s" % (kind, civ, requests))
    return briefing["diplomacy_requests"][requests.index((civ, kind))]


def event_summaries(briefing):
    return [e["summary"] for e in briefing["events"]]


def connecting(c):
    init = c.mcp.connect()
    c.equal("the server names itself", init["serverInfo"]["name"], "civ5-mcp-plugin")
    c.equal("the server reports VERSION's release", init["serverInfo"]["version"], released_version())
    status, body = c.mcp.notify("notifications/initialized")
    c.equal("notifications/initialized gets 202 and no body", (status, body), (202, b""))
    names = [tool["name"] for tool in c.mcp.rpc("tools/list")["result"]["tools"]]
    missing, extra = sorted(set(TOOLS) - set(names)), sorted(set(names) - set(TOOLS))
    c.check(
        "tools/list lists every expected tool",
        not missing and not extra,
        "missing %s, not expected %s" % (missing, extra),
    )


def naming(c):
    c.refuses("an action before set_identity is refused", "set_research", "name yourself first", tech="TECH_GUNPOWDER")
    named = c.answers("set_identity", "set_identity", provider="Test", model="Checks", version="1")
    c.equal("set_identity names the session", named.get("playing_as"), "Test Checks 1")


def turn_150_status(c):
    s = c.answers("status", "status")
    c.equal("the save plays Denmark", s["civilization"], "Denmark")
    c.equal("the save keeps its game id", s["game_id"], TEST_GAME_ID)
    c.equal("Denmark is player 2", s["player_id"], 2)
    c.equal("it is turn 150", s["turn"], 150)
    c.equal("it is Denmark's turn", s["is_my_turn"], True)
    c.equal("India is the teammate a model could play", s["teammate_civs_you_could_play"], ["India"])
    c.check(
        "a unit awaiting orders blocks the turn",
        "units: a unit still awaits orders" in s["end_turn_blocking"],
        s["end_turn_blocking"],
    )
    denmark = s["your_civilization"]
    c.equal(
        "the first status names Denmark's leader, unique ability and unique units",
        (denmark["leader"], [a["name"] for a in denmark["unique_ability"]], denmark["unique_units"]),
        (
            "Harald Bluetooth",
            ["Viking Fury"],
            [
                {"unit": "Berserker (UNIT_DANISH_BERSERKER)", "replaces": "Longswordsman (UNIT_LONGSWORDSMAN)"},
                {"unit": "Norwegian Ski Infantry (UNIT_DANISH_SKI_INFANTRY)", "replaces": "Rifleman (UNIT_RIFLEMAN)"},
            ],
        ),
    )
    c.check(
        "the unique ability's effect is plain text",
        all(a["effect"] and "[" not in a["effect"] and "TXT_KEY" not in a["effect"] for a in denmark["unique_ability"]),
        denmark["unique_ability"],
    )


def spies_religion_and_neighbours(c):
    spies = c.answers("spies", "spies")
    c.equal(
        "spies names the spy in Delhi",
        [(s["name"], s["city"], s["city_owner"]) for s in spies["spies"]],
        [("Helle", "Delhi", "India")],
    )
    religion = c.answers("religion_options", "religion_options")["my_religion"]
    c.equal(
        "religion_options: Denmark founded Buddhism in Copenhagen",
        (religion["name"], religion["founder"], religion["holy_city"]),
        ("Buddhism", "Denmark", "Copenhagen"),
    )
    c.equal(
        "religion_options: a belief's effect without its icons",
        religion["beliefs"][0]["effect"],
        "+1 Culture and +1 Faith for each Wine and Incense",
    )
    states = {s["civilization"]: s for s in c.answers("city_state", "city_state")["city_states"]}
    c.equal(
        "city_state lists the city-states met",
        sorted(states),
        ["Cahokia", "Florence", "Kuala Lumpur"],
    )
    c.equal(
        "Cahokia is at war with Denmark and allied to Songhai",
        (states["Cahokia"]["status"], states["Cahokia"].get("their_ally")),
        ("at war", "Songhai"),
    )
    diplomacy = c.answers("diplomacy", "diplomacy")
    c.equal("diplomacy: India is the teammate", diplomacy["your_teammates"], ["India"])
    c.equal("diplomacy: the number of deals in force", len(diplomacy["current_deals"]), 1)
    routes = c.answers("trade_routes", "trade_routes")
    c.equal("trade_routes: routes in use and possible", (len(routes["your_routes"]), routes["routes_possible"]), (0, 5))


def works_and_the_empire(c):
    works = c.answers("great_works", "great_works")
    c.equal(
        "great_works: the works in each city's slots",
        work_titles(works),
        {"Copenhagen": ["The Wanderer Above the Sea of Fog"]},
    )
    c.refuses("congress before the World Congress is founded", "congress", "has not been founded")
    overview = c.answers("overview", "overview")
    c.equal("overview: cities and era", (overview["num_cities"], overview["era"]), (3, "Renaissance Era"))
    civs = c.answers("civs", "civs")
    c.equal(
        "civs lists the other civilizations",
        sorted(x["civilization"] for x in civs["civilizations"]),
        ["India", "Poland", "Russia", "Songhai", "Spain"],
    )
    settings = c.answers("game_settings", "game_settings")
    c.equal(
        "game_settings: map size, map type and pace",
        (settings["map_size"], settings["map_type"], settings["game_pace"]),
        ("Small", "ContinentsPlus", "Quick"),
    )
    options = {option["option"] for option in settings["options"]}
    c.check(
        "the save plays with quick combat and quick movement",
        {"GAMEOPTION_QUICK_COMBAT", "GAMEOPTION_QUICK_MOVEMENT"} <= options,
        sorted(options),
    )
    mods = c.answers("mods", "mods")
    c.equal(
        "mods lists Bazaar, its bootstrap and this plugin",
        sorted(without_version(m["name"]) for m in mods["mods"]),
        ["Bazaar - VMC Bootstrap (required)", "Bazaar 0.6 - Multi-DLL Mod Loader", "MCP Server (Bazaar 0.6)"],
    )
    descriptions = [m["description"] for m in mods["mods"]]
    c.check(
        "mods gives whole descriptions without markup",
        all("[" not in d and not d.endswith("...") for d in descriptions),
        descriptions,
    )
    cities = c.answers("cities", "cities")["cities"]
    c.check(
        "cities: each city says when it grows or why it does not",
        all(("turns_to_grow" in city) != ("not_growing" in city) for city in cities),
        [(city["name"], city.get("turns_to_grow"), city.get("not_growing")) for city in cities],
    )


def research_and_policies(c):
    research = c.answers("research_options", "research_options")
    c.equal("research_options: the technology being researched", research["research"]["type"], "TECH_MACHINERY")
    machinery = [t for t in research["available"] if t["type"] == "TECH_MACHINERY"]
    c.equal(
        "research_options: Machinery leads to the Printing Press",
        machinery[0].get("leads_to") if machinery else None,
        ["Printing Press (TECH_PRINTING_PRESS)"],
    )
    policies = c.answers("policy_options", "policy_options")
    c.equal(
        "policy_options: culture, the next policy's cost, and whether one can be adopted",
        (policies["culture"], policies["next_policy_cost"], policies["can_adopt_now"]),
        (274, 575, False),
    )
    c.equal("archaeology: no dig waiting", c.answers("archaeology", "archaeology")["digs_waiting"], 0)
    gunpowder_lookup = c.answers("lookup TECH_GUNPOWDER", "lookup", type="TECH_GUNPOWDER")
    c.check(
        "lookup names the technology", "Gunpowder" in json.dumps(gunpowder_lookup), json.dumps(gunpowder_lookup)[:200]
    )
    unlocks = c.answers("lookup TECH_MASONRY", "lookup", type="TECH_MASONRY")["tech"]["unlocks"]
    builds = [u for u in unlocks if u.startswith("worker build: ")]
    c.check(
        "lookup names a worker build in words, without a text key or markup",
        any("(BUILD_QUARRY)" in b for b in builds) and not any("TXT_KEY" in b or "[" in b for b in builds),
        unlocks,
    )
    parts = c.answers("map_image", "map_image")
    images = [p for p in parts if isinstance(p, dict) and "image" in p]
    c.check(
        "map_image draws a PNG",
        len(images) == 1 and images[0]["image"] == "image/png" and images[0]["data"].startswith(PNG_SIGNATURE),
        [(p["image"], len(p["data"])) for p in images],
    )
    for tool in (
        "briefing",
        "map",
        "rankings",
        "known_cities",
        "economic_overview",
        "military_overview",
        "religion_overview",
        "victory_progress",
    ):
        c.answers(tool, tool)


def culture_and_faith_in_hundredths(c):
    """Bazaar 0.6 keeps culture and faith in hundredths; the tools show them as whole numbers, rounded down."""
    lines = [[int(v) for v in line.split("\t")] for line in game_lua(HUNDREDTHS)]
    whole = tuple(v // 100 for v in lines[0])
    overview = c.answers("overview", "overview")
    c.equal(
        "overview: culture, culture per turn, faith and faith per turn are the game's hundredths rounded down",
        (overview["culture"], overview["culture_per_turn"], overview["faith"], overview["faith_per_turn"]),
        whole,
    )
    c.equal(
        "overview: each city's culture and faith per turn are the game's hundredths rounded down",
        {
            city["id"]: (city["yields_per_turn"]["culture"], city["yields_per_turn"]["faith"])
            for city in overview["cities"]
        },
        {line[0]: (line[1] // 100, line[2] // 100) for line in lines[1:]},
    )
    c.equal(
        "policy_options: culture is the game's hundredths rounded down",
        c.answers("policy_options", "policy_options")["culture"],
        whole[0],
    )
    religion = c.answers("religion_options", "religion_options")
    c.equal(
        "religion_options: faith and faith per turn are the game's hundredths rounded down",
        (religion["faith"], religion["faith_per_turn"]),
        whole[2:],
    )


def lookup(c, key, kind):
    return c.answers("lookup " + key, "lookup", type=key)[kind]


def queued(research):
    """The research queue in order: the current technology, then the rest."""
    return [research.get("current")] + [q["tech"] for q in research.get("queued_after", [])]


def game_rules(c):
    """Expected values come from the game's own database (Brave New World), not from memory. Denmark holds the seat, so
    costs are this game's (Quick pace) and upgrades are Denmark's own units."""
    c.equal(
        "lookup: Currency requires Mathematics",
        lookup(c, "TECH_CURRENCY", "tech").get("requires"),
        ["Mathematics (TECH_MATHEMATICS)"],
    )
    carolean = lookup(c, "UNIT_SWEDISH_CAROLEAN", "unit")
    c.equal(
        "lookup: the Carolean's unit type, upgrade, obsolete tech, free promotion, and the unit it replaces for Sweden",
        tuple(
            carolean.get(k)
            for k in ("unit_type", "upgrades_to", "obsolete_with", "free_promotions", "unique_to", "replaces")
        ),
        (
            "Gunpowder Units",
            ["Great War Infantry (UNIT_GREAT_WAR_INFANTRY)"],
            "Replaceable Parts (TECH_REPLACEABLE_PARTS)",
            ["March (PROMOTION_MARCH)"],
            "Sweden (CIVILIZATION_SWEDEN)",
            "Rifleman (UNIT_RIFLEMAN)",
        ),
    )
    c.equal(
        "lookup: Denmark's Swordsman upgrades to Denmark's Berserker, and Rome's Legion to Rome's Longswordsman",
        (
            lookup(c, "UNIT_SWORDSMAN", "unit").get("upgrades_to"),
            lookup(c, "UNIT_ROMAN_LEGION", "unit").get("upgrades_to"),
        ),
        (["Berserker (UNIT_DANISH_BERSERKER)"], ["Longswordsman (UNIT_LONGSWORDSMAN)"]),
    )
    gunpowder = lookup(c, "TECH_GUNPOWDER", "tech")
    tree = game_lua("print(Players[%d]:GetResearchCost(GameInfoTypes.TECH_GUNPOWDER))" % DENMARK)
    c.equal(
        "lookup gives Gunpowder's cost for Denmark in this game, as the tech tree shows it",
        (gunpowder.get("cost"), gunpowder.get("costs")),
        (int(tree[0]) if tree else None, "this game's, for your civilization"),
    )
    courthouse = lookup(c, "BUILDING_COURTHOUSE", "building")
    c.equal(
        "lookup: a Courthouse costs 4 gold a turn and needs Mathematics",
        (courthouse.get("upkeep"), courthouse.get("requires_tech")),
        (4, "Mathematics (TECH_MATHEMATICS)"),
    )
    university = lookup(c, "BUILDING_UNIVERSITY", "building")
    c.equal(
        "lookup: a University's upkeep, science bonus, scientist slots and the Library it needs",
        (
            university.get("upkeep"),
            university.get("yield_percent"),
            university.get("specialist_slots", {}).get("slots"),
            university.get("needs_in_city"),
        ),
        (2, {"science": 33}, 2, ["Library (BUILDING_LIBRARY)"]),
    )
    c.equal(
        "lookup: a Library gives half a science per citizen",
        lookup(c, "BUILDING_LIBRARY", "building").get("yields_per_citizen"),
        {"science": 0.5},
    )
    general = lookup(c, "UNIT_GREAT_GENERAL", "unit")
    c.check(
        "lookup: a Great General has no production cost to show",
        "production_cost" not in general and "costs" not in general,
        general,
    )
    walls = lookup(c, "BUILDING_WALLS", "building")
    c.equal("lookup: Walls add 5 defense and 50 hit points", (walls.get("defense"), walls.get("hit_points")), (5, 50))
    c.equal(
        "lookup: a Factory needs a Coal",
        lookup(c, "BUILDING_FACTORY", "building").get("needs_resources"),
        {"Coal (RESOURCE_COAL)": 1},
    )
    library = lookup(c, "BUILDING_GREAT_LIBRARY", "building")
    c.equal(
        "lookup: the Great Library is a world wonder that gives a Great Scientist point",
        (library.get("wonder"), library.get("great_person"), library.get("great_person_points")),
        ("world", "Great Scientist (UNIT_SCIENTIST)", 1),
    )
    c.equal(
        "lookup: the Great Wall goes obsolete with Dynamite",
        lookup(c, "BUILDING_GREAT_WALL", "building").get("obsolete_with"),
        "Dynamite (TECH_DYNAMITE)",
    )
    c.equal(
        "lookup: the Palace is a national wonder and the Writers' Guild is not a wonder",
        (
            lookup(c, "BUILDING_PALACE", "building").get("wonder"),
            lookup(c, "BUILDING_WRITERS_GUILD", "building").get("wonder"),
        ),
        ("national", None),
    )
    farm = lookup(c, "IMPROVEMENT_FARM", "improvement")
    c.equal(
        "lookup: a Farm's food, its tech, and the techs that add food with and without fresh water",
        tuple(
            farm.get(k)
            for k in ("yields", "requires_tech", "tech_bonuses_with_fresh_water", "tech_bonuses_without_fresh_water")
        ),
        (
            {"food": 1},
            "Agriculture (TECH_AGRICULTURE)",
            {"Civil Service (TECH_CIVIL_SERVICE)": {"food": 1}},
            {"Fertilizer (TECH_FERTILIZER)": {"food": 1}},
        ),
    )
    c.equal(
        "lookup: the Polder is the Netherlands' own improvement",
        lookup(c, "IMPROVEMENT_POLDER", "improvement").get("unique_to"),
        "The Netherlands (CIVILIZATION_NETHERLANDS)",
    )
    iron = lookup(c, "RESOURCE_IRON", "resource")
    c.equal(
        "lookup: Iron is strategic, revealed by Bronze Working, gives production, and a Mine connects it",
        (
            iron.get("kind"),
            iron.get("revealed_by"),
            iron.get("yields"),
            "Mine (IMPROVEMENT_MINE)" in iron.get("connected_by", []),
        ),
        ("strategic", "Bronze Working (TECH_BRONZE_WORKING)", {"production": 1}, True),
    )
    shock = lookup(c, "PROMOTION_SHOCK_2", "promotion")
    c.equal(
        "lookup: Shock II needs Shock I, for melee, mounted, gunpowder and armored units",
        (shock.get("requires_one_of"), sorted(shock.get("unit_types", []))),
        (["Shock I (PROMOTION_SHOCK_1)"], ["Armored Units", "Gunpowder Units", "Melee Units", "Mounted Units"]),
    )
    representation = lookup(c, "POLICY_REPRESENTATION", "policy")
    c.equal(
        "lookup: Representation is a Liberty policy that requires Citizenship",
        (representation.get("branch"), representation.get("requires")),
        ("Liberty (POLICY_BRANCH_LIBERTY)", ["Citizenship (POLICY_CITIZENSHIP)"]),
    )
    c.equal(
        "lookup: God of the Sea is a pantheon belief", lookup(c, "BELIEF_GOD_SEA", "belief").get("kind"), "pantheon"
    )
    grass = lookup(c, "TERRAIN_GRASS", "terrain")
    forest = lookup(c, "FEATURE_FOREST", "feature")
    c.equal(
        "lookup: grassland's and forest's yields, movement cost and defense, and a forest replacing the grassland's yields",
        (
            grass.get("yields"),
            grass.get("movement_cost"),
            forest.get("yields"),
            forest.get("replaces_terrain_yields"),
            forest.get("movement_cost"),
            forest.get("defense_percent"),
        ),
        ({"food": 2}, 1, {"food": 1, "production": 1}, True, 2, 25),
    )
    scientist = lookup(c, "SPECIALIST_SCIENTIST", "specialist")
    c.equal(
        "lookup: a Scientist's science and Great Scientist points",
        (scientist.get("yields"), scientist.get("great_person_points"), scientist.get("great_person")),
        ({"science": 3}, 3, "Great Scientist (UNIT_SCIENTIST)"),
    )
    manhattan = lookup(c, "PROJECT_MANHATTAN_PROJECT", "project")
    c.equal(
        "lookup: the Manhattan Project's cost at Quick pace, and its tech",
        (manhattan.get("production_cost"), manhattan.get("requires_tech")),
        (502, "Atomic Theory (TECH_ATOMIC_THEORY)"),
    )
    sweden = lookup(c, "CIVILIZATION_SWEDEN", "civilization")
    c.check(
        "lookup: Sweden's unique units include the Carolean, in place of the Rifleman",
        {"unit": "Carolean (UNIT_SWEDISH_CAROLEAN)", "replaces": "Rifleman (UNIT_RIFLEMAN)"}
        in sweden.get("unique_units", []),
        sweden.get("unique_units"),
    )
    c.equal(
        "lookup: Songhai's Mud Pyramid Mosque replaces the Temple",
        lookup(c, "CIVILIZATION_SONGHAI", "civilization").get("unique_buildings"),
        [{"building": "Mud Pyramid Mosque (BUILDING_MUD_PYRAMID_MOSQUE)", "replaces": "Temple (BUILDING_TEMPLE)"}],
    )
    rules = lookup(c, "RULES", "game_rules")["rules"]
    c.equal(
        "lookup RULES: city spacing, food per citizen, occupied cities' unhappiness, and city-state influence",
        tuple(
            rules.get(k)
            for k in (
                "no_new_city_within_tiles",
                "food_eaten_per_citizen",
                "unhappiness_per_occupied_citizen",
                "city_state_friends_at_influence",
                "city_state_allies_at_influence",
                "city_state_influence_change_per_turn_above_resting_point",
                "unit_heal_per_turn_in_a_city",
                "city_hit_points_healed_per_turn",
            )
        ),
        (3, 2, 1.34, 30, 60, -1, 25, 20),
    )
    c.refuses("lookup refuses a kind of key it does not know", "lookup", "unsupported key", type="WONDER_PYRAMIDS")


def every_unit_city_and_civ(c):
    units = c.answers("units", "units")["units"]
    c.equal("units lists Denmark's units", len(units), 8)
    for unit in units:
        c.answers("unit_options for %s %d" % (unit["name"], unit["id"]), "unit_options", unit_id=unit["id"])
    options = {}
    for city in (COPENHAGEN, AARHUS, KAUPANG):
        options[city] = c.answers("city_options for city %d" % city, "city_options", city_id=city)
        c.answers("city_citizens for city %d" % city, "city_citizens", city_id=city)
    buildings = options[COPENHAGEN]["buildings"]
    c.check(
        "city_options: Copenhagen's buildings show their upkeep and effect",
        any("upkeep" in b and "help" in b for b in buildings),
        [b["type"] for b in buildings],
    )
    for civ in ("India", "Russia", "Poland"):
        c.answers("deal_options with %s" % civ, "deal_options", civ=civ)
    for civ in ("Spain", "Songhai"):
        c.refuses("deal_options with %s, at war" % civ, "deal_options", "at war with them; use make_peace", civ=civ)


def deal_preview(c):
    preview = c.answers(
        "propose_deal preview: Wine for Russia's Marble",
        "propose_deal",
        civ="Russia",
        preview_only=True,
        give=[{"item": "resource", "resource": "Wine", "amount": 1}],
        get=[{"item": "resource", "resource": "Marble", "amount": 1}],
    )
    asked = sorted(
        i.get("resource", i["item"]) for i in preview["what_would_work"]["items"] if i["given_by"] == "Denmark"
    )
    c.equal(
        "propose_deal preview: whether Russia accepts, and what Denmark would have to give",
        (preview["acceptable"], asked),
        (False, ["Copper", "Horses", "Wine", "gold_per_turn"]),
    )


def refusals(c):
    c.refuses("unit_options of a unit that is not there", "unit_options", "no unit with that id", unit_id=99999)
    c.refuses("make_peace when not at war", "make_peace", "not at war", civ="Russia", preview_only=True)
    c.refuses("declare_war on a teammate", "declare_war", "you cannot declare war on them right now", civ="India")
    c.refuses("chat from the civilization on screen", "chat", "speak to the others with say", text="hello")
    c.refuses(
        "end_turn while units await orders",
        "end_turn",
        "units: a unit still awaits orders",
        summary="refused",
    )
    c.refuses(
        "set_production of a unit Denmark cannot train yet",
        "set_production",
        "cannot train UNIT_MUSKETMAN",
        city_id=COPENHAGEN,
        item="UNIT_MUSKETMAN",
    )
    c.refuses(
        "trade_route_options for a worker",
        "trade_route_options",
        "cannot start a trade route here",
        unit_id=WORKER,
    )
    c.refuses(
        "gift_gold beyond the treasury",
        "city_state_action",
        "between 1 and your gold",
        civ="Kuala Lumpur",
        action="gift_gold",
        amount=250,
    )
    c.refuses("an unknown tool", "no_such_tool", "unknown tool")


def turn_150_actions(c):
    production = c.answers(
        "set_production University in Copenhagen", "set_production", city_id=COPENHAGEN, item="BUILDING_UNIVERSITY"
    )
    c.equal("Copenhagen builds a University", production["city"]["production"]["name"], "University")
    queued = c.answers(
        "set_production appends an Amphitheater",
        "set_production",
        city_id=COPENHAGEN,
        item="BUILDING_AMPHITHEATER",
        append=True,
    )
    c.equal("the Amphitheater waits behind it", queued["city"]["production_queue_after_current"], ["Amphitheater"])
    writer = int(game_lua(WRITER_IN_AARHUS)[0])
    c.answers("the Great Writer writes a great work", "unit_action", unit_id=writer, action="create_great_work")
    titles = work_titles(c.answers("great_works", "great_works"))
    c.equal("Copenhagen's work stays where it was", titles.get("Copenhagen"), ["The Wanderer Above the Sea of Fog"])
    c.check("the new work fills Aarhus's empty slot", titles.get("Aarhus") not in (None, ["empty"]), titles)
    said, unread = wait_for_unread_message(c, "Created the great work ")
    c.check(
        "the Great Work pop-up reaches the model as a game message naming the work and its city",
        said and (titles.get("Aarhus") or [""])[0] in said and said.endswith(", now in Aarhus"),
        "the unread game messages: %s" % ("; ".join(unread) or "none"),
    )
    c.answers("acknowledge the Great Work", "acknowledge_messages")
    said, _ = wait_for_unread_message(c, "Created the great work ", seconds=0)
    c.equal("acknowledge_messages marks the Great Work message read", said, None)
    c.equal("the treasury before buying a tile", c.answers("overview", "overview")["gold"], 121)
    c.answers("buy_tile (16,15) for Copenhagen", "buy_tile", city_id=COPENHAGEN, x=16, y=15)
    c.equal("buy_tile takes the tile's price from the treasury", c.answers("overview", "overview")["gold"], 76)
    road = c.answers("the worker builds a road", "unit_action", unit_id=WORKER, action="build", build="BUILD_ROAD")
    c.equal(
        "the worker's activity names the build without markup", road["unit"]["activity"], "working: Construct a Road"
    )
    for unit, (name, action) in IDLE_UNITS.items():
        c.answers("%s %d: %s" % (name, unit, action), "unit_action", unit_id=unit, action=action)
    c.answers("log a line", "log", text="mcp_checks: turn 150 orders given")
    status, reopened_by = end_turn_and_wait(c, 150, "mcp_checks: a University, a great work, a tile and a road.")
    c.equal("Denmark's turn 151 comes", (status["civilization"], status["turn"]), ("Denmark", 151))
    c.equal("no unit reopened turn 150", reopened_by, [])


def turn_151(c):
    briefing = turn_begins(c, 151)
    c.check(
        "a city with nothing to build blocks the turn",
        briefing["end_turn_blocking"].startswith("production: a city needs a production choice"),
        briefing["end_turn_blocking"],
    )
    c.check(
        "the briefing tells of the worker the barbarians captured",
        "A civilian was captured by Barbarians!" in event_summaries(briefing),
        event_summaries(briefing),
    )
    c.answers("acknowledge_messages", "acknowledge_messages")
    answer_requests(c, briefing, [])
    reply = c.answers("discuss: ask Russia for friendship", "discuss", civ="Russia", topic="ask_friendship")
    c.check(
        "discuss gives Russia's reply, without markup",
        reply.get("their_reply") and "[" not in reply["their_reply"],
        reply,
    )
    hear_and_acknowledge(c, "Russia's leader screen reaches the model as a game message", "Russia's leader says")
    last = c.answers("the last briefing of turn 151", "briefing")
    c.for_later["turn 151 notices reported"] = notices_of_turn(last, 151)


def seats(c):
    taken = c.answers("take_seat India", "take_seat", civ="India")
    c.equal("the session now plays India", taken["playing"], "India")
    india = taken.get("your_civilization", {})
    c.equal(
        "take_seat gives the claimed civilization's leader and unique building",
        (india.get("leader"), india.get("unique_buildings")),
        ("Gandhi", [{"building": "Mughal Fort (BUILDING_MUGHAL_FORT)", "replaces": "Castle (BUILDING_CASTLE)"}]),
    )
    c.answers("chat to the teammate on screen", "chat", text="mcp_checks: India here.")
    c.answers("testing_mode on", "testing_mode", enabled=True)
    c.answers("skip_human_turn ends Denmark's turn, though Aarhus builds nothing", "skip_human_turn")
    status = wait_for_seat_turn(c, 151)
    c.equal("India's turn 151 comes", (status["civilization"], status["turn"]), ("India", 151))
    briefing = c.answers("briefing for India", "briefing")
    c.answers("acknowledge_messages for India", "acknowledge_messages")
    answer_requests(c, briefing, [])
    c.refuses(
        "end_turn with force still waits for a city with nothing to build",
        "end_turn",
        "production: a city needs a production choice",
        summary="refused",
        force=True,
    )
    c.answers("set_production Wealth in Delhi", "set_production", city_id=DELHI, item="PROCESS_WEALTH")
    c.answers("end_turn for India", "end_turn", summary="mcp_checks: India passes.", force=True)
    release_seat(c, "India")
    c.answers("take_seat human", "take_seat", civ="human")
    c.answers("testing_mode off", "testing_mode", enabled=False)
    status = wait_for_turn(c, 152)
    c.equal("Denmark's turn 152 comes", (status["civilization"], status["turn"]), ("Denmark", 152))


def turn_152(c):
    briefing = turn_begins(c, 152)
    since_151 = c.answers("briefing since turn 151", "briefing", since_turn=151)
    reported = c.for_later["turn 151 notices reported"]
    c.check("turn 151's last briefing reported notices to leave out", reported, reported)
    c.equal(
        "the briefing shows the turn 151 notices that came after turn 151's last briefing, and only those",
        notices_of_turn(briefing, 151),
        [n for n in notices_of_turn(since_151, 151) if n not in reported],
    )
    hear_and_acknowledge(c, "Machinery's pop-up reaches the model", "Researched Machinery")
    cities = [
        item["given_by"]
        for r in briefing["diplomacy_requests"]
        if r["from"] == "Songhai"
        for item in r.get("deal", {}).get("items", [])
        if item["item"] == "city"
    ]
    c.equal("Songhai's peace offer asks for two of Denmark's cities", cities, ["Denmark", "Denmark"])
    answer_requests(c, briefing, [("Songhai", "deal_offer")], "decline")
    c.answers("acknowledge_messages after the answer", "acknowledge_messages")
    research_queue(c)
    c.answers("set_production Caravan in Aarhus", "set_production", city_id=AARHUS, item="UNIT_CARAVAN")
    queued = c.answers(
        "set_production appends a University", "set_production", city_id=AARHUS, item="BUILDING_UNIVERSITY", append=True
    )
    c.equal(
        "Aarhus builds the Caravan, then the University",
        (queued["city"]["production"]["name"], queued["city"]["production_queue_after_current"]),
        ("Caravan", ["University"]),
    )
    c.equal("Lua gives Denmark an army", [int(i) for i in game_lua(ARMY)], [KNIGHT, BERSERKER, SWORDSMAN])
    c.refuses(
        "sleep for a berserker sharing its city with a knight",
        "unit_action",
        "same kind shares this tile",
        unit_id=BERSERKER,
        action="sleep",
    )
    c.refuses(
        "attack from too far away", "attack", "need the unit adjacent", unit_id=BERSERKER, x=16, y=14, preview_only=True
    )
    c.answers("the berserker moves next to the pikeman", "move_unit", unit_id=BERSERKER, x=15, y=13)
    preview = c.answers("attack preview on the pikeman", "attack", unit_id=BERSERKER, x=16, y=14, preview_only=True)
    c.equal("the preview gives the game's estimate", preview["estimate"]["expected_damage_to_target"], 29)
    hit = c.answers("the berserker attacks", "attack", unit_id=BERSERKER, x=16, y=14)
    c.equal("the attack's outcome", (hit["target_hp"], hit["your_hp"]), (45, 77))
    fired = c.answers("city_attack: Copenhagen bombards the pikeman", "city_attack", city_id=COPENHAGEN, x=16, y=14)
    c.equal("the bombardment's outcome", (fired["target_hp_before"], fired["target_hp"]), (45, 18))
    moved = c.answers("the knight moves next to the pikeman", "move_unit", unit_id=KNIGHT, x=16, y=13)
    c.equal("the move used the knight's moves", moved["moves_left"], 0)
    c.refuses("attack with no moves left", "attack", "no moves left", unit_id=KNIGHT, x=16, y=14)
    c.refuses(
        "make_peace with a city-state whose ally is at war with Denmark",
        "city_state_action",
        "peace is not possible yet",
        civ="Cahokia",
        action="make_peace",
    )
    spy = c.answers("move_spy: Helle to Cahokia", "move_spy", spy_index=0, x=55, y=20)
    c.equal("move_spy: Helle travels to Cahokia", spy["travelling_to"], "Cahokia")
    citizens = c.answers(
        "city_specialist: a scientist in Copenhagen",
        "city_specialist",
        city_id=COPENHAGEN,
        building="BUILDING_UNIVERSITY",
    )
    scientists = [s["count"] for s in citizens["citizens"]["specialists"] if s["type"] == "BUILDING_UNIVERSITY"]
    c.equal("city_specialist: Copenhagen has one scientist", scientists, [1])
    c.refuses(
        "city_work_tile on a tile the barbarians blockade",
        "city_work_tile",
        "cannot work that tile",
        city_id=COPENHAGEN,
        x=16,
        y=15,
    )
    locked = c.answers("city_work_tile: lock a hill", "city_work_tile", city_id=COPENHAGEN, x=15, y=14)
    c.equal("city_work_tile locks the tile", (locked["locked"], locked["now_worked"]), (True, True))
    c.refuses(
        "set_city_focus with an unknown focus",
        "set_city_focus",
        "use one of default, food",
        city_id=KAUPANG,
        focus="nonsense",
    )
    focus = c.answers("set_city_focus food in Kaupang", "set_city_focus", city_id=KAUPANG, focus="food")
    c.equal("Kaupang focuses on food", focus["city"]["focus"], "food")
    copper = [{"item": "resource", "resource": "Copper", "amount": 1}]
    iron = [{"item": "resource", "resource": "Iron", "amount": 2}]
    preview = c.answers(
        "propose_deal preview: Copper for Poland's Iron",
        "propose_deal",
        civ="Poland",
        preview_only=True,
        give=copper,
        get=iron,
    )
    c.equal("Poland would accept", preview["acceptable"], True)
    c.answers("propose_deal: Copper for Poland's Iron", "propose_deal", civ="Poland", give=copper, get=iron)
    hear_and_acknowledge(c, "Poland's leader answers the deal", "Poland's leader says: Your offer is generous")
    briefing = c.answers("briefing with Iron", "briefing")
    c.check(
        "the briefing offers the swordsman's upgrade now that Denmark has Iron",
        "upgrade: Swordsman (id %d) can upgrade to Berserker for 70 gold (upgrade_unit)" % SWORDSMAN
        in briefing["decisions_pending"],
        briefing["decisions_pending"],
    )
    c.check(
        "the briefing warns of the locked hill's hunger",
        any("starvation: Copenhagen loses 1 food per turn" in w for w in briefing["warnings"]),
        briefing["warnings"],
    )
    upgraded = c.answers("upgrade_unit: the Swordsman to a Berserker", "upgrade_unit", unit_id=SWORDSMAN)
    c.equal(
        "the Swordsman became a Berserker, for gold",
        (upgraded["unit"]["type"], upgraded["unit"]["id"], upgraded["gold_spent"]),
        ("UNIT_DANISH_BERSERKER", BERSERKER_AARHUS, 70),
    )
    reset = c.answers("city_work_tile on the city's own tile", "city_work_tile", city_id=COPENHAGEN, x=15, y=12)
    c.equal(
        "the city's own tile resets the city",
        reset.get("reset"),
        "all tiles and specialists back to automatic assignment",
    )
    c.refuses(
        "move_unit onto a teammate's unit",
        "move_unit",
        "India's Worker stands on that tile",
        unit_id=MISSIONARY_EAST,
        x=48,
        y=26,
    )
    sent = c.answers("move_unit: the missionary heads for Delhi", "move_unit", unit_id=MISSIONARY_EAST, x=47, y=26)
    c.equal(
        "move_unit: a multi-turn move that has begun", (sent["estimated_turns_total"], sent["now_at"]), (7, "(55,13)")
    )
    automated = c.answers(
        "automate_work hands a worker to the game", "unit_action", unit_id=WORKER_2, action="automate_work"
    )
    c.check("automate_work warns what the game's AI may do", "warning" in automated, automated)
    pledged = c.answers(
        "pledge_protection to Florence", "city_state_action", civ="Florence", action="pledge_protection"
    )
    c.equal("Denmark protects Florence", pledged["city_state"]["protected_by_you"], True)
    _, reopened_by = end_turn_and_wait(c, 152)
    c.equal(
        "a missionary stopped short of its goal reopened turn 152",
        reopened_by,
        ["Missionary %d at (26,20)" % MISSIONARY_WEST],
    )


def research_queue(c):
    c.refuses("set_research a known technology", "set_research", "you already know Machinery", tech="TECH_MACHINERY")
    before = c.answers("research_options before a preview", "research_options")["research"]
    preview = c.answers("set_research Rifling, preview only", "set_research", tech="TECH_RIFLING", preview_only=True)
    would_be = preview.get("research_would_be", {})
    tree = game_lua(
        "for _, t in ipairs({'TECH_ECONOMICS', 'TECH_GUNPOWDER', 'TECH_METALLURGY', 'TECH_RIFLING'}) do"
        " print(Players[%d]:GetResearchTurnsLeft(GameInfoTypes[t], true)) end" % DENMARK
    )
    path = ["Printing Press", "Economics", "Gunpowder", "Metallurgy", "Rifling"]
    c.equal(
        "a preview shows the path to Rifling, with each queued technology's turns as the tech tree shows them",
        (queued(would_be), [q.get("turns") for q in would_be.get("queued_after", [])]),
        (path, [int(t) for t in tree]),
    )
    after = c.answers("research_options after a preview", "research_options")["research"]
    c.equal("the preview changed nothing", after, before)
    far = c.answers("set_research Rifling, further down the tree", "set_research", tech="TECH_RIFLING")["research"]
    c.equal("set_research queues the path to Rifling", queued(far), path)
    c.answers(
        "set_research Printing Press, preview only", "set_research", tech="TECH_PRINTING_PRESS", preview_only=True
    )
    c.equal(
        "a preview leaves the queue to Rifling as it was",
        queued(c.answers("research_options after a second preview", "research_options")["research"]),
        path,
    )
    c.answers("set_research Metallurgy", "set_research", tech="TECH_METALLURGY")
    added = c.answers("set_research adds Rifling", "set_research", tech="TECH_RIFLING", add_to_queue=True)["research"]
    c.equal(
        "add_to_queue puts Rifling, and Economics it still needs, after Metallurgy",
        queued(added),
        ["Gunpowder", "Printing Press", "Metallurgy", "Economics", "Rifling"],
    )
    c.refuses(
        "add_to_queue a technology already queued",
        "set_research",
        "already in your research queue",
        tech="TECH_ECONOMICS",
        add_to_queue=True,
    )
    research = c.answers("set_research Printing Press", "set_research", tech="TECH_PRINTING_PRESS")
    c.equal("Printing Press is researched", research["research"]["current"], "Printing Press")
    c.check(
        "choosing Printing Press, already queued, clears the rest of the queue",
        "queued_after" not in research["research"],
        research,
    )


def turn_153(c):
    briefing = turn_begins(c, 153)
    c.equal("one city-state is at war with Denmark", briefing["diplomacy"].get("city_states_at_war_with_you"), 1)
    c.equal(
        "the requests from other leaders",
        [(r["from"], r["kind"]) for r in briefing["diplomacy_requests"]],
        [("Poland", "friendship_offer"), ("Spain", "deal_offer")],
    )
    peace = request_from(briefing, "Spain", "deal_offer")
    c.equal("Spain offers peace and nothing else", {i["item"] for i in peace["deal"]["items"]}, {"peace_treaty"})
    friendship = request_from(briefing, "Poland", "friendship_offer")
    c.answers(
        "respond_to_request: accept Poland's friendship", "respond_to_request", id=friendship["id"], choice="accept"
    )
    hear_and_acknowledge(c, "Poland's leader answers the friendship", "Poland's leader says: That is good to hear.")
    made = c.answers("respond_to_request: accept Spain's peace", "respond_to_request", id=peace["id"], choice="accept")
    c.equal("Denmark is at peace with Spain", made["relations"]["at_war"], False)
    hear_and_acknowledge(c, "Spain's leader answers the peace", "Spain's leader says: That deal will work.")
    c.check(
        "the briefing tells of the peace",
        "You have made peace with Isabella/Askia!" in event_summaries(c.answers("briefing at peace", "briefing")),
    )
    cahokia = c.answers("make_peace with Cahokia", "city_state_action", civ="Cahokia", action="make_peace")
    c.equal("Cahokia is at peace again", cahokia["city_state"]["status"], "neutral")
    artist = int(game_lua(GREAT_ARTIST)[0])
    c.refuses("adopt_policy without the culture", "adopt_policy", "not enough culture", policy="POLICY_ARTISTIC_GENIUS")
    c.answers("the Great Artist starts a Golden Age", "unit_action", unit_id=artist, action="golden_age")
    briefing = c.answers("briefing in the Golden Age", "briefing")
    c.check(
        "the briefing counts the Golden Age's turns",
        briefing["economy"].get("golden_age_turns_left", 0) > 0,
        briefing["economy"],
    )
    c.equal("no city-state is at war with Denmark", briefing["diplomacy"].get("city_states_at_war_with_you", 0), 0)
    c.answers("the berserker follows the pikeman", "move_unit", unit_id=BERSERKER, x=16, y=15)
    c.answers("the knight follows the pikeman", "move_unit", unit_id=KNIGHT, x=15, y=15)
    preview = c.answers("attack preview with no moves left", "attack", unit_id=KNIGHT, x=16, y=16, preview_only=True)
    c.check("the preview says the unit must wait", "no moves left" in preview.get("note", ""), preview)
    c.refuses(
        "move_unit into a city-state's city",
        "move_unit",
        "cannot enter that terrain",
        unit_id=MISSIONARY_WEST,
        x=3,
        y=28,
        preview_only=True,
    )
    c.refuses(
        "move_unit to an unexplored tile",
        "move_unit",
        "unexplored",
        unit_id=MISSIONARY_WEST,
        x=4,
        y=28,
        preview_only=True,
    )
    c.answers("the missionary heads for Florence", "move_unit", unit_id=MISSIONARY_WEST, x=4, y=27)
    c.answers("the Aarhus berserker fortifies", "unit_action", unit_id=BERSERKER_AARHUS, action="fortify")
    end_turn_and_wait(c, 153)


def turn_154(c):
    turn_begins(c, 154)
    c.answers("the knight moves next to the pikeman", "move_unit", unit_id=KNIGHT, x=16, y=17)
    hit = c.answers("the knight finishes the pikeman", "attack", unit_id=KNIGHT, x=16, y=18)
    c.equal("the pikeman is destroyed", (hit.get("target_destroyed"), hit["your_hp"]), (True, 80))
    units = c.answers("units after the pikeman", "units")["units"]
    workers = [u["id"] for u in units if u["type"] == "UNIT_WORKER" and (u["x"], u["y"]) == (16, 18)]
    c.equal("the knight takes back Denmark's worker", workers, [RECAPTURED_WORKER])
    options = c.answers("trade_route_options for the cargo ship", "trade_route_options", unit_id=CARGO_SHIP)
    c.check(
        "trade_route_options offers Madrid",
        any(d["city"] == "Madrid" and d["type"] == "international" for d in options["destinations"]),
        options["destinations"],
    )
    route = c.answers(
        "establish_trade_route to Madrid", "establish_trade_route", unit_id=CARGO_SHIP, x=39, y=19, type="international"
    )
    c.equal("the route goes to Madrid", route["route_to"], "Madrid")
    c.refuses(
        "trade_route_options for a cargo ship already on a route",
        "trade_route_options",
        "no unit with that id",
        unit_id=CARGO_SHIP,
    )
    c.answers("set_production Monument in Kaupang", "set_production", city_id=KAUPANG, item="BUILDING_MONUMENT")
    c.answers("the missionary heads for Barcelona", "move_unit", unit_id=MISSIONARY_WEST, x=33, y=20)
    c.answers("the spearman fortifies", "unit_action", unit_id=SPEARMAN, action="fortify")
    c.answers("the berserker heals", "unit_action", unit_id=BERSERKER, action="heal")
    c.refuses("fortify a knight", "unit_action", "cannot fortify; use sleep", unit_id=KNIGHT, action="fortify")
    c.answers("the knight sleeps", "unit_action", unit_id=KNIGHT, action="sleep")
    c.answers("the worker sleeps", "unit_action", unit_id=RECAPTURED_WORKER, action="sleep")
    end_turn_and_wait(c, 154)


def turn_155(c):
    turn_begins(c, 155)
    c.refuses(
        "buy into a city tile another unit of that kind holds",
        "buy",
        "already stands on the city tile",
        city_id=AARHUS,
        item="UNIT_PIKEMAN",
    )
    bought = c.answers("buy a Missionary with faith", "buy", city_id=KAUPANG, item="UNIT_MISSIONARY", with_faith=True)
    c.equal("the Missionary's price in faith", bought["faith_spent"], 160)
    c.equal(
        "the faith left is the game's hundredths rounded down",
        bought["faith"],
        int(game_lua("print(Players[%d]:GetFaithTimes100())" % DENMARK)[0]) // 100,
    )
    c.refuses("move_unit with no path", "move_unit", "no path", unit_id=MISSIONARY, x=38, y=19, preview_only=True)
    preview = c.answers(
        "move_unit preview for a unit bought this turn", "move_unit", unit_id=MISSIONARY, x=38, y=20, preview_only=True
    )
    c.check(
        "the preview says to give the order next turn", "give the order next turn" in preview.get("note", ""), preview
    )
    c.answers("the worker heads home", "move_unit", unit_id=RECAPTURED_WORKER, x=15, y=12)
    end_turn_and_wait(c, 155)


def turn_156(c):
    turn_begins(c, 156)
    hit = c.answers("the knight attacks the brute", "attack", unit_id=KNIGHT, x=16, y=19)
    c.equal("the brute is destroyed", (hit.get("target_destroyed"), hit["your_hp"]), (True, 82))
    c.answers("the berserker heads for the camp", "move_unit", unit_id=BERSERKER, x=15, y=20)
    sent = c.answers("the new missionary heads for Madrid", "move_unit", unit_id=MISSIONARY, x=38, y=20)
    c.equal("the missionary's journey", sent["estimated_turns_total"], 9)
    c.answers("the knight heals", "unit_action", unit_id=KNIGHT, action="heal")
    end_turn_and_wait(c, 156)


def turn_157(c):
    briefing = turn_begins(c, 157)
    c.check(
        "the briefing says the knight can be promoted",
        "promotion: Knight (id %d) can be promoted (unit_options, promote_unit)" % KNIGHT
        in briefing["decisions_pending"],
        briefing["decisions_pending"],
    )
    options = c.answers("unit_options for the knight", "unit_options", unit_id=KNIGHT)
    c.equal(
        "unit_options lists the promotions",
        [p["type"] for p in options.get("promotions_available", [])],
        ["PROMOTION_INSTA_HEAL", "PROMOTION_SHOCK_1", "PROMOTION_DRILL_1"],
    )
    promoted = c.answers("promote_unit Shock I", "promote_unit", unit_id=KNIGHT, promotion="PROMOTION_SHOCK_1")
    c.equal("the knight reaches level 2", promoted["unit"]["level"], 2)
    c.answers("set_production Bank in Copenhagen", "set_production", city_id=COPENHAGEN, item="BUILDING_BANK")
    c.answers(
        "move_great_work into Copenhagen's new Amphitheater",
        "move_great_work",
        from_city_id=AARHUS,
        from_building="BUILDING_AMPHITHEATER",
        from_slot=0,
        to_city_id=COPENHAGEN,
        to_building="BUILDING_AMPHITHEATER",
        to_slot=0,
    )
    titles = work_titles(c.answers("great_works after the move", "great_works"))
    c.equal(
        "the writing moved to Copenhagen",
        (titles["Copenhagen"], titles["Aarhus"]),
        (["The Wanderer Above the Sea of Fog", "Martin Fierro"], ["empty"]),
    )
    c.refuses(
        "enhance_religion with no enhancement waiting",
        "enhance_religion",
        "no enhancement is waiting",
        beliefs=["BELIEF_FEED_WORLD", "BELIEF_RELIQUARY"],
    )
    c.answers("the knight moves beside the camp", "move_unit", unit_id=KNIGHT, x=16, y=20)
    hit = c.answers("the knight attacks the camp", "attack", unit_id=KNIGHT, x=15, y=21)
    c.equal("the knight's attack", (hit["target_hp"], hit["your_hp"]), (73, 53))
    c.answers("end_turn 157", "end_turn", summary="mcp_checks: turn 157.")
    status = wait_for_turn(c, 157)
    c.equal("the missionary's and the berserker's arrivals reopen turn 157", status["turn"], 157)
    c.answers("acknowledge_messages", "acknowledge_messages")
    missionary = c.answers("unit_options for the missionary", "unit_options", unit_id=MISSIONARY_WEST)
    c.equal(
        "the missionary can spread the religion", missionary["actions"], ["sleep", "skip", "alert", "spread_religion"]
    )
    c.answers(
        "the missionary spreads Buddhism in Barcelona", "unit_action", unit_id=MISSIONARY_WEST, action="spread_religion"
    )
    hit = c.answers("the berserker attacks the camp", "attack", unit_id=BERSERKER, x=15, y=21)
    c.equal("the camp's swordsman weakens", (hit["target_hp"], hit["your_hp"]), (33, 75))
    end_turn_and_wait(c, 157)


def turn_158(c):
    briefing = turn_begins(c, 158)
    promotion_due = "unit_promotion: a unit can be promoted (unit_options / promote_unit)"
    c.equal("a unit's promotion blocks the turn", briefing["end_turn_blocking"], promotion_due)
    options = c.answers("unit_options for the berserker", "unit_options", unit_id=BERSERKER)
    c.equal(
        "unit_options lists the camp's swordsman as a target",
        [(t["unit"], t["x"], t["y"]) for t in options.get("attack_targets", [])],
        [("Swordsman", 15, 21)],
    )
    c.answers("promote_unit Drill I", "promote_unit", unit_id=BERSERKER, promotion="PROMOTION_DRILL_1")
    c.equal("the treasury before the camp", c.answers("overview before the camp", "overview")["gold"], 70)
    hit = c.answers("the berserker takes the camp", "attack", unit_id=BERSERKER, x=15, y=21)
    c.equal("the camp's swordsman is destroyed", (hit.get("target_destroyed"), hit["your_hp"]), (True, 59))
    hear_and_acknowledge(c, "the camp's gold reaches the model", "Cleared a barbarian camp: +16 gold")
    c.equal("the camp's gold arrived", c.answers("overview after the camp", "overview")["gold"], 86)
    c.answers("the missionary spreads Buddhism again", "unit_action", unit_id=MISSIONARY_WEST, action="spread_religion")
    c.answers("the worker works on its own", "unit_action", unit_id=RECAPTURED_WORKER, action="automate_work")
    c.answers("the knight heals", "unit_action", unit_id=KNIGHT, action="heal")
    end_turn_and_wait(c, 158)


def turn_159(c):
    briefing = turn_begins(c, 159)
    c.check(
        "the Golden Age's end is in the briefing",
        "Your Golden Age ends." in event_summaries(briefing),
        event_summaries(briefing),
    )
    c.equal(
        "the requests from other leaders",
        [(r["from"], r["kind"]) for r in briefing["diplomacy_requests"]],
        [("Poland", "deal_offer"), ("Songhai", "deal_offer")],
    )
    c.answers(
        "respond_to_request: decline Poland's offer",
        "respond_to_request",
        id=request_from(briefing, "Poland", "deal_offer")["id"],
        choice="decline",
    )
    c.answers(
        "respond_to_request: accept Songhai's Iron",
        "respond_to_request",
        id=request_from(briefing, "Songhai", "deal_offer")["id"],
        choice="accept",
    )
    hear_and_acknowledge(
        c, "Songhai's leader answers the accepted offer", "Songhai's leader says: That deal will work."
    )
    spent = c.answers("the missionary's last spread", "unit_action", unit_id=MISSIONARY_WEST, action="spread_religion")
    c.equal("unit_action says the missionary is gone", spent.get("unit_gone"), "the Missionary is gone")
    c.answers("the berserker heals", "unit_action", unit_id=BERSERKER, action="heal")
    end_turn_and_wait(c, 159)


def turn_160(c):
    briefing = turn_begins(c, 160)
    hear_and_acknowledge(c, "the Who's Winning screen reaches the model", "Who's Winning")
    texts = [e["text"] for e in briefing["events"]]
    c.check(
        "notification texts lose their markup, icons leave a space, and blank lines no repeated '; '",
        all("[" not in t and "; ;" not in t for t in texts) and any("(+3 Happiness)" in t for t in texts),
        texts,
    )
    c.equal(
        "two offers to renew old deals wait",
        [(r["from"], r["turn"]) for r in briefing["diplomacy_requests"]],
        [("Poland", 159), ("Spain", 160)],
    )
    c.answers("set_production Scout in Kaupang", "set_production", city_id=KAUPANG, item="UNIT_SCOUT")
    bought = c.answers("buy the Scout with gold", "buy", city_id=KAUPANG, item="UNIT_SCOUT")
    c.equal("the Scout's price in gold", bought["gold_spent"], 100)
    end_turn_and_wait(c, 160)


def turn_161(c):
    briefing = turn_begins(c, 161)
    c.equal(
        "a policy to adopt blocks the turn",
        briefing["end_turn_blocking"],
        "policy: you can adopt a social policy (policy_options / adopt_policy)",
    )
    hear_and_acknowledge(c, "Printing Press's pop-up reaches the model", "Researched Printing Press")
    offers = {r["turn"]: r for r in briefing["diplomacy_requests"]}
    c.equal(
        "three offers want Denmark's Incense",
        [(r["from"], r["turn"]) for r in briefing["diplomacy_requests"]],
        [("Poland", 159), ("Spain", 160), ("Spain", 161)],
    )
    accepted = c.answers("accept Spain's new offer", "respond_to_request", id=offers[161]["id"], choice="accept")
    withdrawn = "Spain withdrew request #%d (deal_offer): Spain already has Incense" % offers[160]["id"]
    c.equal("the offer Spain no longer needs is withdrawn", accepted.get("also_withdrawn"), [withdrawn])
    said, unread = wait_for_unread_message(c, "Spain's leader says: That deal will work.")
    c.check("Spain's leader answers the accepted offer", said, unread)
    hear_and_acknowledge(c, "a withdrawn offer reaches the model", withdrawn)
    c.answers("decline Poland's renewal", "respond_to_request", id=offers[159]["id"], choice="decline")
    opened = c.answers("adopt_policy opens Rationalism", "adopt_policy", policy="POLICY_BRANCH_RATIONALISM")
    c.equal("the branch opens", opened["result"], "branch opened")
    c.answers("set_research Astronomy", "set_research", tech="TECH_ASTRONOMY")
    spy = c.answers("spies in Cahokia", "spies")["spies"][0]
    c.equal(
        "spies: Helle rigs Cahokia's elections",
        (spy["city"], spy["state"], spy["coup_chance_percent"]),
        ("Cahokia", "rigging elections", 84),
    )
    coup = c.answers("stage_coup in Cahokia", "stage_coup", spy_index=0)
    c.equal("the coup succeeds", coup["succeeded"], True)
    c.answers("set_production Granary in Kaupang", "set_production", city_id=KAUPANG, item="BUILDING_GRANARY")
    c.refuses("sleep for a scout", "unit_action", "combat units fortify instead", unit_id=SCOUT, action="sleep")
    c.answers("the scout fortifies", "unit_action", unit_id=SCOUT, action="fortify")
    c.refuses(
        "demand what Songhai cannot give",
        "demand",
        "does not allow gold_per_turn given by Songhai",
        civ="Songhai",
        get=[{"item": "gold_per_turn", "amount": 2}],
    )
    demand = c.answers("demand tribute from Spain", "demand", civ="Spain", get=[{"item": "gold_per_turn", "amount": 2}])
    c.equal("Spain refuses", demand["response"], "refused: they do not fear you")
    hear_and_acknowledge(
        c,
        "Spain's leader answers the demand",
        "Spain's leader says: Haha! You are not strong enough to make such demands",
    )
    end_turn_and_wait(c, 161)


def turn_162(c):
    briefing = turn_begins(c, 162)
    c.equal(
        "the World Congress's proposals block the turn",
        briefing["end_turn_blocking"],
        "league_proposals: the World Congress wants proposals (congress / propose_resolution)",
    )
    hear_and_acknowledge(c, "the World Congress's founding reaches the model", "The World Congress was founded")
    congress = c.answers("congress after its founding", "congress")
    c.equal(
        "congress: the host, the proposals and when it meets",
        (congress["host"], [p["name"] for p in congress["proposals_awaiting_votes"]], congress["turns_until_session"]),
        ("Denmark", ["ENACT: Ban Luxury: Spices"], 20),
    )
    choices = [ch["text"] for p in congress["proposals_awaiting_votes"] for ch in p["vote_choices"]]
    c.check("congress names the vote choices without markup", choices and all("[" not in t for t in choices), choices)
    c.refuses(
        "vote_resolution before the session",
        "vote_resolution",
        "votes when it meets, in 20 turns",
        resolution_id=1,
        choice=0,
        votes=1,
    )
    c.refuses("abstain before the session", "abstain", "votes when it meets")
    proposed = c.answers(
        "propose_resolution: Buddhism as the World Religion",
        "propose_resolution",
        resolution="RESOLUTION_WORLD_RELIGION",
        choice="Buddhism",
    )
    c.equal("the proposal is made", proposed.get("proposed"), "World Religion")
    c.refuses(
        "propose_resolution with no proposal of Denmark's left",
        "propose_resolution",
        "cannot propose now",
        resolution="RESOLUTION_PLAYER_EMBARGO",
        choice="Spain",
    )
    hit = c.answers("the eastern spearman attacks the hand-axe", "attack", unit_id=SPEARMAN_EAST, x=54, y=25)
    c.equal("the hand-axe is hurt", (hit["target_hp"], hit["your_hp"]), (61, 76))
    end_turn_and_wait(c, 162)


def turn_163(c):
    briefing = turn_begins(c, 163)
    statement = request_from(briefing, "Russia", "statement")
    c.equal("a statement can only be acknowledged", statement["choices"], "acknowledge")
    c.check("leaders' requests carry no markup", "[" not in statement["message"], statement["message"])
    c.answers("acknowledge Russia's statement", "respond_to_request", id=statement["id"], choice="acknowledge")
    hit = c.answers("the eastern spearman attacks the hand-axe again", "attack", unit_id=SPEARMAN_EAST, x=54, y=25)
    c.equal("the hand-axe weakens", (hit["target_hp"], hit["your_hp"]), (30, 55))
    options = c.answers("trade_route_options for the caravan", "trade_route_options", unit_id=CARAVAN)
    c.equal("no city is in the caravan's reach", options["destinations"], [])
    c.refuses(
        "move_unit across water for a caravan", "move_unit", "cannot enter that terrain", unit_id=CARAVAN, x=15, y=12
    )
    c.answers("the caravan sleeps", "unit_action", unit_id=CARAVAN, action="sleep")
    c.answers("the knight sleeps", "unit_action", unit_id=KNIGHT, action="sleep")
    end_turn_and_wait(c, 163)


def turn_164(c):
    turn_begins(c, 164)
    relations = c.answers("discuss: denounce Songhai", "discuss", civ="Songhai", topic="denounce")["relations"]
    c.equal("the relations show Denmark's denouncement", relations.get("you_denounced_them"), True)
    met = c.answers("briefing after the denouncement", "briefing")["diplomacy"]["civilizations_met"]
    c.equal(
        "the briefing shows Denmark's denouncement",
        [m["civilization"] for m in met if m.get("you_denounced_them")],
        ["Songhai"],
    )
    hear_and_acknowledge(
        c, "Songhai's leader answers the denouncement", "Songhai's leader says: You have sullied your reputation"
    )
    c.refuses(
        "bully_gold without the military to back it",
        "city_state_action",
        "cannot be bullied for gold now",
        civ="Florence",
        action="bully_gold",
    )
    c.refuses(
        "city_attack with no enemy in range", "city_attack", "no enemy is within its range", city_id=AARHUS, x=11, y=13
    )
    preview = c.answers(
        "attack preview on the hand-axe", "attack", unit_id=SPEARMAN_EAST, x=54, y=25, preview_only=True
    )
    c.equal("the preview gives the game's estimate", preview["estimate"]["expected_damage_to_target"], 36)
    hit = c.answers("the eastern spearman finishes the hand-axe", "attack", unit_id=SPEARMAN_EAST, x=54, y=25)
    c.equal(
        "the hand-axe dies and the spearman takes its tile",
        (hit.get("target_destroyed"), hit["your_hp"], hit["now_at"]),
        (True, 37, "(54,25)"),
    )
    said, unread = wait_for_unread_message(
        c, "Captured a Settler (unit id %d) that belonged to India" % CAPTURED_SETTLER
    )
    c.check(
        "the capture of India's settler reaches the model, saying only a human can give it back",
        said and "only a human can answer there" in said,
        said or unread,
    )
    c.equal("the game asks on screen whether to give it back", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["true"])
    c.answers("acknowledge the capture", "acknowledge_messages")
    spy = c.answers("move_spy to a city named by civilization", "move_spy", spy_index=0, civ="Songhai", city="Gao")
    c.equal("Helle travels to Gao", spy["travelling_to"], "Gao")
    c.refuses(
        "move_unit onto the unit of a civilization at peace",
        "move_unit",
        "Spain's Great Artist stands on that tile",
        unit_id=MISSIONARY,
        x=38,
        y=19,
    )
    c.refuses(
        "move_unit for a unit captured this turn",
        "move_unit",
        "no moves left this turn",
        unit_id=CAPTURED_SETTLER,
        x=50,
        y=21,
    )
    c.answers("the berserker fortifies", "unit_action", unit_id=BERSERKER, action="fortify")
    c.answers("the missionary sleeps", "unit_action", unit_id=MISSIONARY, action="sleep")
    incense = [{"item": "resource", "resource": "Incense", "amount": 1}]
    copper = [{"item": "resource", "resource": "Copper", "amount": 1}]
    gold_400, gold_200 = [{"item": "gold", "amount": 400}], [{"item": "gold", "amount": 200}]
    preview = c.answers(
        "propose_deal preview: Incense for 400 gold",
        "propose_deal",
        civ="Poland",
        give=incense,
        get=gold_400,
        preview_only=True,
    )
    c.equal("Poland would not pay 400 gold for Incense alone", preview["acceptable"], False)
    c.answers(
        "propose_deal: Incense and Copper for 400 gold",
        "propose_deal",
        civ="Poland",
        give=incense + copper,
        get=gold_400,
    )
    hear_and_acknowledge(c, "Poland's leader answers the deal", "Poland's leader says: That will do.")
    c.refuses(
        "propose_deal: Incense that Denmark has traded away",
        "propose_deal",
        "the game does not allow Incense given by Denmark",
        civ="Poland",
        give=incense,
        get=gold_200,
    )
    game_lua(GOLD % 50)
    bought = c.answers("buy a Granary in Kaupang", "buy", city_id=KAUPANG, item="BUILDING_GRANARY")
    c.equal("the Granary's price in gold", bought["gold_spent"], 250)
    c.refuses(
        "end_turn while a bought building leaves Kaupang idle",
        "end_turn",
        "a city needs a production choice",
        summary="refused",
    )
    wealth = c.answers("set_production Wealth in Kaupang", "set_production", city_id=KAUPANG, item="PROCESS_WEALTH")
    c.equal("a process has no cost or turns", sorted(wealth["city"]["production"]), ["name", "ongoing"])
    end_turn_and_wait(c, 164)


def turn_165(c):
    briefing = turn_begins(c, 165)
    c.equal(
        "units_gone names the missionary lost to attrition",
        briefing.get("units_gone_since_last_turn"),
        ["Missionary (id %d) at (38,20)" % MISSIONARY],
    )
    c.equal(
        "units_appeared names the captured settler",
        briefing.get("units_appeared_since_last_turn"),
        ["Settler (id %d) at (54,25)" % CAPTURED_SETTLER],
    )
    embassy = request_from(briefing, "Spain", "deal_offer")
    relations = c.answers(
        "respond_to_request: accept Spain's embassies", "respond_to_request", id=embassy["id"], choice="accept"
    )["relations"]
    c.equal(
        "embassies both ways",
        (relations["our_embassy_with_them"], relations["their_embassy_with_us"]),
        (True, True),
    )
    hear_and_acknowledge(c, "Spain's leader answers the embassies", "Spain's leader says: That will do.")
    c.answers("the settler heads for a city site", "move_unit", unit_id=CAPTURED_SETTLER, x=50, y=21)
    c.answers("the eastern spearman goes with it", "move_unit", unit_id=SPEARMAN_EAST, x=50, y=21)
    end_turn_and_wait(c, 165)


def turn_166(c):
    turn_begins(c, 166)
    end_turn_and_wait(c, 166)


def turn_167(c):
    turn_begins(c, 167)
    hear_and_acknowledge(c, "the Great Prophet's pop-up reaches the model", "A Great Prophet has appeared")
    prophet = c.answers("unit_options for the Great Prophet", "unit_options", unit_id=GREAT_PROPHET)
    c.equal("the prophet can spread the religion", prophet["actions"], ["sleep", "skip", "spread_religion"])
    c.answers("the prophet sleeps", "unit_action", unit_id=GREAT_PROPHET, action="sleep")
    gift = c.answers(
        "gift_gold to Kuala Lumpur", "city_state_action", civ="Kuala Lumpur", action="gift_gold", amount=50
    )["city_state"]
    c.equal("the gift makes Denmark Kuala Lumpur's ally", (gift["status"], gift["influence"]), ("allies", 64))
    moved = c.answers(
        "the eastern spearman takes the barbarians' worker", "move_unit", unit_id=SPEARMAN_EAST, x=51, y=23
    )
    c.equal("the spearman reaches the worker", (moved["arrived"], moved["moves_left"]), (True, 1))
    said, _ = wait_for_unread_message(c, "Captured a Worker", seconds=3)
    c.equal("the second capture waits behind the first one's open question", said, None)
    game_lua(KEEP_CAPTURED_SETTLER, GENERIC_POPUP)
    c.equal("the second capture's question opens", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["true"])
    hear_and_acknowledge(
        c,
        "the second capture reaches the model once the first is answered",
        "Captured a Worker (unit id %d) that belonged to India" % CAPTURED_WORKER,
    )
    workers = [(u["id"], u["x"], u["y"]) for u in c.answers("units", "units")["units"] if u["type"] == "UNIT_WORKER"]
    c.check("the kept settler became one of Denmark's workers", (KEPT_WORKER, 52, 22) in workers, workers)
    c.answers("set_production Trebuchet in Copenhagen", "set_production", city_id=COPENHAGEN, item="UNIT_TREBUCHET")
    c.answers("the eastern spearman fortifies", "unit_action", unit_id=SPEARMAN_EAST, action="fortify")
    c.refuses(
        "move_unit onto a tile a unit of the same kind holds",
        "move_unit",
        "one of your units of the same kind stands on that tile",
        unit_id=KEPT_WORKER,
        x=51,
        y=23,
    )
    c.refuses("move_unit with no moves left", "move_unit", "no moves left this turn", unit_id=KEPT_WORKER, x=49, y=26)
    end_turn_and_wait(c, 167)


def turn_168_pop_ups_raised_through_lua(c):
    briefing = turn_begins(c, 168)
    c.check(
        "units_gone names the settler the game turned into a worker",
        any(u.startswith("Settler (id %d)" % CAPTURED_SETTLER) for u in briefing.get("units_gone_since_last_turn", [])),
        briefing.get("units_gone_since_last_turn"),
    )
    game_lua(GREAT_WORK_LOOKED_AT)
    said, _ = wait_for_unread_message(c, "great work", seconds=5)
    c.equal("a Great Work the player clicks to look at sends no game message", said, None)
    game_lua(GREAT_WORK_RECEIVED)
    wait_for_unread_message(c, "great work")
    # A leaked second message would come frames after the first; counting at once would miss it.
    time.sleep(3)
    _, unread = wait_for_unread_message(c, "great work", seconds=0)
    c.equal(
        "only the Great Work received from another civilization reaches the model",
        [m for m in unread if "great work" in m],
        [
            "Received the great work Phidias Showing the Frieze of the Parthenon to his Friends"
            " (Lawrence Alma-Tadema) by Parthenon, now in Warsaw"
        ],
    )
    c.answers("acknowledge the Great Work", "acknowledge_messages")
    game_lua(CONGRESS_FOUNDED)
    hear_and_acknowledge(
        c,
        "the World Congress's founding reaches the model",
        "The World Congress was founded, hosted by Russia (congress shows when it meets and what is proposed)",
    )
    game_lua(CONGRESS_SPECIAL_SESSION)
    hear_and_acknowledge(
        c,
        "a special session of the World Congress reaches the model",
        "The World Congress has called a special session, hosted by Denmark (congress shows what it votes on)",
    )


def turn_168_war_on_spain(c):
    declared = c.answers("declare_war on Spain", "declare_war", civ="Spain")
    c.equal("Denmark is at war with Spain", declared["at_war_with"], "Spain")
    briefing = c.answers("briefing at war with Spain", "briefing")
    c.equal(
        "Spain's teammate Songhai is at war with Denmark too",
        sorted(m["civilization"] for m in briefing["diplomacy"]["civilizations_met"] if m["at_war"]),
        ["Songhai", "Spain"],
    )
    c.check(
        "the briefing says Denmark's city-state allies joined the war",
        "Your City-State allies declare war!" in event_summaries(briefing),
        event_summaries(briefing),
    )
    c.equal(
        "Lua puts an army by Tombouctu",
        [int(i) for i in game_lua(ARMY_BY_TOMBOUCTU)],
        [RAIDING_BERSERKER, RAIDING_KNIGHT],
    )
    preview = c.answers(
        "attack preview on Tombouctu", "attack", unit_id=RAIDING_BERSERKER, preview_only=True, **TOMBOUCTU_TILE
    )["estimate"]
    c.equal(
        "the preview names the city and its hit points",
        (preview["target"], preview["target_hp"], preview["expected_damage_to_target"]),
        ("Tombouctu", 200, 16),
    )
    hit = c.answers("the berserker attacks Tombouctu", "attack", unit_id=RAIDING_BERSERKER, **TOMBOUCTU_TILE)
    c.equal(
        "Tombouctu's and the berserker's hit points after the attack", (hit["target_hp"], hit["your_hp"]), (183, 42)
    )
    c.answers("the knight sleeps", "unit_action", unit_id=RAIDING_KNIGHT, action="sleep")
    c.answers("the kept worker heads south", "move_unit", unit_id=KEPT_WORKER, x=49, y=25)
    c.answers("the captured worker sleeps", "unit_action", unit_id=CAPTURED_WORKER, action="sleep")


def turn_168_with_a_second_model(c):
    india = c.for_later["india"] = another_model(c, "Seat", "2")
    taken = india.answers("the second model takes India's seat", "take_seat", civ="India")
    india.equal("the second model plays India", taken["playing"], "India")
    offer = c.answers(
        "propose_deal to India's seat",
        "propose_deal",
        civ="India",
        give=[{"item": "resource", "resource": "Incense", "amount": 1}],
        get=[{"item": "resource", "resource": "Gold", "amount": 1}],
    )
    c.equal("the offer goes to the model in India's seat", offer.get("proposed_to_human"), "India")
    requests = india.answers("diplomacy for India", "diplomacy")["requests"]
    india.equal(
        "India's seat holds Denmark's offer",
        [(r["from"], r["kind"]) for r in requests],
        [("Denmark", "human_deal_offer")],
    )
    india.refuses("answer_deal outside India's turn", "answer_deal", "not your turn", civ="Denmark", accept=True)
    ended = c.answers("end_turn 168", "end_turn", summary="mcp_checks: war on Spain and Songhai.")
    c.equal("end_turn ends turn 168", ended["ended_turn"], 168)
    status = wait_for_turn(india, 168)
    india.check("India's turn says Denmark's offer waits", "deal offer" in status.get("diplomacy_waiting", ""), status)
    accepted = india.answers("answer_deal: India accepts", "answer_deal", civ="Denmark", accept=True)
    india.equal("India's answer is recorded", accepted.get("answered"), "accepted")
    india.answers("testing_mode on for India", "testing_mode", enabled=True)
    advanced = india.answers(
        "advance_round from India's seat", "advance_round", summary="mcp_checks: India passes.", force=True
    )
    india.equal(
        "advance_round plays on to turn 169 and leaves Denmark's turn to the model playing it",
        (advanced["round_advanced"], advanced["turn"], advanced["is_my_turn"]),
        (True, 169, False),
    )
    india.answers("testing_mode off for India", "testing_mode", enabled=False)


def turn_169(c):
    india = c.for_later["india"]
    turn_comes(c, "Denmark", 169)
    said, unread = wait_for_unread_message(c, "A Great Merchant has appeared")
    c.check("the Great Merchant's pop-up reaches the model", said, unread)
    c.check(
        "Denmark hears that India's seat accepted its offer",
        "India accepted your offer; the deal is in force" in unread,
        unread,
    )
    c.answers("acknowledge turn 169's messages", "acknowledge_messages")
    for civ in ("Spain", "Songhai"):
        c.refuses(
            "make_peace with %s a turn into the war" % civ,
            "make_peace",
            "not willing to make peace yet",
            civ=civ,
            preview_only=True,
        )
    c.answers("the knight rides onto a Songhai farm", "move_unit", unit_id=RAIDING_KNIGHT, x=44, y=19)
    before = c.answers("unit_options for the knight on the farm", "unit_options", unit_id=RAIDING_KNIGHT)
    c.check("the knight can pillage the farm", "pillage" in before["actions"], before["actions"])
    pillaged = c.answers("the knight pillages", "unit_action", unit_id=RAIDING_KNIGHT, action="pillage")
    c.equal("pillaging heals the knight", (before["unit"]["hp"], pillaged["unit"]["hp"]), (67, 92))
    c.answers(
        "discuss: ask Russia to join the war on Spain", "discuss", civ="Russia", topic="joint_war", target="Spain"
    )
    said, unread = wait_for_unread_message(c, "Russia's leader says")
    c.check("Russia's answer reaches the model", said, unread)
    c.refuses(
        "an order while a game message is unread",
        "unit_action",
        "unread game message",
        unit_id=GREAT_MERCHANT,
        action="sleep",
    )
    c.answers("acknowledge Russia's answer", "acknowledge_messages")
    c.answers("the Great Merchant sleeps", "unit_action", unit_id=GREAT_MERCHANT, action="sleep")
    c.answers("the knight sleeps", "unit_action", unit_id=RAIDING_KNIGHT, action="sleep")
    revoked = c.answers(
        "revoke_protection of Florence", "city_state_action", civ="Florence", action="revoke_protection"
    )
    c.equal("Florence is no longer under Denmark's protection", revoked["city_state"]["protected_by_you"], False)
    c.refuses(
        "move_spy as a diplomat to a civilization at war",
        "move_spy",
        "cannot go there now",
        spy_index=0,
        civ="Spain",
        city="Madrid",
        as_diplomat=True,
    )
    sent = c.answers(
        "move_spy: Helle to Moscow as a diplomat",
        "move_spy",
        spy_index=0,
        civ="Russia",
        city="Moscow",
        as_diplomat=True,
    )
    c.equal("Helle travels to Moscow", sent["travelling_to"], "Moscow")
    university = dict(city_id=COPENHAGEN, building="BUILDING_UNIVERSITY", remove=True)
    c.answers("city_specialist: a scientist leaves Copenhagen's University", "city_specialist", **university)
    c.refuses("city_specialist: none left to remove", "city_specialist", "no specialist works there", **university)
    c.refuses(
        "move_unit onto a teammate's unit",
        "move_unit",
        "teammate India's Crossbowman stands on that tile",
        unit_id=SPEARMAN_EAST,
        x=48,
        y=24,
    )
    ended = c.answers("end_turn 169", "end_turn", summary="mcp_checks: turn 169.")
    c.equal("end_turn ends turn 169", ended["ended_turn"], 169)
    turn_comes(india, "India", 169)
    india.refuses("release_seat during India's own turn", "release_seat", "end your turn first")
    pending = india.answers("briefing for India on turn 169", "briefing")["decisions_pending"]
    india.check(
        "India's seat must choose research and a policy",
        any(p.startswith("research: nothing being researched") for p in pending)
        and any(p.startswith("policy: you can adopt a social policy now") for p in pending),
        pending,
    )
    hear_and_acknowledge(india, "the team's new technology reaches India's model", "Researched Astronomy")
    india.answers("set_research Acoustics for India", "set_research", tech="TECH_ACOUSTICS")
    adopted = india.answers("adopt_policy Fine Arts for India", "adopt_policy", policy="POLICY_FINE_ARTS")
    india.equal("India adopts the policy", adopted["result"], "policy adopted")
    end_turn_forced(india, 169, "India passes.")
    release_seat(india, "India")
    india.mcp.close()


def turn_170(c):
    status = turn_comes(c, "Denmark", 170)
    c.equal(
        "India's research choice is India's own, so Denmark must choose",
        status["end_turn_blocking"],
        "research: choose a technology to research (research_options / set_research)",
    )
    briefing = c.answers("briefing on turn 170", "briefing")
    hear_and_acknowledge(c, "Astronomy's pop-up reaches the model", "Researched Astronomy")
    c.answers("set_research Acoustics", "set_research", tech="TECH_ACOUSTICS")
    c.refuses(
        "set_production of a building the city's site rules out",
        "set_production",
        "needs a mountain next to the city",
        city_id=AARHUS,
        item="BUILDING_OBSERVATORY",
    )
    c.answers(
        "set_production Observatory in Copenhagen", "set_production", city_id=COPENHAGEN, item="BUILDING_OBSERVATORY"
    )
    back = c.answers("set_production Trebuchet again", "set_production", city_id=COPENHAGEN, item="UNIT_TREBUCHET")
    c.equal("going back to the Trebuchet keeps its progress", back["city"]["production"]["progress"], 52)
    agreement = request_from(briefing, "Poland", "deal_offer")
    accepted = c.answers(
        "respond_to_request: accept Poland's research agreement",
        "respond_to_request",
        id=agreement["id"],
        choice="accept",
    )
    c.equal("Denmark has a research agreement with Poland", accepted["relations"]["research_agreement"], True)
    hear_and_acknowledge(c, "Poland's leader answers the agreement", "Poland's leader says: That will do.")
    game_lua(GOLD % 300)
    c.refuses(
        "move_unit onto a tile a unit of the same kind holds",
        "move_unit",
        "one of your units of the same kind stands on that tile",
        unit_id=GREAT_MERCHANT,
        x=15,
        y=12,
    )
    sent = c.answers("the Great Merchant heads for Kaupang", "move_unit", unit_id=GREAT_MERCHANT, x=19, y=16)
    c.equal("a five-turn move that has begun", (sent["arrived"], sent["estimated_turns_total"]), (False, 5))
    end_turn_and_wait(c, 170)


def turn_171(c):
    turn_begins(c, 171)
    c.refuses(
        "a melee attack from two tiles away",
        "attack",
        "need the unit adjacent",
        unit_id=SPEARMAN,
        x=12,
        y=16,
        preview_only=True,
    )
    moved = c.answers("the spearman steps toward the horseman", "move_unit", unit_id=SPEARMAN, x=11, y=15)
    c.equal("the step uses the spearman's moves", moved["moves_left"], 0)
    preview = c.answers(
        "move preview for a unit with no moves left", "move_unit", unit_id=SPEARMAN, x=11, y=14, preview_only=True
    )
    c.equal(
        "the preview says the order must wait",
        preview.get("note"),
        "this unit has no moves left this turn; give the order next turn",
    )
    c.refuses("move_unit with no moves left", "move_unit", "no moves left this turn", unit_id=SPEARMAN, x=11, y=14)
    c.equal(
        "Lua puts a Spanish musketman by Copenhagen",
        int(game_lua(SPANISH_MUSKETMAN_BY_COPENHAGEN)[0]),
        FIRST_SPANISH_MUSKETMAN,
    )
    briefing = c.answers("briefing with a Spanish musketman by Copenhagen", "briefing")
    c.check(
        "the briefing names the musketman as a threat",
        any(t["unit"] == "Musketman" and t["at"] == "(16,14)" for t in briefing["threats"]),
        briefing["threats"],
    )
    c.check(
        "the briefing says Copenhagen can bombard it",
        "city_attack: Copenhagen can bombard an enemy this turn" in briefing["decisions_pending"],
        briefing["decisions_pending"],
    )
    bombard = c.answers("city_attack: Copenhagen bombards the musketman", "city_attack", city_id=COPENHAGEN, x=16, y=14)
    c.equal("the bombard hurts the musketman", (bombard["target_hp_before"], bombard["target_hp"]), (100, 79))
    c.refuses(
        "a second bombard in one turn",
        "city_attack",
        "already attacked this turn",
        city_id=COPENHAGEN,
        x=16,
        y=14,
    )


def turn_171_tombouctu_captured(c):
    c.equal(
        "Lua puts a knight by Tombouctu at 1 hit point",
        [int(i) for i in game_lua(KNIGHT_AND_TOMBOUCTU_AT_ONE_HP)],
        [STORMING_KNIGHT],
    )
    decide = "captured city: decide the fate of Tombouctu (id %d) with city_task: annex, puppet or raze" % TOMBOUCTU
    hit = c.answers("the knight attacks Tombouctu at 1 hit point", "attack", unit_id=STORMING_KNIGHT, **TOMBOUCTU_TILE)
    c.equal(
        "the knight takes Tombouctu, and the attack offers what the game offers",
        (hit.get("city_captured"), hit.get("note")),
        (True, decide),
    )
    briefing = c.answers("briefing after the capture", "briefing")
    c.check(
        "the briefing asks what becomes of Tombouctu, and not what it builds",
        decide in briefing["decisions_pending"]
        and not any(p.startswith("production: Tombouctu") for p in briefing["decisions_pending"]),
        briefing["decisions_pending"],
    )
    c.equal(
        "status, overview and the briefing name Tombouctu's fate as what blocks the turn",
        [
            c.answers("status", "status")["end_turn_blocking"],
            c.answers("overview", "overview")["end_turn_blocking"],
            briefing["end_turn_blocking"],
        ],
        [decide] * 3,
    )
    c.refuses(
        "end_turn while Tombouctu's fate is open",
        "end_turn",
        "captured city: decide the fate of Tombouctu",
        summary="refused",
    )
    c.refuses(
        "liberate a city taken from its founder",
        "city_task",
        "cannot be liberated",
        city_id=TOMBOUCTU,
        task="liberate",
    )
    puppet = c.answers("city_task: Tombouctu becomes a puppet", "city_task", city_id=TOMBOUCTU, task="puppet")["city"]
    c.equal("Tombouctu is a puppet", puppet.get("puppet"), True)
    c.check(
        "Tombouctu starves, and its food surplus shows it",
        puppet["food_surplus_per_turn"] < 0 and "starving" in puppet.get("not_growing", ""),
        (puppet["food_surplus_per_turn"], puppet.get("not_growing")),
    )
    c.refuses("puppet a puppet", "city_task", "already a puppet", city_id=TOMBOUCTU, task="puppet")
    c.answers("set_production Wealth in the puppet", "set_production", city_id=TOMBOUCTU, item="PROCESS_WEALTH")
    annexed = c.answers("city_task: annex the puppet", "city_task", city_id=TOMBOUCTU, task="annex")
    c.equal("Tombouctu is annexed", annexed["city"].get("puppet"), None)
    razing = c.answers("city_task: raze Tombouctu", "city_task", city_id=TOMBOUCTU, task="raze")
    c.equal("Tombouctu burns a turn for each of its people", razing["city"].get("razing_turns_left"), 3)
    c.refuses(
        "city_attack from a city in resistance",
        "city_attack",
        "resistance or being razed",
        city_id=TOMBOUCTU,
        x=47,
        y=19,
    )
    spared = c.answers("city_task: stop razing Tombouctu", "city_task", city_id=TOMBOUCTU, task="stop_razing")
    c.equal("Tombouctu no longer burns", spared["city"].get("razing_turns_left"), None)
    c.refuses(
        "stop_razing a city that is not burning", "city_task", "not being razed", city_id=TOMBOUCTU, task="stop_razing"
    )


def turn_171_cities_change_hands(c):
    c.equal(
        "turn 167's question about the captured worker is still open", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["true"]
    )
    game_lua(RETURN_CAPTURED_WORKER, GENERIC_POPUP)
    c.equal("the human's answer closes the question", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["false"])
    c.equal("Moscow changes hands through Lua", int(game_lua(MOSCOW_TAKEN_FROM_SONGHAI)[0]), MOSCOW)
    said, unread = wait_for_unread_message(c, "Captured Moscow (city id %d)" % MOSCOW)
    c.check(
        "the game's question about Moscow reaches the model, with liberation back to its founder",
        (said or "").endswith("Decide its fate with city_task: annex, puppet or liberate (Russia)"),
        said or unread,
    )
    c.check(
        "India's thanks for its worker reach the model",
        any(m.startswith("India's leader says: For freeing those captives, you have my thanks.") for m in unread),
        unread,
    )
    c.answers("acknowledge the capture of Moscow", "acknowledge_messages")
    freed = c.answers("city_task: liberate Moscow", "city_task", city_id=MOSCOW, task="liberate")
    c.equal("Moscow goes back to Russia", freed["liberated_to"], "Russia")
    c.equal("the game's question about Moscow waits on screen", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["true"])
    c.equal("Jenne changes hands through Lua", int(game_lua(JENNE_TAKEN_FROM_SPAIN)[0]), JENNE)
    game_lua(CLOSE_QUESTION, GENERIC_POPUP)
    c.equal("Jenne's question opens once Moscow's closes", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["true"])
    said, unread = wait_for_unread_message(c, "Captured Jenne (city id %d)" % JENNE)
    c.check(
        "the game's question about Jenne reaches the model, with every choice",
        (said or "").endswith("Decide its fate with city_task: annex, puppet, raze or liberate (Songhai)"),
        said or unread,
    )
    c.answers("acknowledge the capture of Jenne", "acknowledge_messages")
    annexed = c.answers("city_task: annex Jenne at once", "city_task", city_id=JENNE, task="annex")
    c.equal("Jenne is annexed, not a puppet", annexed["city"].get("puppet"), None)
    c.refuses(
        "liberate a city whose fate is already decided",
        "city_task",
        "cannot be liberated",
        city_id=JENNE,
        task="liberate",
    )
    c.equal("the game's question about Jenne waits on screen", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["true"])
    game_lua(CLOSE_QUESTION, GENERIC_POPUP)
    c.equal("the question window closes", game_lua(QUESTION_OPEN, GENERIC_POPUP), ["false"])
    c.answers("set_production Wealth in Jenne", "set_production", city_id=JENNE, item="PROCESS_WEALTH")
    c.answers("the knight in Tombouctu sleeps", "unit_action", unit_id=STORMING_KNIGHT, action="sleep")
    spy = c.answers("spies after Moscow's capture", "spies")["spies"][0]
    c.equal("Helle fled Moscow and waits for orders", spy["state"], "unassigned")
    sent = c.answers(
        "move_spy: Helle back to Moscow", "move_spy", spy_index=0, civ="Russia", city="Moscow", as_diplomat=True
    )
    c.equal("Helle travels to Moscow again", sent["travelling_to"], "Moscow")
    c.answers("end_turn 171", "end_turn", summary="mcp_checks: Tombouctu and Jenne taken; Moscow freed.")
    turn_comes_back(c, "Denmark", 171)
    game_lua(KILL_FIRST_SPANISH_MUSKETMAN)
    c.answers("the kept worker works on its own", "unit_action", unit_id=KEPT_WORKER, action="automate_work")
    end_turn_and_wait(c, 171)


def turn_172(c):
    briefing = turn_begins(c, 172)
    c.check(
        "the briefing tells of the denouncements Moscow's capture brought",
        {"Russia has Denounced You!", "Poland has Denounced You!"} <= set(event_summaries(briefing)),
        event_summaries(briefing),
    )
    answer_requests(c, briefing, [("Russia", "statement"), ("Poland", "statement")], "acknowledge")
    c.answers(
        "set_production Observatory in Copenhagen", "set_production", city_id=COPENHAGEN, item="BUILDING_OBSERVATORY"
    )
    c.equal(
        "Lua puts another Spanish musketman by Copenhagen",
        int(game_lua(SPANISH_MUSKETMAN_BY_COPENHAGEN)[0]),
        SPANISH_MUSKETMAN,
    )
    c.refuses(
        "a trebuchet's attack before it sets up",
        "attack",
        "must set up before it can fire",
        unit_id=TREBUCHET,
        x=16,
        y=14,
        preview_only=True,
    )
    bombard = c.answers("city_attack: Copenhagen bombards the musketman", "city_attack", city_id=COPENHAGEN, x=16, y=14)
    c.equal("the bombard hurts the musketman", (bombard["target_hp_before"], bombard["target_hp"]), (100, 81))
    set_up = c.answers("the trebuchet sets up", "unit_action", unit_id=TREBUCHET, action="set_up")
    c.equal("the trebuchet is set up to fire", set_up["unit"]["set_up_to_fire"], True)
    c.refuses(
        "set_up for a trebuchet already set up",
        "unit_action",
        "already set up stays set up",
        unit_id=TREBUCHET,
        action="set_up",
    )
    fired = c.answers("the trebuchet fires", "attack", unit_id=TREBUCHET, x=16, y=14)
    c.equal(
        "a ranged attack hurts the musketman and costs the trebuchet nothing",
        (fired["estimate"]["mode"], fired["target_hp"], fired["damage_taken"]),
        ("ranged", 65, 0),
    )


def turn_172_free_choices(c):
    game_lua(FREE_CHOICES)
    pending = c.answers("briefing with a free technology", "briefing")["decisions_pending"]
    c.check(
        "the briefing names the free technology",
        any(p.startswith("free_tech: 1 free technology to claim") for p in pending),
        pending,
    )
    claimed = c.answers("set_research claims the free technology", "set_research", tech="TECH_ECONOMICS")
    c.equal("Economics comes free", claimed.get("free_tech_claimed"), "Economics")
    hear_and_acknowledge(c, "Economics' pop-up reaches the model", "Researched Economics")
    person = c.answers("choose_great_person: the free one", "choose_great_person", unit="UNIT_SCIENTIST", source="free")
    c.equal("a Great Scientist appears", person["unit"], "Great Scientist")
    hear_and_acknowledge(c, "the Great Scientist's pop-up reaches the model", "A Great Scientist has appeared")
    policies = c.answers("policy_options with a free policy", "policy_options")
    c.equal("one free policy can be adopted", (policies["free_policies"], policies["can_adopt_now"]), (1, True))
    adopted = c.answers("adopt_policy with the free policy", "adopt_policy", policy="POLICY_SECULARISM")
    c.equal(
        "the free policy costs no culture",
        (adopted["result"], adopted["culture"]),
        ("policy adopted", policies["culture"]),
    )


def refusals_at_turn_172(c):
    """Tools the game at turn 172 gives nothing to act on refuse and say why, and two of them describe what is missing."""
    c.refuses(
        "propose_resolution with no proposal of Denmark's due",
        "propose_resolution",
        "cannot propose now",
        resolution="RESOLUTION_PLAYER_EMBARGO",
        choice="Spain",
    )
    c.refuses("abstain before the session", "abstain", "votes when it meets, in 10 turns")
    ideologies = c.answers("choose_ideology lists the ideologies", "choose_ideology")
    c.equal(
        "choose_ideology: none can be chosen yet",
        (ideologies["can_choose_now"], len(ideologies["ideologies"])),
        (False, 3),
    )
    c.refuses("switch_ideology without one", "switch_ideology", "no ideology yet")
    c.refuses("launch_spaceship without a spaceship", "launch_spaceship", "spaceship is not ready")
    c.refuses(
        "a second reformation belief",
        "add_reformation_belief",
        "you already added a reformation belief",
        belief="BELIEF_JESUIT_EDUCATION",
    )
    c.refuses(
        "found_pantheon after founding a religion",
        "found_pantheon",
        "you already have a pantheon",
        belief="BELIEF_NONEXISTENT",
    )
    c.refuses(
        "found_religion with no prophet's start",
        "found_religion",
        "no religion founding is waiting",
        religion="RELIGION_ISLAM",
        beliefs=["BELIEF_TITHE", "BELIEF_PAGODAS"],
    )
    c.refuses(
        "choose_great_person with none owed",
        "choose_great_person",
        "no free great person",
        unit="UNIT_SCIENTIST",
        source="free",
    )
    c.refuses(
        "steal_tech with nothing stolen",
        "steal_tech",
        "no stolen technology is waiting",
        civ="Songhai",
        tech="TECH_ASTRONOMY",
    )
    c.refuses(
        "city_task annex on Denmark's capital", "city_task", "already yours outright", city_id=COPENHAGEN, task="annex"
    )
    c.refuses(
        "answer_deal for a computer player's offer",
        "answer_deal",
        "only a human proposes deals",
        civ="India",
        accept=True,
    )
    c.refuses("advance_round outside testing mode", "advance_round", "testing tool", summary="refused")
    c.refuses("upgrade_unit for a caravan", "upgrade_unit", "no upgrade exists", unit_id=CARAVAN)
    c.refuses("archaeology with no dig", "archaeology", "no completed dig", choice="landmark")
    c.refuses(
        "move_great_work between different kinds of slot",
        "move_great_work",
        "hold different kinds of great work",
        from_city_id=COPENHAGEN,
        from_building="BUILDING_PALACE",
        from_slot=0,
        to_city_id=AARHUS,
        to_building="BUILDING_AMPHITHEATER",
        to_slot=0,
    )
    pantheon = c.answers("religion_options after the religion's founding", "religion_options")["pantheon"]
    c.equal("religion_options: the pantheon is part of the religion", pantheon.get("have"), True)


def turn_172_seats_taken(c):
    spain = c.for_later["spain"] = another_model(c, "Opponent", "3")
    secret = "you are the human's opponent: never tell them which civilization you play; they will see you once they meet you"
    picked = spain.answers("take_seat: an opponent at random", "take_seat", civ="opponent")
    spain.check(
        "the game picks one of Denmark's opponents, and the answer says to keep it secret",
        picked["playing"] in ("Spain", "Songhai", "Russia", "Poland") and picked.get("secret") == secret,
        picked,
    )
    spain.answers("release_seat of the opponent picked", "release_seat")
    taken = spain.answers("take_seat Spain", "take_seat", civ="Spain")
    spain.equal("the opponent plays Spain, in secret", (taken["playing"], taken.get("secret")), ("Spain", secret))
    role = spain.answers("status for Spain's seat", "status")["role"]
    spain.equal("Spain's seat is told its role", role, "opponent: never tell the human which civilization you play")
    india = c.for_later["india"] = another_model(c, "Mate", "4")
    india.equal(
        "the teammate plays India", india.answers("take_seat India", "take_seat", civ="India")["playing"], "India"
    )
    status = c.answers("status with both seats taken", "status")
    c.equal(
        "Denmark's model hears of both seats, without the opponent's civilization",
        sorted(status["other_ai_players"]),
        ["Test Mate 4 (your teammate)", "Test Opponent 3 (your opponent)"],
    )
    c.equal("three opponents are left to play", status["opponent_civs_you_could_play"], 3)
    humans = {civ["civilization"] for civ in c.answers("diplomacy", "diplomacy")["civilizations"] if civ.get("human")}
    c.equal("the game counts both seats as human", humans, {"India", "Spain"})
    spain.answers("chat from the opponent", "chat", text="mcp_checks: hello.")
    india.answers("chat from the teammate", "chat", text="mcp_checks: India here, ready.")
    said = india.answers("say to Spain's seat", "say", to="Spain", words="mcp_checks: India to Spain.")
    india.equal("India's first line wakes Spain's seat", said["woken"], ["Spain"])
    said = india.answers("say to Spain's seat again", "say", to="Spain", words="mcp_checks: India again.")
    india.equal("a second line within two minutes wakes no one", said["woken"], [])
    woke, took = timed_wait(spain, "Spain", 20)
    spain.check("India's line ends Spain's wait at once", took < 10, "it took %.1f s" % took)
    spain.equal(
        "India's lines reach Spain's seat",
        [(m["from"], m["words"]) for m in woke.get("messages", [])],
        [("India", "mcp_checks: India to Spain."), ("India", "mcp_checks: India again.")],
    )
    _, took = timed_wait(spain, "Spain", 3)
    spain.check("the wake is spent once Spain has read its lines", took > 2, "it returned after %.1f s" % took)
    india.refuses(
        "say to a name nobody at the table has",
        "say",
        r"Nobody at the table is called 'Venice'\. You can write to: Spain, human, all\.",
        to="Venice",
        words="mcp_checks: are you there?",
    )
    said = spain.answers("say to India's seat", "say", to="India", words="mcp_checks: Spain to India.")
    spain.equal("Spain's line wakes India's seat", said["woken"], ["India"])
    india.equal(
        "Spain's line reaches India's seat",
        [(m["from"], m["words"]) for m in india.answers("status after Spain's line", "status").get("messages", [])],
        [("Spain", "mcp_checks: Spain to India.")],
    )
    game_lua(HUMAN_CHAT_TO_INDIA)
    woke, took = timed_wait(india, "India", 20)
    india.check(
        "the human's message ends the teammate's wait at once, though a model woke it moments ago",
        took < 10,
        "it took %.1f s" % took,
    )
    india.equal(
        "the human's message reaches the teammate",
        [(m["from"], m["turn"], m["words"]) for m in woke.get("messages", [])],
        [("the human", 172, "mcp_checks: India, hold the line near Tombouctu.")],
    )
    india.equal("the message reaches the teammate once", india.answers("status again", "status").get("messages"), None)


def timed_wait(c, civ, seconds):
    started = time.monotonic()
    status = c.answers(
        "wait_for_my_turn for %s (%d s at most)" % (civ, seconds), "wait_for_my_turn", timeout_seconds=seconds
    )
    return status, time.monotonic() - started


def message_center_lua(code):
    """The lines code printed in the Message Center window's own Lua state, which the game names after the file's path
    in the installed mod's folder."""
    port = tuner.Tuner()
    port.connect(10)
    try:
        names = {name for _, name in port.states() if name.endswith("\\MessageCenter")}
        if len(names) != 1:
            raise tuner.TunerError("the game has %d Message Center Lua states, not one" % len(names))
        return port.run(names.pop(), code)
    finally:
        port.close()


def turn_172_message_center(c):
    opened = message_center_lua(
        "Open() print(tostring(Controls.LogScroll:IsHidden()) .. ' ' .. tostring(Controls.FiltersButton:IsHidden())"
        " .. ' ' .. tostring(Controls.ChatScroll:IsHidden()))"
    )
    c.equal("the Message Center opens on the AI Log, with its filters", opened, ["false false true"])
    chat = message_center_lua(
        'SelectChat(Game.MCChatId({"p%d"}), {"p%d"}) RefreshAll()'
        " print(tostring(Controls.ChatScroll:IsHidden()) .. ' ' .. tostring(Controls.Empty:IsHidden())"
        " .. ' ' .. tostring(Controls.LogScroll:IsHidden()) .. ' ' .. tostring(Controls.MembersButton:IsHidden()))"
        % (INDIA, INDIA)
    )
    c.equal("the chat with India shows its lines in place of the log", chat, ["false true true false"])
    listed = message_center_lua(
        "local ids = {} for _, chat in ipairs(Game.MCChats()) do table.insert(ids, chat.Id) end"
        " table.sort(ids) print(table.concat(ids, ' '))"
        ' local want = { Game.MCChatId({"p%d"}), Game.MCChatId({"p%d"}) } table.sort(want) print(table.concat(want, " "))'
        % (INDIA, SPAIN)
    )
    c.check(
        "the human's chats are those with India and with Spain, never India's with Spain",
        len(listed) == 2 and listed[0] == listed[1],
        listed,
    )
    message_center_lua("Close()")


def turn_172_seats_play(c):
    spain, india = c.for_later["spain"], c.for_later["india"]
    c.answers("the spearman fortifies", "unit_action", unit_id=SPEARMAN, action="fortify")
    c.refuses(
        "end_turn with force while two units share a tile",
        "end_turn",
        "stacked_units: two units share a tile",
        summary="refused",
        force=True,
    )
    scientist = c.answers("unit_options for the Great Scientist", "unit_options", unit_id=GREAT_SCIENTIST)
    c.equal("a great person on a shared tile can only be used", scientist["actions"], ["discover"])
    gone = c.answers("the Great Scientist discovers", "unit_action", unit_id=GREAT_SCIENTIST, action="discover")
    c.equal("the Great Scientist is used up", gone.get("unit_gone"), "the Great Scientist is gone")
    end_turn_forced(c, 172, "free choices claimed.")
    turn_comes(india, "India", 172)
    hear_and_acknowledge(
        india,
        "a worker's blocked path reaches India's model",
        "Your Worker (id %d) at (50,24) will not continue to (50,25): no path leads there any more"
        % BLOCKED_INDIAN_WORKER,
    )
    india.refuses(
        "a ranged attack beyond the unit's range",
        "attack",
        "out of range: the target is 3 tiles away and this unit's range is 2",
        unit_id=INDIAN_CROSSBOWMAN,
        x=45,
        y=19,
        preview_only=True,
    )
    sites = india.answers("unit_options for India's settler", "unit_options", unit_id=INDIAN_SETTLER)
    india.check("unit_options recommends city sites", sites.get("recommended_sites"), sites)
    india.answers("India's settler heads for a city site", "move_unit", unit_id=INDIAN_SETTLER, x=50, y=21)
    end_turn_forced(india, 172, "India passes.")
    turn_comes(spain, "Spain", 173)
    c.equal("Lua puts a Danish pikeman by the musketman", int(game_lua(PIKEMAN_BY_COPENHAGEN)[0]), PIKEMAN)
    spain.answers(
        "briefing for Spain on turn 173, so that turn 174's briefing can list the units Spain lost", "briefing"
    )
    hit = spain.answers("Spain's musketman attacks the pikeman", "attack", unit_id=SPANISH_MUSKETMAN, x=16, y=15)
    spain.equal("the pikeman's and the musketman's hit points", (hit["target_hp"], hit["your_hp"]), (69, 43))
    spain.refuses(
        "set_production of the unit Spain's unique unit replaces, without its technology",
        "set_production",
        "cannot train UNIT_SPANISH_TERCIO: needs the technology Gunpowder",
        city_id=SEVILLE,
        item="UNIT_MUSKETMAN",
    )
    spain.answers("set_production Wealth in Madrid", "set_production", city_id=MADRID, item="PROCESS_WEALTH")
    end_turn_forced(spain, 173, "Spain strikes.")


def turn_173(c):
    spain, india = c.for_later["spain"], c.for_later["india"]
    turn_comes(c, "Denmark", 173)
    briefing = c.answers("briefing on turn 173", "briefing")
    hear_and_acknowledge(c, "a Great Artist's pop-up reaches the model", "A Great Artist has appeared")
    answer_requests(c, briefing, [("Russia", "statement"), ("Poland", "statement")], "acknowledge")
    bombard = c.answers("city_attack: Copenhagen bombards the musketman", "city_attack", city_id=COPENHAGEN, x=16, y=14)
    c.equal("the bombard hurts the musketman", (bombard["target_hp_before"], bombard["target_hp"]), (43, 18))
    fired = c.answers("the trebuchet fires again, still set up", "attack", unit_id=TREBUCHET, x=16, y=14)
    c.equal("the musketman survives the trebuchet", fired.get("target_hp"), 2)
    hit = c.answers("the pikeman attacks the musketman", "attack", unit_id=PIKEMAN, x=16, y=14)
    c.equal("the musketman is destroyed", hit.get("target_destroyed"), True)
    gone = c.answers(
        "the Great Artist starts a golden age", "unit_action", unit_id=BORN_GREAT_ARTIST, action="golden_age"
    )
    c.equal("the Great Artist is used up", gone.get("unit_gone"), "the Great Artist is gone")
    c.answers("the pikeman fortifies", "unit_action", unit_id=PIKEMAN, action="fortify")
    c.answers("the trebuchet rests", "unit_action", unit_id=TREBUCHET, action="sleep")
    game_lua(TRIREME_NEARLY_SUNK)
    sunk = c.answers("city_attack: Jenne fires on a Songhai trireme", "city_attack", city_id=JENNE, x=51, y=10)
    c.equal(
        "a destroyed target has no hit points left to report",
        (sunk.get("target_destroyed"), "target_hp" in sunk),
        (True, False),
    )
    end_turn_forced(c, 173, "the musketman is destroyed.")
    turn_comes_back(c, "Denmark", 173)
    c.answers("the Great Merchant goes on to Kaupang", "move_unit", unit_id=GREAT_MERCHANT, x=19, y=16)
    c.answers("end_turn 173 again", "end_turn", summary="mcp_checks: the merchant goes on.")
    turn_comes(india, "India", 173)
    offer = india.answers(
        "propose_deal from India to Denmark",
        "propose_deal",
        civ="Denmark",
        give=[{"item": "resource", "resource": "Horses", "amount": 1}],
        get=[{"item": "resource", "resource": "Wine", "amount": 1}],
    )
    india.equal("the offer goes to the model playing Denmark", offer.get("proposed_to_human"), "Denmark")
    requests = c.answers("diplomacy for Denmark", "diplomacy")["requests"]
    c.equal("Denmark holds India's offer", [(r["from"], r["kind"]) for r in requests], [("India", "human_deal_offer")])
    end_turn_forced(india, 173, "India offers Horses.")
    turn_comes_back(india, "India", 173)
    hear_and_acknowledge(
        india,
        "the settler's blocked path reopens India's turn",
        "Your Settler (id %d) at (51,20) will not continue to (50,21)" % INDIAN_SETTLER,
    )
    end_turn_forced(india, 173, "India passes.")
    turn_comes(spain, "Spain", 174)
    gone = spain.answers("briefing for Spain on turn 174", "briefing").get("units_gone_since_last_turn", [])
    spain.check(
        "Spain's briefing names its destroyed musketman",
        any(u.startswith("Musketman (id %d)" % SPANISH_MUSKETMAN) for u in gone),
        gone,
    )
    spain.answers("set_production Wealth in Madrid", "set_production", city_id=MADRID, item="PROCESS_WEALTH")
    adopted = spain.answers("adopt_policy for Spain", "adopt_policy", policy="POLICY_FLOURISHING_OF_ARTS")
    spain.equal("Spain adopts the policy", adopted["result"], "policy adopted")
    end_turn_forced(spain, 174, "Spain passes.")
    turn_comes_back(spain, "Spain", 174)
    end_turn_forced(spain, 174, "Spain passes again.")


def turn_174(c):
    india = c.for_later["india"]
    turn_comes(c, "Denmark", 174)
    briefing = c.answers("briefing on turn 174", "briefing")
    c.equal(
        "India's offer waits for Denmark",
        [(r["from"], r["kind"]) for r in briefing["diplomacy_requests"]],
        [("India", "human_deal_offer")],
    )
    c.equal(
        "answer_deal: Denmark accepts India's offer",
        c.answers("answer_deal: India", "answer_deal", civ="India", accept=True)["answered"],
        "accepted",
    )
    c.equal(
        "India's Horses go to Denmark and Denmark's Wine to India",
        game_lua(
            "print(Players[%d]:GetResourceImport(GameInfoTypes.RESOURCE_HORSE))"
            " print(Players[%d]:GetResourceImport(GameInfoTypes.RESOURCE_WINE))" % (DENMARK, INDIA)
        ),
        ["1", "1"],
    )
    bombard = c.answers("city_attack: Jenne bombards a Songhai pikeman", "city_attack", city_id=JENNE, x=49, y=11)
    c.equal("the bombard destroys the pikeman", bombard.get("target_destroyed"), True)
    c.answers("the trebuchet sleeps", "unit_action", unit_id=TREBUCHET, action="sleep")
    c.answers("the pikeman fortifies", "unit_action", unit_id=PIKEMAN, action="fortify")
    c.answers("end_turn 174", "end_turn", summary="mcp_checks: Denmark takes India's offer.")
    turn_comes_back(c, "Denmark", 174)
    c.answers("the Great Merchant rests in Kaupang", "unit_action", unit_id=GREAT_MERCHANT, action="sleep")
    c.answers("end_turn 174 again", "end_turn", summary="mcp_checks: the merchant arrives.")
    turn_comes(india, "India", 174)
    hear_and_acknowledge(india, "Denmark's answer reaches India", "Denmark accepted your offer; the deal is in force")
    end_turn_forced(india, 174, "India passes.")


def turn_175(c):
    spain, india = c.for_later["spain"], c.for_later["india"]
    turn_comes(spain, "Spain", 175)
    spain.answers("set_research Gunpowder for Spain", "set_research", tech="TECH_GUNPOWDER")
    end_turn_forced(spain, 175, "Spain passes.")
    turn_comes(c, "Denmark", 175)
    briefing = c.answers("briefing on turn 175", "briefing")
    c.check(
        "the briefing says Jenne was lost",
        any("Jenne" in e["text"] and "captured" in e["text"] for e in briefing["events"]),
        event_summaries(briefing),
    )
    hear_and_acknowledge(c, "Acoustics' pop-up reaches the model", "Researched Acoustics")
    research = c.answers("set_research Metallurgy", "set_research", tech="TECH_METALLURGY")["research"]
    c.equal(
        "set_research starts the missing technology first",
        (research["current"], [q["tech"] for q in research.get("queued_after", [])]),
        ("Gunpowder", ["Metallurgy"]),
    )
    bombard = c.answers("city_attack: Aarhus bombards a barbarian", "city_attack", city_id=AARHUS, x=12, y=14)
    c.equal("the bombard hurts the swordsman", (bombard["target_hp_before"], bombard["target_hp"]), (100, 60))
    c.answers("set_production Harbor in Kaupang", "set_production", city_id=KAUPANG, item="BUILDING_HARBOR")
    for civ, seat in (("Spain", spain), ("India", india)):
        release_seat(seat, civ)
        seat.mcp.close()
    end_turn_and_wait(c, 175)


def turns_176_to_180(c):
    turn_begins(c, 176)
    hear_and_acknowledge(c, "the Who's Winning ranking reaches the model", "Who's Winning")
    bombard = c.answers("city_attack: Aarhus bombards the barbarian again", "city_attack", city_id=AARHUS, x=12, y=13)
    c.equal("the bombard hurts the swordsman", (bombard["target_hp_before"], bombard["target_hp"]), (60, 20))
    end_turn_and_wait(c, 176)
    briefing = turn_begins(c, 177)
    upcoming = [e["text"] for e in briefing["events"] if e["summary"] == "Upcoming Session"]
    c.check(
        "the briefing tells when the World Congress meets and what it votes on",
        len(upcoming) == 1
        and upcoming[0].startswith("The First Council of Copenhagen will convene in 5 turns")
        and upcoming[0].endswith("ENACT: Ban Luxury: Spices; ENACT: World Religion: Buddhism"),
        upcoming,
    )
    bombard = c.answers("city_attack: Copenhagen bombards the barbarian", "city_attack", city_id=COPENHAGEN, x=13, y=12)
    c.equal("the swordsman is destroyed", bombard.get("target_destroyed"), True)
    end_turn_and_wait(c, 177)
    turn_begins(c, 178)
    moved = c.answers("the Great Prophet heads west", "move_unit", unit_id=GREAT_PROPHET, x=12, y=11)
    c.equal("the prophet arrives with no moves left", (moved["arrived"], moved["moves_left"]), (True, 0))
    preview = c.answers(
        "move preview for a unit with no moves left", "move_unit", unit_id=GREAT_PROPHET, x=8, y=15, preview_only=True
    )
    c.equal(
        "the preview says the order must wait",
        preview.get("note"),
        "this unit has no moves left this turn; give the order next turn",
    )
    end_turn_and_wait(c, 178)
    turn_begins(c, 179)
    sent = c.answers("the Great Prophet heads for (8,15)", "move_unit", unit_id=GREAT_PROPHET, x=8, y=15)
    c.equal("a two-turn move that has begun", (sent["arrived"], sent["estimated_turns_total"]), (False, 2))
    c.equal(
        "Lua puts a Polish worker on the prophet's goal",
        int(game_lua(POLISH_WORKER_ON_THE_PROPHETS_GOAL)[0]),
        POLISH_WORKER,
    )
    end_turn_and_wait(c, 179)
    turn_begins(c, 180)
    game_lua(POLISH_WORKER_BACK)
    c.equal("the World Congress meets in two turns", c.answers("congress", "congress")["turns_until_session"], 2)
    adopted = c.answers("adopt_policy Sovereignty", "adopt_policy", policy="POLICY_SOVEREIGNTY")
    c.equal("the policy is adopted", adopted["result"], "policy adopted")
    c.answers("end_turn 180", "end_turn", summary="mcp_checks: the prophet walks on.")
    turn_comes_back(c, "Denmark", 180)
    hear_and_acknowledge(
        c,
        "the Great Prophet's blocked path reaches the model",
        "Your Great Prophet (id %d) at (12,13) will not continue to (8,15): no path leads there any more: something"
        " now blocks every route (units, closed borders or newly seen terrain)" % GREAT_PROPHET,
    )
    c.answers("the Great Prophet sleeps", "unit_action", unit_id=GREAT_PROPHET, action="sleep")
    end_turn_and_wait(c, 180)


def turn_181(c):
    briefing = turn_begins(c, 181)
    peace = request_from(briefing, "Songhai", "deal_offer")["deal"]
    c.check(
        "Songhai offers peace, and peace for its city-state ally",
        {"peace_treaty", "third_party_peace"} <= {i["item"] for i in peace["items"]},
        peace,
    )
    c.answers(
        "set_production Opera House in Copenhagen", "set_production", city_id=COPENHAGEN, item="BUILDING_OPERA_HOUSE"
    )
    spain = c.for_later["spain"] = another_model(c, "Opponent", "3")
    spain.equal(
        "the opponent takes Spain again", spain.answers("take_seat Spain", "take_seat", civ="Spain")["playing"], "Spain"
    )
    india = c.for_later["india"] = another_model(c, "Mate", "4")
    india.equal(
        "the teammate takes India again", india.answers("take_seat India", "take_seat", civ="India")["playing"], "India"
    )
    india.mcp.close()
    resumed = start_session(india, "Mate", "4").get("resumed")
    india.equal(
        "a model that ends its session and comes back gets India back at once", resumed, "you are back on India"
    )
    c.answers("end_turn 181", "end_turn", summary="mcp_checks: Songhai's offer waits.")
    turn_comes(india, "India", 181)
    hear_and_acknowledge(india, "India's new Great Artist reaches its model", "A Great Artist has appeared")
    india.answers("India's Great Artist sleeps", "unit_action", unit_id=INDIAN_GREAT_ARTIST, action="sleep")
    india.answers("India's worker sleeps", "unit_action", unit_id=INDIAN_WORKER, action="sleep")
    india.answers("end_turn 181 for India", "end_turn", summary="mcp_checks: India passes.")


def turn_182_world_congress(c):
    spain, india = c.for_later["spain"], c.for_later["india"]
    votes_due = "league_votes: the World Congress wants votes (congress / vote_resolution / abstain)"
    status = turn_comes(spain, "Spain", 182)
    spain.equal("the World Congress's votes block Spain's turn", status.get("end_turn_blocking"), votes_due)
    congress = spain.answers("congress in session", "congress")
    spain.equal(
        "the Congress, its host and what it votes on",
        (
            congress["in_session"],
            congress["host"],
            [(p["id"], p["name"], p["proposed_by"]) for p in congress["proposals_awaiting_votes"]],
        ),
        (
            True,
            "Denmark",
            [(1, "ENACT: Ban Luxury: Spices", "Spain"), (2, "ENACT: World Religion: Buddhism", "Denmark")],
        ),
    )
    spain.equal("Spain has one vote", (congress["my_votes_total"], congress["my_votes_remaining"]), (1, 1))
    spain.refuses(
        "more votes than Spain has", "vote_resolution", "between 1 and 1", resolution_id=1, choice="Yea", votes=5
    )
    spain.refuses(
        "a choice the proposal does not offer",
        "vote_resolution",
        "no choice named 'Maybe'",
        resolution_id=1,
        choice="Maybe",
    )
    voted = spain.answers("vote_resolution: Spain votes Yea", "vote_resolution", resolution_id=1, choice="Yea")
    spain.equal("Spain's vote is cast", (voted["votes_cast"], voted["votes_remaining"]), (1, 0))
    spain.refuses("a vote with none left", "vote_resolution", "used all your votes", resolution_id=2, choice="Nay")
    end_turn_forced(spain, 182, "Spain votes Yea.")
    status = turn_comes(c, "Denmark", 182)
    c.equal("the World Congress's votes block Denmark's turn", status.get("end_turn_blocking"), votes_due)
    congress = c.answers("congress for its host", "congress")
    c.equal("the host has an extra delegate", (congress["my_votes_total"], congress["my_votes_remaining"]), (2, 2))
    voted = c.answers(
        "vote_resolution: Denmark votes Yea with one delegate",
        "vote_resolution",
        resolution_id=2,
        choice="Yea",
        votes=1,
    )
    c.equal("one delegate is left", (voted["votes_cast"], voted["votes_remaining"]), (1, 1))
    c.equal("a delegate left still blocks the turn", c.answers("status", "status")["end_turn_blocking"], votes_due)
    c.equal("abstain spends the rest", c.answers("abstain", "abstain")["votes_remaining"], 0)
    c.refuses("abstain with no votes left", "abstain", "used all your votes")
    c.answers("end_turn 182", "end_turn", summary="mcp_checks: Denmark votes.")
    status = turn_comes(india, "India", 182)
    india.equal(
        "research blocks India's turn before the votes do",
        status.get("end_turn_blocking"),
        "research: choose a technology to research (research_options / set_research)",
    )
    india.refuses(
        "a vote while a game message is unread", "vote_resolution", "unread game message", resolution_id=1, choice=0
    )
    hear_and_acknowledge(india, "India's new technology reaches its model", "Researched Gunpowder")
    voted = india.answers("vote_resolution: India votes Nay by number", "vote_resolution", resolution_id=1, choice=0)
    india.equal("India's vote is cast", (voted["votes_cast"], voted["votes_remaining"]), (1, 0))
    india.answers("set_research Metallurgy for India", "set_research", tech="TECH_METALLURGY")
    end_turn_forced(india, 182, "India votes Nay.")
    turn_comes_back(india, "India", 182)
    end_turn_forced(india, 182, "India passes.")


def turn_183_congress_results(c):
    spain, india = c.for_later["spain"], c.for_later["india"]
    results = [
        "ENACT: Ban Luxury: Spices was passed. Its effects are now active.;"
        " 1 for Yea from Spain; 1 for Yea from Poland; 1 for Nay from India",
        "ENACT: World Religion: Buddhism was not passed.;"
        " 2 for Nay from Poland; 1 for Nay from Songhai; 1 for Nay from Russia; 1 for Yea from Denmark",
    ]
    turn_comes(spain, "Spain", 183)
    texts = [e["text"] for e in spain.answers("briefing for Spain on turn 183", "briefing")["events"]]
    spain.check("Spain's briefing says how everyone voted", all(r in texts for r in results), texts)
    hear_and_acknowledge(spain, "Spain's new technology reaches its model", "Researched Gunpowder")
    spain.answers("set_research Astronomy for Spain", "set_research", tech="TECH_ASTRONOMY")
    for city in (MADRID, CORDOBA):
        spain.answers(
            "set_production Wealth in Spain's city %d" % city, "set_production", city_id=city, item="PROCESS_WEALTH"
        )
    end_turn_forced(spain, 183, "Spain passes.")
    status = turn_comes(c, "Denmark", 183)
    c.equal(
        "the World Congress's next proposals block the turn",
        status.get("end_turn_blocking"),
        "league_proposals: the World Congress wants proposals (congress / propose_resolution)",
    )
    briefing = c.answers("briefing on turn 183", "briefing")
    texts = [e["text"] for e in briefing["events"]]
    c.check("the briefing says how everyone voted", all(r in texts for r in results), texts)
    hear_and_acknowledge(c, "Gunpowder's pop-up reaches the model", "Researched Gunpowder")
    congress = c.answers("congress after the session", "congress")
    c.equal(
        "the next session's name, Denmark's delegates and the resolution in force",
        (
            congress["name"],
            congress["in_session"],
            congress["my_votes_total"],
            [(a["name"], a.get("can_propose_repeal")) for a in congress["active_resolutions"]],
        ),
        ("Second Council of Copenhagen", False, 2, [("Ban Luxury: Spices", True)]),
    )
    c.refuses(
        "propose_resolution without the choice it needs",
        "propose_resolution",
        "this needs a choice: a luxury resource",
        resolution="RESOLUTION_BAN_LUXURY_HAPPINESS",
    )
    proposed = c.answers("propose_resolution: repeal the ban on Spices", "propose_resolution", repeal_id=1)
    c.equal("the repeal is proposed", proposed.get("proposed_repeal_of"), 1)
    c.refuses(
        "propose_resolution with no proposal left",
        "propose_resolution",
        "cannot propose now",
        resolution="RESOLUTION_WORLD_FAIR",
    )
    c.equal(
        "the repeal waits for the next session",
        [(p["name"], p["proposed_by"]) for p in c.answers("congress", "congress")["proposals_awaiting_votes"]],
        [("REPEAL: Ban Luxury: Spices", "Denmark")],
    )
    for civ, seat in (("Spain", spain), ("India", india)):
        release_seat(seat, civ)
        seat.mcp.close()


def turn_183_songhai_refused(c):
    peace = request_from(c.answers("briefing with Songhai's offer", "briefing"), "Songhai", "deal_offer")
    declined = c.answers(
        "respond_to_request: Denmark declines Songhai's peace",
        "respond_to_request",
        id=peace["id"],
        choice="decline",
    )
    c.equal("Denmark stays at war with Songhai", declined["relations"]["at_war"], True)


def peace_offered_both_ways(c):
    spain = another_model(c, "Opponent", "3")
    spain.equal(
        "the opponent takes Spain for the peace talks",
        spain.answers("take_seat Spain", "take_seat", civ="Spain")["playing"],
        "Spain",
    )
    offered = c.answers("make_peace with Spain's seat", "make_peace", civ="Spain")
    c.equal(
        "a white peace goes to the model playing Spain",
        (offered.get("proposed_to_human"), [(i["given_by"], i["item"]) for i in offered["deal"]["items"]]),
        ("Spain", [("Spain", "peace_treaty"), ("Denmark", "peace_treaty")]),
    )
    c.answers("end_turn 183", "end_turn", summary="mcp_checks: peace offered to Spain.")
    turn_comes(spain, "Spain", 184)
    requests = spain.answers("diplomacy for Spain", "diplomacy")["requests"]
    spain.equal(
        "Spain's seat holds Denmark's offer of peace",
        [(r["kind"], r["deal"].get("peace_treaty")) for r in requests if r["from"] == "Denmark"],
        [("human_deal_offer", True)],
    )
    declined = spain.answers("answer_deal: Spain declines the peace", "answer_deal", civ="Denmark", accept=False)
    spain.equal("Spain's seat declines", declined["answered"], "declined")
    offered = spain.answers("make_peace from Spain's seat", "make_peace", civ="Denmark")
    spain.equal("the peace goes to the model playing Denmark", offered.get("proposed_to_human"), "Denmark")
    end_turn_forced(spain, 184, "Spain offers peace back.")
    turn_comes_back(spain, "Spain", 184)
    hear_and_acknowledge(
        spain,
        "the conquistador's blocked move reopens Spain's turn",
        "Your Conquistador (id %d) at (48,23) will not continue to (49,23): it would end this turn on the destination,"
        " which it can no longer enter" % SPANISH_CONQUISTADOR,
    )
    end_turn_forced(spain, 184, "Spain passes.")
    turn_comes(c, "Denmark", 184)
    c.refuses(
        "answer_deal while a game message is unread", "answer_deal", "unread game message", civ="Spain", accept=False
    )
    hear_and_acknowledge(c, "Spain's refusal reaches Denmark's model", "Spain declined your offer")
    declined = c.answers("answer_deal: Denmark declines the peace", "answer_deal", civ="Spain", accept=False)
    c.equal("Denmark declines", declined["answered"], "declined")
    met = c.answers("briefing after both refusals", "briefing")["diplomacy"]["civilizations_met"]
    c.equal(
        "the war on Spain and Songhai goes on",
        sorted(m["civilization"] for m in met if m["at_war"]),
        ["Songhai", "Spain"],
    )
    c.answers("end_turn 184", "end_turn", summary="mcp_checks: Denmark refuses Spain's peace.")
    turn_comes(spain, "Spain", 185)
    hear_and_acknowledge(spain, "Denmark's refusal reaches Spain's model", "Denmark declined your offer")
    spain.refuses(
        "end_turn with force while a policy waits",
        "end_turn",
        "policy: you can adopt a social policy",
        summary="refused",
        force=True,
    )
    spain.answers("adopt_policy: Spain opens Honor", "adopt_policy", policy="POLICY_BRANCH_HONOR")
    end_turn_forced(spain, 185, "Spain hears the refusal.")
    release_seat(spain, "Spain")
    spain.mcp.close()


SCENARIO = [
    connecting,
    naming,
    turn_150_status,
    spies_religion_and_neighbours,
    works_and_the_empire,
    research_and_policies,
    culture_and_faith_in_hundredths,
    game_rules,
    every_unit_city_and_civ,
    deal_preview,
    refusals,
    turn_150_actions,
    turn_151,
    seats,
    turn_152,
    turn_153,
    turn_154,
    turn_155,
    turn_156,
    turn_157,
    turn_158,
    turn_159,
    turn_160,
    turn_161,
    turn_162,
    turn_163,
    turn_164,
    turn_165,
    turn_166,
    turn_167,
    turn_168_pop_ups_raised_through_lua,
    turn_168_war_on_spain,
    turn_168_with_a_second_model,
    turn_169,
    turn_170,
    turn_171,
    turn_171_tombouctu_captured,
    turn_171_cities_change_hands,
    turn_172,
    turn_172_free_choices,
    refusals_at_turn_172,
    turn_172_seats_taken,
    turn_172_message_center,
    turn_172_seats_play,
    turn_173,
    turn_174,
    turn_175,
    turns_176_to_180,
    turn_181,
    turn_182_world_congress,
    turn_183_congress_results,
    turn_183_songhai_refused,
    peace_offered_both_ways,
]
# Steps that only look: when one fails, the steps after it still find the game as they expect.
READ_ONLY = {
    turn_150_status,
    spies_religion_and_neighbours,
    works_and_the_empire,
    research_and_policies,
    culture_and_faith_in_hundredths,
    game_rules,
    every_unit_city_and_civ,
    deal_preview,
}


def run():
    """Plays the scenario in order and returns its results. A step that changes the game, or may have, and ends early
    stops the scenario, since every later step expects the game as the earlier ones left it."""
    c = Checks(Mcp())
    for number, step in enumerate(SCENARIO):
        print(step.__name__.replace("_", " "), flush=True)
        try:
            step(c)
        except StepStopped:
            pass
        except Exception as e:  # a missing field or a dropped connection
            c.check("%s ran to the end" % step.__name__, False, "%s: %s" % (type(e).__name__, e))
        else:
            continue
        if step not in READ_ONLY:
            skipped = [s.__name__ for s in SCENARIO[number + 1 :]]
            if skipped:
                c.check("the scenario ran to the end", False, "not run: " + ", ".join(skipped))
            break
    return c.results


def main():
    results = run()
    failed = [r for r in results if not r.passed]
    print("%d checks, %d failed" % (len(results), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
