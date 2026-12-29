from app.extensions.main import app
import json
from openapi_spec_validator import validate

spec = app.openapi()
validate(spec)
with open("../docs/runtime-openapi.json", "w") as f:
    json.dump(spec, f, indent=2)
print(len(spec["paths"]), "paths validated")
ops = [op for path in spec["paths"].values() for op in path.values()]
assert all(op.get("x-roles") and op.get("security") for op in ops)
print(len(ops), "secured operations")
