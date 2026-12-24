# civ5-mcp-plugin
A DLL Bazaar Plugin for Civilization 5 that allows an LLM with MCP functionality to play the game with you as a teammate, against you as an opponent, or play your turns for you.

## What you need

- Civilization V with Brave New World, on Windows.
- Bazaar 0.6, the multi-DLL mod loader, with its two mods: Bazaar 0.6 - Multi-DLL Mod Loader and Bazaar - VMC Bootstrap (required). Bazaar 0.6 is not on Steam yet: download both from Bazaar's 0.6 release on GitHub. This branch builds the plugin for Bazaar 0.6, as MCP Server (Bazaar 0.6), and releases it as GitHub pre-releases. main builds the Steam version, for Bazaar 0.5.
- An MCP client on the same PC, such as Claude Code.

## Installing

1. Install Bazaar's two mods.
2. Download the `.civ5mod` file from this plugin's newest Bazaar 0.6 pre-release on GitHub (its name ends in `-bazaar0.6`), and put it in `Documents\My Games\Sid Meier's Civilization 5\MODS`.
3. In the game's Mods menu, turn off Bazaar 0.5 - Multi-DLL Mod Loader and MCP Server for Bazaar if they are on, and turn on Bazaar - VMC Bootstrap (required), Bazaar 0.6 - Multi-DLL Mod Loader and MCP Server (Bazaar 0.6).
4. Start or load a single-player game. While it runs, the server is at `http://127.0.0.1:7676/mcp`.
5. Connect your MCP client to that address. For Claude Code: `claude mcp add --transport http civ5 http://127.0.0.1:7676/mcp`

This plugin replaces the Local MCP Server DLL mod, so turn that one off.

## Making a release

Run `python tools/release.py check`, then `build`, then `publish --notes FILE`. Publishing needs the GitHub CLI, `gh`, logged in. The steps around them are in `.claude/skills/release/SKILL.md`.
