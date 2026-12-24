"""Make a release of the MCP server plugin.

    python tools/release.py check
    python tools/release.py build [--sdk FOLDER]
    python tools/release.py publish --notes FILE
    python tools/release.py workshop

check: every copy of the version agrees with VERSION, and the release number follows the last release tagged here, or,
on a branch for a newer Bazaar version, repeats a release from main (see below).
build: builds the DLL and its .civ5mod from scratch against the SDK of the Bazaar release on VERSION's sdk line,
downloaded from GitHub, or against a local SDK folder for a trial build, then checks what went into the package. Output
goes to Build\\release.
publish: fetches GitHub's tags, pushes the release's tag and publishes the GitHub release with the package, its debug
symbols and the given notes. It refuses a build made with --sdk, and a build from anything but a clean copy of the
release's branch that matches GitHub's. If it stops after pushing the tag, it says how to finish: delete any half-made
draft on GitHub, then run it again.
workshop: downloads the package published on GitHub and uploads it to the plugin's Steam Workshop item, with the
release's section of docs\\steam-workshop-changes.txt as the change note and docs\\steam-workshop-description.txt as
the description, then checks that Steam shows the new file. It refuses when the item already holds that file. It needs
Steam running and signed in to the account that owns the item, and the Sid Meier's Civilization V SDK installed from
Steam: tools\\workshop\\upload.cpp, a copy of Bazaar's uploader, makes ModBuddy's calls through ModBuddy's own
steam_api.dll.

main releases the plugin for the Bazaar version on Steam, which STEAM_BAZAAR_API names. A branch named bazaar-X.Y builds
the plugin for a newer Bazaar version, X.Y, which is not on Steam yet, and its VERSION names that version. A release
from that branch has the number of a release from main and holds that release's code, with nothing later from main. It
goes on GitHub as a pre-release tagged v<release>-bazaarX.Y, and never to the Steam Workshop. When Bazaar X.Y reaches
Steam, set STEAM_BAZAAR_API to it in the change that moves main's VERSION to Bazaar X.Y.

The steps around it are in .claude/skills/release. Building needs Visual C++ 2008, so a release is made on the
developer's machine.
"""

import argparse
import collections
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import winreg
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(REPO, "VERSION")
VERSION_HEADER = os.path.join(REPO, "MCPServer", "src", "McpVersion.h")
PROJECT = os.path.join(REPO, "MCPServer", "mod", "MCPServer.civ5proj")
WORKSHOP_TEXT = os.path.join(REPO, "docs", "steam-workshop-description.txt")
WORKSHOP_CHANGES = os.path.join(REPO, "docs", "steam-workshop-changes.txt")
BUILD_CMD = os.path.join(REPO, "MCPServer", "build.cmd")
BUILD_OUT = os.path.join(REPO, "MCPServer", "src", "out")
PACKAGES = os.path.join(REPO, "MCPServer", "Packages")
OUT = os.path.join(REPO, "Build", "release")
PLUGIN_REPO = "spradlin-dev-bazaar/civ5-mcp-plugin"
STEAM_BRANCH = "main"
STEAM_BAZAAR_API = (0, 5)
BAZAAR_REPO = "spradlin-dev-bazaar/civ5-bazaar"
SDK_ASSET = "*SDK*.zip"
DLLPLUGINS_LAST_API = (0, 5)
# libarchive, which reads the 7z format ModBuddy's packages use; Git's tar does not.
WINDOWS_TAR = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")

WORKSHOP_ITEM = 3827230313
GAME_APP = 8930
SDK_APP_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 16830"
STEAM_API = os.path.join("ModBuddy", "Extensions", "Application", "steam_api.dll")
UPLOADER = os.path.join(REPO, "tools", "workshop", "upload.cpp")
UPLOADER_OUT = os.path.join(REPO, "Build", "workshop")
DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
WEB_API_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError)
WEB_API_TRIES = 12
WEB_API_WAIT_SECONDS = 5
STEAM_OK = 1
# Steam's limit for a description or a change note is 8000 bytes, which may count C's closing zero.
MAX_STEAM_TEXT = 7999

