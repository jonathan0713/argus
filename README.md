<h1 align="center">Argus</h1>

<p align="center">
  <b>Mission control for a workstation full of AI agents.</b><br>
  See at a glance which Claude Code session needs you, what the GPU is doing, and when the queue will be done.
</p>

<p align="center">
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="docs/how-it-works.md">How it works</a> ·
  <a href="LICENSE">MIT</a>
</p>

<p align="center"><img src="docs/screenshots/board.png" alt="The Argus board" width="900"></p>

---

You have five Claude Code sessions open, a training run on the GPU and two evaluations waiting behind it. One
session has been waiting twenty minutes for you to approve a command. Another finished an hour ago. And the run you
queued last night never started, because something else held the GPU.

Argus puts all of that in one window, and tells you when something needs you.

## What it does

### Every session, one line

Each Claude Code session gets one line and a coloured dot, like a sidebar:

- 🟡 **yellow**: waiting for you (a permission, a question, a plan);
- 🔵 **blue**: done, time to reply;
- **blue ring**: it has replied, but the jobs it started are still running;
- **grey ring**: working.

Click a line to jump straight into that conversation in the Claude desktop app.

### It finds you

When a session needs you and you are in another window, a small card floats over your screen. It never steals the
keyboard.

<p><img src="docs/screenshots/floating-card.png" alt="The floating card" width="380"></p>

### The queue, like a departures board

The running job is shown like a flight: when it left, when it lands, and whether it is on time. Below it, what runs
next and when it will start.

### Alerts that save you a night

- **Stuck job.** A job has waited ten minutes for GPU or RAM, or it failed for lack of memory and is now blocking
  the jobs after it. Argus says why, what is blocked, and which process holds the GPU.
- **Too hot.** The GPU, CPU or an SSD is running hot, or the GPU is slowing itself down.

Both stay on screen until you deal with them.

### On your phone

Turn on the phone page and check the board from anywhere on your own Tailscale network. It is read-only and cannot
be reached from the internet.

<p><img src="docs/screenshots/phone.png" alt="The phone page" width="260"></p>

### Something to read while you wait

Your [Scholar Inbox](https://www.scholar-inbox.com) paper recommendations, and the week's big AI and robotics news.

### It only watches

Argus never starts, stops or changes a job or a session. It reads; you decide.

## Get started

You need Linux with a desktop and Python 3 with PyQt5 (`sudo apt install python3-pyqt5` on Ubuntu).

```bash
git clone https://github.com/jonathan0713/argus.git && cd argus
python3 hooks/install.py --apply                  # let Argus see your Claude Code sessions
/usr/bin/python3 app.py --install --autostart     # add it to the app menu and start it at login
```

Then open **Argus** from the app menu. To list your projects, copy `config.example.json` to
`~/.config/argus/config.json` and edit it.

Optional extras:

- **A shortcut.** `app.py --toggle` brings Argus to the front, or hides it. Bind it to a key such as Ctrl+Alt+A.
  The GNOME commands are in [How it works](docs/how-it-works.md#keyboard-shortcut).
- **Phone page.** Add `"web": {"host": "<your Tailscale address>", "port": 8780}` to the config.
- **Papers.** Put your Scholar Inbox API key in `~/.config/argus/scholar_inbox_key`.

## Questions

**Does it cost tokens?**
No. The hook writes a small file and prints nothing, so nothing reaches the model.

**Do I need a job queue?**
No. Sessions, alerts for temperature, branches, pull requests, the phone page and the reading list work on their
own. The queue panels light up if you use [jobq](docs/how-it-works.md#without-jobq)'s queue format.

**Is the phone page safe?**
It listens only on your Tailscale address, so only your own signed-in devices can open it. It cannot run anything
and shows no file paths.

**Where does it run?**
It is built and tested on Ubuntu 22.04 with GNOME. Other Linux desktops should work, but the floating card and the
tray icon are untested there. The interface is in Traditional Chinese for now.

**Can I remove it?**
`python3 hooks/install.py --remove` and `app.py --uninstall`.

## Roadmap

- An English interface
- Tested support for KDE and Wayland

## License

[MIT](LICENSE)
