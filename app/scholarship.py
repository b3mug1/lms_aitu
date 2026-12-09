from __future__ import annotations

import math
from dataclasses import dataclass
from html import escape
from typing import Sequence

from app.core.user_preferences import normalize_language
from app.lms.base import GradeDTO
from app.storage.models import GradeModel


@dataclass(frozen=True)
class GradeScaleEntry:
    letter: str
    gpa: float
    min_total: float
    max_total: float


# Official AITU scale: Total -> letter grade / GPA (bounds inclusive).
GRADE_SCALE: tuple[GradeScaleEntry, ...] = (
    GradeScaleEntry("A", 4.0, 95, 100),
    GradeScaleEntry("A-", 3.67, 90, 94),
    GradeScaleEntry("B+", 3.33, 85, 89),
    GradeScaleEntry("B", 3.0, 80, 84),
    GradeScaleEntry("B-", 2.67, 75, 79),
    GradeScaleEntry("C+", 2.33, 70, 74),
    GradeScaleEntry("C", 2.0, 65, 69),
    GradeScaleEntry("C-", 1.67, 60, 64),
    GradeScaleEntry("D+", 1.33, 55, 59),
    GradeScaleEntry("D", 1.0, 50, 54),
    GradeScaleEntry("FX", 0.0, 30, 49),
    GradeScaleEntry("F", 0.0, 0, 29),
)


def total_to_letter_gpa(total: float) -> tuple[str, float]:
    """Map a Total score (0-100) to (letter grade, GPA) per the AITU scale.

    Scale bounds are integers while totals may be fractional (e.g. 79.4),
    so the first entry whose lower bound the total reaches wins.
    """
    for entry in GRADE_SCALE:
        if total >= entry.min_total:
            return entry.letter, entry.gpa
    return "F", 0.0


@dataclass(frozen=True)
class AdmissionStatus:
    admitted: bool
    register_term: float | None  # (midterm + endterm) / 2
    problems: list[str]  # e.g. "РК Midterm 22 < 25"


ADMISSION_RK_MIN = 25.0  # each register control must be >= 25
ADMISSION_TERM_MIN = 50.0  # Register Term average must be >= 50


def check_admission(midterm: float | None, endterm: float | None) -> AdmissionStatus:
    """Check exam admission per AITU rules: RK1 >= 25, RK2 >= 25, Term >= 50."""
    problems: list[str] = []
    values = [v for v in (midterm, endterm) if v is not None]
    register_term = (
        round(sum(values) / len(values), 2) if len(values) == 2 else None
    )
    if midterm is not None and midterm < ADMISSION_RK_MIN:
        problems.append(f"РК Midterm {_fmt_admission_val(midterm)} < 25")
    if endterm is not None and endterm < ADMISSION_RK_MIN:
        problems.append(f"РК Endterm {_fmt_admission_val(endterm)} < 25")
    if register_term is not None and register_term < ADMISSION_TERM_MIN:
        problems.append(f"Register Term {_fmt_admission_val(register_term)} < 50")
    return AdmissionStatus(
        admitted=not problems,
        register_term=register_term,
        problems=problems,
    )


def _fmt_admission_val(value: float) -> str:
    return f"{value:g}"


@dataclass(frozen=True)
class TargetThreshold:
    label: str
    target_score: float
    required_final: float
    effective_final: float  # at least 50 if target is achievable
    achievable: bool


@dataclass(frozen=True)
class ManualScholarshipResult:
    midterm: float
    endterm: float
    midterm_weighted: float
    endterm_weighted: float
    current_points: float  # sum of midterm*0.3 + endterm*0.3 (max 60)
    needed_for_70: float
    required_final_70: float
    effective_final_70: float  # max(50, required_final_70) if <= 100
    max_possible_total: float
    achievable_70: bool
    targets: list[TargetThreshold]


@dataclass(frozen=True)
class CourseScholarshipAnalysis:
    course_id: int
    course_name: str
    midterm: float | None
    endterm: float | None
    final_exam: float | None
    current_total: float | None
    has_full_term: bool
    result: ManualScholarshipResult | None
    status_text: str
    verdict: str = "pending"  # pending | summer | retake | no_scholarship | scholarship | high_scholarship


@dataclass(frozen=True)
class CourseRegisterSnapshot:
    midterm: float | None
    endterm: float | None
    final_exam: float | None
    course_total: float | None
    midterm_posted: bool
    endterm_posted: bool
    final_posted: bool


def classify_final_exam_outcome(score: float) -> str:
    """Classify final exam score according to AITU rules:
    0 - 24: летник (summer school / fail)
    25 - 49: пересдача файнала (retake)
    50 - 100: файнал сдан (passed)
    """
    if score < 24.999:
        return "летник"
    if score < 49.999:
        return "пересдача"
    return "сдан"


def effective_final_for_scholarship(required_final: float) -> float:
    """Return the practical minimum score needed on the final exam.

    Even if mathematically required_final < 50, a student must score at least 50
    on the final to pass without retake or летник.
    """
    return max(50.0, required_final)


