--[[
BeamJoy Live : uploading a race to the site, from the BeamJoy Live page in BeamJoy's main window
(BJL.upload ; page.lua draws it when the player picks "Upload a race").

  pick  the races of the current map, from BeamJoy's API (races.list), 20 to a page of the list
  form  the site's own form (name, description, surface, corners, tags, video ; a modded map's
        name and link), screenshots and the aerial, and whether the race is on the site already
  done  the new route, with a button to it

The page is the form ; the player's game does what only a game can : the pictures (taken and kept
there, downscaled by its UI) and the share code (BeamJoy's race editor's, built from the race with
its props). "Upload" sends the form to the game (BJLUpload), which posts the upload through the
plugin's relay and says how it went (BJLUploadResult). The game reports its pictures as they
change (BJLMedia) : the page shows how many there are.
]]

local U = BJL.util
local Up = {
    --- races in the page's list at once (a select : BeamJoy allows 24 choices)
    PAGE = 20,
    MAX_IMAGES = 8,
    --- the base game's levels : the site knows them, others need a name and a link
    VANILLA = {
        west_coast_usa = true, east_coast_usa = true, italy = true, utah = true, jungle_rock_island = true,
        johnson_valley = true, industrial = true, hirochi_raceway = true, automation_test_track = true,
        small_island = true, derby = true, driver_training = true, gridmap_v2 = true, smallgrid = true,
    },
    SURFACES = {
        { value = "asphalt", label = "Asphalt" },
        { value = "gravel", label = "Gravel" },
        { value = "dirt", label = "Dirt" },
        { value = "mixed", label = "Mixed" },
        { value = "offroad", label = "Off-road" },
        { value = "snow", label = "Snow / ice" },
    },
    --- the form's fields : id -> its longest value (the site's own limits, or BeamJoy's 500)
    FIELDS = {
        title = 80, description = 500, surface = 16, corners = 3, tags = 200, videoUrl = 200,
        mapName = 80, mapDownloadUrl = 200,
    },
}

local function S() return BJL.settings end
local function P() return BJL.players end
local function C() return BJL.courses end

local function refresh(playerID)
    if BJL.page then BJL.page.refresh(playerID) end
end

--- the player's upload, from the page's state
local function stateOf(playerID)
    return BJL.page.stateOf(playerID)
end

local function vanilla()
    return Up.VANILLA[C().map] == true
end

local function shorten(s, max)
    s = tostring(s or "")
    if #s <= max then return s end
    -- "…" is 3 bytes ; a character cut in two is dropped whole
    return (s:sub(1, max - 3):gsub("[\192-\255][\128-\191]*$", function(c)
        local n = c:byte(1) >= 240 and 4 or c:byte(1) >= 224 and 3 or 2
        return #c == n and c or ""
    end)) .. "…"
end

