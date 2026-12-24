r"""Checks a build of the plugin in Civilization V: Bazaar's checker starts the game with the build, loads
saves/mcp_test.Civ5Save and hands the game over; mcp_checks.py then calls the plugin over MCP. The checker takes the
game back and hands it over again, and reload_checks.py loads saves/mcp_reload.Civ5Save, whose plugins differ, so
that Bazaar reloads the plugins while models are connected. Then the checker takes the game back, closes it, puts the
player's files back and checks that nothing crashed.

    python tests/ingame/run.py [--hold] [package.civ5mod or mod folder]

--hold leaves the game handed over after the MCP checks, to play on over MCP from where they stop, until python -m
bazaar_check --hand-back; the reload check then does not run. Without a package or folder it checks the mod folder
build.cmd made, as a test build: its mod version is raised into the range Bazaar's checker keeps for test builds, so it
never replaces an installed copy of the released mod. Either way, the copy the checker installs also holds the reload
check's plugin, which reload_plugin\build.cmd builds. A run takes about six minutes and needs what
bazaar_check/README.md lists, with Bazaar and its VMC Bootstrap installed.
"""

import contextlib
import filecmp
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
MOD_SOURCE = os.path.join(REPO, "MCPServer", "mod")
CODE_SOURCE = os.path.join(REPO, "MCPServer", "src")
PROJECT = os.path.join(MOD_SOURCE, "MCPServer.civ5proj")
BUILT = os.path.join(REPO, "MCPServer", "Build")
SAVE = os.path.join(HERE, "saves", "mcp_test.Civ5Save")
RELOAD_SAVE = os.path.join(HERE, "saves", "mcp_reload.Civ5Save")
SCREENSHOT = os.path.join(REPO, "Build", "ingame", "game.png")
# The checker loads saves only from the player's saves folder, so the save goes there for the run under its own name.
STAGED = "MCP Server checks"
RELOAD_STAGED = "MCP Server reload check"
# The hand_over steps' messages: the checker prints each once the game is handed over, and that line starts the checks.
HAND_OVER = "mcp_checks.py is calling the plugin over MCP."
RELOAD_HAND_OVER = "reload_checks.py is reloading the plugins under connected models."
RELOAD_SOURCE = os.path.join(HERE, "reload_plugin", "src")
SCREENSHOT_SECONDS = 60
AUTO_END_TURN_ON = re.compile(rb"^(SinglePlayerAutoEndTurnEnabled[ \t]*=[ \t]*)1\b", re.M)

sys.path.insert(0, HERE)
import mcp_checks  # noqa: E402
import reload_checks  # noqa: E402
from bazaar_check import CheckError, files, runner  # noqa: E402

RELOAD_PLUGIN_BUILT = os.path.join(RELOAD_SOURCE, "out", reload_checks.RELOAD_PLUGIN)
# Loading the scenario's save with the reload plugin on would reload the plugins and add a notice to the scenario's game.
CHECKS_TOML = """mods = [%(mod)s]
plugin_order = ["MCPServer.dll", { file = %(reload_plugin)s, skip = true }]
lua_errors_expected = %(lua_errors_expected)s

[[steps]]
plugin = "MCPServer.dll"
status = "Loaded"

[[steps]]
plugin = %(reload_plugin)s
status = "Skipped"

[[steps]]
load = %(save)s

[[steps]]
hand_over = %(hand_over)s

[[steps]]
log = "Lua.log"
has = "left the leader screen for the model"
what = "the plugin's UI left a leader screen for the model"
"""
# Checks of the screen the scenario leaves, which a game played on with --hold no longer shows.
CLOSED_CHECKS_TOML = """
[[steps]]
lua = 'ContextPtr:LookUpControl("/InGame/GreatWorkSplash"):IsHidden()'
what = "the Great Work pop-up the model acknowledged is closed"

[[steps]]
lua = 'ContextPtr:LookUpControl("/InGame/WhosWinningPopup"):IsHidden()'
what = "the Who's Winning screen the model acknowledged is closed"

[[steps]]
lua = 'ContextPtr:LookUpControl("/InGame/LeagueSplash"):IsHidden()'
what = "the World Congress screens the model acknowledged are closed"

[[steps]]
lua = 'ContextPtr:LookUpControl("/LeaderHeadRoot"):IsHidden()'
what = "no leader screen is left open"
"""
# The reload check loads another save, so it comes after every check of the scenario's game.
RELOAD_TOML = """
[[steps]]
log = "Lua.log"
lacks = %(lua_error)s
what = "Lua.log has no Lua errors before the reload"

[[steps]]
hand_over = %(hand_over)s
"""


