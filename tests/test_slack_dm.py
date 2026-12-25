"""Black-box tests for slack-dm: slack_dm.py run the way the wrapper runs it (script on stdin), and the wrapper itself
with a fake ssh/scp, both against a fake Slack API."""
import base64
import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "slack-dm" / "slack_dm.py"
WRAPPER = ROOT / "slack-dm" / "slack-dm"
USER = "UHUMAN1"
TOKEN = "test-token"


class FakeSlack:
    def __init__(self):
        self.posts, self.post_params, self.fail_next, self.history, self.history_error = [], [], False, [], None
        self.uploads, self.completed, self.channels, self.opened, self.auth = {}, [], [], [], []
        # Off: history returns every message (most tests). On: like the documented API, pages of the newest
        # `limit` messages after `oldest`, newest first, with has_more and response_metadata.next_cursor.
        self.history_paged = False
        self.http_status = 200  # the HTTP status of every API answer; Slack answers a rate limit with 429
        # 0: users.conversations returns every channel at once. N: N per page, with a next_cursor, as Slack does.
        self.channels_page_size, self.channel_cursors = 0, []
        self.errors = {}  # method -> what Slack answers instead: {"error": ..., and for missing_scope "needed": ...}
        # Seconds chat.postMessage waits before it answers, after it has taken the post: Slack posted the message,
        # but its answer comes too late for the script.
        self.post_delay = 0
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                method = self.path.rsplit("/", 1)[-1]
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/upload/"):
                    fake.uploads[method] = raw
                    self.send_response(200)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"OK")
                    return
                body = parse_qs(raw.decode())
                params = {k: v[0] for k, v in body.items()}
                with fake.lock:
                    fake.auth.append(self.headers.get("Authorization"))
                    if method in fake.errors:
                        out = {"ok": False, **fake.errors[method]}
                    elif method == "chat.postMessage":
                        if fake.fail_next:
                            fake.fail_next = False
                            out = {"ok": False, "error": "channel_not_found"}
                        else:
                            fake.posts.append(params["text"])
                            fake.post_params.append(params)
                            out = {"ok": True, "ts": f"{1000 + len(fake.posts)}.000100"}
                    elif method == "conversations.open":
                        fake.opened.append(params["users"])
                        out = {"ok": True, "channel": {"id": "D0DM"}}
                    elif method == "users.conversations":
                        fake.channel_cursors.append(params.get("cursor", ""))
                        size = fake.channels_page_size or len(fake.channels) or 1
                        start = int(params["cursor"].removeprefix("page-")) if params.get("cursor") else 0
                        nxt = f"page-{start + size}" if start + size < len(fake.channels) else ""
                        out = {"ok": True, "channels": fake.channels[start:start + size],
                               "response_metadata": {"next_cursor": nxt}}
                    elif method == "files.getUploadURLExternal":
                        out = {"ok": True, "file_id": "F1", "upload_url": fake.url.replace("/api/", "/upload/F1"),
                               "length": params["length"], "filename": params["filename"]}
                    elif method == "files.completeUploadExternal":
                        fake.completed.append(params)
                        out = {"ok": True, "files": [{"id": "F1"}]}
                    elif method == "conversations.history":
                        msgs = fake.history
                        if "latest" in params:  # a window, as get asks for one message; both ends only if inclusive
                            lo, hi = float(params["oldest"]), float(params["latest"])
                            if params.get("inclusive") in ("true", "1"):
                                msgs = [m for m in msgs if lo <= float(m["ts"]) <= hi]
                            else:
                                msgs = [m for m in msgs if lo < float(m["ts"]) < hi]
                            msgs = msgs[:int(params.get("limit", 100))]
                        extra = {}
                        if fake.history_paged:  # pages of `limit`, followed with the cursor of the page before
                            newest_first = sorted((m for m in msgs if float(m["ts"]) > float(params["oldest"])),
                                                  key=lambda m: -float(m["ts"]))
                            start = int(params["cursor"]) if params.get("cursor") else 0
                            end = start + int(params.get("limit", 100))
                            msgs = newest_first[start:end]
                            more = end < len(newest_first)
                            extra = {"has_more": more, "response_metadata": {"next_cursor": str(end) if more else ""}}
                        out = ({"ok": False, "error": fake.history_error} if fake.history_error
                               else {"ok": True, "messages": msgs, **extra})
                    elif method == "chat.getPermalink":
                        out = {"ok": True, "permalink": f"https://example.slack.com/archives/{params['channel']}/p"
                                                        f"{params['message_ts'].replace('.', '')}"}
                    else:
                        out = {"ok": False, "error": f"unexpected {method}"}
                if method == "chat.postMessage" and fake.post_delay:
                    time.sleep(fake.post_delay)  # outside the lock: other calls are answered meanwhile
                data = json.dumps(out).encode()
                try:
                    self.answer(data)
                except OSError:
                    pass  # the script gave up waiting and closed the connection

            def answer(self, data):
                self.send_response(fake.http_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/"


@pytest.fixture
def slack(tmp_path):
    """A fake Slack and a HOME whose ~/.config/slack-dm holds the human's ID and the bot token."""
    home = tmp_path / "home"
    conf = home / ".config/slack-dm"
    conf.mkdir(parents=True)
    (conf / "config").write_text(f"SLACK_DM_USER={USER}\n")
    (conf / "token").write_text(TOKEN + "\n")
    fake = FakeSlack()
    yield fake, home
    fake.server.shutdown()


def run(slack, cmd, *args, channel="C123", who="Orchestrator", env=None):
    fake, home = slack
    with open(SCRIPT) as script:
        return subprocess.run([sys.executable, "-", channel, who, cmd, *args], stdin=script, capture_output=True,
                              text=True, env={"HOME": str(home), "SLACK_DM_API": fake.url, "PATH": "/usr/bin:/bin",
                                              **(env or {})})


def b64(text):
    return base64.b64encode(text.encode()).decode()


def post(slack, text, **kw):
    return run(slack, "post", b64(text), **kw)


def state_dir(home):
    return home / ".local/state/slack-dm"


def test_posts_are_numbered_per_channel_and_the_number_is_printed(slack):
    fake, _ = slack
    first, second = post(slack, "[Orchestrator · x] hello"), post(slack, "[Orchestrator · x] again")
    assert first.returncode == 0, first.stderr
    assert fake.posts[0] == f"<@{USER}> #1 [Orchestrator · x] hello"
    assert fake.posts[1] == f"<@{USER}> #2 [Orchestrator · x] again"
    assert first.stdout.split()[0] == "#1" and second.stdout.split()[0] == "#2"


def test_each_channel_has_its_own_numbering(slack):
    fake, _ = slack
    post(slack, "a", channel="C1")
    post(slack, "b", channel="C2")
    post(slack, "c", channel="C1")
    assert [p.split()[1] for p in fake.posts] == ["#1", "#1", "#2"]


def test_failed_post_does_not_use_up_a_number(slack):
    fake, _ = slack
    fake.fail_next = True
    assert post(slack, "lost").returncode != 0
    post(slack, "kept")
    assert fake.posts == [f"<@{USER}> #1 kept"]


def test_a_post_slack_took_but_answered_too_late_keeps_its_number(slack):
    # The human answers by number ("1.A"): a second message with the same number makes that answer ambiguous. Slack
    # posted #1 but answered after the script's 30-s limit; the script cannot tell, so #1 must not be used again.
    fake, _ = slack
    fake.post_delay = 35
    late = post(slack, "first")
    fake.post_delay = 0
    again = post(slack, "second")
    assert again.returncode == 0, again.stderr
    assert [p.split()[1] for p in fake.posts] == ["#1", "#2"]
    assert again.stdout.split()[0] == "#2"
    assert late.returncode != 0
    assert "#1 may have been posted" in late.stderr, late.stderr


@pytest.mark.parametrize("first", ["dm", "D0DM"])
def test_the_dm_by_name_and_by_its_id_share_one_numbering(slack, first):
    # `slack-dm channels` lists no DM, but an agent can learn the DM's ID from a permalink or from get, and pass it as
    # --channel. It is the same conversation, so the human's numbers must not start again at #1.
    fake, _ = slack
    other = "D0DM" if first == "dm" else "dm"
    for channel in (first, other, first):
        r = post(slack, "x", channel=channel)
        assert r.returncode == 0, r.stderr
    assert [p.split()[0] for p in fake.posts] == ["#1", "#2", "#3"]  # a DM mentions nobody
    assert {p["channel"] for p in fake.post_params} == {"D0DM"}


def test_polling_between_posts_keeps_the_counter(slack):
    fake, _ = slack
    post(slack, "one")
    fake.history = [{"ts": "2000.1", "user": USER, "text": "1.A"}]
    peeked = run(slack, "peek")
    lines = [json.loads(l) for l in peeked.stdout.splitlines()]
    assert lines[0]["text"] == "1.A" and lines[1] == {"cursor": "2000.1"}
    assert run(slack, "ack", "2000.1").returncode == 0
    post(slack, "two")
    assert fake.posts[-1].split()[1] == "#2"


def test_concurrent_posts_get_distinct_numbers(slack):
    fake, _ = slack
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda i: post(slack, f"m{i}"), range(12)))
    assert all(r.returncode == 0 for r in results), [r.stderr for r in results]
    assert sorted(int(p.split()[1][1:]) for p in fake.posts) == list(range(1, 13))


