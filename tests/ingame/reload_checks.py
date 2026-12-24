"""The reload check: loading a save whose plugins differ from the running game's makes Bazaar 0.6 unload every plugin and
load them again, the MCP plugin with them, while models are connected to it."""

import contextlib
import threading
import time
import urllib.error

import mcp_checks as m
from bazaar_check import CheckError, game

MCP_PLUGIN, RELOAD_PLUGIN = "MCPServer.dll", "McpReloadCheck.dll"
BOTH_LOADED = {MCP_PLUGIN: "Loaded", RELOAD_PLUGIN: "Loaded"}
WAIT_SECONDS = 55


def plugin_statuses(g):
    return {row[0]: row[1] for row in g.plugins() if row[0] in (MCP_PLUGIN, RELOAD_PLUGIN)}


def waiting_for_turn(seat):
    """Starts wait_for_my_turn on its own thread, and returns the thread and a dict that gets the wait's answer, or the
    error that ended it."""
    ended = {}

    def wait():
        try:
            ended["answer"] = seat.mcp.call("wait_for_my_turn", timeout_seconds=WAIT_SECONDS)
        except Exception as e:  # a refusal or a dropped connection, either of which the check reports
            ended["error"] = "%s: %s" % (type(e).__name__, e)

    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    return thread, ended


def server_answers(mcp, seconds=120):
    """Waits for the reloaded plugin's server without initialize, which would give the session a new id."""
    deadline = time.time() + seconds
    while True:
        try:
            return mcp.rpc("tools/list")
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            if time.time() > deadline:
                raise
            time.sleep(2)


def plugins_reload_under_models(c, g, save_name):
    m.start_session(c, "Reload", "1")
    taken = c.answers("take_seat Songhai", "take_seat", civ="Songhai")
    c.equal("the first model plays Songhai", taken["playing"], "Songhai")
    other = m.another_model(c, "Reload", "2")
    thread, ended = waiting_for_turn(c)
    time.sleep(3)
    c.check("Songhai's model is still waiting when the save loads", thread.is_alive(), ended)
    g.load(save_name)
    thread.join(WAIT_SECONDS + 15)
    c.equal(
        "a wait under way when the plugins reload ends with the reason",
        ended,
        {"error": "Refused: the game is shutting down"},
    )
    with contextlib.suppress(CheckError):
        g.wait("Bazaar running the saved game's plugins", lambda: plugin_statuses(g) == BOTH_LOADED, 60)
    c.equal("the saved game's plugins run", plugin_statuses(g), BOTH_LOADED)
    server_answers(other.mcp)
    other.equal(
        "a session from before the reload has to name itself again",
        other.answers("status from before the reload", "status").get("playing_as"),
        "nobody yet: call set_identity before acting",
    )
    status = c.answers("status for Songhai's model", "status")
    c.equal(
        "Songhai's model has to name itself again",
        status.get("playing_as"),
        "nobody yet: call set_identity before acting",
    )
    # After a load without a reload, the plugin would remember the seat and answer that it was lost.
    c.equal(
        "Songhai's model starts over as a new session",
        status.get("seat"),
        "none claimed: you act for the human's own civilization",
    )
    named = other.answers("set_identity after the reload", "set_identity", provider="Test", model="Reload", version="2")
    other.equal("the session is named again", named.get("playing_as"), "Test Reload 2")
    taken = other.answers("take_seat Rome after the reload", "take_seat", civ="Rome")
    other.equal("the reloaded plugin seats the model on Rome", taken["playing"], "Rome")


def run(save_name, say):
    """Plays the reload check on the game the checker hands over, which is the game mcp_checks.py leaves, and returns its
    results. The check takes Songhai's seat, so that game must still have Songhai, with no model in its seat."""
    c = m.Checks(m.Mcp())
    g = game.Game(say=say)
    try:
        g.tuner.connect(60)
        print("plugins reload under models", flush=True)
        plugins_reload_under_models(c, g, save_name)
    except m.StepStopped:
        pass
    except Exception as e:  # a missing field, a dropped connection or a game that did not load
        c.check("the reload check ran to the end", False, "%s: %s" % (type(e).__name__, e))
    finally:
        g.tuner.close()
    return c.results
