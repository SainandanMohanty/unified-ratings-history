"""Read one rating history XML file. All three agencies use the same SEC schema."""
import datetime as dt
import io
import xml.etree.ElementTree as ET
from typing import NamedTuple

NS = "{http://xbrl.sec.gov/ratings/2015-03-31}"
IND, INRD, ISD, OD = NS + "IND", NS + "INRD", NS + "ISD", NS + "OD"
HEADER = {NS + t: t for t in ("SSC", "ISSNAME", "LEI")}


class BadFile(Exception):
    """The file is broken, unsafe, or not a rating history file."""


class Action(NamedTuple):
    date: dt.date | None
    rating: str | None
    action: str | None
    rating_type: str | None
    subtype: str | None
    term_text: str | None
    outlook: str | None
    watch: str | None
    note: str | None
    issuer_paid: bool | None


class Bond(NamedTuple):
    issuer: str | None
    lei: str | None
    sector: str | None
    name: str | None
    kind: str | None
    cusip: str | None
    agency_id: str | None
    id_scheme: str | None
    coupon: float | None
    maturity: dt.date | None
    par: float | None
    currency: str | None
    actions: list[Action]


class FileResult:
    def __init__(self):
        self.agency = self.file_date = None
        self.bonds: list[Bond] = []
        self.company_records = self.actions_read = self.duplicates = self.bad_dates = 0


def agency_from_name(name):
    n = (name or "").lower()
    return "moodys" if "moody" in n else "sp" if "standard & poor" in n or "s&p" in n else "fitch" if "fitch" in n else None


def _text(value):
    return (value or "").strip() or None


def _name(value):
    return _text((value or "").strip().strip('"'))


def _date(value):
    try:
        return dt.date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _number(value):
    try:
        return float(value) if value else None
    except ValueError:
        return None


def parse_file(data: bytes) -> FileResult:
    # Entity tricks need a DOCTYPE, which real files never have. Refusing UTF-16 keeps this check honest.
    if data[:2] in (b"\xff\xfe", b"\xfe\xff") or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise BadFile("unsafe or unexpected XML")
    out = FileResult()
    header, bonds = {}, []
    try:
        for _, el in ET.iterparse(io.BytesIO(data)):
            t = el.tag
            if t == IND:
                bonds.append(_bond(el, out))
                el.clear()
            elif t in HEADER:
                header[HEADER[t]] = el.text
            elif t == ISD:
                issuer, lei, sector = _name(header.get("ISSNAME")), _text(header.get("LEI")), _text(header.get("SSC"))
                out.bonds += [b._replace(issuer=issuer, lei=lei, sector=sector) for b in bonds]
                header, bonds = {}, []
                el.clear()
            elif t == OD:
                out.company_records += 1
                header = {}
                el.clear()
            elif t == NS + "RAN":
                out.agency = agency_from_name(el.text)
            elif t == NS + "FCD":
                out.file_date = _date(_text(el.text))
    except (ET.ParseError, ValueError, LookupError) as e:
        raise BadFile("not readable as XML") from e
    if out.agency is None:
        raise BadFile("not a Moody's, S&P or Fitch rating history file")
    return out


def _bond(el, out):
    d, actions, currency = {}, {}, None
    for child in el:
        if child.tag == INRD:
            out.actions_read += 1
            v = {f.tag: f.text for f in child}
            g = lambda k: _text(v.get(NS + k))
            raw_date, paid = g("RAD"), g("IP")
            date = _date(raw_date)
            if raw_date and date is None:
                out.bad_dates += 1
            a = Action(date, g("R"), g("RAC"), g("RT"), g("RST"), g("RTT"), g("ROL"), g("WST"), g("OAN"),
                       None if paid is None else paid in ("true", "1"))
            if a in actions:
                out.duplicates += 1
            actions[a] = None
        else:
            d[child.tag[len(NS):]] = child.text
            if child.tag == NS + "PV":
                currency = child.get("unitRef")
    g = lambda k: _text(d.get(k))
    return Bond(None, None, None, _name(d.get("INSTNAME")), g("OBT"), g("CUSIP"), g("INI"), g("INIS"),
                _number(g("CR")), _date(g("MD")), _number(g("PV")), currency, list(actions))
