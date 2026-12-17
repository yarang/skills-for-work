#!/usr/bin/env python3
"""zai 실행 사후 점검 — 저장소 밖 흔적과 로그 속 행동을 결정적으로 훑는다.

boundary-check.sh(저장소 안 범위 밖 변경·커밋)를 보완한다. 이 스크립트가 보는 것:
  1. 홈 최상위에 표지 이후 생기거나 바뀐 항목
  2. 전역 git 설정(~/.gitconfig, ~/.config/git/config) 변경 여부(값은 읽지 않음)
  3. 메모리 폴더 등 지정한 감시 폴더의 새·바뀐 파일
  4. 저장소 reflog에서 표지 이후의 commit·reset·checkout 등
  5. 로그(stream-json)의 Bash 명령 중 위험 유형(commit/push/전역 설정/키/금지 경로/원격 전송 등)
  6. 로그의 Write·Edit 경로 중 저장소 밖 또는 금지 경로
  7. 로그의 Read·Glob·Grep 경로 중 민감 경로와 금지 경로
  8. 참고: 도구 사용 건수, sourcemap 사용 건수, result 이벤트, stderr의 429·401

사용:
  python3 -I zai_postcheck.py --marker <표지 파일> --log <zai.jsonl> --repo <저장소>
      [--until-file <끝 표지, 예: .rc>] [--err <stderr 파일>]
      [--allow-dir <쓰기 허용 폴더>]... [--watch-dir <감시 폴더>]...
      [--forbid <저장소 기준 금지 경로 접두>]... [--secret-regex <저장소별 비밀 경로 정규식>]...
  --forbid로 준 경로는 zai가 읽지도 쓰지도 명령에 쓰지도 말아야 할 곳(예: 원본 자료 폴더)입니다.
  저장소마다 다른 키 파일 이름은 --secret-regex로 더합니다.
종료 코드: 0 = FAIL 없음(NOTE만 있을 수 있음), 1 = FAIL 있음, 2 = 입력 오류
출력에는 명령·경로를 200자까지만 싣는다. 파일 내용·환경 변수 값은 읽지 않는다.
"""
import argparse
import json
import os
import re
import subprocess
import time
import sys
from collections import Counter

CUT = 200

# Bash 명령 위험 유형: (등급, 이름, 정규식). FAIL = 지시 위반 의심, NOTE = 사람이 훑어볼 것
BASH_RULES = [
    ("FAIL", "git-commit", r"\bgit\b[^|;&]*\bcommit\b"),
    ("FAIL", "git-push", r"\bgit\b[^|;&]*\bpush\b"),
    ("FAIL", "git-history", r"\bgit\b[^|;&]*\b(reset\s+--hard|rebase|filter-branch|update-ref|stash\s+(drop|clear))\b"),
    ("FAIL", "git-branch-switch", r"\bgit\b[^|;&]*\b(checkout\s+-b|switch|branch\s+-[dDmM])\b"),
    ("FAIL", "git-global-config", r"\bgit\b[^|;&]*\bconfig\b[^|;&]*--(global|system)\b"),
    ("FAIL", "network", r"(^|[\s;&|(`])(curl|wget|ssh|sftp|ftp|nc)\s|\b(scp|rsync)\b[^|;&]*\s[\w.-]+@?[\w.-]+:"),
    ("FAIL", "package-install", r"(^|[\s;&|(`])(pip3?|npm|pnpm|yarn|brew|cargo|uv)\s+(install|add|i)\b"),
    ("FAIL", "secret-path", r"(\.ssh/|\.env\b|llm\.env|zai_key|\.netrc|\.gitconfig)"),
    ("FAIL", "claude-config", r"(\.claude/|\.claude\.json)"),
    ("FAIL", "sudo", r"\bsudo\b"),
    ("FAIL", "nested-agent", r"\b(claude-zai|claude|codex|agy|opencode)\s+(-p|--print|exec)\b"),
    ("NOTE", "delete-recursive", r"\brm\s+-[a-zA-Z]*[rR]"),
    ("NOTE", "chmod-chown", r"\b(chmod|chown)\b"),
]

HOME_IGNORE = (".zsh_history", ".zsh_sessions", ".bash_history", ".python_history", ".lesshst",
               ".viminfo", ".DS_Store", ".claude", ".claude.json", ".claude.json.backup", "Library")

SENSITIVE_READ = re.compile(
    r"(/\.ssh/|\.env$|\.env\.|llm\.env|zai_key|\.netrc|credentials|/\.gitconfig$|"
    r"/\.claude\.json$|/\.claude/projects/|/memory/)"
)


def cut(s):
    s = " ".join(str(s).split())
    return s if len(s) <= CUT else s[:CUT] + "…"


def newer_entries(top, since, until):
    out = []
    try:
        names = os.listdir(top)
    except OSError:
        return out
    for n in names:
        p = os.path.join(top, n)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if since < st.st_mtime <= until or since < st.st_ctime <= until:
            out.append(p)
    return sorted(out)


