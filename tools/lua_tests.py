"""
Tests for the mod's Lua, run outside the game with fakes for the game's and BeamMP's APIs.
Needs Python 3 and lupa (pip install lupa), which bundles LuaJIT (the game's VM) and Lua 5.4
(close to the BeamMP server's).

The server plugin talks to BeamJoy through BeamJoy's own API helper (BeamJoyAPI.lua, shipped with
BeamJoy-Revived, GPL : not copied here). These tests load the real one from a BeamJoy-Revived
checkout and play BeamJoy's side of the protocol, and the site's :

    BJ_REPO=../BeamJoy-Revived python3 tools/lua_tests.py
    BJ_REPO=... BJL_SITE=http://localhost:3000 python3 tools/lua_tests.py             # + the web relay, with curl
    BJ_REPO=... BJL_SITE=... BJL_TOKEN=bjl_... python3 tools/lua_tests.py             # + plugin laps on a real site
"""
import base64
import json
import math
import os
import random
import shutil
import sys
import time

from lupa import luajit21, lua54

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "Client/lua/ge/extensions/beamjoyLive")
PLUGIN = os.path.join(ROOT, "Server/BeamJoyLive")
failures = 0


def check(name, cond, detail=""):
    global failures
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        failures += 1


def load_ext(rt, name):
    src = open(os.path.join(EXT, name + ".lua"), encoding="utf-8").read()
    return rt.execute(src)


def lua_to_py(v):
    if hasattr(v, "items"):
        d = dict(v.items())
        if d and all(isinstance(k, int) for k in d):
            return [lua_to_py(d[k]) for k in sorted(d)]
        return {str(k): lua_to_py(x) for k, x in d.items()}
    return v


def py_to_lua(rt, v):
    if isinstance(v, dict):
        return rt.table_from({k: py_to_lua(rt, x) for k, x in v.items()})
    if isinstance(v, list):
        return rt.table_from([py_to_lua(rt, x) for x in v])
    return v


def unescape(s):
    return s.replace("~z", "Z").replace("~t", "~")


def escape(s):
    return s.replace("~", "~t").replace("Z", "~z")


def find_bj_repo():
    for path in [os.environ.get("BJ_REPO"), os.path.join(ROOT, "..", "BeamJoy-Revived"), os.path.join(ROOT, "..", "beamjoy-revived")]:
        if path and os.path.exists(os.path.join(path, "BeamJoyServer/api/BeamJoyAPI.lua")):
            return path
    return None


def syntax():
    for base, dirs, files in os.walk(ROOT):
        # this repo's own Lua : not node_modules, temp folders, or a BeamJoy checkout (.beamjoy in CI)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
        for f in files:
            if not f.endswith(".lua"):
                continue
            path = os.path.join(base, f)
            rt = lua54.LuaRuntime() if "/Server/" in path else luajit21.LuaRuntime()
            err = rt.eval("function(s, n) local f, e = load(s, n) return e end")(open(path, encoding="utf-8").read(), "@" + f)
            check("syntax " + os.path.relpath(path, ROOT), err is None, err)


# --- the game's side -----------------------------------------------------------------------------

def client_laps():
    rt = luajit21.LuaRuntime(unpack_returned_tuples=True)
    rt.execute("""
        sent = {}
        beamjoyLive_main = {
            config = { siteUrl = "https://site", leaderboards = true },
            account = { token = "bjl_x" },
            toServer = function(event, payload) table.insert(sent, { event = event, payload = payload }) end,
        }
        be = { getPlayerVehicle = function() return { getJBeamFilename = function() return "etk800" end } end }
    """)
    m = load_ext(rt, "laps")
    m.onFreeroamResult(7, rt.eval("{ timeMs = 65432 }"))
    last = rt.eval("sent[1]")
    check("laps: a freeroam run goes to the plugin", last is not None and last.event == "BJLFreeroamLap" and
          last.payload.raceId == 7 and last.payload.timeMs == 65432 and last.payload.model == "etk800")
    rt.execute("beamjoyLive_main.account = nil")
    m.onFreeroamResult(7, rt.eval("{ timeMs = 65432 }"))
    check("laps: not linked, nothing sent", rt.eval("#sent") == 1)


def main_ext():
    rt = luajit21.LuaRuntime(unpack_returned_tuples=True)
    rt.globals().json_encode = lambda t: json.dumps(lua_to_py(t))
    rt.globals().json_decode = lambda s: py_to_lua(rt, json.loads(s))
    rt.execute("""
        ui, toServer, unloaded, written = {}, {}, {}, {}
        guihooks = { trigger = function(_, data) table.insert(ui, data) end }
        jsonEncode, jsonDecode = json_encode, json_decode
        jsonWriteFile = function(path, data) written[path] = data end
        FS = { removeFile = function(_, path) written[path] = false end }
        handlers = {}
        AddEventHandler = function(e, fn) handlers[e] = fn end
        TriggerServerEvent = function(e, data) table.insert(toServer, { event = e, size = #data, data = data }) end
        getCurrentLevelIdentifier = function() return "italy" end
        extensions = { unload = function(name) table.insert(unloaded, name) end }
        local race = { id = 5, name = "R", gates = { { pos = { x = 1, y = 2, z = 3 } } }, propTotal = 12, propsRev = "r1" }
        propsCallback = nil
        beamjoy_races = {
            data = { race, { id = 6, name = "Old", gates = {}, props = { {}, {}, {} } } },
            getProps = function(id, onLoaded)
                if id == 5 then propsCallback = onLoaded return nil end
                return {}
            end,
        }
        beamjoy_vehicles = { getModelLabel = function(m) return m == "etk800" and "ETK 800-Series" or "?" end }
        beamjoyLive_laps = { attach = function() end }
        captures = {}
        beamjoyLive_capture = {
            screenshot = function(id) table.insert(captures, { "screenshot", id }) end,
            aerial = function(id) table.insert(captures, { "aerial", id }) end,
            roadMap = function() return { v = 1, nodes = { { 0, 0, 0, 3 }, { 10, 0, 0, 3 } }, edges = { { 0, 1 } } } end,
        }
        windowCalls = {}
        beamjoy_communications_ui = {
            windowStates = { main = true },
            closeWindow = function(w) table.insert(windowCalls, "close " .. w) end,
            requestOpenWindow = function(w) table.insert(windowCalls, "open " .. w) end,
        }
        be = { getPlayerVehicle = function() return { getJBeamFilename = function() return "etk800" end } end,
               getObjectByID = function() return { getJBeamFilename = function() return "etk800" end } end }
    """)
    m = load_ext(rt, "main")
    m.onBJClientReady()
    from_server = lambda event, payload: rt.eval(f"handlers[{json.dumps(event)}]")(escape(json.dumps(payload)))
    sent = lambda: [(e.event, json.loads(unescape(e.data)) if e.event != "BJLHello" else None) for e in rt.eval("toServer").values()]

    # the page's Upload form : the race goes to the UI module with its props
    rt.execute("ui = {}")
    from_server("BJLUpload", {"kind": "route", "raceId": 5, "form": {"title": "My race"}})
    check("main: an upload waits for the race's props", rt.eval("#ui") == 0)
    rt.execute("propsCallback({ { model = 'cone' }, { model = 'cone' } })")
    start = rt.eval("ui[1] and ui[1].event == 'BJLUploadStart' and ui[1].payload")
    check("main: the upload goes to the UI module with the race and its props", start and len(start.race.props) == 2 and
          start.form.title == "My race" and start.level == "italy", start)
    check("main: the cache's race isn't changed", rt.eval("beamjoy_races.data[1].props") is None)
    rt.execute("toServer = {}")
    from_server("BJLUpload", {"kind": "route", "raceId": 99, "form": {}})
    gone = dict(sent()).get("BJLUploadResult")
    check("main: a race that's gone fails the upload", gone and gone["ok"] is False and gone["raceId"] == 99, sent())
    from_server("BJLCapture", {"kind": "aerial", "raceId": 5})
    from_server("BJLCapture", {"kind": "screenshot", "raceId": 5})
    check("main: the page's capture buttons take the pictures",
          [list(c.values()) for c in rt.eval("captures").values()] == [["aerial", 5], ["screenshot", 5]])
    rt.execute("ui = {}")
    from_server("BJLMediaRemove", {"raceId": 5, "what": "aerial"})
    check("main: removing a picture goes to the UI module", rt.eval("ui[1] and ui[1].event") == "BJLMediaRemove")
    rt.execute("toServer = {}")
    m.dispatch("media", rt.table(rt.table_from({"raceId": 5, "images": 2, "aerial": True, "done": True})))
    check("main: the UI module's pictures are reported to the plugin", dict(sent()).get("BJLMedia", {}).get("images") == 2, sent())
    restore = m.hideMenus()
    restore()
    check("main: BeamJoy's main window closes for a picture and comes back on the page",
          list(rt.eval("windowCalls").values()) == ["close main", "open main"] and
          any(getattr(d, "payload", None) is None and d == "p:BeamJoyLive/live" for d in rt.eval("ui").values()),
          list(rt.eval("windowCalls").values()))
    rt.execute("toServer = {}")
    from_server("BJLConfig", {"siteUrl": "https://site.example/", "leaderboards": True, "liveSessions": True})
    got = dict(sent())
    check("main: the config is taken, slash trimmed", m.config.siteUrl == "https://site.example")
    check("main: the plugin hears which account (none) and the car's name",
          got.get("BJLAccount") == [] or got.get("BJLAccount") == {}, got)
    check("main: car name sent", got.get("BJLVehicle") == {"model": "etk800", "label": "ETK 800-Series"}, got)
    rt.execute("toServer = {}")
    from_server("BJLAccountSet", {"token": "bjl_from_page", "user": {"name": "Pat", "slug": "pat"}})
    check("main: an account set by the BeamJoy page is kept", m.account.token == "bjl_from_page" and
          rt.eval("written['settings/beamjoyLive/account.json'].token") == "bjl_from_page")
    check("main: and the plugin told", dict(sent()).get("BJLAccount", {}).get("token") == "bjl_from_page", sent())
    # the site has no road map of this level : it goes through the relay, answered in Lua
    rt.execute("toServer = {}")
    from_server("BJLRoads", {"level": "italy"})
    head = dict(sent()).get("BJLHttp")
    check("main: the road map is posted through the relay, with the token", head and head["path"] == "/api/game/levels/italy/roads" and
          head["token"] == "bjl_from_page", sent())
    rt.execute("ui = {}")
    from_server("BJLHttpResult", {"id": head["id"], "status": 200, "parts": 0})
    check("main: its answer stays in Lua", rt.eval("#ui") == 0)
    rt.execute("toServer = {}")
    from_server("BJLRoads", {"level": "utah"})
    check("main: not for another level", rt.eval("#toServer") == 0)
    from_server("BJLAccountSet", {"clear": True})
    check("main: unlinked from the page", m.account is None)

    # pacing : a big request leaves a burst at a time
    rt.execute("toServer = {}")
    m.http(1, "POST", "/api/x", "y" * 200000, "application/json")
    first = rt.eval("#toServer")
    sent_bytes = rt.eval("function() local n = 0 for _, e in ipairs(toServer) do n = n + e.size end return n end")
    check("main: a big request isn't sent all at once", 0 < first < 10 and sent_bytes() <= m.BURST + 13000, (first, sent_bytes()))
    for _ in range(20):
        m.onUpdate(0.1)
    check("main: then drains at the budget", rt.eval("#toServer") == 18 and m.relayBacklog() == 0, rt.eval("#toServer"))
    rt.execute("toServer = {}")
    m.http(2, "GET", "/api/y", "", "")
    check("main: a small request goes straight out", rt.eval("#toServer") == 1)

    m.onServerLeave()
    unloaded = list(rt.eval("unloaded").values())
    check("main: leaving unloads every extension of ours", sorted(unloaded) == sorted(["beamjoyLive_live", "beamjoyLive_laps", "beamjoyLive_capture", "beamjoyLive_main"]), unloaded)


