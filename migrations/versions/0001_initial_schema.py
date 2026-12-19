"""The schema of the database contract (specs/contracts/database.md).

Tables, row-level security, policies, privileges and the pre-authentication
functions (TEN-001 to TEN-004, TEN-006, AUTH-001, AUTH-003, AUTH-004, AUTH-006 to
AUTH-010, AUTH-013 to AUTH-015, MOD-004, MOD-008, MOD-009, MOD-021, TSK-001 to
TSK-010; ADR-0009, ADR-0046 to ADR-0049, ADR-0052, ADR-0068, ADR-0069,
ADR-0094, ADR-0106, ADR-0144, ADR-0145, ADR-0152). Roles and the database itself are
created before any migration, by the initialization of the contract. Until the first release,
this one migration is rewritten whenever the contract changes (ADR-0071).

Revision ID: 0001
Revises:
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

CONTRACT_TABLES = (
    "tenants",
    "users",
    "device_sessions",
    "notification_subscriptions",
    "login_attempts",
    "device_pairings",
    "pairing_attempts",
    "passkeys",
    "passkey_challenges",
    "linked_identities",
    "identity_sign_ins",
    "connections",
    "connection_models",
    "served_context_windows",
    "connection_statuses",
    "tenant_mcp_settings",
    "tenant_approval_settings",
    "mcp_servers",
    "mcp_server_tools",
    "mcp_server_events",
    "tasks",
    "task_grants",
    "task_triggers",
    "folders",
    "user_settings",
    "memory_items",
    "skills",
    "skill_files",
    "conversations",
    "conversation_plans",
    "runs",
    "run_followers",
    "conversation_messages",
    "compaction_checkpoints",
    "delegations",
    "usage_ledger",
    "tool_permissions",
    "egress_policies",
    "budgets",
    "audit_events",
    "mcp_credentials",
    "mcp_sign_ins",
    "task_firings",
    "device_connections",
    "device_calls",
    "device_events",
)
# Who may write a row of `egress_policies`: an admin what admins set, a user their own choice (MOD-003).
EGRESS_WRITER = (
    "tenant_id = app_tenant_id() AND ((set_by = 'admin' AND app_is_tenant_admin())"
    " OR (set_by = 'user' AND user_id = app_user_id()))"
)
# Tables of a tenant that every user of it reads and its tenant admins change (ADR-0069).
TENANT_TABLES = ("connections", "connection_models")
PRIVATE_TABLES = (
    "folders",
    "user_settings",
    "memory_items",
    "skills",
    "skill_files",
    "conversations",
    "conversation_plans",
    "runs",
    "run_followers",
    "conversation_messages",
    "compaction_checkpoints",
    "delegations",
    "usage_ledger",
    "audit_events",
    "notification_subscriptions",
    "mcp_servers",
    "mcp_server_tools",
    "mcp_server_events",
    "mcp_credentials",
    "mcp_sign_ins",
    "tasks",
    "task_grants",
    "task_triggers",
    "task_firings",
    "device_calls",
    "device_events",
)
# The tools a user can switch off, every tool by its name (CNV-013, ADR-0081, ADR-0087).
TOOL_NAMES = (
    "ARRAY["
    "'web_search', "
    "'read_page', "
    "'request_internet_access', "
    "'browser_goto', "
    "'browser_markdown', "
    "'browser_tree', "
    "'browser_links', "
    "'browser_interactive_elements', "
    "'browser_find_element', "
    "'browser_click', "
    "'browser_fill', "
    "'browser_press', "
    "'browser_select_option', "
    "'browser_set_checked', "
    "'browser_hover', "
    "'browser_scroll', "
    "'browser_wait_for_selector', "
    "'browser_wait_for_state', "
    "'browser_evaluate', "
    "'browser_extract', "
    "'browser_run', "
    "'browser_download', "
    "'browser_get_url', "
    "'browser_popups', "
    "'browser_page_tools', "
    "'browser_call_page_tool', "
    "'run_command', "
    "'start_command', "
    "'check_command', "
    "'stop_command', "
    "'read_file', "
    "'write_file', "
    "'edit_file', "
    "'create_directory', "
    "'list_directory', "
    "'find_files', "
    "'search_files', "
    "'file_info', "
    "'offer_download', "
    "'ask_user_question', "
    "'write_plan', "
    "'read_plan', "
    "'add_task', "
    "'update_task_status', "
    "'update_task_statuses', "
    "'remove_task', "
    "'remember', "
    "'update_memory', "
    "'forget', "
    "'save_skill', "
    "'propose_task', "
    "'update_task', "
    "'list_tasks', "
    "'search_conversations', "
    "'read_conversation', "
    "'delegate'"
    "]"
)
# The capability classes of tools (AGT-005, ADR-0012).
CAPABILITY_CLASSES = (
    "ARRAY['reads_private_data', 'ingests_untrusted', 'external_communication', 'irreversible', 'physical']"
)

HELPER_FUNCTIONS = [
    # Request context (TEN-005). A setting that was never set, or was reset at
    # the end of a transaction, reads as NULL or as an empty string: both mean
    # no context, and every policy comparison with NULL denies.
    """
    CREATE FUNCTION app_tenant_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$
    """,
    """
    CREATE FUNCTION app_user_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$
    """,
    """
    CREATE FUNCTION app_is_tenant_admin() RETURNS boolean LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('app.role', true) = 'tenant_admin', false) $$
    """,
    """
    CREATE FUNCTION app_is_instance_admin() RETURNS boolean LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('app.instance_admin', true) = 'true', false) $$
    """,
    # Version 7 UUIDs for rows created inside the database; PostgreSQL 17 has
    # no built-in generator. The time in milliseconds replaces the first 48
    # bits of a random UUID, and the version nibble becomes 7.
    """
    CREATE FUNCTION uuid7() RETURNS uuid LANGUAGE sql VOLATILE
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT encode(
        set_bit(set_bit(
          overlay(uuid_send(gen_random_uuid())
                  PLACING substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3)
                  FROM 1 FOR 6),
          52, 1), 53, 1),
        'hex')::uuid
    $$
    """,
]

TABLES = [
    """
    CREATE TABLE tenants (
      id uuid PRIMARY KEY,
      name text NOT NULL UNIQUE,
      created_at timestamptz NOT NULL
    )
    """,
    """
    CREATE TABLE users (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL REFERENCES tenants (id),
      username text NOT NULL,
      display_name text NOT NULL,
      password_hash text NOT NULL,
      role text NOT NULL CHECK (role IN ('member', 'tenant_admin')),
      instance_admin boolean NOT NULL DEFAULT false,
      created_at timestamptz NOT NULL,
      disabled_at timestamptz,
      -- True while the password is an initial password (AUTH-012, ADR-0105).
      password_change_required boolean NOT NULL DEFAULT false,
      UNIQUE (tenant_id, id)
    )
    """,
    # Usernames are unique across the instance, ignoring case (ADR-0047).
    "CREATE UNIQUE INDEX users_username_key ON users (lower(username))",
    """
    CREATE TABLE device_sessions (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      token_hash bytea NOT NULL UNIQUE,
      device_name text NOT NULL,
      created_at timestamptz NOT NULL,
      last_used_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      revoked_at timestamptz,
      -- A web app's device session is a connected device (DEV-006, DEV-008, ADR-0147).
      device_status jsonb,
      status_at timestamptz,
      device_tools text[] NOT NULL DEFAULT '{}',
      -- A paired device is a device session of its own kind, whose token is its device credential, never a
      -- sign-in; which side needs an update after a handshake refused for its protocol version (DEV-001,
      -- DEV-014, ADR-0148).
      kind text NOT NULL DEFAULT 'sibillo-web' CHECK (kind IN ('sibillo-web', 'sibillo-device')),
      needs_update text CHECK (needs_update IN ('device', 'instance')),
      -- The cursor of the last answer to `events/poll` recorded, which acknowledged the device events up to it
      -- (DEV-010, ADR-0150).
      event_cursor text,
      UNIQUE (tenant_id, user_id, id),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX device_sessions_user_idx ON device_sessions (tenant_id, user_id)",
    # The device connections of a user's connected devices (DEV-002, ADR-0147).
    """
    CREATE TABLE device_connections (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      session_id uuid NOT NULL,
      opened_at timestamptz NOT NULL,
      seen_at timestamptz NOT NULL,
      closed_at timestamptz,
      UNIQUE (tenant_id, user_id, id),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, user_id, session_id)
        REFERENCES device_sessions (tenant_id, user_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX device_connections_session_idx ON device_connections (session_id, seen_at)",
    # The Web Push subscription of a device session (UX-004, ADR-0101).
    """
    CREATE TABLE notification_subscriptions (
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      device_session_id uuid PRIMARY KEY,
      endpoint text NOT NULL,
      p256dh text NOT NULL,
      auth text NOT NULL,
      created_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, device_session_id)
        REFERENCES device_sessions (tenant_id, user_id, id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE login_attempts (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      username text NOT NULL,
      source inet,
      success boolean NOT NULL,
      created_at timestamptz NOT NULL
    )
    """,
    "CREATE INDEX login_attempts_username_idx ON login_attempts (lower(username), created_at)",
    "CREATE INDEX login_attempts_source_idx ON login_attempts (source, created_at)",
    "CREATE INDEX login_attempts_created_at_idx ON login_attempts (created_at)",
    # The pairings device services asked for, with no user until confirmed, and the failed lookups of their codes
    # (DEV-001, ADR-0148). Reached only through the device_pairing_* functions.
    """
    CREATE TABLE device_pairings (
      id uuid PRIMARY KEY,
      code_hash bytea NOT NULL UNIQUE,
      poll_hash bytea NOT NULL UNIQUE,
      hostname text NOT NULL,
      os text NOT NULL,
      version text NOT NULL,
      source inet,
      protocol integer NOT NULL,
      requested_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      tenant_id uuid,
      user_id uuid,
      session_id uuid,
      confirmed_at timestamptz,
      claimed_at timestamptz,
      FOREIGN KEY (tenant_id, user_id, session_id)
        REFERENCES device_sessions (tenant_id, user_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX device_pairings_source_idx ON device_pairings (source, requested_at)",
    "CREATE INDEX device_pairings_expires_idx ON device_pairings (expires_at)",
    """
    CREATE TABLE pairing_attempts (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      created_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX pairing_attempts_user_idx ON pairing_attempts (tenant_id, user_id, created_at)",
    # The passkeys of each user, a second factor (AUTH-010, ADR-0094).
    """
    CREATE TABLE passkeys (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      credential_id bytea NOT NULL UNIQUE,
      public_key bytea NOT NULL,
      sign_count bigint NOT NULL CHECK (sign_count >= 0),
      transports text[] NOT NULL DEFAULT '{}',
      name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
      created_at timestamptz NOT NULL,
      last_used_at timestamptz,
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX passkeys_user_idx ON passkeys (tenant_id, user_id, created_at)",
    # WebAuthn challenges waiting for their answer, for 5 minutes (ADR-0094).
    """
    CREATE TABLE passkey_challenges (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      purpose text NOT NULL CHECK (purpose IN ('sign_in', 'registration')),
      token_hash bytea UNIQUE,
      challenge bytea NOT NULL,
      created_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      CHECK ((token_hash IS NOT NULL) = (purpose = 'sign_in')),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX passkey_challenges_expires_at_idx ON passkey_challenges (expires_at)",
    # The identity of the identity provider each user linked: one per account, and one account per identity
    # (AUTH-015, ADR-0152).
    """
    CREATE TABLE linked_identities (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL UNIQUE,
      issuer text NOT NULL,
      subject text NOT NULL CHECK (char_length(subject) BETWEEN 1 AND 255),
      label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 255),
      created_at timestamptz NOT NULL,
      last_used_at timestamptz,
      UNIQUE (issuer, subject),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # Sign-ins through the identity provider waiting for the redirect, for 10 minutes, with no user until
    # completed but for a link (AUTH-003, ADR-0152). Reached only through the auth_*_identity_sign_in functions.
    """
    CREATE TABLE identity_sign_ins (
      id uuid PRIMARY KEY,
      purpose text NOT NULL CHECK (purpose IN ('sign_in', 'link')),
      tenant_id uuid,
      user_id uuid,
      state_hash bytea NOT NULL UNIQUE,
      browser_hash bytea NOT NULL,
      code_verifier text NOT NULL,
      nonce text NOT NULL,
      source inet,
      created_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      CHECK ((user_id IS NOT NULL) = (purpose = 'link')),
      CHECK ((tenant_id IS NULL) = (user_id IS NULL)),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX identity_sign_ins_source_idx ON identity_sign_ins (source, created_at)",
    "CREATE INDEX identity_sign_ins_expires_idx ON identity_sign_ins (expires_at)",
    # A household's access to one provider (MOD-008, ADR-0069).
    """
    CREATE TABLE connections (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL REFERENCES tenants (id),
      name text NOT NULL CHECK (name <> ''),
      -- The provider (MOD-022, ADR-0159).
      kind text NOT NULL CHECK (kind IN (
        'openrouter', 'openai', 'anthropic', 'google', 'mistral', 'deepseek', 'xai',
        'groq', 'cerebras', 'together', 'fireworks', 'moonshot', 'zai', 'alibaba',
        'ollama', 'dwarfstar', 'lmstudio', 'llamacpp', 'vllm', 'openai_compatible'
      )),
      base_url text NOT NULL,
      location text NOT NULL CHECK (location IN ('local', 'remote')),
      api_key_ciphertext bytea,
      private_network boolean NOT NULL DEFAULT false,
      default_model text CHECK (default_model <> ''),
      -- The household's speech models (API-006, ADR-0088).
      transcription_model text CHECK (transcription_model <> ''),
      speech_model text CHECK (speech_model <> ''),
      speech_voice text CHECK (speech_voice <> ''),
      -- The context window of a server's models; OpenRouter lists each model's (ADR-0073).
      context_window integer CHECK (context_window >= 512),
      -- The models of a server that a tenant admin says accept images (MOD-020, ADR-0110).
      image_models text[] NOT NULL DEFAULT '{}' CHECK (cardinality(image_models) <= 200),
      models_refreshed_at timestamptz,
      -- The server behind a connection of kind `ollama` or `openai_compatible`, when recognized (MOD-019,
      -- ADR-0093).
      server_product text CHECK (server_product IN ('ollama')),
      server_version text CHECK (server_version <> ''),
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      UNIQUE (tenant_id, name),
      UNIQUE (tenant_id, id),
      -- A remote provider's inference is always remote (MOD-010, ADR-0159).
      CHECK (location = 'remote' OR kind NOT IN (
        'openrouter', 'openai', 'anthropic', 'google', 'mistral', 'deepseek', 'xai',
        'groq', 'cerebras', 'together', 'fireworks', 'moonshot', 'zai', 'alibaba'
      )),
      CHECK ((speech_model IS NULL) = (speech_voice IS NULL)),
      CHECK ((server_product IS NULL) = (server_version IS NULL))
    )
    """,
    # One default model per tenant (MOD-012), and one of each speech model (ADR-0088).
    "CREATE UNIQUE INDEX connections_one_default ON connections (tenant_id) WHERE default_model IS NOT NULL",
    "CREATE UNIQUE INDEX connections_one_transcription ON connections (tenant_id)"
    " WHERE transcription_model IS NOT NULL",
    "CREATE UNIQUE INDEX connections_one_speech ON connections (tenant_id) WHERE speech_model IS NOT NULL",
    """
    CREATE TABLE connection_models (
      tenant_id uuid NOT NULL,
      connection_id uuid NOT NULL,
      model text NOT NULL CHECK (model <> ''),
      name text NOT NULL,
      position integer NOT NULL CHECK (position >= 1),
      context_window integer CHECK (context_window >= 1),
      tools boolean,
      reasoning boolean,
      -- Whether the model accepts images, when its provider says (MOD-020, ADR-0110).
      images boolean,
      -- What the model does, and a speech model's voices (ADR-0088).
      kind text NOT NULL DEFAULT 'chat' CHECK (kind IN ('chat', 'transcription', 'speech')),
      voices text[],
      input_price numeric(20, 10) CHECK (input_price >= 0),
      cached_input_price numeric(20, 10) CHECK (cached_input_price >= 0),
      output_price numeric(20, 10) CHECK (output_price >= 0),
      currency text CHECK (currency ~ '^[A-Z]{3}$'),
      PRIMARY KEY (connection_id, model),
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE CASCADE,
      -- A currency exactly when a price is set.
      CHECK ((currency IS NULL) = (input_price IS NULL AND cached_input_price IS NULL AND output_price IS NULL))
    )
    """,
    # The window an Ollama server runs each model with, as it last said (MOD-019, ADR-0093).
    """
    CREATE TABLE served_context_windows (
      tenant_id uuid NOT NULL,
      connection_id uuid NOT NULL,
      model text NOT NULL CHECK (model <> ''),
      context_window integer NOT NULL CHECK (context_window BETWEEN 1 AND 10000000),
      observed_at timestamptz NOT NULL,
      PRIMARY KEY (connection_id, model),
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # Whether each connection works, as its last test or model request found it (MOD-024, ADR-0159).
    """
    CREATE TABLE connection_statuses (
      tenant_id uuid NOT NULL,
      connection_id uuid PRIMARY KEY,
      state text NOT NULL CHECK (state IN ('working', 'failing')),
      since timestamptz NOT NULL,
      reason text CHECK (reason IN (
        'name_not_found', 'connection_refused', 'timeout', 'tls_untrusted', 'address_not_allowed', 'http_error',
        'unauthorized', 'not_a_model_server', 'loopback_unreachable', 'model_refused'
      )),
      checked_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE CASCADE,
      CHECK ((reason IS NOT NULL) = (state = 'failing'))
    )
    """,
    # Whether a household's users may use remote MCP servers, and its internal origins (AGT-029, AGT-041,
    # ADR-0157). A household without a row allows servers and has no internal origins.
    """
    CREATE TABLE tenant_mcp_settings (
      tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
      servers_allowed boolean NOT NULL DEFAULT true,
      internal_origins text[] NOT NULL DEFAULT '{}' CHECK (cardinality(internal_origins) <= 20),
      updated_at timestamptz NOT NULL
    )
    """,
    # How a household's tool calls are approved, and its reviewing model, or none for its default model (AGT-042,
    # ADR-0164). A household without a row asks every time.
    """
    CREATE TABLE tenant_approval_settings (
      tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
      mode text NOT NULL DEFAULT 'ask' CHECK (mode IN ('ask', 'review')),
      connection_id uuid,
      model text CHECK (char_length(model) BETWEEN 1 AND 200),
      updated_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE SET NULL (connection_id)
    )
    """,
    # Each user's own remote MCP servers (AGT-019, ADR-0064, ADR-0099, ADR-0100, ADR-0157).
    """
    CREATE TABLE mcp_servers (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
      prefix text NOT NULL CHECK (char_length(prefix) <= 20 AND prefix ~ '^[a-z][a-z0-9]*(_[a-z0-9]+)*$'),
      url text NOT NULL,
      auth text NOT NULL CHECK (auth IN ('none', 'token', 'oauth')),
      -- A new address, authentication or OAuth client starts a new generation (ADR-0099).
      generation uuid NOT NULL,
      oauth jsonb,
      oauth_client_secret_ciphertext bytea,
      private_network boolean NOT NULL DEFAULT false,
      server_name text,
      server_version text,
      listed_at timestamptz,
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      UNIQUE (owner_id, name),
      UNIQUE (owner_id, prefix),
      UNIQUE (tenant_id, owner_id, id),
      CHECK ((oauth IS NOT NULL) = (auth = 'oauth')),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # The tools of a remote MCP server, as last listed and as accepted (AGT-028, ADR-0099).
    """
    CREATE TABLE mcp_server_tools (
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      server_id uuid NOT NULL,
      name text NOT NULL CHECK (name <> ''),
      listed jsonb,
      accepted jsonb,
      problem text CHECK (
        problem IN ('name', 'description_too_long', 'schema_too_large', 'too_many_tools', 'requires_tasks',
          'hidden_characters')
      ),
      accepted_at timestamptz,
      PRIMARY KEY (server_id, name),
      FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES mcp_servers (tenant_id, owner_id, id) ON DELETE CASCADE,
      CHECK ((accepted IS NULL) = (accepted_at IS NULL))
    )
    """,
    # The event types of a remote MCP server, as last listed and as accepted (TSK-008, ADR-0106).
    """
    CREATE TABLE mcp_server_events (
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      server_id uuid NOT NULL,
      name text NOT NULL CHECK (name <> ''),
      listed jsonb,
      accepted jsonb,
      problem text CHECK (
        problem IN ('name', 'description_too_long', 'schema_too_large', 'too_many_events', 'no_supported_delivery')
      ),
      accepted_at timestamptz,
      PRIMARY KEY (server_id, name),
      FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES mcp_servers (tenant_id, owner_id, id) ON DELETE CASCADE,
      CHECK ((accepted IS NULL) = (accepted_at IS NULL))
    )
    """,
    # A user's tasks, which start conversations on their own (TSK-001, ADR-0106).
    f"""
    CREATE TABLE tasks (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
      instructions text NOT NULL CHECK (char_length(instructions) BETWEEN 1 AND 20000),
      connection_id uuid,
      model text CHECK (model <> ''),
      reasoning text NOT NULL DEFAULT 'on' CHECK (reasoning IN ('off', 'on', 'deep')),
      disabled_tools text[] NOT NULL DEFAULT '{{}}' CHECK (disabled_tools <@ {TOOL_NAMES}),
      disabled_skills text[] NOT NULL DEFAULT '{{}}',
      disabled_servers uuid[] NOT NULL DEFAULT '{{}}',
      uses_memory boolean NOT NULL DEFAULT false,
      -- The grant of internet access (TSK-004, AGT-034, ADR-0113).
      internet_access boolean NOT NULL DEFAULT false,
      time_zone text NOT NULL CHECK (char_length(time_zone) BETWEEN 1 AND 64),
      paused_at timestamptz,
      skipped_count integer NOT NULL DEFAULT 0 CHECK (skipped_count >= 0),
      last_skipped_at timestamptz,
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      UNIQUE (tenant_id, owner_id, id),
      UNIQUE (owner_id, name),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE SET NULL (connection_id)
    )
    """,
    # The calls a task's runs may make without approval (TSK-004, TSK-005, ADR-0106).
    """
    CREATE TABLE task_grants (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      task_id uuid NOT NULL,
      tool text NOT NULL CHECK (tool ~ '^[A-Za-z0-9_-]{1,64}$'
        -- These follow the task's grant of internet access (ADR-0113).
        AND tool NOT IN ('web_search', 'read_page', 'request_internet_access')),
      server_id uuid,
      arguments jsonb CHECK (arguments IS NULL OR (jsonb_typeof(arguments) = 'object'
        AND octet_length(arguments::text) <= 4096)),
      created_at timestamptz NOT NULL,
      -- Open grants never cover a server's tool.
      CHECK (server_id IS NULL OR arguments IS NOT NULL),
      UNIQUE NULLS NOT DISTINCT (task_id, tool, arguments),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES tasks (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES mcp_servers (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    # What fires a task (TSK-003, TSK-007, TSK-008, DEV-015, ADR-0106, ADR-0150).
    """
    CREATE TABLE task_triggers (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      task_id uuid NOT NULL,
      kind text NOT NULL CHECK (kind IN ('schedule', 'webhook', 'mcp_event', 'device_event')),
      -- A start in the task's time zone and lines of iCalendar recurrence (ADR-0109).
      schedule_start timestamp,
      recurrence text[] CHECK (cardinality(recurrence) <= 5),
      next_fire_at timestamptz,
      token_hash bytea UNIQUE,
      server_id uuid,
      server_generation uuid,
      event_name text,
      event_arguments jsonb CHECK (event_arguments IS NULL OR (jsonb_typeof(event_arguments) = 'object'
        AND octet_length(event_arguments::text) <= 4096)),
      delivery text CHECK (delivery IN ('poll', 'webhook')),
      device_id uuid,
      cursor text,
      next_poll_at timestamptz,
      secret_ciphertext bytea,
      refresh_before timestamptz,
      problem text CHECK (
        problem IN ('not_accepted', 'credential_missing', 'unauthorized', 'unreachable', 'terminated')
      ),
      created_at timestamptz NOT NULL,
      UNIQUE (tenant_id, owner_id, id),
      CHECK ((kind = 'schedule') = (schedule_start IS NOT NULL AND recurrence IS NOT NULL)),
      CHECK ((kind = 'webhook') = (token_hash IS NOT NULL)),
      CHECK ((kind = 'mcp_event') = (server_id IS NOT NULL AND event_name IS NOT NULL AND delivery IS NOT NULL)),
      CHECK ((kind = 'device_event') = (device_id IS NOT NULL)),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES tasks (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES mcp_servers (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, device_id)
        REFERENCES device_sessions (tenant_id, user_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX task_triggers_next_fire_at_idx ON task_triggers (next_fire_at)",
    "CREATE INDEX task_triggers_next_poll_at_idx ON task_triggers (next_poll_at)",
    "CREATE INDEX task_triggers_task_idx ON task_triggers (task_id)",
    "CREATE INDEX task_triggers_device_idx ON task_triggers (device_id)",
    # A user's memory: the only copy of what the assistant remembers about them (MEM-001 to MEM-008, ADR-0095).
    """
    CREATE TABLE memory_items (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      text text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 500),
      origin text NOT NULL CHECK (origin IN ('user', 'assistant')),
      untrusted boolean NOT NULL,
      conversation_id uuid,
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      CHECK (origin = 'assistant' OR (NOT untrusted AND conversation_id IS NULL)),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX memory_items_owner_idx ON memory_items (tenant_id, owner_id, updated_at)",
    # A user's skills and their files (AGT-017, AGT-025, ADR-0096); built-in skills are not rows.
    """
    CREATE TABLE skills (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 64),
      description text NOT NULL CHECK (char_length(description) BETWEEN 1 AND 1024),
      enabled boolean NOT NULL DEFAULT true,
      origin text NOT NULL CHECK (origin IN ('user', 'upload', 'import', 'assistant')),
      source_url text,
      conversation_id uuid,
      untrusted boolean NOT NULL,
      size_bytes bigint NOT NULL CHECK (size_bytes BETWEEN 0 AND 10485760),
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      CHECK ((origin = 'import') = (source_url IS NOT NULL)),
      CHECK ((origin = 'assistant') = (conversation_id IS NOT NULL)),
      UNIQUE (tenant_id, owner_id, name),
      UNIQUE (tenant_id, owner_id, id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE skill_files (
      skill_id uuid NOT NULL,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      -- Relative to the skill's folder, without empty, "." or ".." segments.
      path text NOT NULL CHECK (
        char_length(path) BETWEEN 1 AND 255
        AND path !~ '(^|/)(\.|\.\.)?(/|$)'
        AND left(path, 1) <> '/'
      ),
      content bytea NOT NULL,
      executable boolean NOT NULL DEFAULT false,
      PRIMARY KEY (skill_id, path),
      FOREIGN KEY (tenant_id, owner_id, skill_id) REFERENCES skills (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    # A user's groups of conversations (CNV-007, ADR-0073).
    """
    CREATE TABLE folders (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      name text NOT NULL CHECK (name <> ''),
      pinned_at timestamptz,
      collapsed boolean NOT NULL DEFAULT false,
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      UNIQUE (tenant_id, owner_id, id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # A user's defaults for their conversations (CNV-013, CNV-014, ADR-0081).
    f"""
    CREATE TABLE user_settings (
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      connection_id uuid,
      model text CHECK (model <> ''),
      reasoning text CHECK (reasoning IN ('off', 'on', 'deep')),
      disabled_tools text[] NOT NULL DEFAULT '{{}}' CHECK (disabled_tools <@ {TOOL_NAMES}),
      -- The remote MCP servers that are off, without a reference (AGT-029, ADR-0099).
      disabled_servers uuid[] NOT NULL DEFAULT '{{}}',
      base_instructions text,
      additional_instructions text,
      -- The preferred language, a BCP 47 language tag (I18N-003, ADR-0103).
      language text CHECK (
        length(language) <= 35 AND language ~ '^[a-z]{{2,3}}(-[A-Z][a-z]{{3}})?(-([A-Z]{{2}}|[0-9]{{3}}))?$'
      ),
      memory_enabled boolean NOT NULL DEFAULT true,
      disabled_builtin_skills text[] NOT NULL DEFAULT '{{}}',
      updated_at timestamptz NOT NULL,
      PRIMARY KEY (tenant_id, owner_id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE SET NULL (connection_id)
    )
    """,
    f"""
    CREATE TABLE conversations (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      title text NOT NULL,
      active_run_id uuid,
      pending_interrupts jsonb,
      approvals_expire_at timestamptz,
      temporary boolean NOT NULL DEFAULT false,
      -- The task whose firing started it, and its name then (TSK-002, ADR-0106).
      task_id uuid,
      task_name text,
      archived_at timestamptz,
      -- The model of the conversation (MOD-012); a removed connection leaves the model without one.
      connection_id uuid,
      model text CHECK (model <> ''),
      -- Its settings and its own instructions (CNV-013, CNV-014, ADR-0081).
      reasoning text NOT NULL DEFAULT 'on' CHECK (reasoning IN ('off', 'on', 'deep')),
      disabled_tools text[] NOT NULL DEFAULT '{{}}' CHECK (disabled_tools <@ {TOOL_NAMES}),
      -- The skills off in it, by name (AGT-017, ADR-0096).
      disabled_skills text[] NOT NULL DEFAULT '{{}}',
      -- The remote MCP servers off in it, without a reference (AGT-029, ADR-0099).
      disabled_servers uuid[] NOT NULL DEFAULT '{{}}',
      -- What its user allowed by answering approval requests (AGT-004, AGT-006, ADR-0090).
      allowed_internet_access boolean NOT NULL DEFAULT false,
      allowed_tools text[] NOT NULL DEFAULT '{{}}' CHECK (allowed_tools <@ {TOOL_NAMES}),
      -- A rewind deleted untrusted content, which its task list and workspace may still carry (ADR-0123).
      leftovers_untrusted boolean NOT NULL DEFAULT false,
      base_instructions text,
      additional_instructions text,
      -- Folders, pins and forks (CNV-005, CNV-007, CNV-008, ADR-0073).
      folder_id uuid,
      pinned_at timestamptz,
      forked_from_conversation_id uuid,
      -- Kept without a reference, so that a fork stays one when its original is gone.
      forked_from_run_id uuid,
      last_message_at timestamptz NOT NULL,
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      UNIQUE (tenant_id, owner_id, id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, folder_id)
        REFERENCES folders (tenant_id, owner_id, id) ON DELETE SET NULL (folder_id),
      FOREIGN KEY (tenant_id, owner_id, forked_from_conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE SET NULL (forked_from_conversation_id),
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE SET NULL (connection_id),
      FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES tasks (tenant_id, owner_id, id) ON DELETE SET NULL (task_id)
    )
    """,
    "CREATE INDEX conversations_task_idx ON conversations (task_id)",
    # The task list of a conversation (UX-009, ADR-0083).
    """
    CREATE TABLE conversation_plans (
      conversation_id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      items jsonb NOT NULL,
      updated_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE runs (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid NOT NULL,
      parent_run_id uuid,
      kind text NOT NULL CHECK (kind IN ('message', 'resume')),
      -- The web and commands allowed for the rest of the turn (ADR-0090).
      turn_allows_internet_access boolean NOT NULL DEFAULT false,
      turn_denied_internet_access boolean NOT NULL DEFAULT false,
      -- The calls of the run follow its conversation's task's grants (TSK-004, ADR-0106).
      task_grants boolean NOT NULL DEFAULT false,
      status text NOT NULL CHECK (status IN ('queued', 'running', 'interrupted', 'completed', 'failed', 'cancelled')),
      error_code text,
      connection_id uuid,
      model_provider text,
      model_name text,
      last_event_seq integer,
      created_at timestamptz NOT NULL,
      started_at timestamptz,
      finished_at timestamptz,
      UNIQUE (tenant_id, owner_id, id),
      UNIQUE (tenant_id, owner_id, conversation_id, id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, connection_id) REFERENCES connections (tenant_id, id) ON DELETE SET NULL (connection_id),
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, parent_run_id)
        REFERENCES runs (tenant_id, owner_id, id) ON DELETE CASCADE,
      -- A run's parent belongs to the same conversation.
      FOREIGN KEY (tenant_id, owner_id, conversation_id, parent_run_id)
        REFERENCES runs (tenant_id, owner_id, conversation_id, id) ON DELETE CASCADE
    )
    """,
    # An open event stream of a run: the run is followed while one is seen (UX-004, ADR-0101).
    """
    CREATE TABLE run_followers (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      run_id uuid NOT NULL,
      seen_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES runs (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX run_followers_run_idx ON run_followers (tenant_id, owner_id, run_id)",
    # The device calls of a user's runs, which wait for their device (DEV-005, ADR-0147).
    """
    CREATE TABLE device_calls (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid NOT NULL,
      run_id uuid NOT NULL,
      tool_call_id text NOT NULL,
      session_id uuid NOT NULL,
      tool text NOT NULL,
      arguments jsonb NOT NULL,
      status text NOT NULL CHECK (status IN ('pending', 'answered', 'given_up')),
      sent_connection_id uuid,
      result jsonb,
      created_at timestamptz NOT NULL,
      answered_at timestamptz,
      UNIQUE (run_id, tool_call_id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, conversation_id, run_id)
        REFERENCES runs (tenant_id, owner_id, conversation_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, session_id)
        REFERENCES device_sessions (tenant_id, user_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, sent_connection_id)
        REFERENCES device_connections (tenant_id, user_id, id) ON DELETE SET NULL (sent_connection_id)
    )
    """,
    "CREATE INDEX device_calls_session_idx ON device_calls (session_id, status)",
    # The device events a paired device delivered, kept 30 days, at most 100 (DEV-010, DEV-016, ADR-0150).
    """
    CREATE TABLE device_events (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      session_id uuid NOT NULL,
      event_id text NOT NULL,
      description text NOT NULL CHECK (char_length(description) <= 200),
      data text NOT NULL CHECK (octet_length(data) <= 65536),
      account text NOT NULL CHECK (char_length(account) <= 64),
      emitted_at timestamptz NOT NULL,
      received_at timestamptz NOT NULL,
      outcomes jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(outcomes) = 'array'),
      UNIQUE (session_id, event_id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, session_id)
        REFERENCES device_sessions (tenant_id, user_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX device_events_session_received_idx ON device_events (session_id, received_at)",
    "CREATE INDEX runs_conversation_idx ON runs (conversation_id)",
    # The runs of a conversation form one chain (ADR-0068): one child per run, one first run.
    "CREATE UNIQUE INDEX runs_one_child ON runs (parent_run_id) WHERE parent_run_id IS NOT NULL",
    "CREATE UNIQUE INDEX runs_one_first ON runs (conversation_id) WHERE parent_run_id IS NULL",
    # At most one queued or running run per conversation.
    """
    CREATE UNIQUE INDEX runs_one_active_per_conversation ON runs (conversation_id)
    WHERE status IN ('queued', 'running')
    """,
    """
    ALTER TABLE conversations ADD FOREIGN KEY (tenant_id, owner_id, active_run_id)
      REFERENCES runs (tenant_id, owner_id, id) ON DELETE SET NULL (active_run_id)
    """,
    "CREATE INDEX conversations_active_run_idx ON conversations (active_run_id)",
    "CREATE INDEX conversations_list_idx ON conversations (owner_id, last_message_at DESC)",
    "CREATE INDEX conversations_folder_idx ON conversations (folder_id)",
    "CREATE INDEX conversations_title_search_idx ON conversations USING gin (to_tsvector('simple', title))",
    "CREATE INDEX conversations_approvals_expire_idx ON conversations (approvals_expire_at)",
    """
    CREATE TABLE conversation_messages (
      run_id uuid NOT NULL,
      seq integer NOT NULL CHECK (seq >= 1),
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid NOT NULL,
      message jsonb NOT NULL,
      -- What a person reads in it, searched without regard to language (CNV-009, ADR-0073).
      text text NOT NULL DEFAULT '',
      search tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
      created_at timestamptz NOT NULL,
      PRIMARY KEY (run_id, seq),
      FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES runs (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX conversation_messages_conversation_idx ON conversation_messages (conversation_id)",
    "CREATE INDEX conversation_messages_search_idx ON conversation_messages USING gin (search)",
    # The history a model receives in place of the conversation up to a run (AGT-016, ADR-0041).
    """
    CREATE TABLE compaction_checkpoints (
      run_id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid NOT NULL,
      messages jsonb NOT NULL,
      created_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES runs (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX compaction_checkpoints_conversation_idx ON compaction_checkpoints (conversation_id)",
    # Each delegation of a run to a delegated run, kept with its run (AGT-035 to AGT-038, ADR-0136).
    """
    CREATE TABLE delegations (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid NOT NULL,
      run_id uuid NOT NULL,
      tool_call_id text NOT NULL,
      brief text NOT NULL,
      status text NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
      error_code text,
      untrusted boolean NOT NULL DEFAULT false,
      report text,
      messages jsonb NOT NULL DEFAULT '[]',
      created_at timestamptz NOT NULL,
      started_at timestamptz,
      finished_at timestamptz,
      UNIQUE (run_id, tool_call_id),
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, conversation_id, run_id)
        REFERENCES runs (tenant_id, owner_id, conversation_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX delegations_run_idx ON delegations (run_id)",
    """
    CREATE TABLE usage_ledger (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid,
      run_id uuid,
      purpose text NOT NULL CHECK (
        purpose IN ('run', 'title', 'compaction', 'speech', 'memory', 'delegation', 'connection_test', 'review')
      ),
      provider text NOT NULL,
      model text NOT NULL,
      input_tokens bigint NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
      cached_input_tokens bigint NOT NULL DEFAULT 0 CHECK (cached_input_tokens >= 0),
      cache_write_tokens bigint NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
      output_tokens bigint NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
      cost numeric(20, 10),
      currency text CHECK (currency ~ '^[A-Z]{3}$'),
      price_source text NOT NULL CHECK (price_source IN ('provider', 'catalog', 'free', 'unknown')),
      created_at timestamptz NOT NULL,
      -- A currency exactly when there is a cost.
      CHECK ((cost IS NULL) = (currency IS NULL)),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE SET NULL (conversation_id),
      FOREIGN KEY (tenant_id, owner_id, run_id) REFERENCES runs (tenant_id, owner_id, id) ON DELETE SET NULL (run_id)
    )
    """,
    "CREATE INDEX usage_ledger_owner_created_at_idx ON usage_ledger (owner_id, created_at)",
    "CREATE INDEX usage_ledger_conversation_idx ON usage_ledger (conversation_id)",
    "CREATE INDEX usage_ledger_run_idx ON usage_ledger (run_id)",
    # Each user's own credential for a remote MCP server (AGT-030, AGT-031, ADR-0099, ADR-0100).
    """
    CREATE TABLE mcp_credentials (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      server_id uuid NOT NULL,
      server_generation uuid NOT NULL,
      kind text NOT NULL CHECK (kind IN ('token', 'oauth')),
      access_token_ciphertext bytea NOT NULL,
      refresh_token_ciphertext bytea,
      expires_at timestamptz,
      status text NOT NULL CHECK (status IN ('valid', 'expired')),
      created_at timestamptz NOT NULL,
      updated_at timestamptz NOT NULL,
      UNIQUE (server_id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES mcp_servers (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    # OAuth sign-ins waiting for their redirect (AGT-031, ADR-0100).
    """
    CREATE TABLE mcp_sign_ins (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      server_id uuid NOT NULL,
      server_generation uuid NOT NULL,
      state_hash bytea NOT NULL UNIQUE,
      code_verifier text NOT NULL,
      created_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, server_id) REFERENCES mcp_servers (tenant_id, owner_id, id) ON DELETE CASCADE
    )
    """,
    # The firings of a task that wait, run or ran: one firing, one conversation (TSK-002, TSK-009, ADR-0106).
    """
    CREATE TABLE task_firings (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      task_id uuid NOT NULL,
      trigger_id uuid,
      trigger_kind text NOT NULL CHECK (trigger_kind IN ('schedule', 'webhook', 'mcp_event', 'device_event', 'manual')),
      fire_key text NOT NULL,
      event jsonb,
      status text NOT NULL CHECK (status IN ('waiting', 'running', 'done')),
      without_grants boolean NOT NULL DEFAULT false,
      conversation_id uuid,
      created_at timestamptz NOT NULL,
      started_at timestamptz,
      finished_at timestamptz,
      UNIQUE (task_id, fire_key),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, task_id) REFERENCES tasks (tenant_id, owner_id, id) ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, owner_id, trigger_id)
        REFERENCES task_triggers (tenant_id, owner_id, id) ON DELETE SET NULL (trigger_id),
      FOREIGN KEY (tenant_id, owner_id, conversation_id)
        REFERENCES conversations (tenant_id, owner_id, id) ON DELETE SET NULL (conversation_id)
    )
    """,
    "CREATE INDEX task_firings_task_created_at_idx ON task_firings (task_id, created_at)",
    "CREATE UNIQUE INDEX task_firings_one_running_idx ON task_firings (task_id) WHERE status = 'running'",
    # A tenant admin's settings of tools for each user (AGT-002, ADR-0090).
    f"""
    CREATE TABLE tool_permissions (
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      subject_kind text NOT NULL CHECK (subject_kind IN ('tool', 'class')),
      subject text NOT NULL CHECK (
        (subject_kind = 'tool' AND subject = ANY({TOOL_NAMES}))
        OR (subject_kind = 'class' AND subject = ANY({CAPABILITY_CLASSES}))
      ),
      setting text NOT NULL CHECK (setting IN ('allow', 'ask', 'deny')),
      updated_at timestamptz NOT NULL,
      PRIMARY KEY (tenant_id, user_id, subject_kind, subject),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # Data egress policies stricter than `any`: the household's, an admin's for a user, a user's own (MOD-003,
    # ADR-0091).
    """
    CREATE TABLE egress_policies (
      tenant_id uuid NOT NULL REFERENCES tenants (id),
      user_id uuid,
      set_by text NOT NULL CHECK (set_by IN ('admin', 'user')),
      policy text NOT NULL CHECK (policy IN ('local_only')),
      updated_at timestamptz NOT NULL,
      CHECK (set_by = 'admin' OR user_id IS NOT NULL),
      UNIQUE NULLS NOT DISTINCT (tenant_id, user_id, set_by),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # A tenant admin's limits on a user's model requests: a cost on remote models, tokens of local ones, each
    # over a calendar period in a time zone (MOD-004, ADR-0145).
    """
    CREATE TABLE budgets (
      tenant_id uuid NOT NULL,
      user_id uuid NOT NULL,
      kind text NOT NULL CHECK (kind IN ('cost', 'tokens')),
      amount numeric(20, 4) NOT NULL CHECK (amount > 0 AND amount <= 1000000000000),
      currency text CHECK (currency ~ '^[A-Z]{3}$'),
      period text NOT NULL CHECK (period IN ('day', 'week', 'month')),
      time_zone text NOT NULL CHECK (length(time_zone) BETWEEN 1 AND 64),
      updated_at timestamptz NOT NULL,
      -- A currency exactly for a cost, and whole tokens.
      CHECK ((kind = 'cost') = (currency IS NOT NULL)),
      CHECK (kind = 'cost' OR amount = trunc(amount)),
      PRIMARY KEY (tenant_id, user_id, kind),
      FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    # One content-free entry per tool call, kept when its conversation is deleted (AGT-008, ADR-0090).
    """
    CREATE TABLE audit_events (
      id uuid PRIMARY KEY,
      tenant_id uuid NOT NULL,
      owner_id uuid NOT NULL,
      conversation_id uuid NOT NULL,
      run_id uuid NOT NULL,
      tool_call_id text NOT NULL,
      tool text NOT NULL,
      outcome text NOT NULL
        CHECK (outcome IN ('not_needed', 'allowed', 'approved', 'denied', 'expired', 'refused', 'granted',
                           'not_granted', 'reviewed')),
      scope text CHECK (scope IN ('once', 'turn', 'conversation')),
      reason text
        CHECK (reason IN ('untrusted_content', 'tool_default', 'permission', 'consequential', 'device',
                          'task_proposal', 'internet_access')),
      attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
      created_at timestamptz NOT NULL,
      UNIQUE (run_id, tool_call_id),
      FOREIGN KEY (tenant_id, owner_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX audit_events_owner_created_at_idx ON audit_events (owner_id, created_at)",
    "CREATE INDEX audit_events_conversation_idx ON audit_events (conversation_id)",
]

TRIGGERS = [
    # Row-level security cannot compare old and new values, so this trigger
    # keeps users from changing their own role or account state, tenant admins
    # from changing an instance admin's (AUTH-008, ADR-0046), and anyone but
    # the user from choosing their password: a tenant admin gives only a new
    # initial password (AUTH-011 to AUTH-013, ADR-0105, ADR-0144). It runs as
    # the caller, whose request context it reads.
    """
    CREATE FUNCTION users_guard() RETURNS trigger LANGUAGE plpgsql
    SET search_path = pg_catalog, pg_temp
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
    $$
    """,
    "CREATE TRIGGER users_guard BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION users_guard()",
    # Only the instance admin's address may reach private networks (MOD-009,
    # ADR-0069): a new address from anyone else is not private.
    """
    CREATE FUNCTION connections_guard() RETURNS trigger LANGUAGE plpgsql
    SET search_path = pg_catalog, pg_temp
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
    $$
    """,
    """
    CREATE TRIGGER connections_guard BEFORE INSERT OR UPDATE ON connections
    FOR EACH ROW EXECUTE FUNCTION connections_guard()
    """,
    # The same rule for remote MCP servers (AGT-019, ADR-0099).
    """
    CREATE FUNCTION mcp_servers_guard() RETURNS trigger LANGUAGE plpgsql
    SET search_path = pg_catalog, pg_temp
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
    $$
    """,
    """
    CREATE TRIGGER mcp_servers_guard BEFORE INSERT OR UPDATE ON mcp_servers
    FOR EACH ROW EXECUTE FUNCTION mcp_servers_guard()
    """,
    # Only the instance admin opens origins of the household's network to every user's servers (AGT-041,
    # ADR-0157); other tenant admins change the rest of the row.
    """
    CREATE FUNCTION tenant_mcp_settings_guard() RETURNS trigger LANGUAGE plpgsql
    SET search_path = pg_catalog, pg_temp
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
    $$
    """,
    """
    CREATE TRIGGER tenant_mcp_settings_guard BEFORE INSERT OR UPDATE ON tenant_mcp_settings
    FOR EACH ROW EXECUTE FUNCTION tenant_mcp_settings_guard()
    """,
    # Disabling an account, and giving it a new initial password, revoke its
    # sessions; a new initial password also forgets its notification
    # subscriptions (AUTH-009, AUTH-013, ADR-0048, ADR-0144). It runs as
    # sibillo_owner: row-level security keeps a tenant admin from reaching
    # other users' sessions, so the function works through the owner policies
    # (ADR-0046). It is not executable by sibillo_app; triggers call it
    # whatever the caller's privileges.
    """
    CREATE FUNCTION revoke_sessions_of_user() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
    BEGIN
      UPDATE public.device_sessions s SET revoked_at = now()
      WHERE s.tenant_id = NEW.tenant_id AND s.user_id = NEW.id AND s.revoked_at IS NULL;
      IF TG_ARGV[0] = 'reset' THEN
        DELETE FROM public.notification_subscriptions n WHERE n.tenant_id = NEW.tenant_id AND n.owner_id = NEW.id;
      END IF;
      RETURN NULL;
    END
    $$
    """,
    """
    CREATE TRIGGER revoke_sessions_of_disabled_user AFTER UPDATE OF disabled_at ON users
    FOR EACH ROW WHEN (OLD.disabled_at IS NULL AND NEW.disabled_at IS NOT NULL)
    EXECUTE FUNCTION revoke_sessions_of_user('disable')
    """,
    """
    CREATE TRIGGER revoke_sessions_of_reset_user AFTER UPDATE OF password_hash ON users
    FOR EACH ROW WHEN (NEW.password_change_required AND NEW.password_hash IS DISTINCT FROM OLD.password_hash)
    EXECUTE FUNCTION revoke_sessions_of_user('reset')
    """,
    # A run of kind `resume` has the interrupted run as parent and is its only
    # child (ADR-0033, ADR-0037). The parent row is locked, so concurrent
    # children of the same run are checked one after the other.
    """
    CREATE FUNCTION runs_check_parent() RETURNS trigger LANGUAGE plpgsql
    SET search_path = pg_catalog, pg_temp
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
    $$
    """,
    """
    CREATE TRIGGER runs_check_parent BEFORE INSERT OR UPDATE OF parent_run_id, kind ON runs
    FOR EACH ROW EXECUTE FUNCTION runs_check_parent()
    """,
]

PRE_AUTHENTICATION_FUNCTIONS = [
    # Parameters are referred to by position: their names are those of the
    # contract and would otherwise be taken for columns.
    """
    CREATE FUNCTION auth_find_login(username text)
    RETURNS TABLE (user_id uuid, tenant_id uuid, password_hash text, role text, instance_admin boolean,
                   disabled boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT u.id, u.tenant_id, u.password_hash, u.role, u.instance_admin, u.disabled_at IS NOT NULL
      FROM public.users u
      WHERE lower(u.username) = lower($1)
    $$
    """,
    """
    -- No session of a disabled account, even one opened as it was disabled (AUTH-009, ADR-0105).
    CREATE FUNCTION auth_find_session(token_hash bytea)
    RETURNS TABLE (session_id uuid, user_id uuid, tenant_id uuid, role text, instance_admin boolean,
                   password_change_required boolean, expires_at timestamptz, revoked boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      -- However it is used, a session ends a year after it was made (ADR-0131).
      SELECT s.id, s.user_id, s.tenant_id, u.role, u.instance_admin, u.password_change_required,
             least(s.expires_at, s.created_at + interval '365 days'), s.revoked_at IS NOT NULL
      FROM public.device_sessions s
      JOIN public.users u ON u.tenant_id = s.tenant_id AND u.id = s.user_id
      -- A paired device's credential is never a sign-in (DEV-001, ADR-0148).
      WHERE s.token_hash = $1 AND u.disabled_at IS NULL AND s.kind = 'sibillo-web'
    $$
    """,
    # A device credential, on the device connection only: a paired device of an account that is not disabled,
    # which does not expire with time (DEV-001, DEV-011, ADR-0148).
    """
    CREATE FUNCTION auth_find_device(token_hash bytea)
    RETURNS TABLE (session_id uuid, user_id uuid, tenant_id uuid, role text, instance_admin boolean, revoked boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT s.id, s.user_id, s.tenant_id, u.role, u.instance_admin, s.revoked_at IS NOT NULL
      FROM public.device_sessions s
      JOIN public.users u ON u.tenant_id = s.tenant_id AND u.id = s.user_id
      WHERE s.token_hash = $1 AND u.disabled_at IS NULL AND s.kind = 'sibillo-device'
    $$
    """,
    # A device service asks for a pairing code (DEV-001, ADR-0148): ten from one source address in an hour, each
    # valid for ten minutes. Pairings that expired a day ago are forgotten.
    """
    CREATE FUNCTION device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text,
                                         source inet, protocol integer)
    RETURNS TABLE (allowed boolean, retry_after_seconds integer, expires_at timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # A signed-in user looks a code up (DEV-001, UX-047): ten failed lookups or confirmations of the request
    # context's user in ten minutes, and the next is refused; a code unknown, expired or confirmed is a failure.
    """
    CREATE FUNCTION device_pairing_find(code_hash bytea)
    RETURNS TABLE (allowed boolean, retry_after_seconds integer, found boolean, hostname text, os text,
                   version text, source inet, requested_at timestamptz, expires_at timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # The user confirms a code: the pending pairing is tied to their paired device, a device session of kind
    # sibillo-device the API has just inserted for them; limited and recorded as a lookup (DEV-001, ADR-0148).
    """
    CREATE FUNCTION device_pairing_confirm(code_hash bytea, session_id uuid)
    RETURNS TABLE (allowed boolean, retry_after_seconds integer, confirmed boolean)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # A device service polls with its poll token (DEV-001, ADR-0148): pending while the code waits; once
    # confirmed, and for ten minutes after, its device session takes the hash of the device credential, once.
    """
    CREATE FUNCTION device_pairing_claim(poll_hash bytea, token_hash bytea)
    RETURNS TABLE (status text, session_id uuid, device_name text)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # A session lasts 90 days from its last use; a revoked or expired one is
    # never renewed (AUTH-004, ADR-0049).
    """
    CREATE FUNCTION auth_touch_session(session_id uuid) RETURNS void
    LANGUAGE sql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      UPDATE public.device_sessions SET last_used_at = now(), expires_at = now() + interval '90 days'
      WHERE id = $1 AND revoked_at IS NULL AND expires_at > now()
    $$
    """,
    # Retention of durable workflows (ADR-0052): identifiers only, across tenants.
    """
    CREATE FUNCTION retention_expired_runs(days integer) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$ SELECT r.id FROM public.runs r WHERE r.finished_at < now() - make_interval(days => $1) $$
    """,
    # Runs a crash left queued or running (OPS-006, ADR-0130): identifiers only, across tenants, so the worker
    # fails each under its owner's context.
    """
    CREATE FUNCTION abandoned_runs(hours integer)
    RETURNS TABLE (run_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT r.id, r.tenant_id, r.owner_id FROM public.runs r
      WHERE (r.status IN ('queued', 'running') OR (r.status = 'cancelled' AND r.finished_at IS NULL))
        AND r.created_at < now() - make_interval(hours => $1)
    $$
    """,
    # Runs whose workflows an update interrupted (OPS-005, ADR-0155): identifiers only, across tenants, so the
    # worker ends each under its owner's context.
    """
    CREATE FUNCTION active_runs(run_ids uuid[])
    RETURNS TABLE (run_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT r.id, r.tenant_id, r.owner_id FROM public.runs r
      WHERE r.id = ANY ($1)
        AND (r.status IN ('queued', 'running') OR (r.status = 'cancelled' AND r.finished_at IS NULL))
    $$
    """,
    # Temporary conversations to delete (CNV-011, ADR-0082): identifiers only,
    # across tenants, so the worker deletes each under its owner's context.
    """
    CREATE FUNCTION expired_temporary_conversations(hours integer)
    RETURNS TABLE (conversation_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT c.id, c.tenant_id, c.owner_id FROM public.conversations c
      WHERE c.temporary AND c.updated_at < now() - make_interval(hours => $1)
        AND NOT EXISTS (
          SELECT 1 FROM public.runs r WHERE r.conversation_id = c.id AND r.status IN ('queued', 'running')
        )
    $$
    """,
    # Conversations whose approval requests expired, to deny them (AGT-007, ADR-0090): only identifiers.
    """
    CREATE FUNCTION expired_approvals()
    RETURNS TABLE (conversation_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT c.id, c.tenant_id, c.owner_id FROM public.conversations c
      WHERE c.approvals_expire_at < now()
        AND NOT EXISTS (
          SELECT 1 FROM public.runs r WHERE r.conversation_id = c.id AND r.status IN ('queued', 'running')
        )
    $$
    """,
    # The work of tasks, found before any request context (ADR-0106): only identifiers, so the worker does it
    # under the owner's context. Nothing of a paused task or of a disabled account is due, nor the events of a
    # household that turned remote MCP servers off (AGT-029, ADR-0157).
    """
    CREATE FUNCTION due_task_triggers()
    RETURNS TABLE (trigger_id uuid, task_id uuid, tenant_id uuid, owner_id uuid, work text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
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
    $$
    """,
    # The oldest waiting firing of each task that runs none (TSK-009, ADR-0106).
    """
    CREATE FUNCTION waiting_task_firings()
    RETURNS TABLE (firing_id uuid, task_id uuid, tenant_id uuid, owner_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT DISTINCT ON (f.task_id) f.id, f.task_id, f.tenant_id, f.owner_id
      FROM public.task_firings f
      JOIN public.users u ON u.tenant_id = f.tenant_id AND u.id = f.owner_id
      WHERE f.status = 'waiting' AND u.disabled_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM public.task_firings r WHERE r.task_id = f.task_id AND r.status = 'running')
      ORDER BY f.task_id, f.created_at, f.id
    $$
    """,
    # The trigger of a request to a webhook trigger's address (TSK-007, ADR-0106).
    """
    CREATE FUNCTION find_webhook_trigger(token_hash bytea)
    RETURNS TABLE (trigger_id uuid, task_id uuid, tenant_id uuid, owner_id uuid, paused boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT g.id, g.task_id, g.tenant_id, g.owner_id, t.paused_at IS NOT NULL
      FROM public.task_triggers g
      JOIN public.tasks t ON t.id = g.task_id
      JOIN public.users u ON u.tenant_id = g.tenant_id AND u.id = g.owner_id
      WHERE g.kind = 'webhook' AND g.token_hash = $1 AND u.disabled_at IS NULL
    $$
    """,
    # The subscription of a delivery of MCP events by webhook, with its secret to check (TSK-008, ADR-0106).
    """
    CREATE FUNCTION find_event_subscription(trigger_id uuid)
    RETURNS TABLE (task_id uuid, tenant_id uuid, owner_id uuid, paused boolean, secret_ciphertext bytea)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT g.task_id, g.tenant_id, g.owner_id, t.paused_at IS NOT NULL, g.secret_ciphertext
      FROM public.task_triggers g
      JOIN public.tasks t ON t.id = g.task_id
      JOIN public.users u ON u.tenant_id = g.tenant_id AND u.id = g.owner_id
      LEFT JOIN public.tenant_mcp_settings m ON m.tenant_id = g.tenant_id
      WHERE g.id = $1 AND g.kind = 'mcp_event' AND g.delivery = 'webhook' AND u.disabled_at IS NULL
        AND coalesce(m.servers_allowed, true)
    $$
    """,
    # Whether any household has a default model, for /health before any
    # sign-in (OPS-002, ADR-0054): only a yes or a no.
    """
    CREATE FUNCTION default_model_configured() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$ SELECT EXISTS (SELECT 1 FROM public.connections WHERE default_model IS NOT NULL) $$
    """,
    # Rate limits of ADR-0047: a 15-minute window, 5 failures per username and
    # 20 per source address. For each limit, the failure that the limit counts
    # first is the one with as many failures after it, in the window, as the
    # limit allows (OFFSET limit - 1): when it leaves the window, the limit is
    # no longer reached. Attempts for the same username are serialized by a
    # lock.
    """
    CREATE FUNCTION auth_record_login_attempt(username text, source inet, success boolean)
    RETURNS TABLE (allowed boolean, retry_after_seconds integer)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # Whether an attempt would be refused now, by the rules of auth_record_login_attempt, recording and
    # deleting nothing: asked before a password is checked, so that a refused attempt costs no hashing
    # (AUTH-006, ADR-0118).
    """
    CREATE FUNCTION auth_check_login_attempt(username text, source inet)
    RETURNS TABLE (allowed boolean, retry_after_seconds integer)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # The passkey step of a sign-in (AUTH-010, ADR-0094): the challenge is
    # deleted as it is taken, so that a token is used once whatever the outcome,
    # and expired challenges of anyone go with it.
    """
    CREATE FUNCTION auth_take_sign_in(token_hash bytea)
    RETURNS TABLE (user_id uuid, tenant_id uuid, username text, role text, instance_admin boolean,
                   disabled boolean, challenge bytea, expires_at timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # A sign-in through the identity provider starts (AUTH-003, AUTH-015, ADR-0152): twenty from one source address
    # in ten minutes, each valid for ten minutes; a link is the request context's user's. Expired ones go.
    """
    CREATE FUNCTION auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text,
                                                nonce text, source inet)
    RETURNS TABLE (allowed boolean, retry_after_seconds integer, expires_at timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # A sign-in through the identity provider completes: deleted as it is taken, so that a state is used once
    # whatever the outcome, with the expired ones of anyone (ADR-0152).
    """
    CREATE FUNCTION auth_take_identity_sign_in(state_hash bytea)
    RETURNS TABLE (purpose text, tenant_id uuid, user_id uuid, browser_hash bytea, code_verifier text, nonce text,
                   expires_at timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # The account a linked identity signs in to: its issuer and subject, nothing else (AUTH-003, ADR-0152).
    """
    CREATE FUNCTION auth_find_identity(issuer text, subject text)
    RETURNS TABLE (user_id uuid, tenant_id uuid, username text, role text, instance_admin boolean, disabled boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
      SELECT u.id, u.tenant_id, u.username, u.role, u.instance_admin, u.disabled_at IS NOT NULL
      FROM public.linked_identities l
      JOIN public.users u ON u.tenant_id = l.tenant_id AND u.id = l.user_id
      WHERE l.issuer = $1 AND l.subject = $2
    $$
    """,
    # Every passkey of one user, for the operator's `remove-passkeys` (AUTH-010,
    # ADR-0094). Not executable by sibillo_app.
    """
    CREATE FUNCTION remove_passkeys(username text) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # The first tenant and its first user, instance admin and tenant admin
    # (AUTH-007, ADR-0047). The lock makes two concurrent setups fail
    # rather than both succeed.
    """
    CREATE FUNCTION bootstrap_instance(tenant_name text, username text, display_name text, password_hash text)
    RETURNS TABLE (tenant_id uuid, user_id uuid)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
]

# What a tenant admin does with another user's private rows; each function checks the request context
# itself (ADR-0144, ADR-0145). Parameters are referred to by position, as above.
ADMINISTRATION_FUNCTIONS = [
    # A user's usage, summed per day in a time zone, for the user or a tenant admin of their tenant (MOD-021).
    """
    CREATE FUNCTION usage_of_user(user_id uuid, time_zone text)
    RETURNS TABLE (day date, provider text, model text, price_source text, currency text, cost numeric,
                   input_tokens bigint, output_tokens bigint, requests bigint)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # The identifiers of what an account keeps outside the tables, before its deletion (AUTH-014).
    """
    CREATE FUNCTION account_storage(user_id uuid) RETURNS TABLE (kind text, id uuid)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
    # Deletes an account's row; every foreign key to users cascades, outside row-level security (AUTH-014).
    """
    CREATE FUNCTION delete_account(user_id uuid) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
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
    $$
    """,
]

ROW_LEVEL_SECURITY = [
    statement
    for table in CONTRACT_TABLES
    for statement in (
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
    )
]

APPLICATION_POLICIES = [
    """
    CREATE POLICY tenants_app_select ON tenants FOR SELECT TO sibillo_app
    USING (id = app_tenant_id() OR app_is_instance_admin())
    """,
    "CREATE POLICY tenants_app_insert ON tenants FOR INSERT TO sibillo_app WITH CHECK (app_is_instance_admin())",
    "CREATE POLICY users_app_select ON users FOR SELECT TO sibillo_app USING (tenant_id = app_tenant_id())",
    # Only an instance admin creates instance admins (AUTH-008), and every
    # account created by the application has an initial password (AUTH-012).
    """
    CREATE POLICY users_app_insert ON users FOR INSERT TO sibillo_app
    WITH CHECK (
      password_change_required
      AND ((tenant_id = app_tenant_id() AND app_is_tenant_admin() AND NOT instance_admin) OR app_is_instance_admin())
    )
    """,
    """
    CREATE POLICY users_app_update ON users FOR UPDATE TO sibillo_app
    USING (tenant_id = app_tenant_id() AND (id = app_user_id() OR app_is_tenant_admin()))
    """,
    *(
        f"""
        CREATE POLICY {table}_app_own ON {table} TO sibillo_app
        USING (tenant_id = app_tenant_id() AND user_id = app_user_id())
        WITH CHECK (tenant_id = app_tenant_id() AND user_id = app_user_id())
        """
        for table in ("device_sessions", "device_connections", "passkey_challenges")
    ),
    # Users reach their own passkeys; tenant admins also count and remove a
    # user's, but never add or change one (AUTH-010, ADR-0094).
    *(
        f"CREATE POLICY passkeys_app_{operation.lower()} ON passkeys FOR {operation} TO sibillo_app {clause}"
        for operation, clause in (
            ("SELECT", "USING (tenant_id = app_tenant_id() AND (user_id = app_user_id() OR app_is_tenant_admin()))"),
            # A tenant admin removes another user's, never an instance admin's but as one (ADR-0131).
            (
                "DELETE",
                "USING (tenant_id = app_tenant_id() AND (user_id = app_user_id() OR (app_is_tenant_admin()"
                " AND (app_is_instance_admin() OR NOT EXISTS (SELECT 1 FROM users u WHERE u.tenant_id ="
                " passkeys.tenant_id AND u.id = passkeys.user_id AND u.instance_admin)))))",
            ),
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id() AND user_id = app_user_id())"),
            (
                "UPDATE",
                "USING (tenant_id = app_tenant_id() AND user_id = app_user_id())"
                " WITH CHECK (tenant_id = app_tenant_id() AND user_id = app_user_id())",
            ),
        )
    ),
    # Users reach their own linked identity and alone link one; tenant admins also see and remove a user's, as a new
    # initial password does (AUTH-013, AUTH-015, ADR-0152).
    *(
        f"CREATE POLICY linked_identities_app_{operation.lower()} ON linked_identities FOR {operation} TO sibillo_app"
        f" {clause}"
        for operation, clause in (
            ("SELECT", "USING (tenant_id = app_tenant_id() AND (user_id = app_user_id() OR app_is_tenant_admin()))"),
            ("DELETE", "USING (tenant_id = app_tenant_id() AND (user_id = app_user_id() OR app_is_tenant_admin()))"),
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id() AND user_id = app_user_id())"),
            (
                "UPDATE",
                "USING (tenant_id = app_tenant_id() AND user_id = app_user_id())"
                " WITH CHECK (tenant_id = app_tenant_id() AND user_id = app_user_id())",
            ),
        )
    ),
    *(
        f"""
        CREATE POLICY {table}_app_own ON {table} TO sibillo_app
        USING (tenant_id = app_tenant_id() AND owner_id = app_user_id())
        WITH CHECK (tenant_id = app_tenant_id() AND owner_id = app_user_id())
        """
        for table in PRIVATE_TABLES
    ),
    # Users read their own tool permissions; tenant admins read and change everyone's (AGT-002, ADR-0090).
    """
    CREATE POLICY tool_permissions_app_select ON tool_permissions FOR SELECT TO sibillo_app
    USING (tenant_id = app_tenant_id() AND (user_id = app_user_id() OR app_is_tenant_admin()))
    """,
    # Everyone reads the household's policy and their own; admins read what they set, never a user's own
    # choice, and change only what they set; a user changes only their own choice (MOD-003, ADR-0091).
    """
    CREATE POLICY egress_policies_app_select ON egress_policies FOR SELECT TO sibillo_app
    USING (
      tenant_id = app_tenant_id()
      AND (user_id IS NULL OR user_id = app_user_id() OR (set_by = 'admin' AND app_is_tenant_admin()))
    )
    """,
    *(
        f"""
        CREATE POLICY egress_policies_app_{operation.lower()} ON egress_policies FOR {operation} TO sibillo_app
        {clause}
        """
        for operation, clause in (
            ("INSERT", f"WITH CHECK ({EGRESS_WRITER})"),
            ("UPDATE", f"USING ({EGRESS_WRITER}) WITH CHECK ({EGRESS_WRITER})"),
            ("DELETE", f"USING ({EGRESS_WRITER})"),
        )
    ),
    # Any user of the household records what the server said, and whether the connection answered, for their
    # own runs (ADR-0093, ADR-0159).
    *(
        f"CREATE POLICY {table}_app_{operation.lower()} ON {table} FOR {operation} TO sibillo_app {clause}"
        for table in ("served_context_windows", "connection_statuses")
        for operation, clause in (
            ("SELECT", "USING (tenant_id = app_tenant_id())"),
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id())"),
            ("UPDATE", "USING (tenant_id = app_tenant_id()) WITH CHECK (tenant_id = app_tenant_id())"),
        )
    ),
    *(
        f"""
        CREATE POLICY tool_permissions_app_{operation.lower()} ON tool_permissions FOR {operation} TO sibillo_app
        {clause}
        """
        for operation, clause in (
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())"),
            (
                "UPDATE",
                "USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())"
                " WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())",
            ),
            ("DELETE", "USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())"),
        )
    ),
    # Every user's requests and runs read the household's settings of servers; tenant admins change them, and a
    # trigger keeps the internal origins to the instance admin (AGT-029, AGT-041, ADR-0157).
    *(
        f"CREATE POLICY tenant_mcp_settings_app_{operation.lower()} ON tenant_mcp_settings"
        f" FOR {operation} TO sibillo_app {clause}"
        for operation, clause in (
            ("SELECT", "USING (tenant_id = app_tenant_id())"),
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())"),
            (
                "UPDATE",
                "USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())"
                " WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())",
            ),
        )
    ),
    # Every user's runs read how the household's calls are approved; tenant admins change it (AGT-042, ADR-0164).
    *(
        f"CREATE POLICY tenant_approval_settings_app_{operation.lower()} ON tenant_approval_settings"
        f" FOR {operation} TO sibillo_app {clause}"
        for operation, clause in (
            ("SELECT", "USING (tenant_id = app_tenant_id())"),
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())"),
            (
                "UPDATE",
                "USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())"
                " WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())",
            ),
        )
    ),
    # Users read their own budget, which the gateway checks; tenant admins read and change everyone's (MOD-004,
    # ADR-0145).
    *(
        f"CREATE POLICY budgets_app_{operation.lower()} ON budgets FOR {operation} TO sibillo_app {clause}"
        for operation, clause in (
            ("SELECT", "USING (tenant_id = app_tenant_id() AND (user_id = app_user_id() OR app_is_tenant_admin()))"),
            ("INSERT", "WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())"),
            (
                "UPDATE",
                "USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())"
                " WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())",
            ),
            ("DELETE", "USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())"),
        )
    ),
    *(
        statement
        for table in TENANT_TABLES
        for statement in (
            f"CREATE POLICY {table}_app_select ON {table} FOR SELECT TO sibillo_app"
            " USING (tenant_id = app_tenant_id())",
            f"""
            CREATE POLICY {table}_app_insert ON {table} FOR INSERT TO sibillo_app
            WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())
            """,
            f"""
            CREATE POLICY {table}_app_update ON {table} FOR UPDATE TO sibillo_app
            USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())
            WITH CHECK (tenant_id = app_tenant_id() AND app_is_tenant_admin())
            """,
            f"""
            CREATE POLICY {table}_app_delete ON {table} FOR DELETE TO sibillo_app
            USING (tenant_id = app_tenant_id() AND app_is_tenant_admin())
            """,
        )
    ),
]

# Owner policies for the pre-authentication functions (ADR-0046).
OWNER_POLICIES = [
    "CREATE POLICY tenants_owner_select ON tenants FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY tenants_owner_insert ON tenants FOR INSERT TO sibillo_owner WITH CHECK (true)",
    "CREATE POLICY users_owner_select ON users FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY users_owner_insert ON users FOR INSERT TO sibillo_owner WITH CHECK (true)",
    # Deleting an account (AUTH-014, ADR-0144).
    "CREATE POLICY users_owner_delete ON users FOR DELETE TO sibillo_owner USING (true)",
    # A new initial password forgets the account's notification subscriptions (AUTH-013, ADR-0144).
    "CREATE POLICY notification_subscriptions_owner_select ON notification_subscriptions FOR SELECT TO sibillo_owner"
    " USING (true)",
    "CREATE POLICY notification_subscriptions_owner_delete ON notification_subscriptions FOR DELETE TO sibillo_owner"
    " USING (true)",
    # Usage over time, as sums per day (MOD-021, ADR-0145).
    "CREATE POLICY usage_ledger_owner_select ON usage_ledger FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY device_sessions_owner_select ON device_sessions FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY device_sessions_owner_update ON device_sessions FOR UPDATE TO sibillo_owner USING (true)",
    "CREATE POLICY login_attempts_owner_select ON login_attempts FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY login_attempts_owner_insert ON login_attempts FOR INSERT TO sibillo_owner WITH CHECK (true)",
    "CREATE POLICY login_attempts_owner_delete ON login_attempts FOR DELETE TO sibillo_owner USING (true)",
    # The pairings of device services, and the failed lookups of their codes (DEV-001, ADR-0148).
    "CREATE POLICY device_pairings_owner_select ON device_pairings FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY device_pairings_owner_insert ON device_pairings FOR INSERT TO sibillo_owner WITH CHECK (true)",
    "CREATE POLICY device_pairings_owner_update ON device_pairings FOR UPDATE TO sibillo_owner USING (true)",
    "CREATE POLICY device_pairings_owner_delete ON device_pairings FOR DELETE TO sibillo_owner USING (true)",
    "CREATE POLICY pairing_attempts_owner_select ON pairing_attempts FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY pairing_attempts_owner_insert ON pairing_attempts FOR INSERT TO sibillo_owner WITH CHECK (true)",
    "CREATE POLICY pairing_attempts_owner_delete ON pairing_attempts FOR DELETE TO sibillo_owner USING (true)",
    "CREATE POLICY passkey_challenges_owner_select ON passkey_challenges FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY passkey_challenges_owner_delete ON passkey_challenges FOR DELETE TO sibillo_owner USING (true)",
    "CREATE POLICY passkeys_owner_select ON passkeys FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY passkeys_owner_delete ON passkeys FOR DELETE TO sibillo_owner USING (true)",
    # Sign-ins through the identity provider, and the account a linked identity signs in to (ADR-0152).
    "CREATE POLICY identity_sign_ins_owner_select ON identity_sign_ins FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY identity_sign_ins_owner_insert ON identity_sign_ins FOR INSERT TO sibillo_owner WITH CHECK (true)",
    "CREATE POLICY identity_sign_ins_owner_delete ON identity_sign_ins FOR DELETE TO sibillo_owner USING (true)",
    "CREATE POLICY linked_identities_owner_select ON linked_identities FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY runs_owner_select ON runs FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY conversations_owner_select ON conversations FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY connections_owner_select ON connections FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY tasks_owner_select ON tasks FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY task_triggers_owner_select ON task_triggers FOR SELECT TO sibillo_owner USING (true)",
    # Whether a household allows remote MCP servers, for the functions of tasks (AGT-029, ADR-0157).
    "CREATE POLICY tenant_mcp_settings_owner_select ON tenant_mcp_settings FOR SELECT TO sibillo_owner USING (true)",
    "CREATE POLICY task_firings_owner_select ON task_firings FOR SELECT TO sibillo_owner USING (true)",
]

# "Privileges of sibillo_app" in the database contract (TEN-004).
PRIVILEGES = [
    "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
    "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC",
    "ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
    "GRANT SELECT, INSERT ON tenants TO sibillo_app",
    """
    GRANT SELECT (id, tenant_id, username, display_name, role, instance_admin, created_at, disabled_at,
                  password_change_required)
    ON users TO sibillo_app
    """,
    "GRANT INSERT ON users TO sibillo_app",
    "GRANT UPDATE (display_name, password_hash, password_change_required, role, disabled_at) ON users TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON device_sessions TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON notification_subscriptions TO sibillo_app",
    """
    GRANT UPDATE (revoked_at, device_name, device_status, status_at, device_tools, needs_update, event_cursor)
    ON device_sessions TO sibillo_app
    """,
    # The connections of a user's devices, and the calls that wait for them (DEV-002, DEV-005, ADR-0147).
    "GRANT SELECT, INSERT, DELETE ON device_connections TO sibillo_app",
    "GRANT UPDATE (seen_at, closed_at) ON device_connections TO sibillo_app",
    "GRANT SELECT, INSERT ON device_calls TO sibillo_app",
    "GRANT UPDATE (status, sent_connection_id, result, answered_at) ON device_calls TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON device_events TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON passkeys TO sibillo_app",
    "GRANT UPDATE (sign_count, last_used_at) ON passkeys TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON passkey_challenges TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON linked_identities TO sibillo_app",
    "GRANT UPDATE (last_used_at) ON linked_identities TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON folders TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE ON user_settings TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON memory_items TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON skills TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON skill_files TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE ON conversation_plans TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON conversations TO sibillo_app",
    "GRANT SELECT, INSERT ON compaction_checkpoints TO sibillo_app",
    "GRANT SELECT, INSERT ON conversation_messages TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE ON delegations TO sibillo_app",
    # Rewinding deletes runs (ADR-0068).
    "GRANT SELECT, INSERT, UPDATE, DELETE ON runs TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON run_followers TO sibillo_app",
    "GRANT SELECT, INSERT ON usage_ledger TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON connections, connection_models TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE ON tenant_mcp_settings TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE ON tenant_approval_settings TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON mcp_servers, mcp_server_tools, mcp_credentials TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON mcp_sign_ins TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE ON served_context_windows, connection_statuses TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON mcp_server_events, tasks, task_triggers, task_firings TO sibillo_app",
    "GRANT SELECT, INSERT, DELETE ON task_grants TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON tool_permissions TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON egress_policies TO sibillo_app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON budgets TO sibillo_app",
    # An audit event is written when its call is decided, and completed as it runs (ADR-0090).
    "GRANT SELECT, INSERT ON audit_events TO sibillo_app",
    "GRANT UPDATE (outcome, scope, reason, attempts) ON audit_events TO sibillo_app",
    """
    GRANT EXECUTE ON FUNCTION app_tenant_id(), app_user_id(), app_is_tenant_admin(), app_is_instance_admin()
      TO sibillo_app
    """,
    """
    GRANT EXECUTE ON FUNCTION auth_find_login(text), auth_find_session(bytea), auth_touch_session(uuid),
      auth_find_device(bytea), device_pairing_start(bytea, bytea, text, text, text, inet, integer),
      device_pairing_find(bytea), device_pairing_confirm(bytea, uuid), device_pairing_claim(bytea, bytea),
      auth_record_login_attempt(text, inet, boolean), auth_check_login_attempt(text, inet), auth_take_sign_in(bytea),
      auth_start_identity_sign_in(text, bytea, bytea, text, text, inet), auth_take_identity_sign_in(bytea),
      auth_find_identity(text, text),
      retention_expired_runs(integer), abandoned_runs(integer), active_runs(uuid[]),
      expired_temporary_conversations(integer), expired_approvals(), default_model_configured(),
      due_task_triggers(), waiting_task_firings(), find_webhook_trigger(bytea), find_event_subscription(uuid)
      TO sibillo_app
    """,
    "GRANT EXECUTE ON FUNCTION usage_of_user(uuid, text), account_storage(uuid), delete_account(uuid) TO sibillo_app",
]


def _execute(statements: list[str]) -> None:
    connection = op.get_bind()
    for statement in statements:
        # One statement at a time, sent as is: the driver prepares each one,
        # and the SQL contains no bind parameters.
        connection.exec_driver_sql(statement)


def upgrade() -> None:
    _execute(
        [
            *HELPER_FUNCTIONS,
            *TABLES,
            *TRIGGERS,
            *PRE_AUTHENTICATION_FUNCTIONS,
            *ADMINISTRATION_FUNCTIONS,
            *ROW_LEVEL_SECURITY,
            *APPLICATION_POLICIES,
            *OWNER_POLICIES,
            *PRIVILEGES,
        ]
    )


def downgrade() -> None:
    _execute(
        [
            "ALTER DEFAULT PRIVILEGES GRANT EXECUTE ON FUNCTIONS TO PUBLIC",
            *(f"DROP TABLE {table} CASCADE" for table in reversed(CONTRACT_TABLES)),
            "DROP FUNCTION default_model_configured()",
            "DROP FUNCTION retention_expired_runs(integer)",
            "DROP FUNCTION expired_temporary_conversations(integer)",
            "DROP FUNCTION expired_approvals()",
            "DROP FUNCTION due_task_triggers()",
            "DROP FUNCTION waiting_task_firings()",
            "DROP FUNCTION find_webhook_trigger(bytea)",
            "DROP FUNCTION find_event_subscription(uuid)",
            "DROP FUNCTION revoke_sessions_of_user()",
            "DROP FUNCTION usage_of_user(uuid, text)",
            "DROP FUNCTION account_storage(uuid)",
            "DROP FUNCTION delete_account(uuid)",
            "DROP FUNCTION connections_guard()",
            "DROP FUNCTION mcp_servers_guard()",
            "DROP FUNCTION tenant_mcp_settings_guard()",
            "DROP FUNCTION bootstrap_instance(text, text, text, text)",
            "DROP FUNCTION remove_passkeys(text)",
            "DROP FUNCTION auth_take_sign_in(bytea)",
            "DROP FUNCTION auth_find_identity(text, text)",
            "DROP FUNCTION auth_take_identity_sign_in(bytea)",
            "DROP FUNCTION auth_start_identity_sign_in(text, bytea, bytea, text, text, inet)",
            "DROP FUNCTION abandoned_runs(integer)",
            "DROP FUNCTION auth_check_login_attempt(text, inet)",
            "DROP FUNCTION auth_record_login_attempt(text, inet, boolean)",
            "DROP FUNCTION device_pairing_claim(bytea, bytea)",
            "DROP FUNCTION device_pairing_confirm(bytea, uuid)",
            "DROP FUNCTION device_pairing_find(bytea)",
            "DROP FUNCTION device_pairing_start(bytea, bytea, text, text, text, inet, integer)",
            "DROP FUNCTION auth_find_device(bytea)",
            "DROP FUNCTION auth_touch_session(uuid)",
            "DROP FUNCTION auth_find_session(bytea)",
            "DROP FUNCTION auth_find_login(text)",
            "DROP FUNCTION runs_check_parent()",
            "DROP FUNCTION users_guard()",
            "DROP FUNCTION uuid7()",
            "DROP FUNCTION app_is_instance_admin()",
            "DROP FUNCTION app_is_tenant_admin()",
            "DROP FUNCTION app_user_id()",
            "DROP FUNCTION app_tenant_id()",
        ]
    )
