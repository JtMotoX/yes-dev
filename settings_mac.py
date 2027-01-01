"""Native, reusable settings window owned by the menu-bar app's main thread."""
from __future__ import annotations

from AppKit import (
    NSAlert, NSAlertFirstButtonReturn,
    NSApplication, NSBackingStoreBuffered, NSBezelStyleRounded, NSButton,
    NSButtonTypeSwitch, NSColor, NSFont, NSMakeRect, NSOpenPanel, NSPasteboard,
    NSPasteboardTypeString, NSPopUpButton, NSTabView, NSTabViewItem, NSTextField,
    NSView, NSWindow, NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorDefault,
    NSWindowStyleMaskClosable, NSWindowStyleMaskTitled,
)
from Foundation import NSObject, NSURL
from pathlib import Path

import alerts
import platform_mac
from settings_model import DEFAULTS, validate


class _YesDevSettingsActions(NSObject):
    controller = None

    def changed_(self, sender):
        self.controller.commit()
        self.controller.changed(str(sender.identifier()))

    def controlTextDidEndEditing_(self, notification):
        self.controller.text_ended(str(notification.object().identifier()))

    def control_textView_doCommandBySelector_(self, field, _editor, selector):
        if selector not in ("cancelOperation:", b"cancelOperation:"):
            return False
        self.controller.escape(str(field.identifier()))
        return True

    def restore_(self, sender):
        self.controller.confirm_restore()

    def windowDidResignKey_(self, _notification):
        self.controller.commit()

    def windowWillClose_(self, _notification):
        self.controller.closed()

    def settle_(self, _):
        self.controller.window.setCollectionBehavior_(NSWindowCollectionBehaviorDefault)

    def resume_(self, sender):
        self.controller.owner.resume()
        self.controller.refresh_status()

    def fix_(self, sender):
        self.controller.owner.on_fix()

    def browse_(self, sender):
        self.controller.browse()

    def copyAddress_(self, sender):
        self.controller.copy_address()

    def menuBar_(self, sender):
        platform_mac.open_menu_bar_settings()

    def accessibility_(self, sender):
        self.controller.owner.on_grant_accessibility(None)
        self.controller.refresh_status()


class _YesDevSettingsWindow(NSWindow):
    def cancelOperation_(self, _sender):       # Esc, outside a text field
        self.performClose_(None)