NUMBER = "(?:0|[1-9][0-9]*)"
TRIPLE = r"(%s\.%s\.%s)" % (NUMBER, NUMBER, NUMBER)
FORMAT = re.compile(r"release %s\nbazaar %s\nsdk %s\n?" % (TRIPLE, TRIPLE, TRIPLE))
TAG = re.compile(r"v%s" % TRIPLE)
CHANGE_HEADING = re.compile(r"^\[b\]%s\[/b\]$" % TRIPLE, re.M)


class ReleaseError(Exception):
    pass


def numbers(text):
    return tuple(int(n) for n in text.split("."))


class Version(collections.namedtuple("Version", "release bazaar sdk")):
    @property
    def mod(self):
        return numbers(self.release)[2]

    @property
    def api(self):
        return numbers(self.sdk)[:2]


ReleaseState = collections.namedtuple(
    "ReleaseState", "branch clean head origin_head remote_tag github_release tags missing history"
)
MainHistory = collections.namedtuple("MainHistory", "holds_release later_commits")


def read_text(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def parse_version(text):
    found = FORMAT.fullmatch(text)
    if not found:
        raise ReleaseError(
            "VERSION should be 'release <major.minor.mod>', 'bazaar <major.minor.patch>' and "
            "'sdk <major.minor.patch>' on three lines; it reads %r" % text
        )
    version = Version(found.group(1), found.group(2), found.group(3))
    if numbers(version.sdk) < numbers(version.bazaar):
        raise ReleaseError(
            "VERSION's sdk %s is older than its bazaar %s; raise sdk to %s or newer"
            % (version.sdk, version.bazaar, version.bazaar)
        )
    bazaar_api = numbers(version.bazaar)[:2]
    if version.api != bazaar_api:
        raise ReleaseError(
            "VERSION's sdk %s is for Bazaar %d.%d, which Bazaar %s does not load plugins for; use an sdk from "
            "Bazaar %d.%d, or raise bazaar if the plugin needs that SDK"
            % (version.sdk, version.api[0], version.api[1], version.bazaar, bazaar_api[0], bazaar_api[1])
        )
    return version


def bazaar_sentence(version):
    return "Runs on Bazaar %s or a later %d.%d release." % (version.bazaar, version.api[0], version.api[1])


def release_sentence(version, name):
    return "This is %s %s, built with the Bazaar %s SDK." % (name, version.release, version.sdk)


def steam_line(version):
    return version.api == STEAM_BAZAAR_API


def release_branch(version):
    return STEAM_BRANCH if steam_line(version) else "bazaar-%d.%d" % version.api


def release_tag(version):
    if steam_line(version):
        return "v" + version.release
    return "v%s-bazaar%d.%d" % (version.release, version.api[0], version.api[1])


def next_release_advice(version):
    if steam_line(version):
        return "raise VERSION for the next release"
    return "release again after %s's next release" % STEAM_BRANCH


def mod_name(project):
    name = re.search(r"<Name>([^<]*)</Name>", project)
    if not name:
        raise ReleaseError("MCPServer.civ5proj names no mod")
    return name.group(1)


def disagreements(version, header, project, workshop):
    problems = []
    defined = re.search(r'#define MCP_SERVER_VERSION "([^"]*)"', header)
    if not defined or defined.group(1) != version.release:
        problems.append(
            "McpVersion.h has %s, not %s" % (defined.group(1) if defined else "no MCP_SERVER_VERSION", version.release)
        )
    mod = re.search(r"<ModVersion>([^<]*)</ModVersion>", project)
    if not mod or mod.group(1).strip() != str(version.mod):
        problems.append(
            "MCPServer.civ5proj's ModVersion is %s, not %d" % (mod.group(1) if mod else "missing", version.mod)
        )
    description = re.search(r"<Description>(.*?)</Description>", project, re.S)
    for sentence in (bazaar_sentence(version), release_sentence(version, mod_name(project))):
        if not description or sentence not in description.group(1):
            problems.append("MCPServer.civ5proj's description does not say %r" % sentence)
    if steam_line(version) and bazaar_sentence(version) not in workshop:
        problems.append("docs\\steam-workshop-description.txt does not say %r" % bazaar_sentence(version))
    elif not steam_line(version) and bazaar_sentence(version) in workshop:
        problems.append(
            "docs\\steam-workshop-description.txt says %r, but STEAM_BAZAAR_API names Bazaar %d.%d as the one on Steam; "
            "if Bazaar %d.%d is on Steam now, set STEAM_BAZAAR_API to it"
            % (bazaar_sentence(version), STEAM_BAZAAR_API[0], STEAM_BAZAAR_API[1], version.api[0], version.api[1])
        )
    return problems


def order_problems(release, tags):
    # The last number is also the game's mod version, which must never go down, so it never resets.
    released = sorted(numbers(m.group(1)) for m in (TAG.fullmatch(t) for t in tags) if m)
    new = numbers(release)
    if not released:
        return [] if new[2] == 1 else ["the first release's last number, its mod version, must be 1, not %d" % new[2]]
    last = released[-1]
    problems = []
    if new == last:
        problems.append(
            "v%s is tagged as released; raise VERSION for the next release, or, if it was never published, "
            "delete its tag here (git tag -d v%s) and on GitHub if it is there" % (release, release)
        )
    elif new[2] != last[2] + 1:
        problems.append(
            "the last number, the mod version, must be %d after v%s, not %d"
            % (last[2] + 1, ".".join(map(str, last)), new[2])
        )
    if new[:2] < last[:2]:
        problems.append("%d.%d goes below the last release's %d.%d" % (new[0], new[1], last[0], last[1]))
    return problems


def repeat_problems(version, tags, history):
    steam_tag = "v" + version.release
    if steam_tag not in tags:
        return [
            "%s is not released from %s; release it there first, then merge its tag into this branch"
            % (steam_tag, STEAM_BRANCH)
        ]
    problems = []
    if not history.holds_release:
        problems.append("this branch does not hold %s; merge its tag into this branch" % steam_tag)
    elif history.later_commits:
        count = history.later_commits
        problems.append(
            "this branch holds %d commit%s that %s made after %s, so it holds more than that release; %s"
            % (count, "" if count == 1 else "s", STEAM_BRANCH, steam_tag, next_release_advice(version))
        )
    if release_tag(version) in tags:
        problems.append(
            "%s is tagged as released; %s, or, if it was never published, delete its tag here (git tag -d %s) and on "
            "GitHub if it is there" % (release_tag(version), next_release_advice(version), release_tag(version))
        )
    return problems


def line_problems(version, tags, history):
    if steam_line(version):
        return order_problems(version.release, tags)
    return repeat_problems(version, tags, history)


def exported_api_version(data):
    # CivPluginApiVersion is data, not code: its address holds CivApiVersion, two ints (see CivPluginApi.h). PE32 only.
    try:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe : pe + 4] != b"PE\0\0":
            return None
        section_count = struct.unpack_from("<H", data, pe + 6)[0]
        optional_size = struct.unpack_from("<H", data, pe + 20)[0]
        optional = pe + 24
        if struct.unpack_from("<H", data, optional)[0] != 0x10B:
            return None
        export_rva = struct.unpack_from("<I", data, optional + 96)[0]
        sections = [
            struct.unpack_from("<8xIIII", data, optional + optional_size + 40 * i) for i in range(section_count)
        ]

        def at(rva):
            for virtual_size, address, raw_size, raw in sections:
                if address <= rva < address + max(virtual_size, raw_size):
                    return raw + rva - address
            raise ValueError("no section holds RVA %#x" % rva)

        name_count, functions, names, ordinals = struct.unpack_from("<IIII", data, at(export_rva) + 24)
        for i in range(name_count):
            start = at(struct.unpack_from("<I", data, at(names) + 4 * i)[0])
            if data[start : data.index(b"\0", start)] == b"CivPluginApiVersion":
                ordinal = struct.unpack_from("<H", data, at(ordinals) + 2 * i)[0]
                return struct.unpack_from(
                    "<ii", data, at(struct.unpack_from("<I", data, at(functions) + 4 * ordinal)[0])
                )
    except (struct.error, ValueError):
        return None
    return None


