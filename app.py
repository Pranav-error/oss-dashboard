"""Local open-source dashboard. Run: python3 app.py   (needs a logged-in `gh`)."""
import json, os, re, subprocess, sys, threading, time, webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ME, EMAIL, PORT, STALE = "Pranav-error", "rajasaipranav0@gmail.com", 8765, 600
HERE = Path(__file__).parent
CACHE = HERE / "data.json"
# only these owners count as open-source work; personal and team repos are left out
OSS = {"pgmoneta", "pgagroal", "pgexporter", "pgvictoria", "mnemosyne-systems", "OSGeo", "gnuradio", "JabRef",
       "kubernetes", "fluxcd", "IvorySQL", "bitcoin", "etcd-io", "interviewstreet", "kyverno", "ollama", "openMF",
       "pgopr", "pymc-devs", "root-project", "sktime", "vitessio", "GStreamer"}
PG_FAMILY = "org:pgmoneta org:pgagroal org:pgexporter org:pgvictoria org:mnemosyne-systems"
MAIN = {"wrote", "coauthored", "merged", "pr", "landed", "reviewed", "inreview"}
FIRST_WEEK = date(2026, 8, 17)
SEARCH = """query($q:String!,$endCursor:String){search(query:$q,type:ISSUE,first:50,after:$endCursor){
pageInfo{hasNextPage endCursor} nodes{
... on PullRequest{number title url state createdAt updatedAt mergedAt mergedBy{login} author{login}
  repository{nameWithOwner} commits(first:100){nodes{commit{oid messageHeadline authoredDate url}}}}
... on Issue{number title url createdAt updatedAt author{login} repository{nameWithOwner}}}}}"""


def gh(*args):
    """Run `gh api` and return the JSON lines it prints. Any failure raises: never show partial numbers."""
    r = subprocess.run(["gh", "api", *args], capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:300])
    return [json.loads(line) for line in r.stdout.split("\n") if line.strip()]


def search(q):
    # ponytail: GitHub search stops at 1000 results; split by date if any query gets there
    return gh("graphql", "--paginate", "-f", "query=" + SEARCH, "-f", "q=" + q, "--jq", ".data.search.nodes[]|@json")