def test_question_placeholder_becomes_the_message_number(slack):
    # Regression: an agent guessing the next number wrote the questions of #17 as "16.1"; {N}.1 lets post fill it in.
    fake, _ = slack
    post(slack, "first")
    post(slack, "{N}.1 pick one\n{N}.2 another")
    assert fake.posts[-1] == f"<@{USER}> #2 2.1 pick one\n2.2 another"


def test_dm_is_opened_once_and_its_messages_mention_nobody(slack):
    fake, _ = slack
    post(slack, "one", channel="dm")
    post(slack, "two", channel="dm")
    assert fake.opened == [USER]
    assert fake.posts == ["#1 one", "#2 two"]
    assert {p["channel"] for p in fake.post_params} == {"D0DM"}


def test_channel_name_resolves_to_its_id_and_channels_lists_them(slack):
    fake, _ = slack
    fake.channels = [{"id": "C777", "name": "proj", "is_private": True}]
    assert post(slack, "x", channel="#proj").returncode == 0
    assert fake.post_params[-1]["channel"] == "C777"
    listed = run(slack, "channels", channel="-")
    assert [json.loads(l) for l in listed.stdout.splitlines()] == [{"id": "C777", "name": "proj", "private": True}]
    missing = post(slack, "x", channel="#nope")
    assert missing.returncode != 0 and "not in #nope" in missing.stderr


def test_peek_prints_only_the_humans_messages(slack):
    fake, _ = slack
    fake.history = [{"ts": "2000.3", "user": USER, "text": "mine"},
                    {"ts": "2000.1", "user": "UOTHER1", "text": "someone else"},
                    {"ts": "2000.2", "user": USER, "bot_id": "B1", "text": "posted by a bot"}]
    lines = [json.loads(l) for l in run(slack, "peek").stdout.splitlines()]
    assert lines == [{"ts": "2000.3", "text": "mine"}, {"cursor": "2000.3"}]


def test_a_second_poller_on_the_same_channel_is_refused_until_the_lease_ends(slack):
    _, home = slack
    assert run(slack, "peek", who="agent-a").returncode == 0
    refused = run(slack, "peek", who="agent-b")
    assert refused.returncode != 0 and "agent-a is polling this channel" in refused.stderr
    assert run(slack, "peek", who="agent-b", channel="C999").returncode == 0  # other channels are free
    state = state_dir(home) / "state-C123.json"
    s = json.loads(state.read_text())
    s["polled_at"] -= 121
    state.write_text(json.dumps(s))
    assert run(slack, "peek", who="agent-b").returncode == 0


def test_bot_token_is_read_from_the_token_file(slack):
    fake, _ = slack
    assert post(slack, "x").returncode == 0
    assert set(fake.auth) == {f"Bearer {TOKEN}"}


def test_token_command_wins_over_the_token_file(slack):
    fake, _ = slack
    assert post(slack, "x", env={"SLACK_DM_TOKEN_CMD": "printf '%s\\n' from-command"}).returncode == 0
    assert set(fake.auth) == {"Bearer from-command"}
    failed = post(slack, "x", env={"SLACK_DM_TOKEN_CMD": "exit 3"})
    assert failed.returncode != 0 and "exited with 3" in failed.stderr


def test_a_token_command_that_hangs_fails_after_30_seconds(wrapper):
    # Without a limit, a password manager waiting for a passphrase while the human is away hung every local poll,
    # and with it `watch --until`, forever.
    _, _, call = wrapper
    r = call("poll", host=None, SLACK_DM_TOKEN_CMD="sleep 100")
    assert r.returncode != 0 and "SLACK_DM_TOKEN_CMD did not finish within 30 s" in r.stderr


def test_missing_token_or_user_is_reported(slack):
    fake, home = slack
    (home / ".config/slack-dm/token").unlink()
    no_token = post(slack, "x")
    assert no_token.returncode != 0 and "SLACK_DM_TOKEN_CMD" in no_token.stderr
    (home / ".config/slack-dm/config").write_text("")
    no_user = post(slack, "x", env={"SLACK_DM_TOKEN_CMD": "echo t"})
    assert no_user.returncode != 0 and "SLACK_DM_USER is not set" in no_user.stderr
    assert fake.posts == []


# --- the mistakes a new user makes while setting up: each error says what to do -----------------------------------

@pytest.mark.parametrize("method, answer, channel, says", [
    ("chat.postMessage", {"error": "invalid_auth"}, "dm", ["xoxb-", ".config/slack-dm/token"]),
    ("conversations.open", {"error": "user_not_found"}, "dm", [f"'{USER}'", "Copy member ID", "SLACK_DM_USER"]),
    ("chat.postMessage", {"error": "missing_scope", "needed": "chat:write"}, "dm", ["chat:write", "Reinstall"]),
    ("chat.postMessage", {"error": "not_in_channel"}, "C123", ["/invite @slack-dm"]),
])
def test_a_setup_mistake_says_what_to_do(slack, method, answer, channel, says):
    fake, _ = slack
    fake.errors = {method: answer}
    r = post(slack, "x", channel=channel)
    assert r.returncode != 0 and r.stderr.startswith(f"{method}: {answer['error']}\n"), r.stderr
    assert [s for s in says if s not in r.stderr] == [], r.stderr


def test_a_channel_the_bot_was_not_invited_to_says_to_invite_it(slack):
    r = post(slack, "x", channel="#orchestrator")
    assert r.returncode != 0 and "/invite @slack-dm" in r.stderr, r.stderr


def test_a_corrected_member_id_gets_the_dm(slack):
    # A wrong ID that exists (a colleague's) opens a DM with them; once corrected, messages must not stay there.
    fake, _ = slack
    post(slack, "one", channel="dm", env={"SLACK_DM_USER": "UWRONG1"})
    post(slack, "two", channel="dm")
    post(slack, "three", channel="dm")
    assert fake.opened == ["UWRONG1", USER]


