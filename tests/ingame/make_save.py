"""Makes the test saves that the in-game checks load, for the Bazaar version that the plugin is built for. Bazaar's
checker starts the game with the build and hands it over, and this script makes the save.

    python tests/ingame/make_save.py [--reload]

Without --reload it makes saves/mcp_test.Civ5Save: it sets up the test game, has the game's AI play every
civilization to turn 150, and saves the game as Denmark. With --reload it makes saves/mcp_reload.Civ5Save: a new
two-player game, saved on its first turn while the plugin and the reload check's plugin run.

It checks the build run.py would check, and needs what run.py needs. A save made with one version of Bazaar loads only
with that version, so each version of Bazaar needs its own saves, and a new test save changes the values the checks
expect.
"""

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import reload_checks  # noqa: E402
import run  # noqa: E402
from bazaar_check import files, game  # noqa: E402

# A save made by hand stays after the run, so the game is saved under a name a player is unlikely to have.
SAVE_NAME = "MCP Server new test save"
HAND_OVER = "make_save.py is making a save."
TURNS = 150
DENMARK = 2
OBSERVER = 6
AUTOPLAY_SECONDS = 4 * 60 * 60

CHECKS_TOML = """mods = [%(mod)s]

[[steps]]
plugin = "MCPServer.dll"
status = "Loaded"

[[steps]]
hand_over = %(hand_over)s
"""
RELOAD_CHECKS_TOML = """mods = [%(mod)s]
plugin_order = ["MCPServer.dll", %(reload_plugin)s]

[[steps]]
start_game = "duel"

[[steps]]
hand_over = %(hand_over)s
"""

# Players 0 to 5 in teams of two, so Denmark is player 2. Autoplay moves the human to the observer slot; without one,
# it kills player 0's units and cities instead.
SET_UP = r"""
local civs = {"CIVILIZATION_SPAIN", "CIVILIZATION_SONGHAI", "CIVILIZATION_DENMARK", "CIVILIZATION_INDIA",
    "CIVILIZATION_RUSSIA", "CIVILIZATION_POLAND"}
for _, civ in ipairs(civs) do
    if not GameInfo.Civilizations[civ] then
        print("%(refused)sthe test game needs " .. civ .. ", and a mod switched on has removed it")
        return
    end
end
local map
for row in GameInfo.MapScripts() do
    if row.FileName and string.find(row.FileName, "\\ContinentsPlus.lua", 1, true) then
        map = row.FileName
        break
    end
end
if not map then
    print("%(refused)sthe test game plays on the Continents Plus map, and the game lists no Continents Plus map script")
    return
end
PreGame.SetPrivateGame(false)
PreGame.SetGameType(GameTypes.GAME_SINGLE_PLAYER)
PreGame.ResetSlots()
PreGame.ResetGameOptions()
PreGame.ResetMapOptions()
PreGame.SetPersistSettings(false)
for i = 0, GameDefines.MAX_MAJOR_CIVS - 1 do
    local civ = civs[i + 1]
    if civ then
        if i > 0 then PreGame.SetSlotStatus(i, SlotStatus.SS_COMPUTER) end
        PreGame.SetCivilization(i, GameInfo.Civilizations[civ].ID)
        PreGame.SetTeam(i, i - i %% 2)
    elseif i == %(observer)d then
        PreGame.SetSlotStatus(i, SlotStatus.SS_OBSERVER)
        PreGame.SetSlotClaim(i, SlotClaim.SLOTCLAIM_UNASSIGNED)
    else
        PreGame.SetSlotStatus(i, SlotStatus.SS_CLOSED)
    end
end
PreGame.SetHandicap(0, GameInfo.HandicapInfos.HANDICAP_PRINCE.ID)
PreGame.SetGameSpeed(GameInfo.GameSpeeds.GAMESPEED_QUICK.ID)
PreGame.SetEra(GameInfo.Eras.ERA_ANCIENT.ID)
PreGame.SetLoadWBScenario(false)
PreGame.SetRandomMapScript(false)
PreGame.SetMapScript(map)
PreGame.SetRandomWorldSize(false)
PreGame.SetWorldSize(GameInfo.Worlds.WORLDSIZE_SMALL.ID)
PreGame.SetNumMinorCivs(6)
for row in GameInfo.Victories() do PreGame.SetVictory(row.ID, true) end
PreGame.SetGameOption("GAMEOPTION_QUICK_COMBAT", true)
PreGame.SetGameOption("GAMEOPTION_QUICK_MOVEMENT", true)
Events.SerialEventStartGame()
UIManager:SetUICursor(1)
"""

