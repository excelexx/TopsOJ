import copy
import json

import pytest

import curriculum


def valid_package():
    return {
        "schema_version": 1,
        "course": {
            "id": "course-1", "name": "Course", "summary_md": "Summary\r\n",
            "summary_html": "<p>Summary</p>", "description_md": "Description\r\n",
            "description_html": "<p>Description</p>", "public": True,
        },
        "modules": [{
            "id": "module-1", "title": "Module", "order": 1,
            "lessons": [{
                "id": "lesson-1", "title": "Lesson", "order": 1,
                "summary_md": "S", "content_md": "C",
                "resources": [{"title": "Resource", "type": "link"}],
                "problem_sets": [{
                    "id": "set-1", "title": "Set", "problems": [{
                        "id": "p1", "title": "Problem", "prompt_md": "Prompt",
                        "solution_md": "Solution", "difficulty": 1,
                    }],
                }],
            }],
        }],
    }


def test_load_curriculum_payload_accepts_supported_wrappers():
    package = valid_package()
    assert curriculum.load_curriculum_payload([package]) == [package]
    assert curriculum.load_curriculum_payload({"courses": [package]}) == [package]
    assert curriculum.load_curriculum_payload(package) == [package]


def _delete(path):
    def mutate(package):
        target = package
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
    return mutate


def _set(path, value):
    def mutate(package):
        target = package
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return mutate


@pytest.mark.parametrize("mutate,message", [
    (lambda package: None, "Course package must be an object"),
    (_set(["schema_version"], 2), "Unsupported schema_version"),
    (_set(["course"], []), "course must be an object"),
    (_delete(["course", "name"]), "Missing course fields"),
    (_set(["course", "id"], "bad/id"), "course.id"),
    (_set(["modules"], []), "modules must be a non-empty list"),
    (_set(["modules", 0], "bad"), "module must be an object"),
    (_delete(["modules", 0, "title"]), "Missing module fields"),
    (_set(["modules", 0, "id"], "bad/id"), "module.id"),
    (_set(["modules", 0, "lessons"], []), "module.lessons"),
    (_set(["modules", 0, "lessons", 0], "bad"), "lesson must be an object"),
    (_delete(["modules", 0, "lessons", 0, "title"]), "Missing lesson fields"),
    (_set(["modules", 0, "lessons", 0, "id"], "bad/id"), "lesson.id"),
    (_set(["modules", 0, "lessons", 0, "resources"], []), "lesson.resources"),
    (_set(["modules", 0, "lessons", 0, "resources", 0], "bad"), "resource must"),
    (_delete(["modules", 0, "lessons", 0, "resources", 0, "type"]), "Missing resource"),
    (_set(["modules", 0, "lessons", 0, "problem_sets"], []), "lesson.problem_sets"),
    (_set(["modules", 0, "lessons", 0, "problem_sets", 0], "bad"), "problem_set must"),
    (_delete(["modules", 0, "lessons", 0, "problem_sets", 0, "title"]), "Missing problem_set"),
    (_set(["modules", 0, "lessons", 0, "problem_sets", 0, "problems"], []), "problem_set.problems"),
    (_set(["modules", 0, "lessons", 0, "problem_sets", 0, "problems", 0], "bad"), "problem must"),
    (_delete(["modules", 0, "lessons", 0, "problem_sets", 0, "problems", 0, "title"]), "Missing problem fields"),
])
def test_validate_course_package_rejects_each_invalid_shape(mutate, message):
    package = valid_package()
    if message == "Course package must be an object":
        package = []
    else:
        mutate(package)
    with pytest.raises(curriculum.CurriculumValidationError, match=message):
        curriculum.validate_course_package(package)


def test_validate_course_package_accepts_complete_package():
    package = valid_package()
    assert curriculum.validate_course_package(package) is package


class CurriculumDB:
    def __init__(self, existing=False):
        self.existing = existing
        self.calls = []

    def execute(self, query, *args, **kwargs):
        self.calls.append((query, args, kwargs))
        if query.startswith("SELECT id FROM courses"):
            return [{"id": "course-1"}] if self.existing else []
        return []


def test_persist_course_package_inserts_and_writes_files(tmp_path, monkeypatch):
    fake = CurriculumDB()
    monkeypatch.setattr(curriculum, "db", fake)
    package = valid_package()
    assert curriculum.persist_course_package(package, tmp_path) == "course-1"
    directory = tmp_path / "course-1"
    assert "\r" not in (directory / "summary.md").read_text()
    assert json.loads((directory / "content.json").read_text())["course"]["name"] == "Course"
    assert any(query.startswith("INSERT INTO courses") for query, _, _ in fake.calls)


def test_persist_course_package_requires_overwrite_and_updates(tmp_path, monkeypatch):
    fake = CurriculumDB(existing=True)
    monkeypatch.setattr(curriculum, "db", fake)
    with pytest.raises(curriculum.CurriculumValidationError, match="already exists"):
        curriculum.persist_course_package(valid_package(), tmp_path)
    assert curriculum.persist_course_package(valid_package(), tmp_path, overwrite=True) == "course-1"
    assert any(query.startswith("UPDATE courses") for query, _, _ in fake.calls)
