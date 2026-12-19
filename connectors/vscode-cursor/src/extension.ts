import * as vscode from 'vscode';

function config() { return vscode.workspace.getConfiguration('contextbridge'); }
async function projectId(): Promise<string | undefined> {
  let id = config().get<string>('projectId', '').trim();
  if (!id) { id = (await vscode.window.showInputBox({prompt:'ContextBridge project ID', placeHolder:'prj_…'}))?.trim() || ''; if (id) await config().update('projectId', id, vscode.ConfigurationTarget.Global); }
  return id || undefined;
}
async function send(title:string, body:string, source:string, tags:string) {
  const project = await projectId(); if (!project) return;
  const endpoint = config().get<string>('apiUrl','http://127.0.0.1:8765/api/activity');
  try {
    const response = await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project,title,body,source,tags})});
    const data:any = await response.json(); if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    vscode.window.showInformationMessage(`ContextBridge saved to ${data.project}.`);
  } catch (e:any) { vscode.window.showErrorMessage(`ContextBridge: ${e.message}. Is the dashboard running?`); }
}
export function activate(context:vscode.ExtensionContext) {
  context.subscriptions.push(vscode.commands.registerCommand('contextbridge.setProject', async()=>{const id=await vscode.window.showInputBox({prompt:'Project ID',value:config().get('projectId','')});if(id!==undefined){await config().update('projectId',id.trim(),vscode.ConfigurationTarget.Global);vscode.window.showInformationMessage('ContextBridge project updated.');}}));
  context.subscriptions.push(vscode.commands.registerCommand('contextbridge.captureSelection',async()=>{const editor=vscode.window.activeTextEditor;if(!editor){vscode.window.showWarningMessage('Open an editor and select text first.');return;}const text=editor.document.getText(editor.selection).trim();if(!text){vscode.window.showWarningMessage('Select code or text first.');return;}await send(`Selection from ${vscode.workspace.asRelativePath(editor.document.uri)}`,text,`ide:${vscode.env.appName.toLowerCase()}`,'ide,selected-code');}));
  context.subscriptions.push(vscode.commands.registerCommand('contextbridge.captureFile',async()=>{const editor=vscode.window.activeTextEditor;if(!editor){vscode.window.showWarningMessage('No active file.');return;}const max=config().get<number>('maxFileChars',16000);const text=editor.document.getText().slice(0,max);await send(`File: ${vscode.workspace.asRelativePath(editor.document.uri)}`,text,`ide:${vscode.env.appName.toLowerCase()}`,'ide,file');}));
  context.subscriptions.push(vscode.commands.registerCommand('contextbridge.captureNote',async()=>{const title=await vscode.window.showInputBox({prompt:'Context title'});if(!title)return;const body=await vscode.window.showInputBox({prompt:'Decision, discovery or note'});if(body)await send(title,body,`ide:${vscode.env.appName.toLowerCase()}`,'ide,note');}));
}
export function deactivate() {}