def stop(message):
    raise SystemExit("run: " + message)


def say(message):
    print("run: " + message, flush=True)


def toml_text(value):
    return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')


def project_field(name):
    with open(PROJECT, encoding="utf-8-sig") as f:
        return re.search(r"<%s>([^<]+)</%s>" % (name, name), f.read()).group(1).strip()


def newest_source():
    paths = [
        p for p in glob.glob(os.path.join(CODE_SOURCE, "*")) if os.path.splitext(p)[1] in (".cpp", ".h", ".vcproj")
    ]
    paths += [
        p for p in glob.glob(os.path.join(MOD_SOURCE, "*")) if os.path.splitext(p)[1] in (".lua", ".xml", ".civ5proj")
    ]
    return max(paths, key=os.path.getmtime)


def test_build(folder):
    """The mod folder build.cmd made, copied into folder as a test build, or a reason to stop."""
    built = os.path.join(BUILT, project_field("Name"))
    modinfo = glob.glob(os.path.join(built, "*.modinfo"))
    if not modinfo:
        stop("%s holds no built mod; build the plugin with MCPServer\\build.cmd first" % built)
    source = newest_source()
    if os.path.getmtime(source) > os.path.getmtime(modinfo[0]):
        stop("%s changed after the last build; build the plugin with MCPServer\\build.cmd first" % source)
    version = files.TEST_VERSION + int(project_field("ModVersion"))
    if version >= files.ANY_VERSION:
        stop("test mod version %d is not below the checker's %d" % (version, files.ANY_VERSION))
    staged = os.path.join(folder, "%s (v %d)" % (project_field("Name"), version))
    shutil.copytree(built, staged)
    path = os.path.join(staged, os.path.basename(modinfo[0]))
    with open(path, "rb") as f:
        text = f.read()
    marked, count = re.subn(rb'(<Mod\b[^>]*\bversion=")\d+(")', rb"\g<1>%d\g<2>" % version, text, count=1)
    if count != 1:
        stop("%s has no mod version to change" % path)
    with open(path, "wb") as f:
        f.write(marked)
    say("checking the build as test mod version %d" % version)
    return staged


def test_copy(source, folder):
    """A copy of the given mod folder or package in folder, under the name the checker gives its folder in MODS."""
    try:
        found, target = files.PlayerFiles(files.user_folder()).stage(source, folder)
    except CheckError as e:
        stop(str(e))
    copy = os.path.join(folder, os.path.basename(target))
    if os.path.isfile(source):
        os.rename(found, copy)
    else:
        shutil.copytree(source, copy)
    return copy


def add_reload_plugin(mod):
    """Puts the reload check's plugin in the test copy of the mod, listed in its mod description, where Bazaar looks
    for a mod's plugins."""
    sources = [p for p in glob.glob(os.path.join(RELOAD_SOURCE, "*")) if os.path.splitext(p)[1] in (".cpp", ".vcproj")]
    if not os.path.exists(RELOAD_PLUGIN_BUILT):
        stop("%s is missing; build it with tests\\ingame\\reload_plugin\\build.cmd first" % RELOAD_PLUGIN_BUILT)
    newest = max(sources, key=os.path.getmtime)
    if os.path.getmtime(newest) > os.path.getmtime(RELOAD_PLUGIN_BUILT):
        stop("%s changed after the last build; build it with tests\\ingame\\reload_plugin\\build.cmd first" % newest)
    shutil.copy(RELOAD_PLUGIN_BUILT, mod)
    with open(RELOAD_PLUGIN_BUILT, "rb") as f:
        md5 = hashlib.md5(f.read()).hexdigest().upper()
    entry = b'<File md5="%s" import="0">%s</File>' % (md5.encode(), reload_checks.RELOAD_PLUGIN.encode())
    path = glob.glob(os.path.join(glob.escape(mod), "*.modinfo"))[0]
    with open(path, "rb") as f:
        text = f.read()
    listed, count = re.subn(rb"(\s*)</Files>", rb"\g<1>  " + entry + rb"\g<1></Files>", text, count=1)
    if count != 1:
        stop("%s lists no files to add the reload check's plugin to" % path)
    with open(path, "wb") as f:
        f.write(listed)