def calculate_required_final(
    midterm: float, endterm: float, target: float = 70.0
) -> float:
    """Calculate the required final exam score (0-100) to reach target total grade.

    Formula: (midterm * 0.3) + (endterm * 0.3) + (final * 0.4) >= target
    final >= (target - (midterm * 0.3 + endterm * 0.3)) / 0.4
    """
    current_points = (midterm * 0.3) + (endterm * 0.3)
    needed = target - current_points
    return needed / 0.4


def analyze_scholarship(midterm: float, endterm: float) -> ManualScholarshipResult:
    """Analyze scholarship chances given Midterm and Endterm scores."""
    midterm_w = round(midterm * 0.3, 3)
    endterm_w = round(endterm * 0.3, 3)
    current_pts = round(midterm_w + endterm_w, 3)
    needed_70 = round(70.0 - current_pts, 3)
    req_final_70 = calculate_required_final(midterm, endterm, 70.0)
    max_total = round(current_pts + 40.0, 2)
    achievable_70 = req_final_70 <= 100.0
    effective_final_70 = (
        round(effective_final_for_scholarship(req_final_70), 2)
        if achievable_70
        else 100.0
    )

    target_defs = [
        ("Стипендия (C+)", 70.0),
        ("Оценка B", 80.0),
        ("Оценка B+", 85.0),
        ("Повышенная стипендия (A-)", 90.0),
    ]

    targets: list[TargetThreshold] = []
    for label, target_val in target_defs:
        req = calculate_required_final(midterm, endterm, target_val)
        eff = effective_final_for_scholarship(req) if req <= 100.0 else 100.0
        targets.append(
            TargetThreshold(
                label=label,
                target_score=target_val,
                required_final=round(req, 2),
                effective_final=round(eff, 2),
                achievable=req <= 100.0,
            )
        )

    return ManualScholarshipResult(
        midterm=round(midterm, 2),
        endterm=round(endterm, 2),
        midterm_weighted=round(midterm_w, 2),
        endterm_weighted=round(endterm_w, 2),
        current_points=round(current_pts, 2),
        needed_for_70=round(needed_70, 2),
        required_final_70=round(req_final_70, 2),
        effective_final_70=effective_final_70,
        max_possible_total=max_total,
        achievable_70=achievable_70,
        targets=targets,
    )


def extract_course_register_details(
    grades: Sequence[GradeDTO | GradeModel],
) -> CourseRegisterSnapshot:
    """Extract register scores plus explicit posted/graded status distinguishing real 0 from placeholders."""
    midterm: float | None = None
    endterm: float | None = None
    final_exam: float | None = None
    course_total: float | None = None
    mid_ts = False
    end_ts = False
    final_ts = False

    # Priority 1: Exact "Register" gradebook items
    for g in grades:
        name = g.item_name.lower().strip()
        val = float(g.grade_raw) if g.grade_raw is not None else None
        if val is None:
            continue
        has_ts = getattr(g, "graded_at", None) is not None
        if "register midterm" in name:
            midterm = val
            mid_ts = mid_ts or has_ts
        elif "register endterm" in name:
            endterm = val
            end_ts = end_ts or has_ts
        elif "register final" in name:
            final_exam = val
            final_ts = final_ts or has_ts
        elif "register(not to edit) total" in name or "register total" in name:
            course_total = val

    # Priority 2: Fallback to non-register items if missing or 0.0
    for g in grades:
        name = g.item_name.lower().strip()
        val = float(g.grade_raw) if g.grade_raw is not None else None
        if val is None or val == 0:
            continue
        if (midterm is None or midterm == 0.0) and "midterm" in name and "register" not in name:
            midterm = val
        if (endterm is None or endterm == 0.0) and "endterm" in name and "register" not in name:
            endterm = val
        if (final_exam is None or final_exam == 0.0) and "final" in name and "register" not in name:
            final_exam = val
        if (course_total is None or course_total == 0.0) and "total" in name and "register" not in name:
            course_total = val

    any_nonzero = any(v is not None and v > 0 for v in (midterm, endterm, final_exam, course_total))
    midterm_posted = midterm is not None and (midterm > 0 or mid_ts or (endterm is not None and endterm > 0))
    endterm_posted = endterm is not None and (endterm > 0 or end_ts or (final_exam is not None and final_exam > 0))
    # Final=0 is a Moodle pre-exam placeholder unless graded_at is set or final > 0.
    final_posted = final_exam is not None and (final_exam > 0 or final_ts)
    if midterm == 0.0 and endterm == 0.0 and not (mid_ts or end_ts) and not any_nonzero:
        midterm_posted = False
        endterm_posted = False

    return CourseRegisterSnapshot(
        midterm=midterm if midterm_posted else None,
        endterm=endterm if endterm_posted else None,
        final_exam=final_exam if final_posted else None,
        course_total=course_total,
        midterm_posted=midterm_posted,
        endterm_posted=endterm_posted,
        final_posted=final_posted,
    )


