create table if not exists purchase_order (
 id text primary key, supplier text not null, currency text not null, lines jsonb not null
);
create table if not exists receipt (
 po text not null references purchase_order, sku text not null, units integer not null check(units>=0),
 primary key(po,sku)
);
create table if not exists document (
 id uuid primary key, filename text not null, pdf bytea not null,
 state text not null default 'QUEUED', attempts integer not null default 0,
 available_at timestamptz not null default now(), created_at timestamptz not null default clock_timestamp(),
 extracted jsonb, findings jsonb, failure text, reviewer text, decision_note text, decided_at timestamptz
);
create index if not exists document_queue on document(available_at) where state in ('QUEUED','PROCESSING');
create table if not exists invoice_identity (
 supplier text not null, number text not null, first_document uuid not null references document,
 primary key(supplier,number)
);

alter table purchase_order add column if not exists revision bigint not null default 1;
alter table receipt add column if not exists revision bigint not null default 1;
alter table document add column if not exists review_version bigint not null default 1;
alter table document add column if not exists review_basis jsonb;