def package_problems(folder, version, name):
    modinfo = glob.glob(os.path.join(glob.escape(folder), "*.modinfo"))
    if len(modinfo) != 1:
        return ["the package has %d mod descriptions, not one" % len(modinfo)]
    text = read_text(modinfo[0])
    problems = []
    mod = re.search(r'<Mod [^>]*\bversion="(\d+)"', text)
    if not mod or int(mod.group(1)) != version.mod:
        problems.append("the package's mod version is %s, not %d" % (mod.group(1) if mod else "missing", version.mod))
    for sentence in (bazaar_sentence(version), release_sentence(version, name)):
        if sentence not in text:
            problems.append("the package's description does not say %r" % sentence)
    if "<AffectsSavedGames>1</AffectsSavedGames>" not in text:
        problems.append("the package's mod does not affect saved games, so a loaded save would leave it off")
    updates = re.findall(r"<UpdateDatabase>([^<]+)</UpdateDatabase>", text)
    needed = {"LICENSE.txt", "NOTICE.txt", "MCPServer.dll"}
    needed.update(re.findall(r"<File [^>]*>([^<]+)</File>", text))
    needed.update(updates)
    needed.update(re.findall(r'<EntryPoint [^>]*\bfile="([^"]+)"', text))
    for name in sorted(needed):
        if not os.path.isfile(os.path.join(folder, name)):
            problems.append("the package has no %s" % name)
    sql = [read_text(os.path.join(folder, n)) for n in updates if os.path.isfile(os.path.join(folder, n))]
    if version.api <= DLLPLUGINS_LAST_API and not any(
        re.search(r"INSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\"`\[]?DllPlugins\b[^;]*'MCPServer\.dll'", s, re.I) for s in sql
    ):
        problems.append("no database update in the package adds MCPServer.dll to DllPlugins, so Bazaar would skip it")
    dll = os.path.join(folder, "MCPServer.dll")
    if os.path.isfile(dll):
        with open(dll, "rb") as f:
            api = exported_api_version(f.read())
        if api != version.api:
            problems.append(
                "the package's DLL declares API %s, not %d.%d"
                % ("%d.%d" % api if api else "nothing", version.api[0], version.api[1])
            )
    return problems