def capture():
    rt = luajit21.LuaRuntime(unpack_returned_tuples=True)
    rt.execute("""
        beamjoyLive_main = { log = function() end, level = function() return "test_level" end,
            send = function(e, p) last = { event = e, payload = p } end }
        package.preload["mime"] = function() error("no mime here") end
        map = { getMap = function() return { nodes = {
            a = { pos = { x = 1.04, y = 2, z = 3 }, radius = 4.56, links = { b = {}, c = {} } },
            b = { pos = { x = 10, y = 2, z = 3 }, radius = 3, links = { a = {} } },
            c = { pos = { x = 1, y = 20, z = 3 }, radius = 2, links = { a = {}, missing = {} } },
        } } end }
    """)
    m = load_ext(rt, "capture")
    for n in [0, 1, 2, 3, 4, 5, 100, 1000]:
        data = bytes(random.getrandbits(8) for _ in range(n))
        got = m.base64(data)
        check(f"base64 {n} bytes", got == base64.b64encode(data).decode(), got[:20])
    rm = m.roadMap()
    nodes = [list(n.values()) for n in rm.nodes.values()]
    edges = sorted(tuple(e.values()) for e in rm.edges.values())
    check("roads: three nodes", len(nodes) == 3, nodes)
    check("roads: rounded", [1.0, 2.0, 3.0, 4.6] in [[round(v, 3) for v in n] for n in nodes], nodes)
    check("roads: each link once, unknown nodes dropped", len(edges) == 2, edges)


def client_live():
    rt = luajit21.LuaRuntime(unpack_returned_tuples=True)
    rt.execute("""
        sent = {}
        beamjoyLive_main = { selfName = function() return "Me" end, config = { liveSessions = true }, reporter = true,
            level = function() return "italy" end, levelTitle = function() return "Italy" end,
            toServer = function(e, p) table.insert(sent, { event = e, payload = p }) end, log = print }
        local function v3(x, y, z) return { x = x, y = y, z = z, length = function(s) return math.sqrt(s.x*s.x + s.y*s.y + s.z*s.z) end } end
        local objects = {
            [11] = { getPosition = function() return v3(10.04, 20, 30) end, getVelocity = function() return v3(3, 4, 0) end, getDirectionVector = function() return v3(1, 0, 0) end },
            [12] = { getPosition = function() return v3(-5, 0, 1) end, getVelocity = function() return v3(0, 0, 0) end, getDirectionVector = function() return v3(0, -1, 0) end },
        }
        be = { getObjectByID = function(_, id) return objects[id] end }
        MPVehicleGE = {
            getVehicles = function() return {
                { ownerName = "Me", gameVehicleID = 11, jbeam = "etk800" },
                { ownerName = "Bob", gameVehicleID = 12, jbeam = "pessima" },
                { ownerName = "Bob", gameVehicleID = 13, jbeam = "pigeon", isDeleted = true },
            } end,
            getGameVehicleID = function(s) return s == "1-0" and 11 or nil end,
            getPlayers = function() return { { name = "Me" }, { name = "Bob" }, { name = "Watcher" } } end,
        }
        beamjoy_players = { players = { Me = { playerID = 1, currentVehicle = 0 }, Watcher = { playerID = 3 } } }
    """)
    m = load_ext(rt, "live")
    snap = {p.name: p for p in m.snapshot().values()}
    check("live: everyone listed", sorted(snap) == ["Bob", "Me", "Watcher"], sorted(snap))
    me = snap["Me"]
    check("live: own car, speed, heading, rounded", me.vehicle == "etk800" and abs(me.speed - 5) < 1e-9 and me.heading == 90 and
          list(me.pos.values())[0] == 10.0, (me.vehicle, me.speed, me.heading))
    bob = snap["Bob"]
    check("live: deleted vehicles skipped", bob.vehicle == "pessima" and bob.heading == 180, (bob.vehicle, bob.heading))
    check("live: no vehicle is spectating", snap["Watcher"].spectating and snap["Watcher"].pos is None)
    m.onUpdate()
    check("live: the reporter sends the plugin its snapshot", rt.eval("sent[1] and sent[1].event") == "BJLLive" and
          rt.eval("sent[1].payload.level") == "italy")


