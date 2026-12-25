import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import path from "node:path";

const require = createRequire(import.meta.url);
const here = path.dirname(fileURLToPath(import.meta.url));
const CB = require(path.join(here, "..", "lib.js"));

test("normalizeConfig fills defaults and normalizes URLs/domains", () => {
  const cfg = CB.normalizeConfig({});
  assert.equal(cfg.apiBase, "http://127.0.0.1:8765");
  assert.equal(cfg.paused, false);
  assert.equal(cfg.captureWeb, true);
  assert.equal(cfg.captureYouTube, true);
  assert.equal(cfg.captureAiChat, true);
  assert.equal(cfg.redactSecrets, true);
  assert.deepEqual(cfg.excludedDomains, []);
  assert.equal(cfg.minDwellMs, 4000);
  assert.equal(cfg.minScrollPercent, 60);

  const custom = CB.normalizeConfig({
    apiBase: " https://api.example.com/ ",
    token: " tok ",
    pause: true,
    paused: true,
    captureWeb: false,
    excludedDomains: "https://www.Bank.example.com/path\nmail.example.com, bank.example.com",
    minDwellMs: 999999,
    minScrollPercent: -5,
    maxContentChars: 5,
    redactSecrets: false,
  });
  assert.equal(custom.apiBase, "https://api.example.com");
  assert.equal(custom.token, "tok");
  assert.equal(custom.paused, true);
  assert.equal(custom.captureWeb, false);
  assert.deepEqual(custom.excludedDomains, ["bank.example.com", "mail.example.com"]);
  assert.equal(custom.minDwellMs, 60000);
  assert.equal(custom.minScrollPercent, 0);
  assert.equal(custom.maxContentChars, 1000);
  assert.equal(custom.redactSecrets, false);

  assert.equal(CB.normalizeConfig({ apiBase: "localhost:8765" }).apiBase, "http://localhost:8765");
  assert.equal(CB.normalizeConfig({ minDwellMs: "abc" }).minDwellMs, 4000);
});

test("privacy rules block sensitive hosts, pages, schemes and local hosts", () => {
  assert.equal(CB.shouldCaptureUrl("https://accounts.google.com/signin").reason, "sensitive_site");
  assert.equal(CB.shouldCaptureUrl("https://www.paypal.com/myaccount").reason, "sensitive_site");
  assert.equal(CB.shouldCaptureUrl("https://1password.com/vault").reason, "sensitive_site");
  assert.equal(CB.shouldCaptureUrl("https://chase.com/account").reason, "sensitive_site");
  assert.equal(CB.shouldCaptureUrl("https://docs.example.com/login").reason, "sensitive_page");
  assert.equal(CB.shouldCaptureUrl("https://shop.example.com/checkout/payment").reason, "sensitive_page");
  assert.equal(CB.shouldCaptureUrl("chrome://extensions").reason, "unsupported_scheme");
  assert.equal(CB.shouldCaptureUrl("file:///C:/secret.txt").reason, "unsupported_scheme");
  assert.equal(CB.shouldCaptureUrl("javascript:alert(1)").reason, "unsupported_scheme");
  assert.equal(CB.shouldCaptureUrl("http://localhost:3000/page").reason, "local_host");
  assert.equal(CB.shouldCaptureUrl("http://127.0.0.1:8765/").reason, "local_host");
  assert.equal(CB.shouldCaptureUrl("not a url").reason, "invalid_url");

  const ok = CB.shouldCaptureUrl("https://docs.python.org/3/library/sqlite3.html", { excludedDomains: ["bank.example.com"] });
  assert.equal(ok.ok, true);
  assert.equal(ok.host, "docs.python.org");
  // Local docs hosts are fine, but localhost loops are not.
  assert.equal(CB.shouldCaptureUrl("http://localhost:3000/", { manual: true }).ok, false);
  assert.equal(CB.shouldCaptureUrl("https://docs.python.org/login", { manual: true }).ok, false);
});

