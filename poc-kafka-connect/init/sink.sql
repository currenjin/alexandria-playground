CREATE ROLE sink_user WITH LOGIN PASSWORD 'sink_password';
GRANT CONNECT ON DATABASE projection TO sink_user;
GRANT USAGE, CREATE ON SCHEMA public TO sink_user;
