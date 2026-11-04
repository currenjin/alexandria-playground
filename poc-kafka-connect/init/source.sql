CREATE TABLE public.orders (
    id INTEGER PRIMARY KEY,
    status VARCHAR(32) NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0)
);
INSERT INTO public.orders VALUES (104, 'CREATED', 12000);
CREATE ROLE connect_user WITH LOGIN REPLICATION PASSWORD 'connect_password';
GRANT CONNECT ON DATABASE orders TO connect_user;
GRANT USAGE ON SCHEMA public TO connect_user;
GRANT SELECT ON public.orders TO connect_user;
CREATE PUBLICATION orders_publication FOR TABLE public.orders;
