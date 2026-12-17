"""Plan forward shifts of separator groups without mutating dialog rows."""


def shift_following_groups(rows, boundary, numbers, is_separator, moving_separator_ids=()):
    """Return number and boundary updates, or None if a locked channel blocks them.

    ``numbers`` contains the already-planned numbers for every channel, including
    those preceding these rows. Moved separators take their new position rather
    than retaining their old boundary.
    """
    following_ids = {id(row) for row in rows if not is_separator(row)}
    reserved = {number for key, number in numbers.items() if key not in following_ids}
    reserved.update(row["number"] for row in rows if not is_separator(row) and row["locked"])
    updates, boundaries = {}, {}
    previous_boundary = boundary
    number = (boundary // 10 + 1) * 10 + 1
    previous_separator = True
    for row in rows:
        if is_separator(row):
            minimum = (previous_boundary // 10 + 1) * 10 if previous_separator else number - 1
            previous_boundary = minimum if id(row) in moving_separator_ids else max(row.boundary, minimum)
            boundaries[id(row)] = previous_boundary
            number = (previous_boundary // 10 + 1) * 10 + 1
            previous_separator = True
        else:
            if row["locked"]:
                if row["number"] < number:
                    return None
                number = row["number"]
            else:
                while number in reserved:
                    number += 1
            updates[id(row)] = number
            number += 1
            previous_separator = False
    return updates, boundaries
