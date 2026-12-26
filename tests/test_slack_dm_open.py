"""Black-box tests for `slack-dm open` and `close`: what still waits, worked out from dm.log. The log is the one the
real `post` and `peek` write against the fake Slack of test_slack_dm.py."""
import json

import pytest

from test_slack_dm import USER, b64, post, run, slack, state_dir, wrapper  # noqa: F401 (slack, wrapper: fixtures)

TWO = ("[Claude Code · billing] The migration script is ready.\n"
       "{N}.1 Run it on staging first? A) yes  B) no\n"
       "{N}.2 Keep the old column for a week? A) yes  B) drop it")
ONE = "[Claude Code · billing] The CI cache is broken.\n{N}.1 Fix it now or open an issue? A) fix  B) issue"


class Chat:
    """The agent posts, the human answers, one Slack ts after the other."""

    def __init__(self, slack):
        self.slack, self.fake, self.clock = slack, slack[0], 1000

    def bot(self, text):
        r = post(self.slack, text)
        assert r.returncode == 0, r.stderr

    def human(self, text, thread_of=None, read=True):
        self.clock += 100
        message = {"ts": f"{self.clock}.5", "user": USER, "text": text}
        if thread_of:  # a reply in a thread that was also sent to the channel
            parent = f"{1000 + thread_of}.000100"
            message.update(thread_ts=parent, root={"text": self.fake.posts[thread_of - 1]})
        self.fake.history = [message]
        r = run(self.slack, "peek")
        assert r.returncode == 0, r.stderr
        if read:
            assert run(self.slack, "ack", message["ts"]).returncode == 0
        return [m for m in map(json.loads, r.stdout.splitlines()) if "ts" in m]

    def open(self):
        """(ids of the open questions, texts of the messages with no reply)"""
        r = run(self.slack, "open")
        assert r.returncode == 0, r.stderr
        questions, messages, lines = [], [], r.stdout.splitlines()
        section = None
        for line in lines:
            if line.endswith(":") and not line[0].isdigit():
                section = questions if line == "Open questions:" else messages
            elif section is questions:
                questions.append(line.split()[0])
            elif section is messages:
                messages.append(line.split("  ", 1)[1])
        return questions, messages


@pytest.fixture
def chat(slack):
    return Chat(slack)


def test_open_lists_each_question_with_its_day_and_first_line_oldest_first(chat):
    chat.bot(TWO)
    chat.bot(ONE)
    r = run(chat.slack, "open")
    day = "01-01"  # the fake Slack's message ts is in 1970
    assert r.stdout.splitlines() == ["Open questions:",
                                     f"1.1  {day}  Run it on staging first? A) yes  B) no",
                                     f"1.2  {day}  Keep the old column for a week? A) yes  B) drop it",
                                     f"2.1  {day}  Fix it now or open an issue? A) fix  B) issue"]


def test_open_keeps_the_options_written_under_a_question(chat):
    # The guide writes the options under the question. A reminder is these lines posted again (slack-dm/SKILL.md),
    # so a list without them asks a question the user cannot answer.
    chat.bot("[Orchestrator · x] Two things about reports.\n\n"
             "{N}.1 When should I write?\nA) as each piece is done (recommended)\nB) only in the reports\n\n"
             "{N}.2 The login test fails 1 time in 5.\n  A) wait longer  B) leave it\n"
             "A day of logs is kept, nothing else changes.")
    assert run(chat.slack, "open").stdout.splitlines() == ["Open questions:",
                                                           "1.1  01-01  When should I write?",
                                                           "    A) as each piece is done (recommended)",
                                                           "    B) only in the reports",
                                                           "1.2  01-01  The login test fails 1 time in 5.",
                                                           "    A) wait longer  B) leave it"]


def test_nothing_open(chat):
    assert run(chat.slack, "open").stdout == "Nothing open.\n"
    chat.bot("[Claude Code · billing] Started. Needs python 3.8, 1.5 GB of disk.")
    assert run(chat.slack, "open").stdout == "Nothing open.\n"