def auto_end_turn_off():
    """Switches the game's Auto End Turn option off, and leaves it off: with it on, the game ends a turn by itself once
    no unit needs orders, before the checks end it."""
    path = os.path.join(files.user_folder(), "UserSettings.ini")
    try:
        with open(path, "rb") as f:
            text = f.read()
    except FileNotFoundError:
        return
    off, count = AUTO_END_TURN_ON.subn(rb"\g<1>0", text)
    if count:
        with open(path + ".mcp-checks", "wb") as f:
            f.write(off)
        os.replace(path + ".mcp-checks", path)
        say("Auto End Turn was on, so this run switched it off; switch it back on in the game's options when you play")


@contextlib.contextmanager
def staged_save(save, name):
    """A test save in the player's saves folder for the run, under that name. A copy already there is left in place
    afterwards: it may be another run's."""
    folder = os.path.join(files.user_folder(), files.SAVES)
    os.makedirs(folder, exist_ok=True)
    staged = os.path.join(folder, name + ".Civ5Save")
    ours = not os.path.exists(staged)
    if not ours and not filecmp.cmp(staged, save, shallow=False):
        stop("%s is not this repository's test save; move it away, then run this again" % staged)
    try:
        if ours:
            shutil.copyfile(save, staged)
        yield
    finally:
        if ours:
            with contextlib.suppress(FileNotFoundError):
                os.remove(staged)


@contextlib.contextmanager
def staged_chats():
    """The test game's Message Center chats, which the checks write in the player's MCP folder. Only the test save has
    this game, so chats already there are a cut-short run's, and are removed before the run as well as after."""
    mcp = os.path.join(files.user_folder(), "MCP")
    folder = os.path.join(mcp, mcp_checks.TEST_GAME_ID)
    shutil.rmtree(folder, ignore_errors=True)
    ours_mcp = not os.path.exists(mcp) or not os.listdir(mcp)
    try:
        yield
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        if ours_mcp:
            with contextlib.suppress(OSError):
                os.rmdir(mcp)


def screenshot():
    """A picture of the game window as the checks left it, in Build\\ingame: what was on screen if a check failed."""
    script = os.path.join(HERE, "screenshot.ps1")
    try:
        with contextlib.suppress(FileNotFoundError):
            os.remove(SCREENSHOT)
        os.makedirs(os.path.dirname(SCREENSHOT), exist_ok=True)
        done = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-Path", SCREENSHOT],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=SCREENSHOT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as e:
        say("no picture of the game window: %s" % e)
        return
    if done.returncode == 0:
        say("the game window is in %s" % SCREENSHOT)
    else:
        say("no picture of the game window: %s" % done.stderr.strip()[:200])


def check_while_handed_over(hold):
    try:
        return mcp_checks.run()
    finally:
        try:
            screenshot()
        finally:
            if hold:
                say("the game is yours: hand it back with python -m bazaar_check --hand-back in tests\\ingame")
            elif not files.hand_back():
                say("the checker was not waiting for the game back")


def reload_while_handed_over():
    try:
        return reload_checks.run(RELOAD_STAGED, say)
    finally:
        if not files.hand_back():
            say("the checker was not waiting for the game back")


