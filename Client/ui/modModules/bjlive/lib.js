// BeamJoy Live : helpers with no Angular in them (also loaded by tools/ui-harness for testing).

// --- share codes -----------------------------------------------------------------------------
// The same "BJRACE1:" code BeamJoy-Revived's race editor copies (windows/config/races/editor):
// the portable part of the race, numbers rounded to millimetres, gzipped, base64. The site
// decodes it exactly like a pasted code.
export const RACE_SHARE_CODE_PREFIX = "BJRACE1:";

const round3 = (v) => {
    if (typeof v === "number") return Math.round(v * 1000) / 1000;
    if (Array.isArray(v)) return v.map(round3);
    if (v && typeof v === "object") {
        const out = {};
        Object.keys(v).forEach((k) => (out[k] = round3(v[k])));
        return out;
    }
    return v;
};

// Lua tables that should be arrays come through as objects when empty ; the editor's code has
// arrays there
const list = (v) => (Array.isArray(v) ? v : v && typeof v === "object" ? Object.values(v) : []);

export function portableRace(race) {
    const payload = round3({
        name: race.name,
        mode: race.mode,
        loopable: race.loopable,
        freeroam: race.freeroam,
        sectorCount: race.sectorCount,
        manualSectors: race.manualSectors,
        branchingEnabled: race.branchingEnabled,
        oneWayGates: race.oneWayGates,
        gates: list(race.gates),
        startPositions: list(race.startPositions),
        pit: race.pit,
        props: list(race.props),
        defaults: race.defaults,
    });
    payload.gates.forEach((g) => delete g.step);
    return payload;
}

const bytesToBase64 = (bytes) => {
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    return btoa(s);
};

export async function gzip(text) {
    const stream = new Blob([new TextEncoder().encode(text)]).stream().pipeThrough(new CompressionStream("gzip"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
}

export async function raceShareCode(race) {
    return RACE_SHARE_CODE_PREFIX + bytesToBase64(await gzip(JSON.stringify(portableRace(race))));
}

// --- images ----------------------------------------------------------------------------------

const loadImage = (src) =>
    new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error("Couldn't read the picture."));
        img.src = src;
    });

/** A screenshot as a JPEG data URL no wider/taller than `max`, plus its size. */
export async function downscale(dataUrl, max = 1600, quality = 0.85) {
    const img = await loadImage(dataUrl);
    const scale = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
    const w = Math.round(img.naturalWidth * scale);
    const h = Math.round(img.naturalHeight * scale);
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    canvas.getContext("2d").drawImage(img, 0, 0, w, h);
    return { dataUrl: canvas.toDataURL("image/jpeg", quality), width: w, height: h };
}

/**
 * The world box an aerial covers, from the camera's centre and half the ground height it saw
 * (the game uses a vertical field of view) and the picture's real shape.
 */
export function aerialBounds(center, halfHeight, width, height) {
    const halfWidth = halfHeight * (width / height);
    return [center[0] - halfWidth, center[1] - halfHeight, center[0] + halfWidth, center[1] + halfHeight];
}

/**
 * Stitches aerial shots into one picture of `area` ([minX, minY, maxX, maxY], world metres),
 * each laid where its own box falls. Shots arrive one at a time; `add` queues them in order.
 */
export function createMosaic(area, maxPx = 2048) {
    const [minX, minY, maxX, maxY] = area;
    const scale = maxPx / Math.max(maxX - minX, maxY - minY);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round((maxX - minX) * scale));
    canvas.height = Math.max(1, Math.round((maxY - minY) * scale));
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#3b4048";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    let queue = Promise.resolve();
    return {
        canvas,
        add(dataUrl, center, halfHeight) {
            queue = queue.then(async () => {
                const img = await loadImage(dataUrl);
                const [x0, y0, x1, y1] = aerialBounds(center, halfHeight, img.naturalWidth, img.naturalHeight);
                ctx.drawImage(img, (x0 - minX) * scale, (maxY - y1) * scale, (x1 - x0) * scale, (y1 - y0) * scale);
            });
            return queue;
        },
        async finish(quality = 0.8) {
            await queue;
            return canvas.toDataURL("image/jpeg", quality);
        },
    };
}

