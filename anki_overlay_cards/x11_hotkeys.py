from .locale_ui import tr
"""Global shortcuts on X11 using checked passive grabs on a dedicated connection."""

from ctypes import (
    CDLL, POINTER, Structure, c_char_p, c_int, c_uint8, c_uint16,
    c_uint32, c_void_p, cast, byref,
)

from aqt.qt import QSocketNotifier, QTimer, qconnect


class ScreenIterator(Structure):
    _fields_ = [("data", POINTER(c_uint32)), ("remaining", c_int), ("index", c_int)]


class RequestCookie(Structure):
    _fields_ = [("sequence", c_uint32)]


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


def parse_shortcut(sequence):
    *modifiers, key = sequence.split("+")
    masks = {"Shift": 1, "Ctrl": 4, "Alt": 8, "Meta": 64}
    if modifiers and all(part in masks for part in modifiers):
        mask = sum(masks[part] for part in set(modifiers))
        if len(key) == 1 and key.isascii() and key.isalnum():
            return mask, ord(key.lower())
        if key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 35:
            return mask, 0xFFBD + int(key[1:])
    raise OSError(tr('Сочетание {key} не поддерживается в сквозном режиме X11.').format(key=sequence))


class Hotkeys:
    def __init__(self, parent, actions):
        xcb = CDLL("libxcb.so.1")
        symbols = CDLL("libxcb-keysyms.so.1")
        self.free = bind(CDLL("libc.so.6"), "free", None, c_void_p)
        connect = bind(xcb, "xcb_connect", c_void_p, c_char_p, POINTER(c_int))
        self.disconnect = bind(xcb, "xcb_disconnect", None, c_void_p)
        has_error = bind(xcb, "xcb_connection_has_error", c_int, c_void_p)
        setup = bind(xcb, "xcb_get_setup", c_void_p, c_void_p)
        roots = bind(xcb, "xcb_setup_roots_iterator", ScreenIterator, c_void_p)
        next_screen = bind(xcb, "xcb_screen_next", None, POINTER(ScreenIterator))
        allocate = bind(symbols, "xcb_key_symbols_alloc", c_void_p, c_void_p)
        free_symbols = bind(symbols, "xcb_key_symbols_free", None, c_void_p)
        keycodes = bind(symbols, "xcb_key_symbols_get_keycode", POINTER(c_uint8), c_void_p, c_uint32)
        grab = bind(
            xcb, "xcb_grab_key_checked", RequestCookie, c_void_p, c_uint8,
            c_uint32, c_uint16, c_uint8, c_uint8, c_uint8,
        )
        check = bind(xcb, "xcb_request_check", c_void_p, c_void_p, RequestCookie)
        self.query_focus = bind(xcb, "xcb_get_input_focus", RequestCookie, c_void_p)
        self.focus_reply = bind(xcb, "xcb_get_input_focus_reply", c_void_p, c_void_p, RequestCookie, c_void_p)
        self.set_focus = bind(xcb, "xcb_set_input_focus", RequestCookie, c_void_p, c_uint8, c_uint32, c_uint32)
        self.flush = bind(xcb, "xcb_flush", c_int, c_void_p)
        socket_fd = bind(xcb, "xcb_get_file_descriptor", c_int, c_void_p)
        self.poll = bind(xcb, "xcb_poll_for_event", c_void_p, c_void_p)
        self.notifier = None
        self.callbacks = {}
        screen_number = c_int()
        self.connection = connect(None, byref(screen_number))
        try:
            if not self.connection or has_error(self.connection):
                raise OSError(tr('Нет подключения к X11.'))
            screen = roots(setup(self.connection))
            for _ in range(screen_number.value):
                next_screen(byref(screen))
            root_window = screen.data[0]
            table = allocate(self.connection)
            if not table:
                raise OSError(tr('Не удалось прочитать раскладку X11.'))
            try:
                for sequence, action in actions.items():
                    mask, symbol = parse_shortcut(sequence)
                    codes = keycodes(table, symbol)
                    if not codes:
                        raise OSError(tr('Сочетание {key} недоступно.').format(key=sequence))
                    try:
                        index = 0
                        while codes[index]:
                            keycode = codes[index]
                            # Ctrl+Shift with or without Caps Lock and Num Lock.
                            for locks in (0, 2, 16, 18):
                                cookie = grab(self.connection, 0, root_window, mask | locks, keycode, 1, 1)
                                error = check(self.connection, cookie)
                                if error:
                                    self.free(error)
                                    raise OSError(tr('Сочетание {key} уже занято.').format(key=sequence))
                            self.callbacks[(keycode, mask)] = action
                            index += 1
                    finally:
                        self.free(codes)
            finally:
                free_symbols(table)
            self.notifier = QSocketNotifier(
                socket_fd(self.connection), QSocketNotifier.Type.Read, parent
            )
            qconnect(self.notifier.activated, self.dispatch)
            QTimer.singleShot(0, self.dispatch)
        except Exception:
            self.close()
            raise

    def focused_window(self):
        reply = self.focus_reply(self.connection, self.query_focus(self.connection), None)
        if not reply:
            return None
        try:
            return cast(reply, POINTER(c_uint32))[2]
        finally:
            self.free(reply)

    def restore_focus(self, window):
        if window is not None and window > 1:
            self.set_focus(self.connection, 1, window, 0)
            self.flush(self.connection)

    def dispatch(self):
        while self.connection:
            event = self.poll(self.connection)
            if not event:
                return
            try:
                data = cast(event, POINTER(c_uint8))
                callback = self.callbacks.get((data[1], data[28] & 0xED)) if data[0] & 0x7F == 2 else None
            finally:
                self.free(event)
            if callback is not None:
                callback()

    def close(self):
        if self.notifier is not None:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
            self.notifier = None
        if self.connection:
            self.disconnect(self.connection)
            self.connection = None
