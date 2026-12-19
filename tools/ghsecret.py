"""Set a GitHub Actions secret via REST (libsodium sealed box). Usage:
  SECRET_VALUE=... python ghsecret.py owner/repo SECRET_NAME
"""
import base64, json, os, re, sys, urllib.request

import nacl.public


def token_for(owner):
    for l in open(os.path.expanduser("~/.git-credentials")):
        m = re.match(r"https://([^:]+):([^@]+)@github\.com", l.strip())
        if m and m.group(1) == owner:
            return m.group(2)
    raise SystemExit("no token for " + owner)


def api(tok, path, method="GET", data=None):
    req = urllib.request.Request("https://api.github.com" + path, method=method,
        headers={"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"},
        data=json.dumps(data).encode() if data is not None else None)
    return json.load(urllib.request.urlopen(req, timeout=30))


def main():
    repo, name = sys.argv[1], sys.argv[2]
    owner = repo.split("/")[0]
    tok = token_for(owner)
    value = os.environ["SECRET_VALUE"]
    pk = api(tok, f"/repos/{repo}/actions/secrets/public-key")
    box = nacl.public.SealedBox(nacl.public.PublicKey(base64.b64decode(pk["key"])))
    enc = base64.b64encode(box.encrypt(value.encode())).decode()
    api(tok, f"/repos/{repo}/actions/secrets/{name}", "PUT", {"encrypted_value": enc, "key_id": pk["key_id"]})
    print("set", name, len(value), "chars")


main()
