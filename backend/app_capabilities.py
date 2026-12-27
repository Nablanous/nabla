"""카탈로그 앱이 할 수 있는 일의 태그, 화면의 설명 한 줄, 연결하는 창의 **Good to know**. `app_catalog.json` 은 하드스톱이라 고치지 않고 여기에 둔다.
앱을 한국어로 찾는 말(`korean`)도 여기서 짓는다. 화면의 글은 영어지만 찾는 칸에는 한국어로도 적는다(D859)."""
from __future__ import annotations

import functools
import re

from backend import optional_modules

CAPABILITIES: dict[str, list[str]] = {
    "filesystem": ["files"],
    "github": ["code", "issues"],
    "google-drive": ["files", "docs"],
    "linear": ["issues", "projects"],
    "notion": ["docs", "notes"],
    "playwright": ["browser"],
    "slack": ["chat"],
    "supabase": ["database"],
    "vercel": ["hosting"],
    "higgsfield": ["video", "images"],
    "runway": ["video", "images"],
    "luma": ["video", "images"],
    "suno": ["music"],
    "descript": ["video", "audio"],
    "krea": ["images", "video"],
    "fal": ["images", "video", "audio"],
    "comfy-cloud": ["images", "video"],
    "black-forest-labs": ["images"],
    "splice": ["music", "audio"],
    "wolfram": ["maths", "facts"],
}

DESCRIPTIONS: dict[str, str] = {
    "filesystem": "Read and edit files in a folder",
    "github": "Browse code, issues and pull requests",
    "google-drive": "Find and read your files",
    "linear": "Follow issues and projects",
    "notion": "Find and edit your pages",
    "playwright": "Use a web browser for you",
    "slack": "Search messages and channels",
    "supabase": "Look things up in your database",
    "vercel": "Check projects and deployments",
    "higgsfield": "Make videos and images",
    "runway": "Make and edit videos and images",
    "luma": "Make videos and images",
    "suno": "Make songs from an idea",
    "descript": "Edit video and audio like a document",
    "krea": "Make and sharpen images and videos",
    "fal": "Run image, video and audio models",
    "comfy-cloud": "Run ComfyUI workflows in the cloud",
    "black-forest-labs": "Make and edit images",
    "splice": "Find music samples and loops",
    "wolfram": "Do exact maths and look up facts",
}

#: 카탈로그의 `safety.notes` 가 만드는 사람의 말인 앱 - 연결하는 사람이 고를 때 쓰는 말로 바꿔 보인다. 없는 앱은 카탈로그의 글이 그대로 선다
NOTES: dict[str, list[str]] = {
    "filesystem": ["Agents reach only the folder they are working in.", "Install it first with the command above. Nabla doesn't download it for you.",
                   "Its edits and moves can overwrite files."],
    "github": ["Agents get read-only tools for repositories, issues and pull requests. What the token itself can do is set on GitHub."],
    "google-drive": ["You need a place in Google's Workspace Developer Preview Program.", "Nabla asks to read only, unless you change Access."],
    "linear": ["Agents can only read here, even if you allow write access."],
    "notion": ["Only members of a workspace can connect it, not guests.", "Agents can read and change everything you can open in Notion."],
    "playwright": ["It opens its own hidden browser, without your sign-ins.", "A web page can still try to trick the agent.",
                   "Install it first with the command above. Nabla doesn't download it for you."],
    "slack": ["Slack only accepts an app made for your own workspace or one listed in its directory. A workspace admin may have to approve it.",
              "Nabla asks to read public channels only, unless you change Access."],
    "supabase": ["It connects to the one project you choose.",
                 "Agents can't change the database here, but they can read everything in it. Think twice before you connect real customer data."],
    "vercel": ["Nabla can't connect it until Vercel approves Nabla."],
}

