#include "CvGameCoreDLLPCH.h"
#include "CivPluginApi.h"
#include "McpLua.h"
#include "McpBridge.h"
#include "McpChatGame.h"
#include "McpPopups.h"
#include "McpSeat.h"
#include "McpToolSupport.h"
#include "CvGame.h"
#include "CvPlayer.h"
#include "CvGlobals.h"

namespace
{
	//int, table, int GetLLMLog(); seq, then the { Category, Text, Who, Civ } lines for the player on screen and its teammates, oldest first, then how many connected models play an opponent.
	int lGetLLMLog(lua_State* L)
	{
		std::vector<McpLogEntry> entries;
		int seq = McpBridge::Get().GetLog(entries);
		lua_pushinteger(L, seq);
		lua_createtable(L, (int)entries.size(), 0);
		int n = 0;
		for(size_t i = 0; i < entries.size(); ++i)
		{
			if(!entries[i].teammate) continue;
			lua_createtable(L, 0, 4);
			lua_pushlstring(L, entries[i].category.data(), entries[i].category.size());
			lua_setfield(L, -2, "Category");
			lua_pushlstring(L, entries[i].text.data(), entries[i].text.size());
			lua_setfield(L, -2, "Text");
			lua_pushlstring(L, entries[i].who.data(), entries[i].who.size());
			lua_setfield(L, -2, "Who");
			lua_pushlstring(L, entries[i].civ.data(), entries[i].civ.size());
			lua_setfield(L, -2, "Civ");
			lua_rawseti(L, -2, ++n);
		}
		lua_pushinteger(L, McpBridge::Get().HiddenPlayers());
		return 3;
	}

	//int, string, string GetLLMIdentity(); how many models have named themselves, then the model and label when exactly one has.
	int lGetLLMIdentity(lua_State* L)
	{
		std::vector<McpSession> sessions = McpBridge::Get().Sessions();
		int iNamed = 0;
		McpIdentity only;
		for(size_t i = 0; i < sessions.size(); ++i)
		{
			if(sessions[i].identity.model.empty() || sessions[i].idle) continue;
			++iNamed;
			only = sessions[i].identity;
		}
		lua_pushinteger(L, iNamed);
		lua_pushstring(L, iNamed == 1 ? only.model.c_str() : "");
		lua_pushstring(L, iNamed == 1 ? McpIdentityLabel(only).c_str() : "");
		return 3;
	}

	//void LLMSetActiveMods(string mods); one mod per line, "name<\t>description".
	int lLLMSetActiveMods(lua_State* L)
	{
		const char* szMods = lua_tostring(L, 1);
		std::vector<McpModInfo> mods;
		std::string all = szMods ? szMods : "";
		size_t start = 0;
		while(start < all.size())
		{
			size_t end = all.find('\n', start);
			if(end == std::string::npos) end = all.size();
			std::string line = all.substr(start, end - start);
			size_t tab = line.find('\t');
			McpModInfo mod;
			mod.name = line.substr(0, tab);
			if(tab != std::string::npos) mod.description = McpTool::StripMarkup(line.substr(tab + 1));
			if(!mod.name.empty()) mods.push_back(mod);
			start = end + 1;
		}
		McpBridge::Get().SetActiveMods(mods);
		return 0;
	}

	//void LLMNotePopup(int type, int data1, int data2, int data3, bool option1, string text);
	int lLLMNotePopup(lua_State* L)
	{
		if(!lua_isnumber(L, 1)) return 0;
		const int iType = lua_tointeger(L, 1);
		const int iData1 = lua_tointeger(L, 2);
		const int iData2 = lua_tointeger(L, 3);
		const int iData3 = lua_tointeger(L, 4);
		const bool bOption1 = lua_toboolean(L, 5) != 0;
		const char* szText = lua_tostring(L, 6);
		McpBridge::Get().NotePopup(-1, iType, iData1, iData2, iData3, bOption1, szText ? szText : "", true);
		return 0;
	}