def extract_course_registers(
    grades: Sequence[GradeDTO | GradeModel],
) -> tuple[float | None, float | None, float | None, float | None]:
    """Extract (midterm, endterm, final_exam, course_total) from Moodle grades."""
    snap = extract_course_register_details(grades)
    return snap.midterm, snap.endterm, snap.final_exam, snap.course_total


def analyze_course_scholarship(
    course_id: int,
    course_name: str,
    grades: Sequence[GradeDTO | GradeModel],
    lang: str = "ru",
) -> CourseScholarshipAnalysis:
    """Analyze scholarship requirement and summer-retake/admission gates for a single course."""
    norm = normalize_language(lang)
    snap = extract_course_register_details(grades)
    midterm = snap.midterm
    endterm = snap.endterm
    final_exam = snap.final_exam
    total = snap.course_total

    # 1. Check RK1/RK2 admission gate FIRST whenever at least one RK is posted
    if snap.midterm_posted or snap.endterm_posted:
        admission = check_admission(
            midterm if snap.midterm_posted else None,
            endterm if snap.endterm_posted else None,
        )
        if not admission.admitted:
            prefix = {
                "kk": "<b>Емтиханға рұқсат жоқ — жазғы семестр</b> · ",
                "ru": "<b>Не допущен к экзамену — летник</b> · ",
                "en": "<b>Not admitted to exam — summer retake</b> · ",
            }[norm]
            return CourseScholarshipAnalysis(
                course_id=course_id,
                course_name=course_name,
                midterm=midterm,
                endterm=endterm,
                final_exam=final_exam,
                current_total=total,
                has_full_term=True,
                result=None,
                status_text=prefix + escape("; ".join(admission.problems)),
                verdict="summer",
            )

    # 2. Course has a graded final exam
    if snap.final_posted and final_exam is not None:
        effective_total = (
            total
            if total is not None and (total > 0 or final_exam == 0.0)
            else round(
                (midterm or 0.0) * 0.3 + (endterm or 0.0) * 0.3 + final_exam * 0.4,
                2,
            )
        )
        outcome = classify_final_exam_outcome(final_exam)
        if outcome == "летник":
            status = {
                "kk": f"<b>Жазғы семестр</b> · финал {final_exam:.1f} · қорытынды {effective_total:.1f}",
                "ru": f"<b>Летник</b> · финал {final_exam:.1f} · итог {effective_total:.1f}",
                "en": f"<b>Summer retake</b> · final {final_exam:.1f} · total {effective_total:.1f}",
            }[norm]
            verdict = "summer"
        elif outcome == "пересдача":
            status = {
                "kk": f"<b>Қайта тапсыру (FX)</b> · финал {final_exam:.1f} · қорытынды {effective_total:.1f}",
                "ru": f"<b>Пересдача (FX)</b> · финал {final_exam:.1f} · итог {effective_total:.1f}",
                "en": f"<b>Retake (FX)</b> · final {final_exam:.1f} · total {effective_total:.1f}",
            }[norm]
            verdict = "retake"
        elif effective_total < 50.0:
            status = {
                "kk": f"<b>Жазғы семестр (қорытынды &lt; 50)</b> · қорытынды {effective_total:.2f} · финал {final_exam:.2f}",
                "ru": f"<b>Летник (итог &lt; 50)</b> · итог {effective_total:.2f} · финал {final_exam:.2f}",
                "en": f"<b>Summer retake (total &lt; 50)</b> · total {effective_total:.2f} · final {final_exam:.2f}",
            }[norm]
            verdict = "summer"
        elif effective_total >= 90.0:
            status = {
                "kk": f"<b>Жоғары шәкіртақы (90+)</b> · қорытынды {effective_total:.2f} · финал {final_exam:.2f}",
                "ru": f"<b>Повышенная стипендия (90+)</b> · итог {effective_total:.2f} · финал {final_exam:.2f}",
                "en": f"<b>Enhanced scholarship (90+)</b> · total {effective_total:.2f} · final {final_exam:.2f}",
            }[norm]
            verdict = "high_scholarship"
        elif effective_total >= 70.0:
            status = {
                "kk": f"<b>Стипендия сақталды (70+)</b> · қорытынды {effective_total:.2f} · финал {final_exam:.2f}",
                "ru": f"<b>Стипендия сохранена (70+)</b> · итог {effective_total:.2f} · финал {final_exam:.2f}",
                "en": f"<b>Scholarship kept (70+)</b> · total {effective_total:.2f} · final {final_exam:.2f}",
            }[norm]
            verdict = "scholarship"
        else:
            status = {
                "kk": f"<b>Тапсырылды, шәкіртақысыз (қорытынды &lt; 70)</b> · қорытынды {effective_total:.2f} · финал {final_exam:.2f}",
                "ru": f"<b>Сдан, без стипендии (итог &lt; 70)</b> · итог {effective_total:.2f} · финал {final_exam:.2f}",
                "en": f"<b>Passed, no scholarship (total &lt; 70)</b> · total {effective_total:.2f} · final {final_exam:.2f}",
            }[norm]
            verdict = "no_scholarship"

        return CourseScholarshipAnalysis(
            course_id=course_id,
            course_name=course_name,
            midterm=midterm,
            endterm=endterm,
            final_exam=final_exam,
            current_total=effective_total,
            has_full_term=True,
            result=(
                analyze_scholarship(midterm, endterm)
                if snap.midterm_posted and snap.endterm_posted and midterm is not None and endterm is not None
                else None
            ),
            status_text=status,
            verdict=verdict,
        )

    # 3. Both RK posted and admitted, awaiting final exam
    if snap.midterm_posted and snap.endterm_posted and midterm is not None and endterm is not None:
        result = analyze_scholarship(midterm, endterm)
        req = result.required_final_70
        if req <= 50.0:
            status = {
                "kk": f"<b>Финалда кемінде 50 қажет</b> (есеп: {req:.1f})",
                "ru": f"<b>На финале нужно от 50</b> (расчёт: {req:.1f})",
                "en": f"<b>Need at least 50 on final</b> (exact: {req:.1f})",
            }[norm]
        elif req <= 100.0:
            status = {
                "kk": f"<b>Финалда кемінде {math.ceil(req)} қажет</b> (есеп: {req:.2f})",
                "ru": f"<b>На финале нужно от {math.ceil(req)}</b> (расчёт: {req:.2f})",
                "en": f"<b>Need at least {math.ceil(req)} on final</b> (exact: {req:.2f})",
            }[norm]
        else:
            status = {
                "kk": "<b>Шәкіртақыға жету мүмкін емес</b> · өту үшін финалдан кемінде 50 қажет",
                "ru": "<b>Стипендия недостижима</b> · для сдачи финала нужно от 50",
                "en": "<b>Scholarship unreachable</b> · need at least 50 on final to pass",
            }[norm]

        return CourseScholarshipAnalysis(
            course_id=course_id,
            course_name=course_name,
            midterm=midterm,
            endterm=endterm,
            final_exam=None,
            current_total=total,
            has_full_term=True,
            result=result,
            status_text=status,
            verdict="no_scholarship" if req > 100.0 else "pending",
        )

    if snap.midterm_posted:
        status = {
            "kk": "<i>Endterm күтілуде</i>",
            "ru": "<i>Ожидается Endterm</i>",
            "en": "<i>Waiting for Endterm</i>",
        }[norm]
        return CourseScholarshipAnalysis(
            course_id=course_id,
            course_name=course_name,
            midterm=midterm,
            endterm=None,
            final_exam=None,
            current_total=total,
            has_full_term=False,
            result=None,
            status_text=status,
            verdict="pending",
        )

    return CourseScholarshipAnalysis(
        course_id=course_id,
        course_name=course_name,
        midterm=None,
        endterm=None,
        final_exam=None,
        current_total=total,
        has_full_term=False,
        result=None,
        status_text={
            "kk": "<i>Баллдар әлі қойылмаған</i>",
            "ru": "<i>Баллы ещё не выставлены</i>",
            "en": "<i>No scores posted yet</i>",
        }[norm],
        verdict="pending",
    )


