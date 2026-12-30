import csv, io, re, hashlib
from datetime import timedelta

FILES = ["department_directory", "fields", "grievance_category_master", "local_rules"]
TOWNS = "Nanded Ardhapur Mudkhed Bhokar Biloli Degloor Kandhar Loha Naigaon Hadgaon Kinwat Mahur Dharmabad Umri Himayatnagar Mukhed".split()


def require(test, msg):
    if not test:
        raise ValueError(msg)


def positive(x):
    require(bool(re.fullmatch("[1-9][0-9]{0,3}", x)), "invalid positive duration")
    return int(x)


def flag(x):
    require(x in ("True", "False"), "invalid boolean")
    return x == "True"


def parse(v, parts):
    tables = [{} for _ in FILES]
    departments, fields, cats, local = tables
    errors = []
    h = hashlib.sha256()
    for i, (name, data) in enumerate(zip(FILES, parts, strict=True)):
        h.update(len(data).to_bytes(8, "big") + data)
        n = 1
        try:
            reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
            headers = reader.fieldnames or []
            require(len(headers) == len(set(headers)) and headers, "bad headers")
            for n, r in enumerate(reader, 2):
                try:
                    require(
                        None not in r
                        and all(
                            x is not None and len(x) <= 2048 and "\0" not in x
                            for x in r.values()
                        ),
                        "malformed row",
                    )
                    key = r[
                        ["department_id", "field_id", "category_id", "category_id"][i]
                    ]
                    if i == 3:
                        require(r["taluka"] in TOWNS, "unknown taluka")
                        key = (key, r["taluka"])
                    else:
                        require(
                            re.fullmatch(
                                ["D[0-9]{3}", "[a-z][a-z0-9_]{0,47}", "C[0-9]{3}"][i],
                                key,
                            ),
                            "bad identifier",
                        )
                    require(key not in tables[i], "duplicate key")
                    if i == 0:
                        require(
                            not flag(r["is_real_contact"])
                            and r["mock_webhook_id"] == "MOCK-WEBHOOK-" + key,
                            "mock contacts only",
                        )
                        value = dict(
                            name=r["department_name"], mock_id=r["mock_webhook_id"]
                        )
                    elif i == 1:
                        k, s = r["type"], r["constraint"]
                        if k == "integer":
                            require(
                                re.fullmatch(r"-?\d{1,9}\.\.-?\d{1,9}", s)
                                and int(s.split("..")[0]) <= int(s.split("..")[1]),
                                "invalid range",
                            )
                        elif k == "enum":
                            require(
                                "|" in s
                                and all(a.strip() for a in s.split("|"))
                                and len(set(s.split("|"))) == len(s.split("|")),
                                "invalid enum",
                            )
                        else:
                            require(
                                k in ("boolean", "text") and not s,
                                "invalid type or constraint",
                            )
                        require(r["prompt"].strip(), "empty prompt")
                        value = dict(prompt=r["prompt"], kind=k, rule=s)
                    elif i == 2:
                        d = r["responsible_department_id"]
                        require(d in departments, "unknown department")
                        req = (
                            r["required_fields"].split("|")
                            if r["required_fields"]
                            else []
                        )
                        require(
                            set(req) <= set(fields) and len(req) == len(set(req)),
                            "unknown or duplicate field",
                        )
                        sensitive, hidden, auto = map(
                            flag,
                            [
                                r["sensitive"],
                                r["identity_hiding"],
                                r["auto_resolution_allowed"],
                            ],
                        )
                        require(not ((sensitive or hidden) and auto), "unsafe closure")
                        mode = r["evidence_mode"] if v >= 3 else "legacy"
                        require(
                            v == 2 or mode in ("before_after", "officer_note"),
                            "invalid evidence mode",
                        )
                        hours = (
                            r["escalation_hours"].split("|") if v == 4 else ["24", "12"]
                        )
                        require(len(hours) == 2, "invalid windows")
                        value = dict(
                            label=r["subcategory"],
                            dept=d,
                            days=positive(r["sla_days"]),
                            sensitive=sensitive,
                            hidden=hidden,
                            auto_ok=auto,
                            priority=r["default_priority"],
                            mode=mode,
                            sup=positive(hours[0]),
                            sen=positive(hours[1]),
                            required=req,
                        )
                    else:
                        require(
                            key[0] in cats and r["department_id"] in departments,
                            "broken reference",
                        )
                        value = dict(
                            dept=r["department_id"],
                            days=positive(r["sla_days"]),
                            review=flag(r["require_review"]),
                        )
                    tables[i][key] = value
                except (KeyError, ValueError) as e:
                    errors.append(
                        dict(
                            file=name,
                            row=n,
                            cause="missing column"
                            if isinstance(e, KeyError)
                            else str(e),
                        )
                    )
                    if len(errors) >= 50:
                        return None, errors
            require(
                len(tables[i]) == [28, v * 2, 20 + 10 * v, 80 + 40 * v][i],
                "incomplete snapshot",
            )
        except (UnicodeError, csv.Error, ValueError) as e:
            errors.append(
                dict(
                    file=name,
                    row=n,
                    cause=str(e) if type(e) == ValueError else "invalid CSV",
                )
            )
    return (h.hexdigest(), tables), errors


def valid(f, x):
    match f["kind"]:
        case "integer":
            lo, hi = map(int, f["rule"].split(".."))
            return type(x) is int and lo <= x <= hi
        case "boolean":
            return type(x) is bool
        case "text":
            return isinstance(x, str) and bool(x.strip())
        case "enum":
            return isinstance(x, str) and x in f["rule"].split("|")
    return False


def evaluate(t, cat, town, submitted, answers):
    _, fields, cats, local = t
    c = cats[cat]
    override = local.get((cat, town), {})
    protected = c["hidden"] or c["sensitive"]
    return dict(
        dept=override.get("dept", c["dept"]),
        due=submitted + timedelta(days=override.get("days", c["days"])),
        review=protected or not c["auto_ok"] or override.get("review", False),
        protected=protected,
        missing=sorted(
            k for k in c["required"] if not valid(fields[k], answers.get(k))
        ),
    )


def read(db, v):
    def index(table):
        return {
            r["id"]: r
            for r in db.execute("select * from " + table + " where v=%s", (v,))
        }

    cats = index("categories")
    for c in cats.values():
        c["required"] = []
    for r in db.execute("select * from required where v=%s", (v,)):
        cats[r["cat"]]["required"].append(r["field"])
    return (
        index("departments"),
        index("fields"),
        cats,
        {
            (r["cat"], r["taluka"]): r
            for r in db.execute("select * from local_rules where v=%s", (v,))
        },
    )


def insert(db, v, t):
    for name, rows in zip(["departments", "fields", "categories", "local_rules"], t):
        values = []
        for key, row in rows.items():
            ids = key if isinstance(key, tuple) else (key,)
            values.append((v, *ids, *(x for k, x in row.items() if k != "required")))
        db.cursor().executemany(
            "insert into "
            + name
            + " values ("
            + ",".join(["%s"] * len(values[0]))
            + ")",
            values,
        )
    db.cursor().executemany(
        "insert into required values (%s,%s,%s)",
        [(v, k, f) for k, c in t[2].items() for f in c["required"]],
    )