def aerial():
    rt = luajit21.LuaRuntime(unpack_returned_tuples=True)
    rt.execute("beamjoyLive_main = { log = function() end }")
    m = load_ext(rt, "capture")

    def plan(w, h, ceiling):
        p = m.planAerial(rt.table_from({"minX": 0, "maxX": w, "minY": 0, "maxY": h}), ceiling)
        centers = [tuple(c.values()) for c in p.centers.values()]
        return p, centers

    def covers(p, centers, aspect):
        area = list(p.area.values())
        hw, hh = p.halfHeight * aspect, p.halfHeight
        for i in range(51):
            for j in range(51):
                x = area[0] + (area[2] - area[0]) * i / 50
                y = area[1] + (area[3] - area[1]) * j / 50
                if not any(abs(x - cx) <= hw + 1e-6 and abs(y - cy) <= hh + 1e-6 for cx, cy in centers):
                    return False
        return True

    p, c = plan(300, 200, 900)
    check("aerial: a small race is one shot", len(c) == 1 and p.altitude <= 900, (len(c), p.altitude))
    p, c = plan(4000, 3000, 900)
    check("aerial: a big race stays under the ceiling", p.altitude <= 900 + 1e-6 and len(c) > 1, (len(c), p.altitude))
    check("aerial: shots cover the area on 4:3", covers(p, c, 4 / 3))
    check("aerial: and on 16:9", covers(p, c, 16 / 9))
    p, c = plan(30000, 30000, 600)
    check("aerial: a huge race is capped in shots, from higher up", len(c) <= 36 and p.altitude > 600 and covers(p, c, 4 / 3), (len(c), p.altitude))
    check("aerial: ceiling from a short view distance", abs(m.ceilingFor(1000, 60) - 1000 * 0.8 / (1 + math.tan(math.pi / 6) ** 2 * (1 + (16 / 9) ** 2)) ** 0.5) < 0.01, m.ceilingFor(1000, 60))
    check("aerial: ceiling capped for detail", m.ceilingFor(20000, 60) == 900)


# --- the server plugin, with BeamJoy's API helper ------------------------------------------------

class Plugin:
    """The server plugin in a Lua 5.4 state, BeamJoy's API helper loaded from a BeamJoy-Revived
    checkout, BeamJoy's side of the API played here. `site(method, path, body, token)` answers the
    plugin's site requests (or None : real curl)."""

    def __init__(self, bj_repo, name, legacy_config=None, races=None, site=None, build=2488, map_name="testmap"):
        self.tmp = os.path.join(ROOT, "tools", ".tmp-" + name)
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.server = os.path.join(self.tmp, "server")
        self.data = os.path.join(self.tmp, "plugin")
        os.makedirs(os.path.join(self.server, "BeamJoyServer/api"))
        os.makedirs(os.path.join(self.server, "BeamJoyData/db/activities"))
        os.makedirs(self.data)
        if bj_repo:
            shutil.copy(os.path.join(bj_repo, "BeamJoyServer/api/BeamJoyAPI.lua"), os.path.join(self.server, "BeamJoyServer/api/"))
        if legacy_config is not None:
            json.dump(legacy_config, open(os.path.join(self.data, "config.json"), "w"))
        for map_, list_ in (races or {}).items():
            json.dump(list_, open(os.path.join(self.server, "BeamJoyData/db/activities", f"{map_}_races.json"), "w"))
        self.map = map_name
        self.races = races
        self.build = build
        self.site = site
        self.requests = []      # what the plugin asked the site
        self.calls = []         # what the plugin asked BeamJoy : (method, params)
        self.config_tab = None
        self.config_values = {}
        self.sessions = []
        self.online = []
        self.to_client = []     # (playerID, event, payload)
        rt = self.rt = lua54.LuaRuntime(unpack_returned_tuples=True)
        g = rt.globals()
        g.json_encode = lambda t: json.dumps(lua_to_py(t))
        g.json_decode = lambda s: py_to_lua(rt, json.loads(s))
        g.py_global_event = self._global_event
        g.py_client_event = lambda pid, e, d: self.to_client.append((pid, e, json.loads(unescape(d)) if e.startswith("BJL") else d))
        rt.execute(f"""
            clock = 1000000
            os.time = function() return clock end
            events, connected = {{}}, {{}}
            MP = {{
                Settings = {{ Name = 1 }},
                Get = function() return "^lMy ^4Server" end,
                RegisterEvent = function(e, fn) events[e] = events[e] or {{}} ; table.insert(events[e], fn) end,
                CreateEventTimer = function() end,
                TriggerGlobalEvent = function(e, data) py_global_event(e, data) end,
                TriggerClientEvent = function(pid, e, data) py_client_event(pid, e, data) return true end,
                IsPlayerConnected = function(pid) return connected[pid] == true end,
                GetPlayerName = function(pid) return connected[pid] and ("P" .. pid) or "" end,
            }}
            Util = {{ JsonEncode = json_encode, JsonDecode = json_decode }}
            FS = {{ CreateDirectory = function() end }}
            BJL_PATHS = {{ data = {json.dumps(self.data + "/")}, server = {json.dumps(self.server + "/")} }}
            function fire(e, ...)
                for _, fn in ipairs(events[e] or {{}}) do _G[fn](...) end
            end
        """)
        if site is not None:
            rt.globals().py_site = self._site
        rt.execute(f"dofile({json.dumps(os.path.join(PLUGIN, 'main.lua'))})")
        if site is not None:
            # the site, answered here : requests wait for the next poll, like curl's
            rt.execute("""
                siteQueue = {}
                BJL.web.request = function(req, cb) table.insert(siteQueue, { req = req, cb = cb }) end
                function flushSite()
                    for _ = 1, 50 do
                        if #siteQueue == 0 then return end
                        local q = siteQueue
                        siteQueue = {}
                        for _, r in ipairs(q) do
                            local status, body = py_site(r.req.method, r.req.path, r.req.body or "", r.req.token or "")
                            r.cb(status, body)
                        end
                    end
                end
            """)
        rt.execute("onInit()")

    # BeamJoy's side
    def _global_event(self, event, data):
        if event != "BJAPI_Request":
            return
        req = json.loads(data)
        method, params = req["method"], req.get("params") or {}
        self.calls.append((method, params))
        result = self._answer(method, params)
        self.fire("BJAPI_Response", json.dumps({"v": 1, "id": req["id"], "to": req["from"], "ok": True, "result": result}))

    def _defaults(self):
        values = {}
        for section in (self.config_tab or {}).get("sections", []):
            for o in section.get("options", []):
                if o.get("type") != "button":
                    values[o["id"]] = o.get("default", "" if o.get("type") == "text" else None)
        values.update(self.config_values)
        return values

    def _answer(self, method, params):
        if method == "server.info":
            return {"api": 1, "instance": "i1", "beamjoy": {"version": "2.0.1", "build": self.build},
                    "map": {"name": self.map, "label": "Test Map"}, "players": 2, "methods": [], "events": []}
        if method == "config.register":
            self.config_tab = params
            return {"values": self._defaults()}
        if method == "config.get":
            return {"values": self._defaults()}
        if method == "config.set":
            known = set(self._defaults())
            changed = [k for k, v in params["values"].items() if k in known and self.config_values.get(k) != v]
            self.config_values.update({k: v for k, v in params["values"].items() if k in known})
            if changed:
                self.emit("ConfigChanged", {"plugin": "BeamJoyLive", "values": {}, "changed": changed, "by": "plugin:BeamJoyLive"})
            return {"values": self._defaults(), "changed": changed}
        if method == "races.sessions":
            return {"sessions": self.sessions}
        if method == "players.online":
            return {"players": self.online}
        if method == "maps.list":
            return {"maps": [{"name": self.map, "label": "Test Map"}]}
        if method == "races.list":
            return {"map": self.map, "races": [{"id": r["id"], "name": r["name"], "loopable": r["loopable"], "gates": len(r["gates"])}
                                               for r in (self.races or {}).get(self.map, [])]}
        return {}

    def fire(self, event, *args):
        self.rt.globals().fire(event, *args)

    def emit(self, event, data):
        self.fire("BJAPI_" + event, json.dumps({"v": 1, "event": event, "instance": "i1", "data": data}))

    def save_config(self, **values):
        """staff saving the config tab"""
        self.config_values.update(values)
        self.emit("ConfigChanged", {"plugin": "BeamJoyLive", "values": {}, "changed": list(values), "by": "Staff"})

    # the site
    def _site(self, method, path, body, token):
        data = json.loads(body) if body else None
        self.requests.append((method, path, data, token or None))
        status, answer = self.site(method, path, data, token or None)
        return status, json.dumps(answer)

    def flush(self):
        if self.site is not None:
            self.rt.execute("flushSite()")

    def connect(self, pid, token=None, user=None):
        self.rt.execute(f"connected[{pid}] = true")
        self.fire("BJLHello", pid, "")
        payload = {"token": token, "user": user} if token else {}
        self.fire("BJLAccount", pid, escape(json.dumps(payload)))

    def tick(self, seconds=0):
        self.rt.execute(f"clock = clock + {seconds}")
        self.fire("BJLPoll")
        self.flush()

    def calls_of(self, method):
        return [p for m, p in self.calls if m == method]

    def requests_to(self, path, method="POST"):
        return [r for r in self.requests if r[1] == path and r[0] == method]

    def last_lap(self, pid):
        """the newest lap on a player's BeamJoy Live page"""
        return lua_to_py(self.rt.eval(f"BJL.page.state[{pid}] and BJL.page.state[{pid}].laps[1]")) or {}

    def page_of(self, pid):
        """the blocks a player's BeamJoy Live page shows now"""
        page = [c for c in self.calls_of("pages.update") if c.get("players") == [pid]]
        return page[-1]["blocks"] if page else []

    def act(self, pid, action, values=None):
        """a click on a player's BeamJoy Live page"""
        self.emit("PageAction", {"plugin": "BeamJoyLive", "page": "live", "action": action, "values": values or {},
                                 "by": {"id": pid, "name": f"P{pid}"}})
        self.flush()

    def client_events(self, pid, event):
        return [p for (i, e, p) in self.to_client if i == pid and e == event]

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


