# In-game checks

`run.py` checks a build of the plugin in Civilization V the way a model uses it, but with a script in the model's place, so every run makes the same calls and nobody needs to be at the keyboard.

```
python tests\ingame\run.py [--hold] [package.civ5mod or mod folder]
```

Without an argument it checks the mod folder `MCPServer\build.cmd` made, and refuses if a source file changed after that build. It installs the build as a test build, with its mod version raised into the range Bazaar's checker keeps for test builds, so a copy of the released mod you have installed, such as Steam's, is never replaced. Given a package or a mod folder, it checks that one: use this for a release's package, and know that it takes the place of an installed copy of the same mod version for the run. Either way, the copy it installs also holds the reload check's small plugin (see below). The plugin must report the release that `VERSION` names, or a check fails.

A run takes about six minutes and prints PASS or FAIL for each check, then a one-line summary.

If `run.py` itself is killed part way, the checker carries on without it. While the game is handed over, the checker waits for it: run `python -m bazaar_check --hand-back` in `tests\ingame` and it closes the game and puts your files back. A killed run also leaves the test saves in your saves folder as `MCP Server checks` and `MCP Server reload check`: later runs use them as they are, and you can delete them. Ctrl+C in `run.py`'s window reaches the checker too, which then stops as `bazaar_check\README.md` describes.

## What a run does

1. Bazaar's checker, the `bazaar_check` folder, starts Civilization V through Steam with the build and the mods it needs, and loads `saves\mcp_test.Civ5Save`.
2. It hands the game over, and `mcp_checks.py` calls the plugin's tools over MCP in a fixed order, checking each answer. It plays Denmark from turn 150 to turn 184, India's turn 151 from a seat, and India's turns 168 and 169 from a second MCP session, the way a second model joins a game. From turn 172 to 175, two more sessions play Spain as Denmark's opponent and India as its teammate, as two more models would. They take their seats again from turn 181 to 183, and the teammate's session also leaves and comes straight back. At the end, Spain's model and Denmark each offer the other peace, and each declines. A few checks run Lua in the game through its tuner port, as FireTuner does: to do what the human at the screen would, such as answering the game's question about a captured worker, and to set up what the turns played could not reach, such as a city capture or a nearly sunk ship.
3. Before handing the game back, `run.py` saves a picture of the game window to `Build\ingame\game.png`: if a check failed, it shows what was on screen.
4. The checker takes the game back and checks in `Lua.log` that the plugin's UI closed the leader screen the checks opened. It also checks that the Great Work pop-up, the Who's Winning screen and the World Congress screens the checks acknowledged are closed, and that no leader screen is left open.
5. It hands the game over again, and `reload_checks.py` checks what happens to connected models when Bazaar reloads the plugins. One model takes Songhai's seat and waits for its turn, and a second model only names itself. The check then loads `saves\mcp_reload.Civ5Save`, a game saved with a second plugin switched on, one that does nothing. That save lists different plugins from the running game, so Bazaar unloads every plugin and loads them again, the MCP plugin with them. The check makes sure that the waiting model is told why its wait ended, that both models have to name themselves again, and that a model can then take a seat in the loaded game.
6. The checker takes the game back, closes it, puts back everything it changed in your Civilization V folder, and checks that no plugin crashed and that `Lua.log` has no Lua errors. Until Bazaar's bug spradlin-dev-bazaar/civ5-bazaar#183 is fixed, the plugin's Lua functions fail after the reload in step 5, so a run with the reload check looks for Lua errors just before the reload instead.

After `--hold`, the screen checks in step 4 and the reload check in step 5 are left out, because you have played on.

## Before the first run

It needs what `bazaar_check\README.md` lists: Python 3.11 or newer, `EnableTuner = 1` and `LoggingEnabled = 1` in the game's `config.ini`, DirectX 11 chosen in Steam, and Bazaar 0.6, from its GitHub release, with its VMC Bootstrap installed. Close Civilization V first.

Build the reload check's plugin with the folder of the Bazaar SDK that the plugin builds with, as in `tests\ingame\reload_plugin\build.cmd "C:\Bazaar 0.6 SDK"`. Like the plugin, it needs Visual C++ 2008. `run.py` refuses to start until it is built, and again after its source changes.

