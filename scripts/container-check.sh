#!/usr/bin/env bash
# =============================================================================
#  Start the built image from docker-compose.yml, the way the NAS will, give it
#  the exports of a made-up family, and check it. Run by the build workflow
#  (needs Docker with Compose, sudo, python3).
#
#      bash scripts/container-check.sh <image>
#
#  The only thing changed in the compose text is where the shared folder is.
# =============================================================================
set -euo pipefail
image="$1"
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
nas="$work/EmailArchive"
grep -q "image: $image\$" "$here/docker-compose.yml"
sed "s#/volume1/EmailArchive#$nas#" "$here/docker-compose.yml" > "$work/compose.yml"
mkdir -p "$nas/exports" "$nas/mail"; sudo chown -R 1031:100 "$nas"
python3 "$here/tests/samples.py" "$work/made"

# Bash goes on after a failed "! something", so what must NOT be writable is asked like this. And only the right
# refusal will do: /app belongs to root, so there this user is turned away even if the filesystem can be written.
refused() {
  local said
  if said="$("$@" 2>&1)"; then echo "WRONG: this should not have worked: $*"; exit 1; fi
  [[ "$said" == *"Read-only file system"* ]] || { echo "WRONG: refused, but not because it is read-only: $*: ${said:-it does not say why}"; exit 1; }
}
project() { docker compose -p email-archive -f "$work/compose.yml" "$@"; }
trap 'project logs --no-log-prefix 2>/dev/null | tail -40; project down -v >/dev/null 2>&1 || true' EXIT

cat > "$work/look.py" <<'PY'
import http.client, json, subprocess, sys, time
stage, folder, work = sys.argv[1:]
word = "made up for this check"
cookie = ""

def ask(path, body=None, bare=False):
    global cookie
    c = http.client.HTTPConnection("127.0.0.1", 6245, timeout=60)
    c.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None,
              {"Cookie": cookie} | ({"Content-Type": "application/json"} if body is not None else {}))
    r = c.getresponse()
    data = r.read()
    cookie = (r.headers["Set-Cookie"] or cookie).split(";")[0]
    if bare:
        return r, data
    assert r.status == 200, (path, r.status, data[:300])
    return json.loads(data)