def follow(log, checker):
    """The lines the checker writes to its log, as it writes them, until it ends. log is read as bytes, so a character
    split across two reads is decoded only once its line is whole."""
    pending = b""
    while True:
        ended = checker.poll() is not None
        data = log.read()
        if data:
            pending += data
            *lines, pending = pending.split(b"\n")
            for line in lines:
                yield line.rstrip(b"\r").decode("utf-8", "replace")
        elif ended:
            if pending:
                yield pending.rstrip(b"\r").decode("utf-8", "replace")
            return
        else:
            time.sleep(0.5)


def run_checker(checks_file, folder, hand_overs):
    """Plays the checks file, calling hand_overs[text] once the checker prints that hand_over step's text. Returns what
    each call returned, by text, without the texts the checker ended before, and the checker's exit code.
    The checker writes to a log rather than to this script, so it outlives this script if this script is killed: it
    still puts the player's files back, once given the game back with python -m bazaar_check --hand-back. Ctrl+C
    reaches both, and the checker then stops by its own rules."""
    log_path = os.path.join(folder, "checker.log")
    with open(log_path, "w", encoding="utf-8") as out:
        checker = subprocess.Popen(
            [sys.executable, "-B", "-m", "bazaar_check", checks_file],
            cwd=HERE,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        )
    results = {}
    with open(log_path, "rb") as log:
        try:
            for line in follow(log, checker):
                print(line, flush=True)
                for text, at_hand_over in hand_overs.items():
                    if text not in results and text in line:
                        results[text] = at_hand_over()
        finally:
            for line in follow(log, checker):
                print(line, flush=True)
    return results, checker.wait()


def main(argv):
    sys.stdout.reconfigure(errors="replace")
    hold = "--hold" in argv
    argv = [a for a in argv if a != "--hold"]
    if not os.path.exists(RELOAD_SAVE):
        stop("%s is missing; make it with tests\\ingame\\make_save.py --reload" % RELOAD_SAVE)
    folder = tempfile.mkdtemp(prefix="mcp checks ")
    try:
        if argv:
            mod = test_copy(os.path.abspath(argv[0]), folder)
        else:
            mod = test_build(folder)
        add_reload_plugin(mod)
        hand_overs = {HAND_OVER: lambda: check_while_handed_over(hold)}
        checks_file = os.path.join(folder, "checks.toml")
        with open(checks_file, "w", encoding="utf-8") as f:
            f.write(
                CHECKS_TOML
                % {
                    "mod": toml_text(mod),
                    "reload_plugin": toml_text(reload_checks.RELOAD_PLUGIN),
                    "save": toml_text(STAGED),
                    "hand_over": toml_text(HAND_OVER),
                    # Until civ5-bazaar#183 is fixed, the plugin's Lua functions fail after the reload, so RELOAD_TOML
                    # checks Lua.log before it.
                    "lua_errors_expected": "false" if hold else "true",
                }
            )
            if not hold:
                f.write(CLOSED_CHECKS_TOML)
                f.write(
                    RELOAD_TOML % {"hand_over": toml_text(RELOAD_HAND_OVER), "lua_error": toml_text(runner.LUA_ERROR)}
                )
                hand_overs[RELOAD_HAND_OVER] = reload_while_handed_over
        auto_end_turn_off()
        with staged_save(SAVE, STAGED), staged_save(RELOAD_SAVE, RELOAD_STAGED), staged_chats():
            ran, code = run_checker(checks_file, folder, hand_overs)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if HAND_OVER not in ran:
        stop("the checker ended before it handed the game over, so the MCP checks did not run")
    results = ran[HAND_OVER] + ran.get(RELOAD_HAND_OVER, [])
    if not hold and RELOAD_HAND_OVER not in ran:
        results.append(
            mcp_checks.Result("the reload check ran", False, "the checker ended before it handed the game over again")
        )
    failed = [r for r in results if not r.passed]
    print(
        "MCP checks: %d, failed %d. Bazaar's checks: %s." % (len(results), len(failed), "failed" if code else "passed")
    )
    return 1 if failed or code else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
