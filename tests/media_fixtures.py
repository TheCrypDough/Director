"""Synthetic media fixtures for tests without bundled media."""

import base64
import io
import zipfile


JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIs"
    "IxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAACAAIDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAA"
    "AAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAABAX/xAAUEQEAAAAAAAAAAAAAAAAA"
    "AAAA/9oADAMBAAIRAxEAPwCfgKQD/9k=")

# A 2×2 RGB PNG using red, green, blue, and white pixels.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFElEQVR4nGP4z8DAAMIM/////w8AH+4F+7C4l8kAAAAASUVORK5CYII=")

# This 64×48 color chart gives crop and motion tests distinguishable pixels.
PATTERN_JPEG = base64.b64decode(
    "/9j//gAQTGF2YzYyLjI4LjEwMQD/2wBDAAgMDA4MDhAQEBAQEBMSExQUFBMTExMUFBQVFRUZGRkVFRUUFBUVGBgZ"
    "GRscGxoaGRocHB4eHiQkIiIqKiszMz7/xACJAAEBAQEBAAAAAAAAAAAAAAAHBgUIBAEBAAMBAQAAAAAAAAAAAAAA"
    "BAMCBQEAEAABAAQLBQkBAAAAAAAAAAAAAqNk4wMWFQERBQRjEuKi0zGTsxQGNBNUg4JTIlE1EQABAgQFAwMFAQEA"
    "AAAAAAAREgECADETAwQyUUEhBXEUYSLBgTNCI3KR/8AAEQgAMABAAwEiAAIRAAMRAP/aAAwDAQACEQMRAD8AIjrg"
    "5kk6905hpl5nWOz2P80p6g/SeRwRZQXmQrTyRWh3aTM2T3SRfaM5LShd6spFgYkOYVbdSQejtUio2lnef62EdQs/"
    "dO8qAKFPGlkXOinig2KHoXtuHFk7t5kLSmjkKOk7tNczHDjJQ6gTVqjeRQ64OZJOvdOYaZeZ1jsfj/NKeoP0kscE"
    "WUF5kK08kVod2kzNktQUC5HG9Zc6IQnklR8bSzuzX7P6pX71TO3W/fob2ctEhzorsx/Hsvq8+EC8Zh4iIIcMG2zQ"
    "HdLAj7T3Byvq3jiWjqQDqPu0vwAmyWpkZjH9In4rUeQAPO837ZmV3fjRHP8Ar2kxNktQUF5HG9Zc6IQnklR8bTH3"
    "Zr9n9Ur96pmnjSyLnRTxQbFD0FDrglfDgyf4WQvVyRTUd3klyLG1uRTiviSuq64Rq6xwVmngp4Tw8f2xYacSaSW6"
    "ifdTRvMjpoL5E+HNtDMNks8Jd3Lsajn/AKzy/P4kXbrfp3FxSmi+WkAHy8+3orV+QHET2RnRhT8qjxp9iXIKGbkW"
    "h7jc9RC0VtKQYdRNH9mmDEw2yYsmFeo9dNK+XmnjSyLnRTxQbFD0FDrg0Hw4Mn+FkL1ckU1Hd5PcixtbkU4r4n//"
    "2Q=="
)


def deck(*items):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in items:
            archive.writestr(name, data)
    out.seek(0)
    return out
