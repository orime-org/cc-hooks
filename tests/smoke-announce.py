#!/usr/bin/env python3
"""Smoke test for the collaboration rules on both platforms.

Run: python3 tests/smoke-announce.py

Claude Code calls the hook with no argument; Codex calls it with `codex`
(watcher/hooks/codex-hooks.json). Claude Code emits the current shared spec
verbatim. The Codex output is the same spec with Codex tool names, is empty
for spawned subagents, and carries the previous Stop hook's status text once.

The rules live in two places: the hook injects the ones every conversation
needs, and the watcher:coding skill holds the rest.
"""
import json
import os
import re
import subprocess
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
HOOK = os.path.join(ROOT, "watcher", "hooks", "announce-intent.sh")
CODING_SKILL = os.path.join(ROOT, "watcher", "skills", "coding", "SKILL.md")
HANDOFF_HEADER = "上一轮结束时 Stop hook 的输出："

failures = []
checks = 0


def check(name, ok, detail=""):
    global checks
    checks += 1
    if not ok:
        failures.append(f"{name}: {detail}")


def run(args, stdin, plugin_data):
    env = {**os.environ, "PLUGIN_DATA": plugin_data}
    return subprocess.run(["bash", HOOK, *args], input=json.dumps(stdin), capture_output=True, text=True, env=env)


def write_pending(plugin_data, session, text, age_days=0):
    d = os.path.join(plugin_data, "pending-stop")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, session + ".txt")
    with open(path, "w") as f:
        f.write(text)
    if age_days:
        old = time.time() - age_days * 86400
        os.utime(path, (old, old))
    return path


with open(HOOK) as source:
    shared_spec = re.search(r"cat <<'EOF'\n(.*?)\nEOF", source.read(), re.S).group(1) + "\n"
coding = open(CODING_SKILL).read() if os.path.isfile(CODING_SKILL) else ""
root_stdin = {"session_id": "sess-1", "prompt": "x", "hook_event_name": "UserPromptSubmit"}

# A. Claude Code emits the current shared spec verbatim and preserves handoff files.
data = tempfile.mkdtemp()
pending = write_pending(data, "sess-1", "STATUS_FOR_CODEX")
cc = run([], root_stdin, data)
check("A1 Claude Code emits the current shared spec verbatim", cc.stdout == shared_spec,
      f"len spec={len(shared_spec)} now={len(cc.stdout)}")
check("A2 Claude Code leaves the handoff file alone", os.path.exists(pending))

# B. Codex output: same spec, Codex names, no Claude Code names.
data = tempfile.mkdtemp()
cx = run(["codex"], root_stdin, data).stdout
for banned in ("workflow", "TaskCreate", "TaskUpdate", "WebSearch", "AskUserQuestion", "CLAUDE.md", "/watcher:"):
    check(f"B1 Codex output has no {banned!r}", banned not in cx)
for wanted in ("联网搜索", "request_user_input", "AGENTS.md", "`watcher:coding` skill"):
    check(f"B2 Codex output has {wanted!r}", wanted in cx)
check("B3 Codex output keeps every spec line", cx.count("\n") == shared_spec.count("\n"),
      f"lines spec={shared_spec.count(chr(10))} codex={cx.count(chr(10))}")
check("B4 Codex output without a handoff carries no handoff header", HANDOFF_HEADER not in cx)
check("B5 Codex asks its current user after normal investigation remains inconclusive",
      "正常查证后仍无法确定的，询问当前用户并按答复处理" in cx)
check("B7 Codex injection leaves commit-directory parsing to the coding skill", "提交目录解析" not in cx)
check("B6 Claude Code retains its shared rule", "正常查证后仍无法确定的" not in cc.stdout)

# C. A spawned subagent gets nothing and does not touch the root's handoff file (same session_id).
data = tempfile.mkdtemp()
pending = write_pending(data, "sess-1", "STATUS_FOR_ROOT")
sub = run(["codex"], {**root_stdin, "agent_id": "child-1", "agent_type": "default"}, data)
check("C1 subagent prompt prints nothing", sub.stdout == "", f"stdout={sub.stdout[:80]!r}")
check("C2 subagent prompt leaves the handoff file", os.path.exists(pending))

# D. The next root prompt appends the whole status text after the spec and deletes the file.
status = "📊 现在 UTC 2026-10-22 08:00:00\n\n🧹 清进程：…\n\n🔕 audit 已关，已连续 3 轮未 audit"
pending = write_pending(data, "sess-1", status)
root = run(["codex"], root_stdin, data).stdout
check("D1 root prompt starts with the spec", root.startswith(cx), "spec body changed")
check("D2 root prompt ends with header + full status", root.endswith(HANDOFF_HEADER + "\n" + status + "\n"),
      f"tail={root[-120:]!r}")
