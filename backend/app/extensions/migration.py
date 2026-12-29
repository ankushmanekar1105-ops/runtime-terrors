"""Run upgrade from the host Alembic revision. No credentials or automatic startup DDL."""

from alembic import op

SCHEMA = r"""-- Apply once as migration owner inside a transaction. Single Nanded district.
CREATE SCHEMA hf;
REVOKE ALL ON SCHEMA hf FROM public;
SET LOCAL search_path=hf,pg_catalog;
CREATE TABLE principal(
 uid text PRIMARY KEY, kind text NOT NULL CHECK(kind IN ('CITIZEN','DUTY_OFFICER','SUPERVISOR','SENIOR_OFFICER','POLICY_ADMIN')),
 dept text, taluka text, enabled boolean NOT NULL DEFAULT true,
 CHECK(kind NOT IN ('DUTY_OFFICER','SUPERVISOR') OR (dept IS NOT NULL AND taluka IS NOT NULL))
);
CREATE TABLE versions(v int PRIMARY KEY CHECK(v BETWEEN 1 AND 4), digest text UNIQUE NOT NULL,
 actor text REFERENCES principal, activated timestamptz DEFAULT now());
CREATE TABLE config(singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 active int REFERENCES versions, shift_hours int NOT NULL DEFAULT 0 CHECK(shift_hours BETWEEN 0 AND 87600));
INSERT INTO config DEFAULT VALUES;
CREATE TABLE departments(v int REFERENCES versions,id text,name text NOT NULL,mock_id text NOT NULL,PRIMARY KEY(v,id));
CREATE TABLE fields(v int REFERENCES versions,id text,prompt text NOT NULL,
 kind text NOT NULL CHECK(kind IN ('text','integer','boolean','enum')),rule text NOT NULL,PRIMARY KEY(v,id));
CREATE TABLE categories(v int REFERENCES versions,id text,label text NOT NULL,dept text NOT NULL,
 days int NOT NULL CHECK(days>0), sensitive boolean NOT NULL,hidden boolean NOT NULL,auto_ok boolean NOT NULL,
 priority text NOT NULL,mode text NOT NULL CHECK(mode IN ('legacy','before_after','officer_note')),
 sup int NOT NULL CHECK(sup>0),sen int NOT NULL CHECK(sen>0),
 PRIMARY KEY(v,id),FOREIGN KEY(v,dept) REFERENCES departments,CHECK(NOT (auto_ok AND (hidden OR sensitive))));
CREATE TABLE required(v int,cat text,field text,PRIMARY KEY(v,cat,field),
 FOREIGN KEY(v,cat) REFERENCES categories,FOREIGN KEY(v,field) REFERENCES fields);
CREATE TABLE local_rules(v int,cat text,taluka text,dept text NOT NULL,days int NOT NULL CHECK(days>0),
 review boolean NOT NULL, PRIMARY KEY(v,cat,taluka), FOREIGN KEY(v,cat) REFERENCES categories,FOREIGN KEY(v,dept) REFERENCES departments);
CREATE TABLE drafts(id uuid PRIMARY KEY DEFAULT gen_random_uuid(), citizen text NOT NULL REFERENCES principal,
 body jsonb NOT NULL, rev int NOT NULL DEFAULT 1, changed timestamptz NOT NULL DEFAULT now());
CREATE INDEX draft_owner ON drafts(citizen,changed);
CREATE TABLE cases(
 id text PRIMARY KEY DEFAULT gen_random_uuid()::text, citizen text NOT NULL REFERENCES principal,
 retry uuid NOT NULL, fingerprint text NOT NULL, UNIQUE(citizen,retry),
 submitted timestamptz NOT NULL, cat text NOT NULL,taluka text NOT NULL,locality text NOT NULL,
 v int NOT NULL,dept text NOT NULL, FOREIGN KEY(v,dept) REFERENCES departments, FOREIGN KEY(v,cat) REFERENCES categories,
 due timestamptz NOT NULL,deadline timestamptz, lvl int NOT NULL DEFAULT 0 CHECK(lvl BETWEEN 0 AND 3),
 review boolean NOT NULL,protected boolean NOT NULL,missing text[] NOT NULL,remind timestamptz,
 state text DEFAULT 'OPEN' NOT NULL CHECK(state IN ('OPEN','RESOLVED')),rev bigint NOT NULL DEFAULT 1,
 cycle int NOT NULL DEFAULT 1,resolved timestamptz,CHECK((state='RESOLVED')=(resolved IS NOT NULL)));
CREATE INDEX queue ON cases(dept,taluka,state,id);
CREATE INDEX own ON cases(citizen,id);
CREATE INDEX overdue ON cases(deadline) WHERE state='OPEN';
CREATE INDEX silent ON cases(remind) WHERE remind IS NOT NULL;
CREATE INDEX geography ON cases(taluka,locality,submitted);
CREATE TABLE private_reports(cid text PRIMARY KEY REFERENCES cases,report text NOT NULL,answers jsonb NOT NULL CHECK(jsonb_typeof(answers)='object'));
CREATE TABLE tasks(id uuid PRIMARY KEY DEFAULT gen_random_uuid(),cid text NOT NULL REFERENCES cases,
 v int NOT NULL,dept text NOT NULL,FOREIGN KEY(v,dept) REFERENCES departments,
 title text NOT NULL,due timestamptz NOT NULL,stage text NOT NULL DEFAULT 'READY' CHECK(stage IN ('READY','IN_PROGRESS','DONE','LOCKED')),
 generation int NOT NULL DEFAULT 0,UNIQUE(cid,id));
CREATE INDEX task_queue ON tasks(dept,stage,due);
-- New nodes may only point to older nodes. No edge update API.
CREATE TABLE dependencies(cid text,child uuid,parent uuid,PRIMARY KEY(cid,child,parent),
 CHECK(child<>parent),FOREIGN KEY(cid,child) REFERENCES tasks(cid,id),FOREIGN KEY(cid,parent) REFERENCES tasks(cid,id));
CREATE TABLE transfers(seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,task uuid NOT NULL REFERENCES tasks,
 generation int NOT NULL,src text NOT NULL,dst text NOT NULL,reason text NOT NULL,blocked boolean NOT NULL,
 actor text NOT NULL REFERENCES principal,at timestamptz DEFAULT now());
CREATE INDEX task_history ON transfers(task,generation,src);
-- Only the isolated scanner can create these receipts. No public URLs.
CREATE TABLE media(id uuid PRIMARY KEY,cid text NOT NULL REFERENCES cases,actor text NOT NULL REFERENCES principal,
 sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),phash bit(64),signals text[] NOT NULL, UNIQUE(cid,id));
CREATE INDEX reuse ON media(sha256);
CREATE TABLE evidence(id uuid PRIMARY KEY DEFAULT gen_random_uuid(),cid text NOT NULL REFERENCES cases,v int NOT NULL REFERENCES versions,
 cycle int NOT NULL,author text NOT NULL REFERENCES principal,before_id uuid,after_id uuid,note text,
 FOREIGN KEY(cid,before_id) REFERENCES media(cid,id), FOREIGN KEY(cid,after_id) REFERENCES media(cid,id),
 flags text[] NOT NULL,decision text NOT NULL DEFAULT 'PENDING' CHECK(decision IN ('PENDING','APPROVED','REJECTED')),
 reviewer text REFERENCES principal,reason text,created timestamptz DEFAULT now(),
 CHECK(author<>reviewer),CHECK((decision='PENDING')=(reviewer IS NULL)));
CREATE INDEX proof ON evidence(cid,cycle,v,decision);
CREATE TABLE events(seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,cid text NOT NULL REFERENCES cases,
 actor text NOT NULL REFERENCES principal,kind text NOT NULL,at timestamptz NOT NULL,v int NOT NULL REFERENCES versions,
 dept text NOT NULL,lvl int NOT NULL,deadline timestamptz,due timestamptz NOT NULL,rev bigint NOT NULL,
 previous_deadline timestamptz,trigger_key text,UNIQUE(cid,trigger_key));
CREATE INDEX timeline ON events(cid,seq);
CREATE TABLE outbox(event bigint PRIMARY KEY REFERENCES events,available timestamptz DEFAULT now(),attempts int DEFAULT 0,sent timestamptz);
CREATE INDEX pending ON outbox(available) WHERE sent IS NULL;
CREATE TABLE security_events(seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,kind text NOT NULL,at timestamptz DEFAULT now(),actor text REFERENCES principal,detail jsonb);
CREATE TABLE limits(uid text,bucket text,minute bigint,n int NOT NULL,PRIMARY KEY(uid,bucket,minute));
CREATE INDEX cleanup ON limits(minute);
CREATE FUNCTION fixed_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.id,NEW.submitted,NEW.citizen,NEW.retry,NEW.fingerprint) IS DISTINCT FROM
 (OLD.id,OLD.submitted,OLD.citizen,OLD.retry,OLD.fingerprint) THEN RAISE EXCEPTION 'immutable identity'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER preserve BEFORE UPDATE ON cases FOR EACH ROW EXECUTE FUNCTION fixed_identity();
CREATE TABLE locality_codes(taluka text,code text,PRIMARY KEY(taluka,code));
ALTER TABLE media ADD CHECK(signals <@ ARRAY['MISSING_TIME','UNCLEAR','LOCATION_MISMATCH','TIME_MISMATCH','CROP_CANDIDATE','NO_GPS','CHANGED','NO_CLEAR_CHANGE']::text[]);
CREATE TABLE mock_notifications(
 event bigint PRIMARY KEY REFERENCES events,
 audience text NOT NULL CHECK(audience IN ('CITIZEN','DUTY_OFFICER','SUPERVISOR','SENIOR_OFFICER')),
 created timestamptz NOT NULL DEFAULT now());
ALTER TABLE events ADD COLUMN task_id uuid, ADD COLUMN target_department text,
 ADD FOREIGN KEY(cid,task_id) REFERENCES tasks(cid,id);
ALTER TABLE mock_notifications ADD COLUMN target_department text;

CREATE VIEW grievance_tasks AS SELECT * FROM tasks;
CREATE VIEW task_transfers AS SELECT * FROM transfers;
CREATE VIEW evidence_submissions AS SELECT * FROM evidence;
CREATE VIEW citizen_drafts AS SELECT * FROM drafts;
CREATE VIEW simulated_clock AS SELECT singleton, shift_hours * 3600 AS offset_seconds FROM config;
CREATE VIEW escalation_events AS SELECT * FROM events WHERE kind IN ('DISPUTE','SLA','DISPUTE_INTERVENTION','SLA_INTERVENTION','SENIOR_LOOP_ALERT');
CREATE VIEW hotspot_clusters AS
 WITH district AS (
 SELECT c.id,c.taluka,c.locality,c.submitted,c.resolved,c.cat
 FROM cases c JOIN locality_codes l ON l.code=c.locality AND l.taluka=c.taluka
 WHERE NOT protected ORDER BY submitted DESC,id LIMIT 2000)
 SELECT taluka,locality,min(submitted) first_seen,max(submitted) last_seen,
 array_agg(id ORDER BY submitted,id) case_ids,
 CASE WHEN min(resolved)<=max(submitted)-interval '7 days' THEN 'RECURRING_HOTSPOT'
 WHEN max(submitted)-min(submitted)<=interval '72 hours' THEN 'SINGLE_INCIDENT' ELSE 'UNCERTAIN' END pattern
 FROM district GROUP BY taluka,locality HAVING count(*)>=2;
"""
GRANTS = r"""-- Precreate hf_api and hf_scanner as non-owner roles. Never grant membership to end users.
GRANT USAGE ON SCHEMA hf TO hf_api,hf_scanner;
GRANT SELECT ON ALL TABLES IN SCHEMA hf TO hf_api;
GRANT INSERT ON hf.versions,hf.departments,hf.fields,hf.categories,hf.required,hf.local_rules,hf.transfers,hf.dependencies,hf.events,hf.outbox,hf.security_events TO hf_api;
GRANT INSERT,UPDATE ON hf.cases,hf.private_reports,hf.tasks,hf.evidence,hf.drafts,hf.limits TO hf_api;
GRANT DELETE ON hf.drafts TO hf_api;
GRANT UPDATE ON hf.config TO hf_api;
GRANT INSERT ON hf.media TO hf_scanner;
-- Precreate hf_worker. Internal mock sink only.
GRANT USAGE ON SCHEMA hf TO hf_worker;
GRANT SELECT,UPDATE ON hf.outbox TO hf_worker;
GRANT SELECT ON hf.events TO hf_worker;
GRANT INSERT ON hf.mock_notifications TO hf_worker;
"""
DISPATCH = r"""-- Run repeatedly as hf_worker. The mock receipt is the only side effect.
WITH batch AS (
 SELECT event FROM hf.outbox
 WHERE sent IS NULL AND available<=now()
 ORDER BY available,event LIMIT 100 FOR UPDATE SKIP LOCKED
), receipts AS (
 INSERT INTO hf.mock_notifications(event,target_department,audience)
 SELECT seq,coalesce(target_department,dept),CASE WHEN kind LIKE '%REMINDER%' AND kind <> 'URGENT_REMINDER_REVIEW' THEN 'CITIZEN'
 WHEN kind IN ('TASK_CREATED','TASK_TRANSFERRED') THEN 'DUTY_OFFICER'
 WHEN kind IN ('SENIOR_LOOP_ALERT','URGENT_REMINDER_REVIEW') OR lvl>=2 THEN 'SENIOR_OFFICER'
 WHEN lvl=1 THEN 'SUPERVISOR' ELSE 'DUTY_OFFICER' END
 FROM hf.events JOIN batch ON event=seq
 ON CONFLICT DO NOTHING
)
UPDATE hf.outbox SET sent=now(),attempts=attempts+1 FROM batch WHERE hf.outbox.event=batch.event;
"""


def apply(connection, *, grants=False):
    if not connection.in_transaction():
        raise RuntimeError("An explicit migration transaction is required")
    connection.exec_driver_sql("SELECT pg_advisory_xact_lock(784593433)")
    connection.exec_driver_sql(SCHEMA, execution_options={"no_parameters": True})
    if grants:
        connection.exec_driver_sql(GRANTS, execution_options={"no_parameters": True})
    connection.exec_driver_sql("SET LOCAL search_path TO DEFAULT")


def upgrade():
    apply(op.get_bind(), grants=True)


def dispatch(engine):
    with engine.begin() as conn:
        return conn.exec_driver_sql(
            DISPATCH, execution_options={"no_parameters": True}
        ).rowcount
