"""Shared JSON contracts. Nullable response fields are present even when unknown."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal, Self, TypedDict

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    SecretStr,
    field_validator,
    model_validator,
)

from .urls import CANVAS_HINT, validate_canvas_url, validate_llm_base_url


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceKind(StrEnum):
    SLIDE = "slide"
    TRANSCRIPT = "transcript"
    TASK = "task"


class SourceOrigin(StrEnum):
    CANVAS = "canvas"
    ECHO = "echo"
    UPLOAD = "upload"


class AssignedBy(StrEnum):
    RULE = "rule"
    USER = "user"


class TextStatus(StrEnum):
    PENDING = "pending"
    OK = "ok"
    PARTIAL = "partial"
    NO_TEXT = "no_text"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class StudyDocKind(StrEnum):
    PREVIEW = "preview"
    REVIEW = "review"
    LECTURE = "lecture"
    GUIDE = "guide"


WeeklyKind = Literal["preview", "review", "lecture"]


class StudyDocMode(StrEnum):
    API = "api"
    WEB = "web"


class StudyDocStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_PASTE = "awaiting_paste"
    READY = "ready"
    FAILED = "failed"


class JobKind(StrEnum):
    SYNC = "sync"
    GENERATE = "generate"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SyncStage(StrEnum):
    LISTING = "listing"
    DOWNLOADING = "downloading"
    EXTRACTING = "extracting"


class GenerateStage(StrEnum):
    READING = "reading"
    MAPPING = "mapping"
    WRITING = "writing"
    CHECKING = "checking"
    RENDERING = "rendering"


class WeekDocState(StrEnum):
    """Computed UI state. An older ready document can remain available on failure."""

    BLOCKED = "blocked"
    AVAILABLE = "available"
    GENERATING = "generating"
    AWAITING_PASTE = "awaiting_paste"
    READY = "ready"
    FAILED = "failed"


class WarningItem(DTO):
    code: str
    message: str


class ErrorDetail(DTO):
    code: str = Field(examples=["canvas_unauthorized"])
    message: str = Field(examples=["Canvas 令牌已失效，请更新"])


class ErrorResponse(DTO):
    error: ErrorDetail


class HealthResponse(DTO):
    status: Literal["ok"]
    version: str
    pid: PositiveInt


class OkResponse(DTO):
    ok: bool


class Holiday(DTO):
    start: date
    end: date

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("假期结束日不能早于开始日")
        return self


class AcademicCalendar(DTO):
    week_one_monday: date
    holidays: list[Holiday] = Field(default_factory=list)

    @model_validator(mode="after")
    def monday(self) -> Self:
        if self.week_one_monday.weekday() != 0:
            raise ValueError("第 1 周起始日必须是周一")
        return self


class Settings(DTO):
    """Public settings. Legacy URLs are validated on use and on every incoming patch."""

    output_dir: str | None = None
    echo_dir: str | None = None
    calendar: AcademicCalendar | None = None
    canvas_base_url: str | None = Field(
        default=None,
        description=CANVAS_HINT + "。留空时使用 CANVAS_KB_CANVAS_BASE_URL。",
        examples=["https://canvas.your-uni.edu.au"],
    )
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_mode: StudyDocMode = Field(
        StudyDocMode.API, description="自动生成仅在 api 模式且模型与凭据可用时运行"
    )
    auto_generate: bool = Field(
        True,
        strict=True,
        description="同步和字幕更新后自动生成。新库默认开启，已有配置或课程的旧库默认关闭",
    )
    context_length: PositiveInt | None = None


class SecretsPatch(DTO):
    """Omit to keep the old value. Explicit null removes it."""

    model_config = ConfigDict(hide_input_in_errors=True)
    canvas_token: SecretStr | None = Field(default=None, json_schema_extra={"writeOnly": True})
    canvas_token_expires_on: date | None = None
    llm_api_key: SecretStr | None = Field(default=None, json_schema_extra={"writeOnly": True})


class SettingsPatch(Settings, SecretsPatch):
    """Patch only fields present in the request."""

    _canvas_url = field_validator("canvas_base_url")(validate_canvas_url)

    @field_validator("llm_base_url")
    @classmethod
    def llm_url(cls, value: str | None) -> str | None:
        return str(validate_llm_base_url(value)).rstrip("/") if value and value.strip() else None


class SecretStatus(DTO):
    configured: bool


class CanvasTokenStatus(SecretStatus):
    expires_on: date | None


class SecretStatuses(DTO):
    canvas_token: CanvasTokenStatus
    llm_api_key: SecretStatus


class SettingsResponse(Settings, SecretStatuses):
    """Effective settings with credential metadata only."""

    output_dir: str
    echo_dir: str
    holiday_weeks: list[int] = Field(
        default_factory=list, description="已扣除的假期周次，按自然周计"
    )


class TestConnectionRequest(DTO):
    target: Literal["canvas", "llm"]


class TestConnectionResponse(DTO):
    ok: bool
    message: str


class CourseCreate(DTO):
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)


class CoursePatch(DTO):
    active: bool


class CourseRef(CourseCreate):
    id: PositiveInt


class Course(CourseRef):
    canvas_id: PositiveInt | None
    time_zone: str | None
    active: bool
    last_synced_at: AwareDatetime | None


class SourceSummary(DTO):
    id: PositiveInt
    kind: SourceKind
    title: str
    text_status: TextStatus
    empty_pages: list[PositiveInt]
    week_hint: NonNegativeInt | None
    assigned_by: AssignedBy
    missing: bool
    excluded: bool = False
    duration_s: NonNegativeInt | None = None
    page_count: NonNegativeInt | None = None


class Source(SourceSummary):
    course_id: PositiveInt | None
    week: PositiveInt | None
    origin: SourceOrigin
    recorded_on: date | None
    bytes: NonNegativeInt


class SourcePatch(DTO):
    """Omit unchanged fields. A null week returns a source to its module or fallback group."""

    model_config = ConfigDict(json_schema_extra={"minProperties": 1})
    course_id: PositiveInt | None = None
    week: PositiveInt | None = None
    excluded: bool = False

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("请指定课程或周次")
        return self


class WeekDoc(DTO):
    state: WeekDocState
    doc_id: PositiveInt | None
    ready_doc_id: PositiveInt | None = Field(
        default=None,
        description="同一作业或同一课程周次及类型最近完成的 ready 文档 ID，可打开上一版 Word",
    )
    stale: bool
    blocked_reason: str | None = Field(
        examples=["no_transcript", "no_slides", "scans_only", "transcript_pending", "no_brief"]
    )


class CourseWeek(DTO):
    week: PositiveInt
    sources: list[SourceSummary]
    slide_chars: NonNegativeInt = Field(0, description="可用课件缓存字符数，不含扫描件")
    transcript_chars: NonNegativeInt = Field(0, description="可用字幕缓存字符数")
    preview: WeekDoc
    review: WeekDoc
    lecture: WeekDoc


class CourseModuleGroup(DTO):
    key: str
    name: str
    kind: Literal["module", "assignment", "page", "unsorted"]
    sources: list[SourceSummary]


class CourseWeeksResponse(DTO):
    course: CourseRef
    weeks: list[CourseWeek]
    module_groups: list[CourseModuleGroup] = Field(
        description="非周次资料按 Canvas 模块顺序分组，其后依次为作业、首页和未归类，省略空组"
    )


class Assignment(DTO):
    id: PositiveInt
    course_id: PositiveInt
    canvas_id: PositiveInt
    title: str
    due_at: AwareDatetime | None
    points: float | None
    html_url: str
    submission_state: str
    done_override: bool | None


class AssignmentGroup(DTO):
    name: str
    weight: float | None
    count: PositiveInt


AssessmentKind = Literal["assignment", "quiz", "exam"]


class ScopeSlideRef(DTO):
    source_id: PositiveInt
    week: PositiveInt | None
    title: str


class AssignmentScopeGuide(DTO):
    weeks: list[PositiveInt] = Field(description="按排课和资料推断的建议复习周次，并非官方考试范围")
    weight_summary: str | None
    recommended_slides: list[ScopeSlideRef]
    has_rollup: bool
    review_weeks: list[PositiveInt]
    lecture_weeks: list[PositiveInt]
    note: str


class AssignmentItem(Assignment):
    assessment_kind: AssessmentKind = "assignment"
    scope_guide: AssignmentScopeGuide | None = None
    week: PositiveInt | None = Field(
        default=None, description="依次按模块、标题、同周附件确定。仅与课程已有周次匹配时展示在周内"
    )
    module_name: str | None = Field(
        default=None, description="Canvas 作业所在模块，多个模块时优先选择有明确周次的模块"
    )
    sources: list[Source] = Field(default_factory=list)
    rubric: list[dict[str, object]] = Field(default_factory=list)
    group: AssignmentGroup | None
    group_name: str
    group_weight: float | None
    submission_types: list[str]
    omit_from_final_grade: bool
    offline: bool
    guide: WeekDoc


class AssignmentDetail(AssignmentItem):
    description: str = Field(description="来自 Canvas 的作业说明 HTML，展示前需清理或转为纯文本")
    rubric: list[dict[str, object]]
    allowed_extensions: list[str]
    sources: list[Source]
    suggestions: list[Source]


class GuideRequest(DTO):
    mode: StudyDocMode


class AssignmentPatch(DTO):
    done_override: bool | None = Field(description="null 恢复跟随 Canvas 的提交状态")


class OverviewCourse(DTO):
    course: CourseRef
    focus_week: PositiveInt | None = Field(
        description="今日教学周有内容时优先，否则为本课最新有内容的周，空课为 null"
    )
    week_count: NonNegativeInt = Field(description="有课件、字幕或周文档的不同周数")
    max_week: PositiveInt | None
    slide_count: NonNegativeInt
    transcript_count: NonNegativeInt
    preview: WeekDoc
    review: WeekDoc
    lecture: WeekDoc


class UnclaimedDirectory(DTO):
    directory: str
    count: NonNegativeInt


class OverviewResponse(DTO):
    week: PositiveInt | None = Field(
        description="今日教学周有内容时优先，否则为各课 focus_week 的最大值。仅今日教学周命中时提供日期范围"
    )
    week_start: date | None
    week_end: date | None
    last_synced_at: AwareDatetime | None
    courses: list[OverviewCourse]
    assignments: list[AssignmentItem]
    unclaimed: list[UnclaimedDirectory]
    warnings: list[WarningItem]


class SyncRequest(DTO):
    course_ids: list[PositiveInt] | None = Field(default=None, description="省略时同步所有启用课程")
    discover_only: bool = Field(False, description="首次连接且未指定课程时，仅获取课程列表")


class SyncResult(TypedDict):
    discovered_only: Annotated[bool, Field(default=False)]
    courses_found: Annotated[NonNegativeInt, Field(default=0)]
    courses: NonNegativeInt
    downloaded: NonNegativeInt
    partial: bool
    skipped_count: NonNegativeInt
    skipped_items: list[dict[str, object]]


class JobAccepted(DTO):
    job_id: PositiveInt


StrictPositiveInt = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class BatchCancelRequest(DTO):
    job_ids: list[StrictPositiveInt] = Field(strict=True, min_length=1, max_length=50)


class BatchCancelResponse(DTO):
    cancelled: list[PositiveInt]
    unchanged: list[PositiveInt]


class EchoScanResponse(DTO):
    added: NonNegativeInt
    unclaimed: NonNegativeInt


class EchoClaimRequest(DTO):
    directory: str = Field(min_length=1, description="EchoTranscripts 下的一级目录名")
    course_id: PositiveInt


class StudyDocCreate(DTO):
    course_id: PositiveInt
    week: PositiveInt
    kind: WeeklyKind
    mode: StudyDocMode
    source_ids: list[PositiveInt] | None = Field(
        default=None, description="省略时取该周全部可用材料"
    )


class Bundle(DTO):
    delivery: Literal["clipboard", "file"]
    chars: NonNegativeInt
    copy_text: str = Field(description="完整提示词，或下载附件后使用的触发语")
    attach_originals: list[str] = Field(description="需手动附上的扫描件文件名")


class StudyDocQueued(DTO):
    id: PositiveInt
    status: Literal["queued"]
    job_id: PositiveInt


class StudyDocAwaitingPaste(DTO):
    id: PositiveInt
    status: Literal["awaiting_paste"]
    bundle: Bundle


class BatchStudyDocItem(DTO):
    week: StrictPositiveInt
    kind: WeeklyKind


class BatchStudyDocCreate(DTO):
    items: list[BatchStudyDocItem] = Field(strict=True, min_length=1, max_length=30)
    mode: StudyDocMode


class BatchStudyDocCreated(BatchStudyDocItem):
    doc_id: PositiveInt
    status: Literal["queued", "awaiting_paste"]
    estimated_chars: NonNegativeInt = Field(description="所选清洗文本的字符数，不含提示词")
    job_id: PositiveInt | None
    bundle: Bundle | None


class BatchStudyDocSkipped(BatchStudyDocItem):
    code: str
    message: str


class BatchStudyDocResponse(DTO):
    created: list[BatchStudyDocCreated]
    skipped: list[BatchStudyDocSkipped]
    total_estimated_chars: NonNegativeInt


class PasteRequest(DTO):
    markdown: str


class RecordingRollupGenerate(DTO):
    force: bool = False


class RecordingRollupResponse(DTO):
    course_id: PositiveInt
    status: Literal["idle", "generating", "ready", "failed"]
    covered_weeks: list[int] = Field(description="上次成功导出的 Word 包含的周次")
    ready_weeks: list[int] = Field(description="当前字幕与可用蒸馏缓存匹配的周次")
    incomplete_weeks: list[int] = Field(description="有录音但暂无完整可读字幕的周次")
    pending_weeks: list[int] = Field(description="新增或变更且可蒸馏的周次")
    stale: bool = Field(description="有待蒸馏周、周次增删或缓存与上次导出的内容不一致")
    transcript_week_count: int
    markdown: str | None
    docx_path: str | None
    warnings: list[WarningItem]
    updated_at: str | None
    job_id: int | None = Field(description="排队或生成中的任务 ID，可通过 jobs 接口取消")
    error_message: str | None


class StudyDocReady(DTO):
    id: PositiveInt
    status: Literal["ready"]
    docx_path: str
    warnings: list[WarningItem]


class StudyDoc(DTO):
    """作业解析的 assignment_id 有值且 week 为空，周文档则相反。"""

    id: PositiveInt
    course_id: PositiveInt
    week: PositiveInt | None
    assignment_id: PositiveInt | None
    kind: StudyDocKind
    mode: StudyDocMode
    status: StudyDocStatus
    job_id: PositiveInt | None
    bundle: Bundle | None
    markdown: str | None = Field(description="与 Word 共用审计结果的预览正文")
    raw_markdown: str | None = Field(description="原始回复，仅用于修正回填")
    warnings: list[WarningItem]
    docx_path: str | None
    error_code: str | None


class JobEvent(DTO):
    """SSE job data. Fetch the job resource for results and errors."""

    id: PositiveInt
    kind: JobKind
    ref_id: PositiveInt | None
    status: JobStatus
    stage: SyncStage | GenerateStage | None
    done: NonNegativeInt | None
    total: NonNegativeInt | None = Field(description="总量未知时为 null")

    @model_validator(mode="after")
    def check_stage(self) -> Self:
        expected = SyncStage if self.kind == JobKind.SYNC else GenerateStage
        if self.stage is not None and not isinstance(self.stage, expected):
            raise ValueError("任务阶段与类型不匹配")
        return self


class Job(JobEvent):
    result: SyncResult | dict[str, object] | None = Field(
        description="生成任务返回 StudyDocReady 或课程汇总的 course_id 和 docx_path，同步任务返回 SyncResult。",
        examples=[
            {
                "discovered_only": False,
                "courses_found": 1,
                "courses": 1,
                "downloaded": 2,
                "partial": True,
                "skipped_count": 1,
                "skipped_items": [
                    {"course_id": 7, "title": "Files", "reason": "该课未开放文件列表"}
                ],
            }
        ],
    )
    error_code: str | None
    error_message: str | None
    created_at: AwareDatetime
    finished_at: AwareDatetime | None


class ChangedEvent(DTO):
    scope: Literal["sources", "study_docs", "assignments", "courses", "recording_rollup"]
    course_id: PositiveInt | None


class PingEvent(DTO):
    """Empty JSON object sent as the SSE heartbeat."""


class OpenRequest(DTO):
    type: Literal["source", "study_doc", "course_folder"]
    id: PositiveInt
