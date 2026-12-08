-- Gistologiya bot: tables for Supabase.
-- Run once in Supabase -> SQL Editor. Safe to re-run.
-- Every table is prefixed "histo_", so the same Supabase project as the Anatomiya bot can be used.
-- Only the service_role key (SUPABASE_SERVICE_KEY on Render) can read or write them.

create table if not exists public.histo_users (
    telegram_id    bigint primary key,
    username       text default '',
    full_name      text default '',
    lang           text default 'uz',
    is_pro         boolean not null default false,
    is_banned      boolean not null default false,
    pro_granted_at timestamptz,
    created_at     timestamptz not null default now(),
    last_active    timestamptz,
    updated_at     timestamptz not null default now()
);

create table if not exists public.histo_payments (
    id              bigserial primary key,
    telegram_id     bigint not null,
    username        text default '',
    full_name       text default '',
    receipt_file_id text,
    status          text not null default 'pending',   -- pending / approved / rejected
    created_at      timestamptz not null default now(),
    decided_at      timestamptz
);
create index if not exists histo_payments_user_idx on public.histo_payments (telegram_id, status);

create table if not exists public.histo_settings (
    key        text primary key,
    value      jsonb,
    updated_at timestamptz not null default now()
);

create table if not exists public.histo_corrections (
    id              bigserial primary key,
    user_id         bigint default 0,
    user_name       text default '',
    item_type       text default '',
    item_id         integer default 0,
    item_title      text default '',
    correction_text text default '',
    status          text not null default 'pending',
    created_at      timestamptz not null default now()
);

alter table public.histo_users       enable row level security;
alter table public.histo_payments    enable row level security;
alter table public.histo_settings    enable row level security;
alter table public.histo_corrections enable row level security;

revoke all on public.histo_users, public.histo_payments, public.histo_settings, public.histo_corrections
    from anon, authenticated;
grant all on public.histo_users, public.histo_payments, public.histo_settings, public.histo_corrections
    to service_role;
grant usage, select on sequence public.histo_payments_id_seq, public.histo_corrections_id_seq to service_role;