def format_manual_scholarship(res: ManualScholarshipResult, lang: str = "ru") -> str:
    """Format manual 2-score forecast including admission gate, 70+ scholarship, and 90+ enhanced tier."""
    norm = normalize_language(lang)
    admission = check_admission(res.midterm, res.endterm)
    required = res.required_final_70
    req_90 = calculate_required_final(res.midterm, res.endterm, 90.0)
    eff_90 = effective_final_for_scholarship(req_90)
    pass_final = effective_final_for_scholarship(calculate_required_final(res.midterm, res.endterm, 50.0))

    if not admission.admitted:
        problems_str = escape("; ".join(admission.problems))
        if norm == "kk":
            return "\n".join([
                "<b>Шәкіртақы · қолмен есептеу</b>",
                f"<b>Мәртебесі: Емтиханға жіберілмейді (жазғы семестр)</b> · {problems_str}.",
                "",
                "<b>Енгізілген баллдар</b>",
                f"Midterm: {res.midterm:.1f} · Endterm: {res.endterm:.1f} · Орташа: {(res.midterm + res.endterm) / 2:.2f}",
                "",
                "Рұқсат шарттары: РК1 ≥ 25, РК2 ≥ 25, (РК1 + РК2)/2 ≥ 50.",
                "Финал: 50–100 — тапсырылды · 25–49 — қайта тапсыру · 0–24 — жазғы семестр.",
            ])
        if norm == "en":
            return "\n".join([
                "<b>Scholarship · manual calculation</b>",
                f"<b>Status: Not admitted to exam (summer retake)</b> · {problems_str}.",
                "",
                "<b>Your scores</b>",
                f"Midterm: {res.midterm:.1f} · Endterm: {res.endterm:.1f} · Term avg: {(res.midterm + res.endterm) / 2:.2f}",
                "",
                "Admission rule: RK1 >= 25, RK2 >= 25, Term average >= 50.",
                "Final: 50–100 — pass · 25–49 — retake · 0–24 — summer retake.",
            ])
        return "\n".join([
            "<b>Стипендия · ручной расчёт</b>",
            f"<b>Статус: Не допущен к финальному экзамену — летник</b> ({problems_str}).",
            "",
            "<b>Ваши баллы</b>",
            f"Midterm: {res.midterm:.1f} · Endterm: {res.endterm:.1f} · Среднее (Term): {(res.midterm + res.endterm) / 2:.2f}",
            "",
            "Допуск к финалу: РК1 ≥ 25, РК2 ≥ 25 и среднее (РК1 + РК2)/2 ≥ 50.",
            "Финал: 50–100 — сдан · 25–49 — пересдача · 0–24 — летник.",
        ])

    if norm == "kk":
        lines = ["<b>Шәкіртақы · қолмен есептеу</b>"]
        if required <= 50:
            lines.append("<b>Мақсат (70+): финалда кемінде 50 балл.</b>")
            lines.append("Бұл финалды тапсыруға және қорытынды 70 балл алуға жеткілікті.")
        elif required <= 100:
            lines.append(f"<b>Мақсат (70+): финалда кемінде {math.ceil(required)} балл.</b>")
            lines.append(f"Дәл есептік минимум: {required:.2f}.")
        else:
            lines.append("<b>Қорытынды 70 баллға жету мүмкін емес.</b>")
            lines.append(f"Финалдан 100 алсаңыз да қорытынды {res.max_possible_total:.2f} болады.")
        if req_90 <= 100:
            lines.append(f"<b>Жоғары шәкіртақы (90+, A-):</b> финалда кемінде <b>{math.ceil(eff_90)}</b> (есеп: {req_90:.2f}).")
        else:
            lines.append("<b>Жоғары шәкіртақы (90+):</b> қолжетімсіз.")
        lines.extend([
            f"<b>Өту шегі (50+):</b> финалда кемінде <b>{math.ceil(pass_final)}</b>.",
            "",
            "<b>Сіздің баллдарыңыз</b>",
            f"Midterm: {res.midterm:.1f} × 30% = {res.midterm_weighted:.2f}",
            f"Endterm: {res.endterm:.1f} × 30% = {res.endterm_weighted:.2f}",
            f"Финалға дейін: <b>{res.current_points:.2f} / 60</b>",
            "",
            "Финал: 50–100 — тапсырылды · 25–49 — қайта тапсыру · 0–24 — жазғы семестр.",
            "Қорытынды = Midterm × 30% + Endterm × 30% + Final × 40%.",
        ])
        return "\n".join(lines)

    if norm == "en":
        lines = ["<b>Scholarship · manual calculation</b>"]
        if required <= 50:
            lines.append("<b>Target (70+): at least 50 on the final.</b>")
            lines.append("This is enough both to pass the final and reach 70 total.")
        elif required <= 100:
            lines.append(f"<b>Target (70+): at least {math.ceil(required)} on the final.</b>")
            lines.append(f"Exact calculated minimum: {required:.2f}.")
        else:
            lines.append("<b>Total 70 is unreachable.</b>")
            lines.append(f"Even with 100 on the final, the total would be {res.max_possible_total:.2f}.")
        if req_90 <= 100:
            lines.append(f"<b>Enhanced scholarship (90+, A-):</b> at least <b>{math.ceil(eff_90)}</b> (exact: {req_90:.2f}).")
        else:
            lines.append("<b>Enhanced scholarship (90+):</b> unreachable.")
        lines.extend([
            f"<b>Pass threshold (50+):</b> at least <b>{math.ceil(pass_final)}</b> on final.",
            "",
            "<b>Your scores</b>",
            f"Midterm: {res.midterm:.1f} × 30% = {res.midterm_weighted:.2f}",
            f"Endterm: {res.endterm:.1f} × 30% = {res.endterm_weighted:.2f}",
            f"Before final: <b>{res.current_points:.2f} / 60</b>",
            "",
            "Final: 50–100 — pass · 25–49 — retake · 0–24 — summer retake.",
            "Total = Midterm × 30% + Endterm × 30% + Final × 40%.",
        ])
        return "\n".join(lines)

    lines = ["<b>Стипендия · ручной расчёт</b>"]
    if required <= 50:
        lines.append("<b>Цель (70+): от 50 баллов на финале.</b>")
        lines.append("Этого достаточно для сдачи финала и итоговых 70.")
    elif required <= 100:
        lines.append(f"<b>Цель (70+): от {math.ceil(required)} баллов на финале.</b>")
        lines.append(f"Точный расчётный минимум: {required:.2f}.")
    else:
        lines.append("<b>Итог 70 недостижим.</b>")
        lines.append(f"Даже при 100 за финал итог составит {res.max_possible_total:.2f}.")
    if req_90 <= 100:
        lines.append(f"<b>Повышенная стипендия (90+, A-):</b> от <b>{math.ceil(eff_90)}</b> на финале (расчёт: {req_90:.2f}).")
    else:
        lines.append("<b>Повышенная стипендия (90+):</b> недостижима.")
    lines.extend([
        f"<b>Сдача предмета без летника (50+):</b> от <b>{math.ceil(pass_final)}</b> на финале.",
        "",
        "<b>Ваши баллы</b>",
        f"Midterm: {res.midterm:.1f} × 30% = {res.midterm_weighted:.2f}",
        f"Endterm: {res.endterm:.1f} × 30% = {res.endterm_weighted:.2f}",
        f"До финала: <b>{res.current_points:.2f} / 60</b>",
        "",
        "Финал: 50–100 — сдан · 25–49 — пересдача · 0–24 — летник.",
        "Итог = Midterm × 30% + Endterm × 30% + Final × 40%.",
    ])
    return "\n".join(lines)