/** Screenshots an upload carries at most (the site's own limit). */
export const MAX_IMAGES = 8;

// --- the site --------------------------------------------------------------------------------

export class SiteError extends Error {
    constructor(message, status, body) {
        super(message);
        this.status = status;
        this.body = body;
    }
}

/** JSON with every non-ASCII character escaped, so it can be cut into pieces anywhere. */
export const asciiJson = (value) =>
    JSON.stringify(value).replace(/[\u007f-￿]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));

/**
 * Plain fetch, for a page allowed to connect to the site (the UI harness). The game's UI isn't:
 * its Content Security Policy only allows localhost, so in game requests go through the relay.
 */
export function fetchTransport(getBase, getToken) {
    return async ({ method, path, body, contentType, timeout }) => {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), timeout);
        const headers = {};
        const token = getToken();
        if (token) headers.Authorization = `Bearer ${token}`;
        if (body !== undefined) headers["Content-Type"] = contentType || "application/json";
        try {
            const res = await fetch(getBase() + path, { method, headers, body, signal: ctrl.signal });
            return { status: res.status, text: await res.text() };
        } catch (e) {
            return { status: 0, text: JSON.stringify({ error: e.name === "AbortError" ? "The site didn't answer in time." : "Couldn't reach the site." }) };
        } finally {
            clearTimeout(timer);
        }
    };
}

/**
 * Through the server plugin (Server/BeamJoyLive/main.lua, "Web relay"): `send` hands the request
 * to the game's Lua, which adds the player's token; `deliver` is called with each answer.
 */
export function relayTransport(send) {
    const pending = new Map();
    const transport = ({ method, path, body, contentType, timeout }) =>
        new Promise((resolve) => {
            let id;
            do id = Math.floor(Math.random() * 1e9) + 1;
            while (pending.has(id));
            const timer = setTimeout(() => {
                pending.delete(id);
                resolve({ status: 0, text: JSON.stringify({ error: "The site didn't answer in time." }) });
            }, timeout + 10000);
            pending.set(id, (status, text) => {
                clearTimeout(timer);
                pending.delete(id);
                resolve({ status, text });
            });
            send(id, method, path, body || "", contentType || "");
        });
    transport.deliver = ({ id, status, body }) => {
        const done = pending.get(id);
        if (done) done(Number(status) || 0, body || "");
    };
    return transport;
}

/** The parts of BeamJoy Web's game API the game posts itself (uploads), over a transport. */
export function createSite(getBase, transport) {
    const request = async (method, path, body, { timeout = 20000 } = {}) => {
        if (!getBase()) throw new SiteError("This server hasn't set up BeamJoy Live.", 0);
        const res = await transport({ method, path, body: body === undefined ? undefined : asciiJson(body), timeout });
        let data = null;
        try {
            data = JSON.parse(res.text);
        } catch (e) {
            data = null;
        }
        if (res.status === 0) throw new SiteError((data && data.error) || "Couldn't reach the site.", 0);
        if ((res.status < 200 || res.status >= 300) && !(data && data.status === "expired")) {
            const fieldErrors = data && data.errors ? Object.values(data.errors).join(" ") : null;
            throw new SiteError(fieldErrors || (data && data.error) || `The site said ${res.status}.`, res.status, data);
        }
        return data;
    };
    return {
        upload: (body) => request("POST", "/api/game/routes", body, { timeout: 120000 }),
        replaceAerial: (slug, body) =>
            request("POST", `/api/game/routes/${encodeURIComponent(slug)}/aerial`, body, { timeout: 60000 }),
    };
}

// --- the upload ------------------------------------------------------------------------------