def until(what, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if found := what():
                return found
        except (OSError, AssertionError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise SystemExit(f"waited {seconds} s in vain: {what()}")

def files():
    return int(subprocess.run(f"sudo find '{folder}/mail' -name '*.eml' | wc -l", shell=True, capture_output=True, text=True).stdout)

def numbers():
    s = ask("/api/state")
    return [s["mails"], s["files"], s["look"], [[a["name"], [[l["name"], l["mails"]] for l in a["labels"]]] for a in s["accounts"]]]

until(lambda: ask("/healthz")["ok"], 60)
state = ask("/api/state")
if stage == "again":
    with open(f"{work}/kept.json") as f:
        kept = json.load(f)
    if state["first"]:
        print("== the index and the password are gone: a new password, and the index is made again from the emails")
        ask("/api/password", {"new": word})
    else:
        print("== the password is still known")
        ask("/api/sign-in", {"password": word})
    until(lambda: numbers() == kept, 120)
    print("the same emails, files, accounts and labels:", *kept[:2])
    sys.exit()

assert state["first"], state
assert ask("/api/list", bare=True)[0].status == 401
ask("/api/password", {"new": word})
subprocess.run(f"sudo cp -r '{work}/made/exports/.' '{folder}/exports/' && sudo chown -R 1031:100 '{folder}/exports'", shell=True, check=True)
print("== five exports were put in; they are noticed, and read once they have stopped changing")
done = until(lambda: (lambda x: len(x["done"]) == 5 and x)(ask("/api/imports")), 400)
for d in done["done"]:
    print("  ", d["account"], "|", d["export"], "|", {k: d[k] for k in ("read", "new", "held", "again", "spam", "unreadable")}, d["finished"] - d["started"], "s")
    assert d["read"] == sum(d[k] for k in ("new", "held", "again", "spam", "unreadable")) and not d["unreadable"] and not d.get("fault"), d
new = sum(d["new"] for d in done["done"])
assert (new, done["waiting"], done["problem"]) == (1200, [], ""), done
assert numbers()[0] == new == files(), (numbers()[0], new, files())
assert numbers()[2] is False, "something needs a person's help, and nothing should"
print("== search, an email, its page, its PDF, the email as it came")
found = ask("/api/list?q=warranty+has:pdf")
assert found["total"] > 50 and all(m["inside"] for m in found["mails"]), found["total"]
id_ = found["mails"][0]["id"]
mail = ask(f"/api/mail/{id_}")
r, page = ask(f"/api/mail/{id_}/page", bare=True)
assert r.status == 200 and "default-src 'none'" in r.headers["Content-Security-Policy"] and b"<script" not in page
n = next(f["n"] for f in mail["files"] if f["kind"] == "pdf")
r, pdf = ask(f"/api/mail/{id_}/part/{n}/x.pdf", bare=True)
assert pdf.startswith(b"%PDF") and r.headers["Content-Type"] == "application/pdf"
r, whole = ask(f"/api/mail/{id_}/original", bare=True)
assert whole == subprocess.run(["sudo", "cat", f"{folder}/mail/{mail['path']}"], capture_output=True, check=True).stdout
with open(f"{work}/kept.json", "w") as f:
    json.dump(numbers(), f)
print(new, "emails,", numbers()[1], "attached files")
PY

project up -d --pull never
python3 "$work/look.py" first "$nas" "$work"

echo "== not root, its own filesystem read-only, no capabilities, no new privileges"
test "$(docker exec email-archive id -u):$(docker exec email-archive id -g)" = "1031:100"
refused docker exec email-archive touch /app/probe
docker exec email-archive grep "^CapBnd:.0000000000000000$" /proc/1/status      # all it could ever get. CapEff is empty for any ordinary user
docker exec email-archive sh -c 'grep -q "^NoNewPrivs:.1$" /proc/1/status'
echo "== it can reach two folders and its index, and only read the exports"
docker inspect -f '{{range .Mounts}}{{.Type}} {{.Destination}} {{.RW}}{{"\n"}}{{end}}' email-archive | grep . | sort | tee "$work/mounts"
printf 'bind /exports false\nbind /mail true\nvolume /index true\n' | diff - "$work/mounts"
refused docker exec email-archive touch /exports/probe
docker exec email-archive sh -c 'touch /mail/probe && rm /mail/probe'
echo "== its limits: 512 MB, a quarter of the usual weight, 128 processes"
test "$(docker inspect -f '{{.HostConfig.Memory}} {{.HostConfig.CpuShares}} {{.HostConfig.PidsLimit}}' email-archive)" = "536870912 256 128"
docker exec email-archive cat /sys/fs/cgroup/memory.events | grep -qx "oom_kill 0"
echo "== the health check of the image"
docker exec email-archive wget -q -O - http://127.0.0.1:6245/healthz; echo
docker inspect -f '{{.Config.Healthcheck.Test}} every {{.Config.Healthcheck.Interval}}' email-archive
echo "== the log says what was done, and nothing of what is in the emails"
docker logs email-archive > "$work/log" 2>&1
tail -4 "$work/log"
test "$(grep -c " done: read " "$work/log")" = 5                     # this is the log, and all of it
if grep -i "warranty\|invoice\|made up for this check" "$work/log"; then echo "WRONG: the log says what is in an email, or the password"; exit 1; fi
echo "== doing nothing for 30 seconds"
used() { docker exec email-archive sh -c 'grep "^usage_usec" /sys/fs/cgroup/cpu.stat' | cut -d" " -f2; }
a="$(used)"; sleep 30; b="$(used)"
echo "processor: $(( (b - a) / 1000 )) ms in 30 s; memory: $(docker exec email-archive sh -c 'grep "^anon " /sys/fs/cgroup/memory.stat' | awk '{print int($2 / 1000000)}') MB"

echo "== it stops at once, and starts again with everything"
began="$(date +%s)"; project down; test $(( $(date +%s) - began )) -lt 9
project up -d --pull never
python3 "$work/look.py" again "$nas" "$work"
echo "== without its index"
project down -v
project up -d --pull never
python3 "$work/look.py" again "$nas" "$work"
trap 'project down -v >/dev/null 2>&1 || true' EXIT
echo "== ALL OK"
