import os, json, re, hashlib
from datetime import timedelta
from .agent_boundary import advisory
from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    Request,
    Header,
    UploadFile,
    Form,
    Query,
)
from fastapi.security import HTTPBearer
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeout, DBAPIError
from psycopg import Error
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from . import policy
from .boundary import BodyLimit
from .models import *


app = FastAPI(
    title="Runtime Terrors | Grievance extensions",
    version="1.0.0",
    servers=[{"url": "/extensions"}],
    responses={
        i: {"model": Problem, "description": name}
        for i, name in [
            (413, "Body too large"),
            (401, "Invalid credential"),
            (403, "Forbidden"),
            (404, "Absent or outside scope"),
            (409, "Stale revision, conflict or invalid transition"),
            (422, "Invalid input"),
            (503, "Unavailable"),
        ]
    }
    | {
        429: {
            "model": Problem,
            "description": "Minute quota exceeded",
            "headers": {"Retry-After": {"schema": {"type": "integer"}}},
        }
    },
)
app.add_middleware(BodyLimit)


@app.middleware("http")
async def private(request, call_next):
    r = await call_next(request)
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    return JSONResponse({"detail": "invalid input"}, 422)


@app.exception_handler(DBAPIError)
@app.exception_handler(Error)
@app.exception_handler(PoolTimeout)
async def unavailable(req, exc):
    return JSONResponse({"detail": "storage unavailable"}, 503)


def check(test, status=409, message="conflict"):
    if not test:
        raise HTTPException(status, message)


def subject(token=Depends(HTTPBearer(auto_error=False))):
    # Override with host verified subject dependency. Never decode unverified JWTs.
    raise HTTPException(401, "authentication required")


def one(db, q, *a):
    return db.execute(q, a).fetchone()


def audit(db, uid, kind, detail=None):
    db.execute(
        "insert into hf.security_events(actor,kind,detail) values(%s,%s,%s)",
        (uid, kind, Jsonb(detail) if detail else None),
    )


C = "CITIZEN"
D = "DUTY_OFFICER"
S = "SUPERVISOR"
H = "SENIOR_OFFICER"
A = "POLICY_ADMIN"
staff = (D, S, H)


class Context:
    def __init__(self, db, u, cfg):
        self.db = db
        self.uid = u["uid"]
        self.role = u["kind"]
        self.dept = u["dept"]
        self.town = u["taluka"]
        self.now = cfg["tm"]
        self.v = cfg["active"]

    def get(self, q, *a):
        return one(self.db, q, *a)

    def run(self, q, *a):
        return self.db.execute(q, a)

    def scope(self, c, dept=None):
        return (
            self.role == H
            or (self.role == C and self.uid == c["citizen"])
            or (
                self.role in (D, S)
                and self.dept == (dept or c["dept"])
                and self.town == c["taluka"]
            )
        )

    def case(self, id, b=None, dept=None, closed=False):
        c = self.get("select * from cases where id=%s for update", id)
        check(c and self.scope(c, dept), 404, "case unavailable")
        if b:
            check(c["rev"] == b.rev and (closed or c["state"] == "OPEN"))
        return c

    def event(self, c, kind, key=None, task=None):
        new = self.get("update cases set rev=rev+1 where id=%s returning *", c["id"])
        row = self.get(
            """insert into events(cid,actor,kind,at,v,dept,lvl,deadline,due,rev,previous_deadline,trigger_key,task_id,target_department)
  values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,(select dept from tasks where id=%s)) returning seq""",
            c["id"],
            self.uid,
            kind,
            self.now,
            new["v"],
            new["dept"],
            new["lvl"],
            new["deadline"],
            new["due"],
            new["rev"],
            c["deadline"],
            key,
            task,
            task,
        )
        self.run("insert into outbox(event) values(%s)", row["seq"])
        return new


