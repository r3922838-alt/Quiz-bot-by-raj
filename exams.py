"""
Exam catalogue: exam -> levels -> subjects.

Subject lists are a starting point. Anything not listed can be typed as a custom subject
when generating quizzes, so you are never blocked by this file.
"""
from typing import Dict, List

CA_SUBJECTS_FOUNDATION = [
    "Principles & Practice of Accounting",
    "Business Laws & Ethics",
    "Business Correspondence & Reporting",
    "Business Mathematics, Logical Reasoning & Statistics",
    "Business Economics",
    "Business & Commercial Knowledge",
]
CA_SUBJECTS_INTER = [
    "Advanced Accounting",
    "Corporate & Other Laws",
    "Taxation",
    "Cost & Management Accounting",
    "Auditing & Ethics",
    "Financial Management & Strategic Management",
]
CA_SUBJECTS_FINAL = [
    "Financial Reporting",
    "Advanced Financial Management",
    "Advanced Auditing & Professional Ethics",
    "Corporate & Economic Laws",
    "Strategic Cost Management & Performance Evaluation",
    "Risk Management",
    "Strategic Financial Management",
    "International Taxation",
]
CS_SUBJECTS_FOUNDATION = [
    "Business Environment & Law",
    "Business Management, Ethics & Entrepreneurship",
    "Fundamentals of Economics & Management",
    "Fundamentals of Accounting & Auditing",
    "Logical Reasoning",
    "Business Communication",
]
UPSC_SUBJECTS_PRELIMS = [
    "History", "Geography", "Indian Polity & Governance", "Economy",
    "Environment & Ecology", "Science & Technology", "Current Affairs", "CSAT (Aptitude)",
]
SSC_SUBJECTS = [
    "General Intelligence & Reasoning", "General Awareness", "Quantitative Aptitude", "English Comprehension",
]
BANKING_SUBJECTS = [
    "English Language", "Quantitative Aptitude", "Reasoning Ability", "General / Banking Awareness",
    "Computer Aptitude",
]
JEE_SUBJECTS = ["Physics", "Chemistry", "Mathematics"]
NEET_SUBJECTS = ["Physics", "Chemistry", "Botany", "Zoology"]
CBSE_SUBJECTS = [
    "Accountancy", "Business Studies", "Economics", "Mathematics", "Physics", "Chemistry",
    "Biology", "English", "Hindi", "Social Science", "Computer Science",
]

# key -> display name, levels (label -> subjects), quiz category used when saving
EXAMS: Dict[str, Dict] = {
    "ca": {
        "name": "CA (ICAI)", "category": "Commerce",
        "levels": {
            "Foundation": CA_SUBJECTS_FOUNDATION,
            "Intermediate": CA_SUBJECTS_INTER,
            "Final": CA_SUBJECTS_FINAL,
        },
    },
    "cs": {
        "name": "CS (ICSI)", "category": "Commerce",
        "levels": {"Foundation": CS_SUBJECTS_FOUNDATION, "Executive": [], "Professional": []},
    },
    "cma": {
        "name": "CMA (ICMAI)", "category": "Commerce",
        "levels": {"Foundation": [], "Intermediate": [], "Final": []},
    },
    "upsc": {
        "name": "UPSC Civil Services", "category": "General",
        "levels": {"Prelims": UPSC_SUBJECTS_PRELIMS, "Mains": []},
    },
    "ssc": {
        "name": "SSC CGL", "category": "General",
        "levels": {"Tier 1": SSC_SUBJECTS, "Tier 2": []},
    },
    "banking": {
        "name": "Banking (IBPS / SBI PO)", "category": "General",
        "levels": {"Prelims": BANKING_SUBJECTS, "Mains": []},
    },
    "jee": {
        "name": "JEE (Main / Advanced)", "category": "Science",
        "levels": {"Main": JEE_SUBJECTS, "Advanced": JEE_SUBJECTS},
    },
    "neet": {
        "name": "NEET UG", "category": "Science",
        "levels": {"UG": NEET_SUBJECTS},
    },
    "cbse": {
        "name": "CBSE School", "category": "General",
        "levels": {"Class 10": CBSE_SUBJECTS, "Class 12": CBSE_SUBJECTS},
    },
}


def exam_keys() -> List[str]:
    return list(EXAMS.keys())


def levels(key: str) -> List[str]:
    return list(EXAMS[key]["levels"].keys())


def subjects(key: str, level: str) -> List[str]:
    return list(EXAMS[key]["levels"][level])


def label(key: str, level: str) -> str:
    """Pool name used for universal quizzes, e.g. 'CA (ICAI) · Foundation'."""
    return f"{EXAMS[key]['name']} · {level}"


def category_for(key: str) -> str:
    return EXAMS[key]["category"]
