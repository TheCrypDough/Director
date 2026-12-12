"""Read explicit framing labels from local JPEG metadata and structured filename tags."""
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree


XMP_APP1 = b"http://ns.adobe.com/xap/1.0/\0"
PHOTOSHOP_APP13 = b"Photoshop 3.0\0"
DM_SIZE = "{http://ns.adobe.com/xmp/1.0/DynamicMedia/}shotSize"
SUBJECT = "{http://purl.org/dc/elements/1.1/}subject"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
SIZES = {
    "extreme wide shot":"Extreme wide shot", "extreme long shot":"Extreme wide shot",
    "wide shot":"Wide shot", "long shot":"Wide shot", "full shot":"Full shot",
    "medium wide shot":"Medium wide shot", "medium long shot":"Medium wide shot",
    "medium shot":"Medium shot", "medium close up":"Medium close-up", "medium closeup":"Medium close-up",
    "close up":"Close-up", "closeup":"Close-up", "extreme close up":"Extreme close-up",
    "extreme closeup":"Extreme close-up", "insert shot":"Insert shot", "cowboy shot":"Cowboy shot",
    "two shot":"Two-shot", "three shot":"Three-shot", "establishing shot":"Establishing shot",
    "medium two shot":"Medium two-shot", "wide two shot":"Wide two-shot",
    "over the shoulder shot":"Over-the-shoulder shot", "point of view shot":"Point-of-view shot",
}
CODES = {"EWS":"Extreme wide shot","ELS":"Extreme wide shot","WS":"Wide shot","LS":"Wide shot",
         "FS":"Full shot","MWS":"Medium wide shot","MLS":"Medium wide shot",
         "MS":"Medium shot","MCU":"Medium close-up","CU":"Close-up","ECU":"Extreme close-up",
         "OTS":"Over-the-shoulder shot","POV":"Point-of-view shot"}
FIELD = re.compile(r"(?<![a-z0-9])(?:shot[ _-]*(?:size|type)|framing)\s*[:=_-]\s*", re.I)


def label(value, explicit=False):
    if not value or len(value) > 160:
        return None
    value = value.strip()
    field = FIELD.match(value)
    if field:
        explicit = True
        value = value[field.end():].strip()
    choices = re.split(r"[/,+&]|\s+or\s+", value, flags=re.I)
    if len(choices) > 1:
        sizes = {label(choice, explicit) for choice in choices}
        if len(sizes) == 1:
            return sizes.pop()
        return "?" if explicit or None not in sizes else None
    word = re.sub(r"[-_\s]+", " ", value.casefold()).strip()
    # An unknown value in a property expressly declaring framing prevents a guess.
    full_label = SIZES.get(word)
    if full_label or not explicit:
        return full_label
    return CODES.get(value.upper()) or SIZES.get(word + " shot") or "?"


def filename_labels(filename):
    stem = PurePosixPath(filename).stem[:512]
    parts = re.split(r"(?:__+|\s[-–—]\s|[\[\](){};|])", stem)
    values = set()
    for index, part in enumerate(parts):
        field = FIELD.search(part)
        if field:
            values.add(label(part[field.start():]))
        elif index and part.strip():
            values.add(label(part))
    # Export names commonly put a complete term after a numeric frame identifier.
    indexed = re.search(r"(?:^|[_ .-])\d+[_ .-]+([a-z][a-z _-]*)$", stem, re.I)
    if indexed:
        values.add(label(indexed.group(1)))
    return values - {None}


def xmp_labels(packet):
    try:
        xml = packet.decode("utf-8-sig")
        if "\0" in xml or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.I):
            return set()
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError, ValueError):
        return set()
    values = set()
    for index, node in enumerate(root.iter()):
        if index >= 1024:
            return {"?"}
        if DM_SIZE in node.attrib:
            values.add(label(node.attrib[DM_SIZE], True))
        if node.tag == DM_SIZE:
            values.add(label(node.text, True))
        if node.tag == SUBJECT:
            values.add(label(node.text))
            for container in node:
                if container.tag in (RDF + "Bag", RDF + "Seq"):
                    values.update(label(item.text) for item in container if item.tag == RDF + "li")
    return values - {None}


def iim_labels(data):
    values = set()
    offset = 0
    while offset + 5 <= len(data):
        if data[offset] != 0x1C:
            return set()
        identity = data[offset + 1:offset + 3]
        size = int.from_bytes(data[offset + 3:offset + 5], "big")
        offset += 5
        if size & 0x8000:
            count = size & 0x7FFF
            if not 1 <= count <= 4 or offset + count > len(data):
                return set()
            size = int.from_bytes(data[offset:offset + count], "big")
            offset += count
        if offset + size > len(data):
            return set()
        if identity == b"\x02\x19" and size <= 64:  # IIM dataset 2:25 is the repeatable Keywords field.
            values.add(label(data[offset:offset + size].decode("utf-8", errors="replace")))
        offset += size
    return values - {None} if offset == len(data) else set()


def iptc_labels(data):
    values = set()
    offset = len(PHOTOSHOP_APP13)
    while offset + 12 <= len(data):
        if data[offset:offset + 4] != b"8BIM":
            return set()
        resource = int.from_bytes(data[offset + 4:offset + 6], "big")
        name_bytes = data[offset + 6] + 1
        size_offset = offset + 6 + name_bytes + (name_bytes % 2)
        if size_offset + 4 > len(data):
            return set()
        size = int.from_bytes(data[size_offset:size_offset + 4], "big")
        start = size_offset + 4
        if start + size > len(data):
            return set()
        if resource == 0x0404:
            values.update(iim_labels(data[start:start + size]))
        offset = start + size + (size % 2)
    return values if offset == len(data) else set()


def resolve_labels(filename, metadata):
    values = filename_labels(filename)
    for marker, segment in metadata:
        if marker == 0xE1 and segment.startswith(XMP_APP1):
            values.update(xmp_labels(segment[len(XMP_APP1):]))
        elif marker == 0xED and segment.startswith(PHOTOSHOP_APP13):
            values.update(iptc_labels(segment))
    return next(iter(values)) if len(values) == 1 and "?" not in values else ""
