#!/usr/bin/env python3
"""Slack messages between a coding agent and its human, sent by a Slack bot.

The `slack-dm` wrapper next to this file feeds it to python3 on stdin, here or on another host over ssh, so this
file is the only copy and nothing has to be installed on that host. Usage:
    python3 - <channel> <who> post <base64 text> < slack_dm.py     # send one message, print "#<n> <ts>"
    python3 - <channel> <who> upload-dir < slack_dm.py             # print the upload directory, creating it
    python3 - <channel> <who> upload <name> <base64 text> < slack_dm.py
                                     # share <upload directory>/<name> with the text as its message, then delete it
                                     # (also when the upload fails)
    python3 - <channel> <who> peek < slack_dm.py                   # the human's new messages as JSON lines, then
                                                                   # {"cursor": ts}; nothing is marked read yet
    python3 - <channel> <who> ack <ts> < slack_dm.py               # mark everything up to ts read
    python3 - <channel> <who> unread < slack_dm.py                 # the ts of each unread message; changes nothing
    python3 - <channel> <who> get <ts> < slack_dm.py               # one top-level message as JSON, read-only
    python3 - - <who> channels < slack_dm.py                       # list the channels the bot is in
    python3 - <channel> <who> open < slack_dm.py                   # from the log alone, without asking Slack: the
                                                                   # questions with no answer, and the human's
                                                                   # messages with no reply
    python3 - <channel> <who> close <n.k | n>... < slack_dm.py     # take questions off that list by hand
<channel> is "dm" (the bot's DM with the human), a channel ID, or #name. Each channel has its own state file, so
agents on different channels never take each other's messages. <who> names the poller: a second poller on the
same channel is refused while the first one polled in the last LEASE seconds.
Every message posted to a channel starts with "#<n>", a per-channel sequence number kept in the state file, so
the human can answer several messages at once as "<n>.<question>.<option>" (e.g. 20.3.A); "{N}" in the text
becomes that number.

Settings are read on the machine this runs on: the environment wins, then NAME=value lines in $SLACK_DM_CONFIG
(default ~/.config/slack-dm/config).
    SLACK_DM_USER        the human's Slack member ID (required)
    SLACK_DM_TOKEN_CMD   a shell command that prints the bot token; without it the token is read from
    SLACK_DM_TOKEN_FILE  (default ~/.config/slack-dm/token)
    SLACK_DM_STATE_DIR   state files, the message log and the upload directory (default ~/.local/state/slack-dm)
"""
import base64, fcntl, functools, glob, json, os, re, signal, subprocess, sys, time, unicodedata
import urllib.error, urllib.parse, urllib.request

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "slack-dm")
CONFIG = os.environ.get("SLACK_DM_CONFIG") or os.path.join(CONFIG_DIR, "config")
LEASE = 120


def read_config(path):
    """NAME=value lines; lines starting with # are comments, one pair of quotes around a value is dropped."""
    try:
        with open(path) as f:
            lines = f.readlines()
    except FileNotFoundError:
        return {}
    conf = {}
    for line in lines:
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or name.startswith("#"):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        conf[name] = value
    return conf


FILE_CONFIG = read_config(CONFIG)


def setting(name, default=""):
    """The environment wins, then the config file, then default."""
    return os.environ.get(name) or FILE_CONFIG.get(name) or default


USER = setting("SLACK_DM_USER")
STATE_HOME = os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state")
DIR = os.path.expanduser(setting("SLACK_DM_STATE_DIR", os.path.join(STATE_HOME, "slack-dm")))
UPLOADS = os.path.join(DIR, "uploads")
LOG = os.path.join(DIR, "dm.log")
API = setting("SLACK_DM_API", "https://slack.com/api/")


def token_file():
    return os.path.expanduser(setting("SLACK_DM_TOKEN_FILE", os.path.join(CONFIG_DIR, "token")))


