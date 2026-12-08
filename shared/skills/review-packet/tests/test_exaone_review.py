"""exaone_review.py 특성 테스트 — 가짜 SSE 서버로만 검증한다. 실제 API는 부르지 않는다.

리팩터링(llm-adapters로 이전, 설계 `docs/plans/2026-12-05-exaone-review-llm-adapters.md` §2
「바뀌지 않는 것」) 전의 동작을 고정한다. stderr 요약 줄의 토큰 숫자는 같은 문서 §3에서
바뀌기를 받아들였고, 0.1.2부터는 추론 토큰 수를 단언한다.
스크립트는 다음 행에서 PEP 723 인라인 의존성을 갖게 되므로 `uv run --script`로 실행한다.
"""

from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "exaone_review.py"
KEY_ENV_NAMES = ("EXAONE_API_KEY", "EXAONE_BASE_URL", "EXAONE_MODEL", "LLM_ENV_FILE")
# 스크립트의 상수와 같은 값. 리팩터링 뒤에도 같아야 한다.
MAX_RETRIES = 5  # 첫 시도를 포함한 최대 시도 횟수
CONTEXT_LIMIT = 524_288  # 입력 글자 수 + max_tokens 상한
DEFAULT_MAX_TOKENS = 16_000  # --max-tokens 기본값
DEFAULT_PACKET = "# 검토 꾸러미\n- 역할: work-standards:reviewer\n- 관점: code\n"
# 429 응답. Retry-After를 0으로 두어 재시도 대기가 실제로 흐르지 않게 한다.
RATE_LIMITED = (429, {"Retry-After": "0"}, b'{"error": "rate limited"}')


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Handler(BaseHTTPRequestHandler):
    """큐의 응답을 순서대로 돌려주고, 요청 경로·헤더·본문을 `seen`에 기록한다."""

    queue: list = []  # [(status, headers, body_bytes)]
    seen: list = []  # [{"path": str, "headers": {...}, "body": str}]

    def log_message(self, *args):  # 표준 로그를 끈다
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode()
        Handler.seen.append(
            {"path": self.path, "headers": dict(self.headers), "body": body}
        )
        status, headers, payload = Handler.queue.pop(0)
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def sse(chunks: list) -> bytes:
    """딕셔너리 목록을 SSE data: 줄로 바꾼다."""
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def reply(chunks: list, status: int = 200, headers: dict | None = None) -> tuple:
    return (status, headers or {}, sse(chunks))


def delta(text: str = "", reasoning: str = "", finish=None, usage=None) -> dict:
    chunk: dict = {"choices": [{"delta": {}, "finish_reason": finish}]}
    if text:
        chunk["choices"][0]["delta"]["content"] = text
    if reasoning:
        chunk["choices"][0]["delta"]["reasoning_content"] = reasoning
    if usage:
        chunk["usage"] = usage
    return chunk


@pytest.fixture()
def server():
    Handler.queue, Handler.seen = [], []
    httpd = ThreadingHTTPServer(("127.0.0.1", free_port()), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/v1", Handler
    httpd.shutdown()
    httpd.server_close()


def script_command(*args: str) -> list[str]:
    """스크립트 실행 명령. 인라인 의존성(PEP 723)은 `uv run --script`가 받아 준다."""
    return ["uv", "run", "--script", str(SCRIPT), *args]


def run_script(
    args: list[str],
    tmp_path: pathlib.Path,
    env_extra: dict[str, str] | None = None,
    *,
    api_key: str
    | None = "env-key-0000",  # 기본: 키 파일을 읽지 않게 한다. None이면 환경변수에서 뺀다
    packet: str = DEFAULT_PACKET,
    stdin: str | None = None,
) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in KEY_ENV_NAMES}
    if api_key is not None:
        env["EXAONE_API_KEY"] = api_key
    env.update(env_extra or {})
    packet_path = tmp_path / "packet.md"
    packet_path.write_text(packet)
    return subprocess.run(
        script_command(
            "--packet", str(packet_path), "--out", str(tmp_path / "out.md"), *args
        ),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        input=stdin,
    )


