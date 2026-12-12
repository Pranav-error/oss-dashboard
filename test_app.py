"""python3 test_app.py"""
from datetime import date
import app

assert app.summary("## Head\n\nFixes #1\n\nThe file was read twice, which doubled the time taken.") == \
    "The file was read twice, which doubled the time taken."
items = [dict(org="o", kind=k, day="2026-09-01", title="[#1] Fix  it", url=f"u{k}", ref="r", who="") for k in ("wrote", "closed")]
data = app.build(items, date(2026, 12, 14))
assert [i["kind"] for i in data["items"]] == ["wrote", "landed"]
assert data["orgs"][0]["wrote"] == 1 and len(data["orgs"][0]["weeks"]) == 18
assert app.key(dict(kind="merged", url="https://github.com/a/repo/pull/7", ref="#7")) == "repo#7"

# a failed refresh must leave the saved data alone
before = app.CACHE.read_bytes() if app.CACHE.exists() else None
app.collect = lambda: (_ for _ in ()).throw(RuntimeError("offline"))
app.refresh()
assert app.state["error"] == "offline" and not app.lock.locked()
assert (app.CACHE.read_bytes() if app.CACHE.exists() else None) == before
print("ok")
