// From a disc image to a "switch" folder. Everything happens in this tab.
import { openDisc, Stop } from "./disc.js";
import { Kit, fetchPacked, pack, entries } from "./files.js";
import { cardsFrom, withCards } from "./cover.js";

const ENGINE = new URL("../engine/", import.meta.url);
const DISC = "SP2E01";
const GAMES = [
  { kit: "wsports", name: "Wii Sports", prefix: "US/sys/sports/", dol: "US/sys/sports/SportsPackUP.dol", movie: false, icon: "icon-sports.jpg" },
  { kit: "wsr", name: "Wii Sports Resort", prefix: "US/sys/resort/", dol: "US/sys/resort/WiiSports2P.dol", movie: true, icon: "icon-resort.jpg" },
];
const ELF = "kartpad_full", TRANSLATION = "/ws/private/self-build/translation/";
const CHUNK = 8 << 20;

const hex = (b) => Array.from(new Uint8Array(b), (x) => x.toString(16).padStart(2, "0")).join("");
const sha256 = async (b) => hex(await crypto.subtle.digest("SHA-256", b));
const text = new TextEncoder();

// Where a file of the disc goes: each game finds its own files at the root, as the pack's menu leaves them.
export function targets(path, game) {
  if (path.startsWith(game.prefix)) return [path.slice(game.prefix.length)];
  if (path === "banner.tpl" || path === "opening.bnr" || path.startsWith("Layout/")) return [path];
  if (game.movie && path.startsWith("sys/mpls_movie/")) return [path];
  for (const p of ["US/HomeButton2/", "HomeButton2/"])
    if (path.startsWith(p)) return ["HomeButton2/" + path.slice(p.length), "HomeMenu/" + path.slice(p.length)];
  return [];
}

// Chrome and Edge let no page create a .cfg file in a folder. The games take the .txt off at their next start.
export const allowed = (path) => path.replace(/\.cfg$/, ".cfg.txt");

export async function checkDisc(file) {
  const disc = await openDisc(file);
  if (disc.id !== DISC) throw new Stop(`This is disc ${disc.id}. The port needs the American disc with both games on it (${DISC}): other discs hold different builds of the games.`);
  return disc;
}

