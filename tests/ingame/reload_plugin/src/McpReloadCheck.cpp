#include "CvGameCoreDLLPCH.h"

#include "CivPluginApi.h"

CIV_PLUGIN_DESCRIPTION("McpReloadCheck", "MCP Server reload check", "1");

extern "C" __declspec(dllexport) bool CivPluginEntry(const CivHostInfo*)
{
	return true;
}