def test_environment_wins_over_the_config_file(slack):
    fake, home = slack
    other = home / "elsewhere"
    assert post(slack, "x", env={"SLACK_DM_USER": "UENV1", "SLACK_DM_STATE_DIR": str(other)}).returncode == 0
    assert fake.posts == ["<@UENV1> #1 x"]
    assert (other / "state-C123.json").exists() and not state_dir(home).exists()


def test_upload_only_takes_files_from_the_upload_directory(slack):
    fake, home = slack
    victim = home / "keep.txt"
    victim.write_text("not for Slack")
    r = run(slack, "upload", "../../keep.txt", b64("hi"))
    assert r.returncode != 0 and "no file keep.txt" in r.stderr
    assert victim.exists() and fake.completed == []


def log_lines(home):
    return (state_dir(home) / "dm.log").read_text().splitlines()


def test_a_sent_message_is_logged_with_its_slack_ts(slack):
    # A reader of dm.log (e.g. a dashboard) links "#N" to the message in Slack, and a link needs the message ts.
    _, home = slack
    post(slack, "[Orchestrator · x] hello")
    line = log_lines(home)[-1]
    assert json.loads(line) == {"kind": "sent", "channel": "C123", "text": f"<@{USER}> #1 [Orchestrator · x] hello",
                                "ts": "1001.000100"}
    # The old keys come first, in the old order, so a reader that greps the old layout still matches.
    assert line.startswith('{"kind": "sent", "channel": "C123", "text": ')


def test_a_received_message_is_logged_with_its_slack_ts(slack):
    fake, home = slack
    fake.history = [{"ts": "2000.1", "user": USER, "text": "1.A"}]
    run(slack, "peek")
    assert json.loads(log_lines(home)[-1]) == {"kind": "received", "channel": "C123", "text": "1.A", "ts": "2000.1"}


# --- the wrapper, as agents call it: here, or over ssh on the host named by SLACK_DM_HOST -------------------

@pytest.fixture
def wrapper(slack, tmp_path):
    """slack-dm with a fake ssh that runs the remote command here; it fails while ACK_FAILS exists and the
    command is an ack, like a connection reset after the host already answered the poll."""
    fake, home = slack
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text(
        "#!/bin/bash\n"
        'echo "$*" >> "$SSH_CALLS"\n'
        'cmd="${@: -1}"\n'
        'if [[ -e "$ACK_FAILS" && "$cmd" == *" ack "* ]]; then echo "Connection reset" >&2; exit 255; fi\n'
        'if [[ -e "$SSH_WARNS" ]]; then echo "ControlSocket /x already exists, disabling multiplexing" >&2; fi\n'
        # Like the real ssh: without -n it reads its stdin to the end, whether or not the remote command wants it.
        'if [[ " $* " == *" -n "* ]]; then exec bash -c "$cmd" </dev/null; fi\n'
        'bash -c "$cmd"; rc=$?; cat >/dev/null; exit $rc\n')
    (bin_dir / "ssh").chmod(0o755)
    # scp SRC HOST:DST copies into the fake host; a relative DST is under its HOME, as with the real scp.
    (bin_dir / "scp").write_text('#!/bin/bash\nsrc="${@: -2:1}"; dst="${@: -1}"; dst="${dst#*:}"\n'
                                 '[[ $dst == /* ]] || dst="$HOME/$dst"\n'
                                 'mkdir -p "$(dirname "$dst")" && cp "$src" "$dst"\n')
    (bin_dir / "scp").chmod(0o755)
    env = {"HOME": str(home), "SLACK_DM_API": fake.url,
           "PATH": f"{bin_dir}:{Path(sys.executable).parent}:/usr/bin:/bin",
           "ACK_FAILS": str(tmp_path / "ack-fails"), "SSH_WARNS": str(tmp_path / "ssh-warns"),
           "SSH_CALLS": str(tmp_path / "ssh-calls")}

    def call(*args, stdin="", host="testhost", opts=("--channel", "C123", "--as", "Orchestrator"), **extra_env):
        e = {**env, **({"SLACK_DM_HOST": host} if host else {}), **extra_env}
        return subprocess.run(["bash", str(WRAPPER), *opts, *args],
                              input=stdin, capture_output=True, text=True, env=e, cwd=tmp_path, timeout=60)
    call.env, call.cwd = {**env, "SLACK_DM_HOST": "testhost"}, tmp_path  # for a background watcher, see start()
    return fake, tmp_path / "ack-fails", call


def ssh_calls(tmp_path):
    path = tmp_path / "ssh-calls"
    return path.read_text().splitlines() if path.exists() else []


def test_message_is_redelivered_when_the_link_drops_before_it_is_marked_read(wrapper):
    # Regression: the old poll marked messages read before they reached the agent; a connection reset lost 3 replies.
    fake, ack_fails, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "3.1A 3.3A"}]
    ack_fails.touch()
    first = call("poll")
    assert "3.1A 3.3A" in first.stdout
    ack_fails.unlink()
    second = call("poll")  # the read mark never reached the host, so the message comes again
    assert "3.1A 3.3A" in second.stdout, second.stderr
    third = call("poll")
    assert third.stdout.strip() == "", third.stdout


def test_watch_once_delivers_then_marks_read(wrapper):
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "13.1 A"}]
    r = call("watch", "--once", "--interval", "1")
    assert json.loads(r.stdout.splitlines()[0])["text"] == "13.1 A", r.stderr
    assert call("poll").stdout.strip() == ""


def test_upload_sends_the_file_with_a_numbered_comment_and_cleans_up(wrapper, slack, tmp_path):
    fake, _, call = wrapper
    _, home = slack
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"\x00video-bytes\xff")
    post(slack, "earlier")
    r = call("upload", str(video), stdin="{N}.1 accept or discard?")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[0] == "#2"
    assert fake.uploads["F1"] == b"\x00video-bytes\xff"
    done = fake.completed[0]
    assert json.loads(done["files"])[0]["id"] == "F1" and done["channel_id"] == "C123"
    assert done["initial_comment"].startswith(f"<@{USER}> #2 [Orchestrator · ")
    assert "2.1 accept or discard?" in done["initial_comment"]
    assert not any((state_dir(home) / "uploads").glob("*"))  # no copy left on the host
    assert video.exists() and ssh_calls(tmp_path)


def test_an_upload_is_logged_without_a_ts(wrapper, slack, tmp_path):
    # files.completeUploadExternal answers with the file, not with the message, so there is no message ts to log.
    _, _, call = wrapper
    _, home = slack
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"v")
    assert call("upload", str(video), stdin="clip").returncode == 0
    entry = json.loads(log_lines(home)[-1])
    assert entry["kind"] == "sent" and entry["text"].endswith("clip") and "ts" not in entry


def test_upload_keeps_the_message_text_when_ssh_reads_stdin(wrapper, tmp_path):
    # Regression 2026-11-04: an ssh without -n ran before the text was read from the pipe and swallowed it; the message
    # went out with only its header, and its questions were never seen.
    fake, _, call = wrapper
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG")
    text = "{N}.1 which one?\n{N}.2 and this?"
    for _ in range(3):
        assert call("upload", str(png), stdin=text).returncode == 0
    assert len(fake.completed) == 3
    for done in fake.completed:
        assert ".1 which one?\n" in done["initial_comment"] and ".2 and this?" in done["initial_comment"]


