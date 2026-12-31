"""YesDev as a Mac app: opened again from Applications or the Dock, and its menus.

The menu bar icon can be hidden, so opening the app has to lead to Settings. macOS
sends the running app a "reopen" event for that. The event goes to the menu-bar app,
although its helpers run from the same bundle (checked on macOS 27.3). A second copy
that does get started asks the first one to show Settings, then exits.
"""
from __future__ import annotations

import subprocess

from AppKit import (
    NSApplication, NSMenu, NSMenuItem, NSNotificationSuspensionBehaviorDeliverImmediately,
    NSRunningApplication,
)
from Foundation import NSAppleEventManager, NSDistributedNotificationCenter, NSObject
import objc
import rumps.rumps

from platform_mac import DATA_DIR

SHOW_SETTINGS = "com.jtmotox.yesdev.show-settings"
LOGIN_WINDOW_S = 180      # YesDev has taken up to a minute and a half to start at login


def _code(text: str) -> int:
    return int.from_bytes(text.encode("ascii"), "big")


def running_s(bundle: str) -> float | None:
    """How long an app has been running. launchDate() is None for Finder and its like."""
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
    if not apps:
        return None
    try:
        text = subprocess.run(["/bin/ps", "-o", "etime=", "-p", str(apps[0].processIdentifier())],
                              capture_output=True, text=True, timeout=2).stdout.strip()
        days, _, clock = text.rpartition("-")              # [[days-]hours:]minutes:seconds
        seconds = 0
        for part in clock.split(":"):
            seconds = seconds * 60 + int(part)
        return int(days or 0) * 86400 + seconds
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def launched_at_login(start_at_login: bool) -> bool:
    """Whether macOS started the app at login, rather than the user opening it.

    Only valid while the app finishes launching. The launch event says so, but it is
    not always marked for apps that register themselves, so a start shortly after
    Finder's, with start at login on, counts too.
    """
    event = NSAppleEventManager.sharedAppleEventManager().currentAppleEvent()
    if event is not None and event.eventID() == _code("oapp"):
        reason = event.paramDescriptorForKeyword_(_code("prdt"))
        if reason is not None and reason.enumCodeValue() == _code("lgit"):
            return True
    if not start_at_login:
        return False
    since_login = running_s("com.apple.finder")
    return since_login is not None and since_login < LOGIN_WINDOW_S


def request_settings() -> None:
    """From a second copy: ask the one already running to show Settings."""
    NSDistributedNotificationCenter.defaultCenter(
        ).postNotificationName_object_userInfo_deliverImmediately_(SHOW_SETTINGS, str(DATA_DIR), None, True)


class AppDelegate(rumps.rumps.NSApp):
    """rumps' own delegate, plus opening Settings. `tray` is set before the app runs."""
    tray = None

    def applicationDidFinishLaunching_(self, notification):
        objc.super(AppDelegate, self).applicationDidFinishLaunching_(notification)
        NSDistributedNotificationCenter.defaultCenter(
            ).addObserver_selector_name_object_suspensionBehavior_(
                self, "showSettings:", SHOW_SETTINGS, str(DATA_DIR),
                NSNotificationSuspensionBehaviorDeliverImmediately)
        self.tray.on_launched()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _visible):
        self.tray.on_settings()
        return False

    def showSettings_(self, _sender):
        self.tray.on_settings()


def install(tray) -> None:
    """Before tray.run(): use the delegate above, and stop the helpers on any quit."""
    AppDelegate.tray = tray
    rumps.rumps.NSApp = AppDelegate
    rumps.events.before_start.register(tray.start_menu_bar)     # the icon exists by then
    # Cmd-Q and the Dock's Quit do not go through the menu bar's Quit item.
    rumps.events.before_quit.register(tray.shutdown)
    app = NSApplication.sharedApplication()
    app.setMainMenu_(main_menu())
    # In the Dock at logout, macOS would open it again at login, next to Start at login.
    app.disableRelaunchOnLogin()


def main_menu():
    """Without a main menu, Cmd-W, Cmd-Q and even Cmd-V do nothing in Settings."""
    menus = (
        ("YesDev", (("Settings…", "showSettings:", ","), None,
                    ("Hide YesDev", "hide:", "h"), None,
                    ("Quit YesDev", "terminate:", "q"))),
        ("Edit", (("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), None,
                  ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"),
                  ("Select All", "selectAll:", "a"))),
        ("Window", (("Close", "performClose:", "w"),)),
    )
    bar = NSMenu.alloc().init()
    for title, items in menus:
        menu = NSMenu.alloc().initWithTitle_(title)
        for item in items:
            if item is None:
                menu.addItem_(NSMenuItem.separatorItem())
            else:
                menu.addItemWithTitle_action_keyEquivalent_(*item)
        holder = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
        holder.setSubmenu_(menu)
        bar.addItem_(holder)
    return bar
