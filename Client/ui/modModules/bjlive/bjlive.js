// BeamJoy Live : the mod's UI module. It draws nothing : BeamJoy draws BeamJoy Live's page (the
// server plugin's, in its main window), and that page's Upload form drives what's here.
//
// Loaded by the game's UI like BeamJoy's own module (ui/modModules/<name>/<name>.js, an Angular
// module and a component of the same name). What it does needs a browser:
//   - keeps the upload's pictures : screenshots downscaled, an aerial's shots stitched (a canvas)
//   - builds the race's share code (gzip, as BeamJoy's race editor does) and posts the upload
// The site is reached through the server plugin (the game's UI may only connect to localhost) :
// Lua relays the requests and adds the player's token.

const lib = await import("/ui/modModules/bjlive/lib.js");

const bjlive = angular.module("bjlive", []);

bjlive.service("bjlLua", function ($rootScope) {
    /** Calls beamjoyLive_main.dispatch(event, args) in the game's Lua. */
    this.send = (event, ...args) => {
        if (!window.bngApi) return;
        bngApi.engineLua(
            `beamjoyLive_main.dispatch(${bngApi.serializeToLua(event)}, ${bngApi.serializeToLua(args)})`
        );
    };
    /** Lua's guihooks events. */
    this.on = (scope, fn) => scope.$on("$destroy", $rootScope.$on("BJLEvent", (_, data) => fn(data.event, data.payload)));
});

bjlive.component("bjlive", {
    template: "",
    controller: function ($scope, $timeout, bjlLua) {
        let state = null; // from Lua : siteUrl, level
        const relay = lib.relayTransport((...args) => bjlLua.send("http", ...args));
        const site = lib.createSite(() => (state && state.siteUrl) || "", relay);
        const uploader = lib.createUploader({
            lua: (event, ...args) => bjlLua.send(event, ...args),
            site,
            getLevel: () => state && state.level,
        });

        bjlLua.on($scope, (event, payload) => {
            switch (event) {
                case "BJLState":
                    state = payload;
                    break;
                case "BJLCaptured":
                    uploader.captured(payload || {});
                    break;
                case "BJLMediaReset":
                    uploader.reset(payload || {});
                    break;
                case "BJLMediaRemove":
                    uploader.remove(payload || {});
                    break;
                case "BJLUploadStart":
                    uploader.upload(payload || {});
                    break;
                case "BJLHttpResult":
                    relay.deliver(payload || {});
                    break;
                case "BJLUnload":
                    state = null;
                    uploader.reset({ raceId: null });
                    break;
            }
        });

        // Lua may have pushed its state before this module existed : ask again.
        this.$onInit = () => $timeout(() => bjlLua.send("ready"), 300);
    },
});

// The game's UI creates <bjlive> for this module like it does <beamjoy>. Should a game version
// not, mount it ourselves once Angular is up.
bjlive.run(function ($rootScope, $compile, $timeout) {
    $timeout(() => {
        if (document.querySelector("bjlive")) return;
        const el = angular.element("<bjlive></bjlive>");
        document.body.appendChild(el[0]);
        $compile(el)($rootScope);
    }, 3000);
});