CIRCUIT_GATES = [{"pos": {"x": 0, "y": 0, "z": 0}}, {"pos": {"x": 100, "y": 0, "z": 0}}, {"pos": {"x": 100, "y": 50, "z": 0}}]
TEST_RACES = {"testmap": [
    {"id": 7, "name": "Loop", "loopable": True, "gates": CIRCUIT_GATES, "defaults": {}},
    {"id": 8, "name": "Sprint", "loopable": False, "gates": CIRCUIT_GATES[:2], "defaults": {}},
    {"id": 9, "name": "Kept off", "loopable": False, "gates": CIRCUIT_GATES[:2], "defaults": {"plugins": {"BeamJoyLive": {"post": False}}}},
    {"id": 10, "name": "Unlisted", "loopable": True, "gates": CIRCUIT_GATES[1:], "defaults": {}},
]}


def fake_site(method, path, data, token):
    if path == "/api/game/routes/match":
        slug = {3: "loop", 2: "sprint"}.get(len(data["gates"])) if data["gates"][0] == [0, 0, 0] else None
        return 200, {"route": {"slug": slug, "title": slug.title(), "url": f"https://site.example/routes/{slug}", "sectors": 3,
                               "canEdit": token == "bjl_tok1"} if slug else None}
    if path == "/api/game/laps":
        return 200, {"isPB": True, "isRecord": data["lapMs"] < 90000, "bestLapMs": data["lapMs"], "theoreticalMs": None,
                     "rank": 1, "drivers": 4, "start": data["start"]}
    if path == "/api/game/laps/withdraw":
        return 200, {"withdrawn": 1}
    if path == "/api/game/live":
        return 200, {"slug": "my-server", "url": "https://site.example/live/my-server"}
    if path == "/api/game/link":
        return 200, {"userCode": "Q3HG-52ND", "deviceCode": "dev123", "verifyUrl": "https://site.example/link?code=Q3HG-52ND",
                     "expiresIn": 600, "interval": 3}
    if path == "/api/game/link/poll":
        return 200, {"status": "linked", "token": "bjl_tok2", "user": {"name": "Two", "slug": "two"}}
    if path.startswith("/api/routes/") and "/leaderboard" in path:
        return 200, {"start": "flying", "boards": {"standing": 1, "flying": 2},
                     "entries": [{"rank": 1, "name": "One", "userSlug": "one", "bestLapMs": 89000}]}
    if path.startswith("/api/game/levels/"):
        return 200, {"level": path.rsplit("/", 1)[1], "roads": False}
    if path == "/api/game/me":
        if token == "bjl_revoked":
            return 401, {"error": "Link this game again."}
        return 200, {"ok": True, "user": {"name": "One renamed", "slug": "one"}} if token == "bjl_tok1" else {"ok": True}
    return 404, {"error": "Not found."}


def plugin(bj_repo):
    p = Plugin(bj_repo, "plugin", legacy_config={"SiteUrl": "https://site.example/", "LiveSessions": False, "ServerKey": "srv_legacy"},
               races=TEST_RACES, site=fake_site)
    try:
        plugin_tests(p)
        beamjoy_page_check(bj_repo, p.calls)
    finally:
        p.close()
    # BeamJoy without its API (before 2.0) : the plugin stays off
    q = Plugin(None, "noapi", site=fake_site)
    check("plugin: without BeamJoy's API it stays off", q.rt.eval("BJL.BJ") is None)
    q.close()
    # BeamJoy 2.0.1 (server build 2478) : no labels on the race HUD yet
    r = Plugin(bj_repo, "old", legacy_config={"SiteUrl": "https://site.example"}, races=TEST_RACES, site=fake_site, build=2478)
    try:
        r.connect(1, "bjl_tok1", {"name": "One", "slug": "one"})
        r.emit("RacerLap", lap_event("S9", 7, 1, 91000, racer={"id": 1, "name": "One", "vehicle": "etk800"}, phase=None))
        r.flush()
        fields = [f for c in r.calls_of("results.setFields") for f in c["fields"]]
        check("plugin: on BeamJoy 2.0.1, no race HUD labels (it would keep them on results)",
              fields and all("hud" not in f for f in fields), fields)
        check("plugin: on BeamJoy 2.0.1, racers are known by player ID", r.requests_to("/api/game/laps")[0][2]["run"] == "S9#1#p1")
    finally:
        r.close()