test("excluded domains block automatic capture on subdomains, manual can override", () => {
  const excludedDomains = ["example.com", "secret.internal.org"];
  assert.equal(CB.shouldCaptureUrl("https://example.com/page", { excludedDomains }).reason, "excluded_domain");
  assert.equal(CB.shouldCaptureUrl("https://news.example.com/page", { excludedDomains }).reason, "excluded_domain");
  assert.equal(CB.shouldCaptureUrl("https://secret.internal.org/x", { excludedDomains: ["secret.internal.org"] }).reason, "excluded_domain");
  assert.equal(CB.shouldCaptureUrl("https://notexample.com/page", { excludedDomains }).ok, true);
  assert.equal(CB.shouldCaptureUrl("https://example.com/page", { excludedDomains, manual: true }).ok, true);
  assert.equal(CB.shouldCaptureUrl("https://accounts.google.com/x", { excludedDomains, manual: true }).reason, "sensitive_site");
});

test("canonicalizeUrl strips tracking, secrets, fragments and sorts query", () => {
  assert.equal(
    CB.canonicalizeUrl("HTTPS://Docs.Example.com:443/guide/?utm_source=x&b=2&a=1&fbclid=abc#section"),
    "https://docs.example.com/guide?a=1&b=2"
  );
  assert.equal(
    CB.canonicalizeUrl("https://app.example.com/cb?token=secret&access_token=abc&api_key=k&code=123&q=hello%20world"),
    "https://app.example.com/cb?q=hello%20world"
  );
  assert.equal(CB.canonicalizeUrl("https://example.com/"), "https://example.com/");
  assert.equal(CB.canonicalizeUrl("https://example.com/a/?gclid=1"), "https://example.com/a");
  assert.equal(CB.canonicalizeUrl("chrome://extensions/?x=1"), "chrome://extensions/?x=1");
});

test("secret redaction catches credentials and leaves normal text alone", () => {
  const cases = [
    "key sk-proj-abcdefghijklmnopqrstuvwx end",
    "anthropic sk-ant-abcdefghijklmnopqrstuvwx end",
    "aws AKIAIOSFODNN7EXAMPLE end",
    "github ghp_abcdefghijklmnopqrstuvwxyz0123456789 end",
    "github github_pat_11ABCDEFG_abcdefghijklmnopqrstuvwxyz end",
    "slack xoxb-1234567890-abcdefghij end",
    "google AIzaSyA1234567890abcdefghijklmnopqrstuv end",
    // split so the literal never appears in the file; the runtime string is identical
    "stripe " + "sk_" + "live_" + "abcdefghijklmnopqrstuvwx" + " end",
    "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c end",
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789 end",
    "password=hunter2supersecret",
    "api_key: 'abcdef123456'",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
    "card 4111 1111 1111 1111 exp",
  ];
  for (const input of cases) {
    const out = CB.redactSecrets(input);
    assert.ok(out.count >= 1, `expected redaction in: ${input}`);
    assert.ok(out.text.includes("[REDACTED]"), `missing marker for: ${input}`);
    assert.ok(!out.text.includes("4111 1111 1111 1111"));
    assert.ok(!out.text.includes("hunter2supersecret"));
  }
  const safe = CB.redactSecrets("The quick brown fox has 12345 apples and wrote a decision about Postgres.");
  assert.equal(safe.count, 0);
  assert.equal(safe.text, "The quick brown fox has 12345 apples and wrote a decision about Postgres.");
  // Invalid Luhn number is left alone.
  const invalidCard = CB.redactSecrets("order id 4111 1111 1111 1112");
  assert.equal(invalidCard.count, 0);
  // Deep redaction touches nested metadata.
  const deep = CB.redactDeep({ title: "sk-abcdefghijklmnopqrstuvwx", nested: { list: ["password=supersecret", 5] } });
  assert.equal(deep.title, "[REDACTED]");
  assert.equal(deep.nested.list[0], "[REDACTED]");
  assert.equal(deep.nested.list[1], 5);
});

