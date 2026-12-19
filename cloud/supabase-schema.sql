-- Run in Supabase SQL Editor. Keep this table private; do not expose the service key.
create table if not exists public.contextbridge_records (
  record_type text not null check (record_type in ('project','item','share')),
  id text not null,
  project_id text not null default '',
  payload jsonb not null,
  updated_at timestamptz not null default now(),
  primary key(record_type,id)
);
alter table public.contextbridge_records enable row level security;
-- No anon/authenticated policies: only the local ContextBridge service-role process may access it.
