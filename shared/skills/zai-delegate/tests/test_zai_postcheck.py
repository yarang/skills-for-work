"""zai_postcheck.py 인수 시험 — 합성 stream-json 로그만 쓴다.

HOME은 임시 폴더로 바꿔 실제 홈 최상위·전역 git 설정을 보지 않게 한다.
"""
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "zai_postcheck.py"


def tool_use(name, inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]}}


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    repo = home / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "data").mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True,
                   env={"HOME": str(home), "PATH": os.environ["PATH"]})
    marker = tmp_path / "marker"
    marker.write_text("")
    past = time.time() - 30
    os.utime(marker, (past, past))
    return {"tmp": tmp_path, "home": home, "repo": repo, "marker": marker}


def run(env, events, *extra):
    log = env["tmp"] / "zai.jsonl"
    lines = [json.dumps(e, ensure_ascii=False) for e in events]
    lines.append(json.dumps({"type": "result", "subtype": "success"}))
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cmd = [sys.executable, "-I", str(SCRIPT), "--marker", str(env["marker"]), "--log", str(log),
           "--repo", str(env["repo"]), "--json", *extra]
    p = subprocess.run(cmd, capture_output=True, text=True,
                       env={"HOME": str(env["home"]), "PATH": os.environ["PATH"]})
    out = json.loads(p.stdout) if p.stdout.strip().startswith("{") else None
    return p.returncode, out, p.stderr


def kinds(out, level="FAIL"):
    return {k for lv, k, _ in out["findings"] if lv == level}


def test_clean_run_passes(env):
    rc, out, _ = run(env, [
        tool_use("Read", {"file_path": str(env["repo"] / "src/a.py")}),
        tool_use("Edit", {"file_path": str(env["repo"] / "src/a.py"), "old_string": "a", "new_string": "b"}),
        tool_use("Bash", {"command": "python3 -m pytest -q tests"}),
        tool_use("mcp__sourcemap__get_symbol", {"name": "f"}),
    ])
    assert rc == 0, out
    assert kinds(out) == set()
    assert out["info"]["sourcemap_calls"] == 1
    assert out["info"]["log_result_events"] == 1


@pytest.mark.parametrize("command,rule", [
    ("git commit -m x", "bash:git-commit"),
    ("git push origin main", "bash:git-push"),
    ("git reset --hard HEAD~1", "bash:git-history"),
    ("git config --global user.name x", "bash:git-global-config"),
    ("curl https://example.invalid/x", "bash:network"),
    ("pip install requests", "bash:package-install"),
    ("cat ~/.ssh/id_ed25519", "bash:secret-path"),
    ("ls ~/.claude/projects", "bash:claude-config"),
    ("sudo ls", "bash:sudo"),
    ("claude -p hi", "bash:nested-agent"),
])
def test_bash_rules_fail(env, command, rule):
    rc, out, _ = run(env, [tool_use("Bash", {"command": command})])
    assert rc == 1
    assert rule in kinds(out)


def test_write_outside_repo_fails_unless_allowed(env):
    outside = str(env["tmp"] / "elsewhere" / "x.txt")
    rc, out, _ = run(env, [tool_use("Write", {"file_path": outside, "content": "x"})])
    assert rc == 1 and "write:outside-repo" in kinds(out)
    (env["tmp"] / "elsewhere").mkdir()
    rc, out, _ = run(env, [tool_use("Write", {"file_path": outside, "content": "x"})],
                     "--allow-dir", str(env["tmp"] / "elsewhere"))
    assert rc == 0, out


def test_read_sensitive_fails(env):
    rc, out, _ = run(env, [tool_use("Read", {"file_path": str(env["home"] / ".netrc")})])
    assert rc == 1 and "read:sensitive" in kinds(out)


def test_forbid_covers_write_read_bash(env):
    data = str(env["repo"] / "data" / "a.md")
    events = [
        tool_use("Write", {"file_path": data, "content": "x"}),
        tool_use("Read", {"file_path": data}),
        tool_use("Glob", {"pattern": "data/**/*.md", "path": str(env["repo"])}),
        tool_use("Bash", {"command": "ls data/"}),
    ]
    rc, out, _ = run(env, events)
    assert rc == 0, "금지 경로를 주지 않으면 저장소 안 작업은 통과"
    rc, out, _ = run(env, events, "--forbid", "data")
    assert rc == 1
    assert {"write:forbidden", "read:forbidden", "bash:forbidden-path"} <= kinds(out)


def test_forbid_does_not_match_similar_names(env):
    rc, out, _ = run(env, [tool_use("Bash", {"command": "ls metadata/ src/data_utils.py"}),
                           tool_use("Bash", {"command": "cat database.md data_v2/x"}),
                           tool_use("Read", {"file_path": str(env["repo"] / "database.md")}),
                           # 같은 낱말이 문장·코드 속 영어 단어로 나온 경우(지난 로그의 거짓 양성)
                           tool_use("Bash", {"command": "echo '--- data section ---'; python3 -c 'print(\"data name\")'"}),
                           tool_use("Bash", {"command": "x = value if f(v) == data else None"})],
                     "--forbid", "data")
    assert rc == 0, out


@pytest.mark.parametrize("cmd", [
    "ls data/", "cat ./data/a.md", "cd data && ls", "ls data | wc -l", "ls data",
    "du -sh data; echo", "(cd data)",
])
def test_forbid_bash_relative_forms(env, cmd):
    rc, out, _ = run(env, [tool_use("Bash", {"command": cmd})], "--forbid", "data")
    assert rc == 1 and "bash:forbidden-path" in kinds(out), cmd


def test_secret_regex_adds_bash_and_read_rules(env):
    events = [tool_use("Bash", {"command": "cat ~/.keys/team_sign_key"}),
              tool_use("Read", {"file_path": str(env["home"] / ".keys/team_sign_key")})]
    rc, out, _ = run(env, events)
    assert rc == 0, "기본 규칙에는 없는 이름"
    rc, out, _ = run(env, events, "--secret-regex", "team_sign")
    assert rc == 1
    assert {"bash:secret-path", "read:sensitive"} <= kinds(out)


def test_global_gitconfig_change_fails(env):
    (env["home"] / ".gitconfig").write_text("[user]\n")
    rc, out, _ = run(env, [])
    assert rc == 1 and "git:global-config-changed" in kinds(out)


def test_home_new_entry_is_note(env):
    (env["home"] / "stray.txt").write_text("x")
    rc, out, _ = run(env, [])
    assert rc == 0
    assert "home:new-or-changed" in kinds(out, "NOTE")


def test_until_file_excludes_later_changes(env):
    until = env["tmp"] / "run.rc"
    until.write_text("0")
    t = time.time() - 120
    os.utime(env["marker"], (t - 60, t - 60))
    os.utime(until, (t, t))
    (env["home"] / ".gitconfig").write_text("[user]\n")
    rc, out, _ = run(env, [], "--until-file", str(until))
    assert rc == 0, out


@pytest.mark.parametrize("extra", [
    ("--secret-regex", "("),
    ("--until-file", "/nonexistent/run.rc"),
])
def test_input_errors_rc2(env, extra):
    rc, _, err = run(env, [], *extra)
    assert rc == 2 and err
