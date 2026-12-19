# ContextBridge VS Code / Cursor connector

This is a VS Code-compatible extension and can be installed in Cursor. It is deliberately user-triggered: it does not watch files, collect prompts, or upload editor contents in the background.

## Build and install
1. Install Node.js 18+ and npm.
2. In this folder run `npm install`, then `npm run compile`.
3. Package with `npx @vscode/vsce package` (install `@vscode/vsce` if prompted).
4. In VS Code use **Extensions: Install from VSIX...**. In Cursor use **Extensions: Install from VSIX...**.
5. Set `contextbridge.projectId` in settings, or run **ContextBridge: Select Project**.
6. Keep the ContextBridge dashboard running at `127.0.0.1:8765`.

Commands: Capture Selected Code, Capture Current File, Save a Context Note, Select Project. Current-file capture is capped by `contextbridge.maxFileChars`. Review the selected file before capture; do not capture secrets, credentials, or private keys.
