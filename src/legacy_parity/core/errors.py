class Refused(Exception):
    """OFBiz refuses this."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


class NotRecorded(Exception):
    """What OFBiz does here isn't known from its source or the recordings, so the core won't guess."""
