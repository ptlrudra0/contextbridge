/* ContextBridge browser intelligence connector.
 * Opt-in capture only. Never reads editable controls, passwords, clipboard, or keystrokes.
 */
(() => {
  if (globalThis.__contextBridgeObserverV25) return;
  globalThis.__contextBridgeObserverV25 = true;
  const API = 'http://127.0.0.1:8765';
  const DENY_HOST = [
    /(^|\.)accounts\.google\.com$/i, /(^|\.)mail\.google\.com$/i,
    /(^|\.)outlook\.(live|office)\.com$/i, /(^|\.)paypal\.com$/i,
    /(^|\.)stripe\.com$/i, /(^|\.)1password\.com$/i,
    /(^|\.)bitwarden\.com$/i, /(^|\.)lastpass\.com$/i,
    /(^|\.)icloud\.com$/i, /(^|\.)bank[a-z0-9.-]*$/i
  ];
  const DENY_PATH = /\/(login|signin|sign-in|checkout|payment|billing|account\/security)(\/|$)/i;
  const AI_HOSTS = [/^(www\.)?chatgpt\.com$/i, /^(www\.)?claude\.ai$/i,
    /^gemini\.google\.com$/i, /^(www\.)?perplexity\.ai$/i];
  let lastFingerprint = '';
  let timer = null;
  let observer = null;
  let stopped = false;

  function allowed() {
    return ['http:', 'https:'].includes(location.protocol) &&
      !DENY_HOST.some(r => r.test(location.hostname)) && !DENY_PATH.test(location.pathname);
  }
  function cleanText(value, limit = 12000) {
    return (value || '').replace(/\u0000/g, '').replace(/[\t ]+\n/g, '\n')
      .replace(/\n{3,}/g, '\n\n').trim().slice(0, limit);
  }
  function visibleText(root) {
    if (!root) return '';
    const clone = root.cloneNode(true);
    clone.querySelectorAll('script,style,noscript,svg,button,input,textarea,select,nav,footer,header,[contenteditable="true"],[role="textbox"],[aria-hidden="true"],[data-testid*="toolbar"],[data-testid*="composer"]').forEach(n => n.remove());
    return cleanText(clone.innerText || clone.textContent || '');
  }
  function extract() {
    const host = location.hostname;
    const isAI = AI_HOSTS.some(r => r.test(host));
    let body = '';
    if (isAI) {
      const selectors = host.includes('chatgpt.com')
        ? ['[data-message-author-role]']
        : host.includes('claude.ai')
          ? ['[data-testid*="conversation-turn"]', '[data-testid*="chat-message"]']
          : host.includes('gemini.google.com')
            ? ['user-query', 'model-response', '[data-message-author-role]']
            : ['[data-testid*="thread"] [class*="prose"]', 'main article'];
      const nodes = selectors.flatMap(sel => [...document.querySelectorAll(sel)]);
      const unique = [...new Set(nodes)];
      body = unique.map(visibleText).filter(t => t.length > 2).join('\n\n');
      if (!body) body = visibleText(document.querySelector('main'));
    } else {
      const root = document.querySelector('article') || document.querySelector('main') || document.body;
      body = visibleText(root);
    }
    body = cleanText(body);
    if (body.length < 180) return null;
    const url = new URL(location.href);
    return {
      source: isAI ? `ai-auto:${host}` : `web-auto:${host}`,
      kind: isAI ? 'ai-conversation' : 'web-page',
      title: cleanText(document.title || host, 180),
      body,
      url: `${url.origin}${url.pathname}`
    };
  }
  let masterOn = null;
  let masterChecked = 0;
  async function browserLayerOn() {
    if (masterOn !== null && Date.now() - masterChecked < 30000) return masterOn;
    try {
      const response = await fetch(`${API}/api/layers`);
      const data = await response.json();
      masterOn = data?.layers?.browser === true;
    } catch { masterOn = false; }
    masterChecked = Date.now();
    return masterOn;
  }
  async function capture() {
    if (stopped || !allowed()) return;
    if (!(await browserLayerOn())) return;
    const settings = await chrome.storage.local.get(['projectId', 'autoContent', 'autoConversations']);
    const isAI = AI_HOSTS.some(r => r.test(location.hostname));
    if (!settings.projectId || (isAI ? settings.autoConversations !== true : settings.autoContent !== true)) return;
    const item = extract();
    if (!item) return;
    const fingerprint = `${item.source}|${item.url}|${item.body}`;
    if (fingerprint === lastFingerprint) return;
    try {
      const response = await fetch(`${API}/api/activity`, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({project: settings.projectId,
          title: `${item.kind === 'ai-conversation' ? 'Conversation' : 'Page'}: ${item.title}`,
          body: `${item.body}\n\nSource: ${item.url}`, source: item.source,
          tags: `automatic,browser,${item.kind}`})
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      lastFingerprint = fingerprint;
    } catch (error) { console.warn('ContextBridge capture will retry:', error); }
  }
  function scheduleCapture() {
    clearTimeout(timer);
    timer = setTimeout(capture, 2200);
  }
  if (!allowed()) return;
  scheduleCapture();
  observer = new MutationObserver(scheduleCapture);
  observer.observe(document.documentElement, {subtree: true, childList: true, characterData: true});
  setTimeout(() => { stopped = true; observer?.disconnect(); }, 30 * 60 * 1000);
})();