def beamjoy_page_check(bj_repo, calls):
    """Every page the plugin sent, through BeamJoy's own server-side checks (services/pluginPages.lua,
    pluginUi.lua, pluginOverlay.lua from the checkout) : nothing refused, no block or field dropped."""
    services = os.path.join(bj_repo, "BeamJoyServer/services")
    if not os.path.exists(os.path.join(services, "pluginPages.lua")):
        print("skip BeamJoy's page checks (no BeamJoyServer/services in BJ_REPO)")
        return
    rt = lua54.LuaRuntime(unpack_returned_tuples=True)
    rt.globals().py_json = lambda t: json.dumps(lua_to_py(t))
    rt.globals().json_decode = lambda s: py_to_lua(rt, json.loads(s))
    rt.execute("""
        function table.find(t, fn) for k, v in pairs(t) do if fn(v, k) then return v, k end end end
        function table.clone(t) local o = {} for k, v in pairs(t) do o[k] = v end return o end
        function table.assign(t, ...) for _, s in ipairs({ ... }) do for k, v in pairs(s) do t[k] = v end end return t end
        function table.length(t) local n = 0 for _ in pairs(t) do n = n + 1 end return n end
        function math.clamp(v, a, b) return math.max(a, math.min(b, v)) end
        local none = { forEach = function() end, any = function() return false end, find = function() end }
        services_players = { players = none }
        services_clockSync = { nowMs = function() return 0 end }
        communications_tx = { sendToPlayer = function() end, broadcast = function() end }
        communications_rx = { addHandler = function() end }
        utils_json = { stringifyRaw = py_json }
        LogWarn = print
    """)
    for name in ("pluginOverlay", "pluginUi", "pluginPages"):
        src = open(os.path.join(services, name + ".lua"), encoding="utf-8").read()
        rt.globals()["services_" + name] = rt.execute(src)
    pages = rt.globals().services_pluginPages
    problems, checked, seen = [], 0, {}
    for method, params in calls:
        if method not in ("pages.register", "pages.update"):
            continue
        params = dict(params)
        params.pop("players", None)  # connected players : BeamJoy's own bookkeeping, not checked here
        res = (pages.register if method == "pages.register" else pages.update)("BeamJoyLive", py_to_lua(rt, params))
        ok, why = (res[0], res[1]) if isinstance(res, tuple) else (res, None)
        checked += 1
        if not ok:
            problems.append((method, why))
            continue
        page = rt.eval("services_pluginPages.pages['BeamJoyLive/live']")
        blocks = params.get("blocks") or []
        out = lua_to_py(page.content.blocks) or []
        fields_in = [b["id"] for b in blocks if b.get("type") == "field"]
        fields_out = sorted(lua_to_py(page.content.fields) or {})
        if len(out) != len(blocks) or sorted(fields_in) != fields_out:
            problems.append((method, f"{len(blocks)} blocks -> {len(out)}, fields {fields_in} -> {fields_out}"))
        seen.setdefault(json.dumps(out, sort_keys=True), out)
    # BJL_PAGES=<file> : the pages as BeamJoy sends them to games, for tools/ui-harness
    if os.environ.get("BJL_PAGES"):
        json.dump(list(seen.values()), open(os.environ["BJL_PAGES"], "w"), indent=1, ensure_ascii=False)
        print(f"wrote {len(seen)} pages to {os.environ['BJL_PAGES']}")
    check(f"BeamJoy's page checks keep every block and field ({checked} pages)", checked > 10 and not problems, problems[:3])


def lap_event(session, race_id, lap, ms, racer=None, phase=1, sectors=None, options=None, phase_info=None, map_name="testmap"):
    racer = racer or {"id": 1, "racerKey": 1, "name": "One", "vehicle": "etk800"}
    d = {"sessionId": session, "raceId": race_id, "raceName": "Race " + str(race_id), "map": map_name, "racer": racer,
         "lap": lap, "lapMs": ms, "sectorsMs": sectors or [], "options": options or {}, "phaseCount": 1}
    if phase is not None:
        d["phaseIndex"] = phase
        d["phase"] = phase_info or {"index": phase, "name": "Race", "leaderboard": True}
    return d


def gate_event(session, race_id, lap, step, lap_ms=None, out_lap=False, racer=None):
    racer = racer or {"id": 1, "racerKey": 1, "name": "One"}
    d = {"sessionId": session, "raceId": race_id, "map": "testmap", "phaseIndex": 1, "racer": racer, "gate": step,
         "step": step, "lap": lap}
    if lap_ms is not None:
        d["lapMs"] = lap_ms
    if out_lap:
        d["outLap"] = True
    return d


