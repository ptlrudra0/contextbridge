# Build status

This file says what has been run, where, and what is still unproven. It is deliberately blunt: a claim
here should be checkable by running one command.

## Working, and exercised by the test suite

- Project-isolated SQLite memory: projects, items, embeddings, search, context packs.
- Explicit cross-project sharing, and revoking a share without deleting the source item.
- MCP server over stdio, eight tools, one process per client.
- CLI: projects, save, search, pack, share, shares, inspect, active project, capture layers, capture.
- Local dashboard over the same file, including the capture-layer switches.
- Fingerprint deduplication for repeated automatic captures.
- Optional Supabase mirror code (project, item and share rows).

`python -m unittest discover -s tests -v` runs 18 tests and passes: 17 core plus one MCP end-to-end test
that drives the real MCP client over stdio.

## Written, and only partly exercised here

- **Capture companion** (`contextbridge/capture.py`). The store write path, the project resolution, the
  layer switches and the CLI are plain Python and are exercised. The Windows parts are not: global hotkey
  registration, the copy keystroke, clipboard read/write through ctypes, foreground window lookup and the
  Tkinter note box. `docs/CAPTURE.md` is the ten-step check for a real PC.
- **Browser extension.** The manifest is valid MV3 and Chrome loads it: the background service worker
  starts and stays registered. The content script's extraction and posting path has not been run against
  live ChatGPT, Claude, Gemini or Perplexity pages, so the selectors are best-effort and may need
  maintenance. Page-visit capture is off until the browser layer is switched on.
- **VS Code / Cursor connector.** `npm install && npx tsc -p ./` compiles clean with strict mode. It has
  not been loaded into an editor, so the commands and the settings round-trip are unproven.

## Cannot be validated without a Windows machine

- Whether Ctrl+Alt+C registers and the message loop delivers the press.
- Whether the injected copy keystroke reaches a given app, and whether the clipboard is restored.
- Whether the note box opens reliably from the hotkey's worker thread.
- Whether the Startup-folder entry survives a reboot.
- The PowerShell profile hook (`install-terminal.ps1`), the foreground-app agent and the hotkey.
- Supabase sync: no project has been created, so the schema and the mirror are unrun.

## Honest limits, stated the same way everywhere

- The hotkey works only where the app allows copying. Protected fields, some remote or virtualised apps,
  canvas-rendered text and apps that block copy will not work.
- Credential filtering is a heuristic, not a guarantee. It checks the source process name and obvious
  secret shapes; it will miss a credential that looks like prose.
- Automatic browser extraction is best-effort: sites change their DOM, and virtualised or inaccessible
  content is not captured.
- No accounts, no multi-device sync, no conflict resolution. The cloud mirror is a one-owner backup.

## Fixed in this branch, from the 2.5 drop

- The dashboard cut captured bodies at 5,000 characters while this file claimed 12,000. It now keeps 12,000.
- `__version__` said 0.1.0 while the package and manifest said 2.5.0. All three say 2.6.0 now.
- `.env.example` defaulted to cloud storage with placeholder values, and `setup-windows.ps1` copies it to
  `.env`, so the documented first run crashed before the dashboard opened. It defaults to local now.
- The README listed seven MCP tools and 14 tests; there are eight and 18.
- The 2.5 drop shipped a `docs/` folder without `sql-wasm.wasm` or the screenshots, which left the browser
  build showing "Could not start ... wasm". The site in this branch is the working one.