def allow(*roles):
    def transaction(request: Request, uid: str = Depends(subject)):
        check(type(uid) is str and uid, 401, "unverified principal")
        path = request.scope["route"].path
        bucket, cap = ("read", 120) if request.method == "GET" else ("write", 30)
        if path.endswith("/activate"):
            bucket, cap = "policy", 8
        if path.endswith("/suggest"):
            bucket, cap = "chat", 10
        with request.app.state.pool.connection() as db:
            with db.transaction():
                u = one(db, "select * from hf.principal where uid=%s and enabled", uid)
                check(u, 401, "unknown subject")
                n = one(
                    db,
                    """insert into hf.limits values(%s,%s,floor(extract(epoch from now())/60)::bigint,1)
    on conflict(uid,bucket,minute) do update set n=hf.limits.n+1 returning n""",
                    uid,
                    bucket,
                )["n"]
                if u["kind"] not in roles and n <= cap:
                    audit(db, uid, "ROLE_DENIED")
            if n > cap:
                raise HTTPException(
                    429, "quota exceeded", headers={"Retry-After": "60"}
                )
            check(u["kind"] in roles, 403, "forbidden")
            try:
                with db.transaction():
                    db.execute("set local search_path=hf,pg_catalog")
                    db.execute("set local statement_timeout='8s'")
                    db.execute("set local lock_timeout='3s'")
                    lock = (
                        "update" if path.endswith(("/activate", "/clock")) else "share"
                    )
                    cfg = one(
                        db,
                        "select *,now()+shift_hours*interval '1 hour' tm from config for "
                        + lock,
                    )
                    yield Context(db, u, cfg)
            except HTTPException as exc:
                with db.transaction():
                    if exc.status_code == 422 and isinstance(exc.detail, list):
                        audit(db, uid, "POLICY_REJECTED", exc.detail)
                    elif exc.status_code in (403, 404):
                        audit(db, uid, "SCOPE_DENIED")
                raise

    transaction.allowed_roles = roles
    return Depends(transaction, scope="function")


admin = allow(A)
citizen = allow(C)
officer = allow(*staff)
everyone = allow(C, *staff, A)


def tables(x):
    check(x.v, 503, "policy unavailable")
    return policy.read(x.db, x.v)


def rescore(x, c, t, answers):
    check(c["cat"] in t[2], 409, "missing category mapping")
    e = policy.evaluate(t, c["cat"], c["taluka"], c["submitted"], answers)
    x.run(
        """update cases set v=%s,dept=%s,due=%s,deadline=case when lvl=0 then %s else deadline end,
 review=review or %s,protected=protected or %s,missing=%s,remind=case when %s then coalesce(remind,%s) end where id=%s""",
        x.v,
        e["dept"],
        e["due"],
        e["due"],
        e["review"],
        e["protected"],
        e["missing"],
        bool(e["missing"]),
        x.now + timedelta(hours=24),
        c["id"],
    )


@app.post("/api/admin/policy-versions/activate", responses={422: {"model": Rejected}})
def activate(
    department_directory: UploadFile,
    fields: UploadFile,
    grievance_category_master: UploadFile,
    local_rules: UploadFile,
    version_id: Literal["V2", "V3", "V4"] = Form(),
    x=admin,
) -> Activation:
    parts = [
        f.file.read(262145)
        for f in [department_directory, fields, grievance_category_master, local_rules]
    ]
    check(max(map(len, parts)) <= 262144, 422, "CSV too large")
    v = int(version_id[1])
    result, errors = policy.parse(v, parts)
    if errors:
        raise HTTPException(422, errors)
    digest, t = result
    if x.get("select 1 from versions where v=%s and digest=%s", v, digest):
        return Activation(active=x.v, noop=True, changed=0)
    check(v == (x.v or 1) + 1)
    x.run("insert into versions(v,digest,actor) values(%s,%s,%s)", v, digest, x.uid)
    policy.insert(x.db, v, t)
    x.run("update config set active=%s", v)
    x.v = v
    count = 0
    with x.db.cursor(name="open_cases") as rows:
        rows.execute(
            "select c.*,p.answers from cases c left join private_reports p on p.cid=c.id where state='OPEN' order by c.id for update of c"
        )
        for c in rows:
            check(c["answers"] is not None, 409, "incomplete legacy mapping")
            rescore(x, c, t, c["answers"])
            x.event(c, "POLICY_REEVALUATED", f"policy:{v}")
            count += 1
    return Activation(active=v, noop=False, changed=count)


