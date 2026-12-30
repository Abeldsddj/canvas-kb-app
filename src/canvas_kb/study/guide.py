"""Canvas assignment facts frozen with S1 for both compact and legacy guides."""

import hashlib
import json
from datetime import datetime

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from .. import tz
from ..schemas import AssignmentGroup, AssignmentScopeGuide
from . import scope

_OFFLINE = {"none", "on_paper", "not_graded"}
_UNSPECIFIED = "未提供"


def _plain(description: str | None) -> str:
    if not description:
        return ""
    if "<" not in description and "&" not in description:
        return description.strip()
    soup = BeautifulSoup(description, "html.parser")
    for tag in soup(["script", "style", "noscript", "head"]):
        tag.decompose()
    return soup.get_text("\n", strip=True).strip()


def _number(value):
    return str(value).removesuffix(".0") if value is not None else _UNSPECIFIED


class GuideFacts(BaseModel):
    title: str
    description: str
    rubric: list[dict]
    due_at: datetime | None
    time_zone: str
    points: float | None
    group: AssignmentGroup | None
    omit_from_final_grade: bool
    submission_types: list[str]
    allowed_extensions: list[str]
    html_url: str | None
    scope_guide: AssignmentScopeGuide | None = None
    reminders: list[str] = Field(default_factory=list)

    @property
    def assessment_kind(self):
        return scope.assessment_kind(
            self.title, self.group.name if self.group else "", self.submission_types
        )

    @property
    def offline(self):
        return bool(self.submission_types) and set(self.submission_types) <= _OFFLINE

    @property
    def has_brief(self):
        return bool(self.description or self.rubric)

    @property
    def digest(self):
        # A navigation link becoming available while a job waits is not a
        # change to the assessment. Preserve pre-upgrade assignment digests.
        exclude = {"reminders": True, "scope_guide": True}
        if self.scope_guide:
            navigation = {"review_weeks", "lecture_weeks", "has_rollup"}
            if self.assessment_kind == "exam":
                # Adding a teaching week changes the live directions, not the
                # assessment brief. Matched sample hashes are checked separately.
                navigation.update(("weeks", "note", "recommended_slides"))
            exclude["scope_guide"] = navigation
        return hashlib.sha256(self.model_dump_json(exclude=exclude).encode()).hexdigest()

    @property
    def text(self):
        parts = [f"作业标题：{self.title}"]
        if self.description:
            parts.append("作业说明\n" + self.description)
        if self.rubric:
            parts.append("评分标准原文\n" + json.dumps(self.rubric, ensure_ascii=False))
        if self.submission_types:
            parts.append("提交方式：" + self.method)
        if self.allowed_extensions:
            parts.append("允许文件类型：" + "、".join(self.allowed_extensions))
        if self.scope_guide:
            parts.extend(self.assessment_info())
            parts.append(self.scope_guide.note)
            parts.extend(self.slide_list())
            parts.extend(self.reminders)
        return "\n".join(parts)

    def assessment_info(self):
        info = dict(self.information())
        method = {
            "online_quiz": "Canvas 在线测验",
            "external_tool": "外部工具",
            "on_paper": "线下纸笔",
            "none": "Canvas 无需提交",
            "not_graded": "不评分",
            "online_upload": "在线上传",
        }
        channels = "、".join(method.get(t, t) for t in self.submission_types)
        if "in-person" in self.title.casefold() or "in person" in self.title.casefold():
            channels = "现场考试" + (" · " + channels if channels else "")
        return [
            self.scope_guide.weight_summary or "满分和占比待确认",
            "Canvas 截止时间 · " + info["截止时间"],
            "作答方式 · " + (channels or "待确认"),
        ]

    def slide_list(self):
        return [
            (f"第 {s.week} 周 · " if s.week else "") + s.title
            for s in self.scope_guide.recommended_slides
        ]

    @property
    def method(self):
        types = "、".join(self.submission_types) or _UNSPECIFIED
        return f"线下或免线上提交（{types}）" if self.offline else types

    def information(self):
        due = tz.school_time(self.due_at, self.time_zone) if self.due_at else _UNSPECIFIED
        group = self.group
        weight = _UNSPECIFIED
        if group and group.weight is not None:
            weight = f"{group.name} 分组共占 {_number(group.weight)}%（{group.count} 项）"
        if self.omit_from_final_grade:
            weight = "本项不计入总评" + (f"（{weight}）" if weight != _UNSPECIFIED else "")
        return (
            ("项目", "内容"),
            ("作业名称", self.title),
            ("截止时间", due),
            ("满分", _number(self.points)),
            ("分组占比", weight),
            ("提交方式", self.method),
            ("允许文件类型", "、".join(self.allowed_extensions) or _UNSPECIFIED),
            ("Canvas 链接", self.html_url or _UNSPECIFIED),
        )

    def criteria(self):
        """Preserve criterion and rating wording, including Markdown delimiters."""
        rows = [("评分项", "分值", "等级与说明")]
        for item in self.rubric:
            labels = [str(item[k]) for k in ("description", "long_description") if item.get(k)]
            ratings = []
            for rating in item.get("ratings") or []:
                if isinstance(rating, dict):
                    ratings.append(
                        " · ".join(
                            str(rating[k])
                            for k in ("points", "description", "long_description")
                            if rating.get(k) is not None
                        )
                    )
                else:
                    ratings.append(str(rating))
            title = "\n".join(labels) or json.dumps(item, ensure_ascii=False)
            rows.append((title, _number(item.get("points")), "\n".join(ratings)))
        return tuple(rows)

    def brief(self) -> list[str]:
        info = dict(self.information())
        lines = []
        if self.due_at:
            due = info["截止时间"]
            local = tz.local_zone()
            if local.key != self.time_zone:
                due += f" · 本地 {self.due_at.astimezone(local):%Y-%m-%d %H:%M}（{local.key}）"
            lines.append("截止时间：" + due)
        score = []
        if self.points is not None:
            score.append("满分 " + info["满分"])
        if info["分组占比"] != _UNSPECIFIED:
            score.append(info["分组占比"])
        if score:
            lines.append("分值与权重：" + " · ".join(score))
        if self.submission_types or self.allowed_extensions:
            channels = {
                "online_upload": "文件上传",
                "online_text_entry": "在线文本",
                "online_url": "网址",
                "online_quiz": "在线测验",
                "external_tool": "外部工具",
                "media_recording": "媒体录制",
            }
            method = self.method
            if self.submission_types and not self.offline:
                method = "、".join(channels.get(t, t) for t in self.submission_types)
            if self.allowed_extensions:
                method += " · 允许格式 " + info["允许文件类型"]
            lines.append("Canvas 提交：" + method)
        lines.append(
            f"Canvas 已挂载独立 Rubric（{len(self.rubric)} 项）"
            if self.rubric
            else "Canvas 未挂载独立 Rubric，评分标准见任务描述/附件"
        )
        return lines