def test_watch_does_not_pass_ssh_warnings_off_as_messages(wrapper, tmp_path):
    # Regression: "ControlSocket ... already exists, disabling multiplexing" from ssh reached the agent as if the
    # human had written it.
    fake, _, call = wrapper
    (tmp_path / "ssh-warns").touch()
    fake.history = [{"ts": "2000.1", "user": USER, "text": "54.1.A"}]
    r = call("watch", "--once", "--interval", "1")
    lines = r.stdout.splitlines()
    assert [json.loads(l)["text"] for l in lines] == ["54.1.A"], r.stdout


def test_watch_ends_at_the_until_time(wrapper):
    _, _, call = wrapper
    r = call("watch", "--until", "1 minute ago", "--interval", "1")
    assert r.returncode == 0 and r.stdout.startswith("SLACK WATCH END"), r.stderr


def test_watch_reports_the_third_failure_in_a_row_and_keeps_going(wrapper):
    fake, _, call = wrapper
    fake.history_error = "ratelimited"
    r = call("watch", "--until", "2 seconds", "--interval", "0.1")
    out = r.stdout.splitlines()
    assert [l for l in out if l.startswith("SLACK POLL FAILING x")][:1] == [
        "SLACK POLL FAILING x3: conversations.history: ratelimited"], r.stdout
    assert not any(l.startswith(("SLACK POLL FAILING x1", "SLACK POLL FAILING x2")) for l in out)
    assert out[-1].startswith("SLACK WATCH END")


def test_without_a_host_everything_runs_here(wrapper, tmp_path):
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "1.A"}]
    sent = call("post", stdin="hello", host=None)
    assert sent.stdout.startswith("#1 "), sent.stderr
    assert fake.posts == [f"<@{USER}> #1 [Orchestrator · {tmp_path.name}] hello"]
    assert json.loads(call("poll", host=None).stdout)["text"] == "1.A"
    assert call("poll", host=None).stdout == ""
    assert ssh_calls(tmp_path) == []


def test_local_upload_shares_a_copy_and_keeps_the_original(wrapper, slack, tmp_path):
    fake, _, call = wrapper
    _, home = slack
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"local-bytes")
    r = call("upload", str(video), stdin="here it is", host=None)
    assert r.returncode == 0, r.stderr
    assert fake.uploads["F1"] == b"local-bytes" and "#1 [Orchestrator" in fake.completed[0]["initial_comment"]
    assert video.read_bytes() == b"local-bytes"
    assert not any((state_dir(home) / "uploads").glob("*"))
    assert ssh_calls(tmp_path) == []


def test_wrapper_and_helper_read_the_same_config_file(wrapper, slack, tmp_path):
    fake, _, call = wrapper
    _, home = slack
    (home / ".config/slack-dm/config").write_text(
        "# the host runs slack_dm.py\n"
        'SLACK_DM_USER = "UHUMAN2"\n'
        "SLACK_DM_HOST=testhost\n"
        "SLACK_DM_AS='Night Shift'\n"
        "SLACK_DM_CHANNEL=C777\n")
    r = call("post", stdin="hello", host=None, opts=())
    assert r.returncode == 0, r.stderr
    assert fake.posts == [f"<@UHUMAN2> #1 [Night Shift · {tmp_path.name}] hello"]
    assert fake.post_params[-1]["channel"] == "C777" and len(ssh_calls(tmp_path)) == 1
    assert call("post", stdin="again", host="local", opts=()).returncode == 0  # the environment wins
    assert len(ssh_calls(tmp_path)) == 1 and fake.posts[-1].startswith("<@UHUMAN2> #2 [Night Shift")


def test_help_prints_the_usage(wrapper):
    _, _, call = wrapper
    r = call("--help", opts=())
    assert r.returncode == 0 and "slack-dm channels" in r.stdout and not r.stdout.startswith("#")
    bad = call("frobnicate", opts=())
    assert bad.returncode == 2 and "slack-dm channels" in bad.stderr


# --- get: one message by its ts, for a caller that checks who wrote it (e.g. the human's consent) -----------

def state_files(home):
    return {p.name: p.read_bytes() for p in state_dir(home).iterdir()}


def test_get_prints_the_humans_message_with_its_permalink(slack):
    fake, _ = slack
    fake.history = [{"ts": "2000.1", "user": USER, "text": "3.1 merge"}, {"ts": "2000.2", "user": USER, "text": "later"}]
    r = run(slack, "get", "2000.1")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"channel": "C123", "ts": "2000.1", "from_user": True, "text": "3.1 merge",
                                    "permalink": "https://example.slack.com/archives/C123/p20001"}


def test_get_says_a_message_from_a_bot_or_someone_else_is_not_from_the_user(slack):
    fake, _ = slack
    fake.history = [{"ts": "2000.1", "user": USER, "bot_id": "B1", "text": "posted by a bot as the human"},
                    {"ts": "2000.2", "user": "UOTHER1", "text": "someone else"},
                    {"ts": "2000.3", "bot_id": "B1", "text": "#4 merge?"}]
    for ts in ("2000.1", "2000.2", "2000.3"):
        r = run(slack, "get", ts)
        assert r.returncode == 0 and json.loads(r.stdout)["from_user"] is False, (ts, r.stdout, r.stderr)


def test_get_of_a_missing_message_fails(slack):
    fake, _ = slack
    fake.history = [{"ts": "2000.1", "user": USER, "text": "near, but not it"}]
    r = run(slack, "get", "2000.2")
    assert r.returncode != 0 and r.stdout == "" and "2000.2" in r.stderr


def test_get_changes_no_state_and_ignores_the_poll_lease(slack):
    fake, home = slack
    post(slack, "one")
    fake.history = [{"ts": "2000.1", "user": USER, "text": "1.A"}]
    assert run(slack, "peek", who="agent-a").returncode == 0  # agent-a now holds the poll lease
    before = state_files(home)
    r = run(slack, "get", "2000.1", who="agent-b")
    assert r.returncode == 0, r.stderr
    assert state_files(home) == before  # no message number, read position, lease or log line changed
    assert "1.A" in run(slack, "peek", who="agent-a").stdout  # still unread for the poller
    post(slack, "two")
    assert fake.posts[-1].split()[1] == "#2"


def test_get_goes_through_the_wrapper(wrapper):
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "ok"}]
    r = call("get", "2000.1")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["from_user"] is True
    assert call("get").returncode == 2


# --- a watcher whose output does not reach the agent ----------------------------------------------------------------
# Regression: an orchestrator ran `watch ... 2>&1 | grep --line-buffered -v ...` in a Claude Code Monitor. That grep
# (Claude Code's shell runs its own ugrep for it) passed each line on only when the next one arrived, and a Monitor
# kills its command after 30 minutes. The watch had marked every message read as soon as it printed it, so the newest
# message before each kill died in the pipe, and no later poll brought it back: 7 of the human's messages in a day.

# Passes each line on only when the next one arrives, as that grep did.
HOLD_NEWEST_LINE = ("import sys\n"
                    "held = None\n"
                    "for line in iter(sys.stdin.readline, ''):\n"
                    "    if held is not None:\n"
                    "        sys.stdout.write(held)\n"
                    "        sys.stdout.flush()\n"
                    "    held = line\n"
                    "if held is not None:\n"
                    "    sys.stdout.write(held)\n")

# The grep of Claude Code's shell: a function that runs the claude binary as ugrep with these options.
CLAUDE_CODE_GREP = ("(exec -a ugrep {} -G --ignore-files --hidden -I --exclude-dir=.git --exclude-dir=.svn "
                    "--exclude-dir=.hg --exclude-dir=.bzr --exclude-dir=.jj --exclude-dir=.sl "
                    "--line-buffered -v mux_client_request_session)")