def request_body(handler) -> dict:
    assert handler.seen, "요청이 서버에 닿지 않았습니다"
    return json.loads(handler.seen[0]["body"])


def user_content(handler) -> str:
    body = request_body(handler)
    return next(m for m in body["messages"] if m["role"] == "user")["content"]


def test_sse_chunks_concat(tmp_path, server):
    """SSE 조각을 이어 붙여 결과 파일에 쓰는지."""
    base, handler = server
    handler.queue = [
        reply(
            [
                delta(text="첫 문단 "),
                delta(text="둘째 문단", finish="stop", usage={"reasoning_tokens": 7}),
            ]
        )
    ]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    text = (tmp_path / "out.md").read_text()
    assert "첫 문단 둘째 문단" in text


def test_output_file_format_with_default_model(tmp_path, server):
    """정상 종료 시 출력 파일이 `# EXAONE(<model>) 검토`, 빈 줄, 본문 순인지(기본 모델)."""
    base, handler = server
    handler.queue = [reply([delta(text="본문", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    lines = (tmp_path / "out.md").read_text().splitlines()
    assert lines[:3] == ["# EXAONE(k-exaone_v2.5) 검토", "", "본문"]


def test_env_model_reaches_request_and_output_first_line(tmp_path, server):
    """EXAONE_MODEL이 요청 본문의 model과 출력 첫 줄에 반영되는지."""
    base, handler = server
    handler.queue = [reply([delta(text="본문", finish="stop")])]
    result = run_script(
        [], tmp_path, {"EXAONE_BASE_URL": base, "EXAONE_MODEL": "k-exaone-test"}
    )
    assert result.returncode == 0, result.stderr
    assert request_body(handler)["model"] == "k-exaone-test"
    assert (tmp_path / "out.md").read_text().splitlines()[
        0
    ] == "# EXAONE(k-exaone-test) 검토"


def test_request_has_stream_effort_model(tmp_path, server):
    """요청 본문에 stream: true, reasoning_effort "high"(기본), 모델 이름이 들어가는지."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    body = request_body(handler)
    assert body["stream"] is True
    assert body["reasoning_effort"] == "high"
    assert body["model"] == "k-exaone_v2.5"
    assert any(m["role"] == "system" for m in body["messages"])


def test_request_body_has_temperature_max_tokens_two_messages(tmp_path, server):
    """요청 본문의 temperature가 0.2이고, max_tokens는 기본값이며, messages는 system·user 두 개뿐인지."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    body = request_body(handler)
    assert body["temperature"] == 0.2
    assert body["max_tokens"] == DEFAULT_MAX_TOKENS
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["system", "user"]
    assert body["messages"][0]["content"]  # system 메시지는 비어 있지 않다


def test_effort_flag_overrides_default(tmp_path, server):
    """--effort를 주면 기본 high를 덮어쓰는지."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(["--effort", "max"], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert request_body(handler)["reasoning_effort"] == "max"


def test_max_tokens_flag_sets_request_max_tokens(tmp_path, server):
    """--max-tokens 값이 요청 본문의 max_tokens에 들어가는지."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(["--max-tokens", "321"], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert request_body(handler)["max_tokens"] == 321


@pytest.mark.parametrize("value", ["0", "-1"])
def test_non_positive_max_tokens_is_rejected_before_send(tmp_path, server, value):
    """--max-tokens가 양수가 아니면 요청을 보내지 않고 거절하는지."""
    base, handler = server
    result = run_script(["--max-tokens", value], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode != 0
    assert "--max-tokens는 양수여야 합니다" in result.stderr
    assert not handler.seen


def test_request_goes_to_base_url_chat_completions(tmp_path, server):
    """요청이 {EXAONE_BASE_URL}/chat/completions로 가고 본문이 application/json인지."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert handler.seen[0]["path"] == "/v1/chat/completions"
    assert (
        handler.seen[0]["headers"]
        .get("Content-Type", "")
        .startswith("application/json")
    )


def test_retry_after_429(tmp_path, server):
    """429 한 번 뒤 200이면 재시도해 성공하는지."""
    base, handler = server
    handler.queue = [
        (429, {"Retry-After": "0"}, b'{"error": "rate limited"}'),
        reply([delta(text="재시도 성공", finish="stop")]),
    ]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert "재시도 성공" in (tmp_path / "out.md").read_text()
    assert len(handler.seen) == 2


def test_429_below_max_retries_then_success(tmp_path, server):
    """429가 MAX_RETRIES-1번 이어진 뒤 200이면 마지막 시도에서 성공하는지(요청은 MAX_RETRIES번)."""
    base, handler = server
    handler.queue = [RATE_LIMITED] * (MAX_RETRIES - 1)
    handler.queue.append(reply([delta(text="마지막에 성공", finish="stop")]))
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert "마지막에 성공" in (tmp_path / "out.md").read_text()
    assert len(handler.seen) == MAX_RETRIES


def test_429_max_retries_then_exits_1(tmp_path, server):
    """429가 MAX_RETRIES번 이어지면 그만두고 종료 코드 1. 요청은 정확히 MAX_RETRIES번.

    지금 코드는 마지막 시도의 429를 HTTP 오류로 알린다. 설계 §2의 "재시도 횟수 초과" 문구는
    429 경로에서는 찍히지 않으므로 여기서는 단언하지 않는다.
    """
    base, handler = server
    handler.queue = [RATE_LIMITED] * (MAX_RETRIES + 2)  # 남은 응답은 쓰이면 안 된다
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 1
    assert "EXAONE API 오류 HTTP 429" in result.stderr
    assert len(handler.seen) == MAX_RETRIES
    assert not (tmp_path / "out.md").exists()


@pytest.mark.parametrize("status", [401, 404, 500, 502, 503])
def test_non_429_status_is_not_retried(tmp_path, server, status):
    """429가 아닌 상태(4xx·5xx)는 재시도하지 않는다: 요청 한 번 뒤 종료 코드 1과 "EXAONE API 오류 HTTP <status>"."""
    base, handler = server
    handler.queue = [
        (status, {"Retry-After": "0"}, b'{"error": "boom"}')
    ] * 2  # 두 번째는 쓰이면 안 된다
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 1
    assert f"EXAONE API 오류 HTTP {status}" in result.stderr
    assert "boom" in result.stderr  # 응답 본문의 오류 내용이 함께 찍힌다
    assert len(handler.seen) == 1
    assert not (tmp_path / "out.md").exists()


def test_http_500_exits_1(tmp_path, server):
    """500이면 상태 코드를 stderr에 적고 종료 코드 1."""
    base, handler = server
    handler.queue = [(500, {}, b'{"error": "boom"}')]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 1
    assert "500" in result.stderr
    assert "boom" in result.stderr


def test_connection_refused_exits_1(tmp_path):
    """서버에 연결할 수 없으면 종료 코드 1과 "연결 실패"를 stderr에 적는지. 출력 파일은 만들지 않는다.

    닫힌 포트로 연결을 거절하게 한다. bind만 하고 듣지 않는 포트는 macOS에서 곧바로 거절되지
    않고 약 8초 뒤 시간 초과로 실패하므로 쓰지 않는다.
    """
    result = run_script(
        [], tmp_path, {"EXAONE_BASE_URL": f"http://127.0.0.1:{free_port()}/v1"}
    )
    assert result.returncode == 1
    assert "연결 실패" in result.stderr
    assert not (tmp_path / "out.md").exists()


def test_key_file_reads_only_exaone_line(tmp_path, server):
    """llm.env에 다른 키 줄이 있어도 EXAONE_API_KEY만 Authorization에 쓰이는지."""
    base, handler = server
    env_file = tmp_path / "llm.env"
    env_file.write_text(
        'OTHER_API_KEY=other-secret-111\nEXAONE_API_KEY="file-key-9999"\n'
        "THIRD_TOKEN=third-secret-333\n"
    )
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(
        [],
        tmp_path,
        {"EXAONE_BASE_URL": base, "LLM_ENV_FILE": str(env_file)},
        api_key=None,
    )
    assert result.returncode == 0, result.stderr
    assert handler.seen[0]["headers"].get("Authorization") == "Bearer file-key-9999"
    dumped = json.dumps(handler.seen)
    assert "other-secret-111" not in dumped and "third-secret-333" not in dumped


@pytest.mark.parametrize(
    "env_file_body",
    [None, "OTHER_API_KEY=other-secret-111\n"],
    ids=["env 파일 없음", "EXAONE 줄 없는 env 파일"],
)
def test_missing_key_exits_1_without_sending(tmp_path, server, env_file_body):
    """환경변수에도 env 파일에도 EXAONE_API_KEY가 없으면 종료 코드 1과 "EXAONE_API_KEY가 없습니다".

    요청은 하지 않고, env 파일에 든 다른 키의 값은 출력하지 않는다.
    """
    base, handler = server
    env_file = tmp_path / "llm.env"
    if env_file_body is not None:
        env_file.write_text(env_file_body)
    result = run_script(
        [],
        tmp_path,
        {"EXAONE_BASE_URL": base, "LLM_ENV_FILE": str(env_file)},
        api_key=None,
    )
    assert result.returncode == 1
    assert "EXAONE_API_KEY가 없습니다" in result.stderr
    assert "other-secret-111" not in result.stderr
    assert not handler.seen


def test_env_key_beats_file(tmp_path, server):
    """환경 변수 EXAONE_API_KEY가 있으면 키 파일보다 우선하는지."""
    base, handler = server
    env_file = tmp_path / "llm.env"
    env_file.write_text("EXAONE_API_KEY=file-key-9999\n")
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(
        [],
        tmp_path,
        {
            "EXAONE_BASE_URL": base,
            "LLM_ENV_FILE": str(env_file),
            "EXAONE_API_KEY": "env-key-4242",
        },
    )
    assert result.returncode == 0, result.stderr
    assert handler.seen[0]["headers"].get("Authorization") == "Bearer env-key-4242"


def test_attached_file_gets_line_numbers(tmp_path, server):
    """첨부 파일에 줄 번호가 붙는지."""
    base, handler = server
    target = tmp_path / "code.py"
    target.write_text("alpha\nbeta\n")
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script([str(target)], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    content = user_content(handler)
    assert "   1  alpha" in content
    assert "   2  beta" in content
    assert "code.py" in content


def test_diff_bundle_includes_git_diff(tmp_path, server):
    """--diff를 주면 git diff <기준>..HEAD가 줄 번호와 함께 묶이는지."""
    base, handler = server
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (repo / "a.txt").write_text("one\n")
    git("add", ".")
    git("commit", "-qm", "first")
    (repo / "a.txt").write_text("one\ntwo\n")
    git("add", ".")
    git("commit", "-qm", "second")
    base_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD~1"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(
        ["--diff", str(repo), base_sha], tmp_path, {"EXAONE_BASE_URL": base}
    )
    assert result.returncode == 0, result.stderr
    content = user_content(handler)
    assert f"git diff {base_sha}..HEAD" in content
    assert "+two" in content


def test_stdin_input_gets_line_numbers(tmp_path, server):
    """--stdin-label을 주면 표준 입력이 그 이름과 줄 번호로 묶이는지."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(
        ["--stdin-label", "git diff main..."],
        tmp_path,
        {"EXAONE_BASE_URL": base},
        stdin="+one\n-two\n",
    )
    assert result.returncode == 0, result.stderr
    content = user_content(handler)
    assert "===== git diff main... (줄 번호 포함) =====" in content
    assert "   1  +one" in content
    assert "   2  -two" in content


@pytest.mark.parametrize(
    ("packet_chars", "max_tokens"),
    [
        (CONTEXT_LIMIT, None),
        (CONTEXT_LIMIT - DEFAULT_MAX_TOKENS + 1, None),
        (10, CONTEXT_LIMIT),
    ],
    ids=[
        "입력이 상한 초과",
        "입력+기본 max_tokens가 상한 초과",
        "max_tokens만으로 상한 초과",
    ],
)
def test_input_over_context_limit_exits_1_without_sending(
    tmp_path, server, packet_chars, max_tokens
):
    """입력 글자 수 + max_tokens가 상한을 넘으면 요청을 보내지 않고 종료 코드 1."""
    base, handler = server
    args = ["--max-tokens", str(max_tokens)] if max_tokens else []
    result = run_script(
        args, tmp_path, {"EXAONE_BASE_URL": base}, packet="x" * packet_chars
    )
    assert result.returncode == 1
    assert "입력이 너무 깁니다" in result.stderr
    assert not handler.seen
    assert not (tmp_path / "out.md").exists()


def test_input_at_context_limit_is_sent(tmp_path, server):
    """입력 글자 수 + max_tokens가 상한과 같으면(경계) 거르지 않고 요청을 보낸다."""
    base, handler = server
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    packet = "x" * (CONTEXT_LIMIT - DEFAULT_MAX_TOKENS)
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base}, packet=packet)
    assert result.returncode == 0, result.stderr
    assert len(handler.seen) == 1


def test_finish_length_warns(tmp_path, server):
    """finish_reason이 length면 경고를 stderr에 남기는지."""
    base, handler = server
    handler.queue = [reply([delta(text="잘린 답", finish="length")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert "잘렸" in result.stderr


def test_empty_data_lines_ignored(tmp_path, server):
    """SSE 스트림의 빈 data: 줄은 건너뛰는지."""
    base, handler = server
    body = b"data: \n\n" + sse([delta(text="빈 줄 무시 후 본문", finish="stop")])
    handler.queue = [(200, {}, body)]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert "빈 줄 무시 후 본문" in (tmp_path / "out.md").read_text()


def test_secret_attachment_blocks_send(tmp_path, server):
    """가짜 키가 든 첨부는 전송하지 않고 종료 코드 3. stderr에는 값이 없어야 한다."""
    base, handler = server
    leak = tmp_path / "notes.md"
    leak.write_text("첫 줄\nGITHUB_TOKEN=ghp_0123456789abcdefghijklmnop\n셋째 줄\n")
    result = run_script([str(leak)], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 3
    assert "ghp_0123456789" not in result.stderr  # 값은 출력하지 않음
    assert str(leak) in result.stderr  # 어느 입력인지
    assert ":2" in result.stderr  # 몇 번째 줄인지
    assert not handler.seen  # 전송도 하지 않음


def test_allow_secret_like_sends(tmp_path, server):
    """--allow-secret-like면 비밀값 검사를 건너뛰고 전송한다."""
    base, handler = server
    leak = tmp_path / "notes.md"
    leak.write_text("GITHUB_TOKEN=ghp_0123456789abcdefghijklmnop\n")
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script(
        ["--allow-secret-like", str(leak)], tmp_path, {"EXAONE_BASE_URL": base}
    )
    assert result.returncode == 0, result.stderr
    assert "ghp_0123456789" in user_content(handler)


def test_plain_words_do_not_block(tmp_path, server):
    """일반 단어(token, password)나 짧은 값만으로는 검사에 걸리지 않는다."""
    base, handler = server
    doc = tmp_path / "doc.md"
    doc.write_text("token과 password라는 단어가 든 보통 문서\nMY_TOKEN=short\n")
    handler.queue = [reply([delta(text="ok", finish="stop")])]
    result = run_script([str(doc)], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert handler.seen


def retry_lines(stderr: str) -> list[str]:
    """stderr에서 '재시도'로 시작하는 줄만 모은다."""
    return [line for line in stderr.splitlines() if line.startswith("재시도")]


def test_summary_line_reports_reasoning_tokens(tmp_path, server):
    """1: completion_tokens_details.reasoning_tokens가 요약 줄의 토큰 수다(출력 토큰 900은 아니다)."""
    base, handler = server
    usage = {
        "completion_tokens": 900,
        "completion_tokens_details": {"reasoning_tokens": 77},
    }
    handler.queue = [reply([delta(text="본문", finish="stop", usage=usage)])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert "토큰 77" in result.stderr
    assert "토큰 900" not in result.stderr


def test_summary_line_says_unknown_without_details(tmp_path, server):
    """2: usage에 completion_tokens_details가 없으면 '토큰 알 수 없음'."""
    base, handler = server
    handler.queue = [
        reply([delta(text="본문", finish="stop", usage={"completion_tokens": 900})])
    ]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert "토큰 알 수 없음" in result.stderr
    assert "토큰 900" not in result.stderr


def test_retry_line_reports_one_line_without_response_body(tmp_path, server):
    """3: 429 한 번 뒤 성공 → 재시도 줄이 정확히 한 줄. 응답 본문('rate limited')은 없다."""
    base, handler = server
    handler.queue = [RATE_LIMITED, reply([delta(text="본문", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert retry_lines(result.stderr) == [
        "재시도 1/5: RateLimitError, 0.0초 뒤 다시 보냅니다"
    ]
    assert "rate limited" not in result.stderr


def test_no_retry_line_when_first_attempt_succeeds(tmp_path, server):
    """4: 재시도 없이 성공하면 '재시도'로 시작하는 줄이 없다."""
    base, handler = server
    handler.queue = [reply([delta(text="본문", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": base})
    assert result.returncode == 0, result.stderr
    assert retry_lines(result.stderr) == []


def test_connection_refused_fails_fast_without_retry(tmp_path):
    """5: 연결 실패는 재시도하지 않는다 — 종료 코드 1, '연결 실패', 재시도 줄 없음, 10초 미만.

    재시도했다면 대기만 2+4+8+16=30초라, 10초 상한으로 재시도 여부가 드러난다.
    """
    started = time.monotonic()
    result = run_script(
        [], tmp_path, {"EXAONE_BASE_URL": f"http://127.0.0.1:{free_port()}/v1"}
    )
    elapsed_s = time.monotonic() - started
    assert result.returncode == 1
    assert "연결 실패" in result.stderr
    assert retry_lines(result.stderr) == []
    assert elapsed_s < 10, f"{elapsed_s:.1f}초 걸림"


def test_base_url_trailing_slash_still_reaches_chat_completions(tmp_path, server):
    """6: EXAONE_BASE_URL 끝에 '/'가 붙어도 요청은 /v1/chat/completions로 간다."""
    base, handler = server
    handler.queue = [reply([delta(text="본문", finish="stop")])]
    result = run_script([], tmp_path, {"EXAONE_BASE_URL": f"{base}/"})
    assert result.returncode == 0, result.stderr
    assert handler.seen[0]["path"] == "/v1/chat/completions"


def test_script_pins_013_and_drops_workaround_imports():
    """7: llm-adapters-v0.1.3에 고정돼 있고 우회 코드(logging·dataclasses import,
    오류 클래스 이름 직접 꺼내기)가 없다(정적 확인)."""
    source = SCRIPT.read_text()
    assert "llm-adapters-v0.1.3" in source
    assert "event.error_kind" in source
    assert "type(event.error).__name__" not in source
    assert "import logging" not in source
    assert "from dataclasses import" not in source
