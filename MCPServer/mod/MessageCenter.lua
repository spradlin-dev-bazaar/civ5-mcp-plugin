-- Message Center: the window where the human writes to the AI players, one or several at once, and reads the AI Log of
-- what the models on the human's team are doing. The MCP Server plugin keeps the chats (Game.MC*) and the log
-- (Game.GetLLMLog); models speak in the chats with the say tool.
include("InstanceManager");
include("IconSupport");

-- Bazaar can run this mod while its plugin is not loaded (refused, failed or skipped).
if Game.MCChats == nil then
	Controls.OpenButton:SetHide(true);
	print("MessageCenter: the MCP server plugin is not running, so the Message Center is off");
	return;
end

local WIN_W, WIN_H, MIN_W, MIN_H = 1080, 900, 760, 480;
local LIST_W = 320;
local MAX_LINES_SHOWN = 200;
local MAX_LOG_LINES_SHOWN = 400;
local GOLD = "[COLOR:226:201:138:255]";
local DIM = "[COLOR:169:179:172:255]";
local LIGHT = "[COLOR:236:231:216:255]";
local END = "[ENDCOLOR]";
local LOG = "log";

-- The DLL tags every log line with one of these (src/McpLogText.h); lines tagged "always" show whatever is filtered.
local CATEGORIES = {
	{ key = "reasoning", label = "Notes" },
	{ key = "turn", label = "Turns" },
	{ key = "movement", label = "Military moves" },
	{ key = "military", label = "Military orders" },
	{ key = "combat", label = "Combat" },
	{ key = "workers", label = "Workers" },
	{ key = "settlers", label = "Settlers" },
	{ key = "civilian", label = "Other civilians" },
	{ key = "city", label = "Cities" },
	{ key = "empire", label = "Research, policies" },
	{ key = "diplomacy", label = "Diplomacy" },
	{ key = "messages", label = "Game messages" },
	{ key = "notifications", label = "Notifications" },
};

-- Lists are rebuilt from fresh instances, so a stack shows its children in the order they are made.
local function Build(name, parent)
	local inst = {};
	ContextPtr:BuildInstanceForControl(name, inst, parent);
	return inst;
end

local function FitPopup(pop, stack, note)
	pop:SetSizeY(50 + stack:GetSizeY() + 20 + note:GetSizeY() + 14);
end

-- In the order Esc closes them.
local POPUPS = { Controls.LeaderCard, Controls.FiltersPop, Controls.NewGroup, Controls.MembersPop };
local g_ListKey = nil;

local g_W, g_H = WIN_W, WIN_H;
local g_Chats = {};        -- id -> chat from Game.MCChats()
local g_People = {};       -- token -> { Player, Leader, Civ, Ally, Met, Unknown, NoChat, Color }
local g_Sel = { Id = LOG, Members = {} };
local g_Rendered = { Id = nil, Count = -1, Width = -1 };
local g_LastUnread = nil;
local g_Chosen = {};       -- New group: token -> true
local g_Drag = nil;        -- { X, Y, OffX, OffY } while the window is being moved
local g_Identity = { Count = 0, Label = "" };
local g_LogShown = {};     -- { Seq, Hidden, Width } of the log as last shown
local g_NotSent = nil;
local g_LogLines = InstanceManager:new("LogLineInstance", "Root", Controls.LogStack);
-- Named after the earlier Local MCP Server DLL mod, so its players keep their saved filters.
local g_Settings = Modding.OpenUserData("LocalMCPServerDLL_Log", 1);
local g_Shown = {};
for _, category in ipairs(CATEGORIES) do
	g_Shown[category.key] = tostring(g_Settings.GetValue("Show_" .. category.key)) ~= "0";
end

-- Open, Close, SelectChat and RefreshAll are globals so that the in-game checks can drive the window from its Lua state.
local OpenNewGroup, OpenLeaderCard;

-- ===== who is who =====

local function Brighten(c)
	local r, g, b = c.x * 255, c.y * 255, c.z * 255;
	local lum = 0.3 * r + 0.59 * g + 0.11 * b;
	local mix = lum < 140 and 0.45 or 0.15;
	return math.floor(r + (255 - r) * mix), math.floor(g + (255 - g) * mix), math.floor(b + (255 - b) * mix);
end

local function NameColor(player)
	local primary, secondary = player:GetPlayerColors();
	local function lum(c) return 0.3 * c.x + 0.59 * c.y + 0.11 * c.z; end
	local c = (lum(primary) > lum(secondary)) and primary or secondary;
	return string.format("[COLOR:%d:%d:%d:255]", Brighten(c));
end

-- A leader's own name: the game's player name, less what a seat adds after it ("Suleiman (Claude Opus seat-51)").
local function LeaderName(p)
	return (p:GetName():gsub("%s*%b()%s*$", ""));
end

-- The civilizations met that the game's AI plays get a leader card but no chat: no model would read it.
local function RefreshPeople()
	local myTeam = Game.GetActiveTeam();
	local seated = {};
	for _, seat in ipairs(Game.MCSeats() or {}) do
		local slot = tonumber(string.match(seat.Token, "^p(%d+)$"));
		if slot ~= nil then seated[slot] = seat; end
	end
	g_People = {};
	-- A model the human has not met can still write to the human; until they meet it shows only the unmet name that
	-- TableNow in McpChatGame.cpp gives it, with no colour or face.
	for i = 0, GameDefines.MAX_CIV_PLAYERS - 1 do
		local p = Players[i];
		local seat = seated[i];
		if seat ~= nil and p ~= nil then
			if p:GetTeam() == myTeam or Teams[myTeam]:IsHasMet(p:GetTeam()) then
				g_People[seat.Token] = {
					Player = i, Civ = p:GetCivilizationShortDescription(), Ally = p:GetTeam() == myTeam,
					Leader = LeaderName(p), Met = true, Color = NameColor(p),
				};
			else
				g_People[seat.Token] = {
					Player = i, Civ = "", Ally = false, Unknown = true, Met = false, Color = LIGHT, Leader = seat.Name,
				};
			end
		end
	end
	local me = Game.GetActivePlayer();
	for i = 0, GameDefines.MAX_MAJOR_CIVS - 1 do
		local p = Players[i];
		if p ~= nil and p:IsAlive() and i ~= me and seated[i] == nil and not p:IsMinorCiv() and Teams[myTeam]:IsHasMet(p:GetTeam()) then
			g_People["player-" .. i] = {
				Player = i, Civ = p:GetCivilizationShortDescription(), Ally = p:GetTeam() == myTeam,
				Leader = LeaderName(p), Met = true, Color = NameColor(p), NoChat = true,
			};
		end
	end
