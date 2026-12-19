(async()=>{
 const projectSelect=document.getElementById('project');
 const saved=await chrome.storage.local.get(['projectId','autoCapture','autoContent','autoConversations']);
 document.getElementById('auto').checked=saved.autoCapture===true;
 document.getElementById('autoContent').checked=saved.autoContent===true;
 document.getElementById('autoConversations').checked=saved.autoConversations===true;
 try {
  const layers=await fetch('http://127.0.0.1:8765/api/layers').then(r=>r.json());
  if(layers?.layers?.browser!==true) document.getElementById('master').hidden=false;
 } catch(e){}
 try {
  const ps=await fetch('http://127.0.0.1:8765/api/projects').then(r=>r.json());
  projectSelect.innerHTML=ps.map(p=>`<option value="${p.id}">${p.name}</option>`).join('')||'<option value="">Create a project in dashboard first</option>';
  if(saved.projectId) projectSelect.value=saved.projectId;
  if(!projectSelect.value&&ps.length) projectSelect.value=ps[0].id;
 } catch(e){projectSelect.innerHTML='<option value="">Start ContextBridge dashboard first</option>';}
 const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
 document.getElementById('title').value=tab?.title||'';
 try{const [r]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:()=>({selected:window.getSelection()?.toString()||''})});document.getElementById('body').value=r.result.selected;}catch(e){}
 async function saveSettings(){await chrome.storage.local.set({projectId:projectSelect.value,autoCapture:document.getElementById('auto').checked,autoContent:document.getElementById('autoContent').checked,autoConversations:document.getElementById('autoConversations').checked});}
 for(const id of ['auto','autoContent','autoConversations']) document.getElementById(id).onchange=saveSettings;
 projectSelect.onchange=saveSettings; await saveSettings();
 document.getElementById('save').onclick=async()=>{const status=document.getElementById('status');try{await saveSettings();const payload={project:projectSelect.value,title:document.getElementById('title').value,body:document.getElementById('body').value,url:tab.url};const res=await fetch('http://127.0.0.1:8765/api/capture',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const data=await res.json();if(!res.ok)throw Error(data.error||'Save failed');status.textContent='Saved to '+data.project;}catch(e){status.textContent=e.message;}};
})();