@functools.lru_cache(maxsize=None)
def token():
    """Read once per run, so a rotated token is picked up by the next call."""
    cmd = setting("SLACK_DM_TOKEN_CMD")
    if cmd:
        # A password manager waiting for a passphrase would otherwise hang every call while the human is away. The
        # command gets its own process group, so a timeout kills its children too; one left alive would hold our
        # stderr open, and the caller would still wait.
        p = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, text=True, start_new_session=True)
        try:
            out, _ = p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            raise SystemExit("SLACK_DM_TOKEN_CMD did not finish within 30 s")
        if p.returncode:
            raise SystemExit(f"SLACK_DM_TOKEN_CMD exited with {p.returncode}")
        value = out.strip()
    else:
        path = token_file()
        try:
            with open(path) as f:
                value = f.read().strip()
        except FileNotFoundError:
            raise SystemExit(f"no Slack bot token: put it in {path} (chmod 600) or set SLACK_DM_TOKEN_CMD")
    if not value:
        raise SystemExit("the Slack bot token is empty")
    return value


class Refused(SystemExit):
    """Slack answered and did not do it (an error in its answer, or a 4xx status such as its 429 rate limit). Any other
    failure (a timeout, a dropped connection, a 5xx from a gateway) leaves open whether Slack did it."""


def http(what, req, timeout):
    """The body of the answer to req. An HTTP error status (Slack answers its rate limit with 429) or a network error
    ends the run with "<what>: <Slack's error>", like an error in a 200 answer, never with a traceback."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:
            error = json.loads(e.read()).get("error")
        except (ValueError, AttributeError, OSError):
            error = None
        raise (Refused if e.code < 500 else SystemExit)(f"{what}: {error or f'HTTP {e.code} {e.reason}'}")
    except (urllib.error.URLError, OSError) as e:
        raise SystemExit(f"{what}: {getattr(e, 'reason', None) or e}")


def what_to_do(answer):
    """A second line for the setup mistakes that Slack only names with a code; "" for its other errors."""
    error = answer.get("error")
    app = "https://api.slack.com/apps -> your app -> OAuth & Permissions"
    if error in ("invalid_auth", "not_authed", "token_revoked", "account_inactive"):
        source = "SLACK_DM_TOKEN_CMD" if setting("SLACK_DM_TOKEN_CMD") else token_file()
        return (f"\nSlack does not accept the bot token. Copy the Bot User OAuth Token (xoxb-…) again from {app}, "
                f"into {source}")
    if error == "user_not_found":
        return (f"\nSlack knows no member {USER!r}. In Slack: your profile -> ⋮ (More) -> Copy member ID, "
                f"then set SLACK_DM_USER to it in {CONFIG}")
    if error == "missing_scope":
        return (f"\nThe Slack app lacks the scope {answer.get('needed')}. Add it at {app} -> Bot Token Scopes, "
                "then Reinstall to Workspace")
    if error in ("not_in_channel", "channel_not_found"):
        return "\nType /invite @slack-dm in that channel. `slack-dm channels` lists the channels the bot is in"
    return ""


def api(method, **params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(API + method, data=data,
                                 headers={"Authorization": "Bearer " + token()})
    d = json.loads(http(method, req, 30))
    if not d.get("ok"):
        raise Refused(f"{method}: {d.get('error')}{what_to_do(d)}")
    return d


def upload(ch, name, comment):
    """Share UPLOADS/name in ch with comment as its message (main() deletes it). Only the upload directory is read."""
    name = os.path.basename(name)
    path = os.path.join(UPLOADS, name)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        raise Refused(f"no file {name} in {UPLOADS}")
    try:
        slot = api("files.getUploadURLExternal", filename=name, length=len(data))
        req = urllib.request.Request(slot["upload_url"], data=data, headers={"Authorization": "Bearer " + token()})
        http("file upload", req, 300)
    except SystemExit as e:
        raise Refused(e.code)  # nothing reaches the channel before completeUploadExternal
    api("files.completeUploadExternal", files=json.dumps([{"id": slot["file_id"], "title": name}]),
        channel_id=ch, initial_comment=comment)
    return {"ts": slot["file_id"]}


def member_channels():
    out, cursor = [], ""
    while True:
        d = api("users.conversations", types="public_channel,private_channel", limit=200, cursor=cursor)
        out += d["channels"]
        cursor = d.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return out


def history_since(ch, oldest):
    """Every message after `oldest`, oldest first. The API returns one page at a time, newest first."""
    msgs, cursor = [], ""
    while True:
        d = api("conversations.history", channel=ch, oldest=oldest, limit=200, cursor=cursor)
        msgs += d.get("messages", [])
        cursor = d.get("response_metadata", {}).get("next_cursor", "") if d.get("has_more") else ""
        if not cursor:
            return sorted(msgs, key=lambda m: float(m["ts"]))


DM_STATE = os.path.join(DIR, "state.json")


def resolve(name):
    """'dm' -> (None, state.json); '#name' or an ID -> (ID, state-<ID>.json). The DM keeps state.json, also when it
    is named by its ID: the human's numbers are per conversation, and a second state file would start them again."""
    if name == "dm":
        return None, DM_STATE
    if name.startswith("#"):
        match = [c["id"] for c in member_channels() if c["name"] == name[1:]]
        if not match:
            raise SystemExit(f"the bot is not in {name}; type /invite @slack-dm in that channel "
                             "(`slack-dm channels` lists the channels it is in)")
        name = match[0]
    if name.startswith("D") and dm_channel() == name:
        return None, DM_STATE
    return name, os.path.join(DIR, f"state-{name}.json")


