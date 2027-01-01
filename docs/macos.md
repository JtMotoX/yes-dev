# macOS setup and focus options

[Home](../README.md) | [Architecture](architecture.md) | [Troubleshooting](troubleshooting.md)

## Install and update

macOS uses the Python source package; the Windows portable ZIP does not run here.
Install Python 3.9+ with Tk, then run these commands from the extracted source:

```bash
python3 -m pip install -r requirements.txt
python3 yes_dev_mac.py
```

A python.org build or a Homebrew Python with Tk can be used. The dependencies
include rumps, Pillow, and the Cocoa, ApplicationServices, and Quartz bindings.
Quartz supplies the keyboard fallback. Use **Quit** before replacing source files.
Settings stay in `~/Library/Application Support/YesDev/`. If the interpreter or
app path changes, check Accessibility permission and recreate **Start at login**.

Grant **Accessibility** to the Python interpreter in System Settings > Privacy &
Security > Accessibility. The menu's **Accessibility** item opens the permission
page. The app cannot approve prompts without this permission. Run from source, the
permission belongs to that interpreter, so macOS lists it as Python, and
**Start at login** writes a per-user LaunchAgent.

## YesDev.app

Built as an app, YesDev appears under its own name in Privacy & Security, the menu
bar list and Open at Login. From a clean checkout on `main`:

```bash
uv run --no-project --python 3.13 --with-requirements requirements.txt \
  --with-requirements packaging/macos-requirements.txt \
  python packaging/build_macos.py --output ~/builds/yesdev
```

Quit YesDev, replace `/Applications/YesDev.app` with the new one, and open it. The
build signs with a code signing certificate named `YesDev Code Signing` from your
keychain; a self-signed one is enough on your own Mac. macOS recognizes the app by
that certificate, so an update keeps its permissions. With `--sign -` there is no
certificate, and every build has to be allowed again. The app uses the same settings
and logs as the source version, and takes over **Start at login** from it.

Settings has no Save button: a click applies at once, and typed text applies when you
press Return or Tab, click another control, switch apps, or close the window. Esc undoes
what you are typing. A value that is not allowed is explained in red and changes nothing.
**Restore Default Settings** resets both tabs, after asking.

Open YesDev from Applications, Spotlight or the Dock to get Settings, also while it is
already running. That works with the menu bar icon hidden, and with YesDev kept in the
Dock through **Options > Keep in Dock**. It has a running dot and a place in Cmd-Tab only
while Settings is open; tick **Keep 'Yes, Dev' in the dock when running** to have them
all the time. Closing Settings leaves YesDev running, while Cmd-Q or **Quit** stops it
and its helpers. Started at login, it shows no window. Untick **Keep 'Yes, Dev' in the
menubar when running** to hide the menu bar icon, or hold Cmd and drag the icon off
the menu bar, which unticks it for you. macOS has its own switch in **System Settings >
Menu Bar**, and the icon needs both; YesDev cannot see or change that one. It
stays on after you drag the icon off; **Icon missing?** opens it.

### When YesDev needs you

The menu bar icon turns gold or red, also when it is otherwise plain. If YesDev is in
the Dock, its icon bounces and carries an exclamation mark in the same color until the
problem is gone. Open Settings to see what it is, with a button where one helps.

| Color | Dock icon | Meaning |
|---|---|---|
| Gold | Bounces once | Paused after a burst or when the time ran out; a prompt YesDev has failed to approve for 30 seconds; the browser connection cancelled, or failing for 5 minutes; settings that could not be saved |
| Red | Bounces until you click it | Settings that could not be read; no Accessibility permission; the approval engine or Fast focus stopping three times within a minute; macOS blocking the browser's data folder |

The two connection problems are only watched with **Keep the browser open and
connected** on. While the Mac is locked the bounce waits for the unlock. With both the
menu bar icon and the Dock icon hidden, only Settings shows a problem.

On macOS 27, the permission is **System & App Protection Override** in Privacy &
Security. It can be limited to the browsers that Yes, Dev should approve; choose
**Always**, because **Ask First** leaves prompts waiting. The local relay also
needs to read the browser's data folder, which macOS 27 blocks without asking.
After the first blocked attempt, turn on the browser under this Python in **Files
& Folders**. That switch lets it read and change everything in the folder, including
cookies; macOS offers nothing narrower.

