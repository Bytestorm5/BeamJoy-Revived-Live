--[[
BeamJoy Live : client entry point (extension `beamjoyLive_main`).

The game's side of BeamJoy Live. The server plugin (Server/BeamJoyLive) does the work through
BeamJoy's plugin API, and everything players see is drawn by BeamJoy : the BeamJoy Live page in its
main window (account, laps, the Upload form), its HUD and race windows. The game does what only the
game can : keeps the player's link to their site account (and tells the plugin), takes the pictures
for an upload (capture.lua) and builds its share code, sends the level's road map, reports freeroam
runs and, on one game per server, where every car is. The mod has no window or key of its own.

The mod's UI module (ui/modModules/bjlive) draws nothing : it keeps the upload's pictures (a canvas
downscales and stitches them) and builds the share code (gzip), and posts the upload.

Lua -> UI : guihooks event "BJLEvent" { event, payload }.
UI -> Lua : beamjoyLive_main.dispatch(event, args).
Server plugin <-> Lua : BeamMP events, JSON escaped by escapeWire (Server/BeamJoyLive/lib) :
  to the plugin   BJLHello, BJLAccount, BJLVehicle, BJLFreeroamLap, BJLLive, BJLMedia,
                  BJLUploadResult, BJLHttp* (uploads and the road map, relayed to the site)
  from it         BJLConfig, BJLReporter, BJLAccountSet, BJLLiveStatus, BJLOpenUrl, BJLCapture,
                  BJLMediaReset, BJLMediaRemove, BJLUpload, BJLRoads, BJLHttpResult/Part
]]

local M = {
    dependencies = { "beamjoyLive_capture", "beamjoyLive_laps", "beamjoyLive_live" },

    VERSION = "2.1.0",
    --- the BeamJoy Live page's panel in BeamJoy's main window ("p:<plugin>/<page>")
    PAGE_PANEL = "p:BeamJoyLive/live",
    UI_EVENT = "BJLEvent",
    --- where the link token is kept, in the player's BeamNG user folder (shared by every server)
    ACCOUNT_FILE = "settings/beamjoyLive/account.json",

    --- from the server plugin ; nil until it answers (no plugin : the mod stays idle)
    ---@type {siteUrl: string, leaderboards: boolean, uploads: boolean, liveSessions: boolean, serverName: string}?
    config = nil,
    ---@type {token: string, user: {name: string, slug: string}}?
    account = nil,
    --- this game sends where every car is (picked by the server plugin)
    reporter = false,
    --- the server's page on the site's Live page, once the plugin posted it
    liveUrl = nil,

    handlers = {},
}

local function log(msg)
    if type(_G.log) == "function" then
        _G.log("I", "beamjoyLive", msg)
    else
        print("[beamjoyLive] " .. msg)
    end
end
M.log = log

--- @return string? the current level's folder name, e.g. "west_coast_usa"
function M.level()
    local ok, level = pcall(getCurrentLevelIdentifier)
    return ok and type(level) == "string" and level ~= "" and level or nil
end

--- the level's display name, e.g. "West Coast, USA"
function M.levelTitle(level)
    level = level or M.level()
    if not level then return nil end
    local ok, title = pcall(function()
        local info = core_levels.getLevelByName(level)
        local t = info and info.title
        if type(t) == "string" and translateLanguage then t = translateLanguage(t, t, true) end
        return t
    end)
    return ok and type(title) == "string" and title ~= "" and title or level
end

function M.selfName()
    local ok, name = pcall(function() return MPConfig.getNickname() end)
    return ok and name or nil
end

--- Sends an event to the mod's UI module.
function M.send(event, payload)
    guihooks.trigger(M.UI_EVENT, { event = event, payload = payload })
end