check("D3 handoff file is deleted after use", not os.path.exists(pending))
again = run(["codex"], root_stdin, data).stdout
check("D4 the status is delivered once", HANDOFF_HEADER not in again)

# E. Files older than 7 days are removed; fresh files of other sessions stay.
data = tempfile.mkdtemp()
old = write_pending(data, "sess-old", "OLD", age_days=8)
fresh = write_pending(data, "sess-other", "FRESH")
run(["codex"], root_stdin, data)
check("E1 a handoff file older than 7 days is removed", not os.path.exists(old))
check("E2 a fresh handoff file of another session stays", os.path.exists(fresh))

# F. Without PLUGIN_DATA the spec still goes out.
p = run(["codex"], root_stdin, "")
check("F1 empty PLUGIN_DATA still prints the spec", p.returncode == 0 and p.stdout == cx, f"rc={p.returncode}")

# G. The coding skill carries the agreed task-summary contract.
section = re.search(r"2\.4任务收尾\n(.*?)\n#* ?3\.通用工作规程", coding, re.S)
check("G1 the coding skill has the task-summary section", section is not None)
summary = section.group(1) if section else ""
for field in ("当前任务≤20字", "当前任务的阶段≤20字（先写流水线步骤，再写轮次或状态）", "工作纪律自评≤30字"):
    check(f"G2 the task summary keeps {field}", field in summary)
check("G3 the task summary is limited to concrete work",
      "本轮推进设计、实现、审查、测试、文档同步等工作时" in summary and "普通问答和讨论直接回答" in summary)
check("G4 the discipline self-assessment is evidence-based",
      "按本轮事实" in summary and "具体偏离及正确做法" in summary)
check("G5 the task summary keeps the pre-send self-check", "结束前自检格式和字数" in summary)
check("G7 the task summary keeps the character-counting convention",
      "标点、数字和英文字母各计1字，字段名不计" in summary)

# I. Changes after design route by what they touch, not back to the earliest step.
check("I1 the coding skill defines the rollback term",
      "|回退|改需求回设计重走；改我定的技术或高风险改动报我拍板；其余从实现与重构重走|" in coding)
check("I2 the coding skill labels who decided each technical choice", "技术选择标我定或你定" in coding)
adversary = re.search(r"4\.3\.1(.*?)4\.3\.7", coding, re.S)
adversary = adversary.group(1) if adversary else ""
check("I3 the design adversary checks direction and scope only",
      "只查方向、范围。" in adversary and "方案——" not in adversary and "方向/范围/方案" not in adversary)
check("I4 doc conflicts and post-PR edits go through rollback",
      "需改实现按回退处理" in coding and "PR后修改按回退处理" in coding and "受影响最早步骤" not in coding)

# J. Every clause has one home; the split ones appear in both, with different text.
CLAUSE_COUNTS = {"1.1": 4, "1.3": 7, "1.4": 4, "2.1": 4, "2.2": 9, "2.3": 6, "2.4": 2, "3.1": 6, "3.2": 8,
                 "3.3": 5, "4.1": 4, "4.2": 14, "4.3": 7, "4.4": 6, "4.5": 4, "4.6": 9, "4.7": 10}
SPLIT = {"1.3.2", "1.4.1", "4.7.7", "4.7.8"}
INJECTED = SPLIT | {"1.1.2", "1.3.1", "1.3.3", "1.3.4", "1.3.6", "1.3.7", "1.4.2", "2.1.1", "2.1.2", "2.1.3", "2.1.4",
                    "2.2.1", "2.2.2", "2.2.3", "2.2.4", "2.2.5", "2.2.6", "2.2.7", "2.3.1", "2.3.2", "2.3.3", "2.3.4",
                    "2.3.6", "3.2.2", "3.2.5", "3.2.8"}
every_clause = {f"{s}.{n}" for s, count in CLAUSE_COUNTS.items() for n in range(1, count + 1)}


def clauses(text):
    """Clause number -> text, failing on a number that appears twice in one place."""
    found = re.findall(r"^(\d\.\d+\.\d+) ?(.*)$", text, re.M)
    numbers = [number for number, _ in found]
    check("J1 no clause number repeats in one place", len(numbers) == len(set(numbers)),
          repr(sorted({n for n in numbers if numbers.count(n) > 1})))
    return dict(found)