def summary(body):
    """First meaningful paragraph of a commit or PR description, cut to a sentence or two."""
    body = re.sub(r"<!--.*?-->|```.*?```|<[^>]+>", " ", body or "", flags=re.S).replace("\r", "")
    for para in re.split(r"\n\s*\n", body):
        lines = [line.strip() for line in para.split("\n")]
        lines = [line for line in lines if line and not re.match(
            r"(#|\||- \[|>|(Author|Co-authored-by|Reviewed-by|Reported-by|Signed-off-by|Discussion|Backpatch-through|Fixes|Closes|Resolves|Related)\b)", line, re.I)]
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)|[*`]", lambda m: m[1] or "", " ".join(lines))
        if len(text) < 40:
            continue
        out = ""
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if out and len(out) + len(sentence) > 260:
                break
            out = (out + " " + sentence).strip()
        return out if len(out) <= 300 else out[:297].rsplit(" ", 1)[0] + "..."
    return ""


def collect():
    items = []

    def add(org, kind, day, title, url, ref, who=""):
        items.append(dict(org=org, kind=kind, day=day[:10], title=title, url=url, ref=ref, who=who))

    def of(d):
        repo = d["repository"]["nameWithOwner"]
        org, name = repo.split("/")
        return repo, org, f"{name}#{d['number']}", "by " + ((d.get("author") or {}).get("login") or "ghost")

    with ThreadPoolExecutor(8) as pool:
        queries = [f"author:{ME} is:pr is:public", f"author:{ME} is:issue is:public",
                   f"commenter:{ME} -author:{ME} is:public", f"reviewed-by:{ME} -author:{ME} is:pr is:public",
                   f"is:pr is:merged is:public merged:>=2026-11-28 {PG_FAMILY}"]
        prs, issues, comments, reviewed, merged_all = pool.map(search, queries)

        repos = sorted({d["repository"]["nameWithOwner"] for d in prs + issues + comments} | {"GStreamer/gstreamer"})
        repos = [r for r in repos if r.split("/")[0] in OSS]
        commits = pool.map(lambda r: gh("--paginate", f"repos/{r}/commits?author={ME}&per_page=100", "--jq",
                                        ".[]|{s:.sha,d:.commit.author.date,m:.commit.message}"), repos)
        seen = set()
        for repo, found in zip(repos, commits):
            for c in found:
                seen.add(c["s"])
                add(repo.split("/")[0], "wrote", c["d"], c["m"].split("\n")[0], f"https://github.com/{repo}/commit/{c['s']}", c["s"][:10])

    for d in prs:
        _, org, ref, _ = of(d)
        if org not in OSS:
            continue
        kind = {"OPEN": "inreview", "MERGED": "pr", "CLOSED": "closed"}[d["state"]]
        add(org, kind, d["createdAt"], d["title"], d["url"], ref)
        if kind == "inreview":
            for node in d["commits"]["nodes"]:
                c = node["commit"]
                if c["oid"] not in seen:
                    add(org, "prcommit", c["authoredDate"], c["messageHeadline"], c["url"], c["oid"][:10])
    for d in issues:
        _, org, ref, _ = of(d)
        if org in OSS:
            add(org, "issue", d["createdAt"], d["title"], d["url"], ref)

    # PostgreSQL takes patches by mail: the commit message credits the author
    for c in gh("--paginate", "-X", "GET", "search/commits", "-f", 'q=repo:postgres/postgres "Sai Pranav"', "-f", "per_page=100",
                "--jq", ".items[]|{s:.sha,d:.commit.committer.date,w:.commit.committer.name,m:.commit.message}"):
        roles = [line.split(":")[0].lower() for line in c["m"].split("\n") if EMAIL in line and ":" in line]
        if roles:
            kind = "wrote" if "author" in roles else "coauthored" if "co-authored-by" in roles else "reviewed"
            add("postgres", kind, c["d"], c["m"].split("\n")[0], f"https://github.com/postgres/postgres/commit/{c['s']}",
                c["s"][:10], "committed by " + c["w"])

    merged = set()
    for d in merged_all:
        _, org, _, who = of(d)
        if (d["mergedBy"] or {}).get("login") == ME and who != "by " + ME:
            merged.add(d["url"])
            add(org, "merged", d["mergedAt"], d["title"], d["url"], f"#{d['number']}", who)
    for d in reviewed:
        _, org, _, who = of(d)
        if org in OSS and d["url"] not in merged:
            add(org, "reviewed", d["updatedAt"], d["title"], d["url"], f"#{d['number']}", who)
    have = {i["url"] for i in items}
    for d in comments:
        _, org, ref, who = of(d)
        if org in OSS and d["url"] not in have:
            add(org, "commented", d["updatedAt"], d["title"], d["url"], ref, who)
    return items


def describe(items, old):
    """Add a description and the size of the change to each highlight, reusing what is already saved."""
    saved = {i["url"]: (i.get("note", ""), i["size"]) for i in old if i.get("size") and i["kind"] != "inreview"}
    urls = sorted({i["url"] for i in items if i["kind"] in MAIN and i["url"] not in saved})
    pr = "body additions deletions changedFiles files(first:3){nodes{path}}"
    fields = ("__typename ... on PullRequest{%s} ... on Commit{messageBody additions deletions changedFilesIfAvailable "
              "associatedPullRequests(first:1){nodes{%s}}}" % (pr, pr))
    for k in range(0, len(urls), 25):
        chunk = urls[k:k + 25]
        query = "{" + " ".join(f"r{n}:resource(url:{json.dumps(u)}){{{fields}}}" for n, u in enumerate(chunk)) + "}"
        data = gh("graphql", "-f", "query=" + query)[0]["data"]
        for n, url in enumerate(chunk):
            x = data.get(f"r{n}")
            if not x:
                continue
            p = x if x["__typename"] == "PullRequest" else (x["associatedPullRequests"]["nodes"] or [{}])[0]
            files = [f["path"].split("/")[-1] for f in (p.get("files") or {}).get("nodes", [])]
            count = x.get("changedFilesIfAvailable") or x.get("changedFiles")
            size = f'+{x["additions"]} −{x["deletions"]}, {count} file{"" if count == 1 else "s"}'
            if files and (p is x or len(files) == count):
                size += ": " + ", ".join(files) + (" …" if count > len(files) else "")
            saved[url] = (summary(x.get("messageBody")) or summary(p.get("body")), size)
    for i in items:
        i["note"], i["size"] = saved.get(i["url"], ("", ""))


def mark_landed(items):
    norm = lambda t: " ".join(t.lower().split())
    landed = {(i["org"], norm(i["title"])) for i in items if i["kind"] == "wrote"}
    for i in items:
        # these projects often close a PR after putting its commit on main
        if i["kind"] == "closed" and (i["org"], norm(i["title"])) in landed:
            i["kind"] = "landed"


def build(items, today):
    """Turn the flat list into what the page draws."""
    mark_landed(items)
    items.sort(key=lambda i: i["day"], reverse=True)
    orgs = []
    n_weeks = (today - FIRST_WEEK).days // 7 + 1
    for name in {i["org"] for i in items}:
        mine = [i for i in items if i["org"] == name]
        count = lambda kind: sum(i["kind"] == kind for i in mine)
        weeks = [0] * n_weeks
        for i in mine:
            w = (date.fromisoformat(i["day"]) - FIRST_WEEK).days // 7
            if i["kind"] == "wrote" and 0 <= w < n_weeks:
                weeks[w] += 1
        orgs.append(dict(name=name, what="", wrote=count("wrote"), co=count("coauthored"), merged=count("merged"), prs=count("pr") + count("landed"),
                         reviewed=count("reviewed"), inreview=count("inreview"), prcommit=count("prcommit"),
                         issue=count("issue"), commented=count("commented"), weeks=weeks))
    orgs.sort(key=lambda o: (o["name"] != "pgmoneta", o["name"] != "postgres", -o["wrote"] - o["merged"], o["name"]))
    return dict(orgs=orgs, items=items)


def key(item):
    if item["kind"] in ("merged", "reviewed"):
        parts = item["url"].split("/")
        return parts[-3] + "#" + parts[-1]
    return item["ref"].split("/")[-1]


def render(data, version, static=False):
    explain = json.loads((HERE / "explain.json").read_text())
    for i in data["items"]:
        if key(i) in explain:
            i["x"] = explain[key(i)]
    when = datetime.fromtimestamp(version).strftime("%-d %b, %H:%M") if version else "never"
    blob = json.dumps(data).replace("<", "\\u003c")
    return ((HERE / "page.html").read_text().replace("@ASOF@", when)
            .replace("/*VERSION*/0", str(version)).replace("/*STATIC*/false", "true" if static else "false")
            .replace("/*DATA*/null", blob))


def gather(old):
    items = collect()
    mark_landed(items)
    describe(items, old)
    return build(items, date.today())


def publish(folder):
    """Write a standalone page for static hosting. Any GitHub error stops it, so the old page stays up."""
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(render(gather([]), int(time.time()), static=True))


def load():
    return json.loads(CACHE.read_text()) if CACHE.exists() else {"orgs": [], "items": [], "version": 0}


lock, state = threading.Lock(), {"error": ""}


def refresh():
    if not lock.acquire(blocking=False):
        return
    try:
        data = gather(load()["items"])
        data["version"] = int(time.time())
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, CACHE)
        state["error"] = ""
    except Exception as e:  # keep showing the last good data whatever went wrong
        state["error"] = str(e)
        print("refresh failed:", e)
    finally:
        lock.release()


def start_refresh():
    if not lock.locked():
        threading.Thread(target=refresh, daemon=True).start()
        time.sleep(0.05)


class Handler(BaseHTTPRequestHandler):
    def send(self, body, kind):
        raw = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def status(self):
        self.send(json.dumps(dict(busy=lock.locked(), error=state["error"], version=load()["version"])), "application/json")

    def do_GET(self):
        if self.path == "/status":
            return self.status()
        if self.path.split("?")[0] != "/":
            return self.send_error(404)
        data = load()
        if time.time() - data["version"] > STALE:
            start_refresh()
        self.send(render(data, data["version"]), "text/html")

    def do_POST(self):
        if self.path != "/refresh":
            return self.send_error(404)
        start_refresh()
        self.status()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        publish(sys.argv[2])
        sys.exit()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://localhost:{PORT}/"
    if not CACHE.exists():
        print("First run: collecting from GitHub, this takes a few minutes...")
        refresh()
    print("Dashboard at", url)
    webbrowser.open(url)
    server.serve_forever()