This branch builds the plugin for Bazaar 0.6, and main builds it for Bazaar 0.5. After switching between them, delete `MCPServer\src\out` before you build. Otherwise the build keeps files compiled for the other Bazaar version, and the game crashes when it runs the plugin.

If the game's Auto End Turn option is on, `run.py` switches it off before it starts the game, and leaves it off. With it on, the game ends a turn by itself as soon as no unit needs orders, before the checks end it, and the checks stop there. Switch it back on in the game's options when you play.

The checker loads saves only from your saves folder, so `run.py` copies the two test saves there as `MCP Server checks` and `MCP Server reload check` for the run and deletes them afterwards. A copy that was there already is left in place, and a different save of either name stops the run.

## The test saves

`mcp_test.Civ5Save` is a small Continents Plus map at quick pace with six civilizations in three teams of two (Spain and Songhai, Denmark and India, Russia and Poland) and six city-states. The game's AI played every civilization for 150 turns; the save starts on turn 150, in the Renaissance, with you as Denmark. It needs only Bazaar, its VMC Bootstrap and this plugin.

`mcp_reload.Civ5Save` is a two-player game, America against Rome, saved on its first turn while this plugin and the reload check's plugin were running.

`make_save.py` makes the saves: `python tests\ingame\make_save.py` makes the test save, and `python tests\ingame\make_save.py --reload` makes the reload save. A save made with one version of Bazaar loads only with that version, so each version of Bazaar needs its own saves, and a new test save changes the values the checks expect.

## Why the checks can be exact

The game's AI makes the same moves when it gets the same orders, so a run that sends the same calls in the same order plays the same game, down to which leader makes which offer. Changing the calls or their order changes everything after them. A check that then fails says what the game gave instead: first decide whether that answer is right, and only then put it in place of the old one.

## Adding a check

`mcp_checks.py` holds the scenario: the steps listed in `SCENARIO`, each a function that plays part of the game. In a step:

- `c.answers(label, tool, **arguments)` calls a tool, checks that it answered, and returns the answer;
- `c.equal(label, actual, expected)` checks a value against the one this save gives;
- `c.refuses(label, tool, pattern, **arguments)` checks that a tool refuses, with a reason matching the pattern.

```python
spies = c.answers("spies", "spies")
c.equal("spies names the spy in Gao", [s["city"] for s in spies["spies"]], ["Gao"])
c.refuses("congress before the World Congress is founded", "congress", "has not been founded")
```

A check that only reads the game can go in any step. A call that changes the game goes in a new step at the end of `SCENARIO`, so that it does not change what the game does before the checks already there. Ids of cities and units come from the save. A new tool in the plugin also goes in `TOOLS`, which the first step checks against the plugin's list.

A refused call, an answer a step cannot use, or a call `c.refuses` expected to be refused but that went through, ends that step. When the step only looks at the game (those in `READ_ONLY`), the steps after it still run; otherwise the scenario stops there and says which steps it did not run.

To try the checks against a game you have open, copy the test save into your saves folder, load it with this plugin switched on, and run `python tests\ingame\mcp_checks.py`. The game needs `EnableTuner = 1` in `config.ini` for this too, since some checks run Lua in it.

To find the next steps, run `python tests\ingame\run.py --hold`: after the checks, the game stays handed over, so you can play on over MCP from exactly where they stop. The game repeats itself only if the next run makes the same calls, so write down each call that changes the game, in order. Hand the game back with `python -m bazaar_check --hand-back` in `tests\ingame`.

## The checker

`bazaar_check` is a copy of Bazaar's checker from the plugin template in the Bazaar 0.6 SDK. When a Bazaar release changes the checker, replace this copy with the one in that release's SDK. The scripts here use more of the copy than its checks. `mcp_checks.py` uses its tuner client, `tuner.py`. `reload_checks.py` and `make_save.py` use its game client, `game.py`. `run.py` and `make_save.py` use its file helpers, `files.py`. `make_save.py` also calls `_through_load_screen`, a method that `game.py` uses only inside itself, so a new copy may change it without notice. After replacing the copy, run the checks once, and check that the new `game.py` still has `_through_load_screen` with the same parameters.
