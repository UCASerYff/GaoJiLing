"""Own a Windows monitoring profile for the lifetime of its process."""

import ctypes
import hashlib
import os

from gaojiling import win32


class ProfileInstance:
    def __init__(self, directory):
        identity = os.path.normcase(str(directory.resolve()))
        self.name = "GaoJiLing." + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        self.existing = False
        self.handles = []
        try:
            # Keep the original name for older desktop builds. The global
            # mutex also covers another Windows session using this profile.
            for scope in ("Local", "Global"):
                ctypes.set_last_error(0)
                handle = win32.create_mutex(None, False, scope + "\\" + self.name)
                error = ctypes.get_last_error()
                if not handle:
                    raise ctypes.WinError(error)
                self.handles.append(handle)
                if error == 183:  # ERROR_ALREADY_EXISTS
                    self.existing = True
                    self.close()
                    break
        except BaseException:
            self.close()
            raise

    def close(self):
        while self.handles:
            win32.close_handle(self.handles.pop())
