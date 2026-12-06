#include "CvGameCoreDLLPCH.h"
#include <map>
#include "McpChatGame.h"
#include "McpBridge.h"
#include "McpFiles.h"
#include "McpSeat.h"
#include "McpToolSupport.h"
#include "CvGame.h"
#include "CvPlayer.h"
#include "CvGlobals.h"

using namespace McpTool;

namespace
{
	const DWORD TABLE_REFRESH_MS = 500;
	const DWORD WAKE_COOLDOWN_MS = 2 * 60 * 1000; // for a model's lines, so models cannot keep waking each other
	typedef char UnmetLettersFitEveryMajorCiv[MAX_MAJOR_CIVS <= 26 ? 1 : -1];

	// Guards the room, the game it belongs to, the table the window uses and the wake times. Made when the DLL loads,
	// before any thread can use it.
	struct Section
	{
		CRITICAL_SECTION cs;
		Section() { InitializeCriticalSection(&cs); }
		~Section() { DeleteCriticalSection(&cs); }
	} s_section;

	struct Lock
	{
		Lock() { EnterCriticalSection(&s_section.cs); }
		~Lock() { LeaveCriticalSection(&s_section.cs); }
	};

	McpChatRoom s_room;
	std::string s_game;
	McpChatTable s_table; // as of the last tick, for the window
	DWORD s_tableMs = 0;
	std::map<int, DWORD> s_lastWakeMs;

	std::string Clock()
	{
		SYSTEMTIME t;
		GetLocalTime(&t);
		char s[16];
		_snprintf_s(s, sizeof(s), _TRUNCATE, "%02d:%02d:%02d", t.wHour, t.wMinute, t.wSecond);
		return s;
	}

	bool Met(PlayerTypes eViewer, PlayerTypes e)
	{
		if(eViewer == NO_PLAYER) return false;
		TeamTypes eTeam = GET_PLAYER(eViewer).getTeam();
		return GET_PLAYER(e).getTeam() == eTeam || GET_TEAM(eTeam).isHasMet(GET_PLAYER(e).getTeam());
	}

	// Game thread. The table as the viewer's team knows it: a player it has not met goes unnamed, a model's civilization
	// lettered by its slot so that a reply still reaches it after others die or take seats. City-states sit at it so
	// that writing to one is refused with a reason.
	McpChatTable TableNow(PlayerTypes eViewer)
	{
		McpChatTable t;
		CvGame& g = GC.getGame();
		t.turn = g.getGameTurn();
		t.clock = Clock();
		PlayerTypes eHuman = g.getActivePlayer();
		if(eHuman != NO_PLAYER && Met(eViewer, eHuman))
		{
			CvPlayer& h = GET_PLAYER(eHuman);
			t.humanName = h.getCivilizationShortDescription();
			t.humanKeys.push_back(h.getCivilizationAdjective());
			const CvCivilizationInfo* pInfo = GC.getCivilizationInfo(h.getCivilizationType());
			if(pInfo) t.humanKeys.push_back(pInfo->GetType());
		}
		for(int i = 0; i < MAX_CIV_PLAYERS; ++i)
		{
			PlayerTypes e = (PlayerTypes)i;
			if(e == eHuman) continue;
			CvPlayer& p = GET_PLAYER(e);
			if(!p.isEverAlive() || p.isBarbarian()) continue;
			McpChatSeat s;
			s.slot = i;
			s.cityState = p.isMinorCiv();
			s.alive = p.isAlive();
			s.readable = McpIsSeat(e);
			if(!Met(eViewer, e))
			{
				if(s.readable && s.alive && !s.cityState) s.name = std::string("Unmet ruler ") + (char)('A' + s.slot);
				else s.name = s.cityState ? "an unmet city-state" : "an unmet civilization";
			}
			else
			{
				s.name = CivName(e);
				if(!s.cityState)
				{
					s.keys.push_back(p.getCivilizationAdjective());
					const CvCivilizationInfo* pInfo = GC.getCivilizationInfo(p.getCivilizationType());
					if(pInfo) s.keys.push_back(pInfo->GetType());
					const CvLeaderHeadInfo* pLeader = GC.getLeaderHeadInfo(p.getLeaderType());
					if(pLeader) s.keys.push_back(pLeader->GetDescription());
				}
			}
			t.seats.push_back(s);
		}
		return t;
	}

	std::string Folder(const std::string& game)
	{
		std::string folder = McpGameUserFolder();
		if(game.empty() || folder.empty()) return "";
		return folder + "\\MCP\\" + game + "\\chat";
	}

	// Under the lock.
	void SwitchTo(const std::string& game)
	{
		if(game == s_game) return;
		s_game = game;
		s_room.Open(Folder(game));
		s_tableMs = 0;
		s_lastWakeMs.clear();
	}

	std::string Display(const McpChatTable& t, const std::string& token)
	{
		if(token == "human") return "the human";
		for(size_t i = 0; i < t.seats.size(); ++i)
			if("p" + McpFormat("%d", t.seats[i].slot) == token) return t.seats[i].name;
		return token;
	}