def remote_commit(listing, tag):
    refs = {ref: sha for sha, ref in (line.split("\t") for line in listing.splitlines())}
    # An annotated tag's own line names the tag object; its ^{} line names the commit.
    return refs.get("refs/tags/%s^{}" % tag) or refs.get("refs/tags/" + tag)


def release_state(releases, tag):
    for found in releases:
        if found["tagName"] == tag:
            return "draft" if found["isDraft"] else "published"
    return None


def branch_problems(state, branch):
    problems = []
    if state.branch != branch:
        problems.append("this is not %s" % branch)
    if not state.clean:
        problems.append("there are uncommitted changes")
    if state.head != state.origin_head:
        problems.append("%s is not the same as GitHub's %s" % (branch, branch))
    return problems


def publish_problems(version, info, state, notes):
    tag = release_tag(version)
    # This release's own tag is judged by where it sits on GitHub, so a half-made release can be finished.
    problems = line_problems(version, [t for t in state.tags if t != tag], state.history)
    problems += branch_problems(state, release_branch(version))
    if info is None:
        problems.append("there is no build of %s; run build first" % version.release)
    else:
        if info["commit"] != state.head or not info["clean"]:
            problems.append("the build is not of this commit with nothing uncommitted; build again")
        if not info["downloaded_sdk"]:
            problems.append("the build used a local SDK; build again without --sdk")
    for name in state.missing:
        problems.append("the build has no %s; build again" % name)
    if state.github_release == "published":
        problems.append("%s is already released; %s" % (tag, next_release_advice(version)))
    elif state.github_release == "draft" and state.remote_tag == state.head:
        problems.append(
            "%s has a draft release on GitHub; check its files, then publish it there, "
            "or delete it and run publish again" % tag
        )
    elif state.github_release == "draft" and state.remote_tag:
        problems.append(
            "%s has a draft release on GitHub from another commit; delete the draft and its tag there, "
            "delete the tag here with git tag -d %s, then run publish again" % (tag, tag)
        )
    elif state.github_release == "draft":
        problems.append(
            "%s has a draft release on GitHub with no tag; delete the draft there, then run publish again" % tag
        )
    elif state.remote_tag and state.remote_tag != state.head:
        problems.append(
            "%s is on GitHub at another commit; delete that tag there and here (git tag -d %s), or %s"
            % (tag, tag, next_release_advice(version))
        )
    if bazaar_sentence(version) not in notes:
        problems.append("the notes do not say %r" % bazaar_sentence(version))
    return problems


