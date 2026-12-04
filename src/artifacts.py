"""Publish completed artifacts from staging on the destination filesystem."""

import os
import time


def replace_output(staged, output):
    for attempt in range(4):
        try:
            os.replace(staged, output)
            return
        except PermissionError as error:
            # A concurrent Windows replace can briefly lock the destination.
            if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 3:
                raise
            time.sleep(0.015 * (attempt + 1))