	// Outside the lock.
	std::vector<std::string> Wake(const McpChatTable& t, const std::vector<std::string>& wake, PlayerTypes eHuman, bool bFromHuman)
	{
		std::vector<std::string> woken;
		DWORD now = GetTickCount();
		for(size_t i = 0; i < wake.size(); ++i)
		{
			int player = -1;
			if(wake[i] == "human")
			{
				McpSession screen;
				if(eHuman == NO_PLAYER || !McpBridge::Get().SessionForSeat(MCP_SEAT_SCREEN, screen) || screen.identity.model.empty()) continue;
				player = (int)eHuman;
			}
			else player = atoi(wake[i].c_str() + 1);
			if(!bFromHuman)
			{
				Lock lock;
				std::map<int, DWORD>::const_iterator last = s_lastWakeMs.find(player);
				if(!McpWakeLetThrough(last != s_lastWakeMs.end(), last == s_lastWakeMs.end() ? 0 : last->second, now, WAKE_COOLDOWN_MS)) continue;
				s_lastWakeMs[player] = now;
			}
			McpBridge::Get().WakeForChat(player);
			woken.push_back(Display(t, wake[i]));
		}
		return woken;
	}

	JArr Names(const std::vector<std::string>& v)
	{
		JArr a;
		for(size_t i = 0; i < v.size(); ++i) a.push_back(JVal(v[i]));
		return a;
	}
}

void McpChatTick()
{
	DWORD now = GetTickCount();
	std::string game = McpGameId();
	bool refresh;
	{
		Lock lock;
		SwitchTo(game);
		refresh = s_tableMs == 0 || now - s_tableMs >= TABLE_REFRESH_MS;
	}
	if(!refresh) return;
	McpChatTable t = TableNow(GC.getGame().getActivePlayer()); // outside the lock: it reads the game, which takes locks of its own
	Lock lock;
	s_table = t;
	s_tableMs = now == 0 ? 1 : now;
}

picojson::value McpChatSay(int player, const std::string& to, const std::string& words, const std::string& name, std::string& err)
{
	PlayerTypes eHuman = GC.getGame().getActivePlayer();
	McpChatTable t = TableNow((PlayerTypes)player);
	std::string game = McpGameId();
	McpChatSent sent;
	{
		Lock lock;
		SwitchTo(game);
		sent = s_room.Send(t, McpChatReader(true, player >= 0 && (PlayerTypes)player == eHuman, player), to, words, name);
	}
	if(!sent.ok)
	{
		err = sent.reason;
		return JVal();
	}
	JObj o;
	o["chat"] = JVal(sent.label);
	o["to"] = JVal(sent.replyTo);
	o["woken"] = JVal(Names(Wake(t, sent.wake, eHuman, false)));
	return JVal(o);
}

void McpChatAddMessages(int player, picojson::object& status)
{
	// A caller that never named itself is no player and is handed nothing, such as a status poller kept open since
	// before any seat was taken, which still counts as the screen's civilization.
	bool named = !McpBridge::Get().Current().identity.model.empty();
	std::string reader = McpChatReader(named, player >= 0 && (PlayerTypes)player == GC.getGame().getActivePlayer(), player);
	if(reader.empty()) return;
	// Spent before the take, so a line that arrives during it still wakes the player.
	McpBridge::Get().SpendChatWake(player);
	McpChatTable t = TableNow((PlayerTypes)player);
	std::string game = McpGameId();
	std::vector<McpChatDelivery> got;
	int more = 0;
	{
		Lock lock;
		SwitchTo(game);
		got = s_room.Take(t, reader, MCP_CHAT_MAX_DELIVERED, more);
	}
	if(got.empty()) return;
	JArr messages;
	for(size_t i = 0; i < got.size(); ++i)
	{
		JObj m;
		m["chat"] = JVal(got[i].chat);
		m["reply_to"] = JVal(got[i].replyTo);
		m["from"] = JVal(got[i].from);
		m["turn"] = J(got[i].turn);
		m["words"] = JVal(got[i].words);
		messages.push_back(JVal(m));
	}
	status["messages"] = JVal(messages);
	if(more > 0) status["more_messages"] = J(more);
}

std::vector<McpChatInfo> McpChatHumanChats()
{
	Lock lock;
	return s_room.ChatsOf(s_table, "human");
}

bool McpChatHumanLines(const std::string& id, int from, std::vector<McpChatLine>& out)
{
	Lock lock;
	return s_room.Lines("human", id, from, out);
}

bool McpChatHumanSend(const std::vector<std::string>& to, const std::string& text, std::string& id, std::string& err)
{
	McpChatTable t;
	McpChatSent sent;
	std::string joined;
	for(size_t i = 0; i < to.size(); ++i) joined += (i ? "," : "") + to[i];
	{
		Lock lock;
		t = s_table;
		t.clock = Clock();
		if(s_game.empty())
		{
			err = "no game is loaded";
			return false;
		}
		sent = s_room.Send(t, "human", joined, text);
		if(sent.ok) s_room.Seen("human", sent.id);
	}
	if(!sent.ok)
	{
		err = sent.reason;
		return false;
	}
	id = sent.id;
	Wake(t, sent.wake, NO_PLAYER, true); // the human is the sender
	return true;
}

bool McpChatHumanName(const std::string& id, const std::string& name)
{
	Lock lock;
	return s_room.Name("human", id, name);
}

bool McpChatHumanSeen(const std::string& id)
{
	Lock lock;
	return s_room.Seen("human", id);
}

std::vector<std::pair<std::string, std::string> > McpChatSeats()
{
	std::vector<std::pair<std::string, std::string> > out;
	Lock lock;
	for(size_t i = 0; i < s_table.seats.size(); ++i)
	{
		const McpChatSeat& s = s_table.seats[i];
		if(!s.readable || !s.alive || s.cityState) continue;
		out.push_back(std::make_pair(McpFormat("p%d", s.slot), s.name));
	}
	return out;
}
