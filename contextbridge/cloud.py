"""Optional Supabase cloud mirror for a single-owner ContextBridge instance.

The service-role key is used only by the local Python process and must never be
placed in the browser extension. The local SQLite database remains a cache and
offline queue; records are mirrored to a private Supabase table.
"""
from __future__ import annotations
import json, os, urllib.request, urllib.error
from .store import Store, _pack, _now

class CloudMirrorStore(Store):
    def __init__(self, path=None, embedder=None):
        self.cloud_url = os.environ.get('CONTEXTBRIDGE_SUPABASE_URL','').rstrip('/')
        self.cloud_key = os.environ.get('CONTEXTBRIDGE_SUPABASE_SERVICE_KEY','')
        if not self.cloud_url or not self.cloud_key:
            raise RuntimeError('Cloud memory selected but CONTEXTBRIDGE_SUPABASE_URL and CONTEXTBRIDGE_SUPABASE_SERVICE_KEY are not configured. See cloud/supabase-schema.sql.')
        super().__init__(path, embedder)
        self.sync_from_cloud()
        self.sync_to_cloud()

    def _request(self, method, rows=None):
        url = self.cloud_url + '/rest/v1/contextbridge_records'
        if method == 'GET': url += '?select=record_type,id,payload&limit=10000'
        else: url += '?on_conflict=record_type,id'
        body = None if rows is None else json.dumps(rows).encode()
        req = urllib.request.Request(url, data=body, method=method, headers={
            'apikey': self.cloud_key, 'Authorization': 'Bearer '+self.cloud_key,
            'Content-Type':'application/json', 'Prefer':'resolution=merge-duplicates,return=minimal'
        })
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'Supabase {e.code}: {e.read().decode(errors="replace")[:500]}') from e

    def _delete_remote(self, record_type, record_id):
        url = self.cloud_url + '/rest/v1/contextbridge_records?record_type=eq.' + record_type + '&id=eq.' + record_id
        req = urllib.request.Request(url, method='DELETE', headers={'apikey':self.cloud_key,'Authorization':'Bearer '+self.cloud_key,'Prefer':'return=minimal'})
        try:
            with urllib.request.urlopen(req, timeout=15) as r: r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'Supabase delete {e.code}: {e.read().decode(errors="replace")[:500]}') from e

    def sync_to_cloud(self):
        con = self._con()
        try:
            rows=[]
            for typ, table in [('project','projects'),('item','items'),('share','shares')]:
                for r in con.execute(f'SELECT * FROM {table}').fetchall():
                    payload=dict(r)
                    rows.append({'record_type':typ,'id':payload['id'],'project_id':payload.get('project_id') or payload.get('from_project_id') or '', 'payload':payload})
            remote = self._request('GET') or []
            local_keys = {(r['record_type'], r['id']) for r in rows}
            for old in remote:
                key = (old['record_type'], old['id'])
                if key not in local_keys: self._delete_remote(*key)
            if rows: self._request('POST', rows)
            return len(rows)
        finally: con.close()

    def sync_from_cloud(self):
        records=self._request('GET') or []
        con=self._con()
        try:
            # Restore projects before dependent items/shares.
            for rec in records:
                if rec['record_type']!='project': continue
                p=rec['payload']; con.execute('INSERT OR IGNORE INTO projects(id,name,description,created_at) VALUES(?,?,?,?)',(p['id'],p['name'],p.get('description',''),p['created_at']))
            for rec in records:
                if rec['record_type']!='item': continue
                p=rec['payload']
                con.execute('INSERT OR IGNORE INTO items(id,project_id,kind,title,body,tags,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',(p['id'],p['project_id'],p['kind'],p['title'],p['body'],p.get('tags',''),p['created_at'],p.get('updated_at',p['created_at'])))
            for rec in records:
                if rec['record_type']!='share': continue
                p=rec['payload']
                con.execute('INSERT OR IGNORE INTO shares(id,item_id,from_project_id,to_project_id,note,created_at) VALUES(?,?,?,?,?,?)',(p['id'],p['item_id'],p['from_project_id'],p['to_project_id'],p.get('note',''),p['created_at']))
            con.commit()
        finally: con.close()
        self.ensure_index()

    def create_project(self,*a,**kw):
        r=super().create_project(*a,**kw); self.sync_to_cloud(); return r
    def save_item(self,*a,**kw):
        r=super().save_item(*a,**kw); self.sync_to_cloud(); return r
    def share_item(self,*a,**kw):
        r=super().share_item(*a,**kw); self.sync_to_cloud(); return r
    def unshare_item(self,*a,**kw):
        r=super().unshare_item(*a,**kw); self.sync_to_cloud(); return r


def make_store(path=None):
    mode=os.environ.get('CONTEXTBRIDGE_STORAGE','local').lower()
    if mode=='cloud': return CloudMirrorStore(path)
    return Store(path)