@pytest.mark.parametrize("answer, left", [
    ("1.1.A", ["1.2", "2.1"]),
    ("1.1A", ["1.2", "2.1"]),
    ("1.1 A", ["1.2", "2.1"]),
    ("1.1a", ["1.2", "2.1"]),
    ("1.1.a", ["1.2", "2.1"]),
    ("1.1.A 1.2.B 2.1.A", []),
    ("1.1 A 1.2 B, 2.1 a", []),
    ("1.1A，2.1B", ["1.2"]),
    ("1.1.A、1.2.B。2.1.A。", []),
    ("1.1、A。2.1A", ["1.2"]),
    ("1。1。A", ["1.2", "2.1"]),
    ("１．１．Ａ", ["1.2", "2.1"]),
    ("好的。1.2B", ["1.1", "2.1"]),
    ("选1.1A吧", ["1.2", "2.1"]),
    ("1A", ["2.1"]),
    ("1a 2B", []),
    ("2.A", ["1.1", "1.2"]),
    ("2 A", ["1.1", "1.2"]),
    ("2 a.", ["1.1", "1.2"]),
    ("１　Ａ", ["2.1"]),                       # full-width, with a full-width space
    ("1 A, 2 B", []),
    ("1 a 2 b", []),
    ("1 A\nthe rest later", ["2.1"]),
    ("1.1.A about the column, give me a minute", ["1.2", "2.1"]),
])
def test_the_ways_of_writing_an_answer(chat, answer, left):
    chat.bot(TWO)
    chat.bot(ONE)
    chat.human(answer)
    assert chat.open()[0] == left


@pytest.mark.parametrize("said", [
    "yes, staging first",                     # words, no number
    "A",                                      # no number and no thread
    "what about 1.1?",                        # a mention
    "1.1 and 1.2 look the same to me",
    "1.1 a few things first",                 # "a" is a word here
    "1.2 A new column would be better",
    "the 2G plan",
    "the file is 2.1GB",
    "v1.1a is out",
    "1 a few things first",
    "I am back at 1 a.m.",                    # not message 1, option A
    "run 2 A/B tests on it",
    "see 3.1.1.A",
])
def test_an_answer_that_is_not_certain_leaves_the_question_open(chat, said):
    chat.bot(TWO)
    chat.bot(ONE)
    chat.human(said)
    assert chat.open()[0] == ["1.1", "1.2", "2.1"]


@pytest.mark.parametrize("parent, answer, left", [
    (2, "A", ["1.1", "1.2"]),                 # the message has one question
    (2, "b.", ["1.1", "1.2"]),
    (1, "A", ["1.1", "1.2", "2.1"]),          # two questions: which one is not clear
    (1, "1A 2B", ["2.1"]),                    # in a thread these are the parent's questions
    (1, "2.a", ["1.1", "2.1"]),
    (1, "1 A、2 B", ["2.1"]),
    (1, "2.1.A", ["1.1", "1.2"]),             # a full number means what it says, also in a thread
    (2, "1.1A", ["1.2", "2.1"]),
    (2, "let me think", ["1.1", "1.2", "2.1"]),
])
def test_an_answer_in_the_thread_of_a_message(chat, parent, answer, left):
    chat.bot(TWO)
    chat.bot(ONE)
    chat.human(answer, thread_of=parent)
    assert chat.open()[0] == left


def test_questions_in_the_middle_of_a_line(chat):
    chat.bot("Test message. {N}.1 Did it reach your phone? A) yes  B) no")
    chat.bot("可以了。{N}.1 要不要发？{N}.2 发给谁？")
    chat.bot("[Claude Code · billing] *{N}.1* Ship it?\n• {N}.2: And the docs?")
    assert chat.open()[0] == ["1.1", "2.1", "2.2", "3.1", "3.2"]