FILTERS = [pytest.param("python3 -u hold.py", id="holds-the-newest-line"),
           pytest.param(CLAUDE_CODE_GREP.format(os.environ.get("SLACK_DM_TEST_CLAUDE_BIN")), id="claude-code-grep",
                        marks=pytest.mark.skipif(not os.environ.get("SLACK_DM_TEST_CLAUDE_BIN"),
                                                 reason="set SLACK_DM_TEST_CLAUDE_BIN to a claude binary"))]


def start(call, command):
    """Run command in the background the way a Monitor does: in its own process group, its stdout read by us."""
    return subprocess.Popen(["bash", "-c", command], env=call.env, cwd=call.cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, start_new_session=True)


def kill(proc):
    """Kill the whole command the way a Monitor does when it expires; return what had reached us by then."""
    os.killpg(proc.pid, signal.SIGKILL)
    out = proc.stdout.read()
    proc.wait()
    return out


def wait_for(check, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def received(home):
    """The human's messages the helper has fetched from Slack, from its log."""
    try:
        entries = [json.loads(l) for l in log_lines(home)]
    except FileNotFoundError:
        return []
    return [e["text"] for e in entries if e["kind"] == "received"]


def texts(output):
    """The human's messages in the output of a watcher or of poll; any other line is a notice."""
    return [json.loads(l)["text"] for l in output.splitlines() if l.startswith('{"ts"')]


def watch_cmd(*opts):
    return f"bash {WRAPPER} --channel C123 --as Orchestrator watch " + " ".join(opts)


@pytest.mark.parametrize("pipe_filter", FILTERS)
def test_a_watcher_killed_with_a_message_still_in_its_pipe_loses_no_message(wrapper, slack, tmp_path, pipe_filter):
    fake, _, call = wrapper
    _, home = slack
    (tmp_path / "hold.py").write_text(HOLD_NEWEST_LINE)
    watcher = start(call, watch_cmd("--interval 0.2", "2>&1 |", pipe_filter))
    fake.history = [{"ts": "2000.1", "user": USER, "text": "first"}]
    assert wait_for(lambda: received(home) == ["first"])
    fake.history = fake.history + [{"ts": "2000.2", "user": USER, "text": "second"}]
    assert wait_for(lambda: received(home) == ["first", "second"])
    time.sleep(1)  # a few more rounds of the watch, with nothing new to print
    got = texts(kill(watcher))
    later = texts(call("poll").stdout)
    assert sorted(got + later) == ["first", "second"], (got, later)


def test_a_watcher_nobody_reads_takes_no_message_from_another_with_the_same_name(wrapper, slack, tmp_path):
    # Both poll as "Orchestrator · <dir>", so the lease lets both in: a stale watcher (one left running, or another
    # agent with the same --as in a directory of the same name) printing into a pipe nobody reads any more.
    fake, _, call = wrapper
    _, home = slack
    live = start(call, watch_cmd("--interval 5"))
    assert wait_for(lambda: (state_dir(home) / "state-C123.json").exists())  # its first poll is done
    stale = start(call, watch_cmd("--interval 0.2", "> /dev/null"))
    fake.history = [{"ts": "2000.1", "user": USER, "text": "9.1 A"}]
    assert wait_for(lambda: "9.1 A" in received(home))
    time.sleep(1)
    got = texts(kill(live))
    kill(stale)
    assert got + texts(call("poll").stdout) == ["9.1 A"]


def test_poll_leaves_the_messages_unread_when_its_output_cannot_be_written(wrapper):
    # The reader has gone away (its end of the pipe is closed). With SIGPIPE ignored, as some shells leave it, the
    # write fails instead of killing poll, and poll must not mark the messages read then.
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "keep me"}]
    r, w = os.pipe()
    os.close(r)
    try:
        subprocess.run(["bash", "-c", f"trap '' PIPE; exec bash {WRAPPER} --channel C123 --as Orchestrator poll"],
                       stdout=w, stderr=subprocess.DEVNULL, env=call.env, cwd=call.cwd, timeout=60)
    finally:
        os.close(w)
    assert texts(call("poll").stdout) == ["keep me"]


def test_watch_says_how_to_read_waiting_messages_and_reminds_until_they_are_read(wrapper, tmp_path):
    fake, _, call = wrapper
    (tmp_path / "ssh-warns").touch()
    watcher = start(call, watch_cmd("--interval 0.2", "--remind 1"))
    fake.history = [{"ts": "2000.1", "user": USER, "text": "5.1 B"}]
    time.sleep(2.5)
    out = kill(watcher).splitlines()
    assert len(out) >= 2 and all(l.startswith("SLACK UNREAD 1 ") for l in out), out  # no text, no ssh warning
    command = out[0].split("read them with: ", 1)[1]
    assert not set("&<>") & set(command), command  # a Claude Code notification shows "&" as "&amp;"
    env = {k: v for k, v in call.env.items() if k != "SLACK_DM_HOST"}  # the command carries the host itself
    before = len(ssh_calls(tmp_path))
    got = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=env, timeout=60)
    assert texts(got.stdout) == ["5.1 B"], got.stderr
    assert any(" testhost " in c and " peek" in c for c in ssh_calls(tmp_path)[before:])  # read on the same host
    quiet = start(call, watch_cmd("--interval 0.2", "--remind 1"))
    time.sleep(1.5)
    assert kill(quiet) == ""  # read now, so there is nothing to say


def test_the_poll_command_of_a_local_watch_reads_the_watchers_own_state(wrapper, tmp_path):
    # Without a host, the settings of the watcher's environment (here its state directory) decide which state poll
    # reads. The agent's shell may lack them; then its poll would read and mark another state, and the watch would
    # keep saying the messages are unread.
    fake, _, call = wrapper
    agent_env = {k: v for k, v in call.env.items() if k != "SLACK_DM_HOST"}
    watcher_env = {**agent_env, "SLACK_DM_STATE_DIR": str(tmp_path / "watcher-state")}
    fake.history = [{"ts": "2000.1", "user": USER, "text": "x"}]
    watch = f"exec {watch_cmd('--interval 0.2', '--until +2seconds')}"
    first = subprocess.run(["bash", "-c", watch], capture_output=True, text=True, env=watcher_env, cwd=tmp_path,
                           timeout=60)
    notice = first.stdout.splitlines()[0]
    assert notice.startswith("SLACK UNREAD 1 "), first.stdout
    got = subprocess.run(["bash", "-c", notice.split("read them with: ", 1)[1]], capture_output=True, text=True,
                         env=agent_env, timeout=60)
    assert texts(got.stdout) == ["x"], got.stderr
    again = subprocess.run(["bash", "-c", watch], capture_output=True, text=True, env=watcher_env, cwd=tmp_path,
                           timeout=60)
    assert not again.stdout.startswith("SLACK UNREAD"), again.stdout


def test_watch_marks_read_what_is_not_from_the_human(wrapper, slack, tmp_path):
    # Only the human's messages wait for poll; the bot's own reports are passed over, so each peek stays short.
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "bot_id": "B1", "text": "#1 report"}]
    watcher = start(call, watch_cmd("--interval 0.2"))
    time.sleep(1)
    assert kill(watcher) == ""
    assert run(slack, "peek", who=f"Orchestrator · {tmp_path.name}").stdout == ""