def publish_commands(version, state, files, title, notes_file):
    tag = release_tag(version)
    push = None if state.remote_tag else ["git", "push", "origin", "%s:refs/tags/%s" % (state.head, tag)]
    # gh keeps the release a draft until every file is uploaded, so a failed upload never publishes half a release.
    create = ["gh", "release", "create", tag] + list(files) + ["--repo", PLUGIN_REPO, "--verify-tag"]
    create += ["--title", title, "--notes-file", notes_file]
    if not steam_line(version):
        create.append("--prerelease")
    return push, create


def workshop_problems(version, state):
    if not steam_line(version):
        return ["releases from %s go on GitHub only, never to the Steam Workshop" % release_branch(version)]
    # The change note and the description are read from here, so they must be the ones on GitHub's main.
    problems = branch_problems(state, STEAM_BRANCH)
    if state.github_release != "published":
        problems.append("v%s is not published on GitHub; publish it first" % version.release)
    return problems


def change_note(changes, release):
    """The release's section of the Workshop change notes, from its [b]release[/b] line to the next release's."""
    headings = list(CHANGE_HEADING.finditer(changes))
    for i, heading in enumerate(headings):
        if heading.group(1) == release:
            end = headings[i + 1].start() if i + 1 < len(headings) else len(changes)
            return changes[heading.start() : end].strip()
    raise ReleaseError(
        "docs\\steam-workshop-changes.txt has no [b]%s[/b] section; add the release's change note at its top" % release
    )


def steam_text_problems(texts):
    problems = []
    for name, text in texts:
        size = len(text.encode("utf-8"))
        if size > MAX_STEAM_TEXT:
            problems.append("%s is %d bytes, more than the %d Steam allows; shorten it" % (name, size, MAX_STEAM_TEXT))
    return problems


def refuse(problems):
    if problems:
        raise ReleaseError("\n".join(problems))


def run(command):
    try:
        done = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
    except FileNotFoundError:
        if os.path.isabs(command[0]):
            raise ReleaseError("%s does not exist" % command[0])
        raise ReleaseError("%s is not installed or not on PATH" % command[0])
    if done.returncode:
        raise ReleaseError("%s failed: %s" % (" ".join(command), done.stderr.strip()))
    return done.stdout


def git(*args):
    return run(["git"] + list(args)).strip()


def gh(*args):
    return run(["gh"] + list(args))


def release_tags():
    return git("tag", "--list", "v*").split()


def main_history(version, tags):
    steam_tag = "v" + version.release
    if steam_line(version) or steam_tag not in tags:
        return None
    commit = git("rev-parse", steam_tag + "^{commit}")
    main = "origin/" + STEAM_BRANCH
    # Counted by subtraction: with two merge bases, the range from the tag to merge-base(HEAD, main) can miss commits.
    after_release = int(git("rev-list", "--count", main, "^" + commit))
    not_here = int(git("rev-list", "--count", main, "^" + commit, "^HEAD"))
    return MainHistory(git("merge-base", "HEAD", commit) == commit, after_release - not_here)


def check():
    version = parse_version(read_text(VERSION_FILE))
    problems = disagreements(version, read_text(VERSION_HEADER), read_text(PROJECT), read_text(WORKSHOP_TEXT))
    tags = release_tags()
    return version, problems + line_problems(version, tags, main_history(version, tags))


def release_folder(version):
    return os.path.join(OUT, release_tag(version)[len("v") :])


def release_files(version, project):
    # Not ModBuddy's file name: GitHub rewrites the spaces and brackets in it.
    name = re.sub(r"[^A-Za-z0-9.]+", "-", mod_name(project)).strip("-")
    base = os.path.join(release_folder(version), "%s-%s" % (name, version.release))
    return base + ".civ5mod", base + "-symbols.zip"


def sdk_root(folder, what):
    pattern = os.path.join(glob.escape(folder), "**", "CivPlugin.vsprops")
    found = [os.path.dirname(p) for p in glob.glob(pattern, recursive=True)]
    if len(found) != 1:
        raise ReleaseError("%s in %s has %d CivPlugin.vsprops files, not one" % (what, folder, len(found)))
    return found[0]


