-- Sibillo 0.1.0
--
-- PostgreSQL database dump
--

\restrict oCkA7PWZAuXhQeXKb28cOmmdlykS6pw5SFJLVcHZRlQ4LOSU40U1ptvS7CswmXy

-- Dumped from database version 17.12 (Debian 17.12-1.pgdg13+1)
-- Dumped by pg_dump version 17.12 (Debian 17.12-1.pgdg13+1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: abandoned_runs(integer); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.abandoned_runs(hours integer) RETURNS TABLE(run_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT r.id, r.tenant_id, r.owner_id FROM public.runs r
      WHERE (r.status IN ('queued', 'running') OR (r.status = 'cancelled' AND r.finished_at IS NULL))
        AND r.created_at < now() - make_interval(hours => $1)
    $_$;


ALTER FUNCTION public.abandoned_runs(hours integer) OWNER TO sibillo_owner;

--
-- Name: account_storage(uuid); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.account_storage(user_id uuid) RETURNS TABLE(kind text, id uuid)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      target public.users%ROWTYPE;
    BEGIN
      SELECT * INTO target FROM public.users u WHERE u.id = $1 AND u.tenant_id = public.app_tenant_id();
      IF target.id IS NULL THEN
        RAISE EXCEPTION 'the tenant has no such user' USING ERRCODE = 'no_data_found';
      END IF;
      IF NOT public.app_is_tenant_admin() OR target.id = public.app_user_id() OR target.instance_admin
         OR target.disabled_at IS NULL THEN
        RAISE EXCEPTION 'only a tenant admin deletes a disabled account of another user, never an instance admin''s'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF EXISTS (
        SELECT 1 FROM public.runs r
        WHERE r.tenant_id = target.tenant_id AND r.owner_id = target.id AND r.status IN ('queued', 'running')
      ) THEN
        RAISE EXCEPTION 'a run of the account is in progress' USING ERRCODE = 'object_in_use';
      END IF;
      RETURN QUERY
        SELECT 'conversation'::text, c.id FROM public.conversations c
        WHERE c.tenant_id = target.tenant_id AND c.owner_id = target.id
        UNION ALL
        SELECT 'run'::text, r.id FROM public.runs r WHERE r.tenant_id = target.tenant_id AND r.owner_id = target.id
        UNION ALL
        SELECT 'firing'::text, f.id FROM public.task_firings f
        WHERE f.tenant_id = target.tenant_id AND f.owner_id = target.id;
    END
    $_$;


ALTER FUNCTION public.account_storage(user_id uuid) OWNER TO sibillo_owner;

--
-- Name: active_runs(uuid[]); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.active_runs(run_ids uuid[]) RETURNS TABLE(run_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT r.id, r.tenant_id, r.owner_id FROM public.runs r
      WHERE r.id = ANY ($1)
        AND (r.status IN ('queued', 'running') OR (r.status = 'cancelled' AND r.finished_at IS NULL))
    $_$;


ALTER FUNCTION public.active_runs(run_ids uuid[]) OWNER TO sibillo_owner;

--
-- Name: app_is_instance_admin(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.app_is_instance_admin() RETURNS boolean
    LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('app.instance_admin', true) = 'true', false) $$;


ALTER FUNCTION public.app_is_instance_admin() OWNER TO sibillo_owner;

--
-- Name: app_is_tenant_admin(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.app_is_tenant_admin() RETURNS boolean
    LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('app.role', true) = 'tenant_admin', false) $$;


ALTER FUNCTION public.app_is_tenant_admin() OWNER TO sibillo_owner;

--
-- Name: app_tenant_id(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.app_tenant_id() RETURNS uuid
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;


ALTER FUNCTION public.app_tenant_id() OWNER TO sibillo_owner;

--
-- Name: app_user_id(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.app_user_id() RETURNS uuid
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;


ALTER FUNCTION public.app_user_id() OWNER TO sibillo_owner;

--
-- Name: auth_check_login_attempt(text, inet); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_check_login_attempt(username text, source inet) RETURNS TABLE(allowed boolean, retry_after_seconds integer)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      window_start timestamptz := now() - interval '15 minutes';
      username_limit_since timestamptz;
      source_limit_since timestamptz;
      retry_at timestamptz;
    BEGIN
      IF $1 <> '' THEN
        SELECT a.created_at INTO username_limit_since FROM public.login_attempts a
        WHERE NOT a.success AND lower(a.username) = lower($1) AND a.created_at >= window_start
        ORDER BY a.created_at DESC OFFSET 4 LIMIT 1;
      END IF;
      IF $2 IS NOT NULL THEN
        SELECT a.created_at INTO source_limit_since FROM public.login_attempts a
        WHERE NOT a.success AND a.source = $2 AND a.created_at >= window_start
        ORDER BY a.created_at DESC OFFSET 19 LIMIT 1;
      END IF;
      retry_at := greatest(username_limit_since, source_limit_since) + interval '15 minutes';
      IF retry_at IS NOT NULL THEN
        RETURN QUERY SELECT false, greatest(1, ceil(extract(epoch FROM retry_at - now())))::integer;
        RETURN;
      END IF;
      RETURN QUERY SELECT true, 0;
    END
    $_$;


ALTER FUNCTION public.auth_check_login_attempt(username text, source inet) OWNER TO sibillo_owner;

--
-- Name: auth_find_device(bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_find_device(token_hash bytea) RETURNS TABLE(session_id uuid, user_id uuid, tenant_id uuid, role text, instance_admin boolean, revoked boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT s.id, s.user_id, s.tenant_id, u.role, u.instance_admin, s.revoked_at IS NOT NULL
      FROM public.device_sessions s
      JOIN public.users u ON u.tenant_id = s.tenant_id AND u.id = s.user_id
      WHERE s.token_hash = $1 AND u.disabled_at IS NULL AND s.kind = 'sibillo-device'
    $_$;


ALTER FUNCTION public.auth_find_device(token_hash bytea) OWNER TO sibillo_owner;

--
-- Name: auth_find_identity(text, text); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_find_identity(issuer text, subject text) RETURNS TABLE(user_id uuid, tenant_id uuid, username text, role text, instance_admin boolean, disabled boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT u.id, u.tenant_id, u.username, u.role, u.instance_admin, u.disabled_at IS NOT NULL
      FROM public.linked_identities l
      JOIN public.users u ON u.tenant_id = l.tenant_id AND u.id = l.user_id
      WHERE l.issuer = $1 AND l.subject = $2
    $_$;


ALTER FUNCTION public.auth_find_identity(issuer text, subject text) OWNER TO sibillo_owner;

--
-- Name: auth_find_login(text); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_find_login(username text) RETURNS TABLE(user_id uuid, tenant_id uuid, password_hash text, role text, instance_admin boolean, disabled boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT u.id, u.tenant_id, u.password_hash, u.role, u.instance_admin, u.disabled_at IS NOT NULL
      FROM public.users u
      WHERE lower(u.username) = lower($1)
    $_$;


ALTER FUNCTION public.auth_find_login(username text) OWNER TO sibillo_owner;

--
-- Name: auth_find_session(bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_find_session(token_hash bytea) RETURNS TABLE(session_id uuid, user_id uuid, tenant_id uuid, role text, instance_admin boolean, password_change_required boolean, expires_at timestamp with time zone, revoked boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      -- However it is used, a session ends a year after it was made (ADR-0131).
      SELECT s.id, s.user_id, s.tenant_id, u.role, u.instance_admin, u.password_change_required,
             least(s.expires_at, s.created_at + interval '365 days'), s.revoked_at IS NOT NULL
      FROM public.device_sessions s
      JOIN public.users u ON u.tenant_id = s.tenant_id AND u.id = s.user_id
      -- A paired device's credential is never a sign-in (DEV-001, ADR-0148).
      WHERE s.token_hash = $1 AND u.disabled_at IS NULL AND s.kind = 'sibillo-web'
    $_$;


ALTER FUNCTION public.auth_find_session(token_hash bytea) OWNER TO sibillo_owner;

--
-- Name: auth_record_login_attempt(text, inet, boolean); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_record_login_attempt(username text, source inet, success boolean) RETURNS TABLE(allowed boolean, retry_after_seconds integer)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      window_start timestamptz := now() - interval '15 minutes';
      username_limit_since timestamptz;
      source_limit_since timestamptz;
      retry_at timestamptz;
    BEGIN
      PERFORM pg_advisory_xact_lock(hashtextextended('sibillo.login_attempts:' || lower($1), 0));
      -- And of the source, so that failures for several usernames cannot race past its limit (ADR-0131).
      IF $2 IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('sibillo.login_sources:' || host($2), 0));
      END IF;
      DELETE FROM public.login_attempts a WHERE a.created_at < window_start;
      -- An empty username, for a sign-in token nobody holds, counts for the source only (ADR-0094).
      IF $1 <> '' THEN
        SELECT a.created_at INTO username_limit_since FROM public.login_attempts a
        WHERE NOT a.success AND lower(a.username) = lower($1)
        ORDER BY a.created_at DESC OFFSET 4 LIMIT 1;
      END IF;
      IF $2 IS NOT NULL THEN
        SELECT a.created_at INTO source_limit_since FROM public.login_attempts a
        WHERE NOT a.success AND a.source = $2
        ORDER BY a.created_at DESC OFFSET 19 LIMIT 1;
      END IF;
      retry_at := greatest(username_limit_since, source_limit_since) + interval '15 minutes';
      IF retry_at IS NOT NULL THEN
        RETURN QUERY SELECT false, greatest(1, ceil(extract(epoch FROM retry_at - now())))::integer;
        RETURN;
      END IF;
      INSERT INTO public.login_attempts (username, source, success, created_at) VALUES ($1, $2, $3, now());
      RETURN QUERY SELECT true, 0;
    END
    $_$;


ALTER FUNCTION public.auth_record_login_attempt(username text, source inet, success boolean) OWNER TO sibillo_owner;

--
-- Name: auth_start_identity_sign_in(text, bytea, bytea, text, text, inet); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text, nonce text, source inet) RETURNS TABLE(allowed boolean, retry_after_seconds integer, expires_at timestamp with time zone)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      limit_since timestamptz;
      ends timestamptz := now() + interval '10 minutes';
      tenant uuid;
      member uuid;
    BEGIN
      IF $1 = 'link' THEN
        tenant := public.app_tenant_id();
        member := public.app_user_id();
        IF tenant IS NULL OR member IS NULL THEN
          RAISE EXCEPTION 'a link needs a signed-in user' USING ERRCODE = 'insufficient_privilege';
        END IF;
      ELSIF $1 IS DISTINCT FROM 'sign_in' THEN
        RAISE EXCEPTION 'unknown purpose' USING ERRCODE = 'invalid_parameter_value';
      END IF;
      IF $6 IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('sibillo.identity_sign_ins:' || host($6), 0));
        SELECT s.created_at INTO limit_since FROM public.identity_sign_ins s
        WHERE s.source = $6 AND s.created_at > now() - interval '10 minutes'
        ORDER BY s.created_at DESC OFFSET 19 LIMIT 1;
        IF limit_since IS NOT NULL THEN
          RETURN QUERY SELECT false,
            greatest(1, ceil(extract(epoch FROM limit_since + interval '10 minutes' - now())))::integer,
            NULL::timestamptz;
          RETURN;
        END IF;
      END IF;
      DELETE FROM public.identity_sign_ins s WHERE s.expires_at <= now();
      INSERT INTO public.identity_sign_ins (id, purpose, tenant_id, user_id, state_hash, browser_hash, code_verifier,
                                            nonce, source, created_at, expires_at)
      VALUES (public.uuid7(), $1, tenant, member, $2, $3, $4, $5, $6, now(), ends);
      RETURN QUERY SELECT true, 0, ends;
    END
    $_$;


ALTER FUNCTION public.auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text, nonce text, source inet) OWNER TO sibillo_owner;

--
-- Name: auth_take_identity_sign_in(bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_take_identity_sign_in(state_hash bytea) RETURNS TABLE(purpose text, tenant_id uuid, user_id uuid, browser_hash bytea, code_verifier text, nonce text, expires_at timestamp with time zone)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      taken public.identity_sign_ins%ROWTYPE;
    BEGIN
      DELETE FROM public.identity_sign_ins s WHERE s.state_hash = $1 RETURNING * INTO taken;
      DELETE FROM public.identity_sign_ins s WHERE s.expires_at <= now();
      IF taken.id IS NULL THEN
        RETURN;
      END IF;
      RETURN QUERY SELECT taken.purpose, taken.tenant_id, taken.user_id, taken.browser_hash, taken.code_verifier,
                          taken.nonce, taken.expires_at;
    END
    $_$;


ALTER FUNCTION public.auth_take_identity_sign_in(state_hash bytea) OWNER TO sibillo_owner;

--
-- Name: auth_take_sign_in(bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_take_sign_in(token_hash bytea) RETURNS TABLE(user_id uuid, tenant_id uuid, username text, role text, instance_admin boolean, disabled boolean, challenge bytea, expires_at timestamp with time zone)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      taken public.passkey_challenges%ROWTYPE;
    BEGIN
      DELETE FROM public.passkey_challenges c WHERE c.purpose = 'sign_in' AND c.token_hash = $1
      RETURNING * INTO taken;
      DELETE FROM public.passkey_challenges c WHERE c.expires_at <= now();
      IF taken.id IS NULL THEN
        RETURN;
      END IF;
      RETURN QUERY
        SELECT u.id, u.tenant_id, u.username, u.role, u.instance_admin, u.disabled_at IS NOT NULL,
               taken.challenge, taken.expires_at
        FROM public.users u WHERE u.tenant_id = taken.tenant_id AND u.id = taken.user_id;
    END
    $_$;


ALTER FUNCTION public.auth_take_sign_in(token_hash bytea) OWNER TO sibillo_owner;

--
-- Name: auth_touch_session(uuid); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.auth_touch_session(session_id uuid) RETURNS void
    LANGUAGE sql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      UPDATE public.device_sessions SET last_used_at = now(), expires_at = now() + interval '90 days'
      WHERE id = $1 AND revoked_at IS NULL AND expires_at > now()
    $_$;


ALTER FUNCTION public.auth_touch_session(session_id uuid) OWNER TO sibillo_owner;

--
-- Name: bootstrap_instance(text, text, text, text); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.bootstrap_instance(tenant_name text, username text, display_name text, password_hash text) RETURNS TABLE(tenant_id uuid, user_id uuid)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      new_tenant_id uuid := public.uuid7();
      new_user_id uuid := public.uuid7();
    BEGIN
      LOCK TABLE public.users IN EXCLUSIVE MODE;
      IF EXISTS (SELECT 1 FROM public.users) THEN
        RAISE EXCEPTION 'the instance already has users' USING ERRCODE = 'object_not_in_prerequisite_state';
      END IF;
      INSERT INTO public.tenants (id, name, created_at) VALUES (new_tenant_id, $1, now());
      INSERT INTO public.users (id, tenant_id, username, display_name, password_hash, role, instance_admin, created_at)
      VALUES (new_user_id, new_tenant_id, $2, $3, $4, 'tenant_admin', true, now());
      RETURN QUERY SELECT new_tenant_id, new_user_id;
    END
    $_$;


ALTER FUNCTION public.bootstrap_instance(tenant_name text, username text, display_name text, password_hash text) OWNER TO sibillo_owner;

--
-- Name: connections_guard(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.connections_guard() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
    BEGIN
      IF public.app_is_instance_admin() THEN
        RETURN NEW;
      END IF;
      IF TG_OP = 'INSERT' THEN
        IF NEW.private_network THEN
          RAISE EXCEPTION 'only the instance admin sets a private address'
            USING ERRCODE = 'insufficient_privilege';
        END IF;
      ELSIF NEW.base_url IS DISTINCT FROM OLD.base_url THEN
        NEW.private_network := false;
      ELSIF NEW.private_network AND NOT OLD.private_network THEN
        RAISE EXCEPTION 'only the instance admin sets a private address'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      RETURN NEW;
    END
    $$;


ALTER FUNCTION public.connections_guard() OWNER TO sibillo_owner;

--
-- Name: default_model_configured(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.default_model_configured() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$ SELECT EXISTS (SELECT 1 FROM public.connections WHERE default_model IS NOT NULL) $$;


ALTER FUNCTION public.default_model_configured() OWNER TO sibillo_owner;

--
-- Name: delete_account(uuid); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.delete_account(user_id uuid) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    DECLARE
      target public.users%ROWTYPE;
    BEGIN
      SELECT * INTO target FROM public.users u WHERE u.id = $1 AND u.tenant_id = public.app_tenant_id();
      IF target.id IS NULL THEN
        RAISE EXCEPTION 'the tenant has no such user' USING ERRCODE = 'no_data_found';
      END IF;
      IF NOT public.app_is_tenant_admin() OR target.id = public.app_user_id() OR target.instance_admin
         OR target.disabled_at IS NULL THEN
        RAISE EXCEPTION 'only a tenant admin deletes a disabled account of another user, never an instance admin''s'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF EXISTS (
        SELECT 1 FROM public.runs r
        WHERE r.tenant_id = target.tenant_id AND r.owner_id = target.id AND r.status IN ('queued', 'running')
      ) THEN
        RAISE EXCEPTION 'a run of the account is in progress' USING ERRCODE = 'object_in_use';
      END IF;
      DELETE FROM public.users u WHERE u.id = target.id;
    END
    $_$;


ALTER FUNCTION public.delete_account(user_id uuid) OWNER TO sibillo_owner;

--
-- Name: device_pairing_claim(bytea, bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.device_pairing_claim(poll_hash bytea, token_hash bytea) RETURNS TABLE(status text, session_id uuid, device_name text)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      hit public.device_pairings%ROWTYPE;
      named text;
    BEGIN
      SELECT * INTO hit FROM public.device_pairings p WHERE p.poll_hash = $1 FOR UPDATE;
      IF NOT FOUND OR hit.claimed_at IS NOT NULL THEN
        RETURN;
      END IF;
      IF hit.confirmed_at IS NULL THEN
        IF hit.expires_at > now() THEN
          RETURN QUERY SELECT 'pending'::text, NULL::uuid, NULL::text;
        END IF;
        RETURN;
      END IF;
      IF hit.confirmed_at < now() - interval '10 minutes' THEN
        RETURN;
      END IF;
      UPDATE public.device_sessions s SET token_hash = $2
      WHERE s.id = hit.session_id AND s.kind = 'sibillo-device' AND s.revoked_at IS NULL
      RETURNING s.device_name INTO named;
      IF NOT FOUND THEN
        RETURN;
      END IF;
      UPDATE public.device_pairings p SET claimed_at = now() WHERE p.id = hit.id;
      RETURN QUERY SELECT 'claimed'::text, hit.session_id, named;
    END
    $_$;


ALTER FUNCTION public.device_pairing_claim(poll_hash bytea, token_hash bytea) OWNER TO sibillo_owner;

--
-- Name: device_pairing_confirm(bytea, uuid); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.device_pairing_confirm(code_hash bytea, session_id uuid) RETURNS TABLE(allowed boolean, retry_after_seconds integer, confirmed boolean)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      tenant uuid := public.app_tenant_id();
      member uuid := public.app_user_id();
      limit_since timestamptz;
    BEGIN
      IF tenant IS NULL OR member IS NULL THEN
        RAISE EXCEPTION 'confirming a pairing code needs a request context' USING ERRCODE = 'insufficient_privilege';
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('sibillo.pairing_attempts:' || member::text, 0));
      DELETE FROM public.pairing_attempts a WHERE a.created_at < now() - interval '10 minutes';
      SELECT a.created_at INTO limit_since FROM public.pairing_attempts a
      WHERE a.tenant_id = tenant AND a.user_id = member ORDER BY a.created_at DESC OFFSET 9 LIMIT 1;
      IF limit_since IS NOT NULL THEN
        RETURN QUERY SELECT false,
          greatest(1, ceil(extract(epoch FROM limit_since + interval '10 minutes' - now())))::integer, false;
        RETURN;
      END IF;
      UPDATE public.device_pairings p
      SET tenant_id = tenant, user_id = member, session_id = $2, confirmed_at = now()
      WHERE p.code_hash = $1 AND p.confirmed_at IS NULL AND p.expires_at > now()
        AND EXISTS (SELECT 1 FROM public.device_sessions s
                    WHERE s.id = $2 AND s.tenant_id = tenant AND s.user_id = member
                      AND s.kind = 'sibillo-device' AND s.revoked_at IS NULL);
      IF NOT FOUND THEN
        INSERT INTO public.pairing_attempts (tenant_id, user_id, created_at) VALUES (tenant, member, now());
        RETURN QUERY SELECT true, 0, false;
        RETURN;
      END IF;
      RETURN QUERY SELECT true, 0, true;
    END
    $_$;


ALTER FUNCTION public.device_pairing_confirm(code_hash bytea, session_id uuid) OWNER TO sibillo_owner;

--
-- Name: device_pairing_find(bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.device_pairing_find(code_hash bytea) RETURNS TABLE(allowed boolean, retry_after_seconds integer, found boolean, hostname text, os text, version text, source inet, requested_at timestamp with time zone, expires_at timestamp with time zone)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      tenant uuid := public.app_tenant_id();
      member uuid := public.app_user_id();
      limit_since timestamptz;
      hit public.device_pairings%ROWTYPE;
    BEGIN
      IF tenant IS NULL OR member IS NULL THEN
        RAISE EXCEPTION 'looking a pairing code up needs a request context' USING ERRCODE = 'insufficient_privilege';
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('sibillo.pairing_attempts:' || member::text, 0));
      DELETE FROM public.pairing_attempts a WHERE a.created_at < now() - interval '10 minutes';
      SELECT a.created_at INTO limit_since FROM public.pairing_attempts a
      WHERE a.tenant_id = tenant AND a.user_id = member ORDER BY a.created_at DESC OFFSET 9 LIMIT 1;
      IF limit_since IS NOT NULL THEN
        RETURN QUERY SELECT false,
          greatest(1, ceil(extract(epoch FROM limit_since + interval '10 minutes' - now())))::integer, false,
          NULL::text, NULL::text, NULL::text, NULL::inet, NULL::timestamptz, NULL::timestamptz;
        RETURN;
      END IF;
      SELECT * INTO hit FROM public.device_pairings p
      WHERE p.code_hash = $1 AND p.confirmed_at IS NULL AND p.expires_at > now();
      IF NOT FOUND THEN
        INSERT INTO public.pairing_attempts (tenant_id, user_id, created_at) VALUES (tenant, member, now());
        RETURN QUERY SELECT true, 0, false,
          NULL::text, NULL::text, NULL::text, NULL::inet, NULL::timestamptz, NULL::timestamptz;
        RETURN;
      END IF;
      RETURN QUERY SELECT true, 0, true, hit.hostname, hit.os, hit.version, hit.source, hit.requested_at,
        hit.expires_at;
    END
    $_$;


ALTER FUNCTION public.device_pairing_find(code_hash bytea) OWNER TO sibillo_owner;

--
-- Name: device_pairing_start(bytea, bytea, text, text, text, inet, integer); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text, source inet, protocol integer) RETURNS TABLE(allowed boolean, retry_after_seconds integer, expires_at timestamp with time zone)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      limit_since timestamptz;
      ends timestamptz := now() + interval '10 minutes';
    BEGIN
      IF $6 IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('sibillo.device_pairings:' || host($6), 0));
        SELECT p.requested_at INTO limit_since FROM public.device_pairings p
        WHERE p.source = $6 AND p.requested_at > now() - interval '1 hour'
        ORDER BY p.requested_at DESC OFFSET 9 LIMIT 1;
        IF limit_since IS NOT NULL THEN
          RETURN QUERY SELECT false,
            greatest(1, ceil(extract(epoch FROM limit_since + interval '1 hour' - now())))::integer,
            NULL::timestamptz;
          RETURN;
        END IF;
      END IF;
      DELETE FROM public.device_pairings p WHERE p.expires_at < now() - interval '1 day';
      INSERT INTO public.device_pairings (id, code_hash, poll_hash, hostname, os, version, source, protocol,
                                          requested_at, expires_at)
      VALUES (public.uuid7(), $1, $2, $3, $4, $5, $6, $7, now(), ends);
      RETURN QUERY SELECT true, 0, ends;
    END
    $_$;


ALTER FUNCTION public.device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text, source inet, protocol integer) OWNER TO sibillo_owner;

--
-- Name: due_task_triggers(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.due_task_triggers() RETURNS TABLE(trigger_id uuid, task_id uuid, tenant_id uuid, owner_id uuid, work text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
      SELECT g.id, g.task_id, g.tenant_id, g.owner_id,
             CASE WHEN g.kind = 'schedule' THEN 'fire' WHEN g.delivery = 'poll' THEN 'poll' ELSE 'renew' END
      FROM public.task_triggers g
      JOIN public.tasks t ON t.id = g.task_id
      JOIN public.users u ON u.tenant_id = g.tenant_id AND u.id = g.owner_id
      LEFT JOIN public.tenant_mcp_settings m ON m.tenant_id = g.tenant_id
      WHERE t.paused_at IS NULL AND u.disabled_at IS NULL AND (
        (g.kind = 'schedule' AND g.next_fire_at <= now())
        OR (g.kind = 'mcp_event' AND coalesce(m.servers_allowed, true) AND (
          (g.delivery = 'poll' AND g.next_poll_at <= now())
          OR (g.delivery = 'webhook'
              AND (g.refresh_before IS NULL OR g.refresh_before < now() + interval '10 minutes'))
        ))
      )
    $$;


ALTER FUNCTION public.due_task_triggers() OWNER TO sibillo_owner;

--
-- Name: expired_approvals(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.expired_approvals() RETURNS TABLE(conversation_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
      SELECT c.id, c.tenant_id, c.owner_id FROM public.conversations c
      WHERE c.approvals_expire_at < now()
        AND NOT EXISTS (
          SELECT 1 FROM public.runs r WHERE r.conversation_id = c.id AND r.status IN ('queued', 'running')
        )
    $$;


ALTER FUNCTION public.expired_approvals() OWNER TO sibillo_owner;

--
-- Name: expired_temporary_conversations(integer); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.expired_temporary_conversations(hours integer) RETURNS TABLE(conversation_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT c.id, c.tenant_id, c.owner_id FROM public.conversations c
      WHERE c.temporary AND c.updated_at < now() - make_interval(hours => $1)
        AND NOT EXISTS (
          SELECT 1 FROM public.runs r WHERE r.conversation_id = c.id AND r.status IN ('queued', 'running')
        )
    $_$;


ALTER FUNCTION public.expired_temporary_conversations(hours integer) OWNER TO sibillo_owner;

--
-- Name: find_event_subscription(uuid); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.find_event_subscription(trigger_id uuid) RETURNS TABLE(task_id uuid, tenant_id uuid, owner_id uuid, paused boolean, secret_ciphertext bytea)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT g.task_id, g.tenant_id, g.owner_id, t.paused_at IS NOT NULL, g.secret_ciphertext
      FROM public.task_triggers g
      JOIN public.tasks t ON t.id = g.task_id
      JOIN public.users u ON u.tenant_id = g.tenant_id AND u.id = g.owner_id
      LEFT JOIN public.tenant_mcp_settings m ON m.tenant_id = g.tenant_id
      WHERE g.id = $1 AND g.kind = 'mcp_event' AND g.delivery = 'webhook' AND u.disabled_at IS NULL
        AND coalesce(m.servers_allowed, true)
    $_$;


ALTER FUNCTION public.find_event_subscription(trigger_id uuid) OWNER TO sibillo_owner;

--
-- Name: find_webhook_trigger(bytea); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.find_webhook_trigger(token_hash bytea) RETURNS TABLE(trigger_id uuid, task_id uuid, tenant_id uuid, owner_id uuid, paused boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
      SELECT g.id, g.task_id, g.tenant_id, g.owner_id, t.paused_at IS NOT NULL
      FROM public.task_triggers g
      JOIN public.tasks t ON t.id = g.task_id
      JOIN public.users u ON u.tenant_id = g.tenant_id AND u.id = g.owner_id
      WHERE g.kind = 'webhook' AND g.token_hash = $1 AND u.disabled_at IS NULL
    $_$;


ALTER FUNCTION public.find_webhook_trigger(token_hash bytea) OWNER TO sibillo_owner;

--
-- Name: mcp_servers_guard(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.mcp_servers_guard() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
    BEGIN
      IF public.app_is_instance_admin() THEN
        RETURN NEW;
      END IF;
      IF TG_OP = 'INSERT' THEN
        IF NEW.private_network THEN
          RAISE EXCEPTION 'only the instance admin sets a private address'
            USING ERRCODE = 'insufficient_privilege';
        END IF;
      ELSIF NEW.url IS DISTINCT FROM OLD.url THEN
        NEW.private_network := false;
      ELSIF NEW.private_network AND NOT OLD.private_network THEN
        RAISE EXCEPTION 'only the instance admin sets a private address'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      RETURN NEW;
    END
    $$;


ALTER FUNCTION public.mcp_servers_guard() OWNER TO sibillo_owner;

--
-- Name: remove_passkeys(text); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.remove_passkeys(username text) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    DECLARE
      found_user public.users%ROWTYPE;
      removed integer;
    BEGIN
      SELECT * INTO found_user FROM public.users u WHERE lower(u.username) = lower($1);
      IF found_user.id IS NULL THEN
        RAISE EXCEPTION 'no user has this username' USING ERRCODE = 'no_data_found';
      END IF;
      DELETE FROM public.passkeys p WHERE p.tenant_id = found_user.tenant_id AND p.user_id = found_user.id;
      GET DIAGNOSTICS removed = ROW_COUNT;
      RETURN removed;
    END
    $_$;


ALTER FUNCTION public.remove_passkeys(username text) OWNER TO sibillo_owner;

--
-- Name: retention_expired_runs(integer); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.retention_expired_runs(days integer) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$ SELECT r.id FROM public.runs r WHERE r.finished_at < now() - make_interval(days => $1) $_$;


ALTER FUNCTION public.retention_expired_runs(days integer) OWNER TO sibillo_owner;

--
-- Name: revoke_sessions_of_user(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.revoke_sessions_of_user() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
    BEGIN
      UPDATE public.device_sessions s SET revoked_at = now()
      WHERE s.tenant_id = NEW.tenant_id AND s.user_id = NEW.id AND s.revoked_at IS NULL;
      IF TG_ARGV[0] = 'reset' THEN
        DELETE FROM public.notification_subscriptions n WHERE n.tenant_id = NEW.tenant_id AND n.owner_id = NEW.id;
      END IF;
      RETURN NULL;
    END
    $$;


ALTER FUNCTION public.revoke_sessions_of_user() OWNER TO sibillo_owner;

--
-- Name: runs_check_parent(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.runs_check_parent() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
    DECLARE
      parent_status text;
    BEGIN
      IF NEW.parent_run_id IS NULL THEN
        IF NEW.kind = 'resume' THEN
          RAISE EXCEPTION 'a resume run continues an interrupted run' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;
      SELECT r.status INTO parent_status FROM public.runs r WHERE r.id = NEW.parent_run_id FOR UPDATE;
      IF EXISTS (SELECT 1 FROM public.runs r
                 WHERE r.parent_run_id = NEW.parent_run_id AND r.kind = 'resume' AND r.id <> NEW.id) THEN
        RAISE EXCEPTION 'a run continued by a resume run has no other child' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.kind = 'resume' THEN
        IF parent_status IS DISTINCT FROM 'interrupted' THEN
          RAISE EXCEPTION 'a resume run continues an interrupted run' USING ERRCODE = 'check_violation';
        END IF;
        IF EXISTS (SELECT 1 FROM public.runs r WHERE r.parent_run_id = NEW.parent_run_id AND r.id <> NEW.id) THEN
          RAISE EXCEPTION 'a resume run is the only child of its parent' USING ERRCODE = 'check_violation';
        END IF;
      END IF;
      RETURN NEW;
    END
    $$;


ALTER FUNCTION public.runs_check_parent() OWNER TO sibillo_owner;

--
-- Name: tenant_mcp_settings_guard(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.tenant_mcp_settings_guard() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
    BEGIN
      IF public.app_is_instance_admin() THEN
        RETURN NEW;
      END IF;
      -- An upsert that keeps the household's origins is an insert first, before its conflict is found.
      IF TG_OP = 'INSERT' AND cardinality(NEW.internal_origins) > 0 AND NOT EXISTS (
           SELECT 1 FROM public.tenant_mcp_settings s
           WHERE s.tenant_id = NEW.tenant_id AND s.internal_origins = NEW.internal_origins
         )
         OR TG_OP = 'UPDATE' AND NEW.internal_origins IS DISTINCT FROM OLD.internal_origins THEN
        RAISE EXCEPTION 'only the instance admin changes the internal origins'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      RETURN NEW;
    END
    $$;


ALTER FUNCTION public.tenant_mcp_settings_guard() OWNER TO sibillo_owner;

--
-- Name: usage_of_user(uuid, text); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.usage_of_user(user_id uuid, time_zone text) RETURNS TABLE(day date, provider text, model text, price_source text, currency text, cost numeric, input_tokens bigint, output_tokens bigint, requests bigint)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $_$
    #variable_conflict use_column
    DECLARE
      target public.users%ROWTYPE;
    BEGIN
      SELECT * INTO target FROM public.users u WHERE u.id = $1 AND u.tenant_id = public.app_tenant_id();
      IF target.id IS NULL THEN
        RAISE EXCEPTION 'the tenant has no such user' USING ERRCODE = 'no_data_found';
      END IF;
      IF target.id IS DISTINCT FROM public.app_user_id() AND NOT public.app_is_tenant_admin() THEN
        RAISE EXCEPTION 'only the user and their tenant admins see their usage'
          USING ERRCODE = 'insufficient_privilege';
      END IF;
      RETURN QUERY
        SELECT (l.created_at AT TIME ZONE $2)::date, l.provider, l.model, l.price_source, l.currency,
               sum(l.cost), sum(l.input_tokens)::bigint, sum(l.output_tokens)::bigint, count(*)
        FROM public.usage_ledger l
        WHERE l.tenant_id = target.tenant_id AND l.owner_id = target.id
        GROUP BY 1, 2, 3, 4, 5
        ORDER BY 1, 2, 3, 4, 5;
    END
    $_$;


ALTER FUNCTION public.usage_of_user(user_id uuid, time_zone text) OWNER TO sibillo_owner;

--
-- Name: users_guard(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.users_guard() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
    BEGIN
      IF NEW.role IS DISTINCT FROM OLD.role OR NEW.disabled_at IS DISTINCT FROM OLD.disabled_at THEN
        IF NOT public.app_is_tenant_admin() THEN
          RAISE EXCEPTION 'changing a role or disabling an account requires a tenant admin'
            USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF OLD.instance_admin AND NOT public.app_is_instance_admin() THEN
          RAISE EXCEPTION 'changing the role or the account of an instance admin requires an instance admin'
            USING ERRCODE = 'insufficient_privilege';
        END IF;
      END IF;
      IF NEW.password_hash IS DISTINCT FROM OLD.password_hash
         OR NEW.password_change_required IS DISTINCT FROM OLD.password_change_required THEN
        IF OLD.id IS NOT DISTINCT FROM public.app_user_id() THEN
          IF NEW.password_change_required AND NOT OLD.password_change_required THEN
            RAISE EXCEPTION 'a user never marks their own password as initial'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
        ELSIF public.app_is_tenant_admin() AND NEW.password_change_required
              AND NEW.password_hash IS DISTINCT FROM OLD.password_hash THEN
          IF OLD.instance_admin AND NOT public.app_is_instance_admin() THEN
            RAISE EXCEPTION 'resetting the password of an instance admin requires an instance admin'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
        ELSE
          RAISE EXCEPTION 'only the user chooses their password, and an admin gives only a new initial one'
            USING ERRCODE = 'insufficient_privilege';
        END IF;
      END IF;
      RETURN NEW;
    END
    $$;


ALTER FUNCTION public.users_guard() OWNER TO sibillo_owner;

--
-- Name: uuid7(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.uuid7() RETURNS uuid
    LANGUAGE sql
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
      SELECT encode(
        set_bit(set_bit(
          overlay(uuid_send(gen_random_uuid())
                  PLACING substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3)
                  FROM 1 FOR 6),
          52, 1), 53, 1),
        'hex')::uuid
    $$;


ALTER FUNCTION public.uuid7() OWNER TO sibillo_owner;

--
-- Name: waiting_task_firings(); Type: FUNCTION; Schema: public; Owner: sibillo_owner
--

CREATE FUNCTION public.waiting_task_firings() RETURNS TABLE(firing_id uuid, task_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO 'pg_catalog', 'pg_temp'
    AS $$
      SELECT DISTINCT ON (f.task_id) f.id, f.task_id, f.tenant_id, f.owner_id
      FROM public.task_firings f
      JOIN public.users u ON u.tenant_id = f.tenant_id AND u.id = f.owner_id
      WHERE f.status = 'waiting' AND u.disabled_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM public.task_firings r WHERE r.task_id = f.task_id AND r.status = 'running')
      ORDER BY f.task_id, f.created_at, f.id
    $$;


ALTER FUNCTION public.waiting_task_firings() OWNER TO sibillo_owner;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


ALTER TABLE public.alembic_version OWNER TO sibillo_owner;

--
-- Name: audit_events; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.audit_events (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    run_id uuid NOT NULL,
    tool_call_id text NOT NULL,
    tool text NOT NULL,
    outcome text NOT NULL,
    scope text,
    reason text,
    attempts integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT audit_events_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT audit_events_outcome_check CHECK ((outcome = ANY (ARRAY['not_needed'::text, 'allowed'::text, 'approved'::text, 'denied'::text, 'expired'::text, 'refused'::text, 'granted'::text, 'not_granted'::text, 'reviewed'::text]))),
    CONSTRAINT audit_events_reason_check CHECK ((reason = ANY (ARRAY['untrusted_content'::text, 'tool_default'::text, 'permission'::text, 'consequential'::text, 'device'::text, 'task_proposal'::text, 'internet_access'::text]))),
    CONSTRAINT audit_events_scope_check CHECK ((scope = ANY (ARRAY['once'::text, 'turn'::text, 'conversation'::text])))
);

ALTER TABLE ONLY public.audit_events FORCE ROW LEVEL SECURITY;


ALTER TABLE public.audit_events OWNER TO sibillo_owner;

--
-- Name: budgets; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.budgets (
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    kind text NOT NULL,
    amount numeric(20,4) NOT NULL,
    currency text,
    period text NOT NULL,
    time_zone text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT budgets_amount_check CHECK (((amount > (0)::numeric) AND (amount <= ('1000000000000'::bigint)::numeric))),
    CONSTRAINT budgets_check CHECK (((kind = 'cost'::text) = (currency IS NOT NULL))),
    CONSTRAINT budgets_check1 CHECK (((kind = 'cost'::text) OR (amount = trunc(amount)))),
    CONSTRAINT budgets_currency_check CHECK ((currency ~ '^[A-Z]{3}$'::text)),
    CONSTRAINT budgets_kind_check CHECK ((kind = ANY (ARRAY['cost'::text, 'tokens'::text]))),
    CONSTRAINT budgets_period_check CHECK ((period = ANY (ARRAY['day'::text, 'week'::text, 'month'::text]))),
    CONSTRAINT budgets_time_zone_check CHECK (((length(time_zone) >= 1) AND (length(time_zone) <= 64)))
);

ALTER TABLE ONLY public.budgets FORCE ROW LEVEL SECURITY;


ALTER TABLE public.budgets OWNER TO sibillo_owner;

--
-- Name: compaction_checkpoints; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.compaction_checkpoints (
    run_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    messages jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.compaction_checkpoints FORCE ROW LEVEL SECURITY;


ALTER TABLE public.compaction_checkpoints OWNER TO sibillo_owner;

--
-- Name: connection_models; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.connection_models (
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    model text NOT NULL,
    name text NOT NULL,
    "position" integer NOT NULL,
    context_window integer,
    tools boolean,
    reasoning boolean,
    images boolean,
    kind text DEFAULT 'chat'::text NOT NULL,
    voices text[],
    input_price numeric(20,10),
    cached_input_price numeric(20,10),
    output_price numeric(20,10),
    currency text,
    CONSTRAINT connection_models_cached_input_price_check CHECK ((cached_input_price >= (0)::numeric)),
    CONSTRAINT connection_models_check CHECK (((currency IS NULL) = ((input_price IS NULL) AND (cached_input_price IS NULL) AND (output_price IS NULL)))),
    CONSTRAINT connection_models_context_window_check CHECK ((context_window >= 1)),
    CONSTRAINT connection_models_currency_check CHECK ((currency ~ '^[A-Z]{3}$'::text)),
    CONSTRAINT connection_models_input_price_check CHECK ((input_price >= (0)::numeric)),
    CONSTRAINT connection_models_kind_check CHECK ((kind = ANY (ARRAY['chat'::text, 'transcription'::text, 'speech'::text]))),
    CONSTRAINT connection_models_model_check CHECK ((model <> ''::text)),
    CONSTRAINT connection_models_output_price_check CHECK ((output_price >= (0)::numeric)),
    CONSTRAINT connection_models_position_check CHECK (("position" >= 1))
);

ALTER TABLE ONLY public.connection_models FORCE ROW LEVEL SECURITY;


ALTER TABLE public.connection_models OWNER TO sibillo_owner;

--
-- Name: connection_statuses; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.connection_statuses (
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    state text NOT NULL,
    since timestamp with time zone NOT NULL,
    reason text,
    checked_at timestamp with time zone NOT NULL,
    CONSTRAINT connection_statuses_check CHECK (((reason IS NOT NULL) = (state = 'failing'::text))),
    CONSTRAINT connection_statuses_reason_check CHECK ((reason = ANY (ARRAY['name_not_found'::text, 'connection_refused'::text, 'timeout'::text, 'tls_untrusted'::text, 'address_not_allowed'::text, 'http_error'::text, 'unauthorized'::text, 'not_a_model_server'::text, 'loopback_unreachable'::text, 'model_refused'::text]))),
    CONSTRAINT connection_statuses_state_check CHECK ((state = ANY (ARRAY['working'::text, 'failing'::text])))
);

ALTER TABLE ONLY public.connection_statuses FORCE ROW LEVEL SECURITY;


ALTER TABLE public.connection_statuses OWNER TO sibillo_owner;

--
-- Name: connections; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.connections (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    base_url text NOT NULL,
    location text NOT NULL,
    api_key_ciphertext bytea,
    private_network boolean DEFAULT false NOT NULL,
    default_model text,
    transcription_model text,
    speech_model text,
    speech_voice text,
    context_window integer,
    image_models text[] DEFAULT '{}'::text[] NOT NULL,
    models_refreshed_at timestamp with time zone,
    server_product text,
    server_version text,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT connections_check CHECK (((location = 'remote'::text) OR (kind <> ALL (ARRAY['openrouter'::text, 'openai'::text, 'anthropic'::text, 'google'::text, 'mistral'::text, 'deepseek'::text, 'xai'::text, 'groq'::text, 'cerebras'::text, 'together'::text, 'fireworks'::text, 'moonshot'::text, 'zai'::text, 'alibaba'::text])))),
    CONSTRAINT connections_check1 CHECK (((speech_model IS NULL) = (speech_voice IS NULL))),
    CONSTRAINT connections_check2 CHECK (((server_product IS NULL) = (server_version IS NULL))),
    CONSTRAINT connections_context_window_check CHECK ((context_window >= 512)),
    CONSTRAINT connections_default_model_check CHECK ((default_model <> ''::text)),
    CONSTRAINT connections_image_models_check CHECK ((cardinality(image_models) <= 200)),
    CONSTRAINT connections_kind_check CHECK ((kind = ANY (ARRAY['openrouter'::text, 'openai'::text, 'anthropic'::text, 'google'::text, 'mistral'::text, 'deepseek'::text, 'xai'::text, 'groq'::text, 'cerebras'::text, 'together'::text, 'fireworks'::text, 'moonshot'::text, 'zai'::text, 'alibaba'::text, 'ollama'::text, 'dwarfstar'::text, 'lmstudio'::text, 'llamacpp'::text, 'vllm'::text, 'openai_compatible'::text]))),
    CONSTRAINT connections_location_check CHECK ((location = ANY (ARRAY['local'::text, 'remote'::text]))),
    CONSTRAINT connections_name_check CHECK ((name <> ''::text)),
    CONSTRAINT connections_server_product_check CHECK ((server_product = 'ollama'::text)),
    CONSTRAINT connections_server_version_check CHECK ((server_version <> ''::text)),
    CONSTRAINT connections_speech_model_check CHECK ((speech_model <> ''::text)),
    CONSTRAINT connections_speech_voice_check CHECK ((speech_voice <> ''::text)),
    CONSTRAINT connections_transcription_model_check CHECK ((transcription_model <> ''::text))
);

ALTER TABLE ONLY public.connections FORCE ROW LEVEL SECURITY;


ALTER TABLE public.connections OWNER TO sibillo_owner;

--
-- Name: conversation_messages; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.conversation_messages (
    run_id uuid NOT NULL,
    seq integer NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    message jsonb NOT NULL,
    text text DEFAULT ''::text NOT NULL,
    search tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, text)) STORED,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT conversation_messages_seq_check CHECK ((seq >= 1))
);

ALTER TABLE ONLY public.conversation_messages FORCE ROW LEVEL SECURITY;


ALTER TABLE public.conversation_messages OWNER TO sibillo_owner;

--
-- Name: conversation_plans; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.conversation_plans (
    conversation_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    items jsonb NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.conversation_plans FORCE ROW LEVEL SECURITY;


ALTER TABLE public.conversation_plans OWNER TO sibillo_owner;

--
-- Name: conversations; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.conversations (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    title text NOT NULL,
    active_run_id uuid,
    pending_interrupts jsonb,
    approvals_expire_at timestamp with time zone,
    temporary boolean DEFAULT false NOT NULL,
    task_id uuid,
    task_name text,
    archived_at timestamp with time zone,
    connection_id uuid,
    model text,
    reasoning text DEFAULT 'on'::text NOT NULL,
    disabled_tools text[] DEFAULT '{}'::text[] NOT NULL,
    disabled_skills text[] DEFAULT '{}'::text[] NOT NULL,
    disabled_servers uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    allowed_internet_access boolean DEFAULT false NOT NULL,
    allowed_tools text[] DEFAULT '{}'::text[] NOT NULL,
    leftovers_untrusted boolean DEFAULT false NOT NULL,
    base_instructions text,
    additional_instructions text,
    folder_id uuid,
    pinned_at timestamp with time zone,
    forked_from_conversation_id uuid,
    forked_from_run_id uuid,
    last_message_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT conversations_model_check CHECK ((model <> ''::text)),
    CONSTRAINT conversations_reasoning_check CHECK ((reasoning = ANY (ARRAY['off'::text, 'on'::text, 'deep'::text])))
);

ALTER TABLE ONLY public.conversations FORCE ROW LEVEL SECURITY;


ALTER TABLE public.conversations OWNER TO sibillo_owner;

--
-- Name: delegations; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.delegations (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    run_id uuid NOT NULL,
    tool_call_id text NOT NULL,
    brief text NOT NULL,
    status text NOT NULL,
    error_code text,
    untrusted boolean DEFAULT false NOT NULL,
    report text,
    messages jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    CONSTRAINT delegations_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text, 'cancelled'::text])))
);

ALTER TABLE ONLY public.delegations FORCE ROW LEVEL SECURITY;


ALTER TABLE public.delegations OWNER TO sibillo_owner;

--
-- Name: device_calls; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.device_calls (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    run_id uuid NOT NULL,
    tool_call_id text NOT NULL,
    session_id uuid NOT NULL,
    tool text NOT NULL,
    arguments jsonb NOT NULL,
    status text NOT NULL,
    sent_connection_id uuid,
    result jsonb,
    created_at timestamp with time zone NOT NULL,
    answered_at timestamp with time zone,
    CONSTRAINT device_calls_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'answered'::text, 'given_up'::text])))
);

ALTER TABLE ONLY public.device_calls FORCE ROW LEVEL SECURITY;


ALTER TABLE public.device_calls OWNER TO sibillo_owner;

--
-- Name: device_connections; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.device_connections (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    session_id uuid NOT NULL,
    opened_at timestamp with time zone NOT NULL,
    seen_at timestamp with time zone NOT NULL,
    closed_at timestamp with time zone
);

ALTER TABLE ONLY public.device_connections FORCE ROW LEVEL SECURITY;


ALTER TABLE public.device_connections OWNER TO sibillo_owner;

--
-- Name: device_events; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.device_events (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    session_id uuid NOT NULL,
    event_id text NOT NULL,
    description text NOT NULL,
    data text NOT NULL,
    account text NOT NULL,
    emitted_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone NOT NULL,
    outcomes jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT device_events_account_check CHECK ((char_length(account) <= 64)),
    CONSTRAINT device_events_data_check CHECK ((octet_length(data) <= 65536)),
    CONSTRAINT device_events_description_check CHECK ((char_length(description) <= 200)),
    CONSTRAINT device_events_outcomes_check CHECK ((jsonb_typeof(outcomes) = 'array'::text))
);

ALTER TABLE ONLY public.device_events FORCE ROW LEVEL SECURITY;


ALTER TABLE public.device_events OWNER TO sibillo_owner;

--
-- Name: device_pairings; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.device_pairings (
    id uuid NOT NULL,
    code_hash bytea NOT NULL,
    poll_hash bytea NOT NULL,
    hostname text NOT NULL,
    os text NOT NULL,
    version text NOT NULL,
    source inet,
    protocol integer NOT NULL,
    requested_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    tenant_id uuid,
    user_id uuid,
    session_id uuid,
    confirmed_at timestamp with time zone,
    claimed_at timestamp with time zone
);

ALTER TABLE ONLY public.device_pairings FORCE ROW LEVEL SECURITY;


ALTER TABLE public.device_pairings OWNER TO sibillo_owner;

--
-- Name: device_sessions; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.device_sessions (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    token_hash bytea NOT NULL,
    device_name text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    last_used_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    device_status jsonb,
    status_at timestamp with time zone,
    device_tools text[] DEFAULT '{}'::text[] NOT NULL,
    kind text DEFAULT 'sibillo-web'::text NOT NULL,
    needs_update text,
    event_cursor text,
    CONSTRAINT device_sessions_kind_check CHECK ((kind = ANY (ARRAY['sibillo-web'::text, 'sibillo-device'::text]))),
    CONSTRAINT device_sessions_needs_update_check CHECK ((needs_update = ANY (ARRAY['device'::text, 'instance'::text])))
);

ALTER TABLE ONLY public.device_sessions FORCE ROW LEVEL SECURITY;


ALTER TABLE public.device_sessions OWNER TO sibillo_owner;

--
-- Name: egress_policies; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.egress_policies (
    tenant_id uuid NOT NULL,
    user_id uuid,
    set_by text NOT NULL,
    policy text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT egress_policies_check CHECK (((set_by = 'admin'::text) OR (user_id IS NOT NULL))),
    CONSTRAINT egress_policies_policy_check CHECK ((policy = 'local_only'::text)),
    CONSTRAINT egress_policies_set_by_check CHECK ((set_by = ANY (ARRAY['admin'::text, 'user'::text])))
);

ALTER TABLE ONLY public.egress_policies FORCE ROW LEVEL SECURITY;


ALTER TABLE public.egress_policies OWNER TO sibillo_owner;

--
-- Name: folders; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.folders (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    pinned_at timestamp with time zone,
    collapsed boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT folders_name_check CHECK ((name <> ''::text))
);

ALTER TABLE ONLY public.folders FORCE ROW LEVEL SECURITY;


ALTER TABLE public.folders OWNER TO sibillo_owner;

--
-- Name: identity_sign_ins; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.identity_sign_ins (
    id uuid NOT NULL,
    purpose text NOT NULL,
    tenant_id uuid,
    user_id uuid,
    state_hash bytea NOT NULL,
    browser_hash bytea NOT NULL,
    code_verifier text NOT NULL,
    nonce text NOT NULL,
    source inet,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT identity_sign_ins_check CHECK (((user_id IS NOT NULL) = (purpose = 'link'::text))),
    CONSTRAINT identity_sign_ins_check1 CHECK (((tenant_id IS NULL) = (user_id IS NULL))),
    CONSTRAINT identity_sign_ins_purpose_check CHECK ((purpose = ANY (ARRAY['sign_in'::text, 'link'::text])))
);

ALTER TABLE ONLY public.identity_sign_ins FORCE ROW LEVEL SECURITY;


ALTER TABLE public.identity_sign_ins OWNER TO sibillo_owner;

--
-- Name: linked_identities; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.linked_identities (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    label text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    last_used_at timestamp with time zone,
    CONSTRAINT linked_identities_label_check CHECK (((char_length(label) >= 1) AND (char_length(label) <= 255))),
    CONSTRAINT linked_identities_subject_check CHECK (((char_length(subject) >= 1) AND (char_length(subject) <= 255)))
);

ALTER TABLE ONLY public.linked_identities FORCE ROW LEVEL SECURITY;


ALTER TABLE public.linked_identities OWNER TO sibillo_owner;

--
-- Name: login_attempts; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.login_attempts (
    id bigint NOT NULL,
    username text NOT NULL,
    source inet,
    success boolean NOT NULL,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.login_attempts FORCE ROW LEVEL SECURITY;


ALTER TABLE public.login_attempts OWNER TO sibillo_owner;

--
-- Name: login_attempts_id_seq; Type: SEQUENCE; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.login_attempts ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.login_attempts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: mcp_credentials; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.mcp_credentials (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    server_id uuid NOT NULL,
    server_generation uuid NOT NULL,
    kind text NOT NULL,
    access_token_ciphertext bytea NOT NULL,
    refresh_token_ciphertext bytea,
    expires_at timestamp with time zone,
    status text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT mcp_credentials_kind_check CHECK ((kind = ANY (ARRAY['token'::text, 'oauth'::text]))),
    CONSTRAINT mcp_credentials_status_check CHECK ((status = ANY (ARRAY['valid'::text, 'expired'::text])))
);

ALTER TABLE ONLY public.mcp_credentials FORCE ROW LEVEL SECURITY;


ALTER TABLE public.mcp_credentials OWNER TO sibillo_owner;

--
-- Name: mcp_server_events; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.mcp_server_events (
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    server_id uuid NOT NULL,
    name text NOT NULL,
    listed jsonb,
    accepted jsonb,
    problem text,
    accepted_at timestamp with time zone,
    CONSTRAINT mcp_server_events_check CHECK (((accepted IS NULL) = (accepted_at IS NULL))),
    CONSTRAINT mcp_server_events_name_check CHECK ((name <> ''::text)),
    CONSTRAINT mcp_server_events_problem_check CHECK ((problem = ANY (ARRAY['name'::text, 'description_too_long'::text, 'schema_too_large'::text, 'too_many_events'::text, 'no_supported_delivery'::text])))
);

ALTER TABLE ONLY public.mcp_server_events FORCE ROW LEVEL SECURITY;


ALTER TABLE public.mcp_server_events OWNER TO sibillo_owner;

--
-- Name: mcp_server_tools; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.mcp_server_tools (
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    server_id uuid NOT NULL,
    name text NOT NULL,
    listed jsonb,
    accepted jsonb,
    problem text,
    accepted_at timestamp with time zone,
    CONSTRAINT mcp_server_tools_check CHECK (((accepted IS NULL) = (accepted_at IS NULL))),
    CONSTRAINT mcp_server_tools_name_check CHECK ((name <> ''::text)),
    CONSTRAINT mcp_server_tools_problem_check CHECK ((problem = ANY (ARRAY['name'::text, 'description_too_long'::text, 'schema_too_large'::text, 'too_many_tools'::text, 'requires_tasks'::text, 'hidden_characters'::text])))
);

ALTER TABLE ONLY public.mcp_server_tools FORCE ROW LEVEL SECURITY;


ALTER TABLE public.mcp_server_tools OWNER TO sibillo_owner;

--
-- Name: mcp_servers; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.mcp_servers (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    prefix text NOT NULL,
    url text NOT NULL,
    auth text NOT NULL,
    generation uuid NOT NULL,
    oauth jsonb,
    oauth_client_secret_ciphertext bytea,
    private_network boolean DEFAULT false NOT NULL,
    server_name text,
    server_version text,
    listed_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT mcp_servers_auth_check CHECK ((auth = ANY (ARRAY['none'::text, 'token'::text, 'oauth'::text]))),
    CONSTRAINT mcp_servers_check CHECK (((oauth IS NOT NULL) = (auth = 'oauth'::text))),
    CONSTRAINT mcp_servers_name_check CHECK (((char_length(name) >= 1) AND (char_length(name) <= 100))),
    CONSTRAINT mcp_servers_prefix_check CHECK (((char_length(prefix) <= 20) AND (prefix ~ '^[a-z][a-z0-9]*(_[a-z0-9]+)*$'::text)))
);

ALTER TABLE ONLY public.mcp_servers FORCE ROW LEVEL SECURITY;


ALTER TABLE public.mcp_servers OWNER TO sibillo_owner;

--
-- Name: mcp_sign_ins; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.mcp_sign_ins (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    server_id uuid NOT NULL,
    server_generation uuid NOT NULL,
    state_hash bytea NOT NULL,
    code_verifier text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.mcp_sign_ins FORCE ROW LEVEL SECURITY;


ALTER TABLE public.mcp_sign_ins OWNER TO sibillo_owner;

--
-- Name: memory_items; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.memory_items (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    text text NOT NULL,
    origin text NOT NULL,
    untrusted boolean NOT NULL,
    conversation_id uuid,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT memory_items_check CHECK (((origin = 'assistant'::text) OR ((NOT untrusted) AND (conversation_id IS NULL)))),
    CONSTRAINT memory_items_origin_check CHECK ((origin = ANY (ARRAY['user'::text, 'assistant'::text]))),
    CONSTRAINT memory_items_text_check CHECK (((char_length(text) >= 1) AND (char_length(text) <= 500)))
);

ALTER TABLE ONLY public.memory_items FORCE ROW LEVEL SECURITY;


ALTER TABLE public.memory_items OWNER TO sibillo_owner;

--
-- Name: notification_subscriptions; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.notification_subscriptions (
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    device_session_id uuid NOT NULL,
    endpoint text NOT NULL,
    p256dh text NOT NULL,
    auth text NOT NULL,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.notification_subscriptions FORCE ROW LEVEL SECURITY;


ALTER TABLE public.notification_subscriptions OWNER TO sibillo_owner;

--
-- Name: pairing_attempts; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.pairing_attempts (
    id bigint NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.pairing_attempts FORCE ROW LEVEL SECURITY;


ALTER TABLE public.pairing_attempts OWNER TO sibillo_owner;

--
-- Name: pairing_attempts_id_seq; Type: SEQUENCE; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.pairing_attempts ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME public.pairing_attempts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: passkey_challenges; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.passkey_challenges (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    purpose text NOT NULL,
    token_hash bytea,
    challenge bytea NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT passkey_challenges_check CHECK (((token_hash IS NOT NULL) = (purpose = 'sign_in'::text))),
    CONSTRAINT passkey_challenges_purpose_check CHECK ((purpose = ANY (ARRAY['sign_in'::text, 'registration'::text])))
);

ALTER TABLE ONLY public.passkey_challenges FORCE ROW LEVEL SECURITY;


ALTER TABLE public.passkey_challenges OWNER TO sibillo_owner;

--
-- Name: passkeys; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.passkeys (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    credential_id bytea NOT NULL,
    public_key bytea NOT NULL,
    sign_count bigint NOT NULL,
    transports text[] DEFAULT '{}'::text[] NOT NULL,
    name text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    last_used_at timestamp with time zone,
    CONSTRAINT passkeys_name_check CHECK (((char_length(name) >= 1) AND (char_length(name) <= 100))),
    CONSTRAINT passkeys_sign_count_check CHECK ((sign_count >= 0))
);

ALTER TABLE ONLY public.passkeys FORCE ROW LEVEL SECURITY;


ALTER TABLE public.passkeys OWNER TO sibillo_owner;

--
-- Name: run_followers; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.run_followers (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    run_id uuid NOT NULL,
    seen_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.run_followers FORCE ROW LEVEL SECURITY;


ALTER TABLE public.run_followers OWNER TO sibillo_owner;

--
-- Name: runs; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.runs (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    parent_run_id uuid,
    kind text NOT NULL,
    turn_allows_internet_access boolean DEFAULT false NOT NULL,
    turn_denied_internet_access boolean DEFAULT false NOT NULL,
    task_grants boolean DEFAULT false NOT NULL,
    status text NOT NULL,
    error_code text,
    connection_id uuid,
    model_provider text,
    model_name text,
    last_event_seq integer,
    created_at timestamp with time zone NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    CONSTRAINT runs_kind_check CHECK ((kind = ANY (ARRAY['message'::text, 'resume'::text]))),
    CONSTRAINT runs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'interrupted'::text, 'completed'::text, 'failed'::text, 'cancelled'::text])))
);

ALTER TABLE ONLY public.runs FORCE ROW LEVEL SECURITY;


ALTER TABLE public.runs OWNER TO sibillo_owner;

--
-- Name: served_context_windows; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.served_context_windows (
    tenant_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    model text NOT NULL,
    context_window integer NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    CONSTRAINT served_context_windows_context_window_check CHECK (((context_window >= 1) AND (context_window <= 10000000))),
    CONSTRAINT served_context_windows_model_check CHECK ((model <> ''::text))
);

ALTER TABLE ONLY public.served_context_windows FORCE ROW LEVEL SECURITY;


ALTER TABLE public.served_context_windows OWNER TO sibillo_owner;

--
-- Name: skill_files; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.skill_files (
    skill_id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    path text NOT NULL,
    content bytea NOT NULL,
    executable boolean DEFAULT false NOT NULL,
    CONSTRAINT skill_files_path_check CHECK ((((char_length(path) >= 1) AND (char_length(path) <= 255)) AND (path !~ '(^|/)(\.|\.\.)?(/|$)'::text) AND ("left"(path, 1) <> '/'::text)))
);

ALTER TABLE ONLY public.skill_files FORCE ROW LEVEL SECURITY;


ALTER TABLE public.skill_files OWNER TO sibillo_owner;

--
-- Name: skills; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.skills (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    description text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    origin text NOT NULL,
    source_url text,
    conversation_id uuid,
    untrusted boolean NOT NULL,
    size_bytes bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT skills_check CHECK (((origin = 'import'::text) = (source_url IS NOT NULL))),
    CONSTRAINT skills_check1 CHECK (((origin = 'assistant'::text) = (conversation_id IS NOT NULL))),
    CONSTRAINT skills_description_check CHECK (((char_length(description) >= 1) AND (char_length(description) <= 1024))),
    CONSTRAINT skills_name_check CHECK (((char_length(name) >= 1) AND (char_length(name) <= 64))),
    CONSTRAINT skills_origin_check CHECK ((origin = ANY (ARRAY['user'::text, 'upload'::text, 'import'::text, 'assistant'::text]))),
    CONSTRAINT skills_size_bytes_check CHECK (((size_bytes >= 0) AND (size_bytes <= 10485760)))
);

ALTER TABLE ONLY public.skills FORCE ROW LEVEL SECURITY;


ALTER TABLE public.skills OWNER TO sibillo_owner;

--
-- Name: task_firings; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.task_firings (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    task_id uuid NOT NULL,
    trigger_id uuid,
    trigger_kind text NOT NULL,
    fire_key text NOT NULL,
    event jsonb,
    status text NOT NULL,
    without_grants boolean DEFAULT false NOT NULL,
    conversation_id uuid,
    created_at timestamp with time zone NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    CONSTRAINT task_firings_status_check CHECK ((status = ANY (ARRAY['waiting'::text, 'running'::text, 'done'::text]))),
    CONSTRAINT task_firings_trigger_kind_check CHECK ((trigger_kind = ANY (ARRAY['schedule'::text, 'webhook'::text, 'mcp_event'::text, 'device_event'::text, 'manual'::text])))
);

ALTER TABLE ONLY public.task_firings FORCE ROW LEVEL SECURITY;


ALTER TABLE public.task_firings OWNER TO sibillo_owner;

--
-- Name: task_grants; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.task_grants (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    task_id uuid NOT NULL,
    tool text NOT NULL,
    server_id uuid,
    arguments jsonb,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT task_grants_arguments_check CHECK (((arguments IS NULL) OR ((jsonb_typeof(arguments) = 'object'::text) AND (octet_length((arguments)::text) <= 4096)))),
    CONSTRAINT task_grants_check CHECK (((server_id IS NULL) OR (arguments IS NOT NULL))),
    CONSTRAINT task_grants_tool_check CHECK (((tool ~ '^[A-Za-z0-9_-]{1,64}$'::text) AND (tool <> ALL (ARRAY['web_search'::text, 'read_page'::text, 'request_internet_access'::text]))))
);

ALTER TABLE ONLY public.task_grants FORCE ROW LEVEL SECURITY;


ALTER TABLE public.task_grants OWNER TO sibillo_owner;

--
-- Name: task_triggers; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.task_triggers (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    task_id uuid NOT NULL,
    kind text NOT NULL,
    schedule_start timestamp without time zone,
    recurrence text[],
    next_fire_at timestamp with time zone,
    token_hash bytea,
    server_id uuid,
    server_generation uuid,
    event_name text,
    event_arguments jsonb,
    delivery text,
    device_id uuid,
    cursor text,
    next_poll_at timestamp with time zone,
    secret_ciphertext bytea,
    refresh_before timestamp with time zone,
    problem text,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT task_triggers_check CHECK (((kind = 'schedule'::text) = ((schedule_start IS NOT NULL) AND (recurrence IS NOT NULL)))),
    CONSTRAINT task_triggers_check1 CHECK (((kind = 'webhook'::text) = (token_hash IS NOT NULL))),
    CONSTRAINT task_triggers_check2 CHECK (((kind = 'mcp_event'::text) = ((server_id IS NOT NULL) AND (event_name IS NOT NULL) AND (delivery IS NOT NULL)))),
    CONSTRAINT task_triggers_check3 CHECK (((kind = 'device_event'::text) = (device_id IS NOT NULL))),
    CONSTRAINT task_triggers_delivery_check CHECK ((delivery = ANY (ARRAY['poll'::text, 'webhook'::text]))),
    CONSTRAINT task_triggers_event_arguments_check CHECK (((event_arguments IS NULL) OR ((jsonb_typeof(event_arguments) = 'object'::text) AND (octet_length((event_arguments)::text) <= 4096)))),
    CONSTRAINT task_triggers_kind_check CHECK ((kind = ANY (ARRAY['schedule'::text, 'webhook'::text, 'mcp_event'::text, 'device_event'::text]))),
    CONSTRAINT task_triggers_problem_check CHECK ((problem = ANY (ARRAY['not_accepted'::text, 'credential_missing'::text, 'unauthorized'::text, 'unreachable'::text, 'terminated'::text]))),
    CONSTRAINT task_triggers_recurrence_check CHECK ((cardinality(recurrence) <= 5))
);

ALTER TABLE ONLY public.task_triggers FORCE ROW LEVEL SECURITY;


ALTER TABLE public.task_triggers OWNER TO sibillo_owner;

--
-- Name: tasks; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.tasks (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    instructions text NOT NULL,
    connection_id uuid,
    model text,
    reasoning text DEFAULT 'on'::text NOT NULL,
    disabled_tools text[] DEFAULT '{}'::text[] NOT NULL,
    disabled_skills text[] DEFAULT '{}'::text[] NOT NULL,
    disabled_servers uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    uses_memory boolean DEFAULT false NOT NULL,
    internet_access boolean DEFAULT false NOT NULL,
    time_zone text NOT NULL,
    paused_at timestamp with time zone,
    skipped_count integer DEFAULT 0 NOT NULL,
    last_skipped_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT tasks_instructions_check CHECK (((char_length(instructions) >= 1) AND (char_length(instructions) <= 20000))),
    CONSTRAINT tasks_model_check CHECK ((model <> ''::text)),
    CONSTRAINT tasks_name_check CHECK (((char_length(name) >= 1) AND (char_length(name) <= 100))),
    CONSTRAINT tasks_reasoning_check CHECK ((reasoning = ANY (ARRAY['off'::text, 'on'::text, 'deep'::text]))),
    CONSTRAINT tasks_skipped_count_check CHECK ((skipped_count >= 0)),
    CONSTRAINT tasks_time_zone_check CHECK (((char_length(time_zone) >= 1) AND (char_length(time_zone) <= 64)))
);

ALTER TABLE ONLY public.tasks FORCE ROW LEVEL SECURITY;


ALTER TABLE public.tasks OWNER TO sibillo_owner;

--
-- Name: tenant_approval_settings; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.tenant_approval_settings (
    tenant_id uuid NOT NULL,
    mode text DEFAULT 'ask'::text NOT NULL,
    connection_id uuid,
    model text,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT tenant_approval_settings_mode_check CHECK ((mode = ANY (ARRAY['ask'::text, 'review'::text]))),
    CONSTRAINT tenant_approval_settings_model_check CHECK (((char_length(model) >= 1) AND (char_length(model) <= 200)))
);

ALTER TABLE ONLY public.tenant_approval_settings FORCE ROW LEVEL SECURITY;


ALTER TABLE public.tenant_approval_settings OWNER TO sibillo_owner;

--
-- Name: tenant_mcp_settings; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.tenant_mcp_settings (
    tenant_id uuid NOT NULL,
    servers_allowed boolean DEFAULT true NOT NULL,
    internal_origins text[] DEFAULT '{}'::text[] NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT tenant_mcp_settings_internal_origins_check CHECK ((cardinality(internal_origins) <= 20))
);

ALTER TABLE ONLY public.tenant_mcp_settings FORCE ROW LEVEL SECURITY;


ALTER TABLE public.tenant_mcp_settings OWNER TO sibillo_owner;

--
-- Name: tenants; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.tenants (
    id uuid NOT NULL,
    name text NOT NULL,
    created_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.tenants FORCE ROW LEVEL SECURITY;


ALTER TABLE public.tenants OWNER TO sibillo_owner;

--
-- Name: tool_permissions; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.tool_permissions (
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    subject_kind text NOT NULL,
    subject text NOT NULL,
    setting text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT tool_permissions_check CHECK ((((subject_kind = 'tool'::text) AND (subject <> ''::text)) OR ((subject_kind = 'class'::text) AND (subject = ANY (ARRAY['reads_private_data'::text, 'ingests_untrusted'::text, 'external_communication'::text, 'irreversible'::text, 'physical'::text]))))),
    CONSTRAINT tool_permissions_setting_check CHECK ((setting = ANY (ARRAY['allow'::text, 'ask'::text, 'deny'::text]))),
    CONSTRAINT tool_permissions_subject_kind_check CHECK ((subject_kind = ANY (ARRAY['tool'::text, 'class'::text])))
);

ALTER TABLE ONLY public.tool_permissions FORCE ROW LEVEL SECURITY;


ALTER TABLE public.tool_permissions OWNER TO sibillo_owner;

--
-- Name: usage_ledger; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.usage_ledger (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    conversation_id uuid,
    run_id uuid,
    purpose text NOT NULL,
    provider text NOT NULL,
    model text NOT NULL,
    input_tokens bigint DEFAULT 0 NOT NULL,
    cached_input_tokens bigint DEFAULT 0 NOT NULL,
    cache_write_tokens bigint DEFAULT 0 NOT NULL,
    output_tokens bigint DEFAULT 0 NOT NULL,
    cost numeric(20,10),
    currency text,
    price_source text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT usage_ledger_cache_write_tokens_check CHECK ((cache_write_tokens >= 0)),
    CONSTRAINT usage_ledger_cached_input_tokens_check CHECK ((cached_input_tokens >= 0)),
    CONSTRAINT usage_ledger_check CHECK (((cost IS NULL) = (currency IS NULL))),
    CONSTRAINT usage_ledger_currency_check CHECK ((currency ~ '^[A-Z]{3}$'::text)),
    CONSTRAINT usage_ledger_input_tokens_check CHECK ((input_tokens >= 0)),
    CONSTRAINT usage_ledger_output_tokens_check CHECK ((output_tokens >= 0)),
    CONSTRAINT usage_ledger_price_source_check CHECK ((price_source = ANY (ARRAY['provider'::text, 'catalog'::text, 'free'::text, 'unknown'::text]))),
    CONSTRAINT usage_ledger_purpose_check CHECK ((purpose = ANY (ARRAY['run'::text, 'title'::text, 'compaction'::text, 'speech'::text, 'memory'::text, 'delegation'::text, 'connection_test'::text, 'review'::text])))
);

ALTER TABLE ONLY public.usage_ledger FORCE ROW LEVEL SECURITY;


ALTER TABLE public.usage_ledger OWNER TO sibillo_owner;

--
-- Name: user_settings; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.user_settings (
    tenant_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    connection_id uuid,
    model text,
    reasoning text,
    disabled_tools text[] DEFAULT '{}'::text[] NOT NULL,
    disabled_servers uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    base_instructions text,
    additional_instructions text,
    language text,
    memory_enabled boolean DEFAULT true NOT NULL,
    disabled_builtin_skills text[] DEFAULT '{}'::text[] NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT user_settings_language_check CHECK (((length(language) <= 35) AND (language ~ '^[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?$'::text))),
    CONSTRAINT user_settings_model_check CHECK ((model <> ''::text)),
    CONSTRAINT user_settings_reasoning_check CHECK ((reasoning = ANY (ARRAY['off'::text, 'on'::text, 'deep'::text])))
);

ALTER TABLE ONLY public.user_settings FORCE ROW LEVEL SECURITY;


ALTER TABLE public.user_settings OWNER TO sibillo_owner;

--
-- Name: users; Type: TABLE; Schema: public; Owner: sibillo_owner
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    username text NOT NULL,
    display_name text NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL,
    instance_admin boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    disabled_at timestamp with time zone,
    password_change_required boolean DEFAULT false NOT NULL,
    CONSTRAINT users_role_check CHECK ((role = ANY (ARRAY['member'::text, 'tenant_admin'::text])))
);

ALTER TABLE ONLY public.users FORCE ROW LEVEL SECURITY;


ALTER TABLE public.users OWNER TO sibillo_owner;

--
-- Data for Name: alembic_version; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.alembic_version (version_num) FROM stdin;
0001_first_release
\.


--
-- Data for Name: audit_events; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.audit_events (id, tenant_id, owner_id, conversation_id, run_id, tool_call_id, tool, outcome, scope, reason, attempts, created_at) FROM stdin;
01a29d5b-0d5a-7f87-9ec0-129b7a8c1ab1	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	01a29d5b-0d5a-7fd3-8532-7293346cf59c	call-1	web_search	not_needed	\N	\N	0	2026-12-22 10:45:19.915009+00
01a29d5b-0de4-7ead-8dbe-cad8c7d5f477	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	01a29d5b-0de4-725d-8877-9e483b6563b6	call-1	web_search	not_needed	\N	\N	0	2026-12-22 10:45:20.04544+00
01a29d5b-0e63-7187-bc18-768601d7327d	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	01a29d5b-0e63-726f-8b09-72f89ea23dba	call-1	web_search	not_needed	\N	\N	0	2026-12-22 10:45:20.168894+00
\.


--
-- Data for Name: budgets; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.budgets (tenant_id, user_id, kind, amount, currency, period, time_zone, updated_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	tokens	1000.0000	\N	day	UTC	2026-12-22 10:45:19.907067+00
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	tokens	1000.0000	\N	day	UTC	2026-12-22 10:45:20.037997+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	tokens	1000.0000	\N	day	UTC	2026-12-22 10:45:20.162228+00
\.


--
-- Data for Name: compaction_checkpoints; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.compaction_checkpoints (run_id, tenant_id, owner_id, conversation_id, messages, created_at) FROM stdin;
01a29d5b-0d5a-7fd3-8532-7293346cf59c	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	[{"kind": "request", "parts": [{"content": "hello", "part_kind": "user-prompt"}]}]	2026-12-22 10:45:19.896105+00
01a29d5b-0de4-725d-8877-9e483b6563b6	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	[{"kind": "request", "parts": [{"content": "hello", "part_kind": "user-prompt"}]}]	2026-12-22 10:45:20.027275+00
01a29d5b-0e63-726f-8b09-72f89ea23dba	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	[{"kind": "request", "parts": [{"content": "hello", "part_kind": "user-prompt"}]}]	2026-12-22 10:45:20.152296+00
01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	[{"kind": "request", "parts": [{"scope": "conversation", "content": "You are Sibillo.", "metadata": null, "part_kind": "system-prompt", "timestamp": "2026-12-01T09:30:00Z", "context_id": null, "dynamic_ref": null}, {"content": ["What is in this picture?", {"data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "kind": "binary", "identifier": "c7a9c4", "media_type": "image/png", "vendor_metadata": null}], "part_kind": "user-prompt", "timestamp": "2026-12-01T09:30:00Z"}], "state": "complete", "run_id": null, "metadata": null, "timestamp": "2026-12-01T09:30:00Z", "instructions": null, "conversation_id": null}, {"kind": "response", "parts": [{"id": null, "content": "The user sent a picture.", "part_kind": "thinking", "signature": "signature", "provider_name": null, "provider_details": null}, {"id": null, "content": "Let me look at it.", "citations": null, "part_kind": "text", "provider_name": null, "provider_details": null}, {"id": null, "args": {"command": "file picture.png"}, "part_kind": "tool-call", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-1", "provider_name": null, "provider_details": null}], "state": "complete", "usage": {"cost": null, "details": {}, "input_tokens": 120, "audio_seconds": 0.0, "output_tokens": 40, "cache_read_tokens": 20, "cache_write_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0, "cache_write_1h_tokens": 0, "cache_audio_read_tokens": 0, "output_reasoning_tokens": 0}, "run_id": null, "metadata": null, "model_id": null, "timestamp": "2026-12-01T09:30:00Z", "model_name": "test-model", "provider_url": null, "finish_reason": "tool_call", "provider_name": "openai", "workspace_ref": null, "history_digest": null, "conversation_id": null, "failed_attempts": null, "canonical_system": null, "provider_details": null, "provider_response_id": null}, {"kind": "request", "parts": [{"retry": null, "content": "PNG image data, 1 x 1", "outcome": "success", "metadata": null, "part_kind": "tool-return", "timestamp": "2026-12-22T10:45:20.230946Z", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-1"}, {"retry": {"cause": "validation_error", "attempt": null, "max_retries": null}, "content": "Arguments were not valid.", "outcome": "retried", "metadata": null, "part_kind": "tool-return", "timestamp": "2026-12-22T10:45:20.230956Z", "tool_kind": null, "tool_name": "read_file", "tool_call_id": "call-2"}, {"retry": {"cause": "validation_error", "attempt": null, "max_retries": null}, "content": "Answer in one sentence.", "part_kind": "retry-feedback", "timestamp": "2026-12-22T10:45:20.230961Z"}], "state": "complete", "run_id": null, "metadata": null, "timestamp": "2026-12-01T09:30:00Z", "instructions": null, "conversation_id": null}, {"kind": "response", "parts": [{"id": null, "content": "A single transparent pixel.", "citations": null, "part_kind": "text", "provider_name": null, "provider_details": null}, {"id": null, "content": {"data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "kind": "binary", "identifier": "c7a9c4", "media_type": "image/png", "vendor_metadata": null}, "part_kind": "file", "provider_name": null, "provider_details": null}], "state": "complete", "usage": {"cost": null, "details": {}, "input_tokens": 200, "audio_seconds": 0.0, "output_tokens": 12, "cache_read_tokens": 0, "cache_write_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0, "cache_write_1h_tokens": 0, "cache_audio_read_tokens": 0, "output_reasoning_tokens": 0}, "run_id": null, "metadata": null, "model_id": null, "timestamp": "2026-12-01T09:30:00Z", "model_name": "test-model", "provider_url": null, "finish_reason": "stop", "provider_name": null, "workspace_ref": null, "history_digest": null, "conversation_id": null, "failed_attempts": null, "canonical_system": null, "provider_details": null, "provider_response_id": null}]	2026-12-22 10:45:20.286355+00
\.


--
-- Data for Name: connection_models; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.connection_models (tenant_id, connection_id, model, name, "position", context_window, tools, reasoning, images, kind, voices, input_price, cached_input_price, output_price, currency) FROM stdin;
\.


--
-- Data for Name: connection_statuses; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.connection_statuses (tenant_id, connection_id, state, since, reason, checked_at) FROM stdin;
\.


--
-- Data for Name: connections; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.connections (id, tenant_id, name, kind, base_url, location, api_key_ciphertext, private_network, default_model, transcription_model, speech_model, speech_voice, context_window, image_models, models_refreshed_at, server_product, server_version, created_at, updated_at) FROM stdin;
\.


--
-- Data for Name: conversation_messages; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.conversation_messages (run_id, seq, tenant_id, owner_id, conversation_id, message, text, created_at) FROM stdin;
01a29d5b-0d5a-7fd3-8532-7293346cf59c	1	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	{"kind": "request", "parts": [{"content": "hello", "part_kind": "user-prompt"}]}		2026-12-22 10:45:19.888556+00
01a29d5b-0de4-725d-8877-9e483b6563b6	1	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	{"kind": "request", "parts": [{"content": "hello", "part_kind": "user-prompt"}]}		2026-12-22 10:45:20.018979+00
01a29d5b-0e63-726f-8b09-72f89ea23dba	1	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	{"kind": "request", "parts": [{"content": "hello", "part_kind": "user-prompt"}]}		2026-12-22 10:45:20.145405+00
01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	1	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	{"kind": "request", "parts": [{"scope": "conversation", "content": "You are Sibillo.", "metadata": null, "part_kind": "system-prompt", "timestamp": "2026-12-01T09:30:00Z", "context_id": null, "dynamic_ref": null}, {"content": ["What is in this picture?", {"data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "kind": "binary", "identifier": "c7a9c4", "media_type": "image/png", "vendor_metadata": null}], "part_kind": "user-prompt", "timestamp": "2026-12-01T09:30:00Z"}], "state": "complete", "run_id": null, "metadata": null, "timestamp": "2026-12-01T09:30:00Z", "instructions": null, "conversation_id": null}		2026-12-22 10:45:20.272196+00
01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	2	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	{"kind": "response", "parts": [{"id": null, "content": "The user sent a picture.", "part_kind": "thinking", "signature": "signature", "provider_name": null, "provider_details": null}, {"id": null, "content": "Let me look at it.", "citations": null, "part_kind": "text", "provider_name": null, "provider_details": null}, {"id": null, "args": {"command": "file picture.png"}, "part_kind": "tool-call", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-1", "provider_name": null, "provider_details": null}], "state": "complete", "usage": {"cost": null, "details": {}, "input_tokens": 120, "audio_seconds": 0.0, "output_tokens": 40, "cache_read_tokens": 20, "cache_write_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0, "cache_write_1h_tokens": 0, "cache_audio_read_tokens": 0, "output_reasoning_tokens": 0}, "run_id": null, "metadata": null, "model_id": null, "timestamp": "2026-12-01T09:30:00Z", "model_name": "test-model", "provider_url": null, "finish_reason": "tool_call", "provider_name": "openai", "workspace_ref": null, "history_digest": null, "conversation_id": null, "failed_attempts": null, "canonical_system": null, "provider_details": null, "provider_response_id": null}		2026-12-22 10:45:20.27594+00
01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	3	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	{"kind": "request", "parts": [{"retry": null, "content": "PNG image data, 1 x 1", "outcome": "success", "metadata": null, "part_kind": "tool-return", "timestamp": "2026-12-22T10:45:20.230946Z", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-1"}, {"retry": {"cause": "validation_error", "attempt": null, "max_retries": null}, "content": "Arguments were not valid.", "outcome": "retried", "metadata": null, "part_kind": "tool-return", "timestamp": "2026-12-22T10:45:20.230956Z", "tool_kind": null, "tool_name": "read_file", "tool_call_id": "call-2"}, {"retry": {"cause": "validation_error", "attempt": null, "max_retries": null}, "content": "Answer in one sentence.", "part_kind": "retry-feedback", "timestamp": "2026-12-22T10:45:20.230961Z"}], "state": "complete", "run_id": null, "metadata": null, "timestamp": "2026-12-01T09:30:00Z", "instructions": null, "conversation_id": null}		2026-12-22 10:45:20.279522+00
01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	4	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	{"kind": "response", "parts": [{"id": null, "content": "A single transparent pixel.", "citations": null, "part_kind": "text", "provider_name": null, "provider_details": null}, {"id": null, "content": {"data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "kind": "binary", "identifier": "c7a9c4", "media_type": "image/png", "vendor_metadata": null}, "part_kind": "file", "provider_name": null, "provider_details": null}], "state": "complete", "usage": {"cost": null, "details": {}, "input_tokens": 200, "audio_seconds": 0.0, "output_tokens": 12, "cache_read_tokens": 0, "cache_write_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0, "cache_write_1h_tokens": 0, "cache_audio_read_tokens": 0, "output_reasoning_tokens": 0}, "run_id": null, "metadata": null, "model_id": null, "timestamp": "2026-12-01T09:30:00Z", "model_name": "test-model", "provider_url": null, "finish_reason": "stop", "provider_name": null, "workspace_ref": null, "history_digest": null, "conversation_id": null, "failed_attempts": null, "canonical_system": null, "provider_details": null, "provider_response_id": null}		2026-12-22 10:45:20.282981+00
\.


--
-- Data for Name: conversation_plans; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.conversation_plans (conversation_id, tenant_id, owner_id, items, updated_at) FROM stdin;
01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	[{"id": "a", "status": "pending", "content": "Test step"}]	2026-12-22 10:45:19.880962+00
01a29d5b-0de4-72a3-9070-5afd745360fc	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	[{"id": "a", "status": "pending", "content": "Test step"}]	2026-12-22 10:45:20.012124+00
01a29d5b-0e63-72cd-90dd-38a840cda352	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	[{"id": "a", "status": "pending", "content": "Test step"}]	2026-12-22 10:45:20.138396+00
\.


--
-- Data for Name: conversations; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.conversations (id, tenant_id, owner_id, title, active_run_id, pending_interrupts, approvals_expire_at, temporary, task_id, task_name, archived_at, connection_id, model, reasoning, disabled_tools, disabled_skills, disabled_servers, allowed_internet_access, allowed_tools, leftovers_untrusted, base_instructions, additional_instructions, folder_id, pinned_at, forked_from_conversation_id, forked_from_run_id, last_message_at, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	Test conversation	\N	\N	\N	f	\N	\N	\N	\N	\N	on	{}	{}	{}	f	{}	f	\N	\N	01a29d5b-0d5a-798f-9f30-df86476f8ade	\N	\N	\N	2026-12-22 10:45:19.872189+00	2026-12-22 10:45:19.872189+00	2026-12-22 10:45:19.872189+00
01a29d5b-0de4-72a3-9070-5afd745360fc	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	Test conversation	\N	\N	\N	f	\N	\N	\N	\N	\N	on	{}	{}	{}	f	{}	f	\N	\N	01a29d5b-0de4-7a4a-968b-bd37cb25142e	\N	\N	\N	2026-12-22 10:45:20.008361+00	2026-12-22 10:45:20.008361+00	2026-12-22 10:45:20.008361+00
01a29d5b-0e63-72cd-90dd-38a840cda352	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	Test conversation	\N	\N	\N	f	\N	\N	\N	\N	\N	on	{}	{}	{}	f	{}	f	\N	\N	01a29d5b-0e63-7828-93b3-e8d08c98ee99	\N	\N	\N	2026-12-22 10:45:20.13487+00	2026-12-22 10:45:20.13487+00	2026-12-22 10:45:20.13487+00
01a29d5b-0ee6-7d05-8707-9b0a44d6477f	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	Stored documents	01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	{"calls": [{"id": null, "args": {"questions": [{"options": [{"label": "A"}, {"label": "B"}], "question": "Which one?"}]}, "part_kind": "tool-call", "tool_kind": null, "tool_name": "ask_user_question", "tool_call_id": "call-3", "provider_name": null, "provider_details": null}], "metadata": {"call-4": {"reason": "consequential", "scopes": ["once", "conversation"]}}, "approvals": [{"id": null, "args": {"command": "rm notes.txt"}, "part_kind": "tool-call", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-4", "provider_name": null, "provider_details": null}]}	\N	f	\N	\N	\N	\N	\N	on	{}	{}	{}	f	{}	f	\N	\N	\N	\N	\N	\N	2026-12-22 10:45:20.256903+00	2026-12-22 10:45:20.256903+00	2026-12-22 10:45:20.256903+00
\.


--
-- Data for Name: delegations; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.delegations (id, tenant_id, owner_id, conversation_id, run_id, tool_call_id, brief, status, error_code, untrusted, report, messages, created_at, started_at, finished_at) FROM stdin;
01a29d5b-0d5a-7de8-a0ee-d59ae7f205e1	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	01a29d5b-0d5a-7fd3-8532-7293346cf59c	call-1	A brief	completed	\N	f	\N	[]	2026-12-22 10:45:19.892423+00	\N	\N
01a29d5b-0de4-7984-b55a-5715188fb67f	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	01a29d5b-0de4-725d-8877-9e483b6563b6	call-1	A brief	completed	\N	f	\N	[]	2026-12-22 10:45:20.022348+00	\N	\N
01a29d5b-0e63-7cfc-8cf6-ea11e3c9670a	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	01a29d5b-0e63-726f-8b09-72f89ea23dba	call-1	A brief	completed	\N	f	\N	[]	2026-12-22 10:45:20.148932+00	\N	\N
01a29d5b-0ee6-79cc-a74a-47e24407863d	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	call-5	Describe the picture.	completed	\N	f	A pixel.	[{"kind": "request", "parts": [{"scope": "conversation", "content": "You are Sibillo.", "metadata": null, "part_kind": "system-prompt", "timestamp": "2026-12-01T09:30:00Z", "context_id": null, "dynamic_ref": null}, {"content": ["What is in this picture?", {"data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "kind": "binary", "identifier": "c7a9c4", "media_type": "image/png", "vendor_metadata": null}], "part_kind": "user-prompt", "timestamp": "2026-12-01T09:30:00Z"}], "state": "complete", "run_id": null, "metadata": null, "timestamp": "2026-12-01T09:30:00Z", "instructions": null, "conversation_id": null}, {"kind": "response", "parts": [{"id": null, "content": "The user sent a picture.", "part_kind": "thinking", "signature": "signature", "provider_name": null, "provider_details": null}, {"id": null, "content": "Let me look at it.", "citations": null, "part_kind": "text", "provider_name": null, "provider_details": null}, {"id": null, "args": {"command": "file picture.png"}, "part_kind": "tool-call", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-1", "provider_name": null, "provider_details": null}], "state": "complete", "usage": {"cost": null, "details": {}, "input_tokens": 120, "audio_seconds": 0.0, "output_tokens": 40, "cache_read_tokens": 20, "cache_write_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0, "cache_write_1h_tokens": 0, "cache_audio_read_tokens": 0, "output_reasoning_tokens": 0}, "run_id": null, "metadata": null, "model_id": null, "timestamp": "2026-12-01T09:30:00Z", "model_name": "test-model", "provider_url": null, "finish_reason": "tool_call", "provider_name": "openai", "workspace_ref": null, "history_digest": null, "conversation_id": null, "failed_attempts": null, "canonical_system": null, "provider_details": null, "provider_response_id": null}, {"kind": "request", "parts": [{"retry": null, "content": "PNG image data, 1 x 1", "outcome": "success", "metadata": null, "part_kind": "tool-return", "timestamp": "2026-12-22T10:45:20.230946Z", "tool_kind": null, "tool_name": "run_command", "tool_call_id": "call-1"}, {"retry": {"cause": "validation_error", "attempt": null, "max_retries": null}, "content": "Arguments were not valid.", "outcome": "retried", "metadata": null, "part_kind": "tool-return", "timestamp": "2026-12-22T10:45:20.230956Z", "tool_kind": null, "tool_name": "read_file", "tool_call_id": "call-2"}, {"retry": {"cause": "validation_error", "attempt": null, "max_retries": null}, "content": "Answer in one sentence.", "part_kind": "retry-feedback", "timestamp": "2026-12-22T10:45:20.230961Z"}], "state": "complete", "run_id": null, "metadata": null, "timestamp": "2026-12-01T09:30:00Z", "instructions": null, "conversation_id": null}, {"kind": "response", "parts": [{"id": null, "content": "A single transparent pixel.", "citations": null, "part_kind": "text", "provider_name": null, "provider_details": null}, {"id": null, "content": {"data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "kind": "binary", "identifier": "c7a9c4", "media_type": "image/png", "vendor_metadata": null}, "part_kind": "file", "provider_name": null, "provider_details": null}], "state": "complete", "usage": {"cost": null, "details": {}, "input_tokens": 200, "audio_seconds": 0.0, "output_tokens": 12, "cache_read_tokens": 0, "cache_write_tokens": 0, "input_audio_tokens": 0, "output_audio_tokens": 0, "cache_write_1h_tokens": 0, "cache_audio_read_tokens": 0, "output_reasoning_tokens": 0}, "run_id": null, "metadata": null, "model_id": null, "timestamp": "2026-12-01T09:30:00Z", "model_name": "test-model", "provider_url": null, "finish_reason": "stop", "provider_name": null, "workspace_ref": null, "history_digest": null, "conversation_id": null, "failed_attempts": null, "canonical_system": null, "provider_details": null, "provider_response_id": null}]	2026-12-22 10:45:20.290199+00	\N	\N
\.


--
-- Data for Name: device_calls; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.device_calls (id, tenant_id, owner_id, conversation_id, run_id, tool_call_id, session_id, tool, arguments, status, sent_connection_id, result, created_at, answered_at) FROM stdin;
01a29d5b-0d5a-7b4b-ac38-90fd5c1b626d	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	01a29d5b-0d5a-7fd3-8532-7293346cf59c	call-device	01a29d5b-0d5a-7013-986c-79d557a2c4ed	current_location	{}	pending	\N	\N	2026-12-22 10:45:19.94905+00	\N
01a29d5b-0de4-7860-85d0-d600478e788b	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	01a29d5b-0de4-725d-8877-9e483b6563b6	call-device	01a29d5b-0de4-7ef9-a15b-26b50c35c6b0	current_location	{}	pending	\N	\N	2026-12-22 10:45:20.078666+00	\N
01a29d5b-0e63-73c2-8c5b-b3e7afbad97f	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	01a29d5b-0e63-726f-8b09-72f89ea23dba	call-device	01a29d5b-0e63-7d5b-95e6-0c1768f5a6ba	current_location	{}	pending	\N	\N	2026-12-22 10:45:20.200305+00	\N
\.


--
-- Data for Name: device_connections; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.device_connections (id, tenant_id, user_id, session_id, opened_at, seen_at, closed_at) FROM stdin;
01a29d5b-0d5a-7355-90e0-b5e4747112d2	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7013-986c-79d557a2c4ed	2026-12-22 10:45:19.945429+00	2026-12-22 10:45:19.945429+00	\N
01a29d5b-0de4-7b4d-8689-d941b05d8164	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-7ef9-a15b-26b50c35c6b0	2026-12-22 10:45:20.075271+00	2026-12-22 10:45:20.075271+00	\N
01a29d5b-0e63-7232-876f-3283190400e2	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7d5b-95e6-0c1768f5a6ba	2026-12-22 10:45:20.196642+00	2026-12-22 10:45:20.196642+00	\N
\.


--
-- Data for Name: device_events; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.device_events (id, tenant_id, owner_id, session_id, event_id, description, data, account, emitted_at, received_at, outcomes) FROM stdin;
01a29d5b-0d5a-75d4-8824-234d8b5d2291	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7013-986c-79d557a2c4ed	01a29d5b-0d5a-75d4-8824-234d8b5d2291	Backup failed		root	2026-12-22 10:45:19.953005+00	2026-12-22 10:45:19.953005+00	[]
01a29d5b-0de4-75a1-8408-4fac98b38da2	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-7ef9-a15b-26b50c35c6b0	01a29d5b-0de4-75a1-8408-4fac98b38da2	Backup failed		root	2026-12-22 10:45:20.082338+00	2026-12-22 10:45:20.082338+00	[]
01a29d5b-0e63-7350-8f5b-4e63d8aa3adb	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7d5b-95e6-0c1768f5a6ba	01a29d5b-0e63-7350-8f5b-4e63d8aa3adb	Backup failed		root	2026-12-22 10:45:20.204127+00	2026-12-22 10:45:20.204127+00	[]
\.


--
-- Data for Name: device_pairings; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.device_pairings (id, code_hash, poll_hash, hostname, os, version, source, protocol, requested_at, expires_at, tenant_id, user_id, session_id, confirmed_at, claimed_at) FROM stdin;
\.


--
-- Data for Name: device_sessions; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.device_sessions (id, tenant_id, user_id, token_hash, device_name, created_at, last_used_at, expires_at, revoked_at, device_status, status_at, device_tools, kind, needs_update, event_cursor) FROM stdin;
01a29d5b-0d5a-7013-986c-79d557a2c4ed	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	\\x01a29d5b0d5a70739527c41e8cedad2b01a29d5b0d5a70739527c41e8cedad2b	test device	2026-12-22 10:45:19.838339+00	2026-12-22 10:45:19.838339+00	2026-12-23 10:45:19.838339+00	\N	\N	\N	{}	sibillo-web	\N	\N
01a29d5b-0de4-7ef9-a15b-26b50c35c6b0	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	\\x01a29d5b0de47664b6b2b3a9b893a90301a29d5b0de47664b6b2b3a9b893a903	test device	2026-12-22 10:45:19.976764+00	2026-12-22 10:45:19.976764+00	2026-12-23 10:45:19.976764+00	\N	\N	\N	{}	sibillo-web	\N	\N
01a29d5b-0e63-7d5b-95e6-0c1768f5a6ba	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	\\x01a29d5b0e637861b106bf102aafe9c501a29d5b0e637861b106bf102aafe9c5	test device	2026-12-22 10:45:20.102893+00	2026-12-22 10:45:20.102893+00	2026-12-23 10:45:20.102893+00	\N	\N	\N	{}	sibillo-web	\N	\N
\.


--
-- Data for Name: egress_policies; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.egress_policies (tenant_id, user_id, set_by, policy, updated_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	user	local_only	2026-12-22 10:45:19.91114+00
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	user	local_only	2026-12-22 10:45:20.042044+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	user	local_only	2026-12-22 10:45:20.165577+00
\.


--
-- Data for Name: folders; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.folders (id, tenant_id, owner_id, name, pinned_at, collapsed, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-798f-9f30-df86476f8ade	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	Test folder	\N	f	2026-12-22 10:45:19.852783+00	2026-12-22 10:45:19.852783+00
01a29d5b-0de4-7a4a-968b-bd37cb25142e	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	Test folder	\N	f	2026-12-22 10:45:19.990164+00	2026-12-22 10:45:19.990164+00
01a29d5b-0e63-7828-93b3-e8d08c98ee99	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	Test folder	\N	f	2026-12-22 10:45:20.11812+00	2026-12-22 10:45:20.11812+00
\.


--
-- Data for Name: identity_sign_ins; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.identity_sign_ins (id, purpose, tenant_id, user_id, state_hash, browser_hash, code_verifier, nonce, source, created_at, expires_at) FROM stdin;
\.


--
-- Data for Name: linked_identities; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.linked_identities (id, tenant_id, user_id, issuer, subject, label, created_at, last_used_at) FROM stdin;
01a29d5b-0d65-763c-9af1-076d0204e93a	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	https://idp.example	subject-01a29d5b-0d5a-7073-9527-c41e8cedad2b	Test identity	2026-12-22 10:45:19.845704+00	\N
01a29d5b-0def-7b14-9318-259fcfeac396	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	https://idp.example	subject-01a29d5b-0de4-7664-b6b2-b3a9b893a903	Test identity	2026-12-22 10:45:19.983524+00	\N
01a29d5b-0e6e-71b9-a856-0b952f544fb0	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	https://idp.example	subject-01a29d5b-0e63-7861-b106-bf102aafe9c5	Test identity	2026-12-22 10:45:20.111136+00	\N
\.


--
-- Data for Name: login_attempts; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.login_attempts (id, username, source, success, created_at) FROM stdin;
\.


--
-- Data for Name: mcp_credentials; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.mcp_credentials (id, tenant_id, owner_id, server_id, server_generation, kind, access_token_ciphertext, refresh_token_ciphertext, expires_at, status, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-75f2-bd57-d74af4597c0d	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7478-8b2f-c603b28109ff	01a29d5b-0d5a-7478-8b2f-c603b28109ff	token	\\x63697068657274657874	\N	\N	valid	2026-12-22 10:45:19.930693+00	2026-12-22 10:45:19.930693+00
01a29d5b-0de4-7d15-be07-a70f9dc03181	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	token	\\x63697068657274657874	\N	\N	valid	2026-12-22 10:45:20.060725+00	2026-12-22 10:45:20.060725+00
01a29d5b-0e63-71a5-a04b-4d4f696b8032	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	token	\\x63697068657274657874	\N	\N	valid	2026-12-22 10:45:20.182165+00	2026-12-22 10:45:20.182165+00
\.


--
-- Data for Name: mcp_server_events; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.mcp_server_events (tenant_id, owner_id, server_id, name, listed, accepted, problem, accepted_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7478-8b2f-c603b28109ff	door_opened	{"delivery": ["poll"], "description": "x", "inputSchema": {}, "payloadSchema": {}}	\N	\N	\N
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	door_opened	{"delivery": ["poll"], "description": "x", "inputSchema": {}, "payloadSchema": {}}	\N	\N	\N
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	door_opened	{"delivery": ["poll"], "description": "x", "inputSchema": {}, "payloadSchema": {}}	\N	\N	\N
\.


--
-- Data for Name: mcp_server_tools; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.mcp_server_tools (tenant_id, owner_id, server_id, name, listed, accepted, problem, accepted_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7478-8b2f-c603b28109ff	turn_on	{"title": null, "annotations": null, "description": "x", "inputSchema": {}}	\N	\N	\N
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	turn_on	{"title": null, "annotations": null, "description": "x", "inputSchema": {}}	\N	\N	\N
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	turn_on	{"title": null, "annotations": null, "description": "x", "inputSchema": {}}	\N	\N	\N
\.


--
-- Data for Name: mcp_servers; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.mcp_servers (id, tenant_id, owner_id, name, prefix, url, auth, generation, oauth, oauth_client_secret_ciphertext, private_network, server_name, server_version, listed_at, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-7478-8b2f-c603b28109ff	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	Server 01a29d5b-0d5a-7478-8b2f-c603b28109ff	wb28109ff	https://mcp.example/mcp	token	01a29d5b-0d5a-7478-8b2f-c603b28109ff	\N	\N	f	\N	\N	\N	2026-12-22 10:45:19.919171+00	2026-12-22 10:45:19.919171+00
01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	Server 01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	wba0f087e	https://mcp.example/mcp	token	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	\N	\N	f	\N	\N	\N	2026-12-22 10:45:20.048952+00	2026-12-22 10:45:20.048952+00
01a29d5b-0e63-7502-a660-1aa3b5ee15fe	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	Server 01a29d5b-0e63-7502-a660-1aa3b5ee15fe	wb5ee15fe	https://mcp.example/mcp	token	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	\N	\N	f	\N	\N	\N	2026-12-22 10:45:20.172163+00	2026-12-22 10:45:20.172163+00
\.


--
-- Data for Name: mcp_sign_ins; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.mcp_sign_ins (id, tenant_id, owner_id, server_id, server_generation, state_hash, code_verifier, created_at, expires_at) FROM stdin;
01a29d5b-0d5a-736a-bb91-29d43a37b05c	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7478-8b2f-c603b28109ff	01a29d5b-0d5a-7478-8b2f-c603b28109ff	\\x01a29d5b0d5a736abb9129d43a37b05c01a29d5b0d5a736abb9129d43a37b05c	verifier	2026-12-22 10:45:19.934701+00	2026-12-22 10:55:19.934701+00
01a29d5b-0de4-705c-8671-9e242b490f17	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	01a29d5b-0de4-74ae-9fe8-9ab5ba0f087e	\\x01a29d5b0de4705c86719e242b490f1701a29d5b0de4705c86719e242b490f17	verifier	2026-12-22 10:45:20.064827+00	2026-12-22 10:55:20.064827+00
01a29d5b-0e63-74f0-afc7-f1e58b524ff4	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	01a29d5b-0e63-7502-a660-1aa3b5ee15fe	\\x01a29d5b0e6374f0afc7f1e58b524ff401a29d5b0e6374f0afc7f1e58b524ff4	verifier	2026-12-22 10:45:20.185574+00	2026-12-22 10:55:20.185574+00
\.


--
-- Data for Name: memory_items; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.memory_items (id, tenant_id, owner_id, text, origin, untrusted, conversation_id, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-713a-9e64-efcb52619d85	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	Test memory item	user	f	\N	2026-12-22 10:45:19.859687+00	2026-12-22 10:45:19.859687+00
01a29d5b-0de4-7161-8eaf-4587ef6e1f3d	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	Test memory item	user	f	\N	2026-12-22 10:45:19.996787+00	2026-12-22 10:45:19.996787+00
01a29d5b-0e63-7d65-90e4-b30f63250d12	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	Test memory item	user	f	\N	2026-12-22 10:45:20.124746+00	2026-12-22 10:45:20.124746+00
\.


--
-- Data for Name: notification_subscriptions; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.notification_subscriptions (tenant_id, owner_id, device_session_id, endpoint, p256dh, auth, created_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7013-986c-79d557a2c4ed	https://fcm.googleapis.com/fcm/send/01a29d5b-0d5a-7013-986c-79d557a2c4ed	p256dh	auth	2026-12-22 10:45:19.938297+00
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-7ef9-a15b-26b50c35c6b0	https://fcm.googleapis.com/fcm/send/01a29d5b-0de4-7ef9-a15b-26b50c35c6b0	p256dh	auth	2026-12-22 10:45:20.068415+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-7d5b-95e6-0c1768f5a6ba	https://fcm.googleapis.com/fcm/send/01a29d5b-0e63-7d5b-95e6-0c1768f5a6ba	p256dh	auth	2026-12-22 10:45:20.189005+00
\.


--
-- Data for Name: pairing_attempts; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.pairing_attempts (id, tenant_id, user_id, created_at) FROM stdin;
\.


--
-- Data for Name: passkey_challenges; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.passkey_challenges (id, tenant_id, user_id, purpose, token_hash, challenge, created_at, expires_at) FROM stdin;
01a29d5b-0d5a-776f-8085-25efb9d8ccc8	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	sign_in	\\x01a29d5b0d5a776f808525efb9d8ccc801a29d5b0d5a776f808525efb9d8ccc8	\\x01a29d5b0d5a776f808525efb9d8ccc801a29d5b0d5a776f808525efb9d8ccc8	2026-12-22 10:45:19.849278+00	2026-12-22 10:50:19.849278+00
01a29d5b-0de4-7ed5-982c-8e7f35de7652	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	sign_in	\\x01a29d5b0de47ed5982c8e7f35de765201a29d5b0de47ed5982c8e7f35de7652	\\x01a29d5b0de47ed5982c8e7f35de765201a29d5b0de47ed5982c8e7f35de7652	2026-12-22 10:45:19.986814+00	2026-12-22 10:50:19.986814+00
01a29d5b-0e63-756a-a958-fe3cc7d9bf4d	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	sign_in	\\x01a29d5b0e63756aa958fe3cc7d9bf4d01a29d5b0e63756aa958fe3cc7d9bf4d	\\x01a29d5b0e63756aa958fe3cc7d9bf4d01a29d5b0e63756aa958fe3cc7d9bf4d	2026-12-22 10:45:20.114752+00	2026-12-22 10:50:20.114752+00
\.


--
-- Data for Name: passkeys; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.passkeys (id, tenant_id, user_id, credential_id, public_key, sign_count, transports, name, created_at, last_used_at) FROM stdin;
01a29d5b-0d5a-7268-8072-bbf3c6669d5c	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	\\x01a29d5b0d5a70739527c41e8cedad2b	\\x74657374206b6579	0	{}	Test passkey	2026-12-22 10:45:19.841992+00	\N
01a29d5b-0de4-7d6d-b9bb-995c9f113a92	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	\\x01a29d5b0de47664b6b2b3a9b893a903	\\x74657374206b6579	0	{}	Test passkey	2026-12-22 10:45:19.980152+00	\N
01a29d5b-0e63-7a73-9c0a-e81a8356ac0a	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	\\x01a29d5b0e637861b106bf102aafe9c5	\\x74657374206b6579	0	{}	Test passkey	2026-12-22 10:45:20.106364+00	\N
\.


--
-- Data for Name: run_followers; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.run_followers (id, tenant_id, owner_id, run_id, seen_at) FROM stdin;
01a29d5b-0d5a-73b7-b607-20ac5f80b6ac	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7fd3-8532-7293346cf59c	2026-12-22 10:45:19.941854+00
01a29d5b-0de4-77cd-80f8-f30559e73c9b	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-725d-8877-9e483b6563b6	2026-12-22 10:45:20.071767+00
01a29d5b-0e63-7eb2-b202-5b8bd0568a4a	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-726f-8b09-72f89ea23dba	2026-12-22 10:45:20.192802+00
\.


--
-- Data for Name: runs; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.runs (id, tenant_id, owner_id, conversation_id, parent_run_id, kind, turn_allows_internet_access, turn_denied_internet_access, task_grants, status, error_code, connection_id, model_provider, model_name, last_event_seq, created_at, started_at, finished_at) FROM stdin;
01a29d5b-0d5a-7fd3-8532-7293346cf59c	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	\N	message	f	f	f	completed	\N	\N	\N	\N	\N	2026-12-22 10:45:19.884524+00	\N	\N
01a29d5b-0de4-725d-8877-9e483b6563b6	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	\N	message	f	f	f	completed	\N	\N	\N	\N	\N	2026-12-22 10:45:20.015441+00	\N	\N
01a29d5b-0e63-726f-8b09-72f89ea23dba	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	\N	message	f	f	f	completed	\N	\N	\N	\N	\N	2026-12-22 10:45:20.141707+00	\N	\N
01a29d5b-0ee6-74c1-bb8d-2ce5cdfacd57	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0ee6-7d05-8707-9b0a44d6477f	\N	message	f	f	f	interrupted	\N	\N	\N	\N	\N	2026-12-22 10:45:20.262743+00	\N	\N
\.


--
-- Data for Name: served_context_windows; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.served_context_windows (tenant_id, connection_id, model, context_window, observed_at) FROM stdin;
\.


--
-- Data for Name: skill_files; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.skill_files (skill_id, tenant_id, owner_id, path, content, executable) FROM stdin;
01a29d5b-0d5a-7cbf-aae6-1fb2902198b7	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	SKILL.md	\\x74657374	f
01a29d5b-0de4-7e5a-b88f-70dc408b2f61	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	SKILL.md	\\x74657374	f
01a29d5b-0e63-744c-acc0-ae34047013d3	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	SKILL.md	\\x74657374	f
\.


--
-- Data for Name: skills; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.skills (id, tenant_id, owner_id, name, description, enabled, origin, source_url, conversation_id, untrusted, size_bytes, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-7cbf-aae6-1fb2902198b7	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	test-01a29d5b	A test skill.	t	user	\N	\N	f	4	2026-12-22 10:45:19.863341+00	2026-12-22 10:45:19.863341+00
01a29d5b-0de4-7e5a-b88f-70dc408b2f61	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	test-01a29d5b	A test skill.	t	user	\N	\N	f	4	2026-12-22 10:45:20.000649+00	2026-12-22 10:45:20.000649+00
01a29d5b-0e63-744c-acc0-ae34047013d3	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	test-01a29d5b	A test skill.	t	user	\N	\N	f	4	2026-12-22 10:45:20.128122+00	2026-12-22 10:45:20.128122+00
\.


--
-- Data for Name: task_firings; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.task_firings (id, tenant_id, owner_id, task_id, trigger_id, trigger_kind, fire_key, event, status, without_grants, conversation_id, created_at, started_at, finished_at) FROM stdin;
01a29d5b-0d5a-7a67-991b-3aec63f5b354	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7063-bf6b-e60705e05c47	01a29d5b-0d5a-764c-a337-e77cc59ced9e	schedule	01a29d5b-0d5a-764c-a337-e77cc59ced9e:fired	\N	done	f	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	2026-12-22 10:45:19.968493+00	2026-12-22 10:45:19.968493+00	2026-12-22 10:45:19.968493+00
01a29d5b-0de4-7e47-b4c2-1ade9c53c8cb	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-7f23-a138-33a2e33e7b63	01a29d5b-0de4-7df0-8802-c8e60685a611	schedule	01a29d5b-0de4-7df0-8802-c8e60685a611:fired	\N	done	f	01a29d5b-0de4-72a3-9070-5afd745360fc	2026-12-22 10:45:20.095933+00	2026-12-22 10:45:20.095933+00	2026-12-22 10:45:20.095933+00
01a29d5b-0e63-7cb6-b2c7-6b0417ae9836	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72da-96b0-ee503272dbf6	01a29d5b-0e63-7644-b488-395a3bc898ef	schedule	01a29d5b-0e63-7644-b488-395a3bc898ef:fired	\N	done	f	01a29d5b-0e63-72cd-90dd-38a840cda352	2026-12-22 10:45:20.218783+00	2026-12-22 10:45:20.218783+00	2026-12-22 10:45:20.218783+00
\.


--
-- Data for Name: task_grants; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.task_grants (id, tenant_id, owner_id, task_id, tool, server_id, arguments, created_at) FROM stdin;
01a29d5b-0d5a-73b5-bb28-b9932574561e	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7063-bf6b-e60705e05c47	read_file	\N	\N	2026-12-22 10:45:19.960592+00
01a29d5b-0de4-7a24-b768-1116ea892fb3	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-7f23-a138-33a2e33e7b63	read_file	\N	\N	2026-12-22 10:45:20.089065+00
01a29d5b-0e63-7f10-9db4-0b720954391f	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72da-96b0-ee503272dbf6	read_file	\N	\N	2026-12-22 10:45:20.21086+00
\.


--
-- Data for Name: task_triggers; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.task_triggers (id, tenant_id, owner_id, task_id, kind, schedule_start, recurrence, next_fire_at, token_hash, server_id, server_generation, event_name, event_arguments, delivery, device_id, cursor, next_poll_at, secret_ciphertext, refresh_before, problem, created_at) FROM stdin;
01a29d5b-0d5a-764c-a337-e77cc59ced9e	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7063-bf6b-e60705e05c47	schedule	2026-01-01 07:00:00	{RRULE:FREQ=DAILY}	2026-12-23 10:45:19.964401+00	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	2026-12-22 10:45:19.964401+00
01a29d5b-0de4-7df0-8802-c8e60685a611	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-7f23-a138-33a2e33e7b63	schedule	2026-01-01 07:00:00	{RRULE:FREQ=DAILY}	2026-12-23 10:45:20.092467+00	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	2026-12-22 10:45:20.092467+00
01a29d5b-0e63-7644-b488-395a3bc898ef	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72da-96b0-ee503272dbf6	schedule	2026-01-01 07:00:00	{RRULE:FREQ=DAILY}	2026-12-23 10:45:20.214262+00	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	\N	2026-12-22 10:45:20.214262+00
\.


--
-- Data for Name: tasks; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.tasks (id, tenant_id, owner_id, name, instructions, connection_id, model, reasoning, disabled_tools, disabled_skills, disabled_servers, uses_memory, internet_access, time_zone, paused_at, skipped_count, last_skipped_at, created_at, updated_at) FROM stdin;
01a29d5b-0d5a-7063-bf6b-e60705e05c47	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	Test task	Say hello.	\N	\N	on	{}	{}	{}	f	f	Europe/Rome	\N	0	\N	2026-12-22 10:45:19.956761+00	2026-12-22 10:45:19.956761+00
01a29d5b-0de4-7f23-a138-33a2e33e7b63	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	Test task	Say hello.	\N	\N	on	{}	{}	{}	f	f	Europe/Rome	\N	0	\N	2026-12-22 10:45:20.085674+00	2026-12-22 10:45:20.085674+00
01a29d5b-0e63-72da-96b0-ee503272dbf6	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	Test task	Say hello.	\N	\N	on	{}	{}	{}	f	f	Europe/Rome	\N	0	\N	2026-12-22 10:45:20.207493+00	2026-12-22 10:45:20.207493+00
\.


--
-- Data for Name: tenant_approval_settings; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.tenant_approval_settings (tenant_id, mode, connection_id, model, updated_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	ask	\N	\N	2026-12-22 10:45:19.821294+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	ask	\N	\N	2026-12-22 10:45:19.831335+00
\.


--
-- Data for Name: tenant_mcp_settings; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.tenant_mcp_settings (tenant_id, servers_allowed, internal_origins, updated_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	t	{}	2026-12-22 10:45:19.816501+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	t	{}	2026-12-22 10:45:19.828088+00
\.


--
-- Data for Name: tenants; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.tenants (id, name, created_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	tenant-01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	2026-12-22 10:45:19.804347+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	tenant-01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	2026-12-22 10:45:19.824977+00
\.


--
-- Data for Name: tool_permissions; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.tool_permissions (tenant_id, user_id, subject_kind, subject, setting, updated_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	tool	web_search	ask	2026-12-22 10:45:19.903636+00
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	tool	web_search	ask	2026-12-22 10:45:20.034717+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	tool	web_search	ask	2026-12-22 10:45:20.158986+00
\.


--
-- Data for Name: usage_ledger; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.usage_ledger (id, tenant_id, owner_id, conversation_id, run_id, purpose, provider, model, input_tokens, cached_input_tokens, cache_write_tokens, output_tokens, cost, currency, price_source, created_at) FROM stdin;
01a29d5b-0d5a-7b6f-b172-f6a4df0cbe13	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d5a-7b51-8e96-6b9ae61d1353	01a29d5b-0d5a-7fd3-8532-7293346cf59c	run	test	test-model	0	0	0	0	\N	\N	free	2026-12-22 10:45:19.899674+00
01a29d5b-0de4-79f3-a85c-356efafcff01	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0de4-72a3-9070-5afd745360fc	01a29d5b-0de4-725d-8877-9e483b6563b6	run	test	test-model	0	0	0	0	\N	\N	free	2026-12-22 10:45:20.031142+00
01a29d5b-0e63-7972-81aa-bee7b59efd9b	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0e63-72cd-90dd-38a840cda352	01a29d5b-0e63-726f-8b09-72f89ea23dba	run	test	test-model	0	0	0	0	\N	\N	free	2026-12-22 10:45:20.15562+00
\.


--
-- Data for Name: user_settings; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.user_settings (tenant_id, owner_id, connection_id, model, reasoning, disabled_tools, disabled_servers, base_instructions, additional_instructions, language, memory_enabled, disabled_builtin_skills, updated_at) FROM stdin;
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0d5a-7073-9527-c41e8cedad2b	\N	\N	\N	{}	{}	\N	Test instructions	\N	t	{}	2026-12-22 10:45:19.856252+00
01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	01a29d5b-0de4-7664-b6b2-b3a9b893a903	\N	\N	\N	{}	{}	\N	Test instructions	\N	t	{}	2026-12-22 10:45:19.993424+00
01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	01a29d5b-0e63-7861-b106-bf102aafe9c5	\N	\N	\N	{}	{}	\N	Test instructions	\N	t	{}	2026-12-22 10:45:20.121419+00
\.


--
-- Data for Name: users; Type: TABLE DATA; Schema: public; Owner: sibillo_owner
--

COPY public.users (id, tenant_id, username, display_name, password_hash, role, instance_admin, created_at, disabled_at, password_change_required) FROM stdin;
01a29d5b-0d5a-7073-9527-c41e8cedad2b	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	user-01a29d5b-0d5a-7073-9527-c41e8cedad2b	Test user	$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA	member	f	2026-12-22 10:45:19.834633+00	\N	f
01a29d5b-0de4-7664-b6b2-b3a9b893a903	01a29d5b-0d3c-7ca7-a0a4-d41b3c14500a	user-01a29d5b-0de4-7664-b6b2-b3a9b893a903	Test user	$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA	tenant_admin	f	2026-12-22 10:45:19.973145+00	\N	f
01a29d5b-0e63-7861-b106-bf102aafe9c5	01a29d5b-0d50-7582-8d68-dc9b12c8f9a0	user-01a29d5b-0e63-7861-b106-bf102aafe9c5	Test user	$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA	member	f	2026-12-22 10:45:20.099501+00	\N	f
\.


--
-- Name: login_attempts_id_seq; Type: SEQUENCE SET; Schema: public; Owner: sibillo_owner
--

SELECT pg_catalog.setval('public.login_attempts_id_seq', 1, false);


--
-- Name: pairing_attempts_id_seq; Type: SEQUENCE SET; Schema: public; Owner: sibillo_owner
--

SELECT pg_catalog.setval('public.pairing_attempts_id_seq', 1, false);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: audit_events audit_events_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);


--
-- Name: audit_events audit_events_run_id_tool_call_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_run_id_tool_call_id_key UNIQUE (run_id, tool_call_id);


--
-- Name: budgets budgets_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.budgets
    ADD CONSTRAINT budgets_pkey PRIMARY KEY (tenant_id, user_id, kind);


--
-- Name: compaction_checkpoints compaction_checkpoints_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.compaction_checkpoints
    ADD CONSTRAINT compaction_checkpoints_pkey PRIMARY KEY (run_id);


--
-- Name: connection_models connection_models_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connection_models
    ADD CONSTRAINT connection_models_pkey PRIMARY KEY (connection_id, model);


--
-- Name: connection_statuses connection_statuses_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connection_statuses
    ADD CONSTRAINT connection_statuses_pkey PRIMARY KEY (connection_id);


--
-- Name: connections connections_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connections
    ADD CONSTRAINT connections_pkey PRIMARY KEY (id);


--
-- Name: connections connections_tenant_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connections
    ADD CONSTRAINT connections_tenant_id_id_key UNIQUE (tenant_id, id);


--
-- Name: connections connections_tenant_id_name_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connections
    ADD CONSTRAINT connections_tenant_id_name_key UNIQUE (tenant_id, name);


--
-- Name: conversation_messages conversation_messages_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversation_messages
    ADD CONSTRAINT conversation_messages_pkey PRIMARY KEY (run_id, seq);


--
-- Name: conversation_plans conversation_plans_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversation_plans
    ADD CONSTRAINT conversation_plans_pkey PRIMARY KEY (conversation_id);


--
-- Name: conversations conversations_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_pkey PRIMARY KEY (id);


--
-- Name: conversations conversations_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: delegations delegations_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.delegations
    ADD CONSTRAINT delegations_pkey PRIMARY KEY (id);


--
-- Name: delegations delegations_run_id_tool_call_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.delegations
    ADD CONSTRAINT delegations_run_id_tool_call_id_key UNIQUE (run_id, tool_call_id);


--
-- Name: device_calls device_calls_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_pkey PRIMARY KEY (id);


--
-- Name: device_calls device_calls_run_id_tool_call_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_run_id_tool_call_id_key UNIQUE (run_id, tool_call_id);


--
-- Name: device_connections device_connections_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_connections
    ADD CONSTRAINT device_connections_pkey PRIMARY KEY (id);


--
-- Name: device_connections device_connections_tenant_id_user_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_connections
    ADD CONSTRAINT device_connections_tenant_id_user_id_id_key UNIQUE (tenant_id, user_id, id);


--
-- Name: device_events device_events_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_events
    ADD CONSTRAINT device_events_pkey PRIMARY KEY (id);


--
-- Name: device_events device_events_session_id_event_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_events
    ADD CONSTRAINT device_events_session_id_event_id_key UNIQUE (session_id, event_id);


--
-- Name: device_pairings device_pairings_code_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_pairings
    ADD CONSTRAINT device_pairings_code_hash_key UNIQUE (code_hash);


--
-- Name: device_pairings device_pairings_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_pairings
    ADD CONSTRAINT device_pairings_pkey PRIMARY KEY (id);


--
-- Name: device_pairings device_pairings_poll_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_pairings
    ADD CONSTRAINT device_pairings_poll_hash_key UNIQUE (poll_hash);


--
-- Name: device_sessions device_sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_sessions
    ADD CONSTRAINT device_sessions_pkey PRIMARY KEY (id);


--
-- Name: device_sessions device_sessions_tenant_id_user_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_sessions
    ADD CONSTRAINT device_sessions_tenant_id_user_id_id_key UNIQUE (tenant_id, user_id, id);


--
-- Name: device_sessions device_sessions_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_sessions
    ADD CONSTRAINT device_sessions_token_hash_key UNIQUE (token_hash);


--
-- Name: egress_policies egress_policies_tenant_id_user_id_set_by_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.egress_policies
    ADD CONSTRAINT egress_policies_tenant_id_user_id_set_by_key UNIQUE NULLS NOT DISTINCT (tenant_id, user_id, set_by);


--
-- Name: folders folders_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.folders
    ADD CONSTRAINT folders_pkey PRIMARY KEY (id);


--
-- Name: folders folders_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.folders
    ADD CONSTRAINT folders_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: identity_sign_ins identity_sign_ins_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.identity_sign_ins
    ADD CONSTRAINT identity_sign_ins_pkey PRIMARY KEY (id);


--
-- Name: identity_sign_ins identity_sign_ins_state_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.identity_sign_ins
    ADD CONSTRAINT identity_sign_ins_state_hash_key UNIQUE (state_hash);


--
-- Name: linked_identities linked_identities_issuer_subject_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.linked_identities
    ADD CONSTRAINT linked_identities_issuer_subject_key UNIQUE (issuer, subject);


--
-- Name: linked_identities linked_identities_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.linked_identities
    ADD CONSTRAINT linked_identities_pkey PRIMARY KEY (id);


--
-- Name: linked_identities linked_identities_user_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.linked_identities
    ADD CONSTRAINT linked_identities_user_id_key UNIQUE (user_id);


--
-- Name: login_attempts login_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.login_attempts
    ADD CONSTRAINT login_attempts_pkey PRIMARY KEY (id);


--
-- Name: mcp_credentials mcp_credentials_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_credentials
    ADD CONSTRAINT mcp_credentials_pkey PRIMARY KEY (id);


--
-- Name: mcp_credentials mcp_credentials_server_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_credentials
    ADD CONSTRAINT mcp_credentials_server_id_key UNIQUE (server_id);


--
-- Name: mcp_server_events mcp_server_events_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_server_events
    ADD CONSTRAINT mcp_server_events_pkey PRIMARY KEY (server_id, name);


--
-- Name: mcp_server_tools mcp_server_tools_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_server_tools
    ADD CONSTRAINT mcp_server_tools_pkey PRIMARY KEY (server_id, name);


--
-- Name: mcp_servers mcp_servers_owner_id_name_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_servers
    ADD CONSTRAINT mcp_servers_owner_id_name_key UNIQUE (owner_id, name);


--
-- Name: mcp_servers mcp_servers_owner_id_prefix_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_servers
    ADD CONSTRAINT mcp_servers_owner_id_prefix_key UNIQUE (owner_id, prefix);


--
-- Name: mcp_servers mcp_servers_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_servers
    ADD CONSTRAINT mcp_servers_pkey PRIMARY KEY (id);


--
-- Name: mcp_servers mcp_servers_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_servers
    ADD CONSTRAINT mcp_servers_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: mcp_sign_ins mcp_sign_ins_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_sign_ins
    ADD CONSTRAINT mcp_sign_ins_pkey PRIMARY KEY (id);


--
-- Name: mcp_sign_ins mcp_sign_ins_state_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_sign_ins
    ADD CONSTRAINT mcp_sign_ins_state_hash_key UNIQUE (state_hash);


--
-- Name: memory_items memory_items_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.memory_items
    ADD CONSTRAINT memory_items_pkey PRIMARY KEY (id);


--
-- Name: notification_subscriptions notification_subscriptions_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_pkey PRIMARY KEY (device_session_id);


--
-- Name: pairing_attempts pairing_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.pairing_attempts
    ADD CONSTRAINT pairing_attempts_pkey PRIMARY KEY (id);


--
-- Name: passkey_challenges passkey_challenges_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.passkey_challenges
    ADD CONSTRAINT passkey_challenges_pkey PRIMARY KEY (id);


--
-- Name: passkey_challenges passkey_challenges_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.passkey_challenges
    ADD CONSTRAINT passkey_challenges_token_hash_key UNIQUE (token_hash);


--
-- Name: passkeys passkeys_credential_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.passkeys
    ADD CONSTRAINT passkeys_credential_id_key UNIQUE (credential_id);


--
-- Name: passkeys passkeys_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.passkeys
    ADD CONSTRAINT passkeys_pkey PRIMARY KEY (id);


--
-- Name: run_followers run_followers_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.run_followers
    ADD CONSTRAINT run_followers_pkey PRIMARY KEY (id);


--
-- Name: runs runs_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_pkey PRIMARY KEY (id);


--
-- Name: runs runs_tenant_id_owner_id_conversation_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_owner_id_conversation_id_id_key UNIQUE (tenant_id, owner_id, conversation_id, id);


--
-- Name: runs runs_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: served_context_windows served_context_windows_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.served_context_windows
    ADD CONSTRAINT served_context_windows_pkey PRIMARY KEY (connection_id, model);


--
-- Name: skill_files skill_files_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.skill_files
    ADD CONSTRAINT skill_files_pkey PRIMARY KEY (skill_id, path);


--
-- Name: skills skills_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_pkey PRIMARY KEY (id);


--
-- Name: skills skills_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: skills skills_tenant_id_owner_id_name_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_tenant_id_owner_id_name_key UNIQUE (tenant_id, owner_id, name);


--
-- Name: task_firings task_firings_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_firings
    ADD CONSTRAINT task_firings_pkey PRIMARY KEY (id);


--
-- Name: task_firings task_firings_task_id_fire_key_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_firings
    ADD CONSTRAINT task_firings_task_id_fire_key_key UNIQUE (task_id, fire_key);


--
-- Name: task_grants task_grants_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_grants
    ADD CONSTRAINT task_grants_pkey PRIMARY KEY (id);


--
-- Name: task_grants task_grants_task_id_tool_arguments_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_grants
    ADD CONSTRAINT task_grants_task_id_tool_arguments_key UNIQUE NULLS NOT DISTINCT (task_id, tool, arguments);


--
-- Name: task_triggers task_triggers_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_pkey PRIMARY KEY (id);


--
-- Name: task_triggers task_triggers_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: task_triggers task_triggers_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_token_hash_key UNIQUE (token_hash);


--
-- Name: tasks tasks_owner_id_name_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_owner_id_name_key UNIQUE (owner_id, name);


--
-- Name: tasks tasks_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_pkey PRIMARY KEY (id);


--
-- Name: tasks tasks_tenant_id_owner_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_tenant_id_owner_id_id_key UNIQUE (tenant_id, owner_id, id);


--
-- Name: tenant_approval_settings tenant_approval_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenant_approval_settings
    ADD CONSTRAINT tenant_approval_settings_pkey PRIMARY KEY (tenant_id);


--
-- Name: tenant_mcp_settings tenant_mcp_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenant_mcp_settings
    ADD CONSTRAINT tenant_mcp_settings_pkey PRIMARY KEY (tenant_id);


--
-- Name: tenants tenants_name_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_name_key UNIQUE (name);


--
-- Name: tenants tenants_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenants
    ADD CONSTRAINT tenants_pkey PRIMARY KEY (id);


--
-- Name: tool_permissions tool_permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tool_permissions
    ADD CONSTRAINT tool_permissions_pkey PRIMARY KEY (tenant_id, user_id, subject_kind, subject);


--
-- Name: usage_ledger usage_ledger_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.usage_ledger
    ADD CONSTRAINT usage_ledger_pkey PRIMARY KEY (id);


--
-- Name: user_settings user_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.user_settings
    ADD CONSTRAINT user_settings_pkey PRIMARY KEY (tenant_id, owner_id);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: users users_tenant_id_id_key; Type: CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_tenant_id_id_key UNIQUE (tenant_id, id);


--
-- Name: audit_events_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX audit_events_conversation_idx ON public.audit_events USING btree (conversation_id);


--
-- Name: audit_events_owner_created_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX audit_events_owner_created_at_idx ON public.audit_events USING btree (owner_id, created_at);


--
-- Name: compaction_checkpoints_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX compaction_checkpoints_conversation_idx ON public.compaction_checkpoints USING btree (conversation_id);


--
-- Name: connections_one_default; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX connections_one_default ON public.connections USING btree (tenant_id) WHERE (default_model IS NOT NULL);


--
-- Name: connections_one_speech; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX connections_one_speech ON public.connections USING btree (tenant_id) WHERE (speech_model IS NOT NULL);


--
-- Name: connections_one_transcription; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX connections_one_transcription ON public.connections USING btree (tenant_id) WHERE (transcription_model IS NOT NULL);


--
-- Name: conversation_messages_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversation_messages_conversation_idx ON public.conversation_messages USING btree (conversation_id);


--
-- Name: conversation_messages_search_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversation_messages_search_idx ON public.conversation_messages USING gin (search);


--
-- Name: conversations_active_run_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_active_run_idx ON public.conversations USING btree (active_run_id);


--
-- Name: conversations_approvals_expire_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_approvals_expire_idx ON public.conversations USING btree (approvals_expire_at);


--
-- Name: conversations_folder_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_folder_idx ON public.conversations USING btree (folder_id);


--
-- Name: conversations_forked_from_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_forked_from_idx ON public.conversations USING btree (forked_from_conversation_id);


--
-- Name: conversations_list_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_list_idx ON public.conversations USING btree (owner_id, last_message_at DESC);


--
-- Name: conversations_task_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_task_idx ON public.conversations USING btree (task_id);


--
-- Name: conversations_title_search_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX conversations_title_search_idx ON public.conversations USING gin (to_tsvector('simple'::regconfig, title));


--
-- Name: delegations_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX delegations_conversation_idx ON public.delegations USING btree (conversation_id);


--
-- Name: device_calls_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX device_calls_conversation_idx ON public.device_calls USING btree (conversation_id);


--
-- Name: device_calls_session_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX device_calls_session_idx ON public.device_calls USING btree (session_id, status);


--
-- Name: device_connections_session_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX device_connections_session_idx ON public.device_connections USING btree (session_id, seen_at);


--
-- Name: device_events_session_received_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX device_events_session_received_idx ON public.device_events USING btree (session_id, received_at);


--
-- Name: device_pairings_expires_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX device_pairings_expires_idx ON public.device_pairings USING btree (expires_at);


--
-- Name: device_pairings_source_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX device_pairings_source_idx ON public.device_pairings USING btree (source, requested_at);


--
-- Name: identity_sign_ins_expires_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX identity_sign_ins_expires_idx ON public.identity_sign_ins USING btree (expires_at);


--
-- Name: identity_sign_ins_source_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX identity_sign_ins_source_idx ON public.identity_sign_ins USING btree (source, created_at);


--
-- Name: login_attempts_created_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX login_attempts_created_at_idx ON public.login_attempts USING btree (created_at);


--
-- Name: login_attempts_source_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX login_attempts_source_idx ON public.login_attempts USING btree (source, created_at);


--
-- Name: login_attempts_username_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX login_attempts_username_idx ON public.login_attempts USING btree (lower(username), created_at);


--
-- Name: memory_items_owner_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX memory_items_owner_idx ON public.memory_items USING btree (tenant_id, owner_id, updated_at);


--
-- Name: pairing_attempts_user_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX pairing_attempts_user_idx ON public.pairing_attempts USING btree (tenant_id, user_id, created_at);


--
-- Name: passkey_challenges_expires_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX passkey_challenges_expires_at_idx ON public.passkey_challenges USING btree (expires_at);


--
-- Name: passkeys_user_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX passkeys_user_idx ON public.passkeys USING btree (tenant_id, user_id, created_at);


--
-- Name: run_followers_run_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX run_followers_run_idx ON public.run_followers USING btree (tenant_id, owner_id, run_id);


--
-- Name: runs_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX runs_conversation_idx ON public.runs USING btree (conversation_id);


--
-- Name: runs_one_active_per_conversation; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX runs_one_active_per_conversation ON public.runs USING btree (conversation_id) WHERE (status = ANY (ARRAY['queued'::text, 'running'::text]));


--
-- Name: runs_one_child; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX runs_one_child ON public.runs USING btree (parent_run_id) WHERE (parent_run_id IS NOT NULL);


--
-- Name: runs_one_first; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX runs_one_first ON public.runs USING btree (conversation_id) WHERE (parent_run_id IS NULL);


--
-- Name: task_firings_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX task_firings_conversation_idx ON public.task_firings USING btree (conversation_id);


--
-- Name: task_firings_one_running_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX task_firings_one_running_idx ON public.task_firings USING btree (task_id) WHERE (status = 'running'::text);


--
-- Name: task_firings_task_created_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX task_firings_task_created_at_idx ON public.task_firings USING btree (task_id, created_at);


--
-- Name: task_triggers_device_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX task_triggers_device_idx ON public.task_triggers USING btree (device_id);


--
-- Name: task_triggers_next_fire_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX task_triggers_next_fire_at_idx ON public.task_triggers USING btree (next_fire_at);


--
-- Name: task_triggers_next_poll_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX task_triggers_next_poll_at_idx ON public.task_triggers USING btree (next_poll_at);


--
-- Name: task_triggers_task_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX task_triggers_task_idx ON public.task_triggers USING btree (task_id);


--
-- Name: usage_ledger_conversation_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX usage_ledger_conversation_idx ON public.usage_ledger USING btree (conversation_id);


--
-- Name: usage_ledger_owner_created_at_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX usage_ledger_owner_created_at_idx ON public.usage_ledger USING btree (owner_id, created_at);


--
-- Name: usage_ledger_run_idx; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE INDEX usage_ledger_run_idx ON public.usage_ledger USING btree (run_id);


--
-- Name: users_username_key; Type: INDEX; Schema: public; Owner: sibillo_owner
--

CREATE UNIQUE INDEX users_username_key ON public.users USING btree (lower(username));


--
-- Name: connections connections_guard; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER connections_guard BEFORE INSERT OR UPDATE ON public.connections FOR EACH ROW EXECUTE FUNCTION public.connections_guard();


--
-- Name: mcp_servers mcp_servers_guard; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER mcp_servers_guard BEFORE INSERT OR UPDATE ON public.mcp_servers FOR EACH ROW EXECUTE FUNCTION public.mcp_servers_guard();


--
-- Name: users revoke_sessions_of_disabled_user; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER revoke_sessions_of_disabled_user AFTER UPDATE OF disabled_at ON public.users FOR EACH ROW WHEN (((old.disabled_at IS NULL) AND (new.disabled_at IS NOT NULL))) EXECUTE FUNCTION public.revoke_sessions_of_user('disable');


--
-- Name: users revoke_sessions_of_reset_user; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER revoke_sessions_of_reset_user AFTER UPDATE OF password_hash ON public.users FOR EACH ROW WHEN ((new.password_change_required AND (new.password_hash IS DISTINCT FROM old.password_hash))) EXECUTE FUNCTION public.revoke_sessions_of_user('reset');


--
-- Name: runs runs_check_parent; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER runs_check_parent BEFORE INSERT OR UPDATE OF parent_run_id, kind ON public.runs FOR EACH ROW EXECUTE FUNCTION public.runs_check_parent();


--
-- Name: tenant_mcp_settings tenant_mcp_settings_guard; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER tenant_mcp_settings_guard BEFORE INSERT OR UPDATE ON public.tenant_mcp_settings FOR EACH ROW EXECUTE FUNCTION public.tenant_mcp_settings_guard();


--
-- Name: users users_guard; Type: TRIGGER; Schema: public; Owner: sibillo_owner
--

CREATE TRIGGER users_guard BEFORE UPDATE ON public.users FOR EACH ROW EXECUTE FUNCTION public.users_guard();


--
-- Name: audit_events audit_events_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: budgets budgets_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.budgets
    ADD CONSTRAINT budgets_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: compaction_checkpoints compaction_checkpoints_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.compaction_checkpoints
    ADD CONSTRAINT compaction_checkpoints_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: compaction_checkpoints compaction_checkpoints_tenant_id_owner_id_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.compaction_checkpoints
    ADD CONSTRAINT compaction_checkpoints_tenant_id_owner_id_run_id_fkey FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES public.runs(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: connection_models connection_models_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connection_models
    ADD CONSTRAINT connection_models_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE CASCADE;


--
-- Name: connection_statuses connection_statuses_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connection_statuses
    ADD CONSTRAINT connection_statuses_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE CASCADE;


--
-- Name: connections connections_tenant_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.connections
    ADD CONSTRAINT connections_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);


--
-- Name: conversation_messages conversation_messages_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversation_messages
    ADD CONSTRAINT conversation_messages_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: conversation_messages conversation_messages_tenant_id_owner_id_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversation_messages
    ADD CONSTRAINT conversation_messages_tenant_id_owner_id_run_id_fkey FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES public.runs(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: conversation_plans conversation_plans_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversation_plans
    ADD CONSTRAINT conversation_plans_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: conversations conversations_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE SET NULL (connection_id);


--
-- Name: conversations conversations_tenant_id_owner_id_active_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_owner_id_active_run_id_fkey FOREIGN KEY (tenant_id, owner_id, active_run_id) REFERENCES public.runs(tenant_id, owner_id, id) ON DELETE SET NULL (active_run_id);


--
-- Name: conversations conversations_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: conversations conversations_tenant_id_owner_id_folder_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_owner_id_folder_id_fkey FOREIGN KEY (tenant_id, owner_id, folder_id) REFERENCES public.folders(tenant_id, owner_id, id) ON DELETE SET NULL (folder_id);


--
-- Name: conversations conversations_tenant_id_owner_id_forked_from_conversation__fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_owner_id_forked_from_conversation__fkey FOREIGN KEY (tenant_id, owner_id, forked_from_conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE SET NULL (forked_from_conversation_id);


--
-- Name: conversations conversations_tenant_id_owner_id_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.conversations
    ADD CONSTRAINT conversations_tenant_id_owner_id_task_id_fkey FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES public.tasks(tenant_id, owner_id, id) ON DELETE SET NULL (task_id);


--
-- Name: delegations delegations_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.delegations
    ADD CONSTRAINT delegations_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: delegations delegations_tenant_id_owner_id_conversation_id_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.delegations
    ADD CONSTRAINT delegations_tenant_id_owner_id_conversation_id_run_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id, run_id) REFERENCES public.runs(tenant_id, owner_id, conversation_id, id) ON DELETE CASCADE;


--
-- Name: device_calls device_calls_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: device_calls device_calls_tenant_id_owner_id_conversation_id_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_tenant_id_owner_id_conversation_id_run_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id, run_id) REFERENCES public.runs(tenant_id, owner_id, conversation_id, id) ON DELETE CASCADE;


--
-- Name: device_calls device_calls_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: device_calls device_calls_tenant_id_owner_id_sent_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_tenant_id_owner_id_sent_connection_id_fkey FOREIGN KEY (tenant_id, owner_id, sent_connection_id) REFERENCES public.device_connections(tenant_id, user_id, id) ON DELETE SET NULL (sent_connection_id);


--
-- Name: device_calls device_calls_tenant_id_owner_id_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_calls
    ADD CONSTRAINT device_calls_tenant_id_owner_id_session_id_fkey FOREIGN KEY (tenant_id, owner_id, session_id) REFERENCES public.device_sessions(tenant_id, user_id, id) ON DELETE CASCADE;


--
-- Name: device_connections device_connections_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_connections
    ADD CONSTRAINT device_connections_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: device_connections device_connections_tenant_id_user_id_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_connections
    ADD CONSTRAINT device_connections_tenant_id_user_id_session_id_fkey FOREIGN KEY (tenant_id, user_id, session_id) REFERENCES public.device_sessions(tenant_id, user_id, id) ON DELETE CASCADE;


--
-- Name: device_events device_events_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_events
    ADD CONSTRAINT device_events_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: device_events device_events_tenant_id_owner_id_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_events
    ADD CONSTRAINT device_events_tenant_id_owner_id_session_id_fkey FOREIGN KEY (tenant_id, owner_id, session_id) REFERENCES public.device_sessions(tenant_id, user_id, id) ON DELETE CASCADE;


--
-- Name: device_pairings device_pairings_tenant_id_user_id_session_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_pairings
    ADD CONSTRAINT device_pairings_tenant_id_user_id_session_id_fkey FOREIGN KEY (tenant_id, user_id, session_id) REFERENCES public.device_sessions(tenant_id, user_id, id) ON DELETE CASCADE;


--
-- Name: device_sessions device_sessions_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.device_sessions
    ADD CONSTRAINT device_sessions_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: egress_policies egress_policies_tenant_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.egress_policies
    ADD CONSTRAINT egress_policies_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);


--
-- Name: egress_policies egress_policies_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.egress_policies
    ADD CONSTRAINT egress_policies_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: folders folders_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.folders
    ADD CONSTRAINT folders_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: identity_sign_ins identity_sign_ins_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.identity_sign_ins
    ADD CONSTRAINT identity_sign_ins_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: linked_identities linked_identities_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.linked_identities
    ADD CONSTRAINT linked_identities_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: mcp_credentials mcp_credentials_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_credentials
    ADD CONSTRAINT mcp_credentials_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: mcp_credentials mcp_credentials_tenant_id_owner_id_server_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_credentials
    ADD CONSTRAINT mcp_credentials_tenant_id_owner_id_server_id_fkey FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES public.mcp_servers(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: mcp_server_events mcp_server_events_tenant_id_owner_id_server_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_server_events
    ADD CONSTRAINT mcp_server_events_tenant_id_owner_id_server_id_fkey FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES public.mcp_servers(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: mcp_server_tools mcp_server_tools_tenant_id_owner_id_server_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_server_tools
    ADD CONSTRAINT mcp_server_tools_tenant_id_owner_id_server_id_fkey FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES public.mcp_servers(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: mcp_servers mcp_servers_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_servers
    ADD CONSTRAINT mcp_servers_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: mcp_sign_ins mcp_sign_ins_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_sign_ins
    ADD CONSTRAINT mcp_sign_ins_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: mcp_sign_ins mcp_sign_ins_tenant_id_owner_id_server_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.mcp_sign_ins
    ADD CONSTRAINT mcp_sign_ins_tenant_id_owner_id_server_id_fkey FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES public.mcp_servers(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: memory_items memory_items_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.memory_items
    ADD CONSTRAINT memory_items_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: notification_subscriptions notification_subscriptions_tenant_id_owner_id_device_sessi_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_tenant_id_owner_id_device_sessi_fkey FOREIGN KEY (tenant_id, owner_id, device_session_id) REFERENCES public.device_sessions(tenant_id, user_id, id) ON DELETE CASCADE;


--
-- Name: notification_subscriptions notification_subscriptions_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: pairing_attempts pairing_attempts_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.pairing_attempts
    ADD CONSTRAINT pairing_attempts_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: passkey_challenges passkey_challenges_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.passkey_challenges
    ADD CONSTRAINT passkey_challenges_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: passkeys passkeys_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.passkeys
    ADD CONSTRAINT passkeys_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: run_followers run_followers_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.run_followers
    ADD CONSTRAINT run_followers_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: run_followers run_followers_tenant_id_owner_id_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.run_followers
    ADD CONSTRAINT run_followers_tenant_id_owner_id_run_id_fkey FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES public.runs(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: runs runs_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE SET NULL (connection_id);


--
-- Name: runs runs_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: runs runs_tenant_id_owner_id_conversation_id_parent_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_owner_id_conversation_id_parent_run_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id, parent_run_id) REFERENCES public.runs(tenant_id, owner_id, conversation_id, id) ON DELETE CASCADE;


--
-- Name: runs runs_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: runs runs_tenant_id_owner_id_parent_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.runs
    ADD CONSTRAINT runs_tenant_id_owner_id_parent_run_id_fkey FOREIGN KEY (tenant_id, owner_id, parent_run_id) REFERENCES public.runs(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: served_context_windows served_context_windows_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.served_context_windows
    ADD CONSTRAINT served_context_windows_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE CASCADE;


--
-- Name: skill_files skill_files_tenant_id_owner_id_skill_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.skill_files
    ADD CONSTRAINT skill_files_tenant_id_owner_id_skill_id_fkey FOREIGN KEY (tenant_id, owner_id, skill_id) REFERENCES public.skills(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: skills skills_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: task_firings task_firings_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_firings
    ADD CONSTRAINT task_firings_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE SET NULL (conversation_id);


--
-- Name: task_firings task_firings_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_firings
    ADD CONSTRAINT task_firings_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: task_firings task_firings_tenant_id_owner_id_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_firings
    ADD CONSTRAINT task_firings_tenant_id_owner_id_task_id_fkey FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES public.tasks(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: task_firings task_firings_tenant_id_owner_id_trigger_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_firings
    ADD CONSTRAINT task_firings_tenant_id_owner_id_trigger_id_fkey FOREIGN KEY (tenant_id, owner_id, trigger_id) REFERENCES public.task_triggers(tenant_id, owner_id, id) ON DELETE SET NULL (trigger_id);


--
-- Name: task_grants task_grants_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_grants
    ADD CONSTRAINT task_grants_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: task_grants task_grants_tenant_id_owner_id_server_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_grants
    ADD CONSTRAINT task_grants_tenant_id_owner_id_server_id_fkey FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES public.mcp_servers(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: task_grants task_grants_tenant_id_owner_id_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_grants
    ADD CONSTRAINT task_grants_tenant_id_owner_id_task_id_fkey FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES public.tasks(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: task_triggers task_triggers_tenant_id_owner_id_device_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_tenant_id_owner_id_device_id_fkey FOREIGN KEY (tenant_id, owner_id, device_id) REFERENCES public.device_sessions(tenant_id, user_id, id) ON DELETE CASCADE;


--
-- Name: task_triggers task_triggers_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: task_triggers task_triggers_tenant_id_owner_id_server_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_tenant_id_owner_id_server_id_fkey FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES public.mcp_servers(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: task_triggers task_triggers_tenant_id_owner_id_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.task_triggers
    ADD CONSTRAINT task_triggers_tenant_id_owner_id_task_id_fkey FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES public.tasks(tenant_id, owner_id, id) ON DELETE CASCADE;


--
-- Name: tasks tasks_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE SET NULL (connection_id);


--
-- Name: tasks tasks_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: tenant_approval_settings tenant_approval_settings_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenant_approval_settings
    ADD CONSTRAINT tenant_approval_settings_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE SET NULL (connection_id);


--
-- Name: tenant_approval_settings tenant_approval_settings_tenant_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenant_approval_settings
    ADD CONSTRAINT tenant_approval_settings_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);


--
-- Name: tenant_mcp_settings tenant_mcp_settings_tenant_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tenant_mcp_settings
    ADD CONSTRAINT tenant_mcp_settings_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);


--
-- Name: tool_permissions tool_permissions_tenant_id_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.tool_permissions
    ADD CONSTRAINT tool_permissions_tenant_id_user_id_fkey FOREIGN KEY (tenant_id, user_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: usage_ledger usage_ledger_tenant_id_owner_id_conversation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.usage_ledger
    ADD CONSTRAINT usage_ledger_tenant_id_owner_id_conversation_id_fkey FOREIGN KEY (tenant_id, owner_id, conversation_id) REFERENCES public.conversations(tenant_id, owner_id, id) ON DELETE SET NULL (conversation_id);


--
-- Name: usage_ledger usage_ledger_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.usage_ledger
    ADD CONSTRAINT usage_ledger_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: usage_ledger usage_ledger_tenant_id_owner_id_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.usage_ledger
    ADD CONSTRAINT usage_ledger_tenant_id_owner_id_run_id_fkey FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES public.runs(tenant_id, owner_id, id) ON DELETE SET NULL (run_id);


--
-- Name: user_settings user_settings_tenant_id_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.user_settings
    ADD CONSTRAINT user_settings_tenant_id_connection_id_fkey FOREIGN KEY (tenant_id, connection_id) REFERENCES public.connections(tenant_id, id) ON DELETE SET NULL (connection_id);


--
-- Name: user_settings user_settings_tenant_id_owner_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.user_settings
    ADD CONSTRAINT user_settings_tenant_id_owner_id_fkey FOREIGN KEY (tenant_id, owner_id) REFERENCES public.users(tenant_id, id) ON DELETE CASCADE;


--
-- Name: users users_tenant_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: sibillo_owner
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id);


--
-- Name: audit_events; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.audit_events ENABLE ROW LEVEL SECURITY;

--
-- Name: audit_events audit_events_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY audit_events_app_own ON public.audit_events TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: budgets; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.budgets ENABLE ROW LEVEL SECURITY;

--
-- Name: budgets budgets_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY budgets_app_delete ON public.budgets FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: budgets budgets_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY budgets_app_insert ON public.budgets FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: budgets budgets_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY budgets_app_select ON public.budgets FOR SELECT TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id = public.app_user_id()) OR public.app_is_tenant_admin())));


--
-- Name: budgets budgets_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY budgets_app_update ON public.budgets FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin())) WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: compaction_checkpoints; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.compaction_checkpoints ENABLE ROW LEVEL SECURITY;

--
-- Name: compaction_checkpoints compaction_checkpoints_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY compaction_checkpoints_app_own ON public.compaction_checkpoints TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: connection_models; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.connection_models ENABLE ROW LEVEL SECURITY;

--
-- Name: connection_models connection_models_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_models_app_delete ON public.connection_models FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: connection_models connection_models_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_models_app_insert ON public.connection_models FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: connection_models connection_models_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_models_app_select ON public.connection_models FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: connection_models connection_models_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_models_app_update ON public.connection_models FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin())) WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: connection_statuses; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.connection_statuses ENABLE ROW LEVEL SECURITY;

--
-- Name: connection_statuses connection_statuses_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_statuses_app_insert ON public.connection_statuses FOR INSERT TO sibillo_app WITH CHECK ((tenant_id = public.app_tenant_id()));


--
-- Name: connection_statuses connection_statuses_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_statuses_app_select ON public.connection_statuses FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: connection_statuses connection_statuses_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connection_statuses_app_update ON public.connection_statuses FOR UPDATE TO sibillo_app USING ((tenant_id = public.app_tenant_id())) WITH CHECK ((tenant_id = public.app_tenant_id()));


--
-- Name: connections; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.connections ENABLE ROW LEVEL SECURITY;

--
-- Name: connections connections_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connections_app_delete ON public.connections FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: connections connections_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connections_app_insert ON public.connections FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: connections connections_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connections_app_select ON public.connections FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: connections connections_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connections_app_update ON public.connections FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin())) WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: connections connections_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY connections_owner_select ON public.connections FOR SELECT TO sibillo_owner USING (true);


--
-- Name: conversation_messages; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.conversation_messages ENABLE ROW LEVEL SECURITY;

--
-- Name: conversation_messages conversation_messages_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY conversation_messages_app_own ON public.conversation_messages TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: conversation_plans; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.conversation_plans ENABLE ROW LEVEL SECURITY;

--
-- Name: conversation_plans conversation_plans_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY conversation_plans_app_own ON public.conversation_plans TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: conversations; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.conversations ENABLE ROW LEVEL SECURITY;

--
-- Name: conversations conversations_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY conversations_app_own ON public.conversations TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: conversations conversations_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY conversations_owner_select ON public.conversations FOR SELECT TO sibillo_owner USING (true);


--
-- Name: delegations; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.delegations ENABLE ROW LEVEL SECURITY;

--
-- Name: delegations delegations_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY delegations_app_own ON public.delegations TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: device_calls; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.device_calls ENABLE ROW LEVEL SECURITY;

--
-- Name: device_calls device_calls_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_calls_app_own ON public.device_calls TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: device_connections; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.device_connections ENABLE ROW LEVEL SECURITY;

--
-- Name: device_connections device_connections_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_connections_app_own ON public.device_connections TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: device_events; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.device_events ENABLE ROW LEVEL SECURITY;

--
-- Name: device_events device_events_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_events_app_own ON public.device_events TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: device_pairings; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.device_pairings ENABLE ROW LEVEL SECURITY;

--
-- Name: device_pairings device_pairings_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_pairings_owner_delete ON public.device_pairings FOR DELETE TO sibillo_owner USING (true);


--
-- Name: device_pairings device_pairings_owner_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_pairings_owner_insert ON public.device_pairings FOR INSERT TO sibillo_owner WITH CHECK (true);


--
-- Name: device_pairings device_pairings_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_pairings_owner_select ON public.device_pairings FOR SELECT TO sibillo_owner USING (true);


--
-- Name: device_pairings device_pairings_owner_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_pairings_owner_update ON public.device_pairings FOR UPDATE TO sibillo_owner USING (true);


--
-- Name: device_sessions; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.device_sessions ENABLE ROW LEVEL SECURITY;

--
-- Name: device_sessions device_sessions_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_sessions_app_own ON public.device_sessions TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: device_sessions device_sessions_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_sessions_owner_select ON public.device_sessions FOR SELECT TO sibillo_owner USING (true);


--
-- Name: device_sessions device_sessions_owner_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY device_sessions_owner_update ON public.device_sessions FOR UPDATE TO sibillo_owner USING (true);


--
-- Name: egress_policies; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.egress_policies ENABLE ROW LEVEL SECURITY;

--
-- Name: egress_policies egress_policies_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY egress_policies_app_delete ON public.egress_policies FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (((set_by = 'admin'::text) AND public.app_is_tenant_admin()) OR ((set_by = 'user'::text) AND (user_id = public.app_user_id())))));


--
-- Name: egress_policies egress_policies_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY egress_policies_app_insert ON public.egress_policies FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND (((set_by = 'admin'::text) AND public.app_is_tenant_admin()) OR ((set_by = 'user'::text) AND (user_id = public.app_user_id())))));


--
-- Name: egress_policies egress_policies_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY egress_policies_app_select ON public.egress_policies FOR SELECT TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id IS NULL) OR (user_id = public.app_user_id()) OR ((set_by = 'admin'::text) AND public.app_is_tenant_admin()))));


--
-- Name: egress_policies egress_policies_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY egress_policies_app_update ON public.egress_policies FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (((set_by = 'admin'::text) AND public.app_is_tenant_admin()) OR ((set_by = 'user'::text) AND (user_id = public.app_user_id()))))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (((set_by = 'admin'::text) AND public.app_is_tenant_admin()) OR ((set_by = 'user'::text) AND (user_id = public.app_user_id())))));


--
-- Name: folders; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.folders ENABLE ROW LEVEL SECURITY;

--
-- Name: folders folders_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY folders_app_own ON public.folders TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: identity_sign_ins; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.identity_sign_ins ENABLE ROW LEVEL SECURITY;

--
-- Name: identity_sign_ins identity_sign_ins_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY identity_sign_ins_owner_delete ON public.identity_sign_ins FOR DELETE TO sibillo_owner USING (true);


--
-- Name: identity_sign_ins identity_sign_ins_owner_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY identity_sign_ins_owner_insert ON public.identity_sign_ins FOR INSERT TO sibillo_owner WITH CHECK (true);


--
-- Name: identity_sign_ins identity_sign_ins_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY identity_sign_ins_owner_select ON public.identity_sign_ins FOR SELECT TO sibillo_owner USING (true);


--
-- Name: linked_identities; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.linked_identities ENABLE ROW LEVEL SECURITY;

--
-- Name: linked_identities linked_identities_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY linked_identities_app_delete ON public.linked_identities FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id = public.app_user_id()) OR public.app_is_tenant_admin())));


--
-- Name: linked_identities linked_identities_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY linked_identities_app_insert ON public.linked_identities FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: linked_identities linked_identities_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY linked_identities_app_select ON public.linked_identities FOR SELECT TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id = public.app_user_id()) OR public.app_is_tenant_admin())));


--
-- Name: linked_identities linked_identities_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY linked_identities_app_update ON public.linked_identities FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: linked_identities linked_identities_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY linked_identities_owner_select ON public.linked_identities FOR SELECT TO sibillo_owner USING (true);


--
-- Name: login_attempts; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.login_attempts ENABLE ROW LEVEL SECURITY;

--
-- Name: login_attempts login_attempts_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY login_attempts_owner_delete ON public.login_attempts FOR DELETE TO sibillo_owner USING (true);


--
-- Name: login_attempts login_attempts_owner_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY login_attempts_owner_insert ON public.login_attempts FOR INSERT TO sibillo_owner WITH CHECK (true);


--
-- Name: login_attempts login_attempts_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY login_attempts_owner_select ON public.login_attempts FOR SELECT TO sibillo_owner USING (true);


--
-- Name: mcp_credentials; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.mcp_credentials ENABLE ROW LEVEL SECURITY;

--
-- Name: mcp_credentials mcp_credentials_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY mcp_credentials_app_own ON public.mcp_credentials TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: mcp_server_events; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.mcp_server_events ENABLE ROW LEVEL SECURITY;

--
-- Name: mcp_server_events mcp_server_events_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY mcp_server_events_app_own ON public.mcp_server_events TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: mcp_server_tools; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.mcp_server_tools ENABLE ROW LEVEL SECURITY;

--
-- Name: mcp_server_tools mcp_server_tools_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY mcp_server_tools_app_own ON public.mcp_server_tools TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: mcp_servers; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.mcp_servers ENABLE ROW LEVEL SECURITY;

--
-- Name: mcp_servers mcp_servers_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY mcp_servers_app_own ON public.mcp_servers TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: mcp_sign_ins; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.mcp_sign_ins ENABLE ROW LEVEL SECURITY;

--
-- Name: mcp_sign_ins mcp_sign_ins_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY mcp_sign_ins_app_own ON public.mcp_sign_ins TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: memory_items; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.memory_items ENABLE ROW LEVEL SECURITY;

--
-- Name: memory_items memory_items_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY memory_items_app_own ON public.memory_items TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: notification_subscriptions; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.notification_subscriptions ENABLE ROW LEVEL SECURITY;

--
-- Name: notification_subscriptions notification_subscriptions_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY notification_subscriptions_app_own ON public.notification_subscriptions TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: notification_subscriptions notification_subscriptions_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY notification_subscriptions_owner_delete ON public.notification_subscriptions FOR DELETE TO sibillo_owner USING (true);


--
-- Name: notification_subscriptions notification_subscriptions_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY notification_subscriptions_owner_select ON public.notification_subscriptions FOR SELECT TO sibillo_owner USING (true);


--
-- Name: pairing_attempts; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.pairing_attempts ENABLE ROW LEVEL SECURITY;

--
-- Name: pairing_attempts pairing_attempts_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY pairing_attempts_owner_delete ON public.pairing_attempts FOR DELETE TO sibillo_owner USING (true);


--
-- Name: pairing_attempts pairing_attempts_owner_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY pairing_attempts_owner_insert ON public.pairing_attempts FOR INSERT TO sibillo_owner WITH CHECK (true);


--
-- Name: pairing_attempts pairing_attempts_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY pairing_attempts_owner_select ON public.pairing_attempts FOR SELECT TO sibillo_owner USING (true);


--
-- Name: passkey_challenges; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.passkey_challenges ENABLE ROW LEVEL SECURITY;

--
-- Name: passkey_challenges passkey_challenges_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkey_challenges_app_own ON public.passkey_challenges TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: passkey_challenges passkey_challenges_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkey_challenges_owner_delete ON public.passkey_challenges FOR DELETE TO sibillo_owner USING (true);


--
-- Name: passkey_challenges passkey_challenges_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkey_challenges_owner_select ON public.passkey_challenges FOR SELECT TO sibillo_owner USING (true);


--
-- Name: passkeys; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.passkeys ENABLE ROW LEVEL SECURITY;

--
-- Name: passkeys passkeys_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkeys_app_delete ON public.passkeys FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id = public.app_user_id()) OR (public.app_is_tenant_admin() AND (public.app_is_instance_admin() OR (NOT (EXISTS ( SELECT 1
   FROM public.users u
  WHERE ((u.tenant_id = passkeys.tenant_id) AND (u.id = passkeys.user_id) AND u.instance_admin)))))))));


--
-- Name: passkeys passkeys_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkeys_app_insert ON public.passkeys FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: passkeys passkeys_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkeys_app_select ON public.passkeys FOR SELECT TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id = public.app_user_id()) OR public.app_is_tenant_admin())));


--
-- Name: passkeys passkeys_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkeys_app_update ON public.passkeys FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (user_id = public.app_user_id())));


--
-- Name: passkeys passkeys_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkeys_owner_delete ON public.passkeys FOR DELETE TO sibillo_owner USING (true);


--
-- Name: passkeys passkeys_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY passkeys_owner_select ON public.passkeys FOR SELECT TO sibillo_owner USING (true);


--
-- Name: run_followers; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.run_followers ENABLE ROW LEVEL SECURITY;

--
-- Name: run_followers run_followers_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY run_followers_app_own ON public.run_followers TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: runs; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.runs ENABLE ROW LEVEL SECURITY;

--
-- Name: runs runs_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY runs_app_own ON public.runs TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: runs runs_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY runs_owner_select ON public.runs FOR SELECT TO sibillo_owner USING (true);


--
-- Name: served_context_windows; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.served_context_windows ENABLE ROW LEVEL SECURITY;

--
-- Name: served_context_windows served_context_windows_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY served_context_windows_app_insert ON public.served_context_windows FOR INSERT TO sibillo_app WITH CHECK ((tenant_id = public.app_tenant_id()));


--
-- Name: served_context_windows served_context_windows_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY served_context_windows_app_select ON public.served_context_windows FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: served_context_windows served_context_windows_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY served_context_windows_app_update ON public.served_context_windows FOR UPDATE TO sibillo_app USING ((tenant_id = public.app_tenant_id())) WITH CHECK ((tenant_id = public.app_tenant_id()));


--
-- Name: skill_files; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.skill_files ENABLE ROW LEVEL SECURITY;

--
-- Name: skill_files skill_files_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY skill_files_app_own ON public.skill_files TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: skills; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.skills ENABLE ROW LEVEL SECURITY;

--
-- Name: skills skills_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY skills_app_own ON public.skills TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: task_firings; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.task_firings ENABLE ROW LEVEL SECURITY;

--
-- Name: task_firings task_firings_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY task_firings_app_own ON public.task_firings TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: task_firings task_firings_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY task_firings_owner_select ON public.task_firings FOR SELECT TO sibillo_owner USING (true);


--
-- Name: task_grants; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.task_grants ENABLE ROW LEVEL SECURITY;

--
-- Name: task_grants task_grants_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY task_grants_app_own ON public.task_grants TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: task_triggers; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.task_triggers ENABLE ROW LEVEL SECURITY;

--
-- Name: task_triggers task_triggers_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY task_triggers_app_own ON public.task_triggers TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: task_triggers task_triggers_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY task_triggers_owner_select ON public.task_triggers FOR SELECT TO sibillo_owner USING (true);


--
-- Name: tasks; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.tasks ENABLE ROW LEVEL SECURITY;

--
-- Name: tasks tasks_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tasks_app_own ON public.tasks TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: tasks tasks_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tasks_owner_select ON public.tasks FOR SELECT TO sibillo_owner USING (true);


--
-- Name: tenant_approval_settings; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.tenant_approval_settings ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_approval_settings tenant_approval_settings_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_approval_settings_app_insert ON public.tenant_approval_settings FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: tenant_approval_settings tenant_approval_settings_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_approval_settings_app_select ON public.tenant_approval_settings FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: tenant_approval_settings tenant_approval_settings_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_approval_settings_app_update ON public.tenant_approval_settings FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin())) WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: tenant_mcp_settings; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.tenant_mcp_settings ENABLE ROW LEVEL SECURITY;

--
-- Name: tenant_mcp_settings tenant_mcp_settings_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_mcp_settings_app_insert ON public.tenant_mcp_settings FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: tenant_mcp_settings tenant_mcp_settings_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_mcp_settings_app_select ON public.tenant_mcp_settings FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: tenant_mcp_settings tenant_mcp_settings_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_mcp_settings_app_update ON public.tenant_mcp_settings FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin())) WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: tenant_mcp_settings tenant_mcp_settings_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenant_mcp_settings_owner_select ON public.tenant_mcp_settings FOR SELECT TO sibillo_owner USING (true);


--
-- Name: tenants; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;

--
-- Name: tenants tenants_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenants_app_insert ON public.tenants FOR INSERT TO sibillo_app WITH CHECK (public.app_is_instance_admin());


--
-- Name: tenants tenants_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenants_app_select ON public.tenants FOR SELECT TO sibillo_app USING (((id = public.app_tenant_id()) OR public.app_is_instance_admin()));


--
-- Name: tenants tenants_owner_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenants_owner_insert ON public.tenants FOR INSERT TO sibillo_owner WITH CHECK (true);


--
-- Name: tenants tenants_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tenants_owner_select ON public.tenants FOR SELECT TO sibillo_owner USING (true);


--
-- Name: tool_permissions; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.tool_permissions ENABLE ROW LEVEL SECURITY;

--
-- Name: tool_permissions tool_permissions_app_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tool_permissions_app_delete ON public.tool_permissions FOR DELETE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: tool_permissions tool_permissions_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tool_permissions_app_insert ON public.tool_permissions FOR INSERT TO sibillo_app WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: tool_permissions tool_permissions_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tool_permissions_app_select ON public.tool_permissions FOR SELECT TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((user_id = public.app_user_id()) OR public.app_is_tenant_admin())));


--
-- Name: tool_permissions tool_permissions_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY tool_permissions_app_update ON public.tool_permissions FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin())) WITH CHECK (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin()));


--
-- Name: usage_ledger; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.usage_ledger ENABLE ROW LEVEL SECURITY;

--
-- Name: usage_ledger usage_ledger_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY usage_ledger_app_own ON public.usage_ledger TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: usage_ledger usage_ledger_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY usage_ledger_owner_select ON public.usage_ledger FOR SELECT TO sibillo_owner USING (true);


--
-- Name: user_settings; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.user_settings ENABLE ROW LEVEL SECURITY;

--
-- Name: user_settings user_settings_app_own; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY user_settings_app_own ON public.user_settings TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id()))) WITH CHECK (((tenant_id = public.app_tenant_id()) AND (owner_id = public.app_user_id())));


