import json
import os

from helpers import verify_text, write_file
from db import db

SCHEMA_VERSION = 1

REQUIRED_COURSE_FIELDS = {
    "id",
    "name",
    "summary_md",
    "summary_html",
    "description_md",
    "description_html",
    "public",
}

REQUIRED_MODULE_FIELDS = {"id", "title", "order", "lessons"}
REQUIRED_LESSON_FIELDS = {
    "id",
    "title",
    "order",
    "summary_md",
    "content_md",
    "resources",
    "problem_sets",
}
REQUIRED_RESOURCE_FIELDS = {"title", "type"}
REQUIRED_PROBLEM_SET_FIELDS = {"id", "title", "problems"}
REQUIRED_PROBLEM_FIELDS = {"id", "title", "prompt_md", "solution_md", "difficulty"}


class CurriculumValidationError(ValueError):
    pass


def load_curriculum_payload(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and "courses" in payload:
        return payload["courses"]
    return [payload]


def _require_fields(obj, fields, label):
    missing = fields.difference(obj.keys())
    if missing:
        raise CurriculumValidationError(
            f"Missing {label} fields: {', '.join(sorted(missing))}"
        )


def validate_course_package(package):
    if not isinstance(package, dict):
        raise CurriculumValidationError("Course package must be an object")
    if package.get("schema_version") != SCHEMA_VERSION:
        raise CurriculumValidationError("Unsupported schema_version")
    course = package.get("course")
    if not isinstance(course, dict):
        raise CurriculumValidationError("course must be an object")
    _require_fields(course, REQUIRED_COURSE_FIELDS, "course")

    course_id = course["id"]
    if not verify_text(course_id):
        raise CurriculumValidationError("course.id must be alphanumeric/underscore/dash")

    modules = package.get("modules")
    if not isinstance(modules, list) or not modules:
        raise CurriculumValidationError("modules must be a non-empty list")

    for module in modules:
        if not isinstance(module, dict):
            raise CurriculumValidationError("module must be an object")
        _require_fields(module, REQUIRED_MODULE_FIELDS, "module")
        if not verify_text(module["id"]):
            raise CurriculumValidationError("module.id must be alphanumeric/underscore/dash")
        lessons = module["lessons"]
        if not isinstance(lessons, list) or not lessons:
            raise CurriculumValidationError("module.lessons must be a non-empty list")
        for lesson in lessons:
            if not isinstance(lesson, dict):
                raise CurriculumValidationError("lesson must be an object")
            _require_fields(lesson, REQUIRED_LESSON_FIELDS, "lesson")
            if not verify_text(lesson["id"]):
                raise CurriculumValidationError(
                    "lesson.id must be alphanumeric/underscore/dash"
                )
            resources = lesson["resources"]
            if not isinstance(resources, list) or not resources:
                raise CurriculumValidationError("lesson.resources must be a non-empty list")
            for resource in resources:
                if not isinstance(resource, dict):
                    raise CurriculumValidationError("resource must be an object")
                _require_fields(resource, REQUIRED_RESOURCE_FIELDS, "resource")
            problem_sets = lesson["problem_sets"]
            if not isinstance(problem_sets, list) or not problem_sets:
                raise CurriculumValidationError("lesson.problem_sets must be a non-empty list")
            for problem_set in problem_sets:
                if not isinstance(problem_set, dict):
                    raise CurriculumValidationError("problem_set must be an object")
                _require_fields(problem_set, REQUIRED_PROBLEM_SET_FIELDS, "problem_set")
                problems = problem_set["problems"]
                if not isinstance(problems, list) or not problems:
                    raise CurriculumValidationError("problem_set.problems must be a non-empty list")
                for problem in problems:
                    if not isinstance(problem, dict):
                        raise CurriculumValidationError("problem must be an object")
                    _require_fields(problem, REQUIRED_PROBLEM_FIELDS, "problem")
    return package


def persist_course_package(package, base_dir="metadata/courses", overwrite=False):
    course = package["course"]
    course_id = course["id"]

    existing = db.execute("SELECT id FROM courses WHERE id=:course_id", course_id=course_id)
    if existing and not overwrite:
        raise CurriculumValidationError("Course already exists; enable overwrite to replace")

    if existing:
        db.execute(
            "UPDATE courses SET name=:name, public=:public WHERE id=:course_id",
            course_id=course_id,
            name=course["name"],
            public=bool(course["public"]),
        )
    else:
        db.execute(
            "INSERT INTO courses (id, name, public, date_created) VALUES (?, ?, ?, datetime('now'))",
            course_id,
            course["name"],
            bool(course["public"]),
        )

    course_dir = os.path.join(base_dir, course_id)
    os.makedirs(course_dir, exist_ok=True)

    write_file(os.path.join(course_dir, "summary.md"), course["summary_md"].replace("\r", ""))
    write_file(os.path.join(course_dir, "summary.html"), course["summary_html"])
    write_file(
        os.path.join(course_dir, "description.md"),
        course["description_md"].replace("\r", ""),
    )
    write_file(os.path.join(course_dir, "description.html"), course["description_html"])

    content_path = os.path.join(course_dir, "content.json")
    with open(content_path, "w") as handle:
        json.dump(package, handle, indent=2)

    return course_id