def download_sdk(bazaar):
    folder = os.path.join(OUT, "sdk", bazaar)
    if not os.path.isdir(folder):
        os.makedirs(os.path.dirname(folder), exist_ok=True)
        with tempfile.TemporaryDirectory(dir=os.path.dirname(folder)) as work:
            gh("release", "download", "v" + bazaar, "--repo", BAZAAR_REPO, "--pattern", SDK_ASSET, "--dir", work)
            zips = glob.glob(os.path.join(glob.escape(work), "*.zip"))
            if len(zips) != 1:
                raise ReleaseError("Bazaar v%s has %d files matching %s, not one" % (bazaar, len(zips), SDK_ASSET))
            extracted = os.path.join(work, "sdk")
            try:
                with zipfile.ZipFile(zips[0]) as z:
                    z.extractall(extracted)
            except zipfile.BadZipFile:
                raise ReleaseError("the Bazaar v%s SDK download, %s, is not a zip file" % (bazaar, zips[0]))
            # Moved into place only once complete and checked, so a broken download is never taken for an SDK.
            sdk_root(extracted, "the Bazaar v%s SDK" % bazaar)
            os.replace(extracted, folder)
    return sdk_root(folder, "the Bazaar v%s SDK" % bazaar)


def sdk_api_version(sdk):
    path = os.path.join(sdk, "include", "CivPluginApi.h")
    if not os.path.isfile(path):
        raise ReleaseError("%s is not a Bazaar SDK: it has no include\\CivPluginApi.h" % sdk)
    header = read_text(path)
    major = re.search(r"#define CIV_HOST_API_MAJOR (\d+)", header)
    minor = re.search(r"#define CIV_HOST_API_MINOR (\d+)", header)
    if not major or not minor:
        raise ReleaseError("%s names no API version" % path)
    return int(major.group(1)), int(minor.group(1))


def run_build_cmd(sdk, package):
    # vcbuild may not notice that BAZAAR_SDK now names another SDK, and would keep objects built against the old one.
    if os.path.isdir(BUILD_OUT):
        shutil.rmtree(BUILD_OUT)
    if os.path.exists(package):
        os.remove(package)
    # Bazaar 0.5's build.cmd reads BAZAAR_SDK and later ones their first argument. One string with /s and outer quotes,
    # because cmd /c strips the first and last quote from a command line that has more than two.
    command = 'cmd /s /c ""%s" "%s""' % (BUILD_CMD, sdk)
    if subprocess.run(command, env=dict(os.environ, BAZAAR_SDK=sdk)).returncode != 0:
        raise ReleaseError("build.cmd failed")
    if not os.path.isfile(package):
        raise ReleaseError("build.cmd made no %s" % package)


def clear_build_outputs(out, files):
    # Only what a build writes, so notes drafted in the same folder survive a rebuild.
    for path in [os.path.join(out, "unpacked"), os.path.join(out, "build.json")] + list(files):
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)


def write_build_info(out, commit, clean, downloaded_sdk):
    with open(os.path.join(out, "build.json"), "w", encoding="utf-8") as f:
        json.dump({"commit": commit, "clean": clean, "downloaded_sdk": downloaded_sdk}, f, indent=2)