def format_manual_full_grade(
    midterm: float, endterm: float, final_exam: float, lang: str = "ru"
) -> str:
    """Evaluate complete 3-score result (Midterm, Endterm, Final) against AITU scholarship & summer rules."""
    norm = normalize_language(lang)
    admission = check_admission(midterm, endterm)
    total = round(midterm * 0.3 + endterm * 0.3 + final_exam * 0.4, 2)
    letter, gpa = total_to_letter_gpa(total)
    final_outcome = classify_final_exam_outcome(final_exam)

    if not admission.admitted:
        reason = escape("; ".join(admission.problems))
        status_map = {
            "kk": f"Жазғы семестр — емтиханға рұқсат жоқ ({reason})",
            "ru": f"Летник — не допущен к финальному экзамену ({reason})",
            "en": f"Summer retake — not admitted to final ({reason})",
        }
    elif final_outcome == "летник":
        status_map = {
            "kk": "Жазғы семестр (финал 25-тен төмен)",
            "ru": "Летник (финал ниже 25)",
            "en": "Summer retake (final below 25)",
        }
    elif final_outcome == "пересдача":
        status_map = {
            "kk": "Финалды қайта тапсыру (FX, 25–49)",
            "ru": "Пересдача финала (FX, 25–49)",
            "en": "Final exam retake (FX, 25–49)",
        }
    elif total < 50.0:
        status_map = {
            "kk": "Жазғы семестр (қорытынды 50-ден төмен)",
            "ru": "Летник (итоговый балл ниже 50)",
            "en": "Summer retake (total below 50)",
        }
    elif total < 70.0:
        status_map = {
            "kk": "Пән тапсырылды, шәкіртақы сақталмады (қорытынды 70-тен төмен)",
            "ru": "Предмет сдан, стипендия потеряна (итог ниже 70)",
            "en": "Passed, scholarship lost (total below 70)",
        }
    elif total < 90.0:
        status_map = {
            "kk": "Шәкіртақы сақталды (70–89.99)",
            "ru": "Стипендия сохранена (70–89.99)",
            "en": "Scholarship kept (70–89.99)",
        }
    else:
        status_map = {
            "kk": "Жоғары шәкіртақы (90+)",
            "ru": "Повышенная стипендия (90+)",
            "en": "Enhanced scholarship (90+)",
        }

    status_text = status_map[norm]
    if norm == "kk":
        return "\n".join([
            "<b>Қорытынды баға мен шәкіртақы есебі</b>",
            "",
            f"<b>Мәртебесі:</b> {status_text}",
            f"<b>Қорытынды балл:</b> {total:.2f} → <b>{letter}</b> (GPA {gpa:g})",
            "",
            f"Midterm: {midterm:g} × 30% = {midterm * 0.3:.2f}",
            f"Endterm: {endterm:g} × 30% = {endterm * 0.3:.2f}",
            f"Final: {final_exam:g} × 40% = {final_exam * 0.4:.2f}",
        ])
    if norm == "en":
        return "\n".join([
            "<b>Final grade and scholarship result</b>",
            "",
            f"<b>Status:</b> {status_text}",
            f"<b>Total score:</b> {total:.2f} → <b>{letter}</b> (GPA {gpa:g})",
            "",
            f"Midterm: {midterm:g} × 30% = {midterm * 0.3:.2f}",
            f"Endterm: {endterm:g} × 30% = {endterm * 0.3:.2f}",
            f"Final: {final_exam:g} × 40% = {final_exam * 0.4:.2f}",
        ])
    return "\n".join([
        "<b>Итоговая оценка и статус стипендии</b>",
        "",
        f"<b>Статус:</b> {status_text}",
        f"<b>Итоговый балл:</b> {total:.2f} → <b>{letter}</b> (GPA {gpa:g})",
        "",
        f"Midterm: {midterm:g} × 30% = {midterm * 0.3:.2f}",
        f"Endterm: {endterm:g} × 30% = {endterm * 0.3:.2f}",
        f"Final: {final_exam:g} × 40% = {final_exam * 0.4:.2f}",
    ])


