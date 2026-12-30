"""Check the architecture examples independently of the generated OpenAPI snapshot."""

import pytest
from pydantic import ValidationError

from canvas_kb.schemas import (
    ChangedEvent,
    CourseWeeksResponse,
    JobEvent,
    PingEvent,
    StudyDocAwaitingPaste,
    StudyDocQueued,
    StudyDocReady,
)


def test_course_weeks():
    example = {
        "course": {"id": 1, "code": "DEMO", "name": "Example"},
        "module_groups": [],
        "weeks": [
            {
                "week": 5,
                "sources": [
                    {
                        "id": 11,
                        "kind": "slide",
                        "title": "Example.pdf",
                        "text_status": "partial",
                        "empty_pages": [3, 9],
                        "week_hint": None,
                        "assigned_by": "rule",
                        "missing": False,
                    }
                ],
                "preview": {"state": "ready", "doc_id": 31, "stale": False, "blocked_reason": None},
                "review": {
                    "state": "available",
                    "doc_id": None,
                    "stale": False,
                    "blocked_reason": None,
                },
                "lecture": {
                    "state": "blocked",
                    "doc_id": None,
                    "stale": False,
                    "blocked_reason": "no_transcript",
                },
            }
        ],
    }
    result = CourseWeeksResponse.model_validate(example)
    assert result.model_dump(exclude_unset=True, mode="json") == example


def test_study_doc_responses():
    StudyDocQueued.model_validate({"id": 32, "status": "queued", "job_id": 88})
    StudyDocAwaitingPaste.model_validate(
        {
            "id": 33,
            "status": "awaiting_paste",
            "bundle": {
                "delivery": "file",
                "chars": 118204,
                "copy_text": "请完整阅读附件",
                "attach_originals": [],
            },
        }
    )
    StudyDocReady.model_validate(
        {
            "id": 33,
            "status": "ready",
            "docx_path": "demo.docx",
            "warnings": [{"code": "low_coverage", "message": "录音 R1 只引用到 41%"}],
        }
    )


def test_event_payloads():
    job = {
        "id": 88,
        "kind": "generate",
        "ref_id": 32,
        "status": "running",
        "stage": "writing",
        "done": None,
        "total": None,
    }
    assert JobEvent.model_validate(job).model_dump(mode="json") == job
    with pytest.raises(ValidationError):
        JobEvent.model_validate({**job, "kind": "sync"})
    ChangedEvent.model_validate({"scope": "sources", "course_id": 1})
    assert PingEvent().model_dump() == {}