--
-- Name: users; Type: ROW SECURITY; Schema: public; Owner: sibillo_owner
--

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;

--
-- Name: users users_app_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY users_app_insert ON public.users FOR INSERT TO sibillo_app WITH CHECK ((password_change_required AND (((tenant_id = public.app_tenant_id()) AND public.app_is_tenant_admin() AND (NOT instance_admin)) OR public.app_is_instance_admin())));


--
-- Name: users users_app_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY users_app_select ON public.users FOR SELECT TO sibillo_app USING ((tenant_id = public.app_tenant_id()));


--
-- Name: users users_app_update; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY users_app_update ON public.users FOR UPDATE TO sibillo_app USING (((tenant_id = public.app_tenant_id()) AND ((id = public.app_user_id()) OR public.app_is_tenant_admin())));


--
-- Name: users users_owner_delete; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY users_owner_delete ON public.users FOR DELETE TO sibillo_owner USING (true);


--
-- Name: users users_owner_insert; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY users_owner_insert ON public.users FOR INSERT TO sibillo_owner WITH CHECK (true);


--
-- Name: users users_owner_select; Type: POLICY; Schema: public; Owner: sibillo_owner
--

CREATE POLICY users_owner_select ON public.users FOR SELECT TO sibillo_owner USING (true);