def test_a_message_peeked_again_is_logged_once(slack):
    # Unread messages come back on every peek until they are marked read; the log keeps one line per message.
    fake, home = slack
    fake.history = [{"ts": "2000.1", "user": USER, "text": "1.A"}]
    run(slack, "peek")
    fake.history = fake.history + [{"ts": "2000.2", "user": USER, "text": "1.B"}]
    assert "1.A" in run(slack, "peek").stdout
    assert received(home) == ["1.A", "1.B"]


# --- a reply in a thread: which message it answers --------------------------------------------------------------
# Regression: the human answered a numbered message in its thread (and sent the reply to the channel too). poll gave
# only the text, and the agent took it for an answer to another message. Slack returns such a reply (subtype
# thread_broadcast) with its parent message as "root".

def broadcast(ts, text, root):
    """A reply in the thread of root that is also sent to the channel, as conversations.history returns it."""
    return {"ts": ts, "user": USER, "subtype": "thread_broadcast", "thread_ts": root["ts"], "text": text,
            "root": {**root, "thread_ts": root["ts"], "reply_count": 1}}


def test_a_reply_in_a_thread_says_which_numbered_message_it_answers(slack):
    fake, _ = slack
    parent = {"ts": "2000.1", "bot_id": "B1",
              "text": f"<@{USER}> #264 [Orchestrator · orchestrator] Two dashboard drafts, pick one"}
    fake.history = [parent, broadcast("2000.2", "make it 2D", parent), {"ts": "2000.3", "user": USER, "text": "other"}]
    lines = [json.loads(l) for l in run(slack, "peek").stdout.splitlines()]
    assert lines[0] == {"ts": "2000.2", "text": "make it 2D",
                        "reply_to": {"ts": "2000.1", "number": "#264", "head": "Two dashboard drafts, pick one"}}
    assert lines[1] == {"ts": "2000.3", "text": "other"}  # a message in the channel itself stays as it was


def test_a_reply_to_a_shared_file_names_the_file(slack):
    fake, _ = slack
    parent = {"ts": "2000.1", "bot_id": "B1", "text": f"<@{USER}> #281 [Orchestrator · orchestrator]",
              "files": [{"id": "F1", "name": "town-desktop.png", "title": "town-desktop.png"}]}
    fake.history = [broadcast("2000.2", "this one looks good", parent)]
    line = json.loads(run(slack, "peek").stdout.splitlines()[0])
    assert line["reply_to"] == {"ts": "2000.1", "number": "#281", "head": "[file town-desktop.png]"}


def test_a_reply_under_the_humans_own_message_quotes_its_start(slack):
    # "Did you do this one?" in the thread of the human's own earlier message, which has no number.
    fake, _ = slack
    parent = {"ts": "2000.1", "user": USER,
              "text": "288 check the content again for private details, and put the renamed video into the README"}
    fake.history = [broadcast("2000.2", "did you do this one?", parent)]
    reply_to = json.loads(run(slack, "peek").stdout.splitlines()[0])["reply_to"]
    assert reply_to["ts"] == "2000.1" and reply_to["number"] is None
    assert parent["text"].startswith(reply_to["head"]) and 20 <= len(reply_to["head"]) < len(parent["text"])


def test_poll_and_get_say_which_message_a_reply_answers(wrapper):
    fake, _, call = wrapper
    parent = {"ts": "2000.1", "bot_id": "B1", "text": f"<@{USER}> #264 [Orchestrator · orchestrator] 2.5D drafts"}
    fake.history = [parent, broadcast("2000.2", "make it 2D", parent)]
    got = call("get", "2000.2")
    assert json.loads(got.stdout)["reply_to"] == {"ts": "2000.1", "number": "#264", "head": "2.5D drafts"}, got.stderr
    polled = call("poll")
    assert json.loads(polled.stdout.splitlines()[0])["reply_to"]["number"] == "#264", polled.stderr


def test_a_link_at_the_start_of_the_parent_leaves_room_for_its_words(slack):
    # Regression: the parent began with a Slack link, and its first 40 characters were all URL.
    fake, _ = slack
    url = "https://example.slack.com/archives/C1/p1793581355109929"
    parent = {"ts": "2000.1", "user": USER, "text": f"<{url}|{url}> roll back <{url}>\n\nand fix"}
    fake.history = [broadcast("2000.2", "this has to change on the server, how far are you?", parent)]
    assert json.loads(run(slack, "peek").stdout.splitlines()[0])["reply_to"]["head"] == "[link] roll back [link] and fix"


# --- gaps: failures that must not look like success, ordering, quoting, config ---------------------------------------

@pytest.mark.parametrize("host", ["testhost", None], ids=["over-ssh", "local"])
def test_a_post_slack_refuses_fails_and_prints_no_number(wrapper, host):
    # An agent that sees exit 0 believes the human got the question and waits for an answer that cannot come.
    fake, _, call = wrapper
    fake.fail_next = True
    r = call("post", stdin="are you there?", host=host)
    assert r.returncode != 0 and r.stdout == "" and "channel_not_found" in r.stderr
    assert call("post", stdin="again", host=host).stdout.startswith("#1 ")


@pytest.mark.parametrize("host", ["testhost", None], ids=["over-ssh", "local"])
def test_a_poll_that_cannot_read_slack_fails_instead_of_saying_nothing_came(wrapper, host):
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "waiting for you"}]
    fake.history_error = "ratelimited"
    r = call("poll", host=host)
    assert r.returncode != 0 and r.stdout == "" and "ratelimited" in r.stderr
    fake.history_error = None
    assert texts(call("poll", host=host).stdout) == ["waiting for you"]


def test_a_reply_sent_just_before_a_post_is_still_delivered(slack):
    # post must not move the read position to its own message: the human's reply from a moment earlier would be
    # skipped for good.
    fake, _ = slack
    fake.history = [{"ts": "1000.5", "user": USER, "text": "1.A"}]
    assert post(slack, "next question").stdout.startswith("#1 1001.")
    assert texts(run(slack, "peek").stdout) == ["1.A"]


def test_peek_gives_the_humans_messages_oldest_first(slack):
    # Slack returns history newest first; an agent reading "3.1.A" then "3.1.B" must see the later answer last.
    fake, _ = slack
    fake.history = [{"ts": "2000.3", "user": USER, "text": "third"}, {"ts": "2000.1", "user": USER, "text": "first"},
                    {"ts": "2000.2", "user": USER, "text": "second"}]
    lines = run(slack, "peek").stdout.splitlines()
    assert texts("\n".join(lines)) == ["first", "second", "third"]
    assert json.loads(lines[-1]) == {"cursor": "2000.3"}


def test_a_late_ack_never_moves_the_read_position_back(slack):
    fake, _ = slack
    fake.history = [{"ts": "2000.1", "user": USER, "text": "one"}, {"ts": "2000.2", "user": USER, "text": "two"}]
    assert run(slack, "ack", "2000.2").returncode == 0
    assert run(slack, "ack", "2000.1").returncode == 0  # e.g. a slow poll that peeked before the other one acked
    assert run(slack, "peek").stdout == ""


def test_odd_directory_names_and_text_reach_slack_intact_over_ssh(wrapper, slack, tmp_path):
    # The wrapper joins its arguments into one remote shell command; a quoting mistake there garbles the poller
    # identity ("<--as> · <dir>"), so poll and watch stop sharing a lease, or runs part of it as a command on the host.
    fake, _, call = wrapper
    _, home = slack
    odd = tmp_path / "it's $HOME `x` $(touch pwned) dir"
    odd.mkdir()
    text = "line one\n\"quoted\" 'single' $(touch pwned2) `touch pwned3` ✓ ü"

    def wrapped(*args):
        return subprocess.run(["bash", str(WRAPPER), "--channel", "C123", "--as", "Night $hift", *args], input=text,
                              capture_output=True, text=True, env=call.env, cwd=odd, timeout=60)
    r = wrapped("post")
    assert r.returncode == 0, r.stderr
    assert fake.posts == [f"<@{USER}> #1 [Night $hift · {odd.name}] {text}"]
    assert wrapped("poll").returncode == 0
    assert json.loads((state_dir(home) / "state-C123.json").read_text())["poller"] == f"Night $hift · {odd.name}"
    assert not list(tmp_path.rglob("pwned*"))