	//bool LLMTakeLeaderMessage(int leader, int diploUIState, string text); true when a model plays the civilization on
	// screen: the leader's words become its game message, and the caller closes the leader screen.
	int lLLMTakeLeaderMessage(lua_State* L)
	{
		const bool bTaken = McpBridge::Get().ScreenPlayed();
		if(bTaken)
		{
			const char* szText = lua_tostring(L, 3);
			// Not bOnScreen, whose popups are dropped once nobody plays the screen: this screen is closed already.
			McpBridge::Get().NotePopup(GC.getGame().getActivePlayer(), MCP_POPUP_LEADER_MESSAGE, lua_tointeger(L, 1), lua_tointeger(L, 2), 0, false, szText ? szText : "", false);
		}
		lua_pushboolean(L, bTaken);
		return 1;
	}

	//string LLMDialogsToClose();
	int lLLMDialogsToClose(lua_State* L)
	{
		std::string names = McpBridge::Get().TakeDialogsToClose();
		lua_pushlstring(L, names.data(), names.size());
		return 1;
	}

	void SetString(lua_State* L, const char* key, const std::string& v)
	{
		lua_pushlstring(L, v.data(), v.size());
		lua_setfield(L, -2, key);
	}

	void SetInt(lua_State* L, const char* key, int v)
	{
		lua_pushinteger(L, v);
		lua_setfield(L, -2, key);
	}

	void PushLine(lua_State* L, const McpChatLine& l)
	{
		lua_createtable(L, 0, 4);
		SetString(L, "Time", l.time);
		SetInt(L, "Turn", l.turn);
		SetString(L, "From", l.from);
		SetString(L, "Text", l.text);
	}

	std::vector<std::string> Strings(lua_State* L, int index)
	{
		std::vector<std::string> out;
		if(!lua_istable(L, index)) return out;
		for(int i = 1; ; ++i)
		{
			lua_rawgeti(L, index, i);
			if(lua_isnil(L, -1)) { lua_pop(L, 1); break; }
			const char* s = lua_tostring(L, -1);
			if(s) out.push_back(s);
			lua_pop(L, 1);
		}
		return out;
	}

	// The Message Center window (MessageCenter.lua). Every call is the human's; McpChatGame keeps the rules.

	//table MCChats(); the chats the human is in, and the whole table: { Id, Members = {tokens}, Name, StartedBy,
	// StartedTurn, Lines, Unread, LastTurn, Stale, Last = { Time, Turn, From, Text } }.
	int lMCChats(lua_State* L)
	{
		std::vector<McpChatInfo> chats = McpChatHumanChats();
		lua_createtable(L, (int)chats.size(), 0);
		for(size_t i = 0; i < chats.size(); ++i)
		{
			const McpChatInfo& c = chats[i];
			lua_createtable(L, 0, 10);
			SetString(L, "Id", c.id);
			lua_createtable(L, (int)c.members.size(), 0);
			for(size_t k = 0; k < c.members.size(); ++k)
			{
				lua_pushlstring(L, c.members[k].data(), c.members[k].size());
				lua_rawseti(L, -2, (int)k + 1);
			}
			lua_setfield(L, -2, "Members");
			SetString(L, "Name", c.name);
			SetString(L, "StartedBy", c.startedBy);
			SetInt(L, "StartedTurn", c.startedTurn);
			SetInt(L, "Lines", c.lines);
			SetInt(L, "Unread", c.unread);
			SetInt(L, "LastTurn", c.lastTurn);
			lua_pushboolean(L, c.stale);
			lua_setfield(L, -2, "Stale");
			PushLine(L, c.last);
			lua_setfield(L, -2, "Last");
			lua_rawseti(L, -2, (int)i + 1);
		}
		return 1;
	}