--- "Highway Loop · circuit · 12 gates", within BeamJoy's 48 characters
local function choiceLabel(r)
    local tail = string.format(" · %s · %d gates", r.loopable and "circuit" or "sprint", tonumber(r.gates) or 0)
    return shorten(r.name, 48 - #tail) .. tail
end

local function raceOf(u, raceId)
    for _, r in ipairs(u.races or {}) do
        if r.id == raceId then return r end
    end
end

---------------------------------------------------------------------------------------------------
-- the page's blocks

local function pickBlocks(u, add)
    add({ type = "heading", text = "Upload a race", sub = "Races on " .. (C().mapLabel ~= "" and C().mapLabel or C().map) })
    if u.loading then
        add({ type = "text", text = "Loading the races…", color = "muted" })
    elseif u.error then
        add({ type = "text", text = u.error, color = "bad" })
    elseif #u.races == 0 then
        add({ type = "text", text = "No races on this map yet.", color = "muted" })
    else
        local from = u.offset + 1
        local to = math.min(#u.races, u.offset + Up.PAGE)
        local choices = {}
        for i = from, to do
            local r = u.races[i]
            choices[#choices + 1] = { value = tostring(r.id), label = choiceLabel(r) }
        end
        add({ type = "field", control = "select", id = "race", label = "Race", choices = choices,
            default = u.raceId and tostring(u.raceId) or nil })
        if #u.races > Up.PAGE then
            add({ type = "text", text = string.format("%d–%d of %d", from, to, #u.races), color = "muted", size = "s" })
        end
        local items = { { id = "pick", label = "Choose", style = "primary" } }
        if #u.races > Up.PAGE then
            items[#items + 1] = { id = "prev", label = "Previous " .. Up.PAGE, disabled = u.offset == 0 or nil }
            items[#items + 1] = { id = "more", label = "Next " .. Up.PAGE, disabled = to >= #u.races or nil }
        end
        add({ type = "buttons", items = items })
        return
    end
    add({ type = "buttons", items = { { id = "home", label = "Back" } } })
end

local ERROR_ORDER = { "title", "videoUrl", "customMapName", "customMapUrl", "images", "aerial", "shareCode", "map", "form" }

local function formBlocks(u, add)
    local r = u.race
    local v = u.values
    add({ type = "heading", text = r.name, sub = string.format("%s · %d gates", r.loopable and "Circuit" or "Sprint", tonumber(r.gates) or 0) })
    if u.listed then
        add({ type = "text", text = "Already on the site as " .. tostring(u.listed.title) .. ".", color = "warn" })
        local items = { { id = "listed", label = "Open it" } }
        if u.listed.canEdit and u.aerial then
            items[#items + 1] = { id = "reaerial", label = "Use this aerial there", disabled = u.uploading and true or nil }
        end
        add({ type = "buttons", items = items })
    end

    add({ type = "field", control = "text", id = "title", label = "Name", maxLength = Up.FIELDS.title, default = v.title })
    add({ type = "field", control = "text", id = "description", label = "Description", maxLength = Up.FIELDS.description,
        default = v.description, placeholder = "Optional" })
    add({ type = "field", control = "select", id = "surface", label = "Surface", choices = Up.SURFACES, default = v.surface })
    add({ type = "field", control = "text", id = "corners", label = "Corners", maxLength = Up.FIELDS.corners,
        default = v.corners, placeholder = "Counted for you" })
    add({ type = "field", control = "text", id = "tags", label = "Tags", maxLength = Up.FIELDS.tags, default = v.tags,
        placeholder = "circuit, night, technical" })
    add({ type = "field", control = "text", id = "videoUrl", label = "Video", maxLength = Up.FIELDS.videoUrl,
        default = v.videoUrl, placeholder = "https://youtube.com/…" })
    if not vanilla() then
        add({ type = "field", control = "text", id = "mapName", label = "Map name", maxLength = Up.FIELDS.mapName,
            default = v.mapName })
        add({ type = "field", control = "text", id = "mapDownloadUrl", label = "Map download", maxLength = Up.FIELDS.mapDownloadUrl,
            default = v.mapDownloadUrl, placeholder = "https://…" })
    end

    add({ type = "divider" })
    local busy = u.capturing ~= nil or u.uploading ~= nil
    local pictures = string.format("Screenshots : %d of %d · Aerial : %s", u.images, Up.MAX_IMAGES, u.aerial and "taken" or "none")
    if u.capturing == "screenshot" then pictures = "Taking a screenshot…" end
    if u.capturing == "aerial" then pictures = "Flying over the race" .. (u.progress and (" · shot " .. u.progress) or "…") end
    add({ type = "text", text = pictures, color = u.capturing and "accent" or nil })
    add({ type = "buttons", items = {
        { id = "shot", label = "Take a screenshot", disabled = (busy or u.images >= Up.MAX_IMAGES) or nil,
            tooltip = "The menus are hidden for the picture" },
        { id = "aerial", label = u.aerial and "Retake the aerial" or "Take the aerial", disabled = busy or nil,
            tooltip = "The camera flies over the race looking down ; the site draws the route on it" },
    } })
    if u.images > 0 or u.aerial then
        add({ type = "buttons", items = {
            { id = "unshot", label = "Remove last screenshot", disabled = (busy or u.images == 0) or nil },
            { id = "unaerial", label = "Remove the aerial", disabled = (busy or not u.aerial) or nil },
        } })
    end

    if u.mediaError then add({ type = "text", text = u.mediaError, color = "bad" }) end
    for _, key in ipairs(ERROR_ORDER) do
        if u.errors[key] then add({ type = "text", text = tostring(u.errors[key]), color = "bad" }) end
    end
    if u.notice then add({ type = "text", text = u.notice, color = "good" }) end

    local label = u.uploading == "route" and "Uploading…" or (u.listed and "Upload as a new route" or "Upload")
    add({ type = "buttons", items = {
        { id = "send", label = label, style = "primary", disabled = busy or nil },
        { id = "races", label = "Other race", disabled = busy or nil },
        { id = "home", label = "Back", disabled = busy or nil },
    } })
end

local function doneBlocks(u, add)
    add({ type = "heading", text = u.done.title, sub = "Is on the site" })
    add({ type = "buttons", items = {
        { id = "opendone", label = "Open it", style = "primary" },
        { id = "races", label = "Upload another" },
        { id = "home", label = "Back" },
    } })
end

---@return table[] the Upload view's blocks
function Up.blocks(playerID)
    local s = stateOf(playerID)
    local u = s.upload
    local blocks = {}
    local function add(b) blocks[#blocks + 1] = b end
    if not P().account(playerID) then
        add({ type = "heading", text = "Upload a race" })
        add({ type = "text", text = "Link your account first.", color = "muted" })
        add({ type = "buttons", items = { { id = "home", label = "Back" } } })
    elseif S().values.uploads == false then
        add({ type = "heading", text = "Upload a race" })
        add({ type = "text", text = "Uploads are off on this server.", color = "muted" })
        add({ type = "buttons", items = { { id = "home", label = "Back" } } })
    elseif not u or u.step == "pick" then
        pickBlocks(u or { loading = true, races = {}, offset = 0 }, add)
    elseif u.step == "form" then
        formBlocks(u, add)
    else
        doneBlocks(u, add)
    end
    return blocks
end

---------------------------------------------------------------------------------------------------
-- steps

--- the races of the current map, by name
local function loadRaces(playerID)
    local s = stateOf(playerID)
    local u = { step = "pick", loading = true, races = {}, offset = 0, raceId = s.upload and s.upload.raceId }
    s.upload = u
    BJL.BJ.call("races.list", {}, function(ok, result)
        if s.upload ~= u then return end
        u.loading = false
        if not ok then
            u.error = "BeamJoy didn't list the races (" .. tostring(type(result) == "table" and result.message or "?") .. ")."
            return refresh(playerID)
        end
        for _, r in ipairs(U.list(result.races)) do
            if type(r) == "table" and tonumber(r.id) then
                u.races[#u.races + 1] = { id = tonumber(r.id), name = tostring(r.name or ("Race " .. r.id)),
                    loopable = r.loopable == true, gates = tonumber(r.gates) or 0 }
            end
        end
        table.sort(u.races, function(a, b) return a.name:lower() < b.name:lower() end)
        -- the list starts at the race picked before, if it's still there
        for i, r in ipairs(u.races) do
            if r.id == u.raceId then u.offset = math.floor((i - 1) / Up.PAGE) * Up.PAGE end
        end
        refresh(playerID)
    end)
    refresh(playerID)
end

--- the site's answer for this race, asked as the player (canEdit : theirs, or they moderate)
local function checkListed(playerID, u)
    local course = C().course(C().map, u.race.id)
    local account = P().account(playerID)
    if not course or not account then return end
    BJL.web.json("POST", "/api/game/routes/match", course, account.token, function(status, data)
        if stateOf(playerID).upload ~= u then return end
        if status == 200 and type(data) == "table" and type(data.route) == "table" then
            u.listed = { slug = data.route.slug, title = data.route.title, url = data.route.url,
                canEdit = data.route.canEdit == true or data.route.mine == true }
            refresh(playerID)
        end
    end)
end

local function openForm(playerID, raceId)
    local s = stateOf(playerID)
    local prev = s.upload
    local race = prev and raceOf(prev, raceId)
    if not race then return loadRaces(playerID) end
    local same = prev.race and prev.race.id == race.id and prev.images ~= nil
    local u = {
        step = "form",
        races = prev.races,
        offset = prev.offset,
        raceId = race.id,
        race = race,
        values = same and prev.values or {
            title = race.name, description = "", surface = "asphalt", corners = "", tags = "", videoUrl = "",
            mapName = C().mapLabel ~= "" and C().mapLabel or C().map, mapDownloadUrl = "",
        },
        images = same and prev.images or 0,
        aerial = same and prev.aerial or false,
        errors = {},
    }
    s.upload = u
    -- a new race : the game drops the pictures it kept for the last one
    if not same then P().toClient(playerID, "BJLMediaReset", { raceId = race.id }) end
    checkListed(playerID, u)
    refresh(playerID)
end

--- the page's fields as the player set them, kept for the next time the form is drawn
local function keep(u, values)
    if type(values) ~= "table" or not u.values then return end
    for id, max in pairs(Up.FIELDS) do
        local v = values[id]
        if type(v) == "string" then u.values[id] = v:sub(1, max) end
    end
end

local function trim(s)
    return (tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", ""))
end

local function capture(playerID, u, kind)
    if u.capturing or u.uploading then return end
    if kind == "screenshot" and u.images >= Up.MAX_IMAGES then return end
    u.capturing, u.progress, u.mediaError, u.notice = kind, nil, nil, nil
    P().toClient(playerID, "BJLCapture", { kind = kind, raceId = u.race.id })
    refresh(playerID)
end

local function send(playerID, u, kind)
    if u.capturing or u.uploading then return end
    local v = u.values
    local corners = trim(v.corners)
    if corners ~= "" and not corners:match("^%d+$") then
        u.errors = { form = "Corners : a number, or empty to have them counted." }
        return refresh(playerID)
    end
    u.errors, u.mediaError, u.notice = {}, nil, nil
    u.uploading = kind
    P().toClient(playerID, "BJLUpload", {
        kind = kind,
        raceId = u.race.id,
        slug = kind == "aerial" and u.listed and u.listed.slug or nil,
        form = {
            title = trim(v.title),
            description = trim(v.description),
            surface = v.surface,
            tags = trim(v.tags),
            videoUrl = trim(v.videoUrl),
            cornersOverride = corners ~= "" and tonumber(corners) or nil,
            mapName = not vanilla() and trim(v.mapName) or nil,
            mapDownloadUrl = not vanilla() and trim(v.mapDownloadUrl) or nil,
        },
    })
    refresh(playerID)
end

local function openUrl(playerID, url)
    if type(url) == "string" and url:match("^https?://") then P().toClient(playerID, "BJLOpenUrl", { url = url }) end
end

--- the Upload view's buttons ; false when the action isn't one of them
function Up.action(playerID, action, values)
    local s = stateOf(playerID)
    local u = s.upload
    if action == "upload" or action == "races" then
        if u and (u.capturing or u.uploading) then return true end
        loadRaces(playerID)
        return true
    end
    if not u or not P().account(playerID) or S().values.uploads == false then return false end
    if u.step == "pick" then
        if action == "pick" then
            local raceId = type(values) == "table" and tonumber(values.race)
            if raceId then openForm(playerID, raceId) end
        elseif action == "prev" then
            u.offset = math.max(0, u.offset - Up.PAGE)
            refresh(playerID)
        elseif action == "more" then
            if u.offset + Up.PAGE < #u.races then u.offset = u.offset + Up.PAGE end
            refresh(playerID)
        else
            return false
        end
        return true
    end
    if u.step == "form" then
        keep(u, values)
        if action == "shot" then
            capture(playerID, u, "screenshot")
        elseif action == "aerial" then
            capture(playerID, u, "aerial")
        elseif action == "unshot" or action == "unaerial" then
            if u.capturing or u.uploading then return true end
            P().toClient(playerID, "BJLMediaRemove", { raceId = u.race.id, what = action == "unshot" and "screenshot" or "aerial" })
        elseif action == "send" then
            send(playerID, u, "route")
        elseif action == "reaerial" then
            if u.listed and u.listed.canEdit and u.aerial then send(playerID, u, "aerial") end
        elseif action == "listed" then
            openUrl(playerID, u.listed and u.listed.url)
        else
            return false
        end
        return true
    end
    if action == "opendone" then
        openUrl(playerID, u.done and u.done.url)
        return true
    end
    return false
end

--- the player leaves the Upload view (Back) : a capture or an upload still running carries on
function Up.leave(playerID)
    local u = stateOf(playerID).upload
    if u and u.step == "done" then stateOf(playerID).upload = nil end
end

---------------------------------------------------------------------------------------------------
-- the game's reports

local function decode(data)
    return type(data) == "string" and U.decode(U.unescapeWire(data)) or nil
end

--- { raceId, images, aerial, progress?, error?, done? } : the pictures the game keeps for the race
function BJL_onMedia(playerID, data)
    local msg = decode(data)
    local s = BJL.page.state[playerID]
    local u = s and s.upload
    if not msg or not u or u.step ~= "form" or tonumber(msg.raceId) ~= u.race.id then return end
    u.images = math.max(0, math.min(Up.MAX_IMAGES, math.floor(tonumber(msg.images) or 0)))
    u.aerial = msg.aerial == true
    u.progress = type(msg.progress) == "string" and msg.progress:sub(1, 12) or nil
    if msg.done == true or msg.error then u.capturing, u.progress = nil, nil end
    u.mediaError = type(msg.error) == "string" and msg.error:sub(1, 200) or nil
    refresh(playerID)
end

--- { kind, raceId, ok, slug?, url?, errors?, error? } : how the game's upload went
function BJL_onUploadResult(playerID, data)
    local msg = decode(data)
    local s = BJL.page.state[playerID]
    local u = s and s.upload
    if not msg or not u or u.step ~= "form" or tonumber(msg.raceId) ~= u.race.id then return end
    local kind = u.uploading
    u.uploading = nil
    if msg.ok == true and kind == "route" then
        C().forgetRoutes(C().map)
        u.step = "done"
        u.done = { title = trim(u.values.title) ~= "" and trim(u.values.title) or u.race.name,
            url = type(msg.url) == "string" and msg.url or nil }
        BJL.BJ.call("hud.message", { playerId = playerID, color = "good", durationS = 6,
            text = "BeamJoy Live : " .. u.done.title .. " is on the site." })
    elseif msg.ok == true then
        u.notice = "The aerial is on the site."
    else
        u.errors = {}
        if type(msg.errors) == "table" then
            for k, v in pairs(msg.errors) do
                if type(k) == "string" and type(v) == "string" then u.errors[k] = v:sub(1, 200) end
            end
        end
        if next(u.errors) == nil then
            u.errors.form = type(msg.error) == "string" and msg.error:sub(1, 200) or "The upload didn't go through."
        end
    end
    refresh(playerID)
end

function Up.register()
    MP.RegisterEvent("BJLMedia", "BJL_onMedia")
    MP.RegisterEvent("BJLUploadResult", "BJL_onUploadResult")
end

BJL.upload = Up
return Up