def plugin_tests(p):
    # settings : config.json moved into BeamJoy's config tab
    check("plugin: a config tab in BeamJoy's config window", p.config_tab is not None and p.config_tab["title"] == "BeamJoy Live")
    check("plugin: config.json moved there", p.config_values.get("siteUrl") == "https://site.example/" and
          p.config_values.get("serverKey") == "srv_legacy" and os.path.exists(os.path.join(p.data, "config.json.old")) and
          not os.path.exists(os.path.join(p.data, "config.json")), p.config_values)
    check("plugin: the site address cleaned", p.rt.eval("BJL.settings.values.siteUrl") == "https://site.example")
    check("plugin: the BeamJoy Live page registered", any(c.get("id") == "live" for c in p.calls_of("pages.register")))
    opts = p.calls_of("raceOptions.register")
    check("plugin: a race option to keep a race's laps off the site",
          opts and opts[0]["sections"][0]["options"][0]["id"] == "post", opts)

    p.connect(1, "bjl_tok1", {"name": "One", "slug": "one"})
    p.connect(2)
    config = p.client_events(1, "BJLConfig")
    check("plugin: a game gets the config (no server key)", config and config[-1]["siteUrl"] == "https://site.example" and
          "serverKey" not in config[-1] and config[-1]["serverName"] == "My Server", config)
    p.fire("BJLVehicle", 1, escape(json.dumps({"model": "etk800", "label": "ETK 800-Series"})))

    # a circuit : lap 1 standing, lap 2 flying, from BeamJoy's race events
    p.emit("RacerGate", gate_event("S1", 7, 1, 1, 4200))
    p.emit("RacerLap", lap_event("S1", 7, 1, 91000.4, sectors=[30000, 31000, 30000]))
    p.flush()
    match = p.requests_to("/api/game/routes/match")
    check("plugin: the race's course from BeamJoy's race file", match and match[0][2]["gates"] == [[0, 0, 0], [100, 0, 0], [100, 50, 0]] and
          match[0][2]["level"] == "testmap" and match[0][2]["mapName"] == "Test Map", match)
    laps = p.requests_to("/api/game/laps")
    first = laps[0][2] if laps else {}
    check("plugin: the lap posted as the racer", laps and laps[0][3] == "bjl_tok1", laps)
    check("plugin: lap, sectors, car name, player name", first.get("lapMs") == 91000 and first.get("sectors") == [30000, 31000, 30000] and
          first.get("vehicle") == "ETK 800-Series" and first.get("playerName") == "P1" and first.get("route") == "loop", first)
    check("plugin: a circuit's first lap from the grid is standing", first.get("start") == "standing" and
          first.get("run") == "S1#1#k1" and first.get("runLap") == 1, first)
    huds = p.calls_of("hud.message")
    check("plugin: the racer sees the site's answer on BeamJoy's HUD", huds and huds[-1]["playerId"] == 1 and "P1 of 4" in huds[-1]["text"], huds)
    fields = p.calls_of("results.setFields")
    check("plugin: their site rank beside their name on the race HUD, and Site PB on their result",
          fields and fields[-1]["racerKey"] == 1 and {f["key"]: f.get("hud") for f in fields[-1]["fields"]} == {"rank": "only", "best": None}, fields)
    check("plugin: the BeamJoy Live page lists it", p.last_lap(1)["status"] == "posted")

    p.emit("RacerLap", lap_event("S1", 7, 2, 89500))
    p.flush()
    laps = p.requests_to("/api/game/laps")
    check("plugin: a circuit's later laps are flying ; the route asked once", laps[-1][2]["start"] == "flying" and
          laps[-1][2]["runLap"] == 2 and len(p.requests_to("/api/game/routes/match")) == 1)

    n = len(p.requests_to("/api/game/laps"))
    p.emit("RacerLap", lap_event("S1", 7, 3, 99000, racer={"id": 1, "racerKey": 1, "name": "One", "pitLaps": [3]}))
    p.emit("RacerLap", lap_event("S1", 7, 1, 95000, racer={"id": 2, "racerKey": 2, "name": "Two"}))
    p.emit("RacerLap", lap_event("S7", 7, 1, 95000, phase_info={"index": 1, "name": "Practice", "leaderboard": False}))
    p.emit("RacerLap", lap_event("S8", 7, 1, 95000, options={"BeamJoyLive": {"post": False}}))
    p.flush()
    check("plugin: no pit laps, unlinked racers, phases off the leaderboard, races with the option off",
          len(p.requests_to("/api/game/laps")) == n, p.requests_to("/api/game/laps")[n:])

    # disqualified by staff (or a plugin), reinstated
    p.emit("RaceControl", {"sessionId": "S1", "phaseIndex": 1, "racer": {"id": 1, "racerKey": 1}, "action": "disqualify", "by": "staff:Ann"})
    p.flush()
    w = p.requests_to("/api/game/laps/withdraw")
    check("plugin: disqualified, the run's laps are withdrawn", w and w[0][2] == {"route": "loop", "run": "S1#1#k1"} and w[0][3] == "bjl_tok1", w)
    check("plugin: and the racer's site labels taken off", [f["value"] for f in p.calls_of("results.setFields")[-1]["fields"]] == ["", ""])
    p.emit("RacerLap", lap_event("S1", 7, 4, 88000, racer={"id": 1, "racerKey": 1, "name": "One", "disqualified": True}))
    p.flush()
    check("plugin: no laps while disqualified", len(p.requests_to("/api/game/laps")) == n)
    p.emit("RaceControl", {"sessionId": "S1", "phaseIndex": 1, "racer": {"id": 1, "racerKey": 1}, "action": "reinstate", "by": "staff:Ann"})
    p.flush()
    again = [r[2]["runLap"] for r in p.requests_to("/api/game/laps")[n:]]
    check("plugin: reinstated, the run's counted laps go again", again == [1, 2, 4], again)

    # BeamJoy's verdict at the phase's end : a run it didn't count comes off the site
    w0 = len(p.requests_to("/api/game/laps/withdraw"))
    p.emit("RacePhaseFinished", {"sessionId": "S1", "phaseIndex": 1, "phase": {"index": 1, "leaderboard": True},
                                 "results": [{"racerKey": 1, "id": 1, "finished": True, "leaderboardRank": None}]})
    p.flush()
    check("plugin: a run BeamJoy didn't count (anti-cheat off, vehicle rule) is withdrawn",
          len(p.requests_to("/api/game/laps/withdraw")) == w0 + 1)
    check("plugin: the phase's runs are done", p.rt.eval("BJL.laps.runs['S1#1#k1']") is None)

    # an out lap first : the first lap is flying ; a point-to-point flying start
    p.emit("RacerGate", gate_event("S2", 7, 1, 2, out_lap=True))
    p.emit("RacerLap", lap_event("S2", 7, 1, 90000))
    p.emit("RacerGate", gate_event("S3", 8, 1, 1, 0))
    p.emit("RacerLap", lap_event("S3", 8, 1, 40000))
    p.emit("RacerGate", gate_event("S4", 8, 1, 1, 5300))
    p.emit("RacerLap", lap_event("S4", 8, 1, 47000))
    p.flush()
    starts = [r[2]["start"] for r in p.requests_to("/api/game/laps")[-3:]]
    check("plugin: after an out lap flying ; point-to-point flying and standing starts", starts == ["flying", "flying", "standing"], starts)
    w0 = len(p.requests_to("/api/game/laps/withdraw"))
    p.emit("RaceFinished", {"sessionId": "S4", "phaseIndex": 1, "results": [{"racerKey": 1, "id": 1, "leaderboardRank": 3}]})
    p.flush()
    check("plugin: a run BeamJoy counted stays", len(p.requests_to("/api/game/laps/withdraw")) == w0)

    # a race that isn't on the site
    huds = len(p.calls_of("hud.message"))
    p.emit("RacerLap", lap_event("S5", 10, 1, 90000))
    p.emit("RacerLap", lap_event("S5", 10, 2, 90000))
    p.flush()
    check("plugin: an unlisted race : told once, nothing posted", len(p.calls_of("hud.message")) == huds + 1 and
          p.last_lap(1)["status"] == "unlisted")

    # a race missing from BeamJoy's race file : said plainly, not "not on the site"
    p.emit("RacerLap", lap_event("S10", 99, 1, 90000))
    p.flush()
    last = p.last_lap(1)
    check("plugin: a race BeamJoy's file doesn't have : not posted, said so", last["status"] == "failed" and "race data" in last["error"], last)

    # freeroam runs, reported by the game
    n = len(p.requests_to("/api/game/laps"))
    p.fire("BJLFreeroamLap", 1, escape(json.dumps({"raceId": 8, "timeMs": 41000, "model": "etk800"})))
    p.fire("BJLFreeroamLap", 1, escape(json.dumps({"raceId": 9, "timeMs": 41000, "model": "etk800"})))
    p.fire("BJLFreeroamLap", 2, escape(json.dumps({"raceId": 8, "timeMs": 41000, "model": "etk800"})))
    p.flush()
    fr = p.requests_to("/api/game/laps")[n:]
    check("plugin: a freeroam run posted flying, no run ; not when the race's option is off or unlinked",
          len(fr) == 1 and fr[0][2]["start"] == "flying" and "run" not in fr[0][2] and fr[0][2]["route"] == "sprint", fr)
    huds = len(p.calls_of("hud.message"))
    p.fire("BJLFreeroamLap", 1, escape(json.dumps({"raceId": 8, "timeMs": 42000, "model": "etk800"})))
    p.flush()
    check("plugin: every freeroam run's result shows on the HUD", len(p.calls_of("hud.message")) == huds + 1)

    # the BeamJoy Live page
    p.emit("PageOpened", {"plugin": "BeamJoyLive", "page": "live", "by": {"id": 1, "name": "P1"}})
    page = [c for c in p.calls_of("pages.update") if c.get("players") == [1]]
    texts = json.dumps(page[-1]["blocks"]) if page else ""
    check("plugin: a player's own page : their account, laps and the route's board",
          "Linked to site.example as One" in texts and "Your laps" in texts and "Upload a race" in texts, texts[:300])
    upload_tests(p)
    check("plugin: the site's own account name (asked with the token)", p.rt.eval("BJL.players.accounts[1].name") == "One renamed")
    check("plugin: the site has no road map of this map : one linked game is asked for it",
          p.client_events(1, "BJLRoads") == [{"level": "testmap"}], p.client_events(1, "BJLRoads"))
    tab = {o["id"]: o for sec in p.config_tab["sections"] for o in sec["options"]}
    check("plugin: the Live page's name only shows while the Live page is on",
          tab["serverName"].get("showIf") == {"option": "liveSessions", "is": True})
    # a token revoked on the site
    p.connect(5, "bjl_revoked", {"name": "Five", "slug": "five"})
    p.flush()
    check("plugin: a token revoked on the site is dropped, in the game too, and the player told",
          p.rt.eval("BJL.players.accounts[5]") is None and p.client_events(5, "BJLAccountSet")[-1] == {"clear": True} and
          "unlinked on the site" in p.calls_of("hud.message")[-1]["text"])
    # linking from the page
    p.emit("PageOpened", {"plugin": "BeamJoyLive", "page": "live", "by": {"id": 2, "name": "P2"}})
    p.emit("PageAction", {"plugin": "BeamJoyLive", "page": "live", "action": "link", "values": {}, "by": {"id": 2, "name": "P2"}})
    p.flush()
    page2 = json.dumps([c for c in p.calls_of("pages.update") if c.get("players") == [2]][-1]["blocks"])
    check("plugin: Link account shows the code and opens the link page", "Q3HG-52ND" in page2 and
          p.client_events(2, "BJLOpenUrl")[-1]["url"].endswith("code=Q3HG-52ND") and
          p.requests_to("/api/game/link")[-1][2] == {"playerName": "P2"}, page2[:200])
    p.tick(3)
    got = p.client_events(2, "BJLAccountSet")
    check("plugin: once approved, the game gets its token", got and got[-1]["token"] == "bjl_tok2", got)
    p.fire("BJLAccount", 2, escape(json.dumps({"token": "bjl_tok2", "user": {"name": "Two", "slug": "two"}})))
    p.emit("PageAction", {"plugin": "BeamJoyLive", "page": "live", "action": "unlink", "values": {}, "by": {"id": 2, "name": "P2"}})
    p.flush()
    check("plugin: Unlink forgets the token on the site and in the game", p.requests_to("/api/game/me", "DELETE")[-1][3] == "bjl_tok2" and
          p.client_events(2, "BJLAccountSet")[-1] == {"clear": True})

    # the config tab's button
    p.emit("ConfigAction", {"plugin": "BeamJoyLive", "action": "check", "by": {"id": 1, "name": "P1"}})
    p.flush()
    check("plugin: Check the connection answers on the HUD", "answers" in p.calls_of("hud.message")[-1]["text"])

    # the Live page : off, then turned on in the config tab
    check("plugin: no reporter while the Live page is off", not p.client_events(1, "BJLReporter"))
    p.save_config(liveSessions=True)
    rep = p.client_events(1, "BJLReporter")
    check("plugin: turned on, the lowest player ID reports", rep and rep[-1] == {"reporter": True}, rep)
    p.sessions = [{"sessionId": "S6", "raceName": "Loop", "state": "RACE", "laps": 5, "phaseCount": 1,
                   "racers": [{"id": 1, "lap": 2, "finished": False, "inPhase": True}]}]
    p.online = [{"id": 1, "name": "P1", "displayName": "P1"}, {"id": 2, "name": "P2", "displayName": "Nick", "guest": True}]
    snap = {"level": "testmap", "players": [{"name": "P1", "vehicle": "ETK 800-Series", "pos": [1, 2, 3], "speed": 10, "heading": 90},
                                             {"name": "P2", "spectating": True}]}
    p.fire("BJLLive", 1, escape(json.dumps(snap)))
    p.flush()
    live = p.requests_to("/api/game/live")
    body = live[-1][2] if live else {}
    players = {x["name"]: x for x in body.get("players", [])}
    check("plugin: the plugin posts the Live page with its server key, as a linked player",
          live and live[-1][3] == "bjl_tok1" and body.get("serverKey") == "srv_legacy" and body.get("mapName") == "Test Map", body)
    check("plugin: with what each racer's doing, and guests' nicknames",
          players.get("P1", {}).get("activity") == "Racing Loop · lap 2/5" and "Nick" in players, players)
    check("plugin: every game learns the page's address", p.client_events(1, "BJLLiveStatus")[-1]["url"].endswith("/live/my-server"))
    p.fire("BJLLive", 2, escape(json.dumps(snap)))
    p.flush()
    check("plugin: only the reporter's snapshots count", len(p.requests_to("/api/game/live")) == len(live))

    # games' requests relayed (the window) : refused paths
    p.fire("BJLHttp", 1, escape(json.dumps({"id": 5, "method": "GET", "path": "/../etc/passwd", "parts": 0})))
    res = p.client_events(1, "BJLHttpResult")
    check("plugin: the relay refuses paths outside /api/", res and res[-1]["id"] == 5 and res[-1]["status"] == 0, res)

    p.fire("onPlayerDisconnect", 1)
    check("plugin: a player who left is forgotten", p.rt.eval("BJL.players.accounts[1]") is None)


