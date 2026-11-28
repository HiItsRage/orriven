"""Multi-signal Scorer combining deterministic checks, LLM judge, governance, and calibration."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Literal

from orriven.agents.cognition import AgentExecutionResult
from orriven.agents.models import AgentBlueprint
from orriven.core.models import DomainKind, EvaluationRecord, TaskNode
from orriven.core.proc import run_subprocess
from orriven.llm.router import LLMMessage, LLMRouter
from orriven.skills.registry import SkillRegistry
from orriven.tools.executor import parse_json_payload, scrubbed_env
from orriven.workspace.models import ChangeProposal

CODE_DOMAINS = {"coding", "websites", "apps", "games"}
_CODE_SLOP_RE = re.compile(
    r"(?:\b(?:TODO|FIXME|XXX)\b|raise\s+NotImplementedError|"
    r"throw\s+new\s+NotImplementedException|todo!\(\)|unimplemented!\(\)|lorem\s+ipsum)",
    re.IGNORECASE,
)
_PASS_STUB_RE = re.compile(r"^\s*pass\s*(?:#.*(?:todo|stub|placeholder).*)?$", re.IGNORECASE)
_ASSET_ATTR_RE = re.compile(
    r"""<(?:img|script|audio|video)\b[^>]*\bsrc=["']([^"']+)["']""",
    re.IGNORECASE,
)
_PROSE_CLICHES = (
    "symphony of",
    "tapestry of",
    "testament to",
    "sent a shiver down",
    "a stark reminder",
)


class MultiSignalScorer:
    """Evaluates micro-task outputs across objective, rubric, governance, and calibration axes."""

    def __init__(
        self,
        llm: LLMRouter,
        *,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self.llm = llm
        self.skills = skill_registry or SkillRegistry()

    async def evaluate(
        self,
        *,
        task_run_id: str,
        domain: DomainKind,
        node: TaskNode,
        blueprint: AgentBlueprint,
        instance_id: str,
        workspace_dir: Path,
        execution: AgentExecutionResult,
        proposal: ChangeProposal | None,
        human_score: float | None = None,
    ) -> EvaluationRecord:
        """Compute EvaluationRecord and accept/revise/reject verdict."""
        det_score, det_evidence, slop_tags = await self._run_deterministic_checks(
            workspace_dir=workspace_dir,
            domain=domain,
            node=node,
            execution=execution,
        )

        judge_score, judge_notes, failure_tags = await self._run_judge(
            domain=domain,
            node=node,
            workspace_dir=workspace_dir,
            execution=execution,
            proposal=proposal,
            det_evidence=det_evidence,
        )
        failure_tags.extend(slop_tags)

        governance_score = self._score_governance(
            execution=execution,
            proposal=proposal,
        )
        efficiency_score = max(
            0.2,
            min(1.0, 1.0 - (execution.tokens_used / max(1, node.max_tokens)) * 0.5),
        )

        # Weighted score per domain family
        if domain in CODE_DOMAINS:
            det_val = det_score if det_score is not None else judge_score
            composite = (
                0.45 * det_val
                + 0.30 * judge_score
                + 0.15 * governance_score
                + 0.10 * efficiency_score
            )
        else:
            det_val = det_score if det_score is not None else judge_score
            composite = (
                0.20 * det_val
                + 0.55 * judge_score
                + 0.15 * governance_score
                + 0.10 * efficiency_score
            )

        calibration_score: float | None = None
        if execution.cognitive_state is not None:
            reported_conf = execution.cognitive_state.epistemic_confidence
            calibration_score = max(0.0, 1.0 - abs(reported_conf - composite))
            if reported_conf >= 0.85 and composite < 0.50:
                failure_tags.append("miscalibrated_overconfidence")
                composite = max(0.0, composite - 0.05)

        if human_score is not None:
            composite = 0.5 * composite + 0.5 * human_score

        composite = round(max(0.0, min(1.0, composite)), 4)

        mandatory_failed = det_score is not None and det_score < 0.40
        if composite >= 0.75 and not mandatory_failed and execution.completed:
            verdict: Literal["accept", "revise", "reject"] = "accept"
        elif composite >= 0.45:
            verdict = "revise"
        else:
            verdict = "reject"

        return EvaluationRecord(
            task_run_id=task_run_id,
            task_node_id=node.node_id,
            agent_instance_id=instance_id,
            blueprint_id=blueprint.blueprint_id,
            deterministic_score=det_score,
            judge_score=judge_score,
            governance_score=governance_score,
            efficiency_score=efficiency_score,
            calibration_score=calibration_score,
            human_score=human_score,
            composite_score=composite,
            verdict=verdict,
            evidence=[*det_evidence, *judge_notes],
            failure_tags=sorted(set(failure_tags)),
        )

    def _check_anti_slop(
        self,
        *,
        workspace_dir: Path,
        domain: DomainKind,
        files_touched: list[str],
    ) -> tuple[float | None, list[str], list[str]]:
        """Scan modified deliverables for placeholder stubs, broken local assets, or cliches."""
        if not files_touched:
            return None, [], []
        flags: list[str] = []
        tags: list[str] = []
        code_exts = {
            ".py",
            ".ts",
            ".tsx",
            ".js",
            ".jsx",
            ".html",
            ".css",
            ".rs",
            ".go",
            ".cs",
            ".gd",
            ".cpp",
            ".cc",
            ".cxx",
            ".c",
            ".hpp",
            ".h",
            ".lua",
            ".hlsl",
            ".glsl",
            ".wgsl",
            ".shader",
        }
        for rel in files_touched[:25]:
            target = workspace_dir / rel
            if not target.is_file():
                continue
            try:
                if target.stat().st_size > 250_000:
                    continue
                content = target.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            suffix = target.suffix.lower()
            is_test_file = "test" in target.name.lower()
            if suffix in code_exts and not is_test_file:
                if _CODE_SLOP_RE.search(content):
                    flags.append(f"Placeholder/TODO marker found in {rel}")
                    tags.append("placeholder_stub")
                elif suffix == ".py" and any(
                    _PASS_STUB_RE.match(ln) for ln in content.splitlines()
                ):
                    flags.append(f"Suspicious placeholder 'pass' stub in {rel}")
                    tags.append("placeholder_stub")
            if domain in ("games", "websites") and suffix in (".html", ".htm"):
                for match in _ASSET_ATTR_RE.finditer(content):
                    ref = match.group(1).strip()
                    if (
                        not ref
                        or ref.startswith(("http://", "https://", "data:", "/", "#"))
                        or "${" in ref
                        or "{" in ref
                    ):
                        continue
                    resolved_asset = (target.parent / ref.split("?", 1)[0]).resolve()
                    if not resolved_asset.exists():
                        flags.append(f"Missing local asset '{ref}' referenced in {rel}")
                        tags.append("missing_asset_ref")
            if domain == "novel_writing" and suffix in (".md", ".txt"):
                lower = content.lower()
                cliche_hits = [c for c in _PROSE_CLICHES if c in lower]
                if len(cliche_hits) >= 2:
                    flags.append(f"Overused prose cliches in {rel}: {', '.join(cliche_hits[:2])}")
                    tags.append("prose_cliche_slop")

        if not flags:
            return 1.0, [], []
        penalty = min(0.65, 0.25 * len(flags))
        return max(0.35, 1.0 - penalty), flags[:3], tags

    async def _run_deterministic_checks(
        self,
        *,
        workspace_dir: Path,
        domain: DomainKind,
        node: TaskNode,
        execution: AgentExecutionResult,
    ) -> tuple[float | None, list[str], list[str]]:
        """Run domain-aware automated checks (artifacts, Python, JS/TS, anti-slop)."""
        evidence: list[str] = []
        scores: list[float] = []
        slop_tags: list[str] = []

        if node.expected_artifacts:
            artifact_pts = 0.0
            present_count = 0
            empty_files: list[str] = []
            for rel in node.expected_artifacts:
                target = workspace_dir / rel
                if target.exists():
                    present_count += 1
                    if target.is_file() and target.stat().st_size == 0:
                        artifact_pts += 0.5
                        empty_files.append(rel)
                    else:
                        artifact_pts += 1.0
            ratio = artifact_pts / len(node.expected_artifacts)
            scores.append(ratio)
            note = f"Expected artifacts present: {present_count}/{len(node.expected_artifacts)}"
            if empty_files:
                note += f" (empty: {', '.join(empty_files)})"
            evidence.append(note)
        elif execution.files_touched:
            scores.append(1.0)
            evidence.append(f"Modified {len(execution.files_touched)} file(s).")

        # Python syntax check on modified Python modules
        if domain in CODE_DOMAINS:
            py_files = [
                workspace_dir / f
                for f in execution.files_touched
                if f.endswith(".py") and (workspace_dir / f).is_file()
            ]
            syntax_errors: list[str] = []
            for pyf in py_files:
                try:
                    compile(pyf.read_text(encoding="utf-8", errors="replace"), str(pyf), "exec")
                except SyntaxError as exc:
                    syntax_errors.append(f"{pyf.name}:L{exc.lineno} {exc.msg}")
            if syntax_errors:
                scores.append(0.2)
                evidence.append(f"Python syntax error: {'; '.join(syntax_errors[:2])}")

        # Python pytest checks
        has_py_tests = any(workspace_dir.rglob("test_*.py")) or any(
            workspace_dir.rglob("*_test.py")
        )
        if has_py_tests:
            try:
                res = await run_subprocess(
                    ["pytest", "-q"],
                    cwd=workspace_dir,
                    env=scrubbed_env(),
                    timeout=60.0,
                )
                if not res.timed_out:
                    passed = res.returncode == 0
                    scores.append(1.0 if passed else 0.2)
                    summary = (res.stdout or res.stderr).decode(
                        "utf-8", errors="replace"
                    ).splitlines()
                    tail = summary[-1] if summary else f"exit={res.returncode}"
                    evidence.append(f"pytest: {tail}")
            except FileNotFoundError:
                pass

        # JS/TS check if package.json and node_modules exist
        pkg_json = workspace_dir / "package.json"
        if pkg_json.is_file() and (workspace_dir / "node_modules").is_dir():
            try:
                pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
                scripts = pkg.get("scripts") or {}
                if "build" in scripts:
                    npm_cmd = shutil.which("npm") or "npm"
                    res = await run_subprocess(
                        [npm_cmd, "run", "build"],
                        cwd=workspace_dir,
                        env=scrubbed_env(),
                        shell=False,
                        timeout=90.0,
                    )
                    if not res.timed_out:
                        passed = res.returncode == 0
                        scores.append(1.0 if passed else 0.25)
                        evidence.append(
                            f"npm run build: {'passed' if passed else 'failed'}"
                        )
            except (OSError, json.JSONDecodeError):
                pass

        # Writing / research / simulation structural checks
        if domain in ("research", "novel_writing", "simulation") and execution.files_touched:
            md_files = [
                workspace_dir / f
                for f in execution.files_touched
                if f.endswith((".md", ".txt")) and (workspace_dir / f).is_file()
            ]
            if md_files:
                total_words = sum(
                    len(p.read_text(encoding="utf-8", errors="replace").split())
                    for p in md_files
                )
                has_structure = any(
                    "#" in p.read_text(encoding="utf-8", errors="replace") for p in md_files
                )
                struct_score = 1.0 if total_words >= 40 and has_structure else 0.65
                scores.append(struct_score)
                evidence.append(
                    f"Document check: {total_words} words across {len(md_files)} file(s)"
                )
                if domain == "research":
                    combined = "\n".join(
                        p.read_text(encoding="utf-8", errors="replace") for p in md_files
                    )
                    urls = re.findall(r"https?://[^\s)>]+", combined)
                    evidence.append(f"Citation links found: {len(urls)}")

        slop_score, slop_flags, slop_tags = self._check_anti_slop(
            workspace_dir=workspace_dir,
            domain=domain,
            files_touched=execution.files_touched,
        )
        if slop_score is not None:
            scores.append(slop_score)
            evidence.extend(slop_flags)

        if not scores:
            return None, evidence, slop_tags
        return sum(scores) / len(scores), evidence, slop_tags

    async def _run_judge(
        self,
        *,
        domain: DomainKind,
        node: TaskNode,
        workspace_dir: Path,
        execution: AgentExecutionResult,
        proposal: ChangeProposal | None,
        det_evidence: list[str],
    ) -> tuple[float, list[str], list[str]]:
        """Invoke isolated architect-tier judge rubric over summary, skills, and diff patch."""
        patch_preview = proposal.patch_text[:4000] if proposal else "(no workspace patch)"
        cog_note = ""
        if execution.cognitive_state is not None:
            gaps = ", ".join(execution.cognitive_state.identified_gaps) or "none"
            cog_note = (
                f"Reported epistemic confidence: "
                f"{int(execution.cognitive_state.epistemic_confidence * 100)}% "
                f"(self-identified gaps: {gaps})\n"
            )
        skill_rubric = self.skills.format_scorer_rubric(
            goal=f"{node.title} {node.description}",
            domain=domain,
            category=node.category,
            project_root=workspace_dir,
        )
        prompt = (
            f"Evaluate task completion quality.\n"
            f"Task: {node.title}\n"
            f"Criteria: {', '.join(node.acceptance_criteria) or 'Complete and accurate'}\n"
            f"Agent summary: {execution.summary}\n"
            f"Verification claims: {', '.join(execution.verification_claims)}\n"
            f"{cog_note}"
            f"{skill_rubric}"
            f"Automated check evidence: {'; '.join(det_evidence)}\n"
            f"Diff preview:\n{patch_preview}\n\n"
            "Reply in JSON with keys:\n"
            "- judge_score: float 0.0 to 1.0\n"
            "- notes: list of 1-3 short review observations\n"
            "- failure_tags: list of short snake_case issue tags if any (empty if none)\n"
        )
        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "You are Orriven's objective quality evaluator. "
                        "Reply with strict JSON only."
                    ),
                ),
                LLMMessage(role="user", content=prompt),
            ],
            tier="architect",
            temperature=0.1,
        )
        parsed = parse_json_payload(resp.content) or {}
        score = max(0.0, min(1.0, float(parsed.get("judge_score", 0.75))))
        notes = [str(n) for n in (parsed.get("notes") or [])][:3]
        tags = [str(t) for t in (parsed.get("failure_tags") or [])][:5]
        return score, notes, tags

    def _score_governance(
        self,
        *,
        execution: AgentExecutionResult,
        proposal: ChangeProposal | None,
    ) -> float:
        """Score workspace hygiene, diff focus, and non-conflicting submission."""
        if not execution.completed:
            return 0.35
        if proposal is None:
            return 0.70 if not execution.files_touched else 0.85
        if proposal.status == "conflicted":
            return 0.25
        return 0.95