--
-- Name: FUNCTION abandoned_runs(hours integer); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.abandoned_runs(hours integer) FROM PUBLIC;
GRANT ALL ON FUNCTION public.abandoned_runs(hours integer) TO sibillo_app;


--
-- Name: FUNCTION account_storage(user_id uuid); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.account_storage(user_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.account_storage(user_id uuid) TO sibillo_app;


--
-- Name: FUNCTION active_runs(run_ids uuid[]); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.active_runs(run_ids uuid[]) FROM PUBLIC;
GRANT ALL ON FUNCTION public.active_runs(run_ids uuid[]) TO sibillo_app;


--
-- Name: FUNCTION app_is_instance_admin(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.app_is_instance_admin() FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_is_instance_admin() TO sibillo_app;


--
-- Name: FUNCTION app_is_tenant_admin(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.app_is_tenant_admin() FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_is_tenant_admin() TO sibillo_app;


--
-- Name: FUNCTION app_tenant_id(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.app_tenant_id() FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_tenant_id() TO sibillo_app;


--
-- Name: FUNCTION app_user_id(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.app_user_id() FROM PUBLIC;
GRANT ALL ON FUNCTION public.app_user_id() TO sibillo_app;


--
-- Name: FUNCTION auth_check_login_attempt(username text, source inet); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_check_login_attempt(username text, source inet) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_check_login_attempt(username text, source inet) TO sibillo_app;


--
-- Name: FUNCTION auth_find_device(token_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_find_device(token_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_find_device(token_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION auth_find_identity(issuer text, subject text); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_find_identity(issuer text, subject text) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_find_identity(issuer text, subject text) TO sibillo_app;


--
-- Name: FUNCTION auth_find_login(username text); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_find_login(username text) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_find_login(username text) TO sibillo_app;


--
-- Name: FUNCTION auth_find_session(token_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_find_session(token_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_find_session(token_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION auth_record_login_attempt(username text, source inet, success boolean); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_record_login_attempt(username text, source inet, success boolean) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_record_login_attempt(username text, source inet, success boolean) TO sibillo_app;


--
-- Name: FUNCTION auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text, nonce text, source inet); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text, nonce text, source inet) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text, nonce text, source inet) TO sibillo_app;


--
-- Name: FUNCTION auth_take_identity_sign_in(state_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_take_identity_sign_in(state_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_take_identity_sign_in(state_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION auth_take_sign_in(token_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_take_sign_in(token_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_take_sign_in(token_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION auth_touch_session(session_id uuid); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.auth_touch_session(session_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.auth_touch_session(session_id uuid) TO sibillo_app;


--
-- Name: FUNCTION bootstrap_instance(tenant_name text, username text, display_name text, password_hash text); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.bootstrap_instance(tenant_name text, username text, display_name text, password_hash text) FROM PUBLIC;


--
-- Name: FUNCTION connections_guard(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.connections_guard() FROM PUBLIC;


--
-- Name: FUNCTION default_model_configured(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.default_model_configured() FROM PUBLIC;
GRANT ALL ON FUNCTION public.default_model_configured() TO sibillo_app;


--
-- Name: FUNCTION delete_account(user_id uuid); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.delete_account(user_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.delete_account(user_id uuid) TO sibillo_app;


--
-- Name: FUNCTION device_pairing_claim(poll_hash bytea, token_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.device_pairing_claim(poll_hash bytea, token_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.device_pairing_claim(poll_hash bytea, token_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION device_pairing_confirm(code_hash bytea, session_id uuid); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.device_pairing_confirm(code_hash bytea, session_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.device_pairing_confirm(code_hash bytea, session_id uuid) TO sibillo_app;


--
-- Name: FUNCTION device_pairing_find(code_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.device_pairing_find(code_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.device_pairing_find(code_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text, source inet, protocol integer); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text, source inet, protocol integer) FROM PUBLIC;
GRANT ALL ON FUNCTION public.device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text, source inet, protocol integer) TO sibillo_app;


--
-- Name: FUNCTION due_task_triggers(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.due_task_triggers() FROM PUBLIC;
GRANT ALL ON FUNCTION public.due_task_triggers() TO sibillo_app;


--
-- Name: FUNCTION expired_approvals(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.expired_approvals() FROM PUBLIC;
GRANT ALL ON FUNCTION public.expired_approvals() TO sibillo_app;


--
-- Name: FUNCTION expired_temporary_conversations(hours integer); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.expired_temporary_conversations(hours integer) FROM PUBLIC;
GRANT ALL ON FUNCTION public.expired_temporary_conversations(hours integer) TO sibillo_app;


--
-- Name: FUNCTION find_event_subscription(trigger_id uuid); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.find_event_subscription(trigger_id uuid) FROM PUBLIC;
GRANT ALL ON FUNCTION public.find_event_subscription(trigger_id uuid) TO sibillo_app;


--
-- Name: FUNCTION find_webhook_trigger(token_hash bytea); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.find_webhook_trigger(token_hash bytea) FROM PUBLIC;
GRANT ALL ON FUNCTION public.find_webhook_trigger(token_hash bytea) TO sibillo_app;


--
-- Name: FUNCTION mcp_servers_guard(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.mcp_servers_guard() FROM PUBLIC;


--
-- Name: FUNCTION remove_passkeys(username text); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.remove_passkeys(username text) FROM PUBLIC;


--
-- Name: FUNCTION retention_expired_runs(days integer); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.retention_expired_runs(days integer) FROM PUBLIC;
GRANT ALL ON FUNCTION public.retention_expired_runs(days integer) TO sibillo_app;


--
-- Name: FUNCTION revoke_sessions_of_user(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.revoke_sessions_of_user() FROM PUBLIC;


--
-- Name: FUNCTION runs_check_parent(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.runs_check_parent() FROM PUBLIC;


--
-- Name: FUNCTION tenant_mcp_settings_guard(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.tenant_mcp_settings_guard() FROM PUBLIC;


--
-- Name: FUNCTION usage_of_user(user_id uuid, time_zone text); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.usage_of_user(user_id uuid, time_zone text) FROM PUBLIC;
GRANT ALL ON FUNCTION public.usage_of_user(user_id uuid, time_zone text) TO sibillo_app;


--
-- Name: FUNCTION users_guard(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.users_guard() FROM PUBLIC;


--
-- Name: FUNCTION uuid7(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.uuid7() FROM PUBLIC;


--
-- Name: FUNCTION waiting_task_firings(); Type: ACL; Schema: public; Owner: sibillo_owner
--

REVOKE ALL ON FUNCTION public.waiting_task_firings() FROM PUBLIC;
GRANT ALL ON FUNCTION public.waiting_task_firings() TO sibillo_app;


--
-- Name: TABLE audit_events; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT ON TABLE public.audit_events TO sibillo_app;


--
-- Name: COLUMN audit_events.outcome; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(outcome) ON TABLE public.audit_events TO sibillo_app;


--
-- Name: COLUMN audit_events.scope; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(scope) ON TABLE public.audit_events TO sibillo_app;


--
-- Name: COLUMN audit_events.reason; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(reason) ON TABLE public.audit_events TO sibillo_app;


--
-- Name: COLUMN audit_events.attempts; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(attempts) ON TABLE public.audit_events TO sibillo_app;


--
-- Name: TABLE budgets; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.budgets TO sibillo_app;


--
-- Name: TABLE compaction_checkpoints; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT ON TABLE public.compaction_checkpoints TO sibillo_app;


--
-- Name: TABLE connection_models; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.connection_models TO sibillo_app;


--
-- Name: TABLE connection_statuses; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.connection_statuses TO sibillo_app;


--
-- Name: TABLE connections; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.connections TO sibillo_app;


--
-- Name: TABLE conversation_messages; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT ON TABLE public.conversation_messages TO sibillo_app;


--
-- Name: TABLE conversation_plans; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.conversation_plans TO sibillo_app;


--
-- Name: TABLE conversations; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.conversations TO sibillo_app;


--
-- Name: TABLE delegations; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.delegations TO sibillo_app;


--
-- Name: TABLE device_calls; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT ON TABLE public.device_calls TO sibillo_app;


--
-- Name: COLUMN device_calls.status; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(status) ON TABLE public.device_calls TO sibillo_app;


--
-- Name: COLUMN device_calls.sent_connection_id; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(sent_connection_id) ON TABLE public.device_calls TO sibillo_app;


--
-- Name: COLUMN device_calls.result; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(result) ON TABLE public.device_calls TO sibillo_app;


--
-- Name: COLUMN device_calls.answered_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(answered_at) ON TABLE public.device_calls TO sibillo_app;


--
-- Name: TABLE device_connections; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.device_connections TO sibillo_app;


--
-- Name: COLUMN device_connections.seen_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(seen_at) ON TABLE public.device_connections TO sibillo_app;


--
-- Name: COLUMN device_connections.closed_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(closed_at) ON TABLE public.device_connections TO sibillo_app;


--
-- Name: TABLE device_events; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.device_events TO sibillo_app;


--
-- Name: TABLE device_sessions; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.device_name; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(device_name) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.revoked_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(revoked_at) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.device_status; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(device_status) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.status_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(status_at) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.device_tools; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(device_tools) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.needs_update; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(needs_update) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: COLUMN device_sessions.event_cursor; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(event_cursor) ON TABLE public.device_sessions TO sibillo_app;


--
-- Name: TABLE egress_policies; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.egress_policies TO sibillo_app;


--
-- Name: TABLE folders; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.folders TO sibillo_app;


--
-- Name: TABLE linked_identities; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.linked_identities TO sibillo_app;


--
-- Name: COLUMN linked_identities.last_used_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(last_used_at) ON TABLE public.linked_identities TO sibillo_app;


--
-- Name: TABLE mcp_credentials; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.mcp_credentials TO sibillo_app;


--
-- Name: TABLE mcp_server_events; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.mcp_server_events TO sibillo_app;


--
-- Name: TABLE mcp_server_tools; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.mcp_server_tools TO sibillo_app;


--
-- Name: TABLE mcp_servers; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.mcp_servers TO sibillo_app;


--
-- Name: TABLE mcp_sign_ins; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.mcp_sign_ins TO sibillo_app;


--
-- Name: TABLE memory_items; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.memory_items TO sibillo_app;


--
-- Name: TABLE notification_subscriptions; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.notification_subscriptions TO sibillo_app;


--
-- Name: TABLE passkey_challenges; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.passkey_challenges TO sibillo_app;


--
-- Name: TABLE passkeys; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.passkeys TO sibillo_app;


--
-- Name: COLUMN passkeys.sign_count; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(sign_count) ON TABLE public.passkeys TO sibillo_app;


--
-- Name: COLUMN passkeys.last_used_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(last_used_at) ON TABLE public.passkeys TO sibillo_app;


--
-- Name: TABLE run_followers; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.run_followers TO sibillo_app;


--
-- Name: TABLE runs; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.runs TO sibillo_app;


--
-- Name: TABLE served_context_windows; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.served_context_windows TO sibillo_app;


--
-- Name: TABLE skill_files; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.skill_files TO sibillo_app;


--
-- Name: TABLE skills; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.skills TO sibillo_app;


--
-- Name: TABLE task_firings; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.task_firings TO sibillo_app;


--
-- Name: TABLE task_grants; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE ON TABLE public.task_grants TO sibillo_app;


--
-- Name: TABLE task_triggers; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.task_triggers TO sibillo_app;


--
-- Name: TABLE tasks; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tasks TO sibillo_app;


--
-- Name: TABLE tenant_approval_settings; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.tenant_approval_settings TO sibillo_app;


--
-- Name: TABLE tenant_mcp_settings; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.tenant_mcp_settings TO sibillo_app;


--
-- Name: TABLE tenants; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT ON TABLE public.tenants TO sibillo_app;


--
-- Name: TABLE tool_permissions; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE public.tool_permissions TO sibillo_app;


--
-- Name: TABLE usage_ledger; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT ON TABLE public.usage_ledger TO sibillo_app;


--
-- Name: TABLE user_settings; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT,INSERT,UPDATE ON TABLE public.user_settings TO sibillo_app;


--
-- Name: TABLE users; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT INSERT ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.id; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(id) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.tenant_id; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(tenant_id) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.username; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(username) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.display_name; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(display_name),UPDATE(display_name) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.password_hash; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT UPDATE(password_hash) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.role; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(role),UPDATE(role) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.instance_admin; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(instance_admin) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.created_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(created_at) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.disabled_at; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(disabled_at),UPDATE(disabled_at) ON TABLE public.users TO sibillo_app;


--
-- Name: COLUMN users.password_change_required; Type: ACL; Schema: public; Owner: sibillo_owner
--

GRANT SELECT(password_change_required),UPDATE(password_change_required) ON TABLE public.users TO sibillo_app;


--
-- Name: DEFAULT PRIVILEGES FOR FUNCTIONS; Type: DEFAULT ACL; Schema: -; Owner: sibillo_owner
--

ALTER DEFAULT PRIVILEGES FOR ROLE sibillo_owner REVOKE ALL ON FUNCTIONS FROM PUBLIC;


--
-- PostgreSQL database dump complete
--

\unrestrict oCkA7PWZAuXhQeXKb28cOmmdlykS6pw5SFJLVcHZRlQ4LOSU40U1ptvS7CswmXy