injected, moved = clauses(shared_spec), clauses(coding)
check("J2 the injection holds exactly the conversation-wide clauses", set(injected) == INJECTED,
      f"extra={sorted(set(injected) - INJECTED)} missing={sorted(INJECTED - set(injected))}")
wanted_moved = (every_clause - INJECTED) | SPLIT
check("J3 the coding skill holds exactly the rest", set(moved) == wanted_moved,
      f"extra={sorted(set(moved) - wanted_moved)} missing={sorted(wanted_moved - set(moved))}")
for number in sorted(SPLIT):
    a, b = injected.get(number, ""), moved.get(number, "")
    check(f"J4 the two halves of {number} say different things", bool(a) and bool(b) and not set(filter(None, re.split("[。；，]", a))) & set(re.split("[。；，]", b)))

# K. The rules that cannot be undone, or that stop the coding rules from loading, reach every conversation.
for platform, output in (("Claude Code", cc.stdout), ("Codex", cx)):
    check(f"K1 {platform} is told to judge the task first",
          output.startswith("协作规范\n先判断我这一轮在做什么。要开发或修改项目（代码、配置、项目文档，含设计、修bug、写测试、提PR）时，动手前先读")
          and "学习、提问、调研、写文章、记笔记，以及为学习写的示例代码，不用读。" in output)
    check(f"K2 {platform} asks before irreversible actions",
          "你自主选择的做法有不可逆破坏风险时停下问我；我已明确决定承担结果的除外。" in output)
    check(f"K3 {platform} never adds attribution", "commit和PR不得署名，不加`Co-Authored-By`或`Generated with Claude Code`。" in output)
    check(f"K4 {platform} may contrast and explain when teaching", "讲解知识时可以对比、说明原因。" in output)
    for coding_only in ("流水线", "对抗", "承诺", "任务收尾", "验收清单"):
        check(f"K5 {platform} injection has no {coding_only!r}", coding_only not in output)

# L. The coding skill states who runs it and what Codex adds.
frontmatter = coding.split("---\n")[1] if coding.startswith("---\n") else ""
check("L1 the description names when to read it",
      "要开发或修改项目（代码、配置、项目文档，含设计、修bug、写测试、提PR）时，第一次动手前读" in frontmatter
      and "学习、提问、调研、写文章、记笔记，以及为学习写的示例代码，不用读。" in frontmatter, frontmatter[:200])
check("L2 the description keeps subagents out", "子代理不用读" in frontmatter)
check("L3 the body keeps subagents out", "只由主会话执行" in coding)
check("L4 the coding skill carries the Codex commit-directory note",
      "提交目录解析沿用启发式规则，不能据此假定任意shell命令都已确定" in coding)
check("L5 the coding skill opens with the task list and the stops that wait for the user",
      "读完先按3.3.1建任务清单，并写出哪些步骤要停下等我确认，再动手。" in coding
      and "没有权威定稿时，按4.2.4等我确认验收清单后才能改代码，修bug也一样。" in coding)
for gate in ("设计或修改前让我确认", "我确认审查结果和方案后才能改设计", "由我决定重跑设计对抗",
             "我确认审查结果和方案后才能改代码", "由我决定重跑实现对抗"):
    check(f"L6 the coding skill keeps the user gate {gate!r}", gate in coding)
check("L7 the coding skill names the clauses split across both places",
      f"{'、'.join(sorted(SPLIT))} 各分一半在两处" in coding)

# H. A temporary file that cannot be created must fail the size gate.
# macOS mktemp prefers _CS_DARWIN_USER_TEMP_DIR over TMPDIR, so a failing mktemp
# on PATH is the condition that holds on both macOS and Linux.
with tempfile.TemporaryDirectory() as size_fixture:
    failing_mktemp = os.path.join(size_fixture, "mktemp")
    with open(failing_mktemp, "w") as stub:
        stub.write("#!/bin/sh\nexit 1\n")
    os.chmod(failing_mktemp, 0o755)
    size = subprocess.run(["bash", os.path.join(ROOT, "tests", "check-size.sh")],
                          capture_output=True, text=True, timeout=30,
                          env={**os.environ, "PATH": size_fixture + os.pathsep + os.environ["PATH"],
                               "PLUGIN_DATA": ""})
    check("H1 size gate fails when temporary output cannot be created",
          size.returncode != 0 and "✅" not in size.stdout,
          f"rc={size.returncode} output={size.stdout!r} error={size.stderr!r}")

if failures:
    print(f"❌ {len(failures)}/{checks} checks failed:\n")
    for f in failures:
        print("  - " + f)
    raise SystemExit(1)
print(f"✅ all {checks} checks passed")
