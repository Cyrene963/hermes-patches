-- psql -X -qAt -v ON_ERROR_STOP=1 -v owner_namespace=... -f migration/export.sql
-- Use the authorized read-only role for this private namespace only.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
-- Bind the V1 request context if installed. Never change a pre-bound owner,
-- use an empty namespace, request admin mode or turn off row security.
SELECT to_regprocedure('set_app_context(text,boolean)') IS NOT NULL AS has_context,
       (nullif(current_setting('app.current_namespace', true),'') IS NULL
        OR current_setting('app.current_namespace', true) = :'owner_namespace')
       AND lower(btrim(:'owner_namespace')) NOT IN ('','*','default','public','shared','all')
       AND length(:'owner_namespace') <= 64 AS valid_owner
\gset
\if :valid_owner
\if :has_context
SELECT set_app_context(:'owner_namespace',false) AS bound
\gset
\endif
WITH scoped AS (
  SELECT namespace, domain, path, edge_id, node_uuid
    FROM mg_paths
   WHERE namespace = :'owner_namespace' AND namespace <> ''
), ids AS (SELECT DISTINCT node_uuid FROM scoped)
SELECT json_build_object(
  'mg_paths', (SELECT coalesce(json_agg(p), '[]') FROM scoped p),
  'mg_edges', (SELECT coalesce(json_agg(e), '[]') FROM (
    SELECT id, parent_uuid, child_uuid, priority, disclosure
      FROM mg_edges WHERE id IN (SELECT edge_id FROM scoped)
  ) e),
  'mg_memories', (SELECT coalesce(json_agg(m), '[]') FROM (
    SELECT id, node_uuid, CASE WHEN level = 'private' THEN content END AS content,
           level AS security_level, deprecated, migrated_to
      FROM (SELECT id, node_uuid, content, deprecated, migrated_to,
              CASE WHEN to_jsonb(t) ? 'security_level'
                   THEN to_jsonb(t)->>'security_level' ELSE 'private' END AS level
            FROM mg_memories AS t
            WHERE node_uuid IN (SELECT node_uuid FROM ids)
       AND deprecated = false AND migrated_to IS NULL
      ) AS active
  ) m),
  'mg_glossary_keywords', (SELECT coalesce(json_agg(g), '[]') FROM (
    SELECT namespace, node_uuid, keyword FROM mg_glossary_keywords
     WHERE namespace = :'owner_namespace' AND node_uuid IN (SELECT node_uuid FROM ids)
  ) g)
);
\else
\echo 'Invalid or mismatched private namespace'
-- Fail under ON_ERROR_STOP without returning a usable export.
DO $$ BEGIN RAISE EXCEPTION 'Invalid namespace'; END $$;
\endif
COMMIT;