#: 읽기로만 붙는 앱(`app_read_only.json`, D861)에서 에이전트가 하는 일 (영어, 한국어). 앱의 설명은 쓰는 일까지 말해서 `Read-only · Add and finish tasks` 가 된다
READS: dict[str, tuple[str, str]] = {
    "airtable": ("Look up your records", "표의 기록을 찾아 읽습니다"),
    "amplitude": ("See product usage charts", "제품을 어떻게 쓰는지 차트로 봅니다"),
    "atlassian": ("Search Jira and Confluence", "지라 이슈와 컨플루언스 문서를 찾아 읽습니다"),
    "brex": ("Look up cards and vendors", "카드와 거래처, 회계 기록을 찾아봅니다"),
    "buffer": ("See your posts and ideas", "올릴 게시물과 아이디어를 읽습니다"),
    "buildkite": ("Check your failed builds", "빌드와 실패한 까닭을 봅니다"),
    "canva": ("Find designs and comments", "디자인과 폴더, 댓글을 찾아 읽습니다"),
    "clerk": ("Look up your users", "가입한 사용자와 조직을 찾아봅니다"),
    "close": ("Look up leads and calls", "고객과 통화, 거래를 찾아봅니다"),
    "coderabbit": ("See your code reviews", "코드 리뷰와 보안 점검의 결과를 읽습니다"),
    "customer-io": ("See message results", "고객 메시지와 그 성과를 봅니다"),
    "deel": ("Look up staff and contracts", "직원과 계약, 근무 시간을 찾아봅니다"),
    "fly-io": ("Check your apps", "배포한 앱과 서버의 상태를 봅니다"),
    "honeycomb": ("See traces and alerts", "서비스의 추적 기록과 알림을 읽습니다"),
    "jotform": ("Look through submissions", "신청서와 받은 답을 찾아 읽습니다"),
    "launchdarkly": ("Look up feature flags", "기능 플래그가 켜졌는지 찾아봅니다"),
    "mercury": ("Check your transactions", "계좌와 거래를 찾아봅니다"),
    "miro": ("See your boards", "보드의 내용을 읽습니다"),
    "neon": ("Look up your databases", "데이터베이스에서 찾아 읽습니다"),
    "onshape": ("See your CAD documents", "CAD 문서를 찾아 읽습니다"),
    "pandadoc": ("Find your documents", "문서와 서식을 찾아 읽습니다"),
    "shortcut": ("Look up stories and epics", "스토리와 에픽, 이터레이션을 찾아봅니다"),
    "socket": ("Check package alerts", "패키지의 보안 경고를 찾아봅니다"),
    "storyblok": ("See your site's content", "사이트에 올린 글과 자료를 찾아 읽습니다"),
    "tiro": ("Find your meeting notes", "회의를 받아 적은 노트를 찾아 읽습니다"),
    "todoist": ("Look up tasks and projects", "할 일과 프로젝트를 찾아봅니다"),
    "trello": ("See boards and cards", "보드와 카드를 읽습니다"),
    "wistia": ("Look up your videos", "영상과 폴더를 찾아봅니다"),
}

