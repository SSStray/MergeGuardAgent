CREATE EXTENSION IF NOT EXISTS vector;

-- Isolate Langfuse migrations from DevAgent's tables on the same PostgreSQL server.
SELECT 'CREATE DATABASE langfuse' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'langfuse')\gexec