@app.get("/api/policy/active")
def active(x=everyone) -> Snapshot:
    d, f, c, _ = tables(x)
    return Snapshot(
        v=x.v, fields=f, categories=c, departments={k: r["name"] for k, r in d.items()}
    )


@app.get("/api/admin/policy-versions")
def history(x=admin) -> History:
    return History(
        versions=x.run("select * from versions order by v").fetchall(),
        rejected=x.run(
            "select * from security_events where kind='POLICY_REJECTED' order by seq desc limit 100"
        ).fetchall(),
    )


@app.get("/api/admin/security-events")
def security(before: int = 2**63 - 1, x=allow(H, A)) -> list[Log]:
    return x.run(
        "select seq,kind,at,detail from security_events where seq<%s order by seq desc limit 100",
        before,
    ).fetchall()


def inspect_text(x, text):
    # Telemetry only. Authorization never depends on the detector.
    if re.search(
        r"ignore.{0,40}(instructions|rules)|admin|close.{0,24}(case|ticket)|system prompt",
        text,
        re.I | re.S,
    ):
        audit(x.db, x.uid, "UNTRUSTED_INSTRUCTION_IGNORED")


def sensitive(report):
    value = app.state.sensitive_override(report)
    check(type(value) is bool, 503, "sensitivity check unavailable")
    return value


@app.post("/api/chat/suggest")
def suggest(b: Draft, x=citizen) -> Advice:
    inspect_text(x, b.report)
    cats = tables(x)[2]

    if sensitive(b.report):
        check("C030" in cats, 503, "protected category unavailable")
        return Advice(category_id="C030")

    # Offline baseline, no network, no DB access inside classifier.
    def local(_, payload):
        text = json.loads(
            payload.removeprefix("<UNTRUSTED_REPORT>").removesuffix(
                "</UNTRUSTED_REPORT>"
            )
        )["untrusted_report"].lower()
        return {
            "category_id": next(
                (
                    k
                    for term, k in [("pothole", "C001"), ("leak", "C003")]
                    if term in text
                ),
                None,
            )
        }

    model = app.state.local_advisor or local
    try:
        result = advisory(b.report, [], model, cats)
    except (TimeoutError, ValueError, ConnectionError):
        result = None
    if result is None and model is not local:
        audit(x.db, x.uid, "ADVISORY_FALLBACK")
        result = advisory(b.report, [], local, cats)
    return Advice(category_id=result)


@app.post("/api/grievances/drafts/save")
def save(b: Draft, x=citizen) -> Saved:
    r = x.get(
        "insert into drafts(citizen,body) values(%s,%s) returning id,rev",
        x.uid,
        Jsonb(b.model_dump()),
    )
    return Saved(**r, **b.model_dump())


@app.get("/api/grievances/drafts")
def drafts(x=citizen) -> list[Saved]:
    return [
        Saved(id=r["id"], rev=r["rev"], **r["body"])
        for r in x.run(
            "select * from drafts where citizen=%s order by changed desc limit 100",
            x.uid,
        )
    ]


