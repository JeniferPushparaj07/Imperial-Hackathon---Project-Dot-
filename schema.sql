-- Run in Supabase SQL editor
create table menu (
  id bigint generated always as identity primary key,
  date date not null default current_date,
  name text not null,
  price numeric not null,
  unit text default 'item',
  stock int default 100
);
create table offers (
  tier text primary key check (tier in ('new','regular','rare')),
  discount_pct numeric not null default 0,
  text text
);
create table customers (
  phone text primary key,
  name text,
  orders_count int default 0,
  last_order_at timestamptz,
  hi_streak int default 0,
  muted boolean default false
);
create table orders (
  id bigint generated always as identity primary key,
  phone text references customers(phone),
  items jsonb,
  notes text,
  total numeric,
  slot text,
  fulfillment_type text default 'pickup',
  status text default 'awaiting_slot', -- awaiting_slot | NEW | ACCEPTED | READY | DONE | REJECTED
  rejection_reason text,
  created_at timestamptz default now()
);

-- demo data
insert into offers values ('new', 5, 'welcome gift'), ('regular', 10, 'loyalty thanks'), ('rare', 15, 'we missed you');
insert into menu (name, price, unit) values
  ('Red roses bouquet', 25, 'bouquet'),
  ('Peonies bouquet', 40, 'bouquet'),
  ('Tulips bunch', 12, 'bunch'),
  ('Greeting card', 3, 'card');