# Denmark plays its autoplay turns as a computer player, so it keeps the AI's handicap until it is set here.
HUMAN_AT_PRINCE = "PreGame.SetHandicap(%d, GameInfo.HandicapInfos.HANDICAP_PRINCE.ID)" % DENMARK
OBSERVING = "Game.GetAIAutoPlay() > 0 and Game.GetActivePlayer() == %d and Players[0]:IsAlive()" % OBSERVER
RETURNED = "Game.GetAIAutoPlay() == 0 and Game.GetActivePlayer() == %d and Players[%d]:IsTurnActive()" % (
    DENMARK,
    DENMARK,
)


def autoplay(g):
    shown = set()

    def returned():
        turn = g.turn()
        if turn % 10 == 0 and turn not in shown:
            shown.add(turn)
            run.say("turn %d" % turn)
        return turn >= TURNS and g.flag(game.IN_GAME, RETURNED)

    g.lua(game.IN_GAME, "Game.SetAIAutoPlay(%d, %d)" % (TURNS, DENMARK))
    if not g.flag(game.IN_GAME, OBSERVING):
        run.stop("the game did not move the player to the observer slot for the AI's turns")
    g.wait("the AI's %d turns" % TURNS, returned, AUTOPLAY_SECONDS)


def save_to(g, saved):
    made = g.save(SAVE_NAME)
    shutil.copyfile(made, saved)
    os.remove(made)
    run.say("the save is %s" % saved)


def make_test_save(g):
    run.say("setting up the test game")
    g._through_load_screen(game.FRONT_END, SET_UP % {"refused": game.REFUSED, "observer": OBSERVER}, 300)
    run.say("the game's AI plays every civilization to turn %d" % TURNS)
    autoplay(g)
    g.lua(game.IN_GAME, HUMAN_AT_PRINCE)
    save_to(g, run.SAVE)


def make_reload_save(g):
    running = reload_checks.plugin_statuses(g)
    if running != reload_checks.BOTH_LOADED:
        run.stop("the reload save needs both plugins running, and the game runs %s" % running)
    save_to(g, run.RELOAD_SAVE)


def while_handed_over(make):
    g = game.Game(say=run.say)
    try:
        g.tuner.connect(60)
        make(g)
        return True
    finally:
        g.tuner.close()
        if not files.hand_back():
            run.say("the checker was not waiting for the game back")


def main(argv):
    sys.stdout.reconfigure(errors="replace")
    unknown = [a for a in argv if a != "--reload"]
    if unknown:
        run.stop("%s is not an option: the only option is --reload" % unknown[0])
    reload = "--reload" in argv
    mine = os.path.join(files.user_folder(), files.save_rel(SAVE_NAME))
    if os.path.exists(mine):
        run.stop("%s is in the way; move it away, then run this again" % mine)
    folder = tempfile.mkdtemp(prefix="mcp save ")
    try:
        mod = run.test_build(folder)
        fields = {"mod": run.toml_text(mod), "hand_over": run.toml_text(HAND_OVER)}
        if reload:
            run.add_reload_plugin(mod)
            fields["reload_plugin"] = run.toml_text(reload_checks.RELOAD_PLUGIN)
        checks_file = os.path.join(folder, "checks.toml")
        with open(checks_file, "w", encoding="utf-8") as f:
            f.write((RELOAD_CHECKS_TOML if reload else CHECKS_TOML) % fields)
        run.auto_end_turn_off()
        make = make_reload_save if reload else make_test_save
        made, code = run.run_checker(checks_file, folder, {HAND_OVER: lambda: while_handed_over(make)})
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if HAND_OVER not in made:
        run.stop("the checker ended before it handed the game over, so no save was made")
    return 1 if code else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
