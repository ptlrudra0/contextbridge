const DENY = [
  /(^|\.)accounts\.google\.com$/i, /(^|\.)mail\.google\.com$/i,
  /(^|\.)outlook\.live\.com$/i, /(^|\.)paypal\.com$/i,
  /(^|\.)1password\.com$/i, /(^|\.)bitwarden\.com$/i
];
function allowed(url) {
  try { const u = new URL(url); return ['http:', 'https:'].includes(u.protocol) && !DENY.some(r => r.test(u.hostname)); }
  catch { return false; }
}
async function browserLayerOn() {
  // The dashboard is the master switch for every capture layer, including this one.
  try {
    const response = await fetch('http://127.0.0.1:8765/api/layers');
    const data = await response.json();
    return data?.layers?.browser === true;
  } catch { return false; }
}
async function captureTab(tab) {
  if (!tab?.url || !allowed(tab.url)) return;
  if (!(await browserLayerOn())) return;
  const settings = await chrome.storage.local.get(['projectId', 'autoCapture']);
  if (settings.autoCapture !== true || !settings.projectId) return;
  const u = new URL(tab.url);
  const safeUrl = u.origin + u.pathname;
  const body = `Visited page metadata\nDomain: ${u.hostname}\nURL: ${safeUrl}\nPage title: ${(tab.title || '').slice(0, 240)}\nPage content capture is controlled separately in the extension settings.`;
  try {
    await fetch('http://127.0.0.1:8765/api/activity', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({project:settings.projectId, source:'browser-metadata', title:`Visited: ${tab.title || u.hostname}`.slice(0,180), body, tags:'browser,navigation,metadata'})});
  } catch {}
}
async function injectCapture(tabId, tab) {
  if (!tab?.url || !allowed(tab.url)) return;
  if (!(await browserLayerOn())) return;
  try { await chrome.scripting.executeScript({target:{tabId}, files:['content.js']}); } catch {}
}
chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (change.status === 'complete') { captureTab(tab); injectCapture(id, tab); }
});
chrome.tabs.onActivated.addListener(async ({tabId}) => {
  try { const tab = await chrome.tabs.get(tabId); captureTab(tab); injectCapture(tabId, tab); } catch {}
});
chrome.storage.onChanged.addListener(async (changes, area) => {
  if (area !== 'local' || !['projectId','autoContent','autoConversations'].some(k => k in changes)) return;
  try {
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (tab?.id) await injectCapture(tab.id, tab);
  } catch {}
});