def dm_channel():
    """The ID of the bot's DM with the human, kept in state.json once known."""
    with open(DM_STATE + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        s = load(DM_STATE)
        if s.get("user") != USER:  # also a DM opened for a member ID that the human has corrected since
            s["channel"] = api("conversations.open", users=USER)["channel"]["id"]
            s["user"] = USER
            save(DM_STATE, s)
        return s["channel"]


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save(path, s):
    with open(path + ".tmp", "w") as f:
        json.dump(s, f)
    os.replace(path + ".tmp", path)


def log(kind, ch, text, ts=None, **more):
    """One JSON line per message. ts (the Slack message ts, which links to it) comes last and only when known."""
    entry = {"kind": kind, "channel": ch, "text": text, **more}
    if ts:
        entry["ts"] = ts
    with open(LOG, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def from_user(m):
    """The human wrote it: a bot posting in the human's name (bot_id) does not count."""
    return m.get("user") == USER and not m.get("bot_id")


def reply_to(m):
    """{} for a message in the channel itself. A reply in a thread reaches the channel only when the human also sends
    it there, and then carries its parent as "root"; for it, {"reply_to": ...}: the parent's ts, its "#<n>" when this
    script posted it, and how it begins (its files when it has no text), so the agent knows what the reply answers."""
    if m.get("thread_ts", m["ts"]) == m["ts"]:
        return {}
    root = m.get("root") or {}
    number, text = without_header(root.get("text", ""))
    text = re.sub(r"<(?:https?|mailto):[^>]*>", "[link]", text)  # a Slack <url|label>: the URL tells little
    files = [f.get("name") or f.get("title") or "?" for f in root.get("files", [])]
    head = " ".join(text.split())[:40] or (f"[file {', '.join(files)}]" if files else "")
    return {"reply_to": {"ts": m["thread_ts"], "number": number, "head": head}}


def without_header(text):
    """("#<n>" or None, the rest) of a message as this script posts it: "<@ID> #<n> [name · dir] rest"."""
    text = re.sub(r"^<@\w+>\s*", "", text)  # the mention that makes the phone ring
    number = re.match(r"#(\d+)\s*", text)
    text = re.sub(r"^\[[^\]\n]* · [^\]\n]*\]\s*", "", text[number.end():] if number else text)  # "[name · dir]"
    return f"#{number.group(1)}" if number else None, text


# --- open and close: what still waits, worked out from dm.log ------------------------------------------------------

# "20.1.A", "20.1A", "20.1 A", and "20A" or "20 A" for every question of #20. A letter after a space answers only when
# nothing but punctuation or another number follows: "20 a few things", "5 a.m." and "2 A/B tests" answer nothing.
ANSWER = re.compile(r"(?<![0-9A-Za-z.])(\d+)(?:[.。](\d+))?"
                    r"(?:[.。、]?[A-D](?![0-9A-Z])| +[A-D](?=[ \t]*(?:$|[./](?![A-Za-z])|[\n,;!?)。、]|\d)))", re.I)
# A thread reply made of nothing but letters, each with or without a question number: "A", "1A 2B".
SHORT = r"(?:(\d{1,2})[.。、 ]?)?[A-D](?![0-9A-Z])[\s,;.。、]*"


def answered(text, thread, asked):
    """The ids in asked that the human's message answers. When it is not certain, the question stays open."""
    text = unicodedata.normalize("NFKC", text).strip()  # full-width digits, letters, dots and commas
    parent = (thread.get("number") or "").lstrip("#")
    if parent and re.fullmatch(f"(?:{SHORT})+", text, re.I):
        refs, own = [], [q for q in asked if q.split(".")[0] == parent]
        for number in re.findall(SHORT, text, re.I):
            if number:  # "1A" in the thread of #20 is its question 20.1
                refs.append(f"{parent}.{number}" if f"{parent}.{number}" in own else number)
            elif len(own) == 1:  # a bare letter says which question only when there is one
                refs += own
    else:
        refs = [f"{n}.{k}" if k else n for n, k in ANSWER.findall(text)]
    return [q for q in asked if q in refs or q.split(".")[0] in refs]


# A line under a question that starts with an option: "A) ...", "  B) ...", "• C） ...".
OPTION = re.compile(r"[\s•\-*_>]*[A-D][)）]")


def questions_in(text):
    """{id: first line, with the option lines written under it} of the questions in a message slack-dm sent.
    "<its number>.<k>" asks a question at the start of a line. After the end of a sentence it does only as the next k,
    so "needs python 3.8" in #3 asks nothing."""
    head = re.match(r"(?:<@\w+>\s*)?#(\d+) (?:\[[^\]\n]* · [^\]\n]*\]\s*)?", text)
    if not head:
        return {}
    found, body = {}, text[head.end():]
    pattern = (r"(^[\s•\-*_>]*|[.?!:][ \t]+|[。？！：][ \t]*)\*?%s\.(\d{1,2})(?![0-9A-Za-z])"
               r"(?=\*?[.:：、)）]?\s*(.*))" % head.group(1))
    for q in re.finditer(pattern, body, re.M):
        if not q.group(1).strip(" \t\r\n•-*_>") or int(q.group(2)) == len(found) + 1:
            lines = [q.group(3).strip()]
            for line in body[q.end(3):].split("\n")[1:]:
                if not OPTION.match(line):
                    break
                lines.append("    " + line.strip())
            found.setdefault(f"{head.group(1)}.{q.group(2)}", "\n".join(lines))
    return found


def refuse_unnumbered(ch, text):
    """Stop before a message that offers A) B) with no question number goes out: the user could not answer it by number.
    Its own {N}.k counts, and so does the number of a question asked before."""
    if not all(re.search(rf"(?<![A-Za-z0-9]){x}[)）]", text) for x in "AB") or questions_in(text):
        return
    asked = {q for e in entries(ch) if e["kind"] == "sent" for q in questions_in(e["text"])}
    if any(re.search(rf"(?<![0-9.]){re.escape(q)}(?![0-9])", text) for q in asked):
        return
    raise SystemExit("not sent: the message offers A) B) but has no question number, so the user could not answer by "
                     "number. Write each question at the start of a line as {N}.1, {N}.2, ... and post it again; a "
                     "question asked before keeps its old number (see `slack-dm open`). If the message asks nothing, "
                     "send it as it is with --no-question before post.")


def entries(ch):
    """This channel's lines of dm.log."""
    try:
        with open(LOG) as f:
            lines = f.readlines()
    except FileNotFoundError:
        return
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue  # a line still being written
        if e["channel"] == ch:
            yield e


def what_was_asked(ch, m):
    """{"asked": ...} for a message that answers numbered questions: our messages that ask them, as posted. An agent
    with a fresh context does not know what "18.1 A" is about. {} for any other message."""
    sent = {q: e["text"] for e in entries(ch) if e["kind"] == "sent" for q in questions_in(e["text"])}
    texts = dict.fromkeys(sent[q] for q in answered(m.get("text", ""), reply_to(m).get("reply_to", {}), sent))
    asked = [" ".join(without_header(t))[:1500] for t in texts]
    return {"asked": asked} if asked else {}


def waiting(ch, s):
    """({id: (when asked, first line and options)}, [(ts, text)], ids): the questions with no answer, oldest first;
    the human's messages with no reply: all but those a later post was written after reading; every question ever
    asked."""
    asked, unanswered, ever = {}, [], []
    for e in entries(ch):
        if e["kind"] == "sent":
            # A message not read when this post went out is not answered by it (a line without "read": all are).
            unanswered = [u for u in unanswered if float(u[0]) > float(e.get("read", "inf"))]
            for q, first in questions_in(e["text"]).items():
                asked[q] = (e.get("ts") or e.get("at"), first)
                ever.append(q)
        else:
            for q in answered(e["text"], e.get("reply_to", {}), asked):
                del asked[q]
            unanswered.append((e["ts"], e["text"]))
    for q in s.get("closed", []):
        asked.pop(q, None)
    return asked, unanswered, ever


def logged_channel(name):
    """resolve() without asking Slack: (channel ID, state file)."""
    dm = load(DM_STATE).get("channel")
    if name in ("dm", dm):
        return dm, DM_STATE
    if name.startswith("#"):
        for path in glob.glob(os.path.join(DIR, "state-*.json")):
            if load(path).get("name") == name:
                return os.path.basename(path)[len("state-"):-len(".json")], path
        raise SystemExit(f"nothing posted or polled in {name} yet; with an older log, give the channel ID instead")
    return name, os.path.join(DIR, f"state-{name}.json")


def when(ts, form="%m-%d"):
    return time.strftime(form, time.localtime(float(ts))) if ts else "?"


def open_or_close(name, cmd):
    ch, path = logged_channel(name)
    lock = open(path + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    s = load(path)
    asked, unanswered, ever = waiting(ch, s)
    if cmd == "close":
        chosen = []
        for ref in sys.argv[4:]:
            hit = [q for q in ever if ref in (q, q.split(".")[0])]
            if not hit:
                raise SystemExit(f"no question {ref}")
            chosen += hit
        done = [q for q in chosen if q not in asked]
        chosen = [q for q in chosen if q in asked]
        s["closed"] = s.get("closed", []) + chosen
        save(path, s)
        for what, which in (("already closed", done), ("closed", chosen)):
            if which:
                print(what, *which)
        return
    if asked:
        print("Open questions:")
        for q, (ts, first) in asked.items():
            print(f"{q}  {when(ts)}  {first}")
    if unanswered:
        print("Messages from the user with no reply yet:")
        for ts, text in unanswered:
            print(f"{when(ts, '%m-%d %H:%M')}  {' '.join(text.split()) or '(no text)'}")
    if not asked and not unanswered:
        print("Nothing open.")


def main():
    name, who, cmd = sys.argv[1:4]
    if cmd != "upload":
        return command(name, who, cmd)
    # The wrapper's copy in the upload directory is this run's to delete, whether the upload worked or not: on any
    # failure (no token, unknown channel, a Slack error) it would otherwise stay there for good, one more per retry.
    try:
        return command(name, who, cmd)
    finally:
        try:
            os.remove(os.path.join(UPLOADS, os.path.basename(sys.argv[4])))
        except (FileNotFoundError, IndexError):
            pass


def command(name, who, cmd):
    os.makedirs(DIR, exist_ok=True)
    if cmd == "channels":
        for c in member_channels():
            print(json.dumps({"id": c["id"], "name": c["name"], "private": c.get("is_private", False)}))
        return
    if cmd == "upload-dir":
        os.makedirs(UPLOADS, exist_ok=True)
        print(UPLOADS)
        return
    if cmd in ("open", "close"):
        return open_or_close(name, cmd)
    if not USER:
        raise SystemExit(f"SLACK_DM_USER is not set: put the human's Slack member ID in {CONFIG} "
                         "or in the environment of the machine that runs slack_dm.py")
    ch, path = resolve(name)
    if ch is None:
        ch = dm_channel()
    # post and poll both rewrite the state file; the lock keeps a poll from dropping a new message number.
    lock = open(path + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    s = load(path)
    if name.startswith("#"):
        s["name"] = name  # for open and close, which do not ask Slack
    if cmd in ("post", "upload"):
        token()  # a missing token is not a message that may have gone out
        n = s.get("msg_no", 0) + 1
        # "{N}" stands for this message's number, so questions can be written {N}.1, {N}.2 before it is known.
        text = base64.b64decode(sys.argv[-1]).decode().strip().replace("{N}", str(n))
        text = f"#{n} {text}"
        if "--no-question" not in sys.argv[4:-1]:
            refuse_unnumbered(ch, text)
        if path != DM_STATE:  # channel messages reach the phone only when they mention the human
            text = f"<@{USER}> {text}"
        # The number is used up before the message goes out. Slack can post it while its answer does not arrive in
        # time; the human may already have seen #n then, and a second #n would make "n.1.A" ambiguous. Only when
        # Slack answers that it did not post it is the number free again (the lock keeps it ours meanwhile).
        s["msg_no"] = n
        save(path, s)
        try:
            if cmd == "post":
                r = api("chat.postMessage", channel=ch, text=text)
            else:
                r = upload(ch, sys.argv[4], text)
        except Refused:
            s["msg_no"] = n - 1
            save(path, s)
            raise
        except SystemExit as e:
            raise SystemExit(f"{e.code}\n#{n} may have been posted; the next message is #{n + 1}")
        # last_ts is not moved here: poll skips the bot's own messages by author, and moving it would drop a
        # reply the human sent between the last poll and this post.
        # An upload answers with the file id, not the message ts, so only a post logs one.
        # "read" is how far the human's messages were read; an upload gets "at", so that open can give it a day.
        more = {"read": s.get("last_ts", "0")} if "seen_ts" in s else {}
        if cmd == "upload":
            more["at"] = time.time()
        log("sent", ch, text, r["ts"] if cmd == "post" else None, **more)
        print(f"#{n} {r['ts']}")
    elif cmd in ("peek", "ack"):
        now = time.time()
        if s.get("poller", who) != who and now - s.get("polled_at", 0) < LEASE:
            raise SystemExit(f"{s['poller']} is polling this channel; use another channel (`slack-dm channels`)")
        oldest = s.get("last_ts", "0")
        if cmd == "peek":
            # last_ts stays put until the caller acks: a reply lost on the way back is fetched again, not dropped.
            # So an unread message comes back on every peek (a watch peeks every 30 s and leaves the human's messages
            # to poll); seen_ts, the newest message peeked so far, keeps it to one line in the log.
            seen = max(s.get("seen_ts", "0"), oldest, key=float)
            cursor = oldest
            for m in history_since(ch, oldest):
                if float(m["ts"]) <= float(oldest):
                    continue
                cursor = max(cursor, m["ts"], key=float)
                if from_user(m):
                    if float(m["ts"]) > float(seen):
                        log("received", ch, m.get("text", ""), m["ts"], **reply_to(m))
                    print(json.dumps({"ts": m["ts"], "text": m.get("text", ""), **reply_to(m), **what_was_asked(ch, m)},
                                     ensure_ascii=False), flush=True)
            s["seen_ts"] = max(seen, cursor, key=float)
            if cursor != oldest:
                print(json.dumps({"cursor": cursor}))
        else:
            s["last_ts"] = max(oldest, sys.argv[4], key=float)
        s["poller"], s["polled_at"] = who, now
        save(path, s)
    elif cmd == "unread":
        # Only a look, for a script: no read position, no poller lease and no log line, so it never gets in the way
        # of the agent that polls this channel.
        oldest = s.get("last_ts", "0")
        for m in history_since(ch, oldest):
            if float(m["ts"]) > float(oldest) and from_user(m):
                print(json.dumps({"ts": m["ts"]}))
    elif cmd == "get":
        # Read-only, so a caller can check who wrote a message (e.g. the human's consent) without touching the
        # message number, the read position or the poller. Only top-level messages: history has no thread replies.
        ts = sys.argv[4]
        msgs = api("conversations.history", channel=ch, oldest=ts, latest=ts, inclusive="true",
                   limit=1).get("messages", [])
        m = next((m for m in msgs if m["ts"] == ts), None)
        if m is None:
            raise SystemExit(f"no message {ts} in {ch}")
        link = api("chat.getPermalink", channel=ch, message_ts=ts)["permalink"]
        print(json.dumps({"channel": ch, "ts": ts, "from_user": from_user(m), "text": m.get("text", ""),
                          "permalink": link, **reply_to(m)}, ensure_ascii=False))
    else:
        raise SystemExit(f"unknown command {cmd!r}")


main()
