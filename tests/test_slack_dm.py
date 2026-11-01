"""Black-box tests for slack-dm: slack_dm.py run the way the wrapper runs it (script on stdin), and the wrapper itself
with a fake ssh/scp, both against a fake Slack API."""
import base64
import json
import subprocess
import sys
import threading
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
                    if method == "chat.postMessage":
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
                        out = {"ok": True, "channels": fake.channels, "response_metadata": {"next_cursor": ""}}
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
                        out = ({"ok": False, "error": fake.history_error} if fake.history_error
                               else {"ok": True, "messages": msgs})
                    elif method == "chat.getPermalink":
                        out = {"ok": True, "permalink": f"https://example.slack.com/archives/{params['channel']}/p"
                                                        f"{params['message_ts'].replace('.', '')}"}
                    else:
                        out = {"ok": False, "error": f"unexpected {method}"}
                data = json.dumps(out).encode()
                self.send_response(200)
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
        'exec bash -c "$cmd"\n')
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