def upload_tests(p):
    """the page's Upload view : a race picked, the form, pictures from the game, the upload"""
    text = lambda pid: json.dumps(p.page_of(pid), ensure_ascii=False)
    fields = lambda pid: {b["id"]: b for b in p.page_of(pid) if b.get("type") == "field"}
    buttons = lambda pid: {i["id"]: i for b in p.page_of(pid) if b.get("type") == "buttons" for i in b["items"]}
    p.act(1, "upload")
    race = fields(1).get("race")
    check("plugin: Upload a race lists the map's races by name, in a select",
          race and [c["value"] for c in race["choices"]] == ["9", "7", "8", "10"] and race["choices"][1]["label"] == "Loop · circuit · 3 gates",
          race)
    check("plugin: under BeamJoy's 24 choices, no paging", "prev" not in buttons(1))
    p.act(1, "pick", {"race": "7"})
    f = fields(1)
    check("plugin: the form : the site's fields, the race's name to start with, a modded map's name and link",
          f.get("title", {}).get("default") == "Loop" and f["surface"]["control"] == "select" and
          f.get("mapName", {}).get("default") == "Test Map" and "mapDownloadUrl" in f and len(f) <= 12, list(f))
    check("plugin: the game drops the last race's pictures", p.client_events(1, "BJLMediaReset")[-1] == {"raceId": 7})
    check("plugin: already on the site, as the player sees it (theirs : the aerial can go there)",
          "Already on the site as Loop" in text(1) and p.requests_to("/api/game/routes/match")[-1][3] == "bjl_tok1" and
          p.rt.eval("BJL.page.state[1].upload.listed.canEdit") is True, text(1)[:400])
    check("plugin: no pictures yet, nothing to remove", "Screenshots : 0 of 8 · Aerial : none" in text(1) and "unshot" not in buttons(1))

    # a screenshot : the game takes it, its UI module reports what it keeps
    values = {"title": "Loop GP", "description": "Fast", "surface": "gravel", "corners": "", "tags": "night",
              "videoUrl": "", "mapName": "Test Map", "mapDownloadUrl": "https://maps.example/test"}
    p.act(1, "shot", values)
    check("plugin: Screenshot asks the game for one", p.client_events(1, "BJLCapture")[-1] == {"kind": "screenshot", "raceId": 7})
    check("plugin: the buttons wait while it's taken", "Taking a screenshot" in text(1) and buttons(1)["send"].get("disabled"))
    check("plugin: what the player typed stays", fields(1)["title"]["default"] == "Loop GP" and fields(1)["surface"]["default"] == "gravel")
    p.fire("BJLMedia", 1, escape(json.dumps({"raceId": 7, "images": 1, "aerial": False, "done": True})))
    check("plugin: the game's pictures counted on the page", "Screenshots : 1 of 8" in text(1) and not buttons(1)["send"].get("disabled"))
    p.act(1, "aerial", values)
    p.fire("BJLMedia", 1, escape(json.dumps({"raceId": 7, "images": 1, "aerial": False, "progress": "2/6"})))
    check("plugin: an aerial's progress", "shot 2/6" in text(1), text(1)[:600])
    p.fire("BJLMedia", 1, escape(json.dumps({"raceId": 7, "images": 1, "aerial": True, "done": True})))
    check("plugin: with an aerial, it can go to the route already listed", "reaerial" in buttons(1) and "Aerial : taken" in text(1))
    p.fire("BJLMedia", 1, escape(json.dumps({"raceId": 8, "images": 5, "aerial": False, "done": True})))
    check("plugin: another race's pictures don't count", "Screenshots : 1 of 8" in text(1))
    p.act(1, "unshot", values)
    check("plugin: Remove last asks the game", p.client_events(1, "BJLMediaRemove")[-1] == {"raceId": 7, "what": "screenshot"})

    p.act(1, "send", dict(values, corners="12x"))
    check("plugin: corners must be a number", "Corners" in text(1) and not p.client_events(1, "BJLUpload"))
    p.act(1, "send", dict(values, corners=" 12 "))
    up = p.client_events(1, "BJLUpload")
    check("plugin: Upload sends the form to the game", up and up[-1]["kind"] == "route" and up[-1]["raceId"] == 7 and
          up[-1]["form"]["title"] == "Loop GP" and up[-1]["form"]["cornersOverride"] == 12 and
          up[-1]["form"]["mapDownloadUrl"] == "https://maps.example/test", up)
    check("plugin: Uploading…", "Uploading" in text(1))
    p.fire("BJLUploadResult", 1, escape(json.dumps({"kind": "route", "raceId": 7, "ok": False,
                                                     "errors": {"videoUrl": "Only YouTube links."}})))
    check("plugin: the site's errors on the form", "Only YouTube links." in text(1) and not buttons(1)["send"].get("disabled"))
    p.act(1, "send", values)
    p.fire("BJLUploadResult", 1, escape(json.dumps({"kind": "route", "raceId": 7, "ok": True, "slug": "loop-gp",
                                                     "url": "https://site.example/routes/loop-gp"})))
    check("plugin: done : the new route, and the HUD says so", "Loop GP" in text(1) and "opendone" in buttons(1) and
          "is on the site" in p.calls_of("hud.message")[-1]["text"], text(1)[:300])
    p.act(1, "opendone")
    check("plugin: Open it opens the new route", p.client_events(1, "BJLOpenUrl")[-1]["url"] == "https://site.example/routes/loop-gp")
    p.act(1, "home")
    check("plugin: Back to the page's home", "Your laps" in text(1))
    p.rt.execute("BJL.settings.values.uploads = false")
    p.act(1, "upload")
    check("plugin: uploads off on this server", "Uploads are off" in text(1) and "race" not in fields(1))
    p.rt.execute("BJL.settings.values.uploads = true")
    p.act(1, "home")

    # a long race list is paged (a select takes 24 choices)
    many = [{"id": 100 + i, "name": f"Race {i:02d}", "loopable": False, "gates": CIRCUIT_GATES[:2], "defaults": {}} for i in range(45)]
    saved = p.races
    p.races = {"testmap": many}
    p.act(1, "upload")
    check("plugin: 45 races : 20 at a time", len(fields(1)["race"]["choices"]) == 20 and "1–20 of 45" in text(1) and
          buttons(1)["prev"].get("disabled"), text(1)[:300])
    p.act(1, "more")
    p.act(1, "more")
    check("plugin: the last page", [c["label"][:7] for c in fields(1)["race"]["choices"]] == ["Race 40", "Race 41", "Race 42", "Race 43", "Race 44"] and
          buttons(1)["more"].get("disabled"))
    p.races = saved
    p.act(1, "home")


