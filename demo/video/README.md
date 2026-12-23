# Demo video: ContextBridge in the browser

`contextbridge-demo.mp4` is a 68-second screen recording of the browser build
(https://ptlrudra0.github.io/contextbridge/) being used for real: a project is
created, two items are saved into it, a second project is created, a search in
that second project finds nothing, and the same search inside the first project
finds the item. Nothing is staged and nothing is mocked.

`contextbridge-demo-silent.mp4` is the same recording without the voiceover.

## What it demonstrates

| On screen | What it shows |
| --- | --- |
| Projects list, then a new project | Each project is its own memory partition |
| Capture screen, two items saved | A constraint and a decision stored into one project |
| Second project, "Showcase" | A separate partition with its own empty store |
| Search "sqlite" in Showcase | No results: another project's text is never loaded |
| Same search in ContextBridge | The item, with its kind and score |

The browser build stores everything in this browser (SQLite in WebAssembly,
data in local storage) and scores with TF-IDF in the page. The MCP server, with
the local embedding model, is the other build; it is not part of this recording.

The site ships with two seeded demo projects (Apollo and Orion) so a first-time
visitor sees a populated screen. The recording leaves them in place and adds its
own two projects; nothing in it claims the seeded projects are real user data.

## Narration

The voiceover script, with the timing each line lands on, is in
[narration.md](narration.md).

## Re-recording

The recording was made with a headless Chrome session driven by a short
Puppeteer script, capturing the page as frames and encoding them with ffmpeg at
1920x1080, 30fps. The captions are burned in with ffmpeg `drawtext` in the app's
own type. No part of the UI was altered for the video.