def test_posting_the_open_ones_again_asks_nothing_new(chat):
    chat.bot(TWO)
    chat.human("1.1A")
    listed = run(chat.slack, "open").stdout
    chat.bot("[Orchestrator · x] Still waiting for you:\n" + listed)
    assert chat.open()[0] == ["1.2"]
    chat.human("1.2.B")
    assert chat.open()[0] == []


def test_messages_since_the_last_post_are_listed_until_the_agent_posts(chat):
    chat.bot(ONE)
    chat.human("1.1A")
    chat.human("and check the disk\non the build box")
    assert chat.open() == ([], ["1.1A", "and check the disk on the build box"])
    chat.bot("[Orchestrator · x] On it.")
    assert chat.open() == ([], [])
    assert run(chat.slack, "open").stdout == "Nothing open.\n"


def test_a_message_nobody_read_stays_listed_after_the_agent_posts(chat):
    # The watch peeks (and logs) every 30 s. A routine report posted before the agent polls is not a reply to it.
    chat.bot(ONE)
    chat.human("stop the deploy", read=False)
    chat.bot("[Orchestrator · x] Midday report.")
    assert chat.open()[1] == ["stop the deploy"]
    assert run(chat.slack, "ack", f"{chat.clock}.5").returncode == 0
    assert chat.open()[1] == ["stop the deploy"]  # read now, but no post has followed
    chat.bot("[Orchestrator · x] Stopped.")
    assert chat.open()[1] == []


def test_close_takes_a_question_or_a_whole_message_off_the_list(chat):
    chat.bot(TWO)
    chat.bot(ONE)
    chat.bot(TWO)
    r = run(chat.slack, "close", "1.2", "3")
    assert r.returncode == 0, r.stderr
    assert r.stdout == "closed 1.2 3.1 3.2\n"
    assert chat.open()[0] == ["1.1", "2.1"]
    chat.bot("later")
    assert chat.open()[0] == ["1.1", "2.1"]


def test_close_of_a_question_that_was_never_asked_says_so_and_closes_nothing(chat):
    chat.bot(TWO)
    r = run(chat.slack, "close", "1.1", "7.1")
    assert r.returncode != 0 and "no question 7.1" in r.stderr
    assert chat.open()[0] == ["1.1", "1.2"]


def test_close_of_an_answered_question_is_no_error(chat):
    # An agent writes `close 1.1 && post ...`; when the user's reply had closed 1.1 already, the post must still go out.
    chat.bot(TWO)
    chat.human("1.1 A")
    r = run(chat.slack, "close", "1.1", "1.2")
    assert (r.returncode, r.stdout) == (0, "already closed 1.1\nclosed 1.2\n"), r.stderr
    assert run(chat.slack, "close", "1").returncode == 0
    assert chat.open()[0] == []


def test_each_channel_has_its_own_list_and_open_asks_slack_nothing(slack):
    fake, _ = slack
    fake.channels = [{"id": "C777", "name": "proj"}]
    assert post(slack, ONE, channel="#proj").returncode == 0
    assert post(slack, "DM: {N}.1 Lunch?", channel="dm").returncode == 0
    calls = len(fake.auth)
    for channel, line in [("#proj", "1.1  01-01  Fix it now or open an issue? A) fix  B) issue"),
                          ("C777", "1.1  01-01  Fix it now or open an issue? A) fix  B) issue"),
                          ("dm", "1.1  01-01  Lunch?"), ("D0DM", "1.1  01-01  Lunch?")]:
        r = run(slack, "open", channel=channel)
        assert r.stdout.splitlines()[1:] == [line], (channel, r.stderr)
    assert run(slack, "close", "1", channel="#proj").returncode == 0
    assert run(slack, "open", channel="C777").stdout == "Nothing open.\n"
    assert len(fake.auth) == calls
    unknown = run(slack, "open", channel="#nope")
    assert unknown.returncode != 0 and "#nope" in unknown.stderr
    assert len(fake.auth) == calls


