"""Reported shot metadata shared by the catalog and private imports."""

CAMERA_FIELDS = ("people_count", "lighting_type", "lens_size", "film_format", "optical_format")
TITLE_CAMERA_FIELDS = ("lens_size", "film_format", "optical_format")
PEOPLE_COUNTS = ("0", "1", "2", "3", "4", "5", "6+")


def normalize_camera_field(name, value, *, strict=False):
    if value is None:
        return ""
    if name == "people_count":
        if type(value) is int:
            value = str(value)
        if isinstance(value, str) and (value := value.strip()) in ("", *PEOPLE_COUNTS):
            return value
        if strict:
            raise ValueError("People in shot must be 0, 1, 2, 3, 4, 5, 6+, or blank.")
        return ""
    if isinstance(value, str):
        value = value.strip()
        if len(value) <= 300 and not any(ord(char) < 32 or 127 <= ord(char) < 160
                                         or 0x2028 <= ord(char) <= 0x2029
                                         or 0xD800 <= ord(char) <= 0xDFFF for char in value):
            return value
    if strict:
        label = name.replace("_", " ").capitalize()
        raise ValueError(f"{label} must be single-line text of at most 300 characters.")
    return ""


def missing_camera_fields(payload, existing):
    """Enrich a duplicate import without overwriting any owner annotations."""
    if existing.get("metadata_edited_at"):
        return {}
    return {name: value for name in CAMERA_FIELDS
            if not normalize_camera_field(name, existing.get(name))
            and (value := normalize_camera_field(name, payload.get(name)))}
