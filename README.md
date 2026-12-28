# Wingsuit

Say or type what you want, and [Freehand](https://github.com/microsoft/FreeHand) points at it, clicks it or types
it in your own Windows apps while you watch. It is the idea of OpenAI's Skydive, with the model and the sign-in that
your Freehand already uses.

![A form with Wingsuit's bar over it: typing, pointing at a checkbox, and asking before it presses Send](docs/demo.png)

## Start

You need Windows 10 or 11, [uv](https://docs.astral.sh/uv/), and Freehand, signed in.

```powershell
uv tool install "wingsuit[voice] @ git+https://github.com/Rustandi/wingsuit"   # about 510 MB; without [voice] 280 MB
wingsuit setup   # lets every Freehand conversation use it, and adds it to the Start menu
wingsuit         # opens the bar
```

To update, run `wingsuit quit`, `uv tool upgrade wingsuit` and `wingsuit setup`. To remove it, run
`wingsuit setup --remove` and `uv tool uninstall wingsuit`.

## Use

| | |
|---|---|
| Tap **Ctrl+Alt+Space** | opens or hides the bar. When another program has that shortcut, Wingsuit takes Ctrl+Alt+W. The bar says which. |
| Hold it and talk | it listens. Let go to send. |
| "Where do I …?" | it points, and waits for your click on that very thing. The drawing hides while something else is in front of it, and goes when the thing goes |
| "Do …" | it does it for you |
| "Scroll down", "click Save", "open Paint", "press Ctrl+S" | it does that at once, without a model. This works for short, plain requests in English and some in Indonesian; anything else goes to your model. You can turn it off in Settings |
| Write or talk while it works | it finishes the action it is at, then follows the new message |
| Use the mouse or keyboard | it waits, and goes on about a second after you stop. In Settings you can make it wait for **Resume** instead |
| **Pause** | nothing is clicked or typed until you press **Resume**, however long that takes. The task keeps its place |
| **Take over** | the same, but the task gives up the screen, and other conversations can use it after you resume |
| **Esc** twice, or **Stop** | nothing more happens until you write or talk again, or press **Allow again**. What you were saying is forgotten |

The bar also says how much it may do. **Ask first** asks before it sends, pays or deletes. **Only show me** never clicks.
**Don't ask** is for when you trust it.

When it asks, a card shows what it read from the screen: the button, who gets it, what is filled in. What the model says about
it is marked as unchecked, and what could not be read says so. When that is the recipient or the amount, you have to tick that
you checked it yourself. **Edit first** gives you control; it asks again when the action is still wanted. You can also answer by
writing or saying yes or no. Of spoken words only a clear yes counts, and only when you began to speak after the card was there.
Read aloud, a question leaves out names and values.

Beside it, **Sees** says what of your screen it may see, and so pass on to your model:

| Sees | |
|---|---|
| Nothing | only your words. It cannot point or act either |
| Controls only | names, text and values of the controls in the active window, no pictures |
| This window | also pictures of the window that is active at that moment, one with each message. Other windows are black in them. This is how it starts |
| Whole screen | also pictures of everything on the screen |

"This window" is not tied to one app: it follows the window you or Wingsuit bring to the front. Less takes effect at once,
also in the middle of a task, but what your model already has cannot be taken back. It limits Wingsuit only: Freehand's own
shell can still do whatever your account can.

The bar follows Windows: light or dark, its contrast themes, and **Animation effects** when you have turned them off.

The first line of the bar says how things stand: the window it would work in, what it does now, whose turn it is, or what
went wrong. **Show steps** lists its latest actions, without what was typed. "Finished" means that the model has ended its
turn, not that Wingsuit checked the result. A new conversation, the model and Settings are in the **⋯** menu.

Drag the bar where you like; it remembers that for each monitor. It moves aside when it covers what is going to be clicked,
and is back in its place the next time it opens.

Model, effort, mouse speed, voice and your own instructions are in Settings.

Wingsuit gives your model short notes about some apps, such as the keys of DaVinci Resolve, Premiere, Blender, Photoshop,
Excel and Gmail. For your own, put a Markdown file in `%LOCALAPPDATA%\Wingsuit\notes` whose first line names the program or
the web page, for example `for: resolve.exe` or `for: Jira`. The keys in the built-in notes are the programs' defaults; those
of Resolve were checked against its manual, the others were not.

After `wingsuit setup` you can also ask in any Freehand conversation, in the terminal or its window: "open Paint and draw
a house". The bar then appears, so that you see what happens and can stop it.

One conversation at a time uses the screen. The first one to run a command keeps it until its work in the bar is done, or
until 2 minutes after its last command. Others are told that the screen is busy; nothing of theirs waits to be done later.
Whoever gets the screen after somebody else, or after a stop, has to look again before acting.

**Pause** and **Take over** hold only Wingsuit's hands and eyes. The model may go on thinking, and Freehand's shell may go on
working. After **Resume** the command that was interrupted is not finished: the model is told what was done until then and
what is on the screen now, and goes on from there. A question that was open is asked again. After about 90 seconds the
model is told to stop waiting, so its task may end while you have control; then write what to do next. A correction that
you write during a pause reaches the model, and the pause goes on.

**Stop** ends this for every conversation, but it can only interrupt the one in the bar. Another one goes on in its own
window: its model may think and its shell may run other commands, only Wingsuit does nothing for it. It can come back once
you press **Allow again**, or after it has run no Wingsuit command for a minute. To end its work, stop it where you began it.

## Compared with Skydive and Freefall

As of 28 December 2026, from OpenAI's documentation and the source code of
[Freefall](https://github.com/walidboulanouar/freefall) 0.3.1 with its changes until 27 December. Wingsuit was inspired by
Freefall, which is for general use; Wingsuit is made for Freehand.

| | Skydive | Freefall on Windows | Wingsuit |
|---|---|---|---|
| Clicks and types in your apps | yes | not its app, which only shows the plan; its command line does | yes |
| Points and draws on the screen | yes | not yet | yes |
| Voice | yes | not its app; its command line does | yes, written down on your PC |
| Starts while you still talk, and sees the screen as live video | **yes** | no | no. It starts when you let go of the shortcut, and looks when you write and after each action |
| New instructions while it works | yes | no | yes |
| Does plain requests without a model | not known | yes | yes |
| Esc twice stops it, and it asks before it sends, pays or deletes | yes | its Windows program refuses instead of asking; its command line asks in the terminal | yes |
| Model | OpenAI's | any | any that Freehand has |
| Needs | ChatGPT Pro or Business Premium, on a Mac or, since 18 December, on Windows | an API key, Codex, or a model on your PC | Freehand |
| Works from Freehand | no | through its command line, by pixels; its MCP server only plans while no app of its own is connected | **yes** |
| Mac | yes | **yes: its Mac app does nearly all of this, live mode included** | no |

## What leaves your PC

- With each message that goes to your model, unless it sees nothing: the names, text and values of the controls in the active window,
  and a picture of that window unless you chose **Controls only**. They go to the provider of your model, and stay in Freehand's session like everything else it
  does. The titles of your other windows go there when it asks for the list of windows.
- Pictures are on from the start, and the bar says so once. If you had turned them off in version 0.1.0 they stay off, and
  they are off when your settings file is damaged. Your list of private apps stays as it is.
- In apps that draw their own controls, such as video editors, Wingsuit reads the text in the picture of the window with
  Windows' own text recognition, on your PC. What it read goes to your model like the names of controls. It never does so
  with **Controls only**, and what is black in pictures is not read either.
- What Wingsuit did at once, without a model, is told to your model with your next message.
- Your voice does not. A speech model writes it down on your PC; it is downloaded once, about 480 MB.
- Password fields are never read or filled in, and are black in pictures. When an app does not say whether it has any,
  there is no picture of it. Windows of password managers are black as well, are not named in lists, and Wingsuit does not
  use them. Settings has the list; it goes by the names of apps and window titles.

## Limits

- It is slower than Skydive, which watches live video and acts while it still thinks. Here each turn of your model takes 1
  to 4 seconds, or more with a slow one, and that is nearly all of the time. So Wingsuit does several steps in one turn
  where the model can foresee them, and `wingsuit status --times` shows what its own part took.
- A conversation is made with your first message. When Freehand would use another model or effort than you chose in
  Wingsuit's Settings, it has to start the conversation another way. That costs one short extra call to your model with the
  first message, and such a conversation is not in Freehand's sidebar. Wingsuit starts with the effort "low" and Freehand
  with "high", so this is the usual case until you make them the same, or until your Freehand takes both for one
  conversation. **See every step in Freehand** in the bar's **⋯** menu
  opens the current one. Your first message shows in Freehand's window with Wingsuit's guide in front of it.
- Asking first goes by the names of buttons and keys. It is a seat belt, not a lock: a button with an unusual name gets
  through.
- Windows does not let it control programs that run as administrator.
- When Windows does not tell it about your mouse and keyboard, it cannot notice you taking over. It then says so, and
  only looks and points until you restart it.
- A point in a picture is refused when the window was resized or closed, when Wingsuit scrolled it, or after 5 minutes. It
  cannot tell when you, or the app itself, moved things inside a window of the same size.
- It cannot recognise secrets that are not in a password field, such as a key in a text file or a password an app shows as
  plain text. See-through overlays on top of a window, such as a frame counter, are part of its picture.
- A yes counts once, for 20 seconds, and only for what you were asked about. When the window, the button or what is filled
  in changes, nothing is sent and you are asked again. It compares what the app tells Windows; what an app only draws,
  such as text on a canvas, can change unnoticed.
- Just before each click, key and few letters it looks again whether the right window and field are there. Between that
  look and the press there is still a very short moment.
- Which conversation a command belongs to is checked by the programs that started it. A command from a script or from a
  second shell inside a conversation can be refused for that; run `wingsuit` directly. Commands without a Freehand session
  count as one conversation when they come from the same terminal or app. This keeps conversations apart, and does not
  protect you from a program that means harm.
- It uses the same mouse pointer and keyboard as you, so you take turns. While you work without a break it waits, and after
  90 seconds it gives up. When you go to another app or field, it stops instead of clicking or typing there.
- Stop cannot take back a click or key that Windows already has, or what an app does because of it.
- In a program that does not tell Windows about its controls, such as a game or a video editor, it goes by the text it can
  read in the picture, and by the picture itself. Icons, sliders and clips on a timeline have no name there. Text can be
  misread, and Windows needs a language with text recognition for this.
- It has been tried on one PC, with Windows 11 and one screen at 100 %.

## How it works

`wingsuit.app` is the bar, the drawings, and the hands on the mouse and keyboard. The model runs the command
`wingsuit look`, `wingsuit click "Save"` and so on with Freehand's own bash; the command passes it to the app through a
named pipe, with a key from your own user folder. So nothing in Freehand had to change, and any conversation can use it.
What the model reads about it is in [guide.md](src/wingsuit/guide.md).

## Work on it

```bash
git clone https://github.com/Rustandi/wingsuit && cd wingsuit
uv sync --all-extras
uv run ruff check src tests
uv run pytest -q                             # on a make-believe desktop
WINGSUIT_LIVE=1 uv run pytest -q tests/test_live.py  # takes the real mouse and keyboard once you leave them alone
```

Every pull request runs the first two checks on Windows with Python 3.11, 3.12 and 3.13, without the voice part. The same
in Git Bash, for one version and without touching your own `.venv`:

```bash
export UV_PYTHON=3.11 UV_PROJECT_ENVIRONMENT="$(mktemp -d)" WINGSUIT_LIVE=0 QT_QPA_PLATFORM=offscreen
uv sync --locked --extra dev
uv run --no-sync ruff check src tests
uv run --no-sync pytest -q -rs
```

The tests in `tests/test_live.py` are skipped there, with the reason "uses the real mouse and keyboard". That is expected;
any other skip or failure is not.

Colours are in `wingsuit.theme` and buttons in `wingsuit.controls`. To see all of them, light, dark and with a contrast theme,
run `uv run python tests/gallery.py controls.png bars.png drawings.png`; it paints [the
controls](docs/design/controls.png), [the bar](docs/design/bars.png) and [the drawings](docs/design/drawings.png), and opens no
window.

To use your changes in the installed command, run `wingsuit quit` and then `uv tool install --reinstall ".[voice]"`.

## Development plan

The [open-source roadmap](docs/ROADMAP.md) describes proposed work, not installed features. See the
[GitHub tracker](https://github.com/Rustandi/wingsuit/issues/1) to pick up a task or check dependencies.

## License

[Apache 2.0](LICENSE)
