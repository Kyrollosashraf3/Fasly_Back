def build_teachers_export(assignments: list, class_label_fn) -> bytes:
    rows = []
    for a in assignments:
        p = a.person
        rows.append(
            {
                "teacher_name": p.full_name,
                "phone": p.phone,
                "phone_2": p.phone_2,
                "zone": p.zone,
                "address": p.address,
                "latitude": p.latitude,
                "longitude": p.longitude,
                "father_name": (
                    p.father_name.value
                    if hasattr(p.father_name, "value")
                    else p.father_name
                ),
                "skills": _skills_cell(p.skills),
                "class_name": class_label_fn(a.class_id),
                "last_visit_date": None,
                "note": p.note,
            }
        )
    return _workbook(TEACHER_HEADERS, rows, "الخدام")

def _skills_cell(skills) -> str:
    """A skills column on its way to Excel: enum list -> 'رسم, تمثيل'."""
    if not skills:
        return ""
    return ", ".join(s.value if isinstance(s, SkillEnum) else str(s) for s in skills)


