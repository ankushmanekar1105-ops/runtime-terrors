"""Explicit normalized inputs from the host. No guesses about the host ORM names."""

from datetime import timedelta
from uuid import uuid5, NAMESPACE_URL
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
import hashlib, json


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1)


class Department(Strict):
    id: str
    name: str
    mock_id: str = Field(pattern=r"^MOCK-[A-Za-z0-9_-]+$")


class Category(Strict):
    id: str
    label: str
    dept: str
    days: int = Field(gt=0)
    priority: str
    sensitive: bool
    hidden: bool
    auto_ok: bool


class OpenCase(Strict):
    id: str
    citizen: str
    submitted: AwareDatetime
    cat: str
    taluka: str
    locality: str
    dept: str
    due: AwareDatetime
    deadline: AwareDatetime | None
    lvl: int = Field(ge=0, le=3)
    review: bool
    protected: bool
    report: str
    answers: dict
    missing: list[str]
    remind: AwareDatetime | None


def load_v1(conn, meta, *, actor, departments, categories, open_cases):
    """Run once under engine.begin() with a migration identity and paused legacy writes."""
    if not conn.in_transaction():
        raise RuntimeError("Use engine.begin()")

    def t(name):
        return meta.tables["hf." + name]

    cfg = t("config")
    if conn.scalar(select(cfg.c.active).with_for_update()) is not None:
        raise RuntimeError("Snapshot already active")
    if not departments or not categories:
        raise ValueError("V1 configuration required")
    index = {c.id: c for c in categories}
    snapshot = [
        [r.model_dump() for r in sorted(rows, key=lambda x: x.id)]
        for rows in (departments, categories)
    ]
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    conn.execute(t("versions").insert().values(v=1, digest=digest, actor=actor))
    conn.execute(
        t("departments").insert(), [dict(v=1, **d.model_dump()) for d in departments]
    )
    conn.execute(
        t("categories").insert(),
        [
            dict(v=1, mode="legacy", sup=24, sen=12, **c.model_dump())
            for c in categories
        ],
    )
    count = 0
    for row in open_cases:
        c = index[row.cat]
        if (row.deadline is None) != (row.lvl == 3):
            raise ValueError("Check escalation deadline")
        protected = c.sensitive or c.hidden or row.protected
        values = row.model_dump(exclude={"report", "answers", "protected", "review"})
        conn.execute(
            t("cases")
            .insert()
            .values(
                **values,
                v=1,
                retry=uuid5(NAMESPACE_URL, "runtime-terrors/v1/" + row.id),
                fingerprint="legacy",
                protected=protected,
                review=protected or row.review or not c.auto_ok,
            )
        )
        conn.execute(
            t("private_reports")
            .insert()
            .values(cid=row.id, report=row.report, answers=row.answers)
        )
        conn.execute(
            t("events")
            .insert()
            .values(
                cid=row.id,
                actor=actor,
                kind="V1_IMPORTED",
                at=row.submitted,
                v=1,
                dept=row.dept,
                lvl=row.lvl,
                deadline=row.deadline,
                due=row.due,
                rev=1,
            )
        )
        count += 1
    conn.execute(cfg.update().values(active=1))
    return count
