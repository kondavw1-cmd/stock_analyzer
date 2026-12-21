-- 1. Profile & role table (no passwords stored here)
create table if not exists public.user_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  email text not null unique,
  role text not null default 'viewer' check (role in ('admin', 'trader', 'viewer')),
  is_active boolean not null default true,
  allowed_groups text[] not null default array['Nifty 750', 'Nifty 751-1000'],
  created_at timestamptz not null default now()
);

alter table public.user_profiles enable row level security;

create policy "user_profiles_select_own"
on public.user_profiles
for select
to authenticated
using (auth.uid() = user_id);

-- 2. Auto-provision a default viewer profile when a user is created in Auth
create or replace function public.handle_new_user_profile()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.user_profiles (user_id, email, role, is_active)
  values (new.id, coalesce(new.email, ''), 'viewer', true)
  on conflict (user_id) do nothing;
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
after insert on auth.users
for each row execute function public.handle_new_user_profile();

-- 3. Role lookup helper for RLS policies
create or replace function public.current_user_role()
returns text
language sql
stable
security definer
set search_path = public
as $$
  select role
  from public.user_profiles
  where user_id = auth.uid() and is_active = true;
$$;

-- 4. Example RLS on universe & classification tables (repeat for journal tables)
alter table public.universe_of_750_stocks_scores enable row level security;
alter table public.universe_1000_ex_750_scores enable row level security;
alter table public.stock_classification_4level enable row level security;

create policy "univ_750_select" on public.universe_of_750_stocks_scores
for select to authenticated using (public.current_user_role() in ('admin', 'trader', 'viewer'));

create policy "univ_750_update" on public.universe_of_750_stocks_scores
for update to authenticated
using (public.current_user_role() in ('admin', 'trader'))
with check (public.current_user_role() in ('admin', 'trader'));

create policy "univ_1000_select" on public.universe_1000_ex_750_scores
for select to authenticated using (public.current_user_role() in ('admin', 'trader', 'viewer'));

create policy "univ_1000_update" on public.universe_1000_ex_750_scores
for update to authenticated
using (public.current_user_role() in ('admin', 'trader'))
with check (public.current_user_role() in ('admin', 'trader'));

create policy "cls_select" on public.stock_classification_4level
for select to authenticated using (public.current_user_role() in ('admin', 'trader', 'viewer'));

create policy "cls_write_admin" on public.stock_classification_4level
for all to authenticated
using (public.current_user_role() = 'admin')
with check (public.current_user_role() = 'admin');


update public.user_profiles
set role = 'admin', allowed_groups = array['Nifty 750', 'Nifty 751-1000']
where email = 'your-admin@example.com';