def test_a_question_in_the_message_of_an_upload(slack):
    _, home = slack
    uploads = state_dir(home) / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "demo.mp4").write_bytes(b"v")
    assert run(slack, "upload", "demo.mp4", b64("{N}.1 Accept it?")).returncode == 0
    line = run(slack, "open").stdout.splitlines()[1].split("  ")
    assert line[0] == "1.1" and line[2] == "Accept it?"
    assert line[1] != "01-01" and len(line[1]) == 5  # an upload has no message ts: the day it was logged


def test_a_thread_reply_is_logged_with_what_it_answers(chat):
    chat.bot(ONE)
    chat.human("A", thread_of=1)
    _, home = chat.slack
    entry = json.loads((state_dir(home) / "dm.log").read_text().splitlines()[-1])
    assert entry["reply_to"]["number"] == "#1"


@pytest.mark.parametrize("host", [None, "testhost"])
def test_open_and_close_through_the_wrapper(wrapper, host):
    fake, _, call = wrapper
    assert call("post", stdin="{N}.1 Go?\n{N}.2 Now?", host=host).returncode == 0
    r = call("open", host=host)
    assert [l.split()[0] for l in r.stdout.splitlines()[1:]] == ["1.1", "1.2"], r.stderr
    assert call("close", "1.1", "1.2", host=host).stdout == "closed 1.1 1.2\n"
    assert call("open", host=host).stdout == "Nothing open.\n"
    assert call("close", host=host).returncode == 2
    assert call("open", "--channel", "C123", host=host).returncode == 2  # options go before the command


def test_an_answer_comes_with_the_message_that_asked(chat):
    # Real run: after /clear the orchestrator asked the user what "18.1 A" meant.
    chat.bot(TWO)
    chat.bot(ONE)
    [first] = chat.human("2.1 A")
    assert first["asked"] == ["#2 The CI cache is broken.\n2.1 Fix it now or open an issue? A) fix  B) issue"]
    [second] = chat.human("A", thread_of=2)  # in the thread, with no number
    assert second["asked"] == first["asked"]
    [both] = chat.human("1.1 A 1.2 B")
    assert len(both["asked"]) == 1 and both["asked"][0].startswith("#1 The migration script is ready.\n1.1 ")
    [chatter] = chat.human("thanks")
    assert "asked" not in chatter


def test_options_without_a_question_number_are_not_sent(slack):
    # A warning after the post made the agent send the message again, and the user got the same question twice.
    fake, _ = slack
    r = post(slack, "Want me to commit it?\nA) yes  B) no")
    assert r.returncode != 0 and fake.posts == []
    assert "not sent" in r.stderr and "{N}.1" in r.stderr and "--no-question" in r.stderr
    for numbered in ("{N}.1 Commit it? A) yes  B) no", "I read plan A) and the notes."):
        r = post(slack, numbered)
        assert r.returncode == 0, r.stderr
    assert fake.posts[0].split()[1] == "#1"  # the message that was not sent used up no number


def test_a_question_asked_before_keeps_its_number(slack):
    fake, _ = slack
    assert post(slack, "{N}.1 Commit it? A) yes  B) no").returncode == 0
    r = post(slack, "Still waiting for you:\n1.1 Commit it? A) yes  B) no")
    assert r.returncode == 0 and len(fake.posts) == 2, r.stderr
    for never_asked in ("Python 3.8 is old. A) upgrade  B) leave it", "1.2 A) yes  B) no", "11.1 A) yes  B) no"):
        assert post(slack, never_asked).returncode != 0, never_asked
    assert len(fake.posts) == 2


@pytest.mark.parametrize("host", [None, "testhost"])
def test_a_message_that_asks_nothing_can_be_sent_anyway(wrapper, host):
    fake, _, call = wrapper
    text = "The two plans were A) rewrite it, B) patch it. I patched it."
    assert call("post", stdin=text, host=host).returncode != 0
    r = call("--no-question", "post", stdin=text, host=host)
    assert r.returncode == 0 and len(fake.posts) == 1, r.stderr
    assert fake.posts[0].endswith(text)