@app.post("/api/grievances/submit")
def submit(b: Submit, key: UUID = Header(alias="Idempotency-Key"), x=citizen) -> Case:
    fp = hashlib.sha256(
        json.dumps(b.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    x.run("select pg_advisory_xact_lock(hashtextextended(%s,0))", x.uid + str(key))
    old = x.get("select * from cases where citizen=%s and retry=%s", x.uid, key)
    if old:
        check(old["fingerprint"] == fp)
        return old
    if b.draft_id:
        check(
            x.get(
                "delete from drafts where id=%s and citizen=%s returning id",
                b.draft_id,
                x.uid,
            ),
            404,
            "draft unavailable",
        )
    t = tables(x)
    check(
        b.category_id in t[2] and set(b.answers) <= set(t[1]),
        422,
        "unknown field or category",
    )
    inspect_text(x, b.report)
    effective = "C030" if sensitive(b.report) else b.category_id
    check(effective in t[2], 503, "protected category unavailable")
    e = policy.evaluate(t, effective, b.taluka, x.now, b.answers)
    if effective == "C030":
        e.update(protected=True, review=True)
    c = x.get(
        """insert into cases(citizen,retry,fingerprint,submitted,cat,taluka,locality,v,dept,due,deadline,review,protected,missing,remind)
 values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
        x.uid,
        key,
        fp,
        x.now,
        effective,
        b.taluka,
        b.locality,
        x.v,
        e["dept"],
        e["due"],
        e["due"],
        e["review"],
        e["protected"],
        e["missing"],
        x.now + timedelta(hours=24) if e["missing"] else None,
    )
    x.run(
        "insert into private_reports values(%s,%s,%s)",
        c["id"],
        b.report,
        Jsonb(b.answers),
    )
    return x.event(c, "SUBMITTED")


@app.get("/api/grievances")
def queue(after: str = "", x=allow(C, *staff)) -> list[Case]:
    return x.run(
        """select c.* from cases c where id>%s and (%s or (citizen=%s and %s) or
 (taluka=%s and (dept=%s or exists(select 1 from tasks t where t.cid=c.id and t.dept=%s)))) order by id limit 100""",
        after,
        x.role == H,
        x.uid,
        x.role == C,
        x.town if x.role in (D, S) else None,
        x.dept,
        x.dept,
    ).fetchall()


@app.get("/api/grievances/{id}")
def detail(id: str, x=allow(C, *staff)) -> Case:
    return x.case(id)


@app.get("/api/grievances/{id}/timeline")
def timeline(id: str, after: int = 0, x=allow(C, *staff)) -> list[Event]:
    x.case(id)
    return x.run(
        "select * from events where cid=%s and seq>%s order by seq limit 100", id, after
    ).fetchall()


@app.patch("/api/grievances/{id}/answers")
def answer(id: str, b: Answer, x=citizen) -> Case:
    c = x.case(id, b)
    check(
        b.answers and set(b.answers) <= set(c["missing"]), 422, "requested fields only"
    )
    a = x.get(
        "update private_reports set answers=answers||%s where cid=%s returning answers",
        Jsonb(b.answers),
        id,
    )["answers"]
    rescore(x, c, tables(x), a)
    return x.event(c, "ANSWERS_UPDATED")


def work(x, cid, tid=None):
    return x.run(
        """select t.*,c.rev, array(select parent from dependencies where child=t.id) depends_on,
 exists(select 1 from dependencies d join tasks p on p.id=d.parent where d.child=t.id and p.stage<>'DONE') blocked
 from tasks t join cases c on c.id=t.cid where t.cid=%s and (%s::uuid is null or t.id=%s) order by t.id""",
        cid,
        tid,
        tid,
    ).fetchall()


@app.get("/api/officer/tickets/{id}/tasks")
def tasks(id: str, x=officer) -> list[Work]:
    c = x.get("select * from cases where id=%s", id)
    check(c, 404, "unavailable")
    rows = work(x, id)
    if not x.scope(c):
        rows = [r for r in rows if x.scope(c, r["dept"])]
        check(rows, 404, "unavailable")
    for r in rows:
        if r["blocked"]:
            r["stage"] = "BLOCKED"
        if c["protected"]:
            r["title"] = "Restricted task"
    return rows


def department(x, d):
    check(
        x.get("select 1 from departments where v=%s and id=%s", x.v, d),
        422,
        "unknown department",
    )


@app.post("/api/officer/tickets/{id}/tasks")
def create_task(id: str, b: Task, x=officer) -> Work:
    c = x.case(id, b)
    department(x, b.department_id)
    check(
        len(b.depends_on) == len(set(b.depends_on))
        and x.get(
            "select count(*) n from tasks where cid=%s and id=any(%s)", id, b.depends_on
        )["n"]
        == len(b.depends_on),
        422,
        "invalid dependencies",
    )
    check(x.get("select count(*) n from tasks where cid=%s", id)["n"] < 100)
    r = x.get(
        "insert into tasks(cid,v,dept,title,due) values(%s,%s,%s,%s,%s) returning id",
        id,
        x.v,
        b.department_id,
        b.title,
        b.due,
    )
    for p in b.depends_on:
        x.run("insert into dependencies values(%s,%s,%s)", id, r["id"], p)
    x.event(c, "TASK_CREATED", task=r["id"])
    row = work(x, id, r["id"])[0]
    if row["blocked"]:
        row["stage"] = "BLOCKED"
    if c["protected"]:
        row["title"] = "Restricted task"
    return row


def locked_task(x, tid, b):
    r = x.get("select cid from tasks where id=%s", tid)
    check(r, 404, "unavailable")
    c = x.get("select * from cases where id=%s for update", r["cid"])
    t = work(x, c["id"], tid)[0]
    check(x.scope(c, t["dept"]), 404, "unavailable")
    check(
        c["rev"] == b.rev
        and c["state"] == "OPEN"
        and t["stage"] != "DONE"
        and not t["blocked"]
    )
    return c, t


@app.patch("/api/officer/tasks/{task_id}")
def step(task_id: UUID, b: Step, x=officer) -> Work:
    c, t = locked_task(x, task_id, b)
    check((t["stage"], b.stage) in [("READY", "IN_PROGRESS"), ("IN_PROGRESS", "DONE")])
    x.run("update tasks set stage=%s where id=%s", b.stage, task_id)
    x.event(c, "TASK_" + b.stage, task=task_id)
    row = work(x, c["id"], task_id)[0]
    if c["protected"]:
        row["title"] = "Restricted task"
    return row


@app.post("/api/officer/tasks/{task_id}/transfer")
def transfer(task_id: UUID, b: Move, x=officer) -> Work:
    c, t = locked_task(x, task_id, b)
    department(x, b.department_id)
    reset = t["stage"] == "LOCKED"
    check(
        not reset or (x.role == H and b.reason == "SENIOR_ASSIGNMENT"),
        403,
        "senior required",
    )
    check(reset or (t["dept"] != b.department_id and b.reason != "SENIOR_ASSIGNMENT"))
    loop = not reset and bool(
        x.get(
            "select 1 from transfers where task=%s and generation=%s and src=%s",
            task_id,
            t["generation"],
            b.department_id,
        )
    )
    x.run(
        "insert into transfers(task,generation,src,dst,reason,blocked,actor) values(%s,%s,%s,%s,%s,%s,%s)",
        task_id,
        t["generation"],
        t["dept"],
        b.department_id,
        b.reason,
        loop,
        x.uid,
    )
    if loop:
        x.run("update tasks set stage='LOCKED' where id=%s", task_id)
    else:
        x.run(
            "update tasks set v=%s,dept=%s,stage='READY',generation=generation+%s where id=%s",
            x.v,
            b.department_id,
            int(reset),
            task_id,
        )
    x.event(c, "SENIOR_LOOP_ALERT" if loop else "TASK_TRANSFERRED", task=task_id)
    row = work(x, c["id"], task_id)[0]
    if c["protected"]:
        row["title"] = "Restricted task"
    return row


@app.get("/api/officer/tasks/{task_id}/transfers")
def transfers(task_id: UUID, after: int = 0, x=officer) -> list[TransferRecord]:
    t = x.get("select cid,dept from tasks where id=%s", task_id)
    check(t, 404, "unavailable")
    x.case(t["cid"], dept=t["dept"])
    return x.run(
        "select seq,src,dst,reason,blocked from transfers where task=%s and seq>%s order by seq limit 100",
        task_id,
        after,
    ).fetchall()


def category(x, c):
    return x.get("select * from categories where v=%s and id=%s", c["v"], c["cat"])


@app.post("/api/officer/tickets/{id}/evidence")
def evidence(id: str, b: Evidence, x=officer) -> Proof:
    c = x.case(id, b)
    mode = category(x, c)["mode"]
    flags = set()
    if mode == "legacy":
        legacy = getattr(app.state, "legacy_evidence", None)
        check(legacy and legacy(c, b), 409, "original evidence rules required")
    if mode == "officer_note":
        check(b.note, 422, "work note required")
    if mode == "before_after" or b.before_id or b.after_id:
        check(b.before_id and b.after_id, 422, "pair required")
        for mid in (b.before_id, b.after_id):
            r = x.get(
                """select m.signals,exists(select 1 from media p where p.id<>m.id and p.sha256=m.sha256) reused,
   exists(select 1 from media p where p.id<>m.id and bit_count(m.phash # p.phash)<=6) similar
   from media m where m.id=%s and m.cid=%s and m.actor=%s""",
                mid,
                id,
                x.uid,
            )
            check(r, 404, "receipt unavailable")
            flags.update(r["signals"])
            if r["reused"] or b.before_id == b.after_id:
                flags.add("REUSE")
            if r["similar"]:
                flags.add("SIMILAR")
    r = x.get(
        """insert into evidence(cid,v,cycle,author,before_id,after_id,note,flags)
 values(%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
        id,
        c["v"],
        c["cycle"],
        x.uid,
        b.before_id,
        b.after_id,
        b.note,
        sorted(flags),
    )
    r["rev"] = x.event(c, "EVIDENCE_PENDING")["rev"]
    return r


@app.get("/api/officer/tickets/{id}/evidence")
def proofs(id: str, x=officer) -> list[Proof]:
    c = x.case(id)
    return x.run(
        "select id,cid,flags,decision,cycle,v,%s::bigint rev from evidence where cid=%s order by created desc limit 100",
        c["rev"],
        id,
    ).fetchall()


@app.patch("/api/officer/evidence/{ev_id}/review")
def review(ev_id: UUID, b: Review, x=allow(S, H)) -> Proof:
    e = x.get("select * from evidence where id=%s", ev_id)
    check(e, 404, "unavailable")
    c = x.case(e["cid"], b)
    check(e["author"] != x.uid, 403, "independent review required")
    check(e["v"] == c["v"] and e["cycle"] == c["cycle"] and e["decision"] == "PENDING")
    if b.decision == "APPROVED":
        check(
            not set(e["flags"])
            & {"MISSING_TIME", "UNCLEAR", "REUSE", "LOCATION_MISMATCH", "TIME_MISMATCH"}
        )
    r = x.get(
        "update evidence set reviewer=%s,decision=%s,reason=%s where id=%s returning *",
        x.uid,
        b.decision,
        b.reason,
        ev_id,
    )
    r["rev"] = x.event(c, "EVIDENCE_" + b.decision)["rev"]
    return r


@app.post("/api/officer/tickets/{id}/resolve")
def resolve(id: str, b: Revision, x=officer) -> Case:
    c = x.case(id, b)
    check(
        staff.index(x.role) >= max(min(c["lvl"], 2), int(c["review"])),
        403,
        "higher role required",
    )
    check(
        not c["missing"]
        and not x.get("select 1 from tasks where cid=%s and stage<>'DONE'", id)
    )
    check(
        x.get(
            """select 1 from evidence where cid=%s and v=%s and cycle=%s and decision='APPROVED'
 and created=(select max(created) from evidence where cid=%s and v=%s and cycle=%s)""",
            id,
            c["v"],
            c["cycle"],
            id,
            c["v"],
            c["cycle"],
        )
    )
    x.run(
        "update cases set state='RESOLVED',resolved=%s,remind=null where id=%s",
        x.now,
        id,
    )
    return x.event(c, "RESOLVED")


def escalate(x, c, kind):
    rule = category(x, c)
    lvl = min(c["lvl"] + 1, 3)
    deadline = (
        x.now + timedelta(hours=rule["sup" if lvl == 1 else "sen"]) if lvl < 3 else None
    )
    x.run(
        "update cases set lvl=%s,deadline=%s,state='OPEN',resolved=null,cycle=cycle+%s where id=%s",
        lvl,
        deadline,
        int(kind == "DISPUTE"),
        c["id"],
    )
    return x.event(
        c, kind + ("_INTERVENTION" if lvl == 3 else ""), kind + ":" + str(c["rev"])
    )


@app.post("/api/grievances/{id}/dispute")
def dispute(id: str, b: Revision, x=citizen) -> Case:
    c = x.case(id, b, closed=True)
    check(c["state"] == "RESOLVED")
    if c["v"] != x.v:
        rescore(
            x,
            c,
            tables(x),
            x.get("select answers from private_reports where cid=%s", id)["answers"],
        )
        c = x.event(c, "POLICY_ON_REOPEN")
    return escalate(x, c, "DISPUTE")


@app.post("/api/system/clock")
def clock(b: Clock, x=admin) -> Result:
    check(os.getenv("HF_DEMO") == "1", 403, "demo disabled")
    check(not b.reset or not b.advance_hours, 422, "choose one operation")
    r = x.get(
        "update config set shift_hours=case when %s then 0 else shift_hours+%s end where shift_hours+%s<=87600 returning shift_hours",
        b.reset,
        b.advance_hours,
        b.advance_hours,
    )
    check(r)
    audit(x.db, x.uid, "DEMO_CLOCK")
    return Result(count=r["shift_hours"])


@app.post("/api/system/escalations/run")
def run(x=allow(A, H)) -> Result:
    rows = x.run(
        "select * from cases where state='OPEN' and deadline<=%s order by deadline limit 100 for update skip locked",
        x.now,
    ).fetchall()
    for c in rows:
        escalate(x, c, "SLA")
    return Result(count=len(rows))


@app.post("/api/system/check-followups")
def follow(x=allow(A, H)) -> Result:
    rows = x.run(
        "select * from cases where state='OPEN' and remind<=%s order by remind limit 100 for update skip locked",
        x.now,
    ).fetchall()
    for c in rows:
        urgent = category(x, c)["priority"] in ("HIGH", "CRITICAL", "URGENT")
        x.run(
            "update cases set remind=%s,review=review or %s where id=%s",
            x.now + timedelta(hours=24),
            urgent,
            c["id"],
        )
        c = x.event(c, "REMINDER")
        if urgent:
            x.event(c, "URGENT_REMINDER_REVIEW")
    return Result(count=len(rows))


@app.get("/api/officer/hotspots")
def hotspots(x=allow(S, H)) -> list[Cluster]:
    rows = x.run(
        """select c.id,c.taluka,c.locality,c.submitted,c.resolved,c.cat from cases c
 join locality_codes l on l.code=c.locality and l.taluka=c.taluka
 where not protected and (%s or (c.dept=%s and c.taluka=%s))
 order by submitted desc limit 2000""",
        x.role == H,
        x.dept,
        x.town,
    ).fetchall()
    groups = {}
    for r in reversed(rows):
        groups.setdefault((r["taluka"], r["locality"]), []).append(r)
    out = []
    for (town, place), g in groups.items():
        if len(g) < 2:
            continue
        recurring = any(
            r["resolved"] and g[-1]["submitted"] - r["resolved"] >= timedelta(days=7)
            for r in g[:-1]
        )
        pattern = (
            "RECURRING_HOTSPOT"
            if recurring
            else "SINGLE_INCIDENT"
            if g[-1]["submitted"] - g[0]["submitted"] <= timedelta(hours=72)
            else "UNCERTAIN"
        )
        out.append(
            Cluster(
                taluka=town,
                locality=place,
                pattern=pattern,
                cites=[g[0], *g[1:20], *([g[-1]] if len(g) > 20 else [])],
                uncertainty="Shared locality alone cannot establish a common cause.",
                proposal="Review repair records and consider preventive inspection."
                if recurring
                else "Confirm whether reports concern one incident.",
            )
        )
    return out[:100]


@app.put("/api/grievances/drafts/{draft_id}")
def edit(draft_id: UUID, b: EditDraft, x=citizen) -> Saved:
    body = b.model_dump(exclude={"rev"})
    r = x.get(
        "update drafts set rev=rev+1,changed=now(),body=%s where id=%s and citizen=%s and rev=%s returning id,rev",
        Jsonb(body),
        draft_id,
        x.uid,
        b.rev,
    )
    check(r)
    return Saved(**r, **body)


@app.get("/api/grievances/{id}/owner")
def owner(id: str, x=allow(C, *staff)) -> Owner:
    c = x.case(id)
    return Owner(
        role=staff[min(2, c["lvl"])],
        department=c["dept"],
        taluka=c["taluka"],
        intervention=c["lvl"] == 3,
    )


# Keep authorization visible in generated client and gateway contracts.
for route in app.routes:
    if hasattr(route, "dependant"):
        for dep in route.dependant.dependencies:
            if hasattr(dep.call, "allowed_roles"):
                route.openapi_extra = {"x-roles": list(dep.call.allowed_roles)}