def test_slack_dm_config_names_another_config_file_for_wrapper_and_helper(wrapper, slack, tmp_path):
    fake, _, call = wrapper
    alt = tmp_path / "alt.conf"
    alt.write_text("SLACK_DM_USER=UALT1\nSLACK_DM_AS=Alt Agent\nSLACK_DM_CHANNEL=C555\n")
    r = call("post", stdin="hi", host=None, opts=(), SLACK_DM_CONFIG=str(alt))
    assert r.returncode == 0, r.stderr
    assert fake.posts == [f"<@UALT1> #1 [Alt Agent · {tmp_path.name}] hi"]
    assert fake.post_params[-1]["channel"] == "C555"


def test_uploading_a_missing_file_fails_without_using_a_number(wrapper, tmp_path):
    fake, _, call = wrapper
    r = call("upload", str(tmp_path / "no-such.mp4"), stdin="demo")
    assert r.returncode == 2 and "no such file" in r.stderr
    assert fake.completed == [] and fake.uploads == {} and ssh_calls(tmp_path) == []
    assert call("post", stdin="next").stdout.startswith("#1 ")


def test_watch_announces_a_new_message_at_once_and_repeats_only_when_the_reminder_is_due(wrapper):
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "first"}]
    watcher = start(call, watch_cmd("--interval 0.2", "--remind 3600"))
    time.sleep(1.5)
    fake.history = fake.history + [{"ts": "2000.2", "user": USER, "text": "second"}]
    time.sleep(1.5)
    out = kill(watcher).splitlines()
    assert [l.split(" (")[0] for l in out] == ["SLACK UNREAD 1", "SLACK UNREAD 2"], out


@pytest.mark.parametrize("source", ["file", "command"])
def test_an_empty_token_is_refused_before_anything_reaches_slack(slack, source):
    fake, home = slack
    if source == "file":
        (home / ".config/slack-dm/token").write_text("  \n")
        env = {}
    else:
        env = {"SLACK_DM_TOKEN_CMD": "printf '\\n'"}
    r = post(slack, "x", env=env)
    assert r.returncode != 0 and r.stdout == ""
    assert "the Slack bot token is empty" in r.stderr, r.stderr
    assert fake.auth == [] and fake.posts == []


def test_channels_and_channel_names_follow_every_page(slack):
    # users.conversations returns at most `limit` channels and a next_cursor; a bot in many channels needs every page.
    fake, _ = slack
    fake.channels = [{"id": f"C{i:03d}", "name": f"proj-{i}"} for i in range(1, 6)]
    fake.channels_page_size = 2
    listed = run(slack, "channels", channel="-")
    assert listed.returncode == 0, listed.stderr
    assert [json.loads(l)["id"] for l in listed.stdout.splitlines()] == ["C001", "C002", "C003", "C004", "C005"]
    assert fake.channel_cursors == ["", "page-2", "page-4"]
    assert post(slack, "x", channel="#proj-5").returncode == 0  # a channel on the last page
    assert fake.post_params[-1]["channel"] == "C005"


def test_watch_refuses_an_unknown_option_before_polling(wrapper, tmp_path):
    # "--untill" for "--until" must not start a watch that never ends; --until in the past makes a watch that
    # ignored the typo end at once with exit 0 instead.
    fake, _, call = wrapper
    fake.history = [{"ts": "2000.1", "user": USER, "text": "unread"}]
    r = call("watch", "--until", "1 minute ago", "--untill", "20:45")
    assert r.returncode == 2 and r.stdout == "", r.stdout
    assert "unknown option --untill" in r.stderr
    assert ssh_calls(tmp_path) == [] and fake.auth == []


def test_more_than_fifty_new_messages_are_all_delivered_over_several_polls(wrapper):
    fake, _, call = wrapper
    fake.history_paged = True
    fake.history = [{"ts": f"2000.{i:06d}", "user": USER, "text": f"m{i}"} for i in range(1, 61)]
    got = []
    for _ in range(3):
        got += texts(call("poll").stdout)
    assert sorted(got, key=lambda t: int(t[1:])) == [f"m{i}" for i in range(1, 61)]


def test_several_pages_of_new_messages_arrive_in_one_poll_oldest_first(wrapper):
    # More than one page of 200: peek has to follow the cursor to the oldest message, not stop at the newest page.
    fake, _, call = wrapper
    fake.history_paged = True
    fake.history = [{"ts": f"2000.{i:06d}", "user": USER, "text": f"m{i}"} for i in range(1, 451)]
    assert texts(call("poll").stdout) == [f"m{i}" for i in range(1, 451)]
    assert call("poll").stdout.strip() == ""


def test_peek_after_a_partly_read_backlog_returns_only_the_rest(wrapper):
    # The read position moves to the newest message that was handed out; a later peek starts after it.
    fake, _, call = wrapper
    fake.history_paged = True
    fake.history = [{"ts": f"2000.{i:06d}", "user": USER, "text": f"m{i}"} for i in range(1, 251)]
    assert len(texts(call("poll").stdout)) == 250
    fake.history = fake.history + [{"ts": f"2000.{i:06d}", "user": USER, "text": f"m{i}"} for i in range(251, 256)]
    assert texts(call("poll").stdout) == [f"m{i}" for i in range(251, 256)]


# --- bug hunt: bugs found by a review pass, reproduced and fixed; each test states the correct behaviour ----------

def test_two_agents_uploading_files_of_the_same_name_at_once_both_succeed(wrapper, slack, tmp_path):
    # Two agents, each on its own channel as the docs advise, both upload their demo.png in the same second. `date` is
    # pinned to one second and the token command is slow, so both copies are in place before either is read.
    fake, _, call = wrapper
    _, home = slack
    fake.channels = [{"id": "C1", "name": "a"}, {"id": "C2", "name": "b"}]
    clock = tmp_path / "clock"
    clock.mkdir()
    (clock / "date").write_text('#!/bin/bash\nif [[ "$*" == "+%s" ]]; then echo 1790000000; else exec /bin/date "$@"; fi\n')
    (clock / "date").chmod(0o755)
    files = []
    for agent in ("a", "b"):
        (tmp_path / agent).mkdir()
        f = tmp_path / agent / "demo.png"
        f.write_bytes(f"png of {agent}".encode())
        files.append((agent, f))

    def upload(agent, f):
        return call("upload", str(f), stdin=f"from {agent}", host=None, opts=("--channel", f"#{agent}", "--as", agent),
                    PATH=f"{clock}:{call.env['PATH']}", SLACK_DM_TOKEN_CMD="sleep 1; echo test-token")
    with ThreadPoolExecutor(max_workers=2) as ex:
        results = list(ex.map(lambda af: upload(*af), files))
    assert [r.returncode for r in results] == [0, 0], [r.stderr for r in results]
    assert sorted(c["channel_id"] for c in fake.completed) == ["C1", "C2"]