--- In-game notice (BeamJoy's toasts when it's there, the game's own messages otherwise).
function M.notify(msg, kind)
    if toast and toast[kind or "info"] then
        pcall(toast[kind or "info"], msg, "BeamJoy Live", 6)
    elseif ui_message then
        pcall(ui_message, msg, 6, "beamjoyLive")
    end
end

local function readAccount()
    local ok, data = pcall(jsonReadFile, M.ACCOUNT_FILE)
    if ok and type(data) == "table" and type(data.token) == "string" then
        M.account = { token = data.token, user = type(data.user) == "table" and data.user or {} }
    else
        M.account = nil
    end
end

local function writeAccount()
    if M.account then
        pcall(jsonWriteFile, M.ACCOUNT_FILE, M.account, true)
    else
        pcall(function() FS:removeFile(M.ACCOUNT_FILE) end)
    end
end

--- What the UI module needs : whether a site is set (no token : Lua adds it to requests).
function M.state()
    return {
        version = M.VERSION,
        siteUrl = M.config and M.config.siteUrl or nil,
        level = M.level(),
    }
end

function M.pushState()
    M.send("BJLState", M.state())
end

--- a message from the server plugin (escaped JSON), or nil
local function decodeServer(raw)
    local ok, data = pcall(jsonDecode, M.unescapeWire(type(raw) == "string" and raw or ""))
    return ok and type(data) == "table" and data or nil
end

--- a message to the server plugin
function M.toServer(event, payload)
    if not TriggerServerEvent then return end
    local ok, err = pcall(function() M.queueServer({ { event, M.escapeWire(jsonEncode(payload or {})) } }) end)
    if not ok then log("couldn't send " .. event .. " : " .. tostring(err)) end
end

--- Tells the server plugin which site account this game is linked to : it posts this player's laps
--- as them (the token stays in the server's memory while they're connected).
local function announceAccount()
    M.toServer("BJLAccount", M.account and { token = M.account.token, user = M.account.user } or {})
end

--- the car this player's in, and its name : BeamJoy's events only carry the model
local function reportVehicle(vid)
    local ok, model, label = pcall(function()
        local veh = vid and be:getObjectByID(vid) or be:getPlayerVehicle(0)
        local m = veh and veh:getJBeamFilename()
        local l = m and beamjoy_vehicles and beamjoy_vehicles.getModelLabel and beamjoy_vehicles.getModelLabel(m)
        return m, l
    end)
    if ok and type(model) == "string" and type(label) == "string" and label ~= "" and label ~= "?" then
        M.toServer("BJLVehicle", { model = model, label = label })
    end
end

local function hello()
    if TriggerServerEvent then pcall(TriggerServerEvent, "BJLHello", "") end
end

local hinted = false
local function onConfig(raw)
    local data = decodeServer(raw)
    if not data then return end
    data.siteUrl = type(data.siteUrl) == "string" and data.siteUrl:gsub("/+$", "") or ""
    M.config = data
    M.pushState()
    announceAccount()
    reportVehicle()
    if data.siteUrl ~= "" and not M.account and not hinted then
        hinted = true
        M.notify("Link your account on the BeamJoy Live page in BeamJoy's menu (F4).", "info")
    end
end

local function onReporter(raw)
    local data = decodeServer(raw)
    if not data then return end
    M.reporter = data.reporter == true
    M.pushState()
end

--- the BeamJoy Live page linked (or unlinked) this game, or the site revoked its token : it keeps
--- the token in the player's BeamNG folder, for every server
local function onAccountSet(raw)
    local data = decodeServer(raw)
    if not data then return end
    if data.clear then
        M.account = nil
    elseif type(data.token) == "string" and data.token ~= "" then
        M.account = { token = data.token, user = type(data.user) == "table" and data.user or {} }
    else
        return
    end
    writeAccount()
    announceAccount()
    M.pushState()
end

local function onLiveStatus(raw)
    local data = decodeServer(raw)
    if not data then return end
    M.liveUrl = type(data.url) == "string" and data.url or nil
    M.pushState()
end

---------------------------------------------------------------------------------------------------
-- races (BeamJoy's cache for the current map)

local function racesOnMap()
    return (beamjoy_races and type(beamjoy_races.data) == "table") and beamjoy_races.data or {}
end

function M.findRace(raceId)
    for _, r in ipairs(racesOnMap()) do
        if r.id == raceId then return r end
    end
end

--- The whole race, with its props, for the share code (the same fields as BeamJoy's editor).
--- BeamJoy's race cache leaves props out : they're asked for (beamjoy_races.getProps), and
--- `callback(race)` runs once they're in (nil : no such race).
function M.withProps(raceId, callback)
    local race = M.findRace(raceId)
    if not race then return callback(nil) end
    local function done(props)
        local copy = {}
        for k, v in pairs(race) do copy[k] = v end
        copy.props = type(props) == "table" and props or {}
        callback(copy)
    end
    if not (beamjoy_races and beamjoy_races.getProps) then return done(race.props) end
    local ok, props = pcall(beamjoy_races.getProps, raceId, done)
    if not ok then
        log("props of race " .. tostring(raceId) .. " : " .. tostring(props))
        return done(race.props)
    end
    -- here already (or none) ; otherwise `done` runs once they come
    if props then done(props) end
end

---------------------------------------------------------------------------------------------------
-- web relay : the game's UI may only connect to localhost, so its site requests go through the
-- server plugin, which makes them with curl (Server/BeamJoyLive/main.lua, "Web relay"). This side
-- adds the player's token, cuts the body into BeamMP-sized events and puts the answer back
-- together. Every event's text is escaped so it never holds a capital Z (the BeamMP launcher
-- drops a player over a packet of 500+ bytes holding "Zp").

local CHUNK = 12000
--- id -> answer being received
local answers = {}
--- id -> callback(status, body) : requests made by this Lua (the road map), not the UI module
local luaCallbacks = {}
local luaSeq = 2000000000

--- Pacing, as BeamJoy's own sends (its communications/tx.lua) : a big upload's parts all at
--- once overfill the player's connection, which can crash a BeamMP launcher. Events wait in
--- `outbox` and leave at RATE bytes a second, up to BURST at a time ; a small request goes
--- straight out when nothing waits ahead of it. Order is kept.
M.RATE = 400000
M.BURST = 40000
M.SMALL = 4000
---@type string[][] {event, data}, oldest first
local outbox = {}
local allowance = M.BURST

local function drain(dt)
    allowance = math.min(M.BURST, allowance + M.RATE * (tonumber(dt) or 0))
    while #outbox > 0 do
        local size = #outbox[1][2]
        -- a part bigger than what's left waits, unless the budget is full (it would never fit)
        if size > allowance and allowance < M.BURST then break end
        local ev = table.remove(outbox, 1)
        TriggerServerEvent(ev[1], ev[2])
        allowance = allowance - size
    end
end

--- queues one message's events (sent at once when small and nothing waits)
local function queue(events)
    local size = 0
    for _, ev in ipairs(events) do size = size + #ev[2] end
    if #outbox == 0 and size <= M.SMALL then
        for _, ev in ipairs(events) do TriggerServerEvent(ev[1], ev[2]) end
        return
    end
    for _, ev in ipairs(events) do outbox[#outbox + 1] = ev end
    drain(0)
end

local function escapeWire(s)
    return (s:gsub("[~Z]", { ["~"] = "~t", ["Z"] = "~z" }))
end

local function unescapeWire(s)
    return (s:gsub("~(.)", { t = "~", z = "Z" }))
end
M.escapeWire, M.unescapeWire = escapeWire, unescapeWire

local function split(text, size)
    local parts, i = {}, 1
    while i <= #text do
        local j = math.min(#text, i + size - 1)
        while j < #text and j > i do
            local b = text:byte(j + 1)
            if b < 0x80 or b >= 0xC0 then break end
            j = j - 1
        end
        parts[#parts + 1] = text:sub(i, j)
        i = j + 1
    end
    return parts
end

local function answer(id, status, body)
    local cb = luaCallbacks[id]
    if cb then
        luaCallbacks[id] = nil
        local ok, err = pcall(cb, tonumber(status) or 0, body or "")
        if not ok then log("a site answer's handler failed : " .. tostring(err)) end
        return
    end
    M.send("BJLHttpResult", { id = id, status = status, body = body })
end

---@param id integer the request's number (the UI module's, or this Lua's)
---@param method string GET, POST or DELETE
---@param path string under /api/
---@param body string? JSON text
---@param contentType string?
local function http(id, method, path, body, contentType)
    if not TriggerServerEvent or not M.config then
        return answer(id, 0, '{"error":"Not connected to a server with BeamJoy Live."}')
    end
    local parts = split(type(body) == "string" and body or "", CHUNK)
    local events = { { "BJLHttp", escapeWire(jsonEncode({
        id = id,
        method = method,
        path = path,
        token = M.account and M.account.token or nil,
        contentType = contentType ~= "" and contentType or nil,
        parts = #parts,
    })) } }
    for i, part in ipairs(parts) do
        events[#events + 1] = { "BJLHttpPart", escapeWire(jsonEncode({ id = id, part = i, data = part })) }
    end
    queue(events)
end

local function onHttpResult(raw)
    local ok, msg = pcall(jsonDecode, unescapeWire(raw or ""))
    if not ok or type(msg) ~= "table" or not msg.id then return end
    local parts = tonumber(msg.parts) or 0
    if parts == 0 then return answer(msg.id, msg.status, "") end
    answers[msg.id] = { status = msg.status, expected = parts, got = 0, parts = {} }
end

local function onHttpPart(raw)
    local ok, msg = pcall(jsonDecode, unescapeWire(raw or ""))
    if not ok or type(msg) ~= "table" then return end
    local entry = answers[msg.id]
    if not entry or type(msg.part) ~= "number" or entry.parts[msg.part] then return end
    entry.parts[msg.part] = msg.data or ""
    entry.got = entry.got + 1
    if entry.got == entry.expected then
        answers[msg.id] = nil
        answer(msg.id, entry.status, table.concat(entry.parts))
    end
end
M.onHttpResult, M.onHttpPart, M.http = onHttpResult, onHttpPart, http

--- a site request from this Lua : `callback(status, body)`
function M.request(method, path, body, callback)
    luaSeq = luaSeq + 1
    luaCallbacks[luaSeq] = callback
    http(luaSeq, method, path, body, "application/json")
end
M.drainRelay = drain
M.relayBacklog = function() return #outbox end
M.queueServer = queue

---------------------------------------------------------------------------------------------------
-- BeamJoy's main window

--- back on the BeamJoy Live page after a capture (best effort : BeamJoy's window, not its API)
function M.openPage()
    pcall(function() beamjoy_communications_ui.requestOpenWindow("main") end)
    pcall(guihooks.trigger, "BJMainOpenPanel", M.PAGE_PANEL)
end

--- BeamJoy's main window out of the picture while a screenshot is taken (the game's UI is hidden
--- too, capture.lua) ; `restore()` brings it back, on the page. Best effort : should BeamJoy's
--- window change, the game's own UI toggle still hides it
function M.hideMenus()
    local ui = rawget(_G, "beamjoy_communications_ui")
    local open = type(ui) == "table" and type(ui.windowStates) == "table" and ui.windowStates.main == true
    pcall(guihooks.trigger, "BJMainClose")
    if open then pcall(ui.closeWindow, "main") end
    return function()
        if open then M.openPage() end
    end
end

---------------------------------------------------------------------------------------------------
-- uploads, driven by the BeamJoy Live page (the server plugin's upload.lua)

local function onCapture(raw)
    local data = decodeServer(raw)
    if not data then return end
    if data.kind == "aerial" then
        beamjoyLive_capture.aerial(tonumber(data.raceId))
    else
        beamjoyLive_capture.screenshot(tonumber(data.raceId))
    end
end

--- { kind = "route" | "aerial", raceId, form, slug? } : the UI module posts it, with the race
local function onUpload(raw)
    local data = decodeServer(raw)
    if not data then return end
    local raceId = tonumber(data.raceId)
    M.withProps(raceId, function(race)
        if not race then
            return M.toServer("BJLUploadResult", { raceId = raceId, ok = false, error = "That race isn't on this map any more." })
        end
        M.send("BJLUploadStart", { kind = data.kind, raceId = raceId, slug = data.slug, form = data.form, race = race,
            level = M.level() })
    end)
end

--- { level } : the site has no road map of this level, this game sends it
local function onRoads(raw)
    local data = decodeServer(raw)
    local level = M.level()
    if not data or data.level ~= level or not M.account then return end
    local roads = beamjoyLive_capture.roadMap()
    if not roads then return log("no road network to send for " .. level) end
    M.request("POST", "/api/game/levels/" .. level .. "/roads", jsonEncode(roads), function(status)
        log(string.format("road map of %s : %s", level, status >= 200 and status < 300 and "sent" or ("the site said " .. status)))
    end)
end

---------------------------------------------------------------------------------------------------
-- UI module calls

local function openUrl(url)
    if type(url) ~= "string" or not url:match("^https?://") then return end
    local ok = pcall(openWebBrowser, url)
    if not ok then
        pcall(function() ui_imgui.SetClipboardText(url) end)
        M.notify("Link copied to the clipboard : " .. url)
    end
end

M.handlers = {
    ready = function() M.pushState() end,
    openUrl = openUrl,
    notify = function(msg, kind) M.notify(tostring(msg), kind) end,
    --- the pictures it keeps for the race : { raceId, images, aerial, progress?, error?, done? }
    media = function(state)
        if type(state) == "table" then M.toServer("BJLMedia", state) end
    end,
    --- how the upload went : { kind, raceId, ok, slug?, url?, errors?, error? }
    uploadResult = function(result)
        if type(result) == "table" then M.toServer("BJLUploadResult", result) end
    end,
    http = http,
}

--- Entry point for the UI module's calls.
function M.dispatch(event, args)
    local fn = M.handlers[event]
    if not fn then return end
    local ok, err = xpcall(function()
        if type(args) == "table" then fn(unpack(args)) else fn() end
    end, debug.traceback)
    if not ok then log("UI call " .. tostring(event) .. " failed : " .. tostring(err)) end
end

---------------------------------------------------------------------------------------------------
-- lifecycle

--- what the server plugin passes on to the UI module as it is
local function forward(event)
    return function(raw)
        local data = decodeServer(raw)
        if data then M.send(event, data) end
    end
end

local registered = false
local function registerServerEvents()
    if registered or not AddEventHandler then return end
    AddEventHandler("BJLConfig", onConfig)
    AddEventHandler("BJLReporter", onReporter)
    AddEventHandler("BJLAccountSet", onAccountSet)
    AddEventHandler("BJLLiveStatus", onLiveStatus)
    -- the BeamJoy Live page's Upload form
    AddEventHandler("BJLCapture", onCapture)
    AddEventHandler("BJLMediaReset", forward("BJLMediaReset"))
    AddEventHandler("BJLMediaRemove", forward("BJLMediaRemove"))
    AddEventHandler("BJLUpload", onUpload)
    AddEventHandler("BJLRoads", onRoads)
    AddEventHandler("BJLOpenUrl", function(raw)
        local data = decodeServer(raw)
        if data then openUrl(data.url) end
    end)
    AddEventHandler("BJLHttpResult", onHttpResult)
    AddEventHandler("BJLHttpPart", onHttpPart)
    registered = true
end

function M.onExtensionLoaded()
    setExtensionUnloadMode(M, "manual")
    readAccount()
    registerServerEvents()
    log("loaded (v" .. M.VERSION .. ")")
end

--- BeamJoy's own "everything is ready" hook : the server and the UI can both hear us now.
function M.onBJClientReady()
    registerServerEvents()
    beamjoyLive_laps.attach()
    hello()
    M.pushState()
end

function M.onWorldReadyState(state)
    if state == 2 then
        registerServerEvents()
        beamjoyLive_laps.attach()
        hello()
    end
end

function M.onClientStartMission()
    M.pushState()
end

function M.onVehicleSwitched(_, newId)
    if M.config then reportVehicle(newId) end
end

function M.onUpdate(dtReal)
    if #outbox > 0 then drain(dtReal) end
end

--- the client mod's files go with the server : what's loaded of ours is unloaded too. Leaving a
--- server reloads Lua since BeamNG 0.40, which would try to load every extension still loaded
--- again, from files no longer mounted (BeamJoy does the same for its own, main.lua)
M.EXTENSIONS = { "beamjoyLive_live", "beamjoyLive_laps", "beamjoyLive_capture", "beamjoyLive_main" }

function M.onServerLeave()
    answers = {}
    luaCallbacks = {}
    outbox = {}
    M.config = nil
    M.reporter = false
    M.liveUrl = nil
    M.send("BJLUnload", {})
    if extensions and extensions.unload then
        for _, name in ipairs(M.EXTENSIONS) do pcall(extensions.unload, name) end
    end
end

return M