class SettingsWindow:
    """Every change applies at once: a click right away, typed text when it is finished."""

    def __init__(self, owner):
        self.owner = owner
        self.actions = _YesDevSettingsActions.alloc().init()
        self.actions.controller = self
        self.fields = {}
        self.choices = {}
        self.unapplied = set()   # rejected so far, such as a number out of range
        self.window = _YesDevSettingsWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 680, 673), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered, False)
        self.window.setTitle_("Yes, Dev Settings")
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self.actions)
        self.is_open = False     # isVisible is also False while the app is hidden
        self.window.center()
        content = self.window.contentView()
        self.label(content, "Yes, Dev", 28, 619, 620, 30, size=24, bold=True)
        self.status = self.label(content, "", 29, 593, 370, 22, secondary=True)
        self.resume_button = self.button(content, "Resume", "resume:", 391, 624, 100, 30)
        self.fix_button = self.button(content, "", "fix:", 391, 624, 100, 30)
        self.button(content, "Accessibility…", "accessibility:", 499, 624, 152, 30)
        self.permission = self.label(content, "", 419, 593, 232, 22, secondary=True)
        tabs = NSTabView.alloc().initWithFrame_(NSMakeRect(20, 70, 640, 504))
        content.addSubview_(tabs)
        general = self.tab(tabs, "General")
        focus = self.tab(tabs, "Focus & connection")
        self.checkbox(general, "enabled", "Automatically approve debugging requests", 22, 435)
        self.checkbox(general, "observe_only", "Observe only — record requests without approving", 22, 407)
        self.checkbox(general, "include_edge", "Also approve Microsoft Edge requests", 22, 379)
        self.checkbox(general, "include_brave", "Also approve Brave requests", 22, 351)
        self.checkbox(general, "start_at_login", "Start Yes, Dev when I log in", 22, 323)
        self.checkbox(general, "keep_in_dock", "Keep 'Yes, Dev' in the dock when running", 22, 295)
        self.checkbox(general, "keep_in_menu_bar", "Keep 'Yes, Dev' in the menubar when running", 22, 267)
        self.fields["keep_in_menu_bar"].setToolTip_(
            "Without the icon, open Yes, Dev from Applications or the Dock to get Settings.")
        self.fields["keep_in_menu_bar"].setFrameSize_((420, 26))
        self.button(general, "Icon missing?", "menuBar:", 454, 265, 144, 30).setToolTip_(
            "macOS has its own switch for this icon, and both have to be on. This opens System "
            "Settings > Menu Bar, where YesDev has to be allowed. An app that tidies the menu "
            "bar can also have hidden the icon.")
        self.checkbox(general, "color_icon", "Use a colored menu bar icon", 22, 239)
        self.popup(general, "notify_style", "Approval notice", [
            ("Floating puffs", "puffs"), ("Toast card", "toast"), ("Silent", "none")], 208)
        self.number(general, "poll_ms", "Check interval", "milliseconds", 169)
        self.number(general, "arm_minutes", "Stay on for", "minutes · 0 means until turned off", 131)
        self.number(general, "burst_limit", "Pause after", "approvals / minute · 0 disables", 93)
        self.popup(general, "burst_action", "When a burst occurs", [
            ("Ask me first (5 seconds)", "ask"), ("Pause automatically", "stop")], 55)
        self.checkbox(general, "diagnostics", "Detailed diagnostic logging", 22, 16)

        self.popup(focus, "focus_mode", "Focus behavior", [
            ("Off", "off"), ("Quiet focus", "standard"),
            ("Fast focus via local relay (experimental)", "relay")], 424)
        self.label(focus, "Quiet focus returns you to your previous app after Chrome opens a prompt.\n"
                   "Fast focus shortens the interruption for tools using the address below.",
                   22, 361, 574, 52, secondary=True)
        self.label(focus, "Chrome, Edge or Brave data folder", 22, 328, 570, 22, bold=True)
        path = self.textfield(focus, "relay_profile", 22, 293, 467, 26)
        path.setToolTip_("The data folder contains Local State and DevToolsActivePort, not the Default subfolder. "
                         "In ~/Library/Application Support, Edge's is Microsoft Edge and Brave's is "
                         "BraveSoftware/Brave-Browser.")
        self.browse_button = self.button(focus, "Choose…", "browse:", 498, 291, 100, 30)
        self.label(focus, "Choose the folder containing the browser’s Local State file.",
                   22, 264, 576, 22, secondary=True)
        self.number(focus, "relay_port", "Local port", "default: 9333", 228)
        self.checkbox(focus, "relay_hold", "Keep one browser connection open, so it asks once per launch", 22, 194)
        self.fields["relay_hold"].setToolTip_(
            "Chrome asks when you open it, while you are already in it, instead of when an agent "
            "first connects. Clients share that connection, also at the same time (Python 3.11 or "
            "later; before that they take turns).")
        self.checkbox(focus, "relay_keep_open", "Keep the browser open and connected", 42, 166)
        self.fields["relay_keep_open"].setToolTip_(
            "Opens the browser hidden when Yes, Dev starts, reopens it after you quit it, and "
            "reconnects if the connection drops, so agents can still use it while the Mac is "
            "locked. Turn this off to keep the browser closed.")
        self.checkbox(focus, "relay_first_click", "First click works in background browser windows", 42, 138)
        self.fields["relay_first_click"].setToolTip_(
            "Otherwise the first click only brings the window forward, and a second one pauses the "
            "video or presses the button. With this on, a click meant to bring the window forward "
            "also presses what is under the pointer.")
        self.label(focus, "Connection address", 22, 106, 176, 22, bold=True)
        self.address = self.label(focus, "", 202, 106, 246, 22)
        self.address.setSelectable_(True)
        self.copy_button = self.button(focus, "Copy address", "copyAddress:", 454, 102, 144, 30)
        self.relay_status = self.label(focus, "", 22, 60, 577, 40, secondary=True)

        self.button(content, "Restore Default Settings", "restore:", 22, 24, 190, 32)
        self.error = self.label(content, "", 226, 0, 425, 48)
        self.error.setTextColor_(NSColor.systemRedColor())

    @staticmethod
    def tab(tabs, title):
        item = NSTabViewItem.alloc().initWithIdentifier_(title)
        item.setLabel_(title)
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 615, 410))
        item.setView_(view)
        tabs.addTabViewItem_(item)
        return view

    @staticmethod
    def label(parent, text, x, y, w, h, size=13, bold=False, secondary=False):
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
        field.setStringValue_(text)
        field.setEditable_(False)
        field.setSelectable_(False)
        field.setBordered_(False)
        field.setDrawsBackground_(False)
        field.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
        if secondary:
            field.setTextColor_(NSColor.secondaryLabelColor())
        parent.addSubview_(field)
        return field

    def button(self, parent, title, action, x, y, w, h):
        button = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
        button.setTitle_(title)
        button.setBezelStyle_(NSBezelStyleRounded)
        button.setTarget_(self.actions)
        button.setAction_(action)
        parent.addSubview_(button)
        return button

    def checkbox(self, parent, key, title, x, y):
        button = self.button(parent, title, "changed:", x, y, 578, 26)
        button.setButtonType_(NSButtonTypeSwitch)
        button.setIdentifier_(key)
        self.fields[key] = button

    def textfield(self, parent, key, x, y, w, h):
        field = NSTextField.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
        field.setAccessibilityLabel_(key.replace("_", " ").capitalize())
        field.setIdentifier_(key)
        field.setDelegate_(self.actions)
        parent.addSubview_(field)
        self.fields[key] = field
        return field

    def number(self, parent, key, title, suffix, y):
        self.label(parent, title, 22, y+2, 156, 22)
        self.textfield(parent, key, 186, y, 86, 26)
        self.label(parent, suffix, 285, y+2, 320, 22, secondary=True)

    def popup(self, parent, key, title, choices, y):
        self.label(parent, title, 22, y+3, 164, 22)
        popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(184, y, 414, 28), False)
        popup.addItemsWithTitles_([label for label, _ in choices])
        popup.setAccessibilityLabel_(title)
        popup.setIdentifier_(key)
        popup.setTarget_(self.actions)
        popup.setAction_("changed:")
        parent.addSubview_(popup)
        self.fields[key] = popup
        self.choices[key] = [value for _, value in choices]

    def show(self):
        if not self.is_open:
            self.load(self.fields)
        self.is_open = True
        self.refresh_status()
        self.owner.sync_dock()       # before the window: a Dock app gets its menus
        # Coming to the front can make macOS leave a full-screen app for a desktop.
        # The window would stay behind, so show it on both, then keep it where it lands.
        self.window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces)
        self.actions.performSelector_withObject_afterDelay_("settle:", None, 1.0)
        self.window.makeKeyAndOrderFront_(None)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    def closed(self):
        """Every way of closing ends here: Esc, Cmd-W, the red button."""
        self.commit()
        self.is_open = False
        self.owner.sync_dock()

    def in_effect(self):
        values = dict(self.owner.cfg)
        values["start_at_login"] = platform_mac.autostart_enabled()
        values["focus_mode"] = "relay" if values["relay_enabled"] else "standard" if values["quiet_focus"] else "off"
        return values

    def load(self, keys):
        """Show what is in effect for these settings, dropping anything not applied."""
        values = self.in_effect()
        for key in keys:
            field = self.fields[key]
            if key in self.choices:
                field.selectItemAtIndex_(self.choices[key].index(values[key]))
            elif isinstance(field, NSButton):
                field.setState_(int(values[key]))
            else:
                field.setStringValue_(str(values[key]))
        self.unapplied -= set(keys)
        if not self.unapplied:
            self.error.setStringValue_("")
        self.enable_fields()

    def enable_fields(self):
        active = self.choices["focus_mode"][self.fields["focus_mode"].indexOfSelectedItem()] == "relay"
        for field in (self.fields["relay_profile"], self.fields["relay_port"], self.fields["relay_hold"],
                      self.browse_button, self.copy_button):
            field.setEnabled_(active)
        for key in ("relay_keep_open", "relay_first_click"):
            self.fields[key].setEnabled_(active and bool(self.fields["relay_hold"].state()))

    def refresh_status(self):
        # The port in effect, not one that is still being typed.
        self.address.setStringValue_(f"http://127.0.0.1:{self.owner.cfg['relay_port']}")
        self.relay_status.setStringValue_(self.owner.relay_status_text())
        self.status.setStringValue_(self.owner.status_line())
        problem = self.owner.alerts[0] if self.owner.alerts else None
        self.status.setTextColor_(NSColor.secondaryLabelColor() if problem is None else
                                  NSColor.systemRedColor() if problem.level == alerts.RED else
                                  NSColor.systemOrangeColor())
        paused = self.owner.paused_reason is not None
        self.resume_button.setHidden_(not paused)
        self.fix_button.setHidden_(paused or problem is None or not problem.fix)
        if problem is not None:
            self.fix_button.setTitle_("Open log" if problem.fix.endswith("log") else "Fix…")
        self.permission.setStringValue_("Accessibility: granted" if platform_mac.is_trusted()
                                       else "Accessibility permission required")

    def commit(self):
        """Finish the text being typed, as Tab does. A click on a button does not."""
        self.window.makeFirstResponder_(None)

    def typed(self, key):
        """Whether this text differs from what is in effect."""
        return str(self.fields[key].stringValue()) != str(self.owner.cfg[key])

    def text_ended(self, key):
        if key in self.unapplied or self.typed(key):
            self.changed(key)

    def escape(self, key):
        """Esc in a text field: undo the typing, or close when there is none."""
        if not self.typed(key):
            self.window.performClose_(None)
            return
        self.fields[key].abortEditing()
        self.load({key})
        self.commit()

    def entered(self, keys):
        """The settings in effect, with these fields as they are in the window."""
        values = self.in_effect()
        for key in keys:
            field = self.fields[key]
            if key in self.choices:
                values[key] = self.choices[key][field.indexOfSelectedItem()]
            elif isinstance(field, NSButton):
                values[key] = bool(field.state())
            else:
                values[key] = str(field.stringValue())
        mode = values.pop("focus_mode")
        login = values.pop("start_at_login")
        values["quiet_focus"] = mode != "off"
        values["relay_enabled"] = mode == "relay"
        for key in ("relay_keep_open", "relay_first_click"):
            values[key] = values[key] and values["relay_hold"]
        return validate(values), login

    def changed(self, key):
        """Apply this change, along with rejected ones that it makes valid.

        Choosing a folder can complete an earlier choice of Fast focus. When something
        else is still wrong, this change applies alone and the message stays.
        """
        self.unapplied.add(key)
        error = ""
        for keys in (set(self.unapplied), {key}):
            try:
                values, login = self.entered(keys)
            except ValueError as exc:
                error = error or str(exc)
                continue
            error = self.apply(values, login, keys) or error
            break
        self.error.setStringValue_(error)
        self.enable_fields()

    def apply(self, values, login, keys):
        """Returns what went wrong, if anything. The window then shows what is in effect."""
        error = ""
        try:
            self.owner.apply_settings(values, login)
        except Exception as exc:
            error = str(exc)
        self.load(set(self.fields) - (self.unapplied - set(keys)))
        self.refresh_status()
        return error

    def confirm_restore(self):
        self.commit()
        alert = NSAlert.alloc().init()
        alert.setMessageText_("Restore default settings?")
        alert.setInformativeText_(
            "Every setting on both tabs goes back to its default right away.\n\n"
            "Automatic approval will be on, for Chrome only. Quiet focus, Fast focus and starting "
            "at login will be off. Tools using the connection address will be disconnected.")
        restore = alert.addButtonWithTitle_("Restore Defaults")
        restore.setHasDestructiveAction_(True)
        restore.setKeyEquivalent_("")            # Return must not reset everything
        alert.addButtonWithTitle_("Cancel")
        alert.window().setPreventsApplicationTerminationWhenModal_(False)

        def answered(response):
            if response == NSAlertFirstButtonReturn:
                self.restore_defaults()
        # A sheet, not runModal: that would stop the timer that watches for bursts.
        alert.beginSheetModalForWindow_completionHandler_(self.window, answered)

    def restore_defaults(self):
        self.error.setStringValue_(self.apply(validate({**self.owner.cfg, **DEFAULTS}), False, self.fields))

    def browse(self):
        self.commit()
        panel = NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(False)
        panel.setCanChooseDirectories_(True)
        panel.setAllowsMultipleSelection_(False)
        panel.setCanCreateDirectories_(False)
        panel.setPrompt_("Choose folder")
        current = Path(str(self.fields["relay_profile"].stringValue())).expanduser()
        if current.is_dir():
            panel.setDirectoryURL_(NSURL.fileURLWithPath_(str(current)))
        panel.setMessage_("Choose the browser’s data folder (the folder containing Local State).")
        if panel.runModal() == 1:
            self.fields["relay_profile"].setStringValue_(str(panel.URL().path()))
            self.text_ended("relay_profile")

    def copy_address(self):
        pasteboard = NSPasteboard.generalPasteboard()
        pasteboard.clearContents()
        pasteboard.setString_forType_(str(self.address.stringValue()), NSPasteboardTypeString)
