-- LiSync V0.4 fresh-production reset
-- WARNING: Run ONLY in the Supabase project/database used exclusively by LiSync.
-- This removes every TABLE and VIEW in the public schema. LiSync will recreate
-- its required tables automatically on the next application startup.

DO $$
DECLARE
    obj RECORD;
BEGIN
    FOR obj IN
        SELECT schemaname, tablename
        FROM pg_tables
        WHERE schemaname = 'public'
    LOOP
        EXECUTE format('DROP TABLE IF EXISTS %I.%I CASCADE', obj.schemaname, obj.tablename);
    END LOOP;

    FOR obj IN
        SELECT schemaname, viewname
        FROM pg_views
        WHERE schemaname = 'public'
    LOOP
        EXECUTE format('DROP VIEW IF EXISTS %I.%I CASCADE', obj.schemaname, obj.viewname);
    END LOOP;
END $$;

-- After this script completes:
-- 1. Deploy/restart LiSync V0.4.
-- 2. SQLAlchemy creates only the tables represented by backend/app/models.py.
-- 3. Create a new LiSync account and room.