def read_build_info(out):
    path = os.path.join(out, "build.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
        return {key: info[key] for key in ("commit", "clean", "downloaded_sdk")}
    except (ValueError, KeyError, TypeError):
        raise ReleaseError("%s cannot be read; build again" % path)


def tree_state():
    return git("rev-parse", "HEAD"), git("status", "--porcelain") == ""


def write_release(package, version, project, commit, clean, downloaded_sdk):
    out = release_folder(version)
    civ5mod, symbols = release_files(version, project)
    clear_build_outputs(out, (civ5mod, symbols))
    unpacked = os.path.join(out, "unpacked")
    os.makedirs(unpacked)
    run([WINDOWS_TAR, "-xf", package, "-C", unpacked])
    refuse(package_problems(unpacked, version, mod_name(project)))
    shutil.copyfile(package, civ5mod)
    with zipfile.ZipFile(symbols, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("MCPServer.pdb", "MCPServer.map"):
            z.write(os.path.join(BUILD_OUT, name), name)
    write_build_info(out, commit, clean, downloaded_sdk)
    return out


def build(sdk_folder):
    version, problems = check()
    refuse(problems)
    trial = bool(sdk_folder)
    sdk = sdk_root(os.path.abspath(sdk_folder), "the SDK") if trial else download_sdk(version.sdk)
    api = sdk_api_version(sdk)
    if api != version.api:
        raise ReleaseError(
            "the SDK in %s is API %d.%d, not the %d.%d of VERSION's sdk %s"
            % (sdk, api[0], api[1], version.api[0], version.api[1], version.sdk)
        )
    project = read_text(PROJECT)
    package = os.path.join(PACKAGES, "%s (v %d).civ5mod" % (mod_name(project), version.mod))
    commit, clean = tree_state()
    run_build_cmd(sdk, package)
    if tree_state() != (commit, clean):
        raise ReleaseError("the tree changed while building; build again")
    out = write_release(package, version, project, commit, clean, downloaded_sdk=not trial)
    print(
        "%s %s, built from %s%s with %s, in %s"
        % (
            mod_name(project),
            version.release,
            commit[:7],
            "" if clean else " plus uncommitted changes",
            "a local SDK" if trial else "the downloaded Bazaar %s SDK" % version.sdk,
            out,
        )
    )


def current_state(version, files):
    # GitHub's tags win over local ones, which are left at an old commit when a release's tag is remade on GitHub.
    branch = release_branch(version)
    git("fetch", "--quiet", "--tags", "--force", "origin", *sorted({STEAM_BRANCH, branch}))
    tag = release_tag(version)
    head, clean = tree_state()
    tags = release_tags()
    releases = json.loads(gh("release", "list", "--repo", PLUGIN_REPO, "--json", "tagName,isDraft", "--limit", "1000"))
    return ReleaseState(
        branch=git("rev-parse", "--abbrev-ref", "HEAD"),
        clean=clean,
        head=head,
        origin_head=git("rev-parse", "origin/" + branch),
        remote_tag=remote_commit(git("ls-remote", "--tags", "origin", tag, tag + "^{}"), tag),
        github_release=release_state(releases, tag),
        tags=tags,
        missing=[os.path.basename(f) for f in files if not os.path.isfile(f)],
        history=main_history(version, tags),
    )


def publish(notes_file):
    if not os.path.isfile(notes_file):
        raise ReleaseError("there is no notes file %s" % notes_file)
    notes = read_text(notes_file)
    version = parse_version(read_text(VERSION_FILE))
    project = read_text(PROJECT)
    tag = release_tag(version)
    files = release_files(version, project)
    state = current_state(version, files)
    problems = disagreements(version, read_text(VERSION_HEADER), project, read_text(WORKSHOP_TEXT))
    refuse(problems + publish_problems(version, read_build_info(release_folder(version)), state, notes))

    title = "%s %s" % (mod_name(project), version.release)
    push, create = publish_commands(version, state, files, title, os.path.abspath(notes_file))
    if push:
        run(push)
    try:
        run(create)
    except ReleaseError as e:
        raise ReleaseError(
            "%s\n%s is on GitHub; if a draft release of it was made, delete the draft there, then run publish again"
            % (e, tag)
        )
    print("Release %s published on GitHub." % tag)
    try:
        git("fetch", "--quiet", "origin", "+refs/tags/%s:refs/tags/%s" % (tag, tag))
    except ReleaseError:
        print("Its tag is not here yet; fetch it with git fetch --tags --force.")


def steam_api():
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SDK_APP_KEY, 0, winreg.KEY_READ | view) as key:
                path = os.path.join(winreg.QueryValueEx(key, "InstallLocation")[0], STEAM_API)
        except OSError:
            continue
        if os.path.isfile(path):
            return path
    raise ReleaseError(
        "ModBuddy's steam_api.dll was not found; install the Sid Meier's Civilization V SDK from Steam's library"
    )


def item_details():
    data = urllib.parse.urlencode({"itemcount": 1, "publishedfileids[0]": WORKSHOP_ITEM}).encode()
    with urllib.request.urlopen(DETAILS_URL, data, timeout=30) as response:
        return json.load(response)["response"]["publishedfiledetails"][0]


def workshop_item():
    try:
        found = item_details()
    except WEB_API_ERRORS as e:
        raise ReleaseError("Steam's Web API did not answer about item %d: %s" % (WORKSHOP_ITEM, e))
    if found.get("result") != STEAM_OK or found.get("consumer_app_id") != GAME_APP:
        raise ReleaseError("item %d is not a public Civilization V item on the Steam Workshop" % WORKSHOP_ITEM)
    return found


def build_uploader():
    tools = os.environ.get("VS90COMNTOOLS")
    vsvars = os.path.join(tools, "vsvars32.bat") if tools else None
    if not vsvars or not os.path.isfile(vsvars):
        raise ReleaseError("Visual C++ 2008 was not found")
    os.makedirs(UPLOADER_OUT, exist_ok=True)
    command = 'call "%s" >nul && cl /nologo /EHsc /W3 /O2 /MT "%s"' % (vsvars, UPLOADER)
    done = subprocess.run(command, shell=True, cwd=UPLOADER_OUT, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise ReleaseError("upload.cpp did not build:\n" + (done.stdout + done.stderr).strip())
    return os.path.join(UPLOADER_OUT, "upload.exe")


def write_uploader_text(name, text):
    path = os.path.join(UPLOADER_OUT, name)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def wait_for_file(package, before):
    """An answer Steam's Web API does not give counts as not yet, since the upload has already gone through."""
    size = os.path.getsize(package)
    for _ in range(WEB_API_TRIES):
        try:
            now = item_details()
            if int(now["file_size"]) == size and now["time_updated"] > before["time_updated"]:
                return True
        except WEB_API_ERRORS:
            pass
        time.sleep(WEB_API_WAIT_SECONDS)
    return False


def upload(package, note, description):
    api = steam_api()
    before = workshop_item()
    name = os.path.basename(package)
    if before.get("filename") == name and str(before.get("file_size")) == str(os.path.getsize(package)):
        raise ReleaseError("Steam Workshop item %d already holds %s" % (WORKSHOP_ITEM, name))
    uploader = build_uploader()
    note_file = write_uploader_text("change-note.txt", note)
    description_file = write_uploader_text("description.txt", description)
    print("Uploading %s to Steam Workshop item %d." % (name, WORKSHOP_ITEM), flush=True)
    if subprocess.run(
        [uploader, api, str(WORKSHOP_ITEM), package, note_file, description_file], cwd=UPLOADER_OUT
    ).returncode:
        raise ReleaseError("the uploader stopped, as its message above says")
    if not wait_for_file(package, before):
        raise ReleaseError(
            "Steam took the upload, but its Web API does not show the new file on item %d yet; check the item's page"
            % WORKSHOP_ITEM
        )
    print("Steam Workshop item %d now holds %s." % (WORKSHOP_ITEM, name))


def workshop():
    version = parse_version(read_text(VERSION_FILE))
    project = read_text(PROJECT)
    state = current_state(version, ())
    description = read_text(WORKSHOP_TEXT)
    problems = disagreements(version, read_text(VERSION_HEADER), project, description)
    refuse(problems + workshop_problems(version, state))
    note = change_note(read_text(WORKSHOP_CHANGES), version.release)
    refuse(
        steam_text_problems(
            [
                ("the %s section of docs\\steam-workshop-changes.txt" % version.release, note),
                ("docs\\steam-workshop-description.txt", description),
            ]
        )
    )
    name = os.path.basename(release_files(version, project)[0])
    # A local rebuild makes another DLL, which the symbols published with the release would not match.
    with tempfile.TemporaryDirectory() as folder:
        gh("release", "download", release_tag(version), "--repo", PLUGIN_REPO, "--pattern", name, "--dir", folder)
        upload(os.path.join(folder, name), note, description)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("check")
    build_step = steps.add_parser("build")
    build_step.add_argument(
        "--sdk",
        help="a local Bazaar SDK folder, for a trial build that cannot be published; its mod description still names"
        " the SDK on VERSION's sdk line",
    )
    publish_step = steps.add_parser("publish")
    publish_step.add_argument("--notes", required=True, help="the release notes, a Markdown file")
    steps.add_parser("workshop")
    args = parser.parse_args(argv)
    try:
        if args.step == "check":
            version, problems = check()
            refuse(problems)
            print(
                "%s %s (mod version %d, tag %s): %s It is built with the Bazaar %s SDK."
                % (
                    mod_name(read_text(PROJECT)),
                    version.release,
                    version.mod,
                    release_tag(version),
                    bazaar_sentence(version),
                    version.sdk,
                )
            )
        elif args.step == "build":
            build(args.sdk)
        elif args.step == "publish":
            publish(args.notes)
        else:
            workshop()
    except ReleaseError as e:
        for line in str(e).splitlines():
            print("release: " + line, file=sys.stderr)
        return 1
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        print("release: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