	//table MCLines(string id, int from); lines from.. of a chat the human is in, { Time, Turn, From, Text }; nil for
	// any other chat.
	int lMCLines(lua_State* L)
	{
		const char* id = lua_tostring(L, 1);
		std::vector<McpChatLine> lines;
		if(!id || !McpChatHumanLines(id, (int)lua_tointeger(L, 2), lines)) { lua_pushnil(L); return 1; }
		lua_createtable(L, (int)lines.size(), 0);
		for(size_t i = 0; i < lines.size(); ++i)
		{
			PushLine(L, lines[i]);
			lua_rawseti(L, -2, (int)i + 1);
		}
		return 1;
	}

	//string MCSend(table members, string text); the human's line to the chat of these members (tokens, or { "all" }),
	// made on its first line. Returns its id, or nil and why not.
	int lMCSend(lua_State* L)
	{
		const char* text = lua_tostring(L, 2);
		std::string id, err;
		if(!McpChatHumanSend(Strings(L, 1), text ? text : "", id, err))
		{
			lua_pushnil(L);
			lua_pushlstring(L, err.data(), err.size());
			return 2;
		}
		lua_pushlstring(L, id.data(), id.size());
		return 1;
	}

	//bool MCName(string id, string name); names a group that has no name yet.
	int lMCName(lua_State* L)
	{
		const char* id = lua_tostring(L, 1);
		const char* name = lua_tostring(L, 2);
		lua_pushboolean(L, id && name && McpChatHumanName(id, name));
		return 1;
	}

	//bool MCSeen(string id); marks the chat's lines seen.
	int lMCSeen(lua_State* L)
	{
		const char* id = lua_tostring(L, 1);
		lua_pushboolean(L, id && McpChatHumanSeen(id));
		return 1;
	}

	//table MCSeats(); every civilization a model plays or will take back: { Token, Name }.
	int lMCSeats(lua_State* L)
	{
		std::vector<std::pair<std::string, std::string> > seats = McpChatSeats();
		lua_createtable(L, (int)seats.size(), 0);
		for(size_t i = 0; i < seats.size(); ++i)
		{
			lua_createtable(L, 0, 2);
			SetString(L, "Token", seats[i].first);
			SetString(L, "Name", seats[i].second);
			lua_rawseti(L, -2, (int)i + 1);
		}
		return 1;
	}

	//string MCChatId(table members); the id of the chat of the human and these members.
	int lMCChatId(lua_State* L)
	{
		std::string id = McpChatRoom::IdOf("human", Strings(L, 1));
		lua_pushlstring(L, id.data(), id.size());
		return 1;
	}

	void AddMethod(const CivHostInfo* host, lua_State* L, const char* name, CivLuaFunction fn)
	{
		host->PushLuaFunction(host->pluginIndex, L, fn);
		lua_setfield(L, -2, name);
	}
}

void McpAddGameMethods(const CivHostInfo* host, lua_State* L)
{
	AddMethod(host, L, "GetLLMLog", &lGetLLMLog);
	AddMethod(host, L, "GetLLMIdentity", &lGetLLMIdentity);
	AddMethod(host, L, "LLMNotePopup", &lLLMNotePopup);
	AddMethod(host, L, "LLMTakeLeaderMessage", &lLLMTakeLeaderMessage);
	AddMethod(host, L, "LLMSetActiveMods", &lLLMSetActiveMods);
	AddMethod(host, L, "LLMDialogsToClose", &lLLMDialogsToClose);
	AddMethod(host, L, "MCChats", &lMCChats);
	AddMethod(host, L, "MCLines", &lMCLines);
	AddMethod(host, L, "MCSend", &lMCSend);
	AddMethod(host, L, "MCName", &lMCName);
	AddMethod(host, L, "MCSeen", &lMCSeen);
	AddMethod(host, L, "MCSeats", &lMCSeats);
	AddMethod(host, L, "MCChatId", &lMCChatId);
}
