"""Deployment-only Lambda. The web identity cannot read the RDS master secret."""
import json
import os
import secrets
from pathlib import Path

from storage import connect_pg


def migrate(conn, password):
    cursor = conn.cursor()
    cursor.execute("SELECT pg_advisory_xact_lock(88729)")
    cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
    cursor.execute("REVOKE ALL ON DATABASE cloudscale FROM PUBLIC")
    cursor.execute(Path(__file__).with_name("schema.sql").read_text())
    # Pass the password as a bound value. Never include it in a logged SQL string.
    cursor.execute("SELECT set_config('cloudscale.password', %s, true)", (password,))
    cursor.execute("""
      DO $block$
      BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'cs_app') THEN
          CREATE ROLE cs_app LOGIN;
        END IF;
        EXECUTE format('ALTER ROLE cs_app PASSWORD %L', current_setting('cloudscale.password'));
      END $block$;
      ALTER ROLE cs_app SET statement_timeout = '4s';
      GRANT CONNECT ON DATABASE cloudscale TO cs_app;
      GRANT USAGE ON SCHEMA public TO cs_app;
      GRANT SELECT, INSERT ON public.events TO cs_app;
      CREATE OR REPLACE FUNCTION public.prune_events() RETURNS trigger
      LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $f$
      BEGIN
        DELETE FROM public.events WHERE happened < extract(epoch FROM now())::bigint - 86400;
        RETURN NULL;
      END; $f$;
      REVOKE ALL ON FUNCTION public.prune_events() FROM PUBLIC;
      CREATE OR REPLACE TRIGGER prune AFTER INSERT ON public.events
        FOR EACH ROW WHEN (random() < 0.01) EXECUTE FUNCTION public.prune_events();
    """)
    conn.commit()


def handler(event, context):
    import boto3
    client = boto3.client("secretsmanager")
    app_id = os.environ["APP_SECRET"]
    master = json.loads(client.get_secret_value(SecretId=os.environ["MASTER_SECRET"])["SecretString"])
    if client.describe_secret(SecretId=app_id).get("VersionIdsToStages"):
        password = client.get_secret_value(SecretId=app_id)["SecretString"]
    else:
        password = secrets.token_urlsafe(36)
        client.put_secret_value(SecretId=app_id, SecretString=password)
    conn = connect_pg(master["username"], master["password"])
    try:
        migrate(conn, password)
    finally:
        conn.close()
    return {"schema": 1}