/**
 * The upload's pictures and the upload itself (the mod's UI module runs it ; tools/ui-harness too).
 * `lua(event, ...args)` calls the game's Lua ; `site` is lib.createSite's.
 */
export function createUploader({ lua, site, getLevel }) {
    // the race the pictures are for, its screenshots (JPEG data URLs) and aerial
    let media = { raceId: null, images: [], aerial: null };
    let mosaic = null;

    const report = (extra = {}) =>
        lua("media", {
            raceId: media.raceId,
            images: media.images.length,
            aerial: !!media.aerial,
            ...extra,
        });
    const forRace = (raceId) => {
        if (media.raceId !== raceId) media = { raceId, images: [], aerial: null };
    };

    const reset = ({ raceId }) => {
        media = { raceId, images: [], aerial: null };
        mosaic = null;
        report();
    };

    const remove = ({ raceId, what }) => {
        if (media.raceId !== raceId) return;
        if (what === "aerial") media.aerial = null;
        else media.images.pop();
        report();
    };

    // A screenshot arrives whole ; an aerial as shots ("aerialTile", one per part of the race's
    // area), then "aerial" when the camera is back : the shots are stitched as they come.
    const captured = async (c) => {
        const raceId = c.raceId;
        if (c.kind === "aerialTile") {
            forRace(raceId);
            if (!mosaic || mosaic.raceId !== raceId) mosaic = { raceId, ...createMosaic(c.area) };
            mosaic.add(c.dataUrl, c.center, c.halfHeight).catch(() => {});
            return report({ progress: `${c.index}/${c.count}` });
        }
        const shots = mosaic;
        mosaic = null;
        if (c.error) return report({ error: c.error, done: true });
        try {
            if (c.kind === "aerial") {
                if (!shots || shots.raceId !== raceId) throw new Error("No aerial shots came through.");
                const dataUrl = await shots.finish(0.8);
                forRace(raceId);
                media.aerial = { dataUrl, bounds: c.area };
            } else {
                // kept small : uploads travel through the server in BeamMP-sized pieces
                const img = await downscale(c.dataUrl, 1280, 0.8);
                forRace(raceId);
                if (media.images.length < MAX_IMAGES) media.images.push(img.dataUrl);
            }
            report({ done: true });
        } catch (e) {
            report({ error: e.message, done: true });
        }
    };

    // { kind: "route" | "aerial", raceId, slug?, form, race, level } : from the page's Upload
    // button (or "Use this aerial there")
    const upload = async ({ kind, raceId, slug, form, race, level }) => {
        const result = { kind, raceId };
        try {
            if (kind === "aerial") {
                if (media.raceId !== raceId || !media.aerial) throw new Error("Capture an aerial first.");
                await site.replaceAerial(slug, { data: media.aerial.dataUrl, bounds: media.aerial.bounds });
                result.ok = true;
            } else {
                const f = form || {};
                const res = await site.upload({
                    shareCode: await raceShareCode(race),
                    title: f.title,
                    description: f.description,
                    surface: f.surface,
                    tags: f.tags,
                    videoUrl: f.videoUrl,
                    cornersOverride: typeof f.cornersOverride === "number" ? f.cornersOverride : undefined,
                    level: level || getLevel(),
                    mapName: f.mapName,
                    mapDownloadUrl: f.mapDownloadUrl,
                    images: media.raceId === raceId ? media.images : [],
                    aerial: media.raceId === raceId && media.aerial ? { data: media.aerial.dataUrl, bounds: media.aerial.bounds } : undefined,
                });
                Object.assign(result, { ok: true, slug: res.slug, url: res.url });
                media = { raceId: null, images: [], aerial: null };
            }
        } catch (e) {
            Object.assign(result, { ok: false, error: e.message, errors: (e.body && e.body.errors) || undefined });
        }
        lua("uploadResult", result);
        return result;
    };

    return { reset, remove, captured, upload, media: () => media };
}
