"""The "new version" notice: the version here is read from .git, GitHub is asked what is newer (a stand-in here,
so nothing leaves this machine), and only the owner is told."""
import json, os, sys, tempfile
from pathlib import Path
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-upd-")
os.environ.update(PEAKCUT_UPDATE_CHECK="1", DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765", PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
from fastapi.testclient import TestClient
from studio import config, db, server, updates
db.init()
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

# ---- one setting names the repository for the update check and the dashboard button
check("with no setting, this fork is used", config.github_repo({}), "drerie222/peakcut")
check("the star button uses that same fork", config.repo_url({}), "https://github.com/drerie222/peakcut")
check("PEAKCUT_REPO accepts owner/name", config.github_repo({"PEAKCUT_REPO": "example/mine"}), "example/mine")
check("PEAKCUT_REPO accepts a GitHub page address", config.github_repo({"PEAKCUT_REPO": "https://github.com/example/mine.git"}), "example/mine")
check("a longer GitHub address still means the repository", config.github_repo({"PEAKCUT_REPO": "https://github.com/example/mine/commits/main"}), "example/mine")
check("the button follows PEAKCUT_REPO", config.repo_url({"PEAKCUT_REPO": "example/mine"}), "https://github.com/example/mine")
check("PEAKCUT_REPO wins over the older names", config.github_repo({
    "PEAKCUT_REPO": "drerie222/peakcut", "PEAKCUT_UPDATE_REPO": "haziqahmedqasmi/peakcut",
    "PEAKCUT_REPO_URL": "https://github.com/haziqahmedqasmi/peakcut"}), "drerie222/peakcut")
check("the older update setting still names the repository", config.github_repo({"PEAKCUT_UPDATE_REPO": "example/other"}), "example/other")
check("an older button address is kept when PEAKCUT_REPO is unset", config.repo_url({"PEAKCUT_REPO_URL": "https://example.com/peakcut"}), "https://example.com/peakcut")
check("that older button address also names the update check", config.github_repo({"PEAKCUT_REPO_URL": "https://github.com/example/mine"}), "example/mine")
check("a button that is not on GitHub leaves the update check on this fork", config.github_repo({"PEAKCUT_REPO_URL": "https://example.com/peakcut"}), "drerie222/peakcut")
check("a repository that is not owner/name is not asked", updates.updates_on({"PEAKCUT_REPO": "not a repo"}), False)
check("the check can be turned off", updates.updates_on({"PEAKCUT_UPDATE_CHECK": "0"}), False)
check("this fork is asked by default", updates.updates_on({}), True)
check("the running copy uses one repository for the check and the button", (updates.REPO, config.REPO_URL), (config.REPO, config.repo_url()))

# ---- which version is running: straight from .git, in each of the ways git keeps it
real_root = config.ROOT
fake = Path(tempfile.mkdtemp(prefix="pc-git-"))
config.ROOT = fake
check("no .git (a downloaded zip): the version is unknown", updates.current(), "")
(fake / ".git" / "refs" / "heads").mkdir(parents=True)
(fake / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
(fake / ".git" / "refs" / "heads" / "main").write_text("a" * 40 + "\n")
check("the branch's commit is read", updates.current(), "a" * 40)
(fake / ".git" / "refs" / "heads" / "main").unlink()
(fake / ".git" / "packed-refs").write_text("# pack-refs with: peeled\n" + "b" * 40 + " refs/heads/main\n")
check("...also when git has packed it away", updates.current(), "b" * 40)
(fake / ".git" / "HEAD").write_text("c" * 40 + "\n")
check("...and on a single commit", updates.current(), "c" * 40)
wt = fake / "work"
wt.mkdir()
common = fake / "common"
wgit = common / "worktrees" / "wt"
wgit.mkdir(parents=True)
(wgit / "HEAD").write_text("ref: refs/heads/feature\n")
(wgit / "commondir").write_text("../..\n")
(common / "refs" / "heads").mkdir(parents=True)
(common / "refs" / "heads" / "feature").write_text("d" * 40 + "\n")
(wt / ".git").write_text("gitdir: ../common/worktrees/wt\n")
config.ROOT = wt
check("a worktree follows the gitdir file and the common dir", updates.current(), "d" * 40)
(common / "refs" / "heads" / "feature").unlink()
(common / "packed-refs").write_text("# pack-refs with: peeled\n" + "e" * 40 + " refs/heads/feature\n")
check("a worktree also reads a packed ref from the common dir", updates.current(), "e" * 40)
linked = fake / "linked"
(linked / "refs" / "heads").mkdir(parents=True)
(linked / "HEAD").write_text("ref: refs/heads/main\n")
(linked / "refs" / "heads" / "main").write_text("f" * 40 + "\n")
pointer = fake / "pointer"
pointer.mkdir()
(pointer / ".git").write_text("gitdir: " + str(linked.resolve()) + "\n")
config.ROOT = pointer
check("a .git file that points at a full git dir still works", updates.current(), "f" * 40)
loop = fake / "loopgit"
loop.mkdir()
(loop / "HEAD").write_text("ref: refs/heads/main\n")
(loop / "commondir").write_text(".\n")
looproot = fake / "looproot"
looproot.mkdir()
(looproot / ".git").write_text("gitdir: " + str(loop.resolve()) + "\n")
config.ROOT = looproot
check("a commondir that points at itself does not hang", updates.current(), "")
config.ROOT = real_root
check("this folder's own version is found", len(updates.current()), 40)

# ---- asking GitHub: one small question a minute, and the list of changes only when something is new
class R:
    def __init__(self, code, data=None, content=b""):
        self.status_code, self._d, self.content = code, data, content
    def json(self):
        return self._d
asked = []
gh = {"top": "", "refs_code": 200, "compare": None}
def refs(sha):
    return (b"001e# service=git-upload-pack\n0000015b" + sha.encode() + b" HEAD\x00multi_ack thin-pack\n003f"
            + sha.encode() + b" refs/heads/main\n0000")
def fake_get(url, timeout=None, headers=None, params=None):
    asked.append(url)
    if url.endswith("/info/refs"):
        return R(gh["refs_code"], content=refs(gh["top"]) if gh["top"] else b"")
    return gh["compare"] or R(403, {"message": "rate limit"})
updates.httpx.get = fake_get
here = updates.RUNNING
check("the version PeakCut started on is remembered", len(here), 40)
NEWER, NEWEST = "1" * 40, "2" * 40
two = R(200, {"ahead_by": 2, "commits": [
    {"sha": "aaaaaaa1", "commit": {"message": "Connect TikTok in one click\n\nlong text", "committer": {"date": "2026-11-15T10:00:00Z"}}},
    {"sha": NEWER, "commit": {"message": "Captions always in English", "committer": {"date": "2026-11-16T10:00:00Z"}}}]})

gh.update(top=here)
check("up to date: no notice", updates.check(force=True), None)
check("...and only the one small question was asked", [u.split("/")[-1] for u in asked], ["refs"])
check("it goes to the address git itself uses, not the API", asked[0], f"https://github.com/{updates.REPO}.git/info/refs")

asked.clear(); gh.update(top=NEWER, compare=two)
got = updates.check(force=True)
check("a new commit is noticed while PeakCut is running, with no restart", (got["behind"], got["latest"], got["current"], got["restart"]), (2, "1111111", here[:7], False))
check("newest change first, one line each, with its date", [(n["title"], n["date"]) for n in got["notes"]],
      [("Captions always in English", "2026-11-16"), ("Connect TikTok in one click", "2026-11-15")])
asked.clear()
for _ in range(5):
    updates.check(force=True)
check("the list of changes is asked for once per new commit, not every minute", sum("api.github.com" in u for u in asked), 0)
check("a look inside the same minute asks nothing at all", (asked.clear(), updates.check(), len(asked))[1:], (got, 0))

asked.clear(); gh.update(top=NEWEST, compare=None)
got = updates.check(force=True)
check("when the API will not say what changed, the notice still shows", (got["latest"], got["behind"], got["notes"]), ("2222222", None, []))

real_current = updates.current
updates.current = lambda: NEWEST                      # git pull was run: the folder has the new files
gh.update(compare=two)
updates._state["notes"] = None
got = updates.check(force=True)
check("after git pull, the notice asks for a restart instead", got["restart"], True)
updates.current = real_current

gh.update(compare=R(200, {"ahead_by": 0, "commits": []}), top="3" * 40)
check("a copy with its own newer commits is not told to update", updates.check(force=True), None)
gh.update(refs_code=404, top=NEWER)
check("a private or unknown repository: no notice, no error", updates.check(force=True), None)
gh.update(refs_code=200, top=NEWER, compare=two)
shown = updates.check(force=True)
def boom(*a, **k):
    raise OSError("offline")
updates.httpx.get = boom
check("offline for a moment: the notice stays, no error", updates.check(force=True), shown)

updates._state.update(checked=0.0, result=None, seen="", notes=None)
check("offline on the first look: nothing to show, and no error", updates.check(force=True), None)
updates.httpx.get = fake_get
gh.update(refs_code=200, top="", compare=None)
check("no commits on this branch yet: no notice, no error", updates.check(force=True), None)

def html_get(url, timeout=None, headers=None, params=None):
    return R(200, content=b"<html>no releases</html>")
updates.httpx.get = html_get
check("a page instead of git data, such as a repo with nothing published: no notice, no error", updates.check(force=True), None)

class BadJson:
    status_code, content = 200, b"not-json"
    def json(self):
        raise ValueError("not json")
def compare_down(url, timeout=None, headers=None, params=None):
    if url.endswith("/info/refs"):
        return R(200, content=refs(NEWER))
    return BadJson()
updates.httpx.get = compare_down
updates._state["notes"] = None
got = updates.check(force=True)
check("a compare answer that is not JSON still shows a notice, with no error", (got["latest"], got["behind"], got["notes"]), ("1111111", None, []))

def compare_404(url, timeout=None, headers=None, params=None):
    if url.endswith("/info/refs"):
        return R(200, content=refs(NEWER))
    return R(404, {"message": "Not Found"})
updates.httpx.get = compare_404
updates._state["notes"] = None
got = updates.check(force=True)
check("no release or compare result: the notice stays quiet about the list, and does not crash", (got["latest"], got["behind"], got["notes"]), ("1111111", None, []))

# ---- only the owner is told
updates.httpx.get = fake_get
gh.update(refs_code=200, top=NEWER, compare=two)
updates._state.update(notes=None, seen="")
check("the notice is back after the failure cases", updates.check(force=True)["behind"], 2)
c = TestClient(server.app, base_url="http://127.0.0.1:8765")
st = c.get("/api/status").json()
check("the owner's dashboard gets the notice", (st["update"] or {}).get("behind"), 2)
check("the star button points at the same repository the check asked", st["links"]["repo"], f"https://github.com/{updates.REPO}")
updates.ON = False
check("PEAKCUT_UPDATE_CHECK=0: never asks, never tells", (updates.check(force=True), c.get("/api/status").json()["update"]), (None, None))

print("ALL PASSED" if not fails else f"{len(fails)} failed")
import shutil; db.engine.dispose(); shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True); shutil.rmtree(fake, ignore_errors=True)
sys.exit(1 if fails else 0)
