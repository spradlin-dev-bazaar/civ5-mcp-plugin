// Files by UTF-8 path on Windows (wide APIs, so any user name and any Documents folder work) and natively in tests.
// No game headers.
#pragma once

#include <string>
#include <vector>

const char* McpPathSep();
// The game's folder in My Games, or "". Here because shlobj.h does not compile beside the game's headers.
std::string McpGameUserFolder();
// Every folder along the path, made when missing.
void McpMakeDirs(const std::string& path);
bool McpReadFile(const std::string& path, std::string& out);
bool McpWriteFile(const std::string& path, const std::string& text, bool append);
// Names of the files in dir ending in suffix, without it.
std::vector<std::string> McpFilesIn(const std::string& dir, const std::string& suffix);
