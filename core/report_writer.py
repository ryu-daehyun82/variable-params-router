"""
Markdown Report Writer

guard_all.py 실행 결과를 마크다운 리포트로 저장.
logs/reports/YYYY-MM-DD_HHMMSS_guard_all.md

Usage:
    from core.report_writer import MarkdownReportWriter, StepResult
    
    writer = MarkdownReportWriter()
    path = writer.write(
        title="Guard All Report",
        meta={"ts": "...", "status": "OK"},
        steps=[StepResult(...), ...]
    )
"""

from __future__ import annotations
import json
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List


def now_kst() -> datetime:
    return datetime.now(timezone(timedelta(hours=9)))


def now_kst_iso() -> str:
    return now_kst().isoformat(timespec="seconds")


def safe_codeblock(text: str, limit: int = 12000) -> str:
    """코드블록 안전하게 변환 (``` 이스케이프)"""
    text = (text or "").strip()
    if len(text) > limit:
        text = text[:limit] + "\n...<truncated>..."
    # prevent accidental ``` termination
    return text.replace("```", "``\\`")


def one_line_summary(output: str, limit: int = 160) -> str:
    """
    출력에서 핵심 한 줄 추출.
    
    우선순위:
      1. ✅ 또는 ❌ 포함된 첫 줄
      2. 첫 번째 비어있지 않은 줄
    """
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    
    # ✅/❌ 포함된 줄 우선
    for ln in lines:
        if "✅" in ln or "❌" in ln or "⚠️" in ln:
            return (ln[:limit] + "…") if len(ln) > limit else ln
    
    # 그 외 첫 줄
    ln = lines[0]
    return (ln[:limit] + "…") if len(ln) > limit else ln


def extract_metrics(output: str) -> Dict[str, str]:
    """
    shadow_compare_report 출력에서 핵심 지표 추출.
    
    Returns:
        {"COMMIT": "15.00%", "DEFER": "60.00%", "REJECT": "25.00%"}
    """
    metrics = {}
    for ln in (output or "").splitlines():
        ln = ln.strip()
        # "active         COMMIT= 0.00%  DEFER=75.00%  REJECT=25.00%"
        if ln.startswith("active") and "COMMIT=" in ln:
            parts = ln.split()
            for p in parts:
                if "=" in p:
                    k, v = p.split("=", 1)
                    metrics[f"active_{k}"] = v
        elif ln.startswith("shadow") and "COMMIT=" in ln:
            parts = ln.split()
            for p in parts:
                if "=" in p:
                    k, v = p.split("=", 1)
                    metrics[f"shadow_{k}"] = v
    return metrics


@dataclass
class StepResult:
    """단계 실행 결과"""
    name: str
    cmd: List[str]
    env_overrides: Dict[str, str]
    code: int
    output: str


class MarkdownReportWriter:
    """마크다운 리포트 작성기"""
    
    def __init__(self, reports_dir: str = "logs/reports"):
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
    
    def write(self, title: str, meta: Dict[str, Any], steps: List[StepResult]) -> Path:
        """
        리포트 작성 및 저장.
        
        Args:
            title: 리포트 제목
            meta: 메타 정보 (ts, status, env 등)
            steps: 단계별 실행 결과
        
        Returns:
            저장된 파일 경로
        """
        ts = now_kst()
        fname = f"{ts.strftime('%Y-%m-%d')}_{ts.strftime('%H%M%S')}_guard_all.md"
        path = self.reports_dir / fname
        
        ok_all = all(s.code == 0 for s in steps)
        
        lines: List[str] = []
        
        # === Header ===
        lines.append(f"# {title}")
        lines.append("")
        lines.append(f"- **Timestamp (KST)**: {now_kst_iso()}")
        lines.append(f"- **Status**: {'✅ OK' if ok_all else '❌ FAILED'}")
        lines.append(f"- **Steps**: {len(steps)}")
        lines.append("")
        
        # === Summary Table ===
        lines.append("## Summary")
        lines.append("")
        lines.append("| # | Step | Status | Exit | Summary |")
        lines.append("|--:|------|:------:|-----:|---------|")
        
        for i, s in enumerate(steps, start=1):
            status = "✅" if s.code == 0 else "❌"
            summ = one_line_summary(s.output)
            # escape pipes for markdown table
            summ = summ.replace("|", "\\|")
            lines.append(f"| {i} | {s.name} | {status} | {s.code} | {summ} |")
        
        lines.append("")
        
        # === Metrics (shadow_compare_report에서 추출) ===
        for s in steps:
            if "shadow_compare" in s.name.lower():
                metrics = extract_metrics(s.output)
                if metrics:
                    lines.append("## Metrics")
                    lines.append("")
                    lines.append("| Source | COMMIT | DEFER | REJECT |")
                    lines.append("|--------|-------:|------:|-------:|")
                    active_c = metrics.get("active_COMMIT", "-")
                    active_d = metrics.get("active_DEFER", "-")
                    active_r = metrics.get("active_REJECT", "-")
                    shadow_c = metrics.get("shadow_COMMIT", "-")
                    shadow_d = metrics.get("shadow_DEFER", "-")
                    shadow_r = metrics.get("shadow_REJECT", "-")
                    lines.append(f"| Active | {active_c} | {active_d} | {active_r} |")
                    lines.append(f"| Shadow | {shadow_c} | {shadow_d} | {shadow_r} |")
                    lines.append("")
                break
        
        # === Meta ===
        lines.append("## Meta")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(meta, ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("")
        
        # === Steps Details ===
        lines.append("## Steps Detail")
        lines.append("")
        
        for i, s in enumerate(steps, start=1):
            status_icon = "✅" if s.code == 0 else "❌"
            lines.append(f"### {i}. {s.name} {status_icon}")
            lines.append("")
            lines.append(f"- **Exit code**: {s.code}")
            lines.append(f"- **Command**: `{' '.join(s.cmd)}`")
            
            if s.env_overrides:
                lines.append("")
                lines.append("**Env overrides:**")
                lines.append("```json")
                lines.append(json.dumps(s.env_overrides, ensure_ascii=False, indent=2))
                lines.append("```")
            
            lines.append("")
            lines.append("**Output:**")
            lines.append("```text")
            lines.append(safe_codeblock(s.output))
            lines.append("```")
            lines.append("")
            lines.append("---")
            lines.append("")
        
        # === Footer ===
        lines.append(f"*Generated at {now_kst_iso()}*")
        
        path.write_text("\n".join(lines), encoding="utf-8")
        return path