The recorded native checks used macOS 26 and Chrome 152, 153, and 154. Version
1.5.0 includes the previously merged macOS source changes; the Windows portable
release did not add a new macOS native test run. See [test notes](../tests/README.md).

## Focus behavior

Open **Settings… > Focus & connection**. All focus options are off by default.

| Option | Behavior |
|---|---|
| Off | Approve the prompt without trying to return focus. |
| Quiet focus | Detect a Chrome activation with a matching consent sheet and return focus to the previous app. |
| Fast focus via local relay | Prepare a short focus-return window before a client connection triggers the prompt. Clients must use the relay address. |
| Keep one Chrome connection open | With Fast focus, hold an approved Chrome connection and share it among clients. |
| Keep the browser open and connected | With the held connection, open the browser hidden when needed and reconnect when the connection is lost. |
| First click works in background browser windows | With the held connection, let the first click in a window that is not in front reach the page. |

The focus helpers run only while approval is active. Turning approval off,
pausing, or choosing Observe only stops the relay and disconnects its clients.
Quitting the menu-bar app stops its helpers. The relay is an app-managed resident
process, not a separately installed system service. Clients must reconnect after
it restarts. This held-connection option first shipped in [v1.4.0 on October 3,
2026](https://github.com/dev-newb/yes-dev/releases/tag/v1.4.0).

Quiet focus checks for a recent absence of keyboard or mouse input before it
returns focus. Input after Fast focus is armed cancels the return. These controls
reduce an interruption; they do not prevent Chrome from activating or guarantee
where an in-flight keystroke lands. With a full-screen app, the activation can
also switch Spaces. See [focus test limits](../tests/README.md).

### Fast focus through the local relay (macOS, experimental)

In **Settings… > Focus & connection**, choose **Fast focus via local relay**,
and select Chrome's data folder. The data folder contains `Local State`
and `DevToolsActivePort` (normally `~/Library/Application Support/Google/Chrome`),
rather than its `Default` or `Profile 1` subfolder. Enable Remote Debugging in
Chrome at `chrome://inspect/#remote-debugging`.

For Brave, choose `~/Library/Application Support/BraveSoftware/Brave-Browser`,
enable Remote Debugging at `brave://inspect/#remote-debugging`, and select **Also
approve Brave requests**. For Edge, choose `~/Library/Application Support/Microsoft
Edge`, enable it at `edge://inspect/#remote-debugging`, and select **Also approve
Microsoft Edge requests**. The relay serves one browser at a time.

Use the connection address shown in Settings, normally
`http://127.0.0.1:9333`, for the client's browser URL. For example, Playwright's
Python API connects with:

```python
browser = await playwright.chromium.connect_over_cdp("http://127.0.0.1:9333")
```

Clients that accept a browser websocket can use
`ws://127.0.0.1:9333/devtools/browser/yesdev`. HTTP discovery at `/json/version`
returns this address without opening a connection to Chrome. The relay binds
only to loopback and rejects website Origin headers and unrelated Host headers.

With held-connection reuse off, each client gets its own upstream Chrome socket,
so normal CDP messages and session IDs remain independent. Only handshakes are queued: the focus guard
acknowledges a short-lived request immediately before the relay opens Chrome's
socket. Existing clients then continue concurrently. Disconnects close their
upstream socket; a later connection rereads Chrome's endpoint after a restart.

Fast focus applies to connections through this relay. Direct Chrome connections
still work, but do not get a focus restore while Fast focus is selected. The
normal guard and fast guard are mutually exclusive to avoid competing restores.
Turning approvals off, choosing Observe only, or pausing the app stops the relay
and disconnects its clients. The relay resumes with approval; clients reconnect.

This is an experimental shortcut based on request timing, not proof that a
particular activation belongs to a consent sheet. Input after arming cancels the
restore; recent input permits the connection without returning focus.

When the browser is full screen on another desktop, macOS has to go there to show the
prompt. Fast focus then returns you after the approval, about two seconds later.

On its own, fast focus still creates one consent prompt per client connection.
Tick **Keep one Chrome connection open** in the same tab to stop that: the
relay keeps the first approved connection open and shares it among clients, also
at the same time. This needs Python 3.11 or later; on older versions clients take
turns, and a second client at the same time gets its own prompt. Sharing has the
[limits of the Windows relay](concurrent-relay.md#shared-state-and-limits): for
example, Playwright needs `noDefaults: true`. The relay also picks when: as soon as you open
Chrome yourself and it is in front without a key press or click for two
seconds, the relay asks for the connection then, so the one prompt
lands while you are already in Chrome and no agent triggers it later. If Chrome
starts in the background, or you are busy in it for the first minute, the first
agent opens the connection instead, as before. A Chrome that was already
running when Yes, Dev started is never prompted out of turn. All of this
removes the repeated prompts, not every reason Chrome comes forward: a tool
that opens a page in the foreground still brings Chrome to the front, as it
would over any connection.

Tick **Keep the browser open and connected** below it to have that connection ready
at any time, for example for agents that work while the Mac is locked. Yes, Dev then:

- opens the browser when Yes, Dev starts, and about 5 seconds after you quit it;
- connects whenever the browser is running without a connection, including right
  after an unlock;
- hides the browser again when it was only on screen for the prompt, or because an
  agent opened a tab. It stays in the Dock, and stays visible once you click it.

The browser comes to the front for a few seconds while it opens and asks. Yes, Dev
waits for two seconds without a key press or click first (moving the pointer or scrolling
does not count), and does not repeat a
prompt you cancel until the browser restarts. Turn the option off to keep the
browser closed. It needs the browser's standard data folder. Combined with **Start
Yes, Dev when I log in**, the connection is there after every login.

A connection lost while the Mac is locked comes back only after the unlock.

Tick **First click works in background browser windows** to pause a video or press a
button in a browser window that is not in front with one click, as on Windows. macOS
normally uses that click only to bring the window forward: Chromium ignores it unless a
debugger is attached to the tab. With this on, Yes, Dev attaches to the tab each window
shows, and lets go when you switch to another. Good to know:

- A click meant to bring the window forward also presses what is under the pointer.
- After you switch tabs it can take a second. The option itself applies at once, over the
  open connection.
- Nothing runs in the page, and the browser can still unload tabs to save memory. It
  skips some preloading for the tab you see, so a page can open slightly slower.
- It depends on how Chromium treats debugged tabs, so a browser update can end it. It
  needs a version from mid-2026 or later. Checked with Brave 159, not yet with Chrome or Edge.
- While an agent is connected, the first click may work without this too. Settings says
  **first click on** when it is Yes, Dev that does it.

Message ids are renumbered per client, so nothing in flight for a client that
left reaches the next one. When a client leaves, the relay undoes what it
changed in the browser: target discovery and auto-attach, download behavior,
request interception, certificate errors and permissions, then its sessions.
Browser contexts are disposed exactly when Chrome itself would dispose them on
a disconnect, which is when they were created with `disposeOnDetach: true`
(Playwright's are). Tabs it opened stay open. If Chrome refuses any of that
cleanup, or does not answer, the relay closes the held connection rather than
hand the next client a browser in an unknown state; the next client then costs
one prompt. While hold is on, `Browser.close` from any client ends that client,
never your Chrome. The browser's "controlled by automated test software" banner,
which would stay for as long as the connection is held, is
[closed for you](architecture.md#closing-the-automation-banner).

## Known limitations

- Before Python 3.11, the held connection is for sequential reuse: a simultaneous
  client gets a separate upstream connection and may need another approval. Direct
  connections bypass the relay and do not get its reuse behavior.
- While the Mac is locked, macOS hides the prompt from Accessibility, so nothing can
  approve it. The relay refuses new connections until you unlock. A connection held
  since before the lock keeps working, for every client.
- The relay can close a held socket if client-state cleanup fails, so the next
  connection can need a new prompt. This is not a guarantee of one prompt forever.
- **Toast card** can fall back to `tray.log` for the unbundled source app.
  Floating puffs do not depend on Notification Center permission.
- The keyboard fallback requires System Settings > Keyboard > **Keyboard
  navigation**. `defaults read -g AppleKeyboardUIMode` returning 2 or 3 indicates
  that it is enabled. Without it, the engine skips that fallback and retries.
- Login startup has not been verified across a real logout/login in the recorded
  macOS checks. The app bundle is not notarized, so build it on the Mac that runs it.
- Clouds use the screen with the menu bar. Approval matching does not depend on
  the overlay's coordinates.

See [architecture](architecture.md#finding-the-dialog-on-macos) for sheet matching,
activation delay, keyboard checks, and rendering details. Historical focus timings
are kept with [validation history](testing/historical-measurements.md).
