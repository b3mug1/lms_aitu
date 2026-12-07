from __future__ import annotations

import json

from app.lms.base import LMSSnapshot
from app.notifications.formatter import format_new_course_file


def diff_course_files(snapshot: LMSSnapshot, previous_json: str) -> tuple[str, list[str]]:
    """Remember seen module IDs, silently baselining each course on its first successful scan."""
    seen: dict[str, list[int]] = json.loads(previous_json)
    course_names = {course.id: course.name for course in snapshot.courses}
    messages: list[str] = []
    for course_id, files in snapshot.course_files.items():
        key = str(course_id)
        initialized = key in seen
        known_ids = set(seen.get(key, []))
        for item in files:
            if item.id in known_ids:
                continue
            known_ids.add(item.id)
            if initialized:
                course_name = course_names.get(course_id, str(course_id))
                messages.append(format_new_course_file(course_name, item))
        seen[key] = sorted(known_ids)
    return json.dumps(seen), messages
