"""反向对照脚本：故意改坏实现 -> 用例必须变红 -> 还原 -> 必须全绿。

目的：证明测试不是空跑。每次改坏都针对一条 AC 的关键判定，
断言失败即说明该 AC 有真实约束力。

用法（需已设置 DATABASE_URL / TEST_DATABASE_URL / SOP_SIGNING_KEY）：
    python scripts/reverse_control.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: (说明, 相对路径, 原文, 改坏后的文本, 期望失败的用例关键字)
MUTATIONS: list[tuple[str, str, str, str, str]] = [
    (
        "AC1 收尾判定：所有待办都算完成（收尾被提前触发）",
        "app/services/finish.py",
        "    return all(step.status in (\'done\', \'skipped\') for step in items)",
        "    return True",
        "test_run_not_completed_while_steps_pending",
    ),
    (
        "AC2 事件取消：未完成待办不再被置为 cancelled",
        "app/services/cancel.py",
        '        if step.status in ("pending", "in_progress"):',
        "        if False:",
        "test_event_cancel_marks_all_open_steps_cancelled",
    ),
    (
        "AC3 取消原因：空白原因不再报错",
        "app/services/cancel.py",
        "    if not text:",
        "    if False:",
        "test_blank_reason_raises_reason_required",
    ),
    (
        "AC4 时间线：完成时点不再写互动记录",
        "app/integrations/crm.py",
        'INTERACTION_TYPES = ("sop_run.started", "sop_run.completed", "sop_run.cancelled")',
        'INTERACTION_TYPES = ("sop_run.started", "sop_run.cancelled")',
        "test_start_complete_write_one_timeline_each",
    ),
]


def _summary_line(output: str) -> str:
    """取 pytest 汇总末行（形如 1 failed, 52 passed in 46s）。"""
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        if ("passed" in stripped) or ("failed" in stripped) or ("error" in stripped):
            return stripped
    return ""


def _run_pytest(keyword: str) -> tuple[int, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-k", keyword],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONWARNINGS": "ignore"},
    )
    return proc.returncode, proc.stdout or ""


def main() -> int:
    lines: list[str] = []
    lines.append("反向对照：每一步故意改坏 -> 用例必须变红 -> 还原 -> 必须全绿")
    lines.append("")
    overall_ok = True
    for label, rel, original, broken, keyword in MUTATIONS:
        target = ROOT / rel
        backup = target.with_suffix(target.suffix + ".bak")
        source = target.read_text(encoding="utf-8")
        if original not in source:
            lines.append(f"[SKIP] {label}: 在 {rel} 里找不到待改写的原文")
            overall_ok = False
            continue
        shutil.copy2(target, backup)
        try:
            target.write_text(source.replace(original, broken, 1), encoding="utf-8")
            code, output = _run_pytest(keyword)
            red = code != 0
            lines.append(f"[MUTATED] {label}")
            lines.append(f"  目标用例: {keyword}")
            lines.append(f"  改坏后 pytest exit_code={code} -> " + ("变红（符合预期）" if red else "未变红（异常）"))
            lines.append("  末行: " + _summary_line(output))
            if not red:
                overall_ok = False
        finally:
            shutil.move(str(backup), str(target))
        code, output = _run_pytest(keyword)
        green = code == 0
        lines.append(f"[RESTORED] {label}")
        lines.append(f"  还原后 pytest exit_code={code} -> " + ("全绿（符合预期）" if green else "仍失败（异常）"))
        lines.append("  末行: " + [l for l in output.splitlines() if l.strip()][-1])
        if not green:
            overall_ok = False
        lines.append("")
    code, output = _run_pytest("")
    lines.append("[FULL] 还原后全量用例")
    lines.append(f"  exit_code={code}")
    lines.append("  末行: " + [l for l in output.splitlines() if l.strip()][-1])
    if code != 0:
        overall_ok = False
    lines.append("")
    lines.append("RESULT: " + ("PASS" if overall_ok else "FAIL"))
    print("\n".join(lines))
    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
