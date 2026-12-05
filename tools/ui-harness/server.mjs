// Shows BeamJoy Live's page outside the game, drawn by BeamJoy's own page component, and runs the
// mod's UI module (the upload's pictures and the upload) with the game's Lua faked.
//
//   BJ_REPO=../../../BeamJoy-Revived BJL_PAGES=$PWD/fixtures/pages.local.json python3 ../lua_tests.py
//   cd tools/ui-harness && npm install && BJ_REPO=<BeamJoy-Revived checkout> npm start
//   open http://localhost:4100/            the page's states, as BeamJoy sends them to games
//   open http://localhost:4100/?site=http://localhost:3000&token=bjl_...   + "Upload" posts for real
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const clientDir = path.resolve(here, "../../Client");
const bjRepo = process.env.BJ_REPO ? path.resolve(process.env.BJ_REPO) : null;
const bjUi = bjRepo && path.join(bjRepo, "BeamJoyClient/ui/modModules/beamjoy");
const port = Number(process.env.PORT) || 4100;
const types = { ".js": "text/javascript", ".mjs": "text/javascript", ".html": "text/html", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml" };

if (!bjUi) console.warn("BJ_REPO isn't set : BeamJoy's page component can't be loaded");

createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  let file, root;
  if (url.pathname === "/") [file, root] = [path.join(here, "harness.html"), here];
  else if (url.pathname.startsWith("/ui/modModules/beamjoy/") && bjUi)
    [file, root] = [path.join(bjUi, url.pathname.slice("/ui/modModules/beamjoy/".length)), bjUi];
  else if (url.pathname.startsWith("/ui/")) [file, root] = [path.join(clientDir, url.pathname), clientDir];
  else if (url.pathname === "/angular.js") [file, root] = [path.join(here, "node_modules/angular/angular.js"), here];
  else if (url.pathname.startsWith("/fixtures/")) [file, root] = [path.join(here, url.pathname), here];
  if (!file || !file.startsWith(root + path.sep)) {
    res.writeHead(404).end();
    return;
  }
  try {
    const body = await readFile(file);
    res.writeHead(200, { "Content-Type": types[path.extname(file)] ?? "application/octet-stream" }).end(body);
  } catch {
    res.writeHead(404).end();
  }
}).listen(port, () => console.log(`UI harness on http://localhost:${port}/`));
