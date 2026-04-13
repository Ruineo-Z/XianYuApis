create extension if not exists pgcrypto;

create table if not exists public.messages (
    id uuid primary key default gen_random_uuid(),
    cid text not null,
    sender_user_id text not null,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    item_id text,
    created_at timestamptz not null default now()
);

create index if not exists idx_messages_sender_user_id on public.messages (sender_user_id);
create index if not exists idx_messages_created_at on public.messages (created_at);