def relay(site, bj_repo):
    """The web relay end to end: the client's Lua, the server plugin, real curl, a real site."""
    p = Plugin(bj_repo, "relay", legacy_config={"SiteUrl": site, "ServerKey": "srv_relaytest"},
               races={"west_coast_usa": [harness_race()]}, map_name="west_coast_usa")
    client = luajit21.LuaRuntime(unpack_returned_tuples=True)
    wire = []  # every event text, both ways
    sent_this_poll = [0, 0]  # bytes the plugin sent since the last poll, the most in one poll

    def to_server(event, data):
        wire.append(data)
        p.fire(event, 1, data)

    p.rt.execute("connected[1] = true")
    original = p.rt.globals().py_client_event

    def to_client(pid, event, data):
        wire.append(data)
        sent_this_poll[0] += len(data)
        sent_this_poll[1] = max(sent_this_poll[1], sent_this_poll[0])
        if event == "BJLHttpResult":
            main.onHttpResult(data)
        elif event == "BJLHttpPart":
            main.onHttpPart(data)
        original(pid, event, data)

    p.rt.globals().py_client_event = to_client
    ui = []
    client.globals().TriggerServerEvent = to_server
    client.globals().json_encode = lambda t: json.dumps(lua_to_py(t))
    client.globals().json_decode = lambda t: py_to_lua(client, json.loads(t))
    client.globals().ui_event = lambda name, payload: ui.append({"event": name, "payload": lua_to_py(payload)})
    client.execute("""
        jsonEncode, jsonDecode = json_encode, json_decode
        guihooks = { trigger = function(_, data) ui_event(data.event, data.payload) end }
    """)
    main = load_ext(client, "main")
    main.config = client.table_from({"siteUrl": site})

    def call(method, path, body="", token=None, content_type=None):
        main.account = client.table_from({"token": token}) if token else None
        rid = random.randint(1, 10**9)
        main.http(rid, method, path, body, content_type or ("application/json" if body else ""))
        for _ in range(600):
            for msg in ui:
                if msg["event"] == "BJLHttpResult" and msg["payload"]["id"] == rid:
                    return msg["payload"]
            main.onUpdate(0.05)
            sent_this_poll[0] = 0
            p.fire("BJLPoll")
            time.sleep(0.05)
        return None

    try:
        got = call("GET", "/api/routes/highway-endurance/leaderboard?size=2")
        check("relay: GET through curl", got and got["status"] in (200, 404) and json.loads(got["body"]), got and got["status"])
        gates = [[1000 + i * 3.5, -2000 + (i % 7) * 1.25, 100.5] for i in range(1800)]
        body = json.dumps({"level": "west_coast_usa", "loopable": False, "mapName": "Zpeed Zone", "gates": gates})
        got = call("POST", "/api/game/routes/match", body)
        check(f"relay: POST in {len(body) // 12000 + 1} parts", got and got["status"] == 200 and json.loads(got["body"]) == {"route": None}, got)
        got = call("GET", "/api/game/me", token="bjl_not-a-real-token")
        check("relay: token carried (site says 401)", got and got["status"] == 401, got and got["status"])
        token = os.environ.get("BJL_TOKEN")
        if token:
            level = f"relay_test_{random.randint(1, 10**6)}"
            nodes = [[round(i * 1.5, 1), round((i % 97) * 2.5, 1), 10.0, 3.0] for i in range(9000)]
            roads = json.dumps({"v": 1, "nodes": nodes, "edges": [[i, i + 1] for i in range(len(nodes) - 1)]})
            got = call("POST", f"/api/game/levels/{level}/roads", roads, token=token)
            check(f"relay: {len(roads) // 1000} KB upload", got and got["status"] in (200, 201), got and (got["status"], got["body"][:200]))
            sent_this_poll[1] = 0
            got = call("GET", f"/api/levels/{level}/roads")
            back = got and got["status"] == 200 and json.loads(got["body"])
            check("relay: big answer, whole", back and len(back["nodes"]) == len(nodes), got and got["status"])
            check("relay: answer paced (16 KB a poll, one part over at most)", sent_this_poll[1] <= 16000 + 13000, sent_this_poll[1])
            plugin_laps_on_site(p, token)
        else:
            print("skip relay upload and plugin lap tests (set BJL_TOKEN to a game token on that site)")
        for path in ["/../etc/passwd", "https://evil.example/x", "/api/x\"y"]:
            got = call("GET", path)
            check(f"relay: refuses {path}", got and got["status"] == 0, got)
        check("relay: no event holds a capital Z", all("Z" not in w for w in wire))
        # what's still on its way (the page's leaderboard after a lap) finishes first
        for _ in range(200):
            if not p.rt.eval("BJL.web.busy()"):
                break
            p.fire("BJLPoll")
            time.sleep(0.05)
        check("relay: temp files cleaned", sorted(os.listdir(os.path.join(p.data, "tmp"))) == [".keep"], os.listdir(os.path.join(p.data, "tmp")))
    finally:
        p.close()


def harness_race():
    race = json.load(open(os.path.join(ROOT, "tools/ui-harness/fixtures/race.json")))
    race["id"] = 1
    return race


def plugin_laps_on_site(p, token):
    """BeamJoy's race events -> the plugin -> real curl -> the site (the UI harness's race must be listed)."""
    p.fire("BJLAccount", 1, escape(json.dumps({"token": token, "user": {"name": "Relay", "slug": "relay"}})))
    session = f"relay{random.randint(1, 10**9)}"

    def wait(cond):
        for _ in range(200):
            p.fire("BJLPoll")
            if cond():
                return True
            time.sleep(0.05)
        return False

    # what the BeamJoy Live page is told of player 1's laps, oldest first
    p.rt.execute("""
        seenLaps = {}
        local onLap = BJL.page.onLap
        BJL.page.onLap = function(pid, e) if pid == 1 then table.insert(seenLaps, e) end return onLap(pid, e) end
    """)
    results = lambda: lua_to_py(p.rt.eval("seenLaps")) or []
    before = len(results())
    p.emit("RacerLap", lap_event(session, 1, 1, 301000, racer={"id": 1, "racerKey": 1, "name": "Relay", "vehicle": "sbr"},
                                 map_name="west_coast_usa"))
    ok = wait(lambda: len(results()) > before)
    last = results()[-1] if ok else {}
    check("plugin on the site: a lap from BeamJoy's events posted", ok and last.get("status") in ("posted", "unlisted"), last)
    if last.get("status") == "unlisted":
        print("     (the UI harness's Harness Oval isn't on that site : upload it from the harness to test posting)")
        return
    check("plugin on the site: as standing, the site's rank back", last.get("start") == "standing" and last.get("rank"), last)
    p.emit("RaceControl", {"sessionId": session, "phaseIndex": 1, "map": "west_coast_usa", "racer": {"id": 1, "racerKey": 1},
                           "action": "disqualify"})
    ok = wait(lambda: results()[-1].get("status") == "withdrawn")
    check("plugin on the site: disqualified, withdrawn", ok)


syntax()
client_laps()
main_ext()
capture()
client_live()
aerial()
bj = find_bj_repo()
if bj:
    plugin(bj)
    if os.environ.get("BJL_SITE"):
        relay(os.environ["BJL_SITE"], bj)
    else:
        print("skip relay test (set BJL_SITE to a running BeamJoy Web, e.g. http://localhost:3000)")
else:
    print("FAIL server plugin tests need a BeamJoy-Revived checkout for its API helper (set BJ_REPO)")
    failures += 1
print("\n" + ("all passed" if not failures else f"{failures} failed"))
sys.exit(1 if failures else 0)
