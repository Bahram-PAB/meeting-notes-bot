"""Helpers: dispatch a workflow, show latest run status, print matching log lines.
  python ghrun.py <owner/repo> <workflow-file> dispatch [json-inputs]
  python ghrun.py <owner/repo> <workflow-file> status [run_id]
  python ghrun.py <owner/repo> <workflow-file> logs <run_id> [grep-a|grep-b]
"""
import io, json, os, re, sys, time, urllib.request, zipfile


def token_for(owner):
    for l in open(os.path.expanduser("~/.git-credentials")):
        m = re.match(r"https://([^:]+):([^@]+)@github\.com", l.strip())
        if m and m.group(1) == owner:
            return m.group(2)
    raise SystemExit("no token for " + owner)


tok = token_for(sys.argv[1].split("/")[0])
repo, wf, action = sys.argv[1], sys.argv[2], sys.argv[3]


def api(path, method="GET", data=None, raw=False):
    req = urllib.request.Request("https://api.github.com" + path, method=method,
        headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"},
        data=json.dumps(data).encode() if data is not None else None)
    r = urllib.request.urlopen(req, timeout=60)
    body = r.read()
    if raw:
        return body
    return json.loads(body) if body else None


if action == "dispatch":
    inputs = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
    body = {"ref": "main"}
    if inputs:
        body["inputs"] = inputs
    d = api(f"/repos/{repo}/actions/workflows/{wf}/dispatches", "POST", body)
    print("dispatched", inputs)
elif action == "status":
    runs = api(f"/repos/{repo}/actions/workflows/{wf}/runs?per_page=3")["workflow_runs"]
    for r in runs:
        print(r["id"], r["event"], r["status"], r["conclusion"], r["created_at"], r["html_url"])
elif action == "logs":
    rid = sys.argv[4]
    z = zipfile.ZipFile(io.BytesIO(api(f"/repos/{repo}/actions/runs/{rid}/logs", raw=True)))
    for n in sorted(z.namelist()):
        for line in z.read(n).decode(errors="replace").splitlines():
            if len(sys.argv) > 5 and not any(g in line for g in sys.argv[5:]):
                continue
            print(n.split("/")[-1][:28], "|", line[29:][:400])
elif action == "steps":
    rid = sys.argv[4]
    for j in api(f"/repos/{repo}/actions/runs/{rid}/jobs")["jobs"]:
        for s in j["steps"]:
            print(j["conclusion"], "|", s["number"], s["conclusion"], s["name"])