def _overall_semester_verdict(
    analyses: list[CourseScholarshipAnalysis], norm: str
) -> str:
    verdicts = {a.verdict for a in analyses}
    if "summer" in verdicts:
        return {
            "kk": "<b>Жалпы нәтиже:</b> Жазғы семестрге қалатын пән бар (шәкіртақы сақталмайды).",
            "ru": "<b>Общий вердикт:</b> Есть предмет с летником (стипендия не сохраняется).",
            "en": "<b>Overall verdict:</b> Summer retake triggered (scholarship lost).",
        }[norm]
    if "retake" in verdicts:
        return {
            "kk": "<b>Жалпы нәтиже:</b> Финалды қайта тапсыру (FX) бар.",
            "ru": "<b>Общий вердикт:</b> Есть предмет на пересдачу финала (FX).",
            "en": "<b>Overall verdict:</b> Final retake (FX) pending.",
        }[norm]
    if "no_scholarship" in verdicts:
        return {
            "kk": "<b>Жалпы нәтиже:</b> 70-тен төмен пән бар — шәкіртақы сақталмайды.",
            "ru": "<b>Общий вердикт:</b> Есть предмет ниже 70 — стипендия не сохраняется.",
            "en": "<b>Overall verdict:</b> At least one course is below 70 — scholarship not kept.",
        }[norm]
    if analyses and all(a.verdict == "high_scholarship" for a in analyses):
        return {
            "kk": "<b>Жалпы нәтиже:</b> Жоғары шәкіртақы (барлық пәндер 90+).",
            "ru": "<b>Общий вердикт:</b> Повышенная стипендия (все предметы от 90).",
            "en": "<b>Overall verdict:</b> Enhanced scholarship (all courses 90+).",
        }[norm]
    if analyses and all(a.verdict in ("scholarship", "high_scholarship") for a in analyses):
        return {
            "kk": "<b>Жалпы нәтиже:</b> Шәкіртақы сақталады (барлық пәндер 70+).",
            "ru": "<b>Общий вердикт:</b> Стипендия сохраняется (все предметы от 70).",
            "en": "<b>Overall verdict:</b> Scholarship kept (all courses 70+).",
        }[norm]
    return {
        "kk": "<b>Жалпы нәтиже:</b> Барлық пәндер бойынша қорытынды баллдар күтілуде.",
        "ru": "<b>Общий вердикт:</b> Итоговые оценки по части предметов ещё ожидаются.",
        "en": "<b>Overall verdict:</b> Final grades are still pending for some courses.",
    }[norm]