end

local function Label(token)
	if token == "human" then return "You"; end
	-- a model playing your own civilization speaks in your chats as itself
	if token == "human-ai" then return "Your AI"; end
	local person = g_People[token];
	return person and person.Leader or token;
end

local function LabelWithCiv(token)
	local person = g_People[token];
	if person == nil then return Label(token); end
	if person.Unknown then return LIGHT .. person.Leader .. END; end
	return person.Color .. person.Leader .. END .. DIM .. "  " .. person.Civ .. END;
end

-- A member's picture on an Image (and its emblem controls when there are any): the leader's portrait at 64 and up,
-- the civilization's emblem below that (the game draws leaders at 64, 128 and 256 only, and an Image crops, never
-- scales). "human" is the active player.
local function Portrait(token, image, size, iconBG, icon, iconShadow)
	local person = g_People[token];
	local id = (token == "human" or token == "human-ai") and Game.GetActivePlayer() or (person and person.Player);
	if iconBG then iconBG:SetHide(true); end
	image:SetHide(true);
	if id == nil then return; end
	if person and person.Unknown then   -- the game's own faces for a player not met
		if size >= 64 then
			if IconHookup(22, 64, "LEADER_ATLAS", image) then image:SetHide(false); end
		elseif iconBG then
			iconBG:SetHide(false);
			CivIconHookup(-1, 45, icon, iconBG, iconShadow, false, true);
		end
		return;
	end
	if size < 64 then
		if SimpleCivIconHookup(id, size, image) then image:SetHide(false); end
		return;
	end
	local leader = GameInfo.Leaders[Players[id]:GetLeaderType()];
	if leader ~= nil and IconHookup(leader.PortraitIndex, 64, leader.IconAtlas, image) then image:SetHide(false); end
end

-- ===== what a leader brings: abilities and uniques =====

local function TextOf(key) return key and Locale.ConvertTextKey(key) or ""; end

-- A civilization's uniques: { Kind, Info (its row), Replaces (the standard row it replaces) }.
local function Uniques(civType)
	local out = {};
	for row in GameInfo.Civilization_UnitClassOverrides{ CivilizationType = civType } do
		local unit = row.UnitType and GameInfo.Units[row.UnitType];
		local cls = GameInfo.UnitClasses[row.UnitClassType];
		if unit then table.insert(out, { Kind = "unit", Info = unit, Replaces = cls and GameInfo.Units[cls.DefaultUnit] }); end
	end
	for row in GameInfo.Civilization_BuildingClassOverrides{ CivilizationType = civType } do
		local b = row.BuildingType and GameInfo.Buildings[row.BuildingType];
		local cls = GameInfo.BuildingClasses[row.BuildingClassType];
		if b then table.insert(out, { Kind = "building", Info = b, Replaces = cls and GameInfo.Buildings[cls.DefaultBuilding] }); end
	end
	for imp in GameInfo.Improvements{ CivilizationType = civType } do
		table.insert(out, { Kind = "improvement", Info = imp });
	end
	return out;
end

