from typing import Literal, Annotated
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, field_validator
from .policy import TOWNS


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_min_length=1, str_max_length=4000
    )

    @field_validator("*", mode="before")
    @classmethod
    def clean(cls, x):
        def safe(v):
            if isinstance(v, str):
                return "\x00" not in v and not any(
                    0xD800 <= ord(ch) <= 0xDFFF for ch in v
                )
            if isinstance(v, dict):
                return all(safe(k) and safe(w) for k, w in v.items())
            if isinstance(v, list):
                return all(safe(w) for w in v)
            return True

        if not safe(x):
            raise ValueError("invalid character")
        return x


Key = Annotated[str, Field(pattern="^[a-z][a-z0-9_]{0,47}$")]
Answers = Annotated[
    dict[
        Key,
        Annotated[str, Field(max_length=500, strict=True)]
        | Annotated[bool, Field(strict=True)]
        | Annotated[int, Field(strict=True, ge=-1000000, le=1000000)],
    ],
    Field(max_length=32, strict=True),
]


class Draft(Input):
    report: str = Field(default="", min_length=0, max_length=4000)
    answers: Answers = {}


class Submit(Draft):
    report: str = Field(..., min_length=1, max_length=4000)
    category_id: str = Field(pattern="^C[0-9]{3}$")
    taluka: Literal[*TOWNS]
    locality: str = Field(max_length=120)
    draft_id: UUID | None = None


class Revision(Input):
    rev: int = Field(gt=0, strict=True)


class Answer(Revision):
    answers: Answers


class Task(Revision):
    title: str = Field(max_length=160)
    department_id: str = Field(pattern="^D[0-9]{3}$")
    due: AwareDatetime
    depends_on: list[UUID] = Field(default=[], max_length=32)


class Move(Revision):
    department_id: str = Field(pattern="^D[0-9]{3}$")
    reason: Literal["JURISDICTION", "SPECIALIST", "SENIOR_ASSIGNMENT"]


class Step(Revision):
    stage: Literal["IN_PROGRESS", "DONE"]


class Evidence(Revision):
    before_id: UUID | None = None
    after_id: UUID | None = None
    note: str | None = None


class Review(Revision):
    decision: Literal["APPROVED", "REJECTED"]
    reason: str = Field(max_length=500)


class Clock(Input):
    advance_hours: int = Field(ge=0, le=8760)
    reset: bool = False


class Problem(BaseModel):
    detail: str


class Case(BaseModel):
    id: str
    rev: int
    submitted: datetime
    v: int
    cat: str
    dept: str
    taluka: str
    due: datetime
    deadline: datetime | None
    lvl: int
    state: str
    review: bool
    protected: bool
    missing: list[str]


class Event(BaseModel):
    task_id: UUID | None
    target_department: str | None
    seq: int
    at: datetime
    kind: str
    v: int
    dept: str
    lvl: int
    deadline: datetime | None
    previous_deadline: datetime | None
    due: datetime
    rev: int


class Saved(Draft):
    id: UUID
    rev: int


class Work(BaseModel):
    id: UUID
    cid: str
    dept: str
    title: str
    due: datetime
    stage: str
    depends_on: list[UUID]
    rev: int


class Proof(BaseModel):
    id: UUID
    cid: str
    flags: list[str]
    decision: str
    cycle: int
    v: int
    rev: int


class FieldDef(BaseModel):
    prompt: str
    kind: str
    rule: str


class Category(BaseModel):
    label: str
    required: list[str]
    mode: str


class Snapshot(BaseModel):
    v: int
    fields: dict[str, FieldDef]
    categories: dict[str, Category]
    departments: dict[str, str]


class Result(BaseModel):
    count: int


class Activation(BaseModel):
    active: int
    noop: bool
    changed: int


class Issue(BaseModel):
    file: str
    row: int
    cause: str


class Rejected(BaseModel):
    detail: list[Issue] | str


class Log(BaseModel):
    seq: int
    at: datetime
    kind: str
    detail: list[Issue] | None


class Version(BaseModel):
    v: int
    digest: str
    activated: datetime


class History(BaseModel):
    versions: list[Version]
    rejected: list[Log]


class Advice(BaseModel):
    category_id: str | None
    needs_confirmation: Literal[True] = True


class Citation(BaseModel):
    id: str
    submitted: datetime
    cat: str


class Cluster(BaseModel):
    taluka: str
    locality: str
    pattern: str
    cites: list[Citation]
    uncertainty: str
    proposal: str


class EditDraft(Draft, Revision):
    pass


class TransferRecord(BaseModel):
    seq: int
    src: str
    dst: str
    reason: str
    blocked: bool


class Owner(BaseModel):
    role: Literal["DUTY_OFFICER", "SUPERVISOR", "SENIOR_OFFICER"]
    department: str
    taluka: str
    intervention: bool
