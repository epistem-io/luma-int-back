# Rules for the map number of a session's step-1 settings (luma_general).
#
# Generate Map has one map per session and never sends a map number.
# Identify Change keeps two rows per session: map 1 (earlier period) and
# map 2 (later period).
#
# Kept free of Flask/SQLAlchemy imports so it can be unit-tested by path.

MAP_INDEXES = (1, 2)


def parse_map_index(raw):
    """Query value -> 1, 2, or None when the caller did not send one."""
    if raw is None or raw == '':
        return None
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        value = None
    if value not in MAP_INDEXES or str(raw).strip() != str(value):
        raise ValueError('invalid input: map index, choices (1, 2)')
    return value


def row_map_index(map_index):
    """The row a request addresses: no map number means map 1."""
    return map_index or 1


def save_mode(row_exists, map_index):
    """
    What saving step-1 settings does to the addressed row:
    'create' when it does not exist yet, 'update' when the caller sent a map
    number (Identify Change), 'keep' otherwise (Generate Map: unchanged,
    create-only behaviour).
    """
    if not row_exists:
        return 'create'
    if map_index is not None:
        return 'update'
    return 'keep'
