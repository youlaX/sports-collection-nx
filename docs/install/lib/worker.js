// The heavy work, away from the page: translate a game to C++, compile a file, link the program.
// Each worker does one kind of job. Files travel as one block of bytes with an index: see pack() in files.js.
import { entries, pack } from "./files.js";
import { nro } from "./nro.js";

const OUT = "/ws/private/self-build/translation";
let setup = null;

// A fresh copy of a compiler for every job: its memory starts clean, like a new process.
async function tool(name, module, args, files, output) {
  const lines = [];
  const { default: create } = await import(new URL(`../engine/${name}.js`, import.meta.url));
  const it = await create({
    thisProgram: name === "lld" ? "ld.lld" : name,
    instantiateWasm: (imports, done) => { WebAssembly.instantiate(module, imports).then((i) => done(i, module)); return {}; },
    print: (l) => lines.push(l), printErr: (l) => lines.push(l),
  });
  for (const part of files) for (const [path, data] of entries(part)) {
    it.FS.mkdirTree(path.slice(0, path.lastIndexOf("/")) || "/");
    it.FS.writeFile(path, data);
  }
  const code = it.callMain(args);
  if (code) throw new Error(`${name} stopped with ${code}:\n${lines.slice(0, 12).join("\n")}`);
  return it.FS.readFile(output);
}

const jobs = {
  // What every following compile job shares: the compiler and the headers.
  setup(data) { setup = data; return []; },

  async compile({ args, files }) {
    const object = await tool("clang", setup.module, [...args, "-o", "/out.o"], [setup.headers, files], "/out.o");
    return [object, [object.buffer]];
  },

  async link({ module, args, files, name, icon, romfs, nacp }) {
    const elf = await tool("lld", module, [...args, "-o", `/${name}.elf`], files, `/${name}.elf`);
    const program = nro(elf, { icon, nacp, files: new Map(entries(romfs)) });
    return [program, [program.buffer]];
  },

  async translate({ files, nonEabi, reloadElision }) {
    for (const k of ["log", "info", "warn", "error"]) console[k] = (...a) => postMessage({ log: a.join(" ") });
    const { dotnet } = await import(new URL("../engine/translator/dotnet.js", import.meta.url));
    // The jiterpreter compiles small pieces on the fly, which fails over 2 GB; nearly everything is compiled already.
    const { getAssemblyExports, getConfig, Module } = await dotnet
      .withRuntimeOptions(["traces", "interp-entry", "jit-call"].map((x) => `--no-jiterpreter-${x}-enabled`))
      .withEnvironmentVariable("KARTPAD_RELOAD_ELISION", reloadElision)
      .withEnvironmentVariable("WSPORTS_NO_RANGES", "0").withEnvironmentVariable("WEB_NON_EABI", nonEabi).create();
    const bridge = (await getAssemblyExports(getConfig().mainAssemblyName)).TranslatorWeb.Bridge, disk = Module.FS;
    for (const [path, data] of entries(files)) { disk.mkdirTree(path.slice(0, path.lastIndexOf("/"))); disk.writeFile(path, data); }
    if (bridge.Build()) throw new Error("The game's code could not be translated. The details say why.");
    const list = (folder) => disk.readdir(folder).filter((n) => n[0] !== ".").map((n) => `${folder}/${n}`);
    const keep = [...["build_shards/base_common", "build_shards/base_dispatch", "build_shards/base_registration", "data_sections_init_blobs"].flatMap((d) => list(`${OUT}/${d}`)),
      `${OUT}/data_sections_init.cpp`, `${OUT}/data_sections_init_blobs.S`, `${OUT}/guest_symbol_table.cpp`, `${OUT}/build_shards/shards.cmake`];
    postMessage({ log: `${Math.round(Module.HEAPU8.length / 1048576)} MB of memory used` });
    const out = pack(keep.map((p) => [p, disk.readFile(p)]));
    return [out, [out.data.buffer]];
  },
};

// Not "onmessage =": .NET takes a worker that has one for a thread of its own, and waits for ever.
addEventListener("message", async ({ data }) => {
  try {
    const [result, moved = []] = await jobs[data.job](data);
    postMessage({ result }, moved);
  } catch (e) {
    postMessage({ error: String(e?.message ?? e) });
  }
});
