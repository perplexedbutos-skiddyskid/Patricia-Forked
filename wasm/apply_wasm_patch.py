#!/usr/bin/env python3
"""Adapts the Patricia 5.1 source (src/ folder) for a single-threaded
WebAssembly build.  Usage:  python3 apply_wasm_patch.py path/to/src

Native (non-Emscripten) builds keep working: every change is either guarded
by __EMSCRIPTEN__ or is a plain refactor of the UCI loop.

What it changes
  search.h    tablebase header -> stub on WebAssembly (no Syzygy in the browser)
  nnue.h      INCBIN nets -> loaded from the virtual file system at /nets/
  uci.h       UCI loop split into uci_init() + uci_handle(line);
              run_thread() runs the search directly instead of in a std::thread
  patricia.cpp  extra main() for WebAssembly that exports uci_command()
Also writes wasm_support.h (the tablebase stub).
"""
import pathlib
import sys

src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "src")


def load(name):
    raw = (src / name).read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    return raw.replace("\r\n", "\n"), crlf


def save(name, text, crlf):
    if crlf:
        text = text.replace("\n", "\r\n")
    (src / name).write_bytes(text.encode("utf-8"))


def replace_once(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit(f"PATCH FAILED ({what}): expected 1 match, found {n}")
    return text.replace(old, new)


# ---------------------------------------------------------------- stub header
(src / "wasm_support.h").write_text(r'''#pragma once
// Tablebase stand-in for the WebAssembly build (Syzygy files are not usable in
// a browser page).  Provides only what Patricia uses from fathom/src/tbprobe.h.
#include <cstdint>
#define TB_LOSS 0u
#define TB_BLESSED_LOSS 1u
#define TB_DRAW 2u
#define TB_CURSED_WIN 3u
#define TB_WIN 4u
#define TB_RESULT_FAILED 0xFFFFFFFFu
static unsigned TB_LARGEST = 0;
static inline bool tb_init(const char *) { return false; }
static inline unsigned tb_probe_wdl(uint64_t, uint64_t, uint64_t, uint64_t,
                                    uint64_t, uint64_t, uint64_t, uint64_t,
                                    unsigned, unsigned, unsigned, bool) {
  return TB_RESULT_FAILED;
}
''')

# --------------------------------------------------------------------- search.h
t, crlf = load("search.h")
t = replace_once(
    t,
    '#include "fathom/src/tbprobe.h"\n',
    '#ifdef __EMSCRIPTEN__\n#include "wasm_support.h"\n#else\n'
    '#include "fathom/src/tbprobe.h"\n#endif\n',
    "search.h include")
save("search.h", t, crlf)

# ----------------------------------------------------------------------- nnue.h
t, crlf = load("nnue.h")
old_incbin = ('INCBIN(nnue, "nets/fingolfin.nnue");\n'
              'INCBIN(nnue2, "nets/finarfin.nnue");\n'
              'INCBIN(nnue3, "nets/feanor.nnue");\n')
new_incbin = r'''#ifdef __EMSCRIPTEN__
// WebAssembly has no .incbin: the three nets are preloaded into the virtual
// file system (--preload-file nets@/nets) and read into aligned memory on first
// use.
#include <cstdio>
#include <cstdlib>
#include <emscripten.h>
#ifndef WASM_NET_DIR
#define WASM_NET_DIR "/nets/"
#endif
inline const unsigned char *wasm_load_net(const char *file) {
  std::string path = std::string(WASM_NET_DIR) + file;
  const size_t bytes = (sizeof(NNUE_Params) + 63) / 64 * 64;
  unsigned char *mem = static_cast<unsigned char *>(std::aligned_alloc(64, bytes));
  if (!mem) emscripten_throw_string("out of memory loading the network");
  std::memset(mem, 0, bytes);
  FILE *f = std::fopen(path.c_str(), "rb");
  if (!f) emscripten_throw_string(("network file missing: " + path).c_str());
  const size_t got = std::fread(mem, 1, sizeof(NNUE_Params), f);
  std::fclose(f);
  if (got < sizeof(NNUE_Params) - 63)
    emscripten_throw_string(("network file too short: " + path).c_str());
  return mem;
}
// Each net is loaded once and cached, however often the engine asks for it.
inline const unsigned char *wasm_net(int index, const char *file) {
  static const unsigned char *cache[3] = {nullptr, nullptr, nullptr};
  if (!cache[index]) cache[index] = wasm_load_net(file);
  return cache[index];
}
#define g_nnueData wasm_net(0, "fingolfin.nnue")
#define g_nnue2Data wasm_net(1, "finarfin.nnue")
#define g_nnue3Data wasm_net(2, "feanor.nnue")
#else
''' + old_incbin + '#endif\n'
t = replace_once(t, old_incbin, new_incbin, "nnue.h incbin")
if "#include <string>" not in t:
    t = replace_once(t, "#include <span>\n", "#include <span>\n#include <string>\n",
                     "nnue.h string include")
save("nnue.h", t, crlf)

# ------------------------------------------------------------------------ uci.h
t, crlf = load("uci.h")
old_run = '''  if (thread_info.is_human) {
    s = std::thread(search_human, std::ref(position), std::ref(thread_info));
  }

  else {
    s = std::thread(search_position, std::ref(position), std::ref(thread_info),
                    std::ref(TT));
  }
}'''
new_run = '''#ifdef __EMSCRIPTEN__
  // No threads in this build: search right here.  "stop" is only read after the
  // search has ended, which is fine for "go movetime".
  (void)s;
  if (thread_info.is_human) {
    search_human(position, thread_info);
  } else {
    search_position(position, thread_info, TT);
  }
#else
  if (thread_info.is_human) {
    s = std::thread(search_human, std::ref(position), std::ref(thread_info));
  }

  else {
    s = std::thread(search_position, std::ref(position), std::ref(thread_info),
                    std::ref(TT));
  }
#endif
}'''
t = replace_once(t, old_run, new_run, "uci.h run_thread")

start = t.index("void uci(ThreadInfo &thread_info, Position &position) {")
head = t[:start]
func = t[start:]
loop_open = "  while (getline(std::cin, input)) {\n"
i = func.index(loop_open) + len(loop_open)
tail = "\n  }\n}\n"
if not func.rstrip("\n").endswith(tail.rstrip("\n")):
    sys.exit("PATCH FAILED (uci.h): unexpected end of uci()")
j = func.rstrip("\n").rindex(tail.rstrip("\n"))
body = func[i:j]
if body.count("continue;") != 1:
    sys.exit("PATCH FAILED (uci.h): expected exactly one 'continue;' in the loop")
body = body.replace("continue;", "return;")

new_uci = '''static ThreadInfo *uci_thread_info = nullptr;
static Position *uci_position = nullptr;
static std::thread uci_search_thread;

void uci_init(ThreadInfo &thread_info, Position &position) {
  uci_thread_info = &thread_info;
  uci_position = &position;

  setvbuf(stdout, NULL, _IONBF, 0);

  printf("Patricia Chess Engine, written by Adam Kulju\\n\\n\\n");

  new_game(thread_info, TT);
  set_board(position, thread_info,
            "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1");
}

// Handles one UCI command line.
void uci_handle(const std::string &input) {
  ThreadInfo &thread_info = *uci_thread_info;
  Position &position = *uci_position;
  std::thread &s = uci_search_thread;

  {
''' + body + '''
  }
}

void uci(ThreadInfo &thread_info, Position &position) {
  setvbuf(stdin, NULL, _IONBF, 0);
  uci_init(thread_info, position);

  std::string input;
  while (getline(std::cin, input)) {
    uci_handle(input);
  }
}
'''
save("uci.h", head + new_uci, crlf)

# ------------------------------------------------------------------ patricia.cpp
t, crlf = load("patricia.cpp")
m = t.index("int main(int argc, char *argv[]) {")
wasm_main = r'''#ifdef __EMSCRIPTEN__
#include <emscripten.h>

static std::unique_ptr<ThreadInfo> wasm_thread_info;
static Position wasm_position;

// Called from JavaScript (glue.js) once per UCI command line.
extern "C" EMSCRIPTEN_KEEPALIVE void uci_command(const char *line) {
  uci_handle(line);
}

int main() {
  wasm_thread_info = std::make_unique<ThreadInfo>();
  init_LMR();
  init_bbs();
  uci_init(*wasm_thread_info, wasm_position);
  return 0; // the runtime stays alive; commands arrive through uci_command()
}
#else
'''
t = t[:m] + wasm_main + t[m:].rstrip("\n") + "\n#endif\n"
save("patricia.cpp", t, crlf)

print("Patched OK:", ", ".join(["search.h", "nnue.h", "uci.h", "patricia.cpp"]),
      "+ wasm_support.h")
