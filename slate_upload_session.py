"""Session-local retention of a reconciled pair of uploaded slate files."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SlateUpload:
    name: str
    data: bytes
    omitted: bool = False

    def getvalue(self):
        return self.data


NO_DAILY = SlateUpload('DAILY export not provided', b'', omitted=True)


def select_upload_pair(contest, daily, retained, *, without_daily=False):
    """Return (pair, recovered). Never combine a new file with a retained partner."""
    if without_daily and daily is None:
        daily = NO_DAILY
    if contest is not None and daily is not None:
        if not contest.data or (not daily.data and daily != NO_DAILY):
            return None, False
        return (contest, daily), False
    if retained is None or (daily is None and retained[1] == NO_DAILY):
        return None, False
    for incoming, original in zip((contest,daily),retained):
        if incoming is not None and incoming != original:
            return None, False
    return retained, True