test("YouTube URL helpers parse ids, timestamps and links", () => {
  assert.equal(CB.youtubeVideoId("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s"), "dQw4w9WgXcQ");
  assert.equal(CB.youtubeVideoId("https://youtu.be/dQw4w9WgXcQ?si=x"), "dQw4w9WgXcQ");
  assert.equal(CB.youtubeVideoId("https://www.youtube.com/shorts/abcdef12345"), "abcdef12345");
  assert.equal(CB.youtubeVideoId("https://www.youtube.com/embed/abcdef12345"), "abcdef12345");
  assert.equal(CB.youtubeVideoId("https://www.youtube.com/live/abcdef12345"), "abcdef12345");
  assert.equal(CB.youtubeVideoId("https://www.youtube.com/feed/subscriptions"), "");
  assert.equal(CB.youtubeVideoId("https://youtu.be/"), "");
  assert.equal(CB.youtubeCanonicalUrl("dQw4w9WgXcQ"), "https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  assert.equal(CB.youtubeTimestampLink("dQw4w9WgXcQ", 0), "https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  assert.equal(CB.youtubeTimestampLink("dQw4w9WgXcQ", 83), "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=83s");
  assert.equal(CB.parseTimestamp("1:02:03"), 3723);
  assert.equal(CB.parseTimestamp("2:05"), 125);
  assert.equal(CB.parseTimestamp(95.9), 95);
  assert.equal(CB.parseTimestamp("bad"), 0);
  assert.equal(CB.formatTimestamp(3723), "1:02:03");
  assert.equal(CB.formatTimestamp(83), "1:23");
  assert.equal(CB.formatTimestamp(5), "0:05");
  assert.equal(CB.isYouTubeHost("www.youtube.com"), true);
  assert.equal(CB.isYouTubeHost("music.youtube.com"), true);
  assert.equal(CB.isYouTubeHost("youtube.com.evil.test"), false);
});

test("chat host classification recognises supported providers", () => {
  assert.equal(CB.classifyChatHost("chatgpt.com"), "chatgpt");
  assert.equal(CB.classifyChatHost("chat.openai.com"), "chatgpt");
  assert.equal(CB.classifyChatHost("claude.ai"), "claude");
  assert.equal(CB.classifyChatHost("gemini.google.com"), "gemini");
  assert.equal(CB.classifyChatHost("accounts.google.com"), null);
  assert.equal(CB.classifyChatHost("example.com"), null);
});

test("normalizeTurns and normalizeSegments sanitize adapter output", () => {
  const turns = CB.normalizeTurns([
    { role: "human", text: "We decided on SQLite." },
    { role: "model", content: [{ type: "text", text: "Consider Postgres." }, { text: "Second part" }] },
    { role: "system", text: "ignored" },
    { author: "user", text: "  " },
    { author: "assistant", text: "  reply  with   spaces  " },
  ]);
  assert.deepEqual(turns, [
    { role: "user", text: "We decided on SQLite." },
    { role: "assistant", text: "Consider Postgres. Second part" },
    { role: "assistant", text: "reply with spaces" },
  ]);
  assert.equal(CB.normalizeTurns(turns, 1).length, 1);
  assert.deepEqual(CB.normalizeTurns(null), []);

  const segments = CB.normalizeSegments([
    { t: "0:05", text: "hello   world" },
    { start: 83, text: "second point" },
    { t: "bad", text: "" },
  ]);
  assert.deepEqual(segments, [
    { start: 5, t: "0:05", text: "hello world" },
    { start: 83, t: "1:23", text: "second point" },
  ]);
});

test("buildWebCapture produces a canonical, redacted web payload", () => {
  const payload = CB.buildWebCapture({
    url: "https://Docs.Example.com/guide/?utm_source=test&b=2&a=1#top",
    title: "  Guide to SQLite  ",
    text: "We chose SQLite because it is local.\n\n\n\nPassword=hunter2supersecret",
    description: "A short summary",
    trigger: "scroll",
  });
  assert.equal(payload.source, "chrome-extension");
  assert.equal(payload.source_kind, "web_page");
  assert.equal(payload.url, "https://docs.example.com/guide?a=1&b=2");
  assert.equal(payload.title, "Guide to SQLite");
  assert.equal(payload.metadata.source_app, "docs.example.com");
  assert.equal(payload.metadata.description, "A short summary");
  assert.equal(payload.metadata.captured_via, "contextbridge-extension");
  assert.equal(payload.context.host, "docs.example.com");
  assert.equal(payload.context.path, "/guide");
  assert.equal(payload.context.trigger, "scroll");
  assert.ok(payload.content.includes("[REDACTED]"));
  assert.ok(!payload.content.includes("hunter2supersecret"));
  assert.ok(payload.occurred_at);

  const unredacted = CB.buildWebCapture({ url: "https://example.com/", text: "token sk-abcdefghijklmnopqrstuvwx", redact: false });
  assert.ok(unredacted.content.includes("sk-abcdefghijklmnopqrstuvwx"));
  assert.equal(unredacted.title, "example.com");
  assert.throws(() => CB.buildWebCapture({ url: "https://example.com/", text: "   " }), /text is required/);
});

test("buildSelectionCapture and buildNoteCapture mark manual provenance", () => {
  const selection = CB.buildSelectionCapture({
    url: "https://news.example.com/story?utm_medium=x",
    pageTitle: "Story page",
    selection: "First line of the quote\nSecond line",
    projectId: "proj_123",
  });
  assert.equal(selection.source_kind, "selection");
  assert.equal(selection.title, "First line of the quote");
  assert.equal(selection.url, "https://news.example.com/story");
  assert.equal(selection.requested_project_id, "proj_123");
  assert.equal(selection.metadata.selection, true);
  assert.equal(selection.metadata.page_title, "Story page");
  assert.ok(selection.metadata.tags.includes("selection"));

  const note = CB.buildNoteCapture({
    body: "We decided to cap connections at 20.\nBecause RDS allows 100 total.",
    kind: "decision",
    tags: "db, capacity",
    url: "https://docs.example.com/db",
    pageTitle: "DB docs",
  });
  assert.equal(note.source, "chrome-extension");
  assert.equal(note.source_kind, "note");
  assert.equal(note.metadata.item_kind, "decision");
  assert.deepEqual(note.metadata.tags, ["db", "capacity"]);
  assert.equal(note.title, "We decided to cap connections at 20.");
  assert.equal(note.url, "https://docs.example.com/db");
  assert.ok(!note.requested_project_id);

  const autoNote = CB.buildNoteCapture({ body: "A plain idea", kind: "auto" });
  assert.equal(autoNote.metadata.item_kind, undefined);
  assert.equal(autoNote.url, "");
  assert.throws(() => CB.buildNoteCapture({ body: "  " }), /note body is required/);
});

test("buildYouTubeCapture includes segments, transcript flag and fallback content", () => {
  const withSegments = CB.buildYouTubeCapture({
    videoId: "dQw4w9WgXcQ",
    title: "System design in 10 minutes",
    channel: "Engineering Channel",
    description: "Covers databases and queues",
    currentTime: 83,
    segments: [
      { t: "0:00", text: "Today we talk about databases." },
      { start: 65, text: "Postgres connection pooling matters." },
    ],
  });
  assert.equal(withSegments.source, "youtube");
  assert.equal(withSegments.source_kind, "youtube_video");
  assert.equal(withSegments.url, "https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  assert.equal(withSegments.metadata.video_id, "dQw4w9WgXcQ");
  assert.equal(withSegments.metadata.channel, "Engineering Channel");
  assert.equal(withSegments.metadata.current_time, 83);
  assert.equal(withSegments.metadata.current_time_label, "1:23");
  assert.equal(withSegments.metadata.timestamp_url, "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=83s");
  assert.equal(withSegments.metadata.transcript_available, true);
  assert.equal(withSegments.metadata.segments.length, 2);
  assert.equal(withSegments.metadata.segments[1].start, 65);
  assert.equal(withSegments.content, undefined);

  const noTranscript = CB.buildYouTubeCapture({
    videoId: "dQw4w9WgXcQ",
    title: "Fallback video",
    channel: "Chan",
    description: "",
  });
  assert.equal(noTranscript.metadata.transcript_available, false);
  assert.deepEqual(noTranscript.metadata.segments, []);
  assert.ok(noTranscript.content.includes("Channel: Chan"));
  assert.ok(noTranscript.content.includes("Fallback video"));
  assert.throws(() => CB.buildYouTubeCapture({ videoId: "bad id!" }), /valid videoId/);
});

test("buildAiChatCapture maps providers, turns and conversation ids", () => {
  const chatgpt = CB.buildAiChatCapture({
    provider: "chatgpt",
    url: "https://chatgpt.com/c/abc-123?utm_source=x",
    turns: [
      { role: "user", text: "We decided to use SQLite." },
      { role: "assistant", text: "You could use Postgres instead." },
    ],
  });
  assert.equal(chatgpt.source, "chatgpt");
  assert.equal(chatgpt.source_kind, "ai_conversation");
  assert.equal(chatgpt.url, "https://chatgpt.com/c/abc-123");
  assert.equal(chatgpt.title, "We decided to use SQLite.");
  assert.equal(chatgpt.metadata.conversation_id, "abc-123");
  assert.equal(chatgpt.metadata.turn_count, 2);
  assert.equal(chatgpt.metadata.turns[1].role, "assistant");

  const claude = CB.buildAiChatCapture({
    provider: "claude",
    url: "https://claude.ai/chat/conv-9",
    title: "Custom title",
    turns: [{ role: "human", text: "Question" }, { role: "assistant", text: "Answer with key sk-abcdefghijklmnopqrstuvwx" }],
  });
  assert.equal(claude.source, "claude");
  assert.equal(claude.title, "Custom title");
  assert.equal(claude.metadata.conversation_id, "conv-9");
  assert.ok(claude.metadata.turns[1].text.includes("[REDACTED]"));

  const gemini = CB.buildAiChatCapture({
    provider: "gemini",
    url: "https://gemini.google.com/app/g-77",
    turns: [{ role: "user", text: "Hello" }],
  });
  assert.equal(gemini.metadata.conversation_id, "g-77");
  assert.equal(gemini.title, "Hello");

  assert.throws(() => CB.buildAiChatCapture({ provider: "other", turns: [{ role: "user", text: "x" }] }), /provider must be/);
  assert.throws(() => CB.buildAiChatCapture({ provider: "chatgpt", turns: [] }), /at least one conversation turn/);
});

test("contentSignature is deterministic and changes with content", () => {
  const base = CB.buildWebCapture({ url: "https://example.com/a", title: "A", text: "Some page content long enough." });
  const same = CB.buildWebCapture({ url: "https://example.com/a", title: "A", text: "Some page content long enough." });
  const changed = CB.buildWebCapture({ url: "https://example.com/a", title: "A", text: "Different content appears now." });
  const otherUrl = CB.buildWebCapture({ url: "https://example.com/b", title: "A", text: "Some page content long enough." });
  assert.equal(CB.contentSignature(base), CB.contentSignature(same));
  assert.notEqual(CB.contentSignature(base), CB.contentSignature(changed));
  assert.notEqual(CB.contentSignature(base), CB.contentSignature(otherUrl));
  assert.ok(CB.contentSignature(base).startsWith("sig_"));

  const turn1 = CB.buildAiChatCapture({ provider: "claude", url: "https://claude.ai/chat/1", turns: [{ role: "user", text: "one" }] });
  const turn2 = CB.buildAiChatCapture({ provider: "claude", url: "https://claude.ai/chat/1", turns: [{ role: "user", text: "one" }, { role: "assistant", text: "two" }] });
  assert.notEqual(CB.contentSignature(turn1), CB.contentSignature(turn2));
  const yt1 = CB.buildYouTubeCapture({ videoId: "dQw4w9WgXcQ", title: "V", segments: [{ t: "0:00", text: "alpha" }] });
  const yt2 = CB.buildYouTubeCapture({ videoId: "dQw4w9WgXcQ", title: "V", segments: [{ t: "0:00", text: "alpha" }, { t: "0:10", text: "beta" }] });
  assert.notEqual(CB.contentSignature(yt1), CB.contentSignature(yt2));
});