-- A mod can give a unique two rows under one name and icon (LEKMOD's Netherlands has two Polders, land and water).
local function OnePerName(list)
	local out, seen = {}, {};
	for _, u in ipairs(list) do
		local key = u.Kind .. "|" .. tostring(u.Info.Description);
		if not seen[key] then seen[key] = true; table.insert(out, u); end
	end
	return out;
end

local function LeaderPart(playerID)
	local p = Players[playerID];
	if p == nil then return nil; end
	local civ = GameInfo.Civilizations[p:GetCivilizationType()];
	local leader = GameInfo.Leaders[p:GetLeaderType()];
	if civ == nil or leader == nil then return nil; end
	local part = { Civ = civ, Leader = leader, Abilities = {}, Uniques = OnePerName(Uniques(civ.Type)) };
	for row in GameInfo.Leader_Traits{ LeaderType = leader.Type } do
		local t = GameInfo.Traits[row.TraitType];
		if t then table.insert(part.Abilities, t); end
	end
	return part;
end

local function UniqueLine(u)
	local s = TextOf(u.Info.Description);
	if u.Replaces then s = s .. " (replaces " .. TextOf(u.Replaces.Description) .. ")"; end
	return s;
end

-- The hover for a leader: the leader's portrait and name over the civilization's emblem and name; "Click to show
-- more" where a click opens the card.
local g_Tip = {};
TTManager:GetTypeControlTable("MCLeaderTip", g_Tip);

local function FillLeaderTip(playerID, withClick)
	local part = LeaderPart(playerID);
	if part == nil then return; end
	g_Tip.TipLeader:SetText(LIGHT .. TextOf(part.Leader.Description) .. END);
	g_Tip.TipCiv:SetText(DIM .. TextOf(part.Civ.ShortDescription) .. END);
	g_Tip.TipPortrait:SetHide(not IconHookup(part.Leader.PortraitIndex, 64, part.Leader.IconAtlas, g_Tip.TipPortrait));
	g_Tip.TipEmblem:SetHide(not IconHookup(part.Civ.PortraitIndex, 24, part.Civ.AlphaIconAtlas, g_Tip.TipEmblem));
	local width = math.max(76 + g_Tip.TipLeader:GetSizeX(), 104 + g_Tip.TipCiv:GetSizeX());
	g_Tip.TipClick:SetHide(not withClick);
	if withClick then width = math.max(width, g_Tip.TipClick:GetSizeX()); end
	g_Tip.TipRow:SetSizeX(width);
	g_Tip.TipStack:CalculateSize();
	g_Tip.TipStack:ReprocessAnchoring();
	g_Tip.TipFrame:SetSizeVal(g_Tip.TipStack:GetSizeX() + 28, g_Tip.TipStack:GetSizeY() + 24);
end

local function SetLeaderTip(control, playerID, withClick)
	control:SetToolTipType("MCLeaderTip");
	control:SetToolTipCallback(function() FillLeaderTip(playerID, withClick); end);
end

local function Others(chat)
	local out = {};
	for _, m in ipairs(chat.Members or {}) do
		if m ~= "human" then table.insert(out, m); end
	end
	return out;
end

local function ChatTitle(id, members)
	local chat = g_Chats[id];
	if id == "all" then return "Everyone"; end
	if chat and chat.Name ~= "" then return chat.Name; end
	if #members == 1 then return Label(members[1]); end
	local names = {};
	for _, m in ipairs(members) do table.insert(names, Label(m)); end
	return table.concat(names, ", ");
end

local function LineKey(l) return l and (l.Turn .. "|" .. l.From .. "|" .. l.Text) or ""; end

local function IdentityText()
	if g_Identity.Count == 1 and g_Identity.Label ~= "" then return g_Identity.Label; end
	if g_Identity.Count > 1 then return string.format("%d AI players", g_Identity.Count); end
	return "What the AIs on your team are doing";
end

-- ===== the list =====

function SelectChat(id, members)
	g_Sel = { Id = id, Members = members };
	g_Rendered.Id = nil;
	g_LogShown = {};
	g_ListKey = nil;
end

local function AddRow(token, chat, selected, group)
	local row = Build("RowInstance", Controls.ListStack);
	row.Portrait:SetHide(true);
	row.IconBG:SetHide(true);
	row.Portrait1:SetHide(true);
	row.Portrait2:SetHide(true);
	local members, id, title;
	if group then
		members = (chat.Id == "all") and { "all" } or Others(chat);
		id = chat.Id;
		title = ChatTitle(id, members);
		if members[1] and members[1] ~= "all" then Portrait(members[1], row.Portrait1, 45); end
		if members[2] then Portrait(members[2], row.Portrait2, 45); end
	else
		members = { token };
		id = Game.MCChatId(members);
		Portrait(token, row.Portrait, 64, row.IconBG, row.Icon, row.IconShadow);
	end
	row.Name:SetText(group and (LIGHT .. title .. END) or LabelWithCiv(token));
	row.Name:SetTruncateWidth(LIST_W - 78 - 30);
	local person = token and g_People[token];
	if person and not person.Unknown then SetLeaderTip(row.Root, person.Player, false); end
	row.Ally:SetHide(not (person and person.Ally));
	row.Ally:SetOffsetX(78 + row.Name:GetSizeX() + 6);
	local sub;
	if chat == nil then
		sub = (person and person.Unknown) and "Not met yet" or (person and person.Civ or "");
	elseif chat.Stale then
		sub = string.format("Quiet since turn %d", chat.LastTurn);
	else
		local who = (chat.Last.From == "human") and "You" or Label(chat.Last.From);
		sub = (group and (who .. ": ") or ((chat.Last.From == "human") and "You: " or "")) .. chat.Last.Text;
	end
	row.Sub:SetText(DIM .. sub .. END);
	row.Sub:SetTruncateWidth(LIST_W - 78 - 44);
	local unread = chat and chat.Unread or 0;
	row.Pill:SetHide(unread == 0);
	if unread > 0 then row.Count:SetText(tostring(unread)); end
	row.Selected:SetHide(not selected);
	row.Fresh:SetHide(selected or unread == 0);   -- a chat with unread lines is lit
	row.Root:SetAlpha((chat and chat.Stale) and 0.55 or 1);
	row.Root:RegisterCallback(Mouse.eLClick, function()
		SelectChat(id, members);
		RefreshAll();
	end);
end

local function AddLogRow()
	local row = Build("RowInstance", Controls.ListStack);
	for _, control in ipairs({ row.Portrait, row.IconBG, row.Portrait1, row.Portrait2, row.Ally, row.Pill, row.Fresh }) do
		control:SetHide(true);
	end
	row.Name:SetOffsetX(14);
	row.Sub:SetOffsetX(14);
	row.Name:SetText(LIGHT .. "AI Log" .. END);
	row.Sub:SetText(DIM .. IdentityText() .. END);
	row.Sub:SetTruncateWidth(LIST_W - 14 - 20);
	row.Selected:SetHide(g_Sel.Id ~= LOG);
	row.Root:SetToolTipString("What the AI players on your team are doing");
	row.Root:RegisterCallback(Mouse.eLClick, function()
		SelectChat(LOG, {});
		RefreshAll();
	end);
end

local function AddSection(label, withNew)
	local s = Build("SectionInstance", Controls.ListStack);
	s.Text:SetText(LIGHT .. string.upper(label) .. END);
	s.NewButton:SetHide(not withNew);
	if withNew then s.NewButton:RegisterCallback(Mouse.eLClick, function() OpenNewGroup(); end); end
end

-- A row that opens a leader card, not a chat: you, at the head of the list, and each civilization the game's AI plays.
local function AddCardRow(playerID, token, name)
	local part = LeaderPart(playerID);
	local row = Build("RowInstance", Controls.ListStack);
	row.IconBG:SetHide(true);
	row.Portrait1:SetHide(true);
	row.Portrait2:SetHide(true);
	Portrait(token, row.Portrait, 64, row.IconBG, row.Icon, row.IconShadow);
	row.Name:SetText(name);
	row.Name:SetTruncateWidth(LIST_W - 78 - 30);
	row.Sub:SetText(DIM .. (part and TextOf(part.Civ.ShortDescription) or "") .. END);
	row.Sub:SetTruncateWidth(LIST_W - 78 - 44);
	row.Ally:SetHide(true);
	row.Pill:SetHide(true);
	row.Selected:SetHide(true);
	row.Fresh:SetHide(true);
	SetLeaderTip(row.Root, playerID, true);
	row.Root:RegisterCallback(Mouse.eLClick, function() OpenLeaderCard(playerID); end);
end

local function AddYouRow()
	local me = Game.GetActivePlayer();
	local part = LeaderPart(me);
	AddCardRow(me, "human", GOLD .. "You" .. END .. (part and (DIM .. "  " .. TextOf(part.Leader.Description) .. END) or ""));
end

local function SortRows(a, b)
	local sa, sb = (a.Chat ~= nil and a.Chat.Stale) == true, (b.Chat ~= nil and b.Chat.Stale) == true;   -- no chat counts as not stale
	if sa ~= sb then return not sa; end
	local ta, tb = a.Chat and a.Chat.LastTurn or -2, b.Chat and b.Chat.LastTurn or -2;
	if ta ~= tb then return ta > tb; end
	return a.Title < b.Title;
end

local function BuildList()
	Controls.ListStack:DestroyAllChildren();
	local allies, civs, groups, bots = {}, {}, {}, {};
	for token, person in pairs(g_People) do
		if person.NoChat then
			table.insert(bots, token);
		else
			local id = Game.MCChatId({ token });
			local chat = g_Chats[id];
			if person.Met or chat then
				table.insert(person.Ally and allies or civs, { Token = token, Chat = chat, Title = Label(token), Id = id });
			end
		end
	end
	for id, chat in pairs(g_Chats) do
		if id == "all" or #chat.Members >= 3 then
			table.insert(groups, { Chat = chat, Title = ChatTitle(id, Others(chat)), Id = id });
		end
	end
	local function section(label, entries, isGroup, withNew)
		if #entries == 0 and not withNew then return; end
		table.sort(entries, SortRows);
		AddSection(label, withNew);
		for _, e in ipairs(entries) do
			AddRow(e.Token, e.Chat, g_Sel.Id == e.Id, isGroup);
		end
	end
	AddSection("You", false);
	AddYouRow();
	AddLogRow();
	section("Teammates", allies, false, false);
	section("Civilizations", civs, false, false);
	section("Groups", groups, true, true);
	if #bots > 0 then
		table.sort(bots, function(x, y) return Label(x) < Label(y); end);
		AddSection("Bots", false);
		for _, t in ipairs(bots) do
			local person = g_People[t];
			AddCardRow(person.Player, t, (person.Color or LIGHT) .. person.Leader .. END);
		end
	end
	Controls.ListStack:CalculateSize();
	Controls.ListStack:ReprocessAnchoring();
	Controls.ListScroll:CalculateInternalSize();
end

-- ===== the chat =====

-- The strip over a chat: everyone in it, you first, as pictures with names on one row; when the names would not fit,
-- the pictures alone. The whole table shows every player met.
local function SetHeader()
	Controls.HeadPortraits:DestroyAllChildren();
	local log = g_Sel.Id == LOG;
	Controls.LogTitle:SetHide(not log);
	Controls.FiltersButton:SetHide(not log);
	Controls.MembersButton:SetHide(log or g_Sel.Id == "all");
	if log then
		Controls.LogTitle:SetText(LIGHT .. "AI Log" .. END .. DIM .. "   " .. IdentityText() .. END);
		return;
	end
	local tokens = { "human" };
	if g_Sel.Id == "all" then
		local others = {};
		for token, person in pairs(g_People) do if person.Met then table.insert(others, token); end end
		table.sort(others, function(a, b) return Label(a) < Label(b); end);
		for _, t in ipairs(others) do table.insert(tokens, t); end
	else
		for _, m in ipairs(g_Sel.Members) do if m ~= "human" then table.insert(tokens, m); end end
	end
	local room = Controls.ChatHeader:GetSizeX() - 16 - 120;   -- left of the Members button
	local items, named = {}, 0;
	for _, t in ipairs(tokens) do
		local inst = Build("HeadInstance", Controls.HeadPortraits);
		Portrait(t, inst.Portrait, 64, inst.IconBG, inst.Icon, inst.IconShadow);
		local person = g_People[t];
		local pid = (t == "human") and Game.GetActivePlayer() or (person and not person.Unknown and person.Player);
		if pid then
			SetLeaderTip(inst.Root, pid, true);
			inst.Root:RegisterCallback(Mouse.eLClick, function() OpenLeaderCard(pid); end);
		end
		inst.Name:SetText((t == "human") and (GOLD .. "You" .. END) or ((person and person.Color or LIGHT) .. Label(t) .. END));
		local w = 64 + 8 + inst.Name:GetSizeX() + 14;
		named = named + w;
		table.insert(items, { inst = inst, w = w });
	end
	local withNames = named <= room;
	for _, it in ipairs(items) do
		it.inst.Name:SetHide(not withNames);
		it.inst.Root:SetSizeX(withNames and it.w or 64);
	end
	Controls.HeadPortraits:CalculateSize();
	Controls.HeadPortraits:ReprocessAnchoring();
end

local function ChatWidth()
	return g_W - LIST_W - 12 - 22 - 36;
end

local function AddBubble(inst, text, wrap)
	inst.Text:SetWrapWidth(wrap);
	inst.Text:SetText(LIGHT .. text .. END);
	local w, h = inst.Text:GetSizeX(), inst.Text:GetSizeY();
	inst.Bubble:SetSizeVal(w + 28, h + 18);
	inst.Root:SetSizeVal(ChatWidth() - 16, math.max(52, h + 18 + 22));
end

-- ===== the AI Log =====

-- Each line gets one "Go to:" button per tile it names (the LogLineInstance has room for 6).
local MAX_LINKS = 6;

local function GoToTile(x, y)
	UI.LookAt(Map.GetPlot(x, y), 0);
end

-- The DLL writes tiles as "(x, y)"; models often write "(x,y)".
local function TilesNamed(line)
	local seen = {};
	local tiles = {};
	for x, y in string.gmatch(line, "%((%d+),%s*(%d+)%)") do
		local key = x .. "," .. y;
		if not seen[key] and Map.GetPlot(tonumber(x), tonumber(y)) ~= nil then
			seen[key] = true;
			table.insert(tiles, { x = tonumber(x), y = tonumber(y), label = string.format("(%s, %s)", x, y) });
		end
	end
	return tiles;
end

-- Lines are prefixed with the writer's name and civilization once more than one model has written.
local function WriterPrefix(entries)
	local writers = {};
	local count = 0;
	for _, entry in ipairs(entries) do
		if entry.Who ~= "" and not writers[entry.Who] then
			writers[entry.Who] = true;
			count = count + 1;
		end
	end
	if count < 2 then
		return function() return ""; end;
	end
	return function(entry)
		if entry.Who == "" then
			return "";
		elseif entry.Civ ~= "" then
			return string.format("%s (%s): ", entry.Who, entry.Civ);
		end
		return string.format("%s: ", entry.Who);
	end;
end

local function AddLogLine(line, wrap)
	local instance = g_LogLines:GetInstance();
	instance.Text:SetWrapWidth(wrap);
	instance.Text:SetText(line);
	local tiles = TilesNamed(line);
	for i = 1, MAX_LINKS do
		local button = instance["Link" .. i];
		local tile = tiles[i];
		button:SetHide(tile == nil);
		if tile ~= nil then
			button:SetText(tile.label);
			button:SetToolTipString("Show this tile on the map");
			button:SetVoids(tile.x, tile.y);
			button:RegisterCallback(Mouse.eLClick, GoToTile);
		end
	end
	instance.Links:SetHide(#tiles == 0);
	instance.Links:CalculateSize();
	instance.Root:CalculateSize();
end

-- force: build it again and jump to the newest line; otherwise it follows the newest line only if the reader is there.
local function RenderLog(force)
	local seq, entries, hidden = Game.GetLLMLog();
	local width = ChatWidth();
	if not force and seq == g_LogShown.Seq and hidden == g_LogShown.Hidden and width == g_LogShown.Width then return; end
	local follow = force or g_LogShown.Seq == nil or Controls.LogScroll:GetRatio() >= 1 or Controls.LogScroll:GetScrollValue() > 0.99;
	g_LogShown = { Seq = seq, Hidden = hidden, Width = width };

	local lines = {};
	if hidden > 0 then
		if hidden == 1 then
			table.insert(lines, "One AI player is your opponent, so its log is hidden.");
		else
			table.insert(lines, string.format("%d AI players are your opponents, so their logs are hidden.", hidden));
		end
		table.insert(lines, "Their full thinking is in the windows they run in, and in AIThinking.log in the game's Logs folder.");
	end
	entries = entries or {};
	local prefix = WriterPrefix(entries);
	for _, entry in ipairs(entries) do
		if entry.Category == "always" or g_Shown[entry.Category] ~= false then
			local text = prefix(entry) .. entry.Text;
			repeat
				local before = text;
				text = text:gsub("%[NEWLINE%]%s*%[NEWLINE%]", "[NEWLINE]"):gsub("%s*%[NEWLINE%]%s*$", "");
			until text == before;
			for line in string.gmatch(text .. "\n", "(.-)\n") do
				table.insert(lines, line);
			end
		end
	end

	g_LogLines:ResetInstances();
	local wrap = width - 40;
	if #lines == 0 then
		AddLogLine("(nothing logged yet)", wrap);
	else
		local first = math.max(1, #lines - MAX_LOG_LINES_SHOWN + 1);
		if first > 1 then
			AddLogLine(string.format("(%d older lines not shown)", first - 1), wrap);
		end
		for i = first, #lines do
			AddLogLine((lines[i] == "") and " " or lines[i], wrap);
		end
	end
	Controls.LogStack:CalculateSize();
	Controls.LogStack:SetSizeY(Controls.LogStack:GetSizeY() + 8); -- room for the last line's descenders
	Controls.LogStack:ReprocessAnchoring();
	Controls.LogScroll:CalculateInternalSize();
	if follow then Controls.LogScroll:SetScrollValue(1); end
end

local function RenderSelected(force)
	local log = g_Sel.Id == LOG;
	Controls.LogScroll:SetHide(not log);
	Controls.ChatScroll:SetHide(log);
	Controls.InputRule:SetHide(log);
	Controls.Field:SetHide(log);
	Controls.SendButton:SetHide(log);
	if log then
		Controls.Empty:SetHide(true);
		RenderLog(force);
		return;
	end
	local lines = Game.MCLines(g_Sel.Id, 0) or {};
	local width = ChatWidth();
	local count = #lines .. "|" .. LineKey(lines[#lines]);
	if not force and g_Rendered.Id == g_Sel.Id and g_Rendered.Count == count and g_Rendered.Width == width then return; end
	local atBottom = (g_Rendered.Id ~= g_Sel.Id) or Controls.ChatScroll:GetScrollValue() > 0.98 or Controls.ChatScroll:GetRatio() >= 1;
	g_Rendered = { Id = g_Sel.Id, Count = count, Width = width };
	g_NotSent = nil;
	Controls.ChatStack:DestroyAllChildren();
	Controls.Empty:SetHide(#lines > 0);
	Controls.Empty:SetText(DIM .. "No messages yet. Say something." .. END);
	local wrap = math.min(560, width - 170);
	local lastTurn = nil;
	for i = math.max(1, #lines - MAX_LINES_SHOWN + 1), #lines do
		local l = lines[i];
		if l.Turn >= 0 and l.Turn ~= lastTurn then
			lastTurn = l.Turn;
			local t = Build("TurnInstance", Controls.ChatStack);
			t.Root:SetSizeX(width - 16);
			t.Text:SetText(DIM .. "TURN " .. l.Turn .. END);
			local side = math.max(20, (width - 16 - t.Text:GetSizeX()) / 2 - 14);
			t.LeftLine:SetSizeX(side);
			t.RightLine:SetSizeX(side);
		end
		if l.From == "human" then
			local m = Build("MineInstance", Controls.ChatStack);
			m.Who:SetText(GOLD .. "You" .. END);
			AddBubble(m, l.Text, wrap);
		else
			local m = Build("TheirsInstance", Controls.ChatStack);
			m.Who:SetText(LabelWithCiv(l.From));
			Portrait(l.From, m.Portrait, 45);
			AddBubble(m, l.Text, wrap);
		end
	end
	Controls.ChatStack:CalculateSize();
	Controls.ChatStack:ReprocessAnchoring();
	Controls.ChatScroll:CalculateInternalSize();
	if atBottom then Controls.ChatScroll:SetScrollValue(1); end
	if not Controls.Window:IsHidden() then Game.MCSeen(g_Sel.Id); end
end

-- ===== refresh =====

local function TotalUnread()
	local n = 0;
	for _, c in pairs(g_Chats) do n = n + c.Unread; end
	return n;
end

function RefreshAll()
	g_Chats = {};
	for _, c in ipairs(Game.MCChats() or {}) do g_Chats[c.Id] = c; end
	local unread = TotalUnread();
	Controls.OpenPill:SetHide(unread == 0);
	Controls.OpenCount:SetText(tostring(unread));
	Controls.OpenGlow:SetHide(unread == 0);   -- the opener pulses while anything is unread
	if g_LastUnread ~= nil and unread > g_LastUnread then Events.AudioPlay2DSound("AS2D_IF_MP_CHAT_DING"); end
	g_LastUnread = unread;
	if Controls.Window:IsHidden() then return; end
	RefreshPeople();
	local count, _, label = Game.GetLLMIdentity();
	g_Identity = { Count = count or 0, Label = label or "" };
	local parts = { g_Sel.Id, tostring(g_W), IdentityText() };
	for id, c in pairs(g_Chats) do table.insert(parts, id .. ":" .. c.Lines .. ":" .. c.Unread .. ":" .. c.Name .. ":" .. tostring(c.Stale) .. ":" .. LineKey(c.Last)); end
	for token, p in pairs(g_People) do table.insert(parts, token .. tostring(p.Met) .. tostring(p.Ally)); end
	table.sort(parts);
	local key = table.concat(parts, "|");
	if key ~= g_ListKey then
		g_ListKey = key;
		BuildList();
		SetHeader();
	end
	RenderSelected(false);
end

-- ===== sending =====

local function Send()
	if g_Sel.Id == LOG then return; end
	local text = Controls.ChatEntry:GetText() or "";
	text = text:gsub("^%s+", ""):gsub("%s+$", "");
	if text == "" then return; end
	local id, err = Game.MCSend(g_Sel.Members, text);
	if id == nil then
		-- Enter may reach both the box and the window's key handler, which would add the note twice.
		if text == g_NotSent then return; end
		g_NotSent = text;
		-- the words stay in the box; why they were not sent shows under the chat until it next changes
		print("MessageCenter: not sent: " .. tostring(err));
		local note = Build("TurnInstance", Controls.ChatStack);
		note.Root:SetSizeX(ChatWidth() - 16);
		note.Text:SetText(DIM .. "Not sent: " .. tostring(err) .. END);
		note.LeftLine:SetHide(true);
		note.RightLine:SetHide(true);
		Controls.ChatStack:CalculateSize();
		Controls.ChatStack:ReprocessAnchoring();
		Controls.ChatScroll:CalculateInternalSize();
		Controls.ChatScroll:SetScrollValue(1);
		return;
	end
	Controls.ChatEntry:ClearString();
	g_Sel.Id = id;
	RefreshAll();
	RenderSelected(true);
	Controls.ChatScroll:SetScrollValue(1);
end
Controls.ChatEntry:RegisterCallback(function() Send(); end);
Controls.SendButton:RegisterCallback(Mouse.eLClick, Send);

-- ===== layout =====

-- The window's one size, smaller only on a screen that cannot hold it.
local function WindowSize()
	local w, h = WIN_W, WIN_H;
	if UIManager.GetScreenSizeVal then
		local sw, sh = UIManager:GetScreenSizeVal();
		if sw and sh and sw > 0 and sh > 0 then w, h = math.min(w, sw - 40), math.min(h, sh - 40); end
	end
	return math.max(MIN_W, w), math.max(MIN_H, h);
end

local function Layout()
	g_W, g_H = WindowSize();
	local w, h = g_W, g_H;
	Controls.Window:SetSizeVal(w, h);
	Controls.DragBar:SetSizeVal(w - 50, 42);
	local titleW = Controls.Title:GetSizeX();
	local rule = math.max(20, (w - titleW) / 2 - 40);
	Controls.RuleLeft:SetSizeX(rule);
	-- The close button sets the right rule 32 further in than the left, so it is 32 shorter to stay clear of the title.
	Controls.RuleRight:SetSizeX(math.max(20, rule - 32));
	Controls.BandTop:SetSizeX(w - 8);
	Controls.BandMid:SetSizeX(w - 8);
	Controls.BandBottom:SetSizeX(w - 8);
	local paneH = h - 72;
	Controls.ListPane:SetSizeVal(LIST_W, paneH);
	Controls.ListScroll:SetSizeVal(LIST_W - 8, paneH - 8);
	Controls.ListBar:SetSizeY(paneH - 8);
	local cw = w - LIST_W - 12 - 22;
	Controls.ChatPane:SetSizeVal(cw, paneH);
	Controls.ChatHeader:SetSizeX(cw - 8);
	Controls.ChatRule:SetSizeX(cw - 8);
	Controls.ChatRuleTop:SetSizeX(cw - 8);
	Controls.ChatRuleBottom:SetSizeX(cw - 8);
	Controls.ChatScroll:SetSizeVal(cw - 42, paneH - 98 - 72);
	Controls.ChatBar:SetSizeY(paneH - 98 - 72);
	Controls.LogScroll:SetSizeVal(cw - 42, paneH - 98 - 16);
	Controls.LogBar:SetSizeY(paneH - 98 - 16);
	Controls.InputRule:SetSizeX(cw - 8);
	Controls.Field:SetSizeX(cw - 28 - 120 - 10);
	Controls.ChatEntry:SetSizeX(cw - 28 - 120 - 10 - 24);
	SetHeader();   -- its names come and go with the width
	Controls.Window:ReprocessAnchoring();
end

Controls.DragBar:RegisterCallback(Mouse.eLDown, function()
	local x, y = UIManager:GetMousePos();
	g_Drag = { X = x, Y = y, OffX = Controls.Window:GetOffsetX(), OffY = Controls.Window:GetOffsetY() };
end);

-- Ends a move where the mouse is. The button-up can go astray (it lands on a control, or off the window), so letting
-- go on the bar, or a click anywhere, drops it.
local function EndDrag()
	g_Drag = nil;
end
Controls.DragBar:RegisterCallback(Mouse.eLUp, EndDrag);

-- ===== New group =====

local function ChosenTokens()
	local out = {};
	for token, on in pairs(g_Chosen) do if on then table.insert(out, token); end end
	table.sort(out);
	return out;
end

local function UpdateNewGroup()
	local chosen = ChosenTokens();
	Controls.ChosenCount:SetText(DIM .. #chosen .. " + you" .. END);
	local id = (#chosen > 0) and Game.MCChatId(chosen) or nil;
	local existing = id and g_Chats[id];
	Controls.ExistsNote:SetHide(not existing);
	if existing then
		local title = ChatTitle(id, chosen);
		Controls.ExistsText:SetText(GOLD .. "This chat already exists." .. END .. LIGHT .. " You and these members already talk in " .. title .. ". The same members always share one chat." .. END);
		Controls.StartLabel:SetText("OPEN " .. string.upper(title));
	else
		Controls.StartLabel:SetText("START GROUP");
	end
	local w = math.max(170, Controls.StartLabel:GetSizeX() + 36);
	Controls.StartGroup:SetSizeX(w);
	Controls.StartBack:SetSizeX(w);
	Controls.StartGroup:SetDisabled(#chosen == 0);
end

function OpenNewGroup()
	g_Chosen = {};
	Controls.MemberStack:DestroyAllChildren();
	local entries = {};
	for token, person in pairs(g_People) do
		if person.Met and not person.NoChat then table.insert(entries, { Token = token, Person = person }); end
	end
	table.sort(entries, function(a, b) return a.Person.Leader < b.Person.Leader; end);
	for _, e in ipairs(entries) do
		local row = Build("MemberInstance", Controls.MemberStack);
		local token = e.Token;
		row.Name:SetText(LabelWithCiv(token));
		row.Sub:SetText(DIM .. (e.Person.Ally and "Teammate" or "") .. END);
		row.Ally:SetHide(not e.Person.Ally);
		Portrait(token, row.Portrait, 45, row.IconBG, row.Icon, row.IconShadow);
		local function show()
			local on = g_Chosen[token] == true;
			row.Selected:SetHide(not on);
			row.CheckOn:SetHide(not on);
			row.Check:SetHide(on);
		end
		show();
		row.Root:RegisterCallback(Mouse.eLClick, function()
			g_Chosen[token] = not g_Chosen[token];
			show();
			UpdateNewGroup();
		end);
	end
	Controls.MemberStack:CalculateSize();
	Controls.MemberScroll:CalculateInternalSize();
	Controls.GroupName:SetText("");
	UpdateNewGroup();
	Controls.NewGroup:SetHide(false);
end

Controls.StartGroup:RegisterCallback(Mouse.eLClick, function()
	local chosen = ChosenTokens();
	if #chosen == 0 then return; end
	local id = Game.MCChatId(chosen);
	local name = (Controls.GroupName:GetText() or ""):gsub("^%s+", ""):gsub("%s+$", "");
	if g_Chats[id] == nil and name ~= "" then Game.MCName(id, name); end
	Controls.NewGroup:SetHide(true);
	SelectChat(id, chosen);
	RefreshAll();
	Controls.ChatEntry:TakeFocus();
end);
Controls.CancelGroup:RegisterCallback(Mouse.eLClick, function() Controls.NewGroup:SetHide(true); end);
Controls.NewGroupClose:RegisterCallback(Mouse.eLClick, function() Controls.NewGroup:SetHide(true); end);

-- ===== Members pop-out =====

Controls.MembersButton:RegisterCallback(Mouse.eLClick, function()
	if g_Sel.Id == LOG then return; end
	Controls.PopStack:DestroyAllChildren();
	local chat = g_Chats[g_Sel.Id];
	Controls.PopTitle:SetText(GOLD .. string.upper(ChatTitle(g_Sel.Id, g_Sel.Members)) .. END);
	local list = { "human" };
	for _, m in ipairs(g_Sel.Members) do table.insert(list, m); end
	for _, m in ipairs(list) do
		local row = Build("PopMemberInstance", Controls.PopStack);
		Portrait(m, row.Portrait, 45);
		row.Name:SetText(LabelWithCiv(m));
		row.Note:SetText((chat and chat.StartedBy == m) and (DIM .. "started it" .. END) or "");
	end
	Controls.PopStack:CalculateSize();
	local note = "Members are fixed: a different set of players is a different chat.";
	if chat then
		note = string.format("%s messages, last on turn %d. ", chat.Lines, chat.LastTurn) .. note;
	end
	Controls.PopNote:SetText(DIM .. note .. END);
	FitPopup(Controls.MembersPop, Controls.PopStack, Controls.PopNote);
	Controls.MembersPop:SetHide(false);
end);
Controls.PopClose:RegisterCallback(Mouse.eLClick, function() Controls.MembersPop:SetHide(true); end);

-- ===== the AI Log's filters =====

for _, category in ipairs(CATEGORIES) do
	local key = category.key;
	local row = Build("FilterInstance", Controls.FiltersStack);
	row.Name:SetText(LIGHT .. category.label .. END);
	local function show()
		row.Check:SetHide(g_Shown[key]);
		row.CheckOn:SetHide(not g_Shown[key]);
	end
	show();
	row.Root:RegisterCallback(Mouse.eLClick, function()
		g_Shown[key] = not g_Shown[key];
		g_Settings.SetValue("Show_" .. key, g_Shown[key] and "1" or "0");
		show();
		RenderLog(true);
	end);
end
Controls.FiltersStack:CalculateSize();
Controls.FiltersStack:ReprocessAnchoring();
Controls.FiltersNote:SetText(DIM .. "Click a kind of line to show or hide it." .. END);
FitPopup(Controls.FiltersPop, Controls.FiltersStack, Controls.FiltersNote);

Controls.FiltersButton:RegisterCallback(Mouse.eLClick, function()
	Controls.FiltersPop:SetHide(not Controls.FiltersPop:IsHidden());
end);
Controls.FiltersClose:RegisterCallback(Mouse.eLClick, function() Controls.FiltersPop:SetHide(true); end);

-- ===== the leader card: a leader's abilities and its uniques' icons =====

local KIND_LABEL = { unit = "Unit", building = "Building", improvement = "Improvement" };

function OpenLeaderCard(playerID)
	local part = LeaderPart(playerID);
	if part == nil then return; end
	Controls.CardStack:DestroyAllChildren();
	Controls.CardTitle:SetText(GOLD .. string.upper(TextOf(part.Leader.Description)) .. END);
	local c = Build("CardCivInstance", Controls.CardStack);
	c.Portrait:SetHide(not IconHookup(part.Leader.PortraitIndex, 64, part.Leader.IconAtlas, c.Portrait));
	c.Name:SetText(LIGHT .. TextOf(part.Leader.Description) .. END .. DIM .. "  " .. TextOf(part.Civ.ShortDescription) .. END);
	local ab = {};
	for _, t in ipairs(part.Abilities) do
		table.insert(ab, GOLD .. TextOf(t.ShortDescription) .. END .. "[NEWLINE]" .. LIGHT .. TextOf(t.Description) .. END);
	end
	c.Ability:SetText(table.concat(ab, "[NEWLINE][NEWLINE]"));
	for _, u in ipairs(part.Uniques) do
		local icon = Build("CardUniqueInstance", c.Uniques);
		-- 64: every unique's icon sheet has it; some improvements' have no 45, and a 45 would leave an empty frame
		icon.Icon:SetHide(not IconHookup(u.Info.PortraitIndex, 64, u.Info.IconAtlas, icon.Icon));
		icon.Root:SetToolTipString((KIND_LABEL[u.Kind] or "") .. ": " .. UniqueLine(u));
	end
	c.Uniques:CalculateSize();
	local h = c.Ability:GetSizeY();
	c.Uniques:SetOffsetY(36 + h + 8);
	c.Root:SetSizeY(math.max(72, 36 + h + 8 + ((#part.Uniques > 0) and 69 or 0) + 8));
	Controls.CardStack:CalculateSize();
	Controls.CardNote:SetText(DIM .. "Hover an icon for what it is." .. END);
	FitPopup(Controls.LeaderCard, Controls.CardStack, Controls.CardNote);
	Controls.LeaderCard:SetHide(false);
end
Controls.CardClose:RegisterCallback(Mouse.eLClick, function() Controls.LeaderCard:SetHide(true); end);

-- ===== open, close =====

function Open()
	Controls.Window:SetHide(false);
	Layout();
	g_Rendered.Id = nil;
	g_LogShown = {};
	g_ListKey = nil;
	RefreshAll();
end

function Close()
	Controls.Window:SetHide(true);
	for _, pop in ipairs(POPUPS) do pop:SetHide(true); end
end

Controls.OpenButton:RegisterCallback(Mouse.eLClick, function()
	if Controls.Window:IsHidden() then Open(); else Close(); end
end);
Controls.CloseButton:RegisterCallback(Mouse.eLClick, Close);

ContextPtr:SetInputHandler(function(uiMsg, wParam, lParam)
	if g_Drag ~= nil then
		if uiMsg == MouseEvents.MouseMove then
			local x, y = UIManager:GetMousePos();
			Controls.Window:SetOffsetVal(g_Drag.OffX + (x - g_Drag.X), g_Drag.OffY + (y - g_Drag.Y));
			return true;
		elseif uiMsg == MouseEvents.LButtonUp or uiMsg == MouseEvents.LButtonDown then
			EndDrag();
			return true;
		end
	end
	if Controls.Window:IsHidden() then
		return false;
	end
	if uiMsg == KeyEvents.KeyDown and wParam == Keys.VK_ESCAPE then
		for _, pop in ipairs(POPUPS) do
			if not pop:IsHidden() then pop:SetHide(true); return true; end
		end
		Close();
		return true;
	end
	-- Enter belongs to the chat box while the window is open: sent on from here, and kept from the game, whose Enter
	-- ends the turn.
	if wParam == Keys.VK_RETURN and (uiMsg == KeyEvents.KeyDown or uiMsg == KeyEvents.KeyUp) then
		if uiMsg == KeyEvents.KeyDown and Controls.NewGroup:IsHidden() then Send(); end
		return true;
	end
	return false;
end);

local g_Since = 0;
local function Update(dt)
	g_Since = g_Since + dt;
	local every = Controls.Window:IsHidden() and 2 or 0.5;
	if g_Since >= every then
		g_Since = 0;
		RefreshAll();
	end
end

-- After a crash Bazaar turns the plugin off and every call to it raises: the first error then closes the window for
-- good. Any other error reaches Lua.log once, not every frame.
local g_LastError = nil;
ContextPtr:SetUpdate(function(dt)
	local ok, err = pcall(Update, dt);
	if ok then
		return;
	end
	if not pcall(Game.GetLLMIdentity) then
		ContextPtr:ClearUpdate();
		Close();
		Controls.OpenButton:SetHide(true);
	elseif err == g_LastError then
		return;
	end
	g_LastError = err;
	error(err, 0);
end);

RefreshAll();