#: 분류와 태그를 한국어로 찾는 말. 목록에 있는 분류와 태그는 모두 여기 있다(`tests/surface/test_apps_api.py`)
KOREAN: dict[str, str] = {
    "Productivity": "생산성", "Developer": "개발", "Design": "디자인", "Media": "미디어", "Business": "비즈니스", "Data": "데이터", "Browser & files": "브라우저 파일",
    "3d": "입체 모델링",
    "accounting": "회계 장부",
    "ads": "광고 마케팅",
    "analytics": "분석 통계",
    "animation": "애니메이션 움직임",
    "apis": "개발 도구",
    "app-builder": "앱 만들기 제작",
    "audio": "오디오 소리 음성",
    "automation": "자동화",
    "banking": "은행 계좌",
    "billing": "청구 구독 요금",
    "bookmarks": "북마크 즐겨찾기",
    "browser": "브라우저",
    "builds": "빌드",
    "cad": "캐드 설계 도면",
    "calendar": "캘린더 일정 예약 달력",
    "charts": "차트 그래프 도표",
    "chat": "채팅 대화 메신저",
    "code": "코드 저장소",
    "code-docs": "개발 문서",
    "code-review": "코드 리뷰 검토",
    "confluence": "컨플루언스 위키",
    "contracts": "계약서 서명 견적",
    "courses": "강의 강좌 교육",
    "customers": "고객 거래처 CRM",
    "database": "데이터베이스",
    "datasets": "데이터셋",
    "design": "디자인",
    "diagrams": "다이어그램 순서도 도표 마인드맵",
    "docs": "문서",
    "domains": "도메인",
    "email": "이메일 메일",
    "errors": "오류 에러",
    "expenses": "지출 경비 법인카드",
    "facts": "사실 지식 자료",
    "feature-flags": "기능 배포 실험",
    "file-sharing": "파일 공유 전송",
    "files": "파일",
    "forms": "폼 신청서 설문",
    "freelancers": "프리랜서 외주",
    "hiring": "채용 지원자 인사",
    "hosting": "호스팅 배포 서버",
    "how-to-guides": "사용법 설명서 매뉴얼",
    "images": "이미지 그림 사진",
    "invoices": "송장 청구서 인보이스",
    "issues": "이슈",
    "jira": "지라",
    "kakao": "카카오",
    "leads": "영업 잠재 고객",
    "logos": "로고",
    "maps": "지도",
    "market-data": "주식 시세 환율",
    "maths": "수학 계산",
    "meeting-notes": "회의록 회의 녹음",
    "meetings": "회의 미팅",
    "models": "모델 인공지능",
    "monitoring": "모니터링 감시 장애",
    "music": "음악 노래",
    "newsletters": "뉴스레터 메일 마케팅",
    "notes": "노트 메모",
    "orders": "주문",
    "package-security": "패키지 보안",
    "papers": "논문 연구",
    "payments": "결제",
    "payroll": "급여 월급 인사",
    "presentations": "발표 자료 슬라이드 프레젠테이션 피피티 PPT",
    "projects": "프로젝트",
    "push-messages": "푸시 알림 메시지",
    "reading": "읽기 하이라이트",
    "roadmaps": "로드맵",
    "shipping": "배송 택배",
    "sign-in": "로그인 인증",
    "social": "소셜 게시 SNS 마케팅",
    "support": "고객 문의 상담",
    "surveys": "설문 조사",
    "tables": "표 테이블 스프레드시트",
    "tasks": "할 일 업무",
    "tests": "테스트 시험",
    "translation": "번역",
    "video": "영상 동영상 비디오",
    "voice": "목소리 음성 더빙",
    "web-data": "웹 데이터 수집 크롤링",
    "web-search": "웹 검색",
    "website": "웹사이트 홈페이지 블로그",
    "whiteboard": "화이트보드",
}
_SIGNS = re.compile(r"\(\?[^)]*\)|\[[^\]]*\]|\\b|[?()|]")


@functools.cache
def _names() -> dict[str, str]:
    """앱마다 사람이 부르는 이름. 말을 알아듣는 틀(`toolbase` 의 `[said]`)에서 기호를 빼 글자만 남긴다. 그 표가 없는 판(공개판)에는 빈다."""
    if not optional_modules.present("backend.expertise.table"):
        return {}
    rows = optional_modules.lazy("backend.expertise.table").APP_NAMES
    return {app: " ".join(_SIGNS.sub(" ", said.get("words", "")).replace("\\.", ".").split()) for app, said in rows.items()}


def korean(app: str, category: str, tags: list[str]) -> str:
    """찾는 칸이 글자 그대로 견주는 말 - 그 앱을 부르는 이름과, 그 앱이 하는 일의 한국어."""
    return " ".join(filter(None, [_names().get(app), *(KOREAN.get(word) for word in (category, *tags))]))
