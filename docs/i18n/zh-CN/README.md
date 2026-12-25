# orchplay

> 这是 [README.md](../../../README.md) 的中文版，供作者自己检查用。两份不一样时，以英文版为准。命令里的注释保留英文。

**让一个 agent 管你的编程 agent，你就不用守着它们。** 你只和**总管**（orchestrator）说话。总管是一个在 [Herdr TUI](https://herdr.dev/tui/)（终端程序，不是 Herdr 桌面版）里运行的 Claude Code agent。它管你其他的 agent，只有该你决定的事才会到你这里，发在 Slack 上。

## 它能做什么

- **你只和一个 agent 说话。** 总管把活派给 Claude Code、Codex 和 omp，并且跟进。agent 收工前写下活干到哪了，下一个能接着做。（[怎么用](#怎么用)）
- **你在手机上回答。** 报告、问题和演示视频都发到 Slack，用平常的话写。每个选项都写明选了会怎样。（[配置 slack-dm](#配置-slack-dm)）
- **每条消息、每个问题都有编号。** 过几个小时，一行回 `20.1.A 21.1.B`，每个答案都找得到它的问题。（[例子](#带编号的对话)）
- **问题不会漏。** 你还没回的都在一张单子上，每个工作日 14:00 会再发一遍。（[还有什么没回](#还有什么没回)）
- **每个工作日看三遍你的项目。** 早上一份报告，中午看一眼，晚上一份总结。（[配置总管](#配置总管)）
- **agent 停了，不会干等几个小时。** agent 做完了、卡住了、有事要问，总管两分钟内就知道：核对结果、让它接着干，或者把问题转给你。（[orch-watch](#orch-watch)）
- **总管自己会爬起来。** 一个小脚本每分钟看它一眼。总管卡住或退出了，小脚本就让它重新动起来，错过的例行事项也会补上。（[orch-watch](#orch-watch)）
- **活先检查过，才给你看。** 另一个 agent 拿你当初写的原话对照，不够好的退回去。（[派活](../../../orchestrator/CLAUDE.template.md#dispatch)）
- **小活用小模型。** 额度快用完时，少开几个 agent。两个 agent 不会同时在同一份代码里干活。（[派活](../../../orchestrator/CLAUDE.template.md#dispatch)）
- **答应的事算数。** 总管说了“中午做”，就写进 `todo.md`，每次例行都先看它。（[答应的事](../../../orchestrator/CLAUDE.template.md#promises-and-queued-work)）
- **哪些事它能自己定，你说了算。** 一开始只有三样：你派过的活的下一步、把活退回去、重启卡住的 agent。花钱、删东西、对外发布之前都先问你。你点了头，单子才加长。（[总管决定什么](../../../orchestrator/CLAUDE.template.md#what-you-decide)）
- **每天夜里重新开始。** 对话越长，agent 越慢、越爱忘事。所以总管写下活干到哪了，再开一段新的对话。早上告诉你哪些杂活可以交给脚本或 agent。（[夜间清理](#夜间清理)）

![orchplay 演示，20 秒：总管在 Herdr 里把一件活派给 omp agent，检查做完的活，只有该你决定时才在 Slack 上问](../../orchplay-demo.gif)

[看完整的 88 秒动画](https://stillcuriouscat.com/orchplay/#video)，有声音。

## 给谁用

你同时开着不止一个编程 agent（Claude Code、Codex 或 omp），又没法整天盯着。你希望自己不在的时候它们继续干活，只有真正该你决定的事才来问你。

## 你需要什么

- **[Claude Code](https://code.claude.com/docs/en/overview)**，装好并登录：总管自己就是一个 Claude Code。
- **一台一直开着的电脑。** 电脑睡眠时，例行事项和夜间清理都不会跑。
- **[Herdr TUI](https://herdr.dev/tui/)**，一个给编程 agent 用的终端程序。你的 agent 都在它里面运行，总管用它的 `herdr` 命令控制它们。
- **一个你能添加 app 的 Slack 工作区。** 问题会从这里发到你的手机上。
- Linux，带 bash、GNU coreutils 和 python3 3.8 或更新的版本。不用安装任何 Python 包。

如果你只想让 agent 在 Slack 上问你，只装 `slack-dm` 就行，它不需要 Herdr。

## 快速开始

1. [安装](#安装)：克隆这个仓库，把里面的 skill 链接到 `~/.claude/skills/`。
2. [建 Slack app](#1-建-slack-app)，再[存好它的 token 和你的 member ID](#2-存好-token-和你的-member-id)。
3. [给自己发一条测试消息](#3-试一下)，在手机上回复。
4. 安装 Herdr，再[配置总管](#配置总管)：给它一个目录和一份指南，启动它，把它的例行事项加进 cron（定时任务）。

## 为什么做这个

同时开几个编程 agent，就有很多零碎的管理：派下一件活，发现哪个卡住了，核对“做完了”是不是真的做完了，从一堆消息里找出需要你回答的那一个问题。一个项目一个项目地亲手做，一天就没了。你一走开，agent 就停下来等，或者自己猜。

orchplay 把这些管理交给一个 agent。标准你定，决定你做，其余的归总管。

## 仓库里有什么

| 目录 | 是什么 | 需要什么 |
|---|---|---|
| [`slack-dm/`](../../../slack-dm/) | 一个 skill 加命令行工具：任何 agent 都能用它在 Slack 上给你发消息（文字或文件），读你的回复。消息带编号，至少送达一次，每个频道一份状态。 | bash、python3、一个 Slack bot |
| [`orch/`](../../../orch/) | 给总管用的 skill 加命令行工具：看 Herdr 里每个 agent 的状态，派活（工作区、标签页、agent、任务），追问，收结果，写好交接再收工。 | Herdr、python3 |
| [`handoff/`](../../../handoff/) | 一个 skill：agent 把活做到哪了写进项目的 `handoffs/`。`orch retire` 会运行它。 | git |
| [`load-handover/`](../../../load-handover/) | 一个 skill：新的 agent 读最新的交接文件，再和 git 核对。`orch dispatch --load-handover` 会运行它。 | git |
| [`orchestrator/`](../../../orchestrator/) | 总管操作指南（它的 `CLAUDE.md`）的模板，和三个给 cron 用的脚本：`orch-tick` 给总管发每天的例行事项；`orch-watch` 在 agent 停下时告诉总管，也让总管自己不停下；`orch-refresh` 每天夜里给总管换一个干净的上下文。 | cron、Herdr |

## 带编号的对话

agent 发的每条消息都以 `#N` 开头，每个频道各自计数。消息里的问题是 `N.1`、`N.2`……，选项是 A、B、C、D。agent 写 `{N}.1`，slack-dm 填上数字。

```text
Bot  #20 [Claude Code · billing] 迁移脚本写好了。运行之前想问：
     20.1 先在测试环境跑一遍吗？ A) 跑  B) 不跑，直接上正式环境
     20.2 旧的那一列再留一周吗？ A) 留  B) 现在就删
Bot  #21 [Claude Code · billing] 另一件事：CI 的缓存坏了。
     21.1 现在修，还是开一个 issue？ A) 现在修  B) 开 issue
     （你在开会，一小时后才回）
你   20.1.A 20.2.A 21.1.B
Bot  #22 [Claude Code · billing] 收到：先跑测试环境，旧的那一列留着（20.1.A、20.2.A）；
     CI 缓存的事已经开了 issue（21.1.B）。
```

前缀 `[Claude Code · billing]` 写明是哪个 agent 发的，在哪个项目目录里。

### 还有什么没回

`slack-dm open` 列出你还没回答的问题，和你发了但还没人回的消息。它只看自己的收发日志来算，不请求 Slack，所以只知道 `poll` 或 `watch` 取到过的消息。接着上面的例子，假设你只回了 `20.1.A`，又多交代了一件事：

```text
$ slack-dm open
Open questions:
20.2  12-24  旧的那一列再留一周吗？ A) 留  B) 现在就删
21.1  12-24  现在修，还是开一个 issue？ A) 现在修  B) 开 issue
Messages from the user with no reply yet:
12-24 15:02  20.1.A，另外看一下磁盘
```

- 回答写成 `20.1.A`、`20.1A` 或 `20.1 A`，大小写都行，一条消息里可以连着写好几个。`20A` 或 `20 A` 表示 #20 的每个问题都选 A。字母前面有空格时，字母后面要是标点、另一个编号或行尾才算：`20 a few things` 不算回答。
- 在消息的讨论串里回（同时发到频道）：消息只有一个问题时，回 `A` 就行；回 `1A 2B` 表示它的第 1、2 题。
- 程序拿不准的都算没回。你用一句话回答了，或者这个问题已经作废，agent 用 `slack-dm close 21.1` 把它从单子上划掉。
- 问题要靠行首的 `N.1` 认出来，所以一个问题单独写一行。

## 安装

```bash
git clone https://github.com/stillcuriouscat/orchplay.git ~/code/orchplay
mkdir -p ~/.claude/skills
ln -sT ~/code/orchplay/slack-dm ~/.claude/skills/slack-dm
ln -sT ~/code/orchplay/orch ~/.claude/skills/orch
ln -sT ~/code/orchplay/handoff ~/.claude/skills/handoff
ln -sT ~/code/orchplay/load-handover ~/.claude/skills/load-handover
```

Claude Code 会在那里找到这些 skill。其他 agent 可以按路径运行脚本，`SKILL.md` 也是给它们看的手册。

也可以只用 [`skills`](https://skills.sh) 命令行工具复制这四个 skill（需要 Node.js 22.20 或更新）：

```bash
npx skills add stillcuriouscat/orchplay -g -a claude-code -s '*'
```

这种装法不带 `orchestrator/`。要[配置总管](#配置总管)，请 clone 仓库。

## 配置 slack-dm

### 1. 建 Slack app

打开 <https://api.slack.com/apps>，选 **Create New App -> From a manifest**，选你的工作区，粘贴：

```yaml
display_information:
  name: slack-dm
features:
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
  bot_user:
    display_name: slack-dm
    always_online: true
oauth_config:
  scopes:
    bot:
      - chat:write
      - im:write
      - im:history
      - channels:read
      - channels:history
      - groups:read
      - groups:history
      - files:write
settings:
  org_deploy_enabled: false
  socket_mode_enabled: false
  token_rotation_enabled: false
```

然后点 **Install to Workspace**，复制 **Bot User OAuth Token**（`xoxb-…`）。

**Messages tab** 那几项设置让你能在私信里给 bot 写消息。

### 2. 存好 token 和你的 member ID

```bash
mkdir -p ~/.config/slack-dm
(umask 077 && cat > ~/.config/slack-dm/token)   # paste the xoxb-… token, press Enter, then Ctrl-D
```

你的 member ID：在 Slack 里打开自己的个人资料，点 **⋮（More）**，再点 **Copy member ID**。然后：

```bash
echo 'SLACK_DM_USER=U012AB3CD' >> ~/.config/slack-dm/config   # your ID instead of the example
```

### 3. 试一下

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf 'Test message. {N}.1 Did it reach your phone? A) yes  B) no' | $S post   # prints "#1 <ts>"
# answer "1.1.A" in the bot's DM (in Slack, under Apps: slack-dm), then:
$S poll                                                                     # {"ts": "...", "text": "1.1.A", "asked": ["#1 ..."]}
```

没有新回复时，`poll` 什么都不输出。报错信息的意思见 [docs/troubleshooting.md](../../troubleshooting.md)。

要用频道，先邀请 bot（`/invite @slack-dm`），再用 `--channel '#name'`。同时运行的 agent 要各用各的频道：一个频道同一时间只能有一个 agent 来读。

### 在另一台机器上运行 slack_dm.py

默认全部在你的机器上运行。如果 bot 的 token 应该留在一台服务器上，或者几台机器上的 agent 要共用消息编号，就让 `slack_dm.py` 在那台服务器上运行：

- 在你的机器上：`SLACK_DM_HOST=<ssh 目标>`（环境变量，或写进 `~/.config/slack-dm/config`）。它必须能用 `ssh -o BatchMode=yes` 连上，所以要用密钥和 `~/.ssh/config`。
- 在那台服务器上：python3，加上前面说的 token 和写了 `SLACK_DM_USER` 的 `~/.config/slack-dm/config`。

orchplay 只装在你的机器上：每次调用时，外层脚本通过 ssh 把 `slack_dm.py` 发到服务器上运行。状态和日志都在服务器上。

### slack-dm 的设置

每项设置可以是环境变量，也可以是 `~/.config/slack-dm/config` 里的一行 `NAME=value`（换一个文件用 `SLACK_DM_CONFIG`）。环境变量优先。以 `#` 开头的行是注释；值两边的引号可写可不写。设了 `XDG_CONFIG_HOME` 和 `XDG_STATE_HOME` 时，默认路径跟着它们走。

| 设置 | 默认值 | 在哪里读 | 意思 |
|---|---|---|---|
| `SLACK_DM_USER` | （必填） | 服务器 | 你的 Slack member ID。bot 给你发私信、@ 你；只有你的消息算回复。 |
| `SLACK_DM_TOKEN_FILE` | `~/.config/slack-dm/token` | 服务器 | 放 bot token 的文件（`chmod 600`）。 |
| `SLACK_DM_TOKEN_CMD` | | 服务器 | 打印 token 的 shell 命令，例如 `pass show slack/bot`；用它代替上面的文件。限时 30 秒。 |
| `SLACK_DM_STATE_DIR` | `~/.local/state/slack-dm` | 服务器 | 消息编号、读到哪里、谁在读、`dm.log`、上传用的副本。 |
| `SLACK_DM_HOST` | （空：本机） | 你的机器 | 运行 `slack_dm.py` 的 ssh 目标；写 `local` 也表示本机。 |
| `SLACK_DM_CHANNEL` | `dm` | 你的机器 | `--channel` 的默认值。 |
| `SLACK_DM_AS` | `Claude Code` | 你的机器 | `--as` 的默认值：前缀里的名字，也是读消息的身份。 |
| `SLACK_DM_API` | `https://slack.com/api/` | 服务器 | API 的地址（测试用的是假的）。 |

“服务器”指运行 `slack_dm.py` 的机器；没有设 `SLACK_DM_HOST` 时，就是你自己的机器。

## 配置总管

1. 安装 [Herdr TUI](https://herdr.dev/tui/)，运行 `herdr`，下面几步都在它里面做。确认 orch 连得上它：`~/.claude/skills/orch/orch status` 会给 Herdr 里的每个 agent 打印一行；还没有 agent 时什么都不打印。
2. 给总管一个目录和它的指南：
   ```bash
   mkdir -p ~/code/orchestrator/.claude
   cp ~/code/orchplay/orchestrator/CLAUDE.template.md ~/code/orchestrator/CLAUDE.md
   cp ~/code/orchplay/orchestrator/settings.json ~/code/orchestrator/.claude/settings.json
   ```
   这份指南原样就能用。以后想写自己的标准，直接写进去。有了 `settings.json`，你不在的时候总管不会停在权限确认框上（[总管可以做什么](#总管可以做什么)）。
3. 在 Slack 里建 `#orchestrator` 频道，邀请 bot。
4. 在 Herdr 里启动总管，agent 名字用 `orchestrator`，例如：
   ```bash
   ~/.claude/skills/orch/orch dispatch --project ~/code/orchestrator --name orchestrator --no-footer \
     --prompt "Read CLAUDE.md, post an online message to #orchestrator, and start the watch."
   ```
   然后在 `#orchestrator` 里给它派活，例如：“In ~/code/app, fix the failing login test.”
5. 装上例行事项：
   ```bash
   (crontab -l 2>/dev/null; sed "s|/path/to/checkout|$HOME/code/orchplay|" \
     ~/code/orchplay/orchestrator/crontab.example) | crontab -
   ```
   这会加五行：周一到周五 09:50、14:00、21:30 的例行；每天 02:00 的[夜间清理](#夜间清理)；每分钟跑一次的 [`orch-watch`](#orch-watch)。想停掉哪个，就用 `crontab -e` 删掉那一行。`orch-tick` 和 `orch-refresh` 的日志在 `~/.local/state/orchestrator/tick.log`。
6. `orch retire` 关掉一个 agent 之前，agent 会在项目里写一份交接文件 `handoffs/HANDOVER_<时间>.md`。不想让这些文件进 git，就把 `handoffs/` 加进那个项目的 `.gitignore`。

### 总管可以做什么

总管目录里的 `.claude/settings.json` 准许它：运行 `slack-dm` 和 `orch`；看 agent 的屏幕，读 `~/code` 下面你的项目；写它自己的文件，也就是 `todo.md`、`reflect/`、`handoffs/` 和它的指南 `CLAUDE.md`。别的操作要是会弹出权限确认框，就直接拒绝，总管接着干别的：没人在电脑前点“同意”，一个确认框就会让所有事停下。想让它多做一些，就在 `permissions.allow` 里加一条规则。auto 模式下，别的操作由 Claude Code 自己决定准不准，所以总管也可以改你项目里的文件、提交。

总管启动的 agent，权限和你自己的 Claude Code 一样。Claude Code 2.1.283 和更新的版本一启动就是 auto 模式，agent 干活不用问。如果你的一启动是 Manual 模式，agent 第一次改文件就会停下，只有你到电脑前才能点“同意”。那就在 `~/.claude/settings.json` 里写 `"permissions": {"defaultMode": "auto"}`。

### orch-watch

cron 每分钟跑一次 `orch-watch`，事情就不用等到下一次例行。装上以后你会看到：

- 派出去的 agent 做完一轮、停在确认框上、回复开头是 `[NEEDS ORCHESTRATOR]`、或干到一半不见了时，总管两分钟内收到一条 `[Watch]` 消息。agent 这一轮结束了、但它自己的后台任务还在跑时，等后台任务完了才告诉总管（永远不结束的命令，比如开着的服务：30 分钟后告诉）。
- 总管停在确认框或选择框上满 5 分钟，会被按一次 Esc，问题改到 Slack 上问你。
- 总管的 Claude Code 退出了、或它的窗口关了，会在原来的目录用 `claude --continue` 重开。
- 没送到的例行事项会补送。
- 你的 Slack 消息两分钟没被读，空闲的总管会被叫去读。
- 出现 `API Error` 以后叫总管接着干，最多三次。

你打了还没发出去的字，不会被别人接着打字发出去：总管的输入框里有你的字时，`orch-watch`、`orch-tick`、`orch-refresh` 都不往里打字。这些字原样放了 30 分钟、又有事要告诉总管时，`orch-watch` 用 Claude Code 的暂存功能（`ctrl+s`）先把字收起来，送完消息字自动回到框里。例行事项送得进去，你的字也不会丢。夜间清理不这么做：它直接停下，写明原因。

要停掉 `orch-watch`：运行 `crontab -e`，删掉 `orch-watch` 那一行；你想自己退出总管之前要先删，否则它又会被开起来。它做过什么记在 `~/.local/state/orchestrator/watch.log`。

它从环境变量读 `ORCH_AGENT` 和 `ORCH_WATCH_WAIT`（确认框或 API 报错可以停多少秒，默认 300），所以要写在 crontab 里。其他设置和 orch 一样。

### 夜间清理

总管一天要读几十条消息。它的上下文只增不减：越来越慢，越来越费 token，事情越记越混。而且同样的杂活它天天手工做，因为没有人停下来问一句“这件能不能写个脚本”。所以每天夜里 02:00，`orch-refresh` 会：

1. 等总管空下来；
2. 趁这一天的内容还在上下文里，让总管回头看一天，把最多三件可以交出去或自动化的事写进它目录里的 `reflect/<日期>.md`；
3. 跑 `/handoff`，检查确实写出了新的交接文件；
4. 跑 `/clear`，再跑 `/load-handover`：第二天上下文很小，但知道活干到哪了；然后告诉总管继续干活。

早上 Slack 的早报里，这些建议变成问题：

```text
Bot  #31 [Orchestrator] Good morning. From yesterday:
     31.1 I wrote the same release notes by hand 3 times. Make it a script? A) do it  B) no
     31.2 You asked twice for the CI state of every project. Post it at 14:00? A) do it  B) no
You  31.1.A 31.2.B
```

回 A，总管把活派给一个 agent。回 B，它记进 `reflect/declined.md`，以后不再提。

交接没写出来就绝不清空。这几步里要是弹出权限确认框，等 5 分钟没人点，`orch-refresh` 就按 Esc 拒绝掉。这几步里 `orch-watch` 不送消息，免得消息跟着上下文一起被清掉。到 08:00 总管还在忙，或者某一步失败，`orch-refresh` 就停下，把原因写进 `tick.log`，弹一个桌面通知；第二天的早报也会说。

如果你在 `orch-watch` 和 `orch-refresh` 加进来之前就配好了总管：把第 2 步再做一遍，把你自己改过的地方补回这两个文件，再用 `crontab -e` 加上 `orchestrator/crontab.example` 里它们那两行。

### orch 的设置

环境变量，或 `~/.config/orch/config` 里的 `NAME=value`（换一个文件用 `ORCH_CONFIG`）；环境变量优先。空值等于用默认值。

| 设置 | 默认值 | 意思 |
|---|---|---|
| `ORCH_CLAUDE_MODEL`、`ORCH_CLAUDE_EFFORT` | （空：用 Claude Code 自己的） | 派出去的 Claude Code agent 用的 `--model` / `--effort`，除非派活时另外指定。 |
| `ORCH_TRUSTED_DIRS` | `~/code` | 用冒号隔开的目录。项目在这些目录里时，`dispatch` 可以替你回答 Claude 的“信任这个文件夹吗？”。一个都不信任，就写 `/nonexistent`。 |
| `ORCH_FOOTER_FILE` | `orch/prompts/footer.txt` | 加在每个派出去的任务末尾的规矩。 |
| `ORCH_SLACK_DM` | `orch/` 旁边的 `slack-dm/slack-dm` | `collect --slack` 用的 slack-dm 脚本。 |
| `ORCH_SLACK_CHANNEL` | `#orchestrator` | `collect --slack` 发到哪里。 |
| `ORCH_STATE_DIR` | `~/.local/state/orchestrator` | `dispatch.jsonl`、`orch-tick` 的日志和 orch 的锁文件。 |

`orch-tick` 和 `orch-refresh` 只读环境变量，所以它们的设置要写在 crontab 里：`ORCH_AGENT`（总管的 agent 名字或 pane id，默认 `orchestrator`）和 `ORCH_STATE_DIR`。`orch-refresh` 另外读 `ORCH_REFRESH_UNTIL`：总管一直忙时，到几点（`HH:MM`）放弃，默认 `08:00`。

## 怎么用

给 agent 看的手册是 [`slack-dm/SKILL.md`](../../../slack-dm/SKILL.md) 和 [`orch/SKILL.md`](../../../orch/SKILL.md)。简单说就是：

```bash
S=~/.claude/skills/slack-dm/slack-dm
printf '%s' "text with {N}.1 questions" | $S [--channel C] [--as NAME] post   # prints "#N <ts>"
printf '%s' "note" | $S upload demo.mp4   # prints "#N <file id>"
$S poll                                   # new replies as JSON lines, then marked read
$S open                                   # questions with no answer, your messages with no reply
$S close 20.1 21                          # take 20.1 and every question of #21 off that list
$S watch --until '21:30'                  # keep polling, print a notice while replies wait (run it in the
                                          # background, e.g. Claude Code's Monitor; read them with poll)
$S watch --until '21:30' --interval 30 --remind 600   # the defaults: poll every 30 s, repeat the notice every 600 s
$S watch --once --until '21:30'           # print the first replies like poll and exit (agents that see output
                                          # only at exit)
$S --channel C get <ts>                   # one message as JSON: who wrote it, text, permalink (read-only)
$S channels                               # the channels the bot is in, one JSON line each
$S unread [--min-age 120]                 # for a script: one line when messages wait; marks nothing read

O=~/.claude/skills/orch/orch
$O status                                 # every agent, blocked ones first; --json for a script
$O dispatch --project ~/code/app --name app-fix --prompt "Fix the failing login test"
$O dispatch --project ~/code/app --name app-docs --kind codex --prompt-file task.md
$O dispatch --project ~/code/app --name app-next --model opus --effort high --load-handover --prompt "Go on"
$O dispatch --project ~/code/app --name app-omp --kind omp --agent-arg=--omp-flag --prompt "..."  # omp's own flag
$O prompt app-fix "Also add a regression test"
$O collect app-fix --slack                # also: --timeout SEC (default 1500), --lines N (default 20)
$O ctx app-fix                            # context usage in percent
$O retire app-fix                         # also: --timeout SEC to wait for /handoff (default 900)
$O git ~/code/app log --oneline -5       # look at a repository: log, status, diff or show, nothing that writes
$O --machine build-box status             # the same on a saved Herdr machine (`herdr machine list`)
```

带 `A)` `B)` 却没有题号的消息，`post` 不会发出去，因为你没法按题号回答。消息其实没在问问题时，用 `$S --no-question post` 原样发出（`upload` 也一样）。

slack-dm 的选项写在命令前面：`$S --channel C post`。`orch --help` 和 `orch <命令> --help` 会列出全部选项。命令失败时，[docs/troubleshooting.md](../../troubleshooting.md) 解释它的报错信息。

## slack-dm 是怎么工作的

- `slack-dm`（bash）处理选项，再运行 `slack_dm.py`（Python），在本机，或者通过 ssh 把脚本送到服务器的标准输入。
- 每个频道在状态目录里有一个状态文件（私信是 `state.json`，频道是 `state-<频道 ID>.json`）：消息计数、读到的时间戳、现在是谁在读、手工划掉的问题。`dm.log` 记录收发的每条消息，一行一个 JSON：`kind`（`sent` 或 `received`）、`channel`、`text`，还有 `ts`，也就是 Slack 的消息时间戳（上传文件的那行没有）。配上你工作区的网址，`https://<workspace>.slack.com/archives/<频道>/p<去掉点的 ts>` 就是这条消息的链接。另外给 `open` 用的：讨论串回复那行有 `reply_to`，发出的行有 `read`（发帖时你的消息读到了哪里），上传那行有 `at`（时间）。
- **至少送达一次。** slack-dm 先打印新消息，再标成已读。如果中间断线，下一次 poll 会把同样的消息再给一遍。一次 poll 最多返回 50 条，从最早的开始；下一次 poll 返回剩下的。
- **`poll` 和 `watch --once` 会把消息标成已读。** 一直运行的 `watch` 只打印 `SLACK UNREAD <n> …` 和该运行的 poll 命令，并且反复提醒，直到消息被读掉。
- **只有你的消息算数。** 别人和 bot 发的消息，slack-dm 会跳过。
- **每条消息有自己的编号。** 每次发消息、读消息都会锁住这个频道的文件，所以两个 agent 不会拿到同一个编号。
- **一个频道只有一个人读。** 一次 poll 之后的 120 秒内，slack-dm 拒绝别的 `--as` 身份来读同一个频道，因为两个 agent 同时读会互相拿走消息。
- **上传。** slack-dm 把文件复制到它的上传目录，把副本发到 Slack，你写的文字就是这条消息的内容，然后删掉副本。

## 测试

```bash
make test                                           # in Docker, as CI does
```

不用 Docker（要有 Linux、bash、GNU coreutils、python3）：

```bash
python3 -m pip install pytest==8.3.3
python3 -m pytest -q -p no:cacheprovider tests      # about seven minutes
```

[docs/testing.md](../../testing.md) 介绍这些测试、怎么写新测试，以及改了 `orch` 以后怎么在真的 Herdr 里检查。

## 限制

- orchplay 只能在 Linux 上运行。
- 回复最多晚 30 秒到 agent 手里，因为 slack-dm 每 30 秒问一次 Slack。
- 讨论串里的回复，要同时发到频道（“Also send to #channel”），slack-dm 才读得到。
- 一套配置只服务一个人。
- `orch retire` 和 `--load-handover` 还不支持 Codex。

## 许可证

[MIT](../../../LICENSE)