def test_a_failed_upload_leaves_no_copy_behind(wrapper, slack, tmp_path):
    _, _, call = wrapper
    _, home = slack
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"video")
    r = call("upload", str(video), stdin="demo", host=None, SLACK_DM_TOKEN_CMD="exit 3")
    assert r.returncode != 0 and "exited with 3" in r.stderr
    assert video.exists()
    assert list((state_dir(home) / "uploads").glob("*")) == []


def test_a_rate_limited_poll_says_ratelimited(wrapper):
    fake, _, call = wrapper
    fake.history_error, fake.http_status = "ratelimited", 429
    r = call("poll", host=None)
    assert r.returncode != 0 and r.stdout == ""
    assert "conversations.history: ratelimited" in r.stderr and "Traceback" not in r.stderr, r.stderr


# --- shell quoting on the ssh host: its login shell need not be bash ----------------------------------------------

def use_remote_shell(tmp_path, shell):
    """Replace the wrapper fixture's ssh with one that runs the remote command line in `shell`, as the host's login
    shell would; it records its arguments like the original."""
    ssh = tmp_path / "bin" / "ssh"
    ssh.write_text("#!/bin/bash\n"
                   'echo "$*" >> "$SSH_CALLS"\n'
                   f'{shell} -c "${{@: -1}}"; rc=$?; cat >/dev/null; exit $rc\n')
    ssh.chmod(0o755)


@pytest.mark.parametrize("locale", ["C", "C.UTF-8"])
def test_the_poller_name_survives_a_posix_login_shell_on_the_host(wrapper, slack, tmp_path, locale):
    # The wrapper quoted the remote arguments with bash's printf %q. Without a UTF-8 locale (cron runs with none) %q
    # writes "·" in "<--as> · <dir>" as $'\302\267', which only bash, ksh and zsh read; sh (dash) on the host took it
    # as a literal "$Orchestrator \302\267 ...", so poll and watch from cron and from a terminal held different leases.
    fake, _, call = wrapper
    _, home = slack
    use_remote_shell(tmp_path, "sh")
    fake.history = [{"ts": "2000.1", "user": USER, "text": "1.A"}]
    r = call("poll", LC_ALL=locale)
    assert r.returncode == 0, r.stderr
    assert texts(r.stdout) == ["1.A"]
    assert json.loads((state_dir(home) / "state-C123.json").read_text())["poller"] == f"Orchestrator · {tmp_path.name}"


@pytest.mark.parametrize("filename", ["my clip.png", "a;cd;touch pwned;b.png", "$(cd; touch pwned).png",
                                      "`cd;touch pwned`.png", "it's.png"])
def test_upload_of_a_file_with_shell_characters_in_its_name_over_ssh(wrapper, slack, tmp_path, filename):
    # The copy went to the host with `scp FILE HOST:<dir>/<time>-<name>`. scp's original protocol (the default before
    # OpenSSH 9.0, and `scp -O` since) hands that remote path to the host's login shell, so a space split it and
    # $(...), ; or backquotes in a file name ran on the host. This scp does the same.
    fake, _, call = wrapper
    _, home = slack
    (tmp_path / "bin" / "scp").write_text('#!/bin/bash\nsrc="${@: -2:1}"; dst="${@: -1}"; dst="${dst#*:}"\n'
                                          'cd "$HOME" && sh -c "cat > $dst" < "$src"\n')
    clip = tmp_path / "clips" / filename
    clip.parent.mkdir()
    clip.write_bytes(b"\x00clip\xff")
    r = call("upload", str(clip), stdin="look")
    assert not list(home.rglob("pwned")), "the file name ran as a command on the host"
    assert r.returncode == 0, r.stderr
    assert fake.uploads["F1"] == b"\x00clip\xff"
    assert json.loads(fake.completed[0]["files"])[0]["title"].endswith("-" + filename)
    assert not any((state_dir(home) / "uploads").iterdir())


def test_upload_whose_copy_to_the_host_breaks_sends_nothing(wrapper, slack, tmp_path):
    # The connection drops while the file is on its way (here: after half of it). A half file must not be shared.
    fake, _, call = wrapper
    (tmp_path / "bin" / "ssh").write_text(
        "#!/bin/bash\n"
        'echo "$*" >> "$SSH_CALLS"\n'
        'cmd="${@: -1}"\n'
        'if [[ $cmd == "cat > "* ]]; then head -c 5 | bash -c "$cmd"; echo "Connection reset" >&2; exit 255; fi\n'
        'if [[ " $* " == *" -n "* ]]; then exec bash -c "$cmd" </dev/null; fi\n'
        'bash -c "$cmd"; rc=$?; cat >/dev/null; exit $rc\n')
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"0123456789")
    r = call("upload", str(video), stdin="demo")
    assert r.returncode != 0 and "Connection reset" in r.stderr
    assert fake.completed == [] and fake.uploads == {}
    assert call("post", stdin="next").stdout.startswith("#1 ")  # no number was used up by the failed upload


@pytest.mark.parametrize("args", [("post", "--channel", "C999"), ("poll", "--as", "Codex"), ("channels", "extra"),
                                  ("upload", "FILE", "--channel", "C999")])
def test_an_option_after_the_command_is_refused_not_ignored(wrapper, tmp_path, args):
    # `post --channel C999` used to post to the default channel: the option after the command was dropped unread.
    fake, _, call = wrapper
    (tmp_path / "FILE").write_bytes(b"x")
    r = call(*args, stdin="hello", host=None)
    assert r.returncode == 2, r.stdout
    assert "go before the command" in r.stderr
    assert fake.posts == [] and fake.completed == [] and fake.history == []


def installed(slack, tmp_path):
    """The wrapper called by its ~/.claude/skills path with its settings in the config file, as the README installs it."""
    fake, home = slack
    skill = home / ".claude/skills/slack-dm"
    skill.parent.mkdir(parents=True)
    skill.symlink_to(WRAPPER.parent)
    config = home / ".config/slack-dm/config"
    config.parent.mkdir(parents=True, exist_ok=True)
    with open(config, "a") as f:
        f.write(f"\nSLACK_DM_API={fake.url}\n")
    env = {"HOME": str(home), "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin"}

    def sh(command, cwd=tmp_path):
        return subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=env, cwd=cwd, timeout=60)
    return sh


def test_the_poll_command_of_an_installed_watch_is_one_an_allow_rule_can_name(slack, tmp_path):
    # Claude Code's allow rules compare the text of a command. A notice that began with `env -C <dir>` matched none, so
    # reading the user's reply stopped at a permission question with nobody there to answer it.
    fake, _ = slack
    sh = installed(slack, tmp_path)
    fake.history = [{"ts": "2000.1", "user": USER, "text": "5.1 B"}]
    cli = "~/.claude/skills/slack-dm/slack-dm"
    notice = sh(f"{cli} --channel C123 --as Orchestrator watch --interval 0.2 --until +2seconds").stdout.splitlines()[0]
    command = notice.split("read them with: ", 1)[1]
    assert command == f"{cli} --channel C123 --as 'Orchestrator · {tmp_path.name}' poll"
    (tmp_path / "elsewhere").mkdir()
    got = sh(command, cwd=tmp_path / "elsewhere")  # the agent's shell may have moved; it is still the same poller
    assert texts(got.stdout) == ["5.1 B"], got.stderr


def test_as_with_a_directory_in_it_is_the_whole_name(slack, tmp_path):
    fake, _ = slack
    sh = installed(slack, tmp_path)
    r = sh("echo hello | ~/.claude/skills/slack-dm/slack-dm --channel C123 --as 'Orchestrator · guide' post")
    assert r.returncode == 0, r.stderr
    assert fake.posts == [f"<@{USER}> #1 [Orchestrator · guide] hello"]