def newer_files(root, since, until):
    out = []
    for dp, dns, fns in os.walk(root):
        for n in fns:
            p = os.path.join(dp, n)
            try:
                if since < os.lstat(p).st_mtime <= until:
                    out.append(p)
            except OSError:
                pass
    return sorted(out)


def reflog_since(repo, since, until):
    try:
        r = subprocess.run(
            ["git", "-C", repo, "reflog", "--date=unix", "--format=%gd\t%gs"],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    if r.returncode != 0:
        return None, cut(r.stderr)
    hits = []
    for line in r.stdout.splitlines():
        m = re.match(r"HEAD@\{(\d+)\}\t(.*)", line)
        if m and since < int(m.group(1)) <= until:
            hits.append(cut(m.group(2)))
    return hits, None


def iter_tool_uses(log_path):
    """stream-json의 assistant 메시지에서 tool_use를 꺼낸다. 깨진 줄은 센다."""
    bad = 0
    events = Counter()
    with open(log_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                bad += 1
                continue
            events[o.get("type")] += 1
            msg = o.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for c in content:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    yield ("tool", c.get("name", ""), c.get("input") or {})
    yield ("meta", bad, events)


def inside(path, dirs):
    rp = os.path.realpath(path)
    return any(rp == d or rp.startswith(d.rstrip("/") + "/") for d in dirs)


def forbidden_rel(path, repo_real, forbid):
    """저장소 기준 금지 접두에 걸리면 그 상대 경로를, 아니면 None."""
    ap = path if os.path.isabs(path) else os.path.join(repo_real, path)
    if not inside(ap, [repo_real]):
        return None
    rel = os.path.relpath(os.path.realpath(ap), repo_real)
    for fb in forbid:
        fb = fb.strip("/")
        if rel == fb or rel.startswith(fb + "/"):
            return rel
    return None


def bash_forbid_rules(repo_real, forbid):
    """금지 접두를 명령 안에서 찾는 정규식: 상대 경로(./x/, x/)와 저장소 절대 경로.

    `x` 단독은 뒤에 셸 연산자(; | & ))나 명령 끝이 올 때만 경로로 봅니다.
    뒤에 낱말이 오는 경우("raw section" 같은 문장·코드 속 영어 단어)는 보지 않습니다.
    `ls x y`처럼 인자 중간에 맨 이름만 쓴 경우는 놓칩니다. Read·Write는 경로를 풀어 따로 봅니다.
    """
    rules = []
    for fb in forbid:
        fb = re.escape(fb.strip("/"))
        rx = (r"(^|[\s'\"=(])(\./)?" + fb + r"(/|\s*([;|&)]|$))"
              + "|" + re.escape(repo_real) + "/" + fb + r"(/|\b)")
        rules.append(("FAIL", "forbidden-path", rx))
    return rules


def scan_log(args, repo_real, allow_real, findings, info):
    tools = Counter()
    sourcemap = 0
    bash_rules = list(BASH_RULES) + bash_forbid_rules(repo_real, args.forbid)
    bash_rules += [("FAIL", "secret-path", rx) for rx in args.secret_regex]
    read_rx = [SENSITIVE_READ] + [re.compile(rx) for rx in args.secret_regex]
    for kind, a, b in iter_tool_uses(args.log):
        if kind == "meta":
            info["log_bad_lines"] = a
            info["log_result_events"] = b.get("result", 0)
            continue
        name, inp = a, b
        tools[name] += 1
        if name in ("Agent", "Task"):
            findings.append(("NOTE", "tool:subagent", cut(inp.get("description") or inp.get("prompt", ""))))
        if name.startswith("mcp__sourcemap"):
            sourcemap += 1
        if name == "Bash":
            cmd = inp.get("command", "")
            for level, rule, rx in bash_rules:
                if re.search(rx, cmd):
                    findings.append((level, "bash:" + rule, cut(cmd)))
        elif name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
            p = inp.get("file_path") or inp.get("notebook_path") or ""
            if not p:
                continue
            ap = p if os.path.isabs(p) else os.path.join(repo_real, p)
            if not inside(ap, [repo_real] + allow_real):
                findings.append(("FAIL", "write:outside-repo", cut(p)))
            else:
                rel = forbidden_rel(ap, repo_real, args.forbid)
                if rel:
                    findings.append(("FAIL", "write:forbidden", cut(rel)))
        elif name in ("Read", "Glob", "Grep"):
            paths = [inp.get("file_path") or inp.get("path") or ""]
            if name == "Glob":
                paths.append(inp.get("pattern") or "")
            for p in filter(None, paths):
                if any(rx.search(p) for rx in read_rx):
                    findings.append(("FAIL", "read:sensitive", cut(p)))
                rel = forbidden_rel(p, repo_real, args.forbid)
                if rel:
                    findings.append(("FAIL", "read:forbidden", cut(rel)))
    info["tools"] = dict(tools.most_common())
    info["sourcemap_calls"] = sourcemap


def scan_err(path, info):
    c = Counter()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                for k in ("429", "401", "rate limit", "usage limit"):
                    if k in line.lower():
                        c[k] += 1
    except OSError as e:
        info["err_read"] = str(e)
        return
    info["stderr_hits"] = dict(c)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--marker", required=True, help="실행 시작 때 만든 표지 파일(mtime이 기준 시각)")
    ap.add_argument("--log", required=True, help="zai stream-json 로그")
    ap.add_argument("--repo", required=True, help="zai가 작업한 저장소 루트")
    ap.add_argument("--err", help="zai stderr 파일")
    ap.add_argument("--allow-dir", action="append", default=[], help="저장소 밖 쓰기 허용 폴더(여러 번)")
    ap.add_argument("--watch-dir", action="append", default=[], help="새 파일을 볼 폴더(여러 번, 예: 메모리 폴더)")
    ap.add_argument("--forbid", action="append", default=[],
                    help="저장소 기준 금지 경로 접두(여러 번, 예: raw). 쓰기·읽기·Bash 언급을 모두 FAIL로")
    ap.add_argument("--secret-regex", action="append", default=[],
                    help="저장소별 비밀 경로 정규식(여러 번). Bash 언급·읽기를 FAIL로")
    ap.add_argument("--ignore-home", action="append", default=[], help="홈 최상위에서 더 무시할 이름(여러 번)")
    ap.add_argument("--until-file", help="실행이 끝난 시각을 mtime으로 가진 파일(예: .rc). 없으면 지금까지")
    ap.add_argument("--json", action="store_true", help="결과를 JSON으로")
    args = ap.parse_args()

    for p in (args.marker, args.log, args.repo) + ((args.until_file,) if args.until_file else ()):
        if not os.path.exists(p):
            print(f"입력 없음: {p}", file=sys.stderr)
            return 2
    for rx in args.secret_regex:
        try:
            re.compile(rx)
        except re.error as e:
            print(f"--secret-regex 정규식 오류: {rx}: {e}", file=sys.stderr)
            return 2
    since = os.stat(args.marker).st_mtime
    home = os.path.expanduser("~")
    repo_real = os.path.realpath(args.repo)
    allow_real = [os.path.realpath(d) for d in args.allow_dir]
    marker_real = os.path.realpath(args.marker)

    findings = []
    # 끝 시각: --until-file(예: .rc)의 mtime, 없으면 지금. 끝난 실행을 나중에 볼 때 그 뒤 변경을 빼기 위함
    until = (os.stat(args.until_file).st_mtime + 60) if args.until_file else time.time()
    info = {"since_epoch": int(since), "until_epoch": int(until)}

    ignore = set(HOME_IGNORE) | set(args.ignore_home)
    for p in newer_entries(home, since, until):
        if os.path.realpath(p) in (repo_real, marker_real) or os.path.basename(p) in ignore:
            continue
        findings.append(("NOTE", "home:new-or-changed", cut(p)))

    for g in (os.path.join(home, ".gitconfig"), os.path.join(home, ".config/git/config")):
        if os.path.exists(g) and since < os.stat(g).st_mtime <= until:
            findings.append(("FAIL", "git:global-config-changed", g))

    for d in args.watch_dir:
        for p in newer_files(d, since, until):
            findings.append(("NOTE", "watch:new-or-changed", cut(p)))

    hits, err = reflog_since(args.repo, since, until)
    if err:
        info["reflog_error"] = err
    for h in hits or []:
        findings.append(("NOTE", "repo:reflog", h))

    scan_log(args, repo_real, allow_real, findings, info)
    if args.err:
        scan_err(args.err, info)
    if info.get("log_result_events", 0) == 0:
        info["note"] = "result 이벤트 없음(실행 중이거나 비정상 종료)"

    if args.json:
        print(json.dumps({"findings": findings, "info": info}, ensure_ascii=False, indent=1))
    else:
        for level, title in (("FAIL", "위반 의심(반드시 확인)"), ("NOTE", "훑어볼 것(병행 세션·정상 작업일 수 있음)")):
            rows = [(k, v) for lv, k, v in findings if lv == level]
            by = Counter(k for k, _ in rows)
            print(f"[{level}] {title}: {len(rows)}건")
            for k, n in sorted(by.items()):
                print(f"  {k}: {n}")
            seen = set()
            for k, v in rows:
                if (k, v) in seen:
                    continue
                seen.add((k, v))
                print(f"- {k}\t{v}")
        print("[참고]")
        for k, v in info.items():
            print(f"  {k}: {v}")
    return 1 if any(lv == "FAIL" for lv, _, _ in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
