"""Find the ZIPs the user downloaded and work out which agency each is from."""
import re
import zipfile
from pathlib import Path
from typing import NamedTuple

from .parse import BadFile, parse_file


NAMES = {"moodys": "Moody's", "sp": "S&P", "fitch": "Fitch"}


class SourceProblem(Exception):
    """Something the user needs to fix in their data folder."""


class Source(NamedTuple):
    path: Path
    agency: str


def _agency(path):
    try:
        with zipfile.ZipFile(path) as z:
            small = sorted((i for i in z.infolist() if i.filename.lower().endswith(".xml")), key=lambda i: i.file_size)
            for info in small[:20]:
                try:
                    return parse_file(z.read(info)).agency
                except BadFile:
                    continue
    except (zipfile.BadZipFile, OSError) as e:
        raise SourceProblem(f"{path.name} is damaged or is not a ZIP file. Try downloading it again.") from e
    raise SourceProblem(f"{path.name} does not look like a Moody's, S&P or Fitch ratings history download. "
                        "Move it out of the data folder.")


def find_zips(folder) -> list[Source]:
    paths = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() == ".zip" and not p.name.startswith("."))
    seen = {}
    for p in paths:
        key = re.sub(r"\d{4}-\d{2}-\d{2}", "", p.name)
        if key in seen:
            raise SourceProblem(f"{seen[key].name} and {p.name} are two editions of the same download. Keep only the newer one.")
        seen[key] = p
    return [Source(p, _agency(p)) for p in paths]