def format_courses_scholarship_summary(
    analyses: list[CourseScholarshipAnalysis],
    lang: str = "ru",
) -> str:
    """Format full summary of scholarship chances across all enrolled courses."""
    norm = normalize_language(lang)
    if not analyses:
        return {
            "kk": (
                "<b>Пәндер бойынша шәкіртақы</b>\n\n"
                "Есептеу үшін бағалары бар курстар әзірге жоқ. Moodle-ді тексеріңіз немесе баллдарды қолмен енгізіңіз:\n"
                "<code>/scholarship [midterm] [endterm]</code>"
            ),
            "ru": (
                "<b>Стипендия по предметам</b>\n\n"
                "Пока нет курсов с оценками для расчёта. Проверьте Moodle или введите баллы вручную:\n"
                "<code>/scholarship [midterm] [endterm]</code>"
            ),
            "en": (
                "<b>Scholarship by course</b>\n\n"
                "No courses with scores yet. Check Moodle or enter scores manually:\n"
                "<code>/scholarship [midterm] [endterm]</code>"
            ),
        }[norm]

    labels = {
        "kk": (
            "<b>Пәндер бойынша шәкіртақы</b>",
            "Шәкіртақы үшін әр пәннен қорытынды балл кемінде <b>70</b> (жоғары шәкіртақы — <b>90</b>) болуы керек.",
            "Қорытынды = Midterm × 30% + Endterm × 30% + Final × 40%.",
            "\n<b>Емтиханға жіберілмеген</b>",
            "\n<b>Финал алдындағы есеп</b>",
            "Финалға дейін жиналды: <b>{pts:.1f} / 60</b>",
            "Финал: <b>кемінде 50</b> — бұл өту минимумы және қорытынды 70 үшін жеткілікті.",
            "Қорытынды 70 алу үшін финалдан <b>кемінде {req}</b> жинау керек. Есептік минимум: {exact:.2f}.",
            "Шәкіртақыға жету мүмкін емес: финалдан 100 алсаңыз да қорытынды <b>{max_t:.1f}</b> болады. Пәнді тапсыру үшін финалдан кемінде 50 қажет.",
            "\n<b>Финал бағасы қойылған</b>",
            "\n<b>Бағалар күтілуде</b>",
            "\n<b>Финал шегі:</b> 50–100 — тапсырылды · 25–49 — қайта тапсыру · 0–24 — жазғы семестр.",
            "Қолмен есептеу: <code>/scholarship 75 80</code> немесе <code>/scholarship 75 80 85</code>.",
            "Шәкіртақы <b>әр</b> пәннен қорытынды балл 70-тен кем болмаса сақталады.",
            "Жоғары шәкіртақы (90+) үшін: финалда <b>кемінде {req90}</b>.",
        ),
        "ru": (
            "<b>Стипендия по предметам</b>",
            "Для сохранения стипендии итоговый балл по каждому предмету должен быть не ниже <b>70</b> (повышенная — от <b>90</b>).",
            "<b>Формула расчёта:</b> Итог = Midterm × 30% + Endterm × 30% + Final × 40%.",
            "\n<b>Не допущены к экзамену</b>",
            "\n<b>Расчёт перед финальным экзаменом</b>",
            "Набрано до финала: <b>{pts:.1f} / 60</b>",
            "Финал: <b>не ниже 50</b> — минимальный проходной порог, достаточный для итогового балла 70.",
            "Для получения итогового балла 70 необходимо набрать на финале <b>не менее {req}</b>. Расчётный минимум: {exact:.2f}.",
            "Стипендия недостижима: даже при 100 баллах за финал итог составит <b>{max_t:.1f}</b>. Для сдачи дисциплины требуется не ниже 50.",
            "\n<b>Финальный экзамен выставлен</b>",
            "\n<b>Ожидаются оценки</b>",
            "\n<b>Пороги финального экзамена:</b> 50–100 — сдан · 25–49 — пересдача · 0–24 — летник.",
            "Ручной расчёт: <code>/scholarship 75 80</code> или <code>/scholarship 75 80 85</code>.",
            "Стипендия сохраняется при итоговом балле не ниже 70 по <b>каждой</b> дисциплине.",
            "Для повышенной стипендии (90+): на финале <b>не менее {req90}</b>.",
        ),
        "en": (
            "<b>Scholarship by course</b>",
            "To keep the scholarship, every course total must be at least <b>70</b> (enhanced — <b>90+</b>).",
            "Total = Midterm × 30% + Endterm × 30% + Final × 40%.",
            "\n<b>Not admitted to exam</b>",
            "\n<b>Pre-final calculation</b>",
            "Earned before final: <b>{pts:.1f} / 60</b>",
            "Final: <b>at least 50</b> — passing minimum and sufficient for 70 total.",
            "To reach 70 total, you need <b>at least {req}</b> on the final. Exact minimum: {exact:.2f}.",
            "Scholarship unreachable: even with 100 on the final, total is <b>{max_t:.1f}</b>. You still need at least 50 to pass.",
            "\n<b>Final already graded</b>",
            "\n<b>Awaiting scores</b>",
            "\n<b>Final thresholds:</b> 50–100 — pass · 25–49 — retake · 0–24 — summer retake.",
            "Manual calculation: <code>/scholarship 75 80</code> or <code>/scholarship 75 80 85</code>.",
            "Scholarship requires total >= 70 in <b>every</b> course.",
            "For enhanced scholarship (90+): <b>at least {req90}</b> on final.",
        ),
    }[norm]

    lines = [labels[0], labels[1], labels[2], _overall_semester_verdict(analyses, norm)]

    completed_courses = [a for a in analyses if a.final_exam is not None]
    blocked_courses = [
        a for a in analyses
        if a.has_full_term and a.result is None and a not in completed_courses
    ]
    calculated_courses = [
        a for a in analyses
        if a.has_full_term and a.result is not None and a not in completed_courses
    ]
    in_progress = [
        a for a in analyses
        if not a.has_full_term and a not in completed_courses and a not in blocked_courses
    ]

    if blocked_courses:
        lines.append(labels[3])
        for a in blocked_courses:
            c_name = escape(a.course_name.split("|")[0].strip())
            lines.append(f"• <b>{c_name}</b> — {a.status_text}")

    if calculated_courses:
        lines.append(labels[4])
        for idx, a in enumerate(calculated_courses, start=1):
            res = a.result
            assert res is not None
            c_name = escape(a.course_name.split("|")[0].strip())
            lines.append(f"\n<b>{idx}. {c_name}</b>")
            lines.append(
                f"Midterm <b>{a.midterm:.1f}</b> · Endterm <b>{a.endterm:.1f}</b>"
            )
            lines.append(labels[5].format(pts=res.current_points))
            req = res.required_final_70
            if req <= 50.0:
                lines.append(labels[6])
            elif req <= 100.0:
                lines.append(labels[7].format(req=math.ceil(req), exact=req))
            else:
                lines.append(labels[8].format(max_t=res.max_possible_total))
            req_90 = calculate_required_final(res.midterm, res.endterm, 90.0)
            if req_90 <= 100.0:
                eff_90 = effective_final_for_scholarship(req_90)
                lines.append(labels[14].format(req90=math.ceil(eff_90)))

    if completed_courses:
        lines.append(labels[9])
        for a in completed_courses:
            c_name = escape(a.course_name.split("|")[0].strip())
            lines.append(f"• <b>{c_name}</b> — {a.status_text}")

    if in_progress:
        lines.append(labels[10])
        for a in in_progress:
            c_name = escape(a.course_name.split("|")[0].strip())
            if a.midterm is not None:
                lines.append(
                    f"• <b>{c_name}</b> — Midterm <b>{a.midterm:.1f}</b>; {a.status_text}"
                )
            else:
                lines.append(f"• <b>{c_name}</b>: {a.status_text}")

    lines.extend([labels[11], labels[12], labels[13]])
    return "\n".join(lines)
