"""Made-up rating files. Every name, ID and CUSIP here is invented."""
import zipfile

NS = "http://xbrl.sec.gov/ratings/2015-03-31"
AGENCY = {
    "moodys": "Moody's Investors Service",
    "sp": " Standard &amp; Poor's Ratings Services ",
    "fitch": "Fitch Ratings",
}


def tag(name, value, attrs=""):
    return "" if value is None else f'<r:{name} contextRef="m"{attrs}>{value}</r:{name}>'


def action(r="A", rad="2020-01-02", rac="NW", rt="Senior Unsecured", rst=None, rtt=None,
           wst=None, rol=None, oan=None, ip="true", box="INRD"):
    body = "".join(tag(k, v) for k, v in [
        ("IP", ip), ("R", r), ("RAD", rad), ("RAC", rac), ("WST", wst), ("ROL", rol),
        ("OAN", oan), ("RT", rt), ("RST", rst), ("RTT", rtt)])
    return f"<r:{box}>{body}</r:{box}>"


def bond(*actions, cusip=None, name="Test Note", ini=None, scheme="NRSRO", coupon=None,
         maturity=None, par=None, currency="USD"):
    ids = tag("CUSIP", cusip) + (tag("INI", ini) + tag("INIS", scheme) if ini else "")
    extra = (tag("CR", coupon, ' unitRef="Rate"') + tag("MD", maturity)
             + tag("PV", par, f' decimals="-6" unitRef="{currency}"'))
    return f'<r:IND>{tag("OBT", "Instrument")}{tag("INSTNAME", name)}{ids}{extra}{"".join(actions)}</r:IND>'


def issuer(*bonds, name="Example Corp", sector="Corporate", lei=None):
    return f'<r:ISD>{tag("SSC", sector)}{tag("ISSNAME", name)}{tag("LEI", lei)}{"".join(bonds)}</r:ISD>'


def company(*actions, name="Example Corp"):
    return f'<r:OD>{tag("OSC", "Corporate")}{tag("OBNAME", name)}{"".join(actions)}</r:OD>'


def document(*records, agency="moodys", date="2026-10-01", prolog=""):
    return (f'<?xml version="1.0" encoding="UTF-8"?>{prolog}'
            f'<x:xbrl xmlns:x="http://www.xbrl.org/2003/instance" xmlns:r="{NS}"><r:ROCRA>'
            f'{tag("RAN", AGENCY[agency])}{tag("FCD", date)}{"".join(records)}'
            f'</r:ROCRA></x:xbrl>').encode()


def write_zip(path, *documents, names=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for n, d in enumerate(documents):
            z.writestr(names[n] if names else f"file-{n}.xml", d)
    return path