class Job { // one worker
  constructor(log) { this.worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" }); this.log = log; }
  run(message, moved = []) {
    return new Promise((done, fail) => {
      this.worker.onmessage = ({ data }) => (data.log !== undefined ? this.log?.(data.log) : data.error !== undefined ? fail(new Error(data.error)) : done(data.result));
      this.worker.onerror = (e) => { e.preventDefault?.(); fail(new Error(e.message || "A part of the installer stopped. The browser may be out of memory: close other tabs and try again.")); };
      this.worker.postMessage(message, moved);
    });
  }
  end() { this.worker.terminate(); }
}

// Compilers side by side. Each needs about half a gigabyte.
class Pool {
  constructor(size, module, log) { this.waiting = []; this.ended = false; this.module = module; this.workers = Array.from({ length: size }, () => new Job(log)); for (const w of this.workers) this.loop(w); }
  add(kit, args, files) { return new Promise((done, fail) => { this.waiting.push({ kit, args, files, done, fail }); this.wake?.(); this.wake = null; }); }
  async loop(worker) {
    let kit = null;
    while (!this.ended) {
      const job = this.waiting.shift();
      if (!job) { await new Promise((r) => { const before = this.wake; this.wake = () => { before?.(); r(); }; }); continue; }
      try {
        if (kit !== job.kit) { await worker.run({ job: "setup", module: this.module, headers: job.kit.headers }); kit = job.kit; }
        job.done(await worker.run({ job: "compile", args: job.args, files: job.files }));
      } catch (e) { job.fail(e); }
    }
  }
  end() { this.ended = true; this.wake?.(); for (const w of this.workers) w.end(); }
}

export function compilers() {
  const cores = navigator.hardwareConcurrency || 4, memory = navigator.deviceMemory || 8;
  return Math.max(1, Math.min(cores - 1, memory >= 16 ? 6 : memory >= 8 ? 4 : 2));
}

// `report` gets { load, files, games: [{ translate, compile, link }] } parts as fractions, and log lines through `log`.
export async function build({ disc, cover, output, size = compilers(), report = () => {}, log = () => {}, signal }) {
  const open = new Set(), stopAll = () => { for (const w of open) w.end(); open.clear(); };
  signal?.addEventListener("abort", stopAll);
  const state = { load: 0, files: 0, games: GAMES.map(() => ({ translate: 0, compile: 0, link: 0 })) };
  const show = (change) => { change?.(state); report(state); };
  const aborted = new Promise((_, fail) => signal?.addEventListener("abort", () => fail(new Stop("Stopped."))));
  aborted.catch(() => {});
  try {
    return await Promise.race([aborted, work()]);
  } finally { stopAll(); }

  async function work() {
    for (const game of GAMES) { // first, so a wrong disc is found out at once
      const f = disc.files.find((x) => x.path === game.dol);
      if (!f) throw new Stop(`${game.dol} is missing on this disc.`);
      game.data = (await disc.read(f.at, f.size)).slice();
    }
    const manifest = await (await fetch(new URL("manifest.json", ENGINE))).json();
    const total = Object.values(manifest).reduce((a, b) => a + b, 0);
    let got = 0;
    const load = (name) => fetchPacked(new URL(name, ENGINE), (n) => { got += n; show((s) => { s.load = Math.min(got / total, 1); }); });
    const bytes = async (name) => (await load(name)).arrayBuffer();
    const shared = new Uint8Array(await bytes("shared.bin"));
    const [clang, lld, extras, ...kits] = await Promise.all([load("clang.wasm.gz").then((r) => WebAssembly.compileStreaming(r)),
      load("lld.wasm.gz").then((r) => WebAssembly.compileStreaming(r)), bytes("extras.kit").then((b) => new Kit(b, null)),
      ...GAMES.map((g) => bytes(`${g.kit}.kit`).then((b) => new Kit(b, shared)))]);
    for (const [i, game] of GAMES.entries()) {
      const want = kits[i].info.dol;
      if (await sha256(game.data) !== want.sha256) throw new Stop(`${game.name} on this disc is another revision than the one this port was made from.`);
      const view = new DataView(game.data.buffer);
      for (const [at, word] of want.patches) view.setUint32(at, word);
      if (await sha256(game.data) !== want.patched) throw new Error(`${game.name}: the patched program is not the expected one.`);
    }
    show((s) => { s.load = 1; });
    log(`Ready to build, ${size} compilers side by side.`);

    const pictures = cover ? await cardsFrom(cover) : null;
    let launcher = extras.get("/wiisports-launcher.nro").slice();
    if (pictures) launcher = withCards(launcher, pictures);
    const icon = (game) => (pictures ? pictures.icons[game.icon] : extras.get("/" + game.icon)).slice();

    const pool = new Pool(size, clang, log);
    open.add(pool);
    await Promise.all([copyFiles(), (async () => {
      const rest = [];
      for (const [i, game] of GAMES.entries()) rest.push((await translateGame(i, game)).rest); // one translator at a time: it needs up to 2.5 GB
      await Promise.all(rest);
    })()]);
    await output.add("switch/wiisports-launcher.nro", launcher.length, launcher);
    // The version built here: the launcher compares it with the page's own (launcher/src/update.c).
    const version = await fetch(new URL("../version.json", import.meta.url), { cache: "no-store" })
      .then((r) => (r.ok ? r.arrayBuffer() : null)).then((b) => b && new Uint8Array(b), () => null);
    if (version) await output.add("switch/wiisports-launcher/version.json", version.length, version);
    return output.end();

    // Returns as soon as the translator is done; `rest` is the compiling and linking.
    async function translateGame(i, game) {
      const kit = kits[i], part = state.games[i];
      const translator = new Job((line) => log(`${game.name}: ${line}`));
      open.add(translator);
      const began = performance.now();
      const guess = i ? 420 : 260; // seconds; only for the bar
      const timer = setInterval(() => show(() => { part.translate = 1 - Math.exp(-2.2 * (performance.now() - began) / 1000 / guess); }), 1000);
      const input = kit.pick((p) => p.startsWith("/ws/"));
      let sources;
      try {
        sources = new Map(entries(await translator.run({ job: "translate", nonEabi: kit.info.non_eabi, reloadElision: kit.info.reload_elision ?? "0", files: pack([...entries(input), ["/ws/main.dol", game.data]]) })));
      } finally { clearInterval(timer); translator.end(); open.delete(translator); }
      log(`${game.name}: translated in ${Math.round((performance.now() - began) / 1000)} s`);
      show(() => { part.translate = 1; });

      const common = { headers: kit.pick((p) => /^\/w\/.*(?<!\.(o|a|ld|sym))$/.test(p)) };
      const groups = { data: [], dispatch: [], registration: [], shards: [] };
      const name = (p) => p.slice(p.lastIndexOf("/") + 1);
      const add = (group, kind, path, more = []) => groups[group].push({ kind, path, more });
      const source = (p) => TRANSLATION + p;
      add("data", "data", source("data_sections_init.cpp"));
      add("data", "asm", source("data_sections_init_blobs.S"), [...sources.keys()].filter((p) => p.includes("/data_sections_init_blobs/")));
      add("data", "data", source("guest_symbol_table.cpp"));
      for (const p of [...sources.keys()].sort()) {
        if (!p.endsWith(".cpp")) continue;
        if (p.includes("/base_dispatch/")) add("dispatch", "dispatch", p);
        if (p.includes("/base_registration/")) add("registration", "registration", p);
      }
      // In the translator's own order, as the PC build links them.
      const order = new TextDecoder().decode(sources.get(source("build_shards/shards.cmake"))).matchAll(/base_common\/(shard_[0-9a-f]+)\.cpp/g);
      for (const shard of new Set([...order].map((m) => source(`build_shards/base_common/${m[1]}`)))) add("shards", "shard", `${shard}.cpp`, [`${shard}_traits.h`]);
      const units = Object.values(groups).flat(), weight = (u) => sources.get(u.path).length + 2e5, all = units.reduce((n, u) => n + weight(u), 0);
      let done = 0;
      const compiling = Promise.all(units.map(async (u) => {
        let files = [[u.path, sources.get(u.path)], ...u.more.map((p) => [p, sources.get(p)])];
        let args = ["-resource-dir", "/w/build/tools/llvm/lib/clang/19", ...(kit.info.flags[u.kind] || []), "-c", u.path];
        if (u.kind === "asm") { // written for Windows programs
          const path = "/blobs.s";
          files = [[path, text.encode(new TextDecoder().decode(sources.get(u.path)).replace('.rdata,"dr"', '.rodata,"a",@progbits'))], ...files.slice(1)];
          args = ["--target=aarch64-none-elf", "-mcpu=cortex-a57+crc+crypto", "-c", path];
        }
        u.object = await pool.add(common, args, pack(files));
        done += weight(u);
        for (const p of [u.path, ...u.more]) sources.delete(p);
        show(() => { part.compile = done / all; });
      }));
      const finish = async () => {
        await compiling;
        log(`${game.name}: ${units.length} files compiled`);
        const objects = units.map((u, n) => [`/game/${n}/${name(u.path)}.o`, u.object]);
        const of = (group) => units.flatMap((u, n) => (groups[group].includes(u) ? [objects[n][0]] : []));
        const args = kit.info.link.flatMap((a) => (a === "@shards@" ? ["--start-lib", ...of("shards"), "--end-lib"] : /^@\w+@$/.test(a) ? of(a.slice(1, -1)) : [a]));
        const linker = new Job(log);
        open.add(linker);
        const program = await linker.run({ job: "link", module: lld, args, name: ELF, files: [kit.pick((p) => /^\/w\/.*\.(o|a|ld|sym)$/.test(p)), pack(objects)],
          icon: icon(game), nacp: kit.get("/nro/nacp").slice(), romfs: kit.pick((p) => p.startsWith("/romfs/"), (p) => p.slice(7)) });
        linker.end();
        open.delete(linker);
        await output.add(`switch/${kit.info.nro}.nro`, program.length, program);
        log(`${game.name}: ${kit.info.nro}.nro, ${program.length} bytes`);
        show(() => { part.link = 1; });
      };
      const rest = finish();
      rest.catch(() => {}); // reported when it is waited for
      return { rest };
    }

    async function copyFiles() {
      const plan = [];
      for (const [i, game] of GAMES.entries()) for (const f of disc.files) for (const t of targets(f.path, game)) plan.push([`switch/${kits[i].info.nro}/data/files/${t}`, f]);
      const size = plan.reduce((n, [, f]) => n + f.size, 0);
      let done = 0;
      for (const [i] of GAMES.entries()) {
        const home = `switch/${kits[i].info.nro}/`;
        await output.remove(`${home}data/.kartpad-extraction-complete`);
        for (const [name, data] of [["boot.bin", disc.boot], ["bi2.bin", disc.bi2], ["fst.bin", disc.fst]]) await output.add(`${home}data/sys/${name}`, data.length, data);
        for (const p of Object.keys(extras.info.files)) if (p.startsWith(`/${home}`)) { const b = extras.get(p); await output.add(allowed(p.slice(1)), b.length, b); }
      }
      for (const [path, f] of plan) await output.add(path, f.size, (async function* () {
        for (let at = 0; at < f.size; at += CHUNK) {
          const part = await disc.read(f.at + at, Math.min(CHUNK, f.size - at));
          yield part;
          done += part.length;
          show((s) => { s.files = done / size; });
        }
      })());
      const mark = text.encode("KARTPAD-DVD-EXTRACT-V1\n"); // last, so a half-made folder is never taken for a good one
      for (const [i] of GAMES.entries()) await output.add(`switch/${kits[i].info.nro}/data/.kartpad-extraction-complete`, mark.length, mark);
      show((s) => { s.files = 1; });
      log(`${plan.length} game files copied, ${Math.round(size / 1048576)} MB`);
    }
  }
}
