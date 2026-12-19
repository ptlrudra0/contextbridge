# Capture companion: ten-step check on a real Windows PC

Everything below is a step you run and a result you should see. If a step does not look like the
result, stop there and say which step, because the next one builds on it.

Run these in PowerShell, in the project folder, after `python -m pip install -e .`.

**Step 1 - install and check the machine.**

```powershell
python -m pip install -e .
contextbridge capture-status
```

Expect JSON with `"platform": "windows"`, `"can_run": true`, `"hotkey_available": true`, and the four
layers with only `timeline` and `hotkey` on. If `hotkey_available` is `false`, another app owns
Ctrl+Alt+C; pick another with `$env:CONTEXTBRIDGE_HOTKEY = "ctrl+alt+v"` and run the command again.

**Step 2 - create a project and set it active.**

```powershell
contextbridge new-project "Apollo" -d "Backend API"
contextbridge use-project "Apollo"
contextbridge active-project
```

Expect the project id printed, then `Apollo  prj_...` from the last command. Capture never asks which
project again.

**Step 3 - save one item without touching the screen.**

```powershell
contextbridge capture --text "Pool capped at 20 connections per pod" --project Apollo
```

Expect a JSON item with `"kind": "note"` and a body containing your text. This proves the write path
and the store without any Windows-specific code.

**Step 4 - start the companion.**

```powershell
python -m contextbridge.capture
```

Expect: `ContextBridge capture is running. Hotkey ctrl+alt+c. Project Apollo. Ctrl+C stops it.`
Leave this window open for the rest of the test.

**Step 5 - the timeline layer.**

Click into Notepad, then into your browser, then back to this PowerShell window.

Expect, within about five seconds of each switch, new items in the dashboard under Apollo with kind
`activity` and tags `timeline`. They contain the app name and window title and nothing else.
`contextbridge inspect` lists them too.

**Step 6 - the hotkey with a selection.**

Select a sentence in Notepad (or any page in your browser), then press **Ctrl+Alt+C**.

Expect a line in `~\.contextbridge\capture.log` ending `saved itm_... from selection`. In the dashboard,
open Apollo: the item is titled `Selection from notepad.exe: ...` and holds the text you selected. Your
clipboard still holds whatever it held before: the companion only reads it.

**Step 7 - the hotkey with no selection.**

Click on the desktop so nothing is selected, make sure the clipboard holds some text, press
**Ctrl+Alt+C** again.

Expect `from clipboard` in the log and the clipboard text saved with the app you were in.

**Step 8 - the hotkey with nothing to capture.**

Copy nothing: clear the clipboard (select text in Notepad, Ctrl+X, then press Escape). Press
**Ctrl+Alt+C**.

Expect a small window titled `ContextBridge capture` with a project dropdown and a text box. Type a
sentence, press **Enter**. Expect the window to close and the note to appear in Apollo.

**Step 9 - the clipboard layer, and its two refusals.**

```powershell
contextbridge layer clipboard on
```

Copy a paragraph from a normal web page. Expect it saved with the source app. Now copy a line that
looks like a key (`sk-` followed by 20+ characters) and copy a password out of your password manager.
Expect both to be skipped, with `clipboard skipped: ...` in the log and nothing new in the dashboard.

Turn it back off unless you want it running: `contextbridge layer clipboard off`.

**Step 10 - the browser layer.**

Start the dashboard (`contextbridge serve`), open it, go to **Capture**, and switch the **Browser
extension** layer on. Load `extension/` unpacked in Chrome (`chrome://extensions`, Developer mode,
Load unpacked). Open the extension popup, pick Apollo, tick **Capture page content**. Visit an article
page. Expect a `Page: ...` item in Apollo within a few seconds. Visit a sign-in page: nothing is saved.

Then `contextbridge capture-install` and reboot if you want it at login. To undo:
`contextbridge capture-uninstall`.

## What this cannot prove on a machine without Windows

- Whether Ctrl+Alt+C registers and the message loop delivers it (step 6).
- Whether the copy keystroke reaches a given app, and whether the clipboard is restored (steps 6-7).
- Whether the Tkinter box opens on the main thread's worker (step 8).
- Whether the Startup folder entry survives a reboot (step 10).
- Whether Chrome loads the extension and the content script matches today's DOM (step 10).

Those five are the whole of the Windows-only risk. Everything else in steps 1-5 and 9 is plain Python
and is exercised by the test suite.