def attachment_names(sources) -> list[str]:
    return [s.title.replace("\\", "/").rsplit("/", 1)[-1] for s in sources if not s.facts]


def facts_for(conn, row) -> GuideFacts:
    group = None
    if row["group_name"]:
        count = conn.execute(
            "SELECT count(*) FROM assignments WHERE course_id=? AND group_name=? AND missing=0",
            (row["course_id"], row["group_name"]),
        ).fetchone()[0]
        group = AssignmentGroup(name=row["group_name"], weight=row["group_weight"], count=count)
    course = conn.execute(
        "SELECT time_zone FROM courses WHERE id=?", (row["course_id"],)
    ).fetchone()
    facts = GuideFacts(
        title=row["title"],
        description=_plain(row["description"]),
        rubric=json.loads(row["rubric"]),
        due_at=row["due_at"],
        time_zone=course["time_zone"] or tz.local_zone().key,
        points=row["points"],
        group=group,
        omit_from_final_grade=row["omit_from_final_grade"],
        submission_types=json.loads(row["submission_types"]),
        allowed_extensions=json.loads(row["allowed_extensions"]),
        html_url=row["html_url"],
    )
    if facts.assessment_kind != "assignment":
        facts.scope_guide = scope.scope_for(conn, row, facts, scope.assignment_week(conn, row))
    return facts


def linked_sources(conn, row, facts):
    # Only actual sample/revision documents are additional evidence. Ordinary
    # weekly slide titles are directions, never a request to analyse the course.
    matches = []
    if facts.assessment_kind == "exam":
        matches = [
            ref.source_id
            for ref in facts.scope_guide.recommended_slides
            if scope.exam_file(ref.title)
        ]
    return conn.execute(
        """SELECT s.* FROM sources s LEFT JOIN assignment_sources l
           ON l.source_id=s.id AND l.assignment_id=?
           WHERE (l.linked=1 OR (l.linked IS NULL AND s.id IN (SELECT value FROM json_each(?))))
           AND s.course_id=? AND s.missing=0 AND s.excluded=0 AND s.text_status<>'pending'
           ORDER BY s.id""",
        (row["id"], json.dumps(matches), row["course_id"]),
    )


def materials_changed(snapshot, facts, linked):
    """The detail page and the pre-send check must compare the same frozen inputs."""
    selected = {s.get("id"): (s["sha256"], s.get("unread")) for s in snapshot}
    current = {s["id"]: (s["sha256"], s["unread"]) for s in linked}
    return selected != {None: (facts.digest, None), **current}